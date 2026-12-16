"""Ultra-large chemical library inspection, curation, deterministic sharding, and 3D ligand prep."""

from __future__ import annotations

import csv
import json
import math
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from cadd_kit.executors import JobStore, get_executor, load_profile
from cadd_kit.models import JobSpec

SMILES_CANDIDATE_COLS = ("smiles", "smile", "canonical_smiles", "smi", "isomeric_smiles")
ID_CANDIDATE_COLS = ("iawid", "iaw_id", "name", "id", "mol_id", "compound_id", "catalog_id", "chemdiv_catalog", "hit_id")

# Atomic weights for fast streaming fallback when RDKit is unavailable
ATOMIC_WEIGHTS = {
    "C": 12.011, "N": 14.007, "O": 15.999, "S": 32.06, "P": 30.974,
    "F": 18.998, "Cl": 35.45, "Br": 79.904, "I": 126.904, "B": 10.81, "Si": 28.085,
}

# Rule profiles: Drug-like (Lipinski) and Agrochemical (Tice herbicide/insecticide/fungicide)
FILTER_RULES: dict[str, dict[str, Any]] = {
    "none": {},
    "lipinski": {"mw_max": 500.0, "logp_max": 5.0, "hbd_max": 5, "hba_max": 10},
    "agrochemical": {"mw_min": 150.0, "mw_max": 500.0, "logp_min": -1.0, "logp_max": 5.0, "hbd_max": 3, "hba_max": 12, "rotb_max": 12},
    "tice_herbicide": {"mw_min": 150.0, "mw_max": 500.0, "logp_max": 3.5, "hbd_max": 3, "hba_min": 2, "hba_max": 12, "rotb_max": 12},
    "tice_insecticide": {"mw_min": 150.0, "mw_max": 500.0, "logp_min": 0.0, "logp_max": 5.0, "hbd_max": 2, "hba_min": 1, "hba_max": 8, "rotb_max": 12},
    "tice_fungicide": {"mw_min": 150.0, "mw_max": 500.0, "logp_max": 5.0, "hbd_max": 3, "hba_min": 1, "hba_max": 10, "rotb_max": 12},
}

_ATOM_RE = re.compile(r"Cl|Br|Si|[BCNOPSFIbcnops]")


def _detect_delimiter(path: Path) -> str:
    if path.suffix.lower() in (".tsv", ".tab"):
        return "\t"
    if path.suffix.lower() == ".smi":
        return " "
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        sample = f.readline()
    if "\t" in sample and "," not in sample:
        return "\t"
    return ","


def _resolve_columns(headers: list[str], smiles_col: str | None, id_col: str | None) -> tuple[str | None, str | None]:
    lower_map = {h.strip().lower(): h for h in headers}
    s_col = smiles_col
    if s_col is None:
        for cand in SMILES_CANDIDATE_COLS:
            if cand in lower_map:
                s_col = lower_map[cand]
                break
    i_col = id_col
    if i_col is None:
        for cand in ID_CANDIDATE_COLS:
            if cand in lower_map:
                i_col = lower_map[cand]
                break
    return s_col, i_col


def _estimate_descriptors_fast(smiles: str) -> dict[str, float | int] | None:
    """Fast O(L) heuristic descriptor estimator when RDKit is not installed."""
    s = smiles.strip()
    if not s or any(ch.isspace() for ch in s):
        return None
    # Basic balanced brackets check
    if s.count("(") != s.count(")") or s.count("[") != s.count("]"):
        return None
    tokens = _ATOM_RE.findall(s)
    if not tokens:
        return None
    heavy = len(tokens)
    mw = 0.0
    n_o = 0
    for tok in tokens:
        elem = tok if tok in ("Cl", "Br", "Si") else tok.upper()
        mw += ATOMIC_WEIGHTS.get(elem, 12.011)
        if elem in ("N", "O"):
            n_o += 1
    # Rough hydrogen mass adjustment (~1.008 * ~0.9 * C + N + O)
    c_count = sum(1 for t in tokens if t.upper() == "C")
    mw += 1.008 * max(0.0, c_count * 1.1 + n_o * 0.4)
    # Approximate HBD (NH / OH occurrences) & HBA (N + O)
    hbd = len(re.findall(r"\[?[nNoO]H\d?\]?|O(?=\)|$)", s))
    hba = n_o
    # Approximate LogP via hydrophobic vs polar atom ratio
    halogens = sum(1 for t in tokens if t in ("Cl", "Br", "I", "F"))
    logp = 0.35 * c_count + 0.45 * halogens - 0.55 * n_o
    rotb = max(0, s.count("-") + len(re.findall(r"[CNOS][CNOS]", s)) // 2)
    return {
        "mw": round(mw, 2),
        "logp": round(logp, 2),
        "hbd": int(hbd),
        "hba": int(hba),
        "rotb": int(rotb),
        "heavy_atoms": heavy,
    }


def _try_import_rdkit() -> Any | None:
    try:
        from rdkit import Chem, RDLogger  # type: ignore
        from rdkit.Chem import Descriptors, FilterCatalog, Lipinski  # type: ignore

        RDLogger.DisableLog("rdApp.*")
        return {"Chem": Chem, "Descriptors": Descriptors, "Lipinski": Lipinski, "FilterCatalog": FilterCatalog}
    except Exception:
        return None


def _compute_openbabel_batch(items: list[tuple[str, str]], obabel_bin: str) -> dict[str, dict[str, Any]]:
    """Compute exact canonical SMILES and descriptors (MW, LogP, TPSA, HBD, HBA1, rotors) via OpenBabel in one batch."""
    if not items:
        return {}
    results: dict[str, dict[str, Any]] = {}
    with tempfile.NamedTemporaryFile("w", suffix=".smi", delete=False, encoding="utf-8") as tmp:
        tmp_path = Path(tmp.name)
        for key, smi in items:
            tmp.write(f"{smi} {key}\n")
    try:
        proc = subprocess.run(
            [obabel_bin, "-e", "-ismi", str(tmp_path), "-otxt", "--append", "cansmi MW logP TPSA HBD HBA1 rotors"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in proc.stdout.splitlines():
            parts = line.strip().split()
            # Format: <key> <cansmi> <MW> <logP> <TPSA> <HBD> <HBA1> <rotors>
            if len(parts) < 8:
                continue
            key = parts[0]
            try:
                cansmi = parts[1]
                mw = round(float(parts[2]), 2)
                logp = round(float(parts[3]), 2)
                tpsa = round(float(parts[4]), 2)
                hbd = int(float(parts[5]))
                hba = int(float(parts[6]))
                rotb = int(float(parts[7]))
                heavy = len(_ATOM_RE.findall(cansmi))
                results[key] = {
                    "canonical_smiles": cansmi,
                    "mw": mw,
                    "logp": logp,
                    "tpsa": tpsa,
                    "hbd": hbd,
                    "hba": hba,
                    "rotb": rotb,
                    "heavy_atoms": heavy,
                }
            except ValueError:
                continue
    finally:
        tmp_path.unlink(missing_ok=True)
    return results


def inspect_library(
    input_path: str,
    smiles_col: str | None = None,
    id_col: str | None = None,
    sample_size: int = 1000,
) -> dict[str, Any]:
    """Stream-inspect a chemical library or score table (CSV/TSV/SMI/SDF) in O(1) memory."""
    p = Path(input_path)
    if not p.exists():
        raise FileNotFoundError(f"Library file not found: {input_path}")

    suffix = p.suffix.lower()
    size_mb = round(p.stat().st_size / (1024 * 1024), 3)

    if suffix == ".sdf":
        mol_count = 0
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip() == "$$$$":
                    mol_count += 1
        return {
            "path": str(p.resolve()),
            "format": "sdf",
            "size_mb": size_mb,
            "total_records": mol_count,
        }

    delim = _detect_delimiter(p)
    total_rows = 0
    valid_smiles = 0
    invalid_smiles = 0
    sampled = 0
    sample_ids: set[str] = set()
    dup_ids_in_sample = 0
    preview_rows: list[dict[str, str]] = []
    numeric_stats: dict[str, list[float]] = {}

    with open(p, "r", encoding="utf-8", errors="replace", newline="") as f:
        if suffix == ".smi":
            headers = ["SMILES", "ID"]
            s_col, i_col = "SMILES", "ID"
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                total_rows += 1
                parts = line.split()
                smi = parts[0]
                mol_id = parts[1] if len(parts) > 1 else f"mol_{total_rows}"
                if sampled < sample_size:
                    sampled += 1
                    if _estimate_descriptors_fast(smi):
                        valid_smiles += 1
                    else:
                        invalid_smiles += 1
                    if mol_id in sample_ids:
                        dup_ids_in_sample += 1
                    sample_ids.add(mol_id)
                    if len(preview_rows) < 5:
                        preview_rows.append({"SMILES": smi, "ID": mol_id})
        else:
            reader = csv.DictReader(f, delimiter=delim)
            headers = list(reader.fieldnames or [])
            s_col, i_col = _resolve_columns(headers, smiles_col, id_col)
            score_cols = [h for h in headers if "score" in h.lower() or "glide" in h.lower() or "affinity" in h.lower()]
            for sc in score_cols:
                numeric_stats[sc] = [math.inf, -math.inf, 0.0, 0]  # min, max, sum, count

            for row in reader:
                total_rows += 1
                for sc in score_cols:
                    try:
                        val = float(row.get(sc, ""))
                        if math.isfinite(val):
                            st = numeric_stats[sc]
                            if val < st[0]:
                                st[0] = val
                            if val > st[1]:
                                st[1] = val
                            st[2] += val
                            st[3] += 1
                    except ValueError:
                        pass
                if sampled < sample_size:
                    sampled += 1
                    if s_col:
                        smi = (row.get(s_col) or "").strip()
                        if _estimate_descriptors_fast(smi):
                            valid_smiles += 1
                        else:
                            invalid_smiles += 1
                    if i_col:
                        mid = (row.get(i_col) or "").strip()
                        if mid in sample_ids:
                            dup_ids_in_sample += 1
                        sample_ids.add(mid)
                    if len(preview_rows) < 5:
                        preview_rows.append({k: (row.get(k) or "")[:80] for k in headers[:6]})

    formatted_scores = {}
    for sc, st in numeric_stats.items():
        if st[3] > 0:
            formatted_scores[sc] = {
                "count": int(st[3]),
                "min": round(st[0], 4),
                "max": round(st[1], 4),
                "mean": round(st[2] / st[3], 4),
            }

    return {
        "path": str(p.resolve()),
        "format": suffix.lstrip(".") or "csv",
        "delimiter": delim,
        "size_mb": size_mb,
        "total_records": total_rows,
        "headers": headers,
        "detected_smiles_col": s_col,
        "detected_id_col": i_col,
        "sample_checked": sampled,
        "sample_valid_smiles": valid_smiles if s_col else None,
        "sample_invalid_smiles": invalid_smiles if s_col else None,
        "sample_duplicate_ids": dup_ids_in_sample if i_col else None,
        "score_columns_summary": formatted_scores,
        "preview": preview_rows,
    }


def curate_library(
    input_path: str,
    output_path: str,
    smiles_col: str | None = None,
    id_col: str | None = None,
    rule: str = "agrochemical",
    deduplicate: bool = True,
    strip_salts: bool = True,
    filter_pains: bool = False,
    mw_range: list[float] | None = None,
    heavy_atom_range: list[int] | None = None,
    max_rows: int | None = None,
    fast_mode: bool = False,
) -> dict[str, Any]:
    """Standardize, strip salts, deduplicate, and filter a SMILES CSV/TSV library (RDKit -> OpenBabel exact -> fast heuristic)."""
    src = Path(input_path)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        raise FileNotFoundError(f"Input library not found: {input_path}")

    rule_key = rule.strip().lower()
    if rule_key not in FILTER_RULES:
        raise ValueError(f"Unknown rule '{rule}'. Choose from: {sorted(FILTER_RULES.keys())}")
    limits = dict(FILTER_RULES[rule_key])
    if mw_range and len(mw_range) == 2:
        limits["mw_min"], limits["mw_max"] = float(mw_range[0]), float(mw_range[1])

    rd = None if fast_mode else _try_import_rdkit()
    obabel_bin = None if (fast_mode or rd) else shutil.which("obabel")
    if rd:
        backend_used = "rdkit"
    elif obabel_bin:
        backend_used = "openbabel_exact"
    else:
        backend_used = "smiles_fast_heuristic"

    pains_catalog = None
    if rd and filter_pains:
        params = rd["FilterCatalog"].FilterCatalogParams()
        params.AddCatalog(rd["FilterCatalog"].FilterCatalogParams.FilterCatalogs.PAINS)
        pains_catalog = rd["FilterCatalog"].FilterCatalog(params)

    delim = _detect_delimiter(src)
    seen_keys: set[str] = set()
    stats = {
        "input_rows": 0,
        "kept_rows": 0,
        "dropped_invalid": 0,
        "dropped_duplicate": 0,
        "dropped_rule": 0,
        "dropped_pains": 0,
    }
    warnings: list[str] = []
    if filter_pains and not rd:
        warnings.append("RDKit not installed; PAINS SMARTS filtering skipped.")

    def _passes_limits(desc: dict[str, Any]) -> bool:
        if "mw_min" in limits and desc["mw"] < limits["mw_min"]:
            return False
        if "mw_max" in limits and desc["mw"] > limits["mw_max"]:
            return False
        if "logp_min" in limits and desc["logp"] < limits["logp_min"]:
            return False
        if "logp_max" in limits and desc["logp"] > limits["logp_max"]:
            return False
        if "hbd_max" in limits and desc["hbd"] > limits["hbd_max"]:
            return False
        if "hba_min" in limits and desc["hba"] < limits["hba_min"]:
            return False
        if "hba_max" in limits and desc["hba"] > limits["hba_max"]:
            return False
        if "rotb_max" in limits and desc["rotb"] > limits["rotb_max"]:
            return False
        if heavy_atom_range and len(heavy_atom_range) == 2:
            if not (heavy_atom_range[0] <= desc["heavy_atoms"] <= heavy_atom_range[1]):
                return False
        return True

    with open(src, "r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin, delimiter=delim)
        headers = list(reader.fieldnames or [])
        s_col, i_col = _resolve_columns(headers, smiles_col, id_col)
        if not s_col:
            raise ValueError(f"Could not detect SMILES column in headers {headers}; pass smiles_col explicitly.")

        out_headers = ["ID", "SMILES", "MW", "LogP", "TPSA", "HBD", "HBA", "RotB", "HeavyAtoms"]
        with open(out, "w", encoding="utf-8", newline="") as fout:
            writer = csv.DictWriter(fout, fieldnames=out_headers)
            writer.writeheader()

            if backend_used == "openbabel_exact" and obabel_bin:
                batch_size = 2000
                pending: list[tuple[str, str, str]] = []  # (batch_key, mol_id, raw_smi)

                def _flush_ob_batch() -> None:
                    if not pending:
                        return
                    ob_map = _compute_openbabel_batch([(k, s) for k, _, s in pending], obabel_bin)
                    for k, mid, _ in pending:
                        desc = ob_map.get(k)
                        if desc is None:
                            stats["dropped_invalid"] += 1
                            continue
                        canon = desc["canonical_smiles"]
                        if deduplicate:
                            if canon in seen_keys:
                                stats["dropped_duplicate"] += 1
                                continue
                            seen_keys.add(canon)
                        if not _passes_limits(desc):
                            stats["dropped_rule"] += 1
                            continue
                        writer.writerow({
                            "ID": mid,
                            "SMILES": canon,
                            "MW": desc["mw"],
                            "LogP": desc["logp"],
                            "TPSA": desc["tpsa"],
                            "HBD": desc["hbd"],
                            "HBA": desc["hba"],
                            "RotB": desc["rotb"],
                            "HeavyAtoms": desc["heavy_atoms"],
                        })
                        stats["kept_rows"] += 1
                    pending.clear()

                for idx, row in enumerate(reader, start=1):
                    if max_rows is not None and idx > max_rows:
                        break
                    stats["input_rows"] += 1
                    raw_smi = (row.get(s_col) or "").strip()
                    mol_id = (row.get(i_col) or f"MOL_{idx:07d}").strip() if i_col else f"MOL_{idx:07d}"
                    if not raw_smi or any(ch.isspace() for ch in raw_smi):
                        stats["dropped_invalid"] += 1
                        continue
                    if strip_salts and "." in raw_smi:
                        raw_smi = max(raw_smi.split("."), key=len)
                    pending.append((f"K{idx}", mol_id, raw_smi))
                    if len(pending) >= batch_size:
                        _flush_ob_batch()
                _flush_ob_batch()
            else:
                for idx, row in enumerate(reader, start=1):
                    if max_rows is not None and idx > max_rows:
                        break
                    stats["input_rows"] += 1
                    raw_smi = (row.get(s_col) or "").strip()
                    mol_id = (row.get(i_col) or f"MOL_{idx:07d}").strip() if i_col else f"MOL_{idx:07d}"

                    if not raw_smi:
                        stats["dropped_invalid"] += 1
                        continue

                    if strip_salts and "." in raw_smi:
                        raw_smi = max(raw_smi.split("."), key=len)

                    if rd:
                        mol = rd["Chem"].MolFromSmiles(raw_smi)
                        if mol is None:
                            stats["dropped_invalid"] += 1
                            continue
                        canon = rd["Chem"].MolToSmiles(mol, canonical=True)
                        if pains_catalog is not None and pains_catalog.HasMatch(mol):
                            stats["dropped_pains"] += 1
                            continue
                        desc = {
                            "mw": round(float(rd["Descriptors"].MolWt(mol)), 2),
                            "logp": round(float(rd["Descriptors"].MolLogP(mol)), 2),
                            "tpsa": round(float(rd["Descriptors"].TPSA(mol)), 2),
                            "hbd": int(rd["Lipinski"].NumHDonors(mol)),
                            "hba": int(rd["Lipinski"].NumHAcceptors(mol)),
                            "rotb": int(rd["Lipinski"].NumRotatableBonds(mol)),
                            "heavy_atoms": int(mol.GetNumHeavyAtoms()),
                        }
                    else:
                        desc = _estimate_descriptors_fast(raw_smi)
                        if desc is None:
                            stats["dropped_invalid"] += 1
                            continue
                        desc["tpsa"] = ""
                        canon = raw_smi

                    if deduplicate:
                        if canon in seen_keys:
                            stats["dropped_duplicate"] += 1
                            continue
                        seen_keys.add(canon)

                    if not _passes_limits(desc):
                        stats["dropped_rule"] += 1
                        continue

                    writer.writerow({
                        "ID": mol_id,
                        "SMILES": canon,
                        "MW": desc["mw"],
                        "LogP": desc["logp"],
                        "TPSA": desc.get("tpsa", ""),
                        "HBD": desc["hbd"],
                        "HBA": desc["hba"],
                        "RotB": desc["rotb"],
                        "HeavyAtoms": desc["heavy_atoms"],
                    })
                    stats["kept_rows"] += 1

    retention = round(100.0 * stats["kept_rows"] / stats["input_rows"], 2) if stats["input_rows"] else 0.0
    return {
        "input_path": str(src.resolve()),
        "output_path": str(out.resolve()),
        "rule": rule_key,
        "backend_used": backend_used,
        "retention_percent": retention,
        "stats": stats,
        "warnings": warnings,
    }


def shard_library(
    input_path: str,
    out_dir: str,
    shard_size: int = 10000,
    max_shards: int | None = None,
    prefix: str = "shard",
    output_format: str = "csv",
) -> dict[str, Any]:
    """Deterministically shard a large library in streaming O(1) memory with exact row audit manifest."""
    if shard_size <= 0:
        raise ValueError("shard_size must be a positive integer.")
    src = Path(input_path)
    if not src.exists():
        raise FileNotFoundError(f"Library not found: {input_path}")

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    delim = _detect_delimiter(src)

    shards: list[dict[str, Any]] = []
    total_rows = 0
    shard_idx = 0
    current_rows: list[dict[str, str]] = []
    headers: list[str] = []

    def _flush(rows: list[dict[str, str]], idx: int) -> dict[str, Any]:
        ext = "smi" if output_format.lower() == "smi" else "csv"
        fp = out_root / f"{prefix}_{idx:04d}.{ext}"
        if ext == "smi":
            s_col, i_col = _resolve_columns(headers, None, None)
            with open(fp, "w", encoding="utf-8") as fout:
                for r in rows:
                    smi = (r.get(s_col or headers[0]) or "").strip()
                    mid = (r.get(i_col or headers[-1]) or "").strip()
                    fout.write(f"{smi} {mid}\n")
        else:
            with open(fp, "w", encoding="utf-8", newline="") as fout:
                w = csv.DictWriter(fout, fieldnames=headers)
                w.writeheader()
                w.writerows(rows)
        return {"shard_index": idx, "path": str(fp.resolve()), "row_count": len(rows)}

    with open(src, "r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin, delimiter=delim)
        headers = list(reader.fieldnames or [])
        for row in reader:
            current_rows.append(row)
            total_rows += 1
            if len(current_rows) >= shard_size:
                shard_idx += 1
                shards.append(_flush(current_rows, shard_idx))
                current_rows = []
                if max_shards is not None and shard_idx >= max_shards:
                    break
        if current_rows and (max_shards is None or shard_idx < max_shards):
            shard_idx += 1
            shards.append(_flush(current_rows, shard_idx))

    manifest = {
        "source_path": str(src.resolve()),
        "shard_size": shard_size,
        "output_format": output_format.lower(),
        "total_rows_written": sum(s["row_count"] for s in shards),
        "shard_count": len(shards),
        "shards": shards,
    }
    manifest_path = out_root / "shard_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {**manifest, "manifest_path": str(manifest_path.resolve())}


def prepare_ligands_3d(
    input_path: str,
    out_dir: str,
    backend: str = "auto",
    smiles_col: str | None = None,
    id_col: str | None = None,
    ph: float = 7.0,
    num_stereoisomers: int = 1,
    output_format: str = "pdbqt",
    max_ligands: int | None = None,
    profile_name: str = "local",
    dry_run: bool = False,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """Prepare 3D protonated ligands using OpenBabel (local real execution) or Schrodinger LigPrep (cluster job)."""
    src = Path(input_path)
    if not src.exists():
        raise FileNotFoundError(f"Ligand table not found: {input_path}")

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    b = backend.strip().lower()
    if b == "auto":
        b = "openbabel" if shutil.which("obabel") else "ligprep"

    if b == "ligprep":
        profile = load_profile(profile_name)
        executor = get_executor(profile)
        store = JobStore(state_dir=state_dir)
        job_id = store.new_job_id("ligprep")
        out_maegz = out_root / f"{src.stem}_ligprep.maegz"
        ligprep_bin = profile.resolve_tool("ligprep", "ligprep")
        cmd = (
            f"{ligprep_bin} -epik -ph {ph} -ismi {shlex.quote(str(src.resolve()))} "
            f"-omae {shlex.quote(str(out_maegz.resolve()))} -s {num_stereoisomers} -LOCAL -WAIT"
        )
        effective_dry = dry_run
        warnings: list[str] = []
        if profile.scheduler == "local" and not dry_run and shutil.which(ligprep_bin) is None:
            effective_dry = True
            warnings.append("ligprep executable not found locally; rendered runnable script in dry_run mode.")

        spec = JobSpec(
            name=f"ligprep_{src.stem}",
            kind="ligand_prep",
            backend="ligprep",
            workdir=str(out_root.resolve()),
            commands=[cmd],
            profile_name=profile.name,
            inputs=[str(src.resolve())],
            expected_outputs=[str(out_maegz.resolve())],
        )
        rec = executor.submit(spec, job_id=job_id, dry_run=effective_dry)
        store.put(rec)
        return {"backend": "ligprep", "job": rec.model_dump(mode="json"), "warnings": warnings}

    if b == "openbabel":
        obabel = shutil.which("obabel")
        if not obabel:
            raise RuntimeError("OpenBabel ('obabel') not found in PATH.")
        delim = _detect_delimiter(src)
        fmt = output_format.lower()
        if fmt not in ("pdbqt", "sdf", "mol2"):
            raise ValueError(f"OpenBabel output_format must be pdbqt, sdf, or mol2 (got '{output_format}').")

        prepared: list[dict[str, str]] = []
        failed: list[dict[str, str]] = []
        with open(src, "r", encoding="utf-8", errors="replace", newline="") as fin:
            reader = csv.DictReader(fin, delimiter=delim)
            headers = list(reader.fieldnames or [])
            s_col, i_col = _resolve_columns(headers, smiles_col, id_col)
            if not s_col:
                raise ValueError(f"SMILES column not found in {headers}")

            for idx, row in enumerate(reader, start=1):
                if max_ligands is not None and idx > max_ligands:
                    break
                smi = (row.get(s_col) or "").strip()
                mol_id = (row.get(i_col) or f"LIG_{idx:05d}").strip() if i_col else f"LIG_{idx:05d}"
                safe_id = "".join(c if (c.isalnum() or c in "_-") else "_" for c in mol_id)
                out_file = out_root / f"{safe_id}.{fmt}"
                proc = subprocess.run(
                    [obabel, f"-:{smi}", f"-o{fmt}", "-O", str(out_file), "--gen3d", "-p", str(ph)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode == 0 and out_file.exists() and out_file.stat().st_size > 0:
                    prepared.append({"id": mol_id, "smiles": smi, "path": str(out_file.resolve())})
                else:
                    failed.append({"id": mol_id, "smiles": smi, "error": proc.stderr.strip()[:200]})

        manifest_path = out_root / "ligands_3d_manifest.json"
        manifest = {
            "backend": "openbabel",
            "ph": ph,
            "output_format": fmt,
            "prepared_count": len(prepared),
            "failed_count": len(failed),
            "ligands": prepared,
            "failed": failed[:20],
        }
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return {
            "backend": "openbabel",
            "output_dir": str(out_root.resolve()),
            "manifest_path": str(manifest_path.resolve()),
            "prepared_count": len(prepared),
            "failed_count": len(failed),
            "sample_ligands": prepared[:5],
        }

    raise ValueError(f"Unsupported ligand prep backend '{backend}'. Choose: auto, openbabel, ligprep.")
