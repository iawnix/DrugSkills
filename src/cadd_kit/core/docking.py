"""Multi-backend hierarchical molecular docking, batch HPC dispatch, funnel aggregation, and diversity selection."""

from __future__ import annotations

import csv
import glob
import heapq
import json
import math
import shlex
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

from cadd_kit.executors import JobStore, get_executor, load_profile
from cadd_kit.models import JobSpec


def _resolve_input_files(ligands_input: str) -> list[Path]:
    p = Path(ligands_input)
    if p.is_file() and p.name.endswith("manifest.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        if "shards" in data:
            return [Path(s["path"]) for s in data["shards"]]
        if "ligands" in data:
            return [Path(item["path"]) for item in data["ligands"]]
    if p.is_dir():
        files = sorted(
            [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in (".pdbqt", ".sdf", ".csv", ".smi", ".maegz")]
        )
        return files
    if p.is_file():
        return [p]
    matched = sorted(Path(m) for m in glob.glob(ligands_input))
    if matched:
        return matched
    raise FileNotFoundError(f"Could not resolve ligand inputs from: {ligands_input}")


def submit_docking_batch(
    backend: str,
    receptor_path: str,
    ligands_input: str,
    out_dir: str,
    center: list[float] | None = None,
    size: list[float] | None = None,
    precision: str = "SP",
    exhaustiveness: int = 8,
    num_modes: int = 9,
    ph: float = 7.0,
    num_stereoisomers: int = 1,
    run_ligprep: bool = False,
    max_ligands_per_job: int | None = None,
    resume: bool = True,
    profile_name: str = "local",
    dry_run: bool = False,
    resources_override: dict[str, Any] | None = None,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """Generate configs and submit a single or sharded docking batch across Glide, Vina, GNINA, or Smina."""
    b = backend.strip().lower()
    if b not in ("glide", "vina", "gnina", "smina"):
        raise ValueError(f"Unsupported docking backend '{backend}'. Choose: glide, vina, gnina, smina.")

    rec_path = Path(receptor_path)
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    input_files = _resolve_input_files(ligands_input)
    if not input_files:
        raise ValueError(f"No ligand files found under {ligands_input}")

    profile = load_profile(profile_name)
    executor = get_executor(profile)
    store = JobStore(state_dir=state_dir)

    warnings: list[str] = []
    effective_dry = dry_run
    tool_bin = profile.resolve_tool(b, b)
    if profile.scheduler == "local" and not dry_run and shutil.which(shlex.split(tool_bin)[0]) is None:
        effective_dry = True
        warnings.append(f"Docking binary '{tool_bin}' not found locally; generated runnable configs & scripts in dry_run mode.")

    submitted_jobs: list[dict[str, Any]] = []

    if b == "glide":
        prec = precision.upper()
        if prec not in ("HTVS", "SP", "XP"):
            raise ValueError(f"Glide precision must be HTVS, SP, or XP (got '{precision}').")
        ligprep_bin = profile.resolve_tool("ligprep", "ligprep")
        is_ssh = profile.scheduler == "ssh"
        for idx, shard in enumerate(input_files, start=1):
            sub_dir = out_root / f"shard_{idx:04d}"
            sub_dir.mkdir(parents=True, exist_ok=True)
            glide_in = sub_dir / f"glide_{prec.lower()}_{idx:04d}.in"

            if is_ssh:
                in_dir = sub_dir / "inputs"
                in_dir.mkdir(parents=True, exist_ok=True)
                if rec_path.exists():
                    shutil.copy2(rec_path, in_dir / rec_path.name)
                if shard.exists():
                    shutil.copy2(shard, in_dir / shard.name)
                grid_ref = f"./inputs/{rec_path.name}"
                shard_ref = f"./inputs/{shard.name}"
                maegz_ref = f"./ligprep_{idx:04d}.maegz"
                out_dir_ref = "."
                glide_in_ref = f"./{glide_in.name}"
            else:
                grid_ref = str(rec_path.resolve())
                shard_ref = str(shard.resolve())
                maegz_ref = str((sub_dir / f"ligprep_{idx:04d}.maegz").resolve())
                out_dir_ref = str(sub_dir.resolve())
                glide_in_ref = str(glide_in.resolve())

            lig_for_glide = shard_ref
            cmds: list[str] = []

            if run_ligprep or shard.suffix.lower() in (".csv", ".smi"):
                cmds.append(
                    f"{ligprep_bin} -epik -ph {ph} -ismi {shlex.quote(shard_ref)} "
                    f"-omae {shlex.quote(maegz_ref)} -s {num_stereoisomers} -LOCAL -WAIT"
                )
                lig_for_glide = maegz_ref

            glide_in_content = "\n".join([
                "FORCEFIELD   OPLS_2005",
                f"GRIDFILE   {grid_ref}",
                f"LIGANDFILE   {lig_for_glide}",
                f"PRECISION   {prec}",
                "NOSORT   FALSE",
                f"OUTPUTDIR   {out_dir_ref}",
            ]) + "\n"
            glide_in.write_text(glide_in_content, encoding="utf-8")
            cmds.append(f"{tool_bin} {shlex.quote(glide_in_ref)} -WAIT")
            # Export standardized docking_scores.csv from Glide's native CSV output for uniform funnel aggregation
            cmds.append(
                "python3 -c "
                + shlex.quote(
                    "import csv, glob, collections; "
                    "by_mol=collections.defaultdict(list); "
                    "[by_mol[(r.get('title') or r.get('s_m_title') or '').strip()].append(float(r['r_i_docking_score'])) "
                    "for fp in glob.glob('glide_*.csv') for r in csv.DictReader(open(fp, errors='ignore')) "
                    "if r.get('r_i_docking_score')]; "
                    "w=csv.writer(open('docking_scores.csv','w',newline='')); "
                    "w.writerow(['name','min_score','average_score','pose_count','backend']); "
                    "[w.writerow([k,f'{min(v):.4f}',f'{sum(v)/len(v):.4f}',len(v),'glide']) for k,v in by_mol.items() if k]"
                )
            )

            job_id = store.new_job_id(f"glide_{prec.lower()}_{idx:03d}")
            spec = JobSpec(
                name=f"glide_{prec}_{idx:03d}",
                kind="docking",
                backend="glide",
                workdir=str(sub_dir.resolve()),
                commands=cmds,
                profile_name=profile.name,
                resources_override=resources_override or {},
                inputs=[str(rec_path.resolve()), str(shard.resolve())],
                expected_outputs=[
                    str(sub_dir / f"glide_{prec.lower()}_{idx:04d}_pv.maegz"),
                    str(sub_dir / "docking_scores.csv"),
                ],
                metadata={"precision": prec, "shard_index": idx, "input_file": str(shard.resolve())},
            )
            rec = executor.submit(spec, job_id=job_id, dry_run=effective_dry)
            store.put(rec)
            submitted_jobs.append(rec.model_dump(mode="json"))
    else:
        # Open-source docking backends: vina / gnina / smina (with parallel job sharding, --cpu, resume, and GNINA CNN parsing)
        if not center or len(center) != 3 or not size or len(size) != 3:
            raise ValueError(f"Backend '{b}' requires center=[x,y,z] and size=[sx,sy,sz] (from extract_pocket_box).")
        cx, cy, cz = center
        sx, sy, sz = size

        is_ssh = profile.scheduler == "ssh"
        res_override = dict(resources_override or {})
        if b == "gnina" and "ngpus" not in res_override:
            res_override["ngpus"] = 1
        eff_ncpus = int(res_override.get("ncpus") or profile.resources.ncpus or 4)
        eff_ngpus = int(res_override.get("ngpus") if res_override.get("ngpus") is not None else (profile.resources.ngpus or 0))

        chunk_size = max_ligands_per_job if (max_ligands_per_job and max_ligands_per_job > 0) else len(input_files)
        ligand_chunks = [input_files[i : i + chunk_size] for i in range(0, len(input_files), chunk_size)]
        multi_shard = len(ligand_chunks) > 1

        for shard_idx, chunk in enumerate(ligand_chunks, start=1):
            job_dir = (out_root / f"shard_{shard_idx:04d}") if multi_shard else out_root
            job_dir.mkdir(parents=True, exist_ok=True)

            if is_ssh:
                inputs_dir = job_dir / "inputs"
                inputs_dir.mkdir(parents=True, exist_ok=True)
                staged_rec = inputs_dir / rec_path.name
                if rec_path.exists():
                    shutil.copy2(rec_path, staged_rec)
                rec_ref = f"./inputs/{rec_path.name}"
                staged_ligs: list[tuple[str, str, str]] = []
                for lig in chunk:
                    dst = inputs_dir / lig.name
                    if lig.exists():
                        shutil.copy2(lig, dst)
                    staged_ligs.append((lig.stem, f"./inputs/{lig.name}", lig.suffix or ".pdbqt"))
                cfg_ref = f"./{b}_box.cfg"
                poses_ref = "./poses"
                score_csv_ref = "./docking_scores.csv"
            else:
                rec_ref = str(rec_path.resolve())
                staged_ligs = [(lig.stem, str(lig.resolve()), lig.suffix or ".pdbqt") for lig in chunk]
                cfg_ref = str((job_dir / f"{b}_box.cfg").resolve())
                poses_ref = str((job_dir / "poses").resolve())
                score_csv_ref = str((job_dir / "docking_scores.csv").resolve())

            cfg_path = job_dir / f"{b}_box.cfg"
            cfg_lines = [
                f"receptor = {rec_ref}",
                f"center_x = {cx}",
                f"center_y = {cy}",
                f"center_z = {cz}",
                f"size_x = {sx}",
                f"size_y = {sy}",
                f"size_z = {sz}",
                f"exhaustiveness = {exhaustiveness}",
                f"num_modes = {num_modes}",
                f"cpu = {eff_ncpus}",
            ]
            if b == "gnina":
                cfg_lines.append("cnn_scoring = rescore")
                if eff_ngpus > 0:
                    cfg_lines.append("device = 0")
            cfg_path.write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")

            poses_dir = job_dir / "poses"
            poses_dir.mkdir(parents=True, exist_ok=True)
            scores_csv = job_dir / "docking_scores.csv"

            header = (
                "name,min_score,average_score,best_cnn_score,best_cnn_affinity,pose_count,backend"
                if b == "gnina"
                else "name,min_score,average_score,pose_count,backend"
            )
            runner_lines = [
                f"mkdir -p {shlex.quote(poses_ref)}",
                f"SCORE_CSV={shlex.quote(score_csv_ref)}",
                f'echo "{header}" > "${{SCORE_CSV}}"',
            ]
            extra_dock_prefix = 'CUDA_VISIBLE_DEVICES="" ' if (b == "gnina" and eff_ngpus == 0) else ""
            extra_dock_flag = "--no_gpu " if (b == "gnina" and eff_ngpus == 0) else ""
            for lig_name, lig_ref, lig_ext in staged_ligs:
                out_pose = f"{poses_ref}/{lig_name}_docked{lig_ext}"
                out_log = f"{poses_ref}/{lig_name}.log"
                dock_cmd = (
                    f"{extra_dock_prefix}{tool_bin} {extra_dock_flag}--config {shlex.quote(cfg_ref)} "
                    f"--ligand {shlex.quote(lig_ref)} "
                    f"--out {shlex.quote(out_pose)} > {shlex.quote(out_log)} 2>&1"
                )
                if resume:
                    runner_lines.append(
                        f"if [ ! -s {shlex.quote(out_pose)} ] || [ ! -s {shlex.quote(out_log)} ]; then {dock_cmd}; fi"
                    )
                else:
                    runner_lines.append(dock_cmd)

                if b == "gnina":
                    runner_lines.append(
                        "python3 -c "
                        + shlex.quote(
                            f"import re, pathlib; txt=pathlib.Path({out_log!r}).read_text(errors='ignore'); "
                            f"ms=list(re.finditer(r'^\\s*\\d+\\s+(-?\\d+\\.\\d+)\\s+(-?\\d+\\.\\d+)\\s+(-?\\d+\\.\\d+)\\s+(-?\\d+\\.\\d+)', txt, re.M)); "
                            f"aff=[float(m.group(1)) for m in ms]; cnn=[float(m.group(3)) for m in ms]; ca=[float(m.group(4)) for m in ms]; "
                            f"open({score_csv_ref!r},'a').write("
                            f"f'{lig_name},{{min(aff):.4f}},{{sum(aff)/len(aff):.4f}},{{max(cnn):.4f}},{{max(ca):.4f}},{{len(aff)}},gnina\\n' "
                            f"if aff else '{lig_name},nan,nan,nan,nan,0,gnina\\n')"
                        )
                    )
                else:
                    runner_lines.append(
                        "python3 -c "
                        + shlex.quote(
                            f"import re, pathlib; txt=pathlib.Path({out_log!r}).read_text(errors='ignore'); "
                            f"vals=[float(m.group(1)) for m in re.finditer(r'^\\s*\\d+\\s+(-?\\d+\\.\\d+)', txt, re.M)]; "
                            f"open({score_csv_ref!r},'a').write("
                            f"f'{lig_name},{{min(vals):.4f}},{{sum(vals)/len(vals):.4f}},{{len(vals)}},{b}\\n' "
                            f"if vals else '{lig_name},nan,nan,0,{b}\\n')"
                        )
                    )

            job_prefix = f"{b}_s{shard_idx:03d}" if multi_shard else f"{b}_batch"
            job_id = store.new_job_id(job_prefix)
            spec = JobSpec(
                name=f"{b}_{rec_path.stem}_{shard_idx:02d}" if multi_shard else f"{b}_{rec_path.stem}",
                kind="docking",
                backend=b,
                workdir=str(job_dir.resolve()),
                commands=runner_lines,
                profile_name=profile.name,
                resources_override=res_override,
                inputs=[str(rec_path.resolve()), str(cfg_path.resolve())],
                expected_outputs=[str(scores_csv.resolve())],
                metadata={
                    "shard_index": shard_idx,
                    "ligand_count": len(chunk),
                    "config_path": str(cfg_path.resolve()),
                },
            )
            rec = executor.submit(spec, job_id=job_id, dry_run=effective_dry)
            store.put(rec)
            submitted_jobs.append(rec.model_dump(mode="json"))

    batch_manifest = {
        "backend": b,
        "profile": profile.name,
        "scheduler": profile.scheduler,
        "receptor": str(rec_path.resolve()),
        "job_count": len(submitted_jobs),
        "jobs": submitted_jobs,
    }
    manifest_path = out_root / "docking_batch_manifest.json"
    manifest_path.write_text(json.dumps(batch_manifest, indent=2), encoding="utf-8")

    return {
        "batch_manifest_path": str(manifest_path.resolve()),
        "backend": b,
        "profile": profile.name,
        "job_count": len(submitted_jobs),
        "jobs": submitted_jobs,
        "warnings": warnings,
    }


def aggregate_screening_funnel(
    score_files: list[str],
    id_col: str | None = None,
    score_col: str = "average_score",
    min_score_col: str | None = "min_score",
    score_cutoffs: list[float] | None = None,
    top_k: int = 250,
    bin_width: float = 0.5,
    output_csv: str | None = None,
    xp_scores_csv: str | None = None,
    xp_id_col: str | None = None,
    xp_score_col: str | None = None,
) -> dict[str, Any]:
    """Stream-aggregate multi-file virtual screening scores (millions of rows) with cutoff counts, histogram, and SP->XP re-ranking."""
    resolved_files: list[Path] = []
    for item in score_files:
        matches = sorted(glob.glob(item))
        if matches:
            resolved_files.extend(Path(m) for m in matches)
        else:
            p = Path(item)
            if p.exists():
                resolved_files.append(p)
    if not resolved_files:
        raise FileNotFoundError(f"No score files matched: {score_files}")

    cutoffs = sorted(score_cutoffs if score_cutoffs is not None else [-8.0, -9.0, -9.5, -10.0], reverse=True)
    cutoff_counts = {str(c): 0 for c in cutoffs}
    histogram: dict[str, int] = defaultdict(int)

    # Max-heap (storing -score so worst of top_k is at heap[0]) for O(N log K) streaming top-K
    top_heap: list[tuple[float, str, dict[str, Any]]] = []
    total_rows = 0
    valid_rows = 0
    score_min = math.inf
    score_max = -math.inf
    score_sum = 0.0

    for fp in resolved_files:
        with open(fp, "r", encoding="utf-8", errors="replace", newline="") as fin:
            reader = csv.DictReader(fin)
            headers = list(reader.fieldnames or [])
            lower_map = {h.strip().lower(): h for h in headers}

            actual_id_col = id_col or lower_map.get("name") or lower_map.get("iaw_id") or lower_map.get("iawid") or lower_map.get("id") or headers[0]
            actual_score_col = lower_map.get(score_col.lower(), score_col)
            if actual_score_col not in headers:
                for cand in ("average_score", "glide_sp_ave", "score", "min_score", "affinity"):
                    if cand in lower_map:
                        actual_score_col = lower_map[cand]
                        break
            actual_min_col = lower_map.get((min_score_col or "").lower()) if min_score_col else None

            for row in reader:
                total_rows += 1
                try:
                    val = float(row.get(actual_score_col, ""))
                except (ValueError, TypeError):
                    continue
                if not math.isfinite(val):
                    continue
                valid_rows += 1
                if val < score_min:
                    score_min = val
                if val > score_max:
                    score_max = val
                score_sum += val

                for c in cutoffs:
                    if val <= c:
                        cutoff_counts[str(c)] += 1

                b_idx = math.floor(val / bin_width) * bin_width
                histogram[f"{b_idx:.1f}"] += 1

                mol_id = (row.get(actual_id_col) or f"row_{total_rows}").strip()
                entry = {
                    "id": mol_id,
                    "score": round(val, 4),
                    "min_score": round(float(row[actual_min_col]), 4) if (actual_min_col and row.get(actual_min_col)) else None,
                    "source_file": fp.name,
                }
                # Negative value so heapq keeps the smallest (most favorable) docking scores
                heap_item = (-val, mol_id, entry)
                if len(top_heap) < top_k:
                    heapq.heappush(top_heap, heap_item)
                elif -val > top_heap[0][0]:
                    heapq.heapreplace(top_heap, heap_item)

    top_hits = [item[2] for item in sorted(top_heap, key=lambda x: (-x[0], x[1]))]
    for rank, hit in enumerate(top_hits, start=1):
        hit["rank"] = rank

    # Optional SP -> XP re-ranking comparison
    rerank_summary: list[dict[str, Any]] = []
    if xp_scores_csv:
        xp_path = Path(xp_scores_csv)
        if not xp_path.exists():
            raise FileNotFoundError(f"XP scores file not found: {xp_scores_csv}")
        with open(xp_path, "r", encoding="utf-8", errors="replace", newline="") as fin:
            reader = csv.DictReader(fin)
            headers = list(reader.fieldnames or [])
            lower_map = {h.strip().lower(): h for h in headers}
            x_id = xp_id_col or lower_map.get("iaw_id") or lower_map.get("name") or lower_map.get("id") or headers[0]
            x_sc = xp_score_col or lower_map.get("glide_xp") or lower_map.get("xp_score") or lower_map.get("score")
            sp_sc = lower_map.get("glide_sp_ave") or lower_map.get("average_score")
            sp_rank_col = lower_map.get("sp_rank")
            cat_col = lower_map.get("chemdiv_catalog") or lower_map.get("catalog")

            xp_rows: list[dict[str, Any]] = []
            for row in reader:
                try:
                    xv = float(row.get(x_sc or "", ""))
                except (ValueError, TypeError):
                    continue
                xp_rows.append({
                    "id": (row.get(x_id) or "").strip(),
                    "catalog": (row.get(cat_col) or "").strip() if cat_col else "",
                    "xp_score": xv,
                    "sp_score": float(row[sp_sc]) if (sp_sc and row.get(sp_sc)) else None,
                    "sp_rank": int(row[sp_rank_col]) if (sp_rank_col and row.get(sp_rank_col)) else None,
                })
            xp_rows.sort(key=lambda r: r["xp_score"])
            # If sp_rank absent, infer from sp_score
            if xp_rows and all(r["sp_rank"] is None and r["sp_score"] is not None for r in xp_rows):
                by_sp = sorted(xp_rows, key=lambda r: r["sp_score"])
                sp_lookup = {r["id"]: i + 1 for i, r in enumerate(by_sp)}
                for r in xp_rows:
                    r["sp_rank"] = sp_lookup[r["id"]]

            for xp_rank, r in enumerate(xp_rows, start=1):
                delta = (r["sp_rank"] - xp_rank) if r["sp_rank"] is not None else None
                rerank_summary.append({
                    "id": r["id"],
                    "catalog": r["catalog"],
                    "sp_score": r["sp_score"],
                    "sp_rank": r["sp_rank"],
                    "xp_score": r["xp_score"],
                    "xp_rank": xp_rank,
                    "rank_gain": delta,
                })

    written_csv = None
    if output_csv:
        out_p = Path(output_csv)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="") as fout:
            w = csv.DictWriter(fout, fieldnames=["rank", "id", "score", "min_score", "source_file"])
            w.writeheader()
            w.writerows(top_hits)
        written_csv = str(out_p.resolve())

    sorted_hist = dict(sorted(histogram.items(), key=lambda kv: float(kv[0])))

    return {
        "files_processed": [str(f.resolve()) for f in resolved_files],
        "total_rows": total_rows,
        "valid_scored_rows": valid_rows,
        "score_stats": {
            "min": round(score_min, 4) if valid_rows else None,
            "max": round(score_max, 4) if valid_rows else None,
            "mean": round(score_sum / valid_rows, 4) if valid_rows else None,
        },
        "cutoff_counts": cutoff_counts,
        "histogram_bins": sorted_hist,
        "top_k_requested": top_k,
        "top_hits_preview": top_hits[:20],
        "output_csv": written_csv,
        "sp_vs_xp_reranking": rerank_summary,
    }


def _smiles_shingles(smiles: str, k: int = 3) -> set[str]:
    s = smiles.strip()
    if len(s) <= k:
        return {s}
    return {s[i : i + k] for i in range(len(s) - k + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def select_diverse_candidates(
    candidates_csv: str,
    smiles_col: str | None = None,
    id_col: str | None = None,
    score_col: str | None = None,
    top_n: int = 16,
    similarity_threshold: float = 0.70,
    output_csv: str | None = None,
) -> dict[str, Any]:
    """Score-prioritized greedy diversity selection (RDKit Morgan Tanimoto -> SMILES shingle Jaccard fallback)."""
    src = Path(candidates_csv)
    if not src.exists():
        raise FileNotFoundError(f"Candidates CSV not found: {candidates_csv}")

    with open(src, "r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin)
        headers = list(reader.fieldnames or [])
        lower_map = {h.strip().lower(): h for h in headers}
        s_col = smiles_col or lower_map.get("smiles") or lower_map.get("smile")
        i_col = id_col or lower_map.get("iaw_id") or lower_map.get("name") or lower_map.get("id") or headers[0]
        sc_col = score_col or lower_map.get("glide_xp") or lower_map.get("average_score") or lower_map.get("score")
        if not s_col:
            raise ValueError(f"SMILES column not found in {headers}")
        rows = list(reader)

    if sc_col:
        def _sort_key(r: dict[str, str]) -> float:
            try:
                return float(r.get(sc_col, "999"))
            except ValueError:
                return 999.0
        rows.sort(key=_sort_key)

    # Try RDKit fingerprints first
    use_rdkit = False
    fps: list[Any] = []
    try:
        from rdkit import Chem, DataStructs  # type: ignore
        from rdkit.Chem import AllChem  # type: ignore

        use_rdkit = True
        for r in rows:
            m = Chem.MolFromSmiles((r.get(s_col) or "").strip())
            fps.append(AllChem.GetMorganFingerprintAsBitVect(m, 2, nBits=2048) if m else None)
    except Exception:
        use_rdkit = False
        fps = [_smiles_shingles(r.get(s_col) or "") for r in rows]

    selected_indices: list[int] = []
    skipped_similar: list[dict[str, Any]] = []

    for idx, r in enumerate(rows):
        if len(selected_indices) >= top_n:
            break
        fp = fps[idx]
        if fp is None:
            continue
        max_sim = 0.0
        closest_id = None
        for sel_idx in selected_indices:
            if use_rdkit:
                sim = float(DataStructs.TanimotoSimilarity(fp, fps[sel_idx]))
            else:
                sim = _jaccard(fp, fps[sel_idx])
            if sim > max_sim:
                max_sim = sim
                closest_id = rows[sel_idx].get(i_col)
        if max_sim <= similarity_threshold:
            selected_indices.append(idx)
        else:
            skipped_similar.append({
                "id": r.get(i_col),
                "closest_selected": closest_id,
                "similarity": round(max_sim, 3),
            })

    selected_rows = [rows[i] for i in selected_indices]
    written = None
    if output_csv:
        out_p = Path(output_csv)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="") as fout:
            w = csv.DictWriter(fout, fieldnames=headers)
            w.writeheader()
            w.writerows(selected_rows)
        written = str(out_p.resolve())

    return {
        "input_count": len(rows),
        "selected_count": len(selected_rows),
        "similarity_backend": "rdkit_morgan_tanimoto" if use_rdkit else "smiles_shingle_jaccard",
        "similarity_threshold": similarity_threshold,
        "selected_ids": [r.get(i_col) for r in selected_rows],
        "skipped_due_to_similarity": skipped_similar[:20],
        "output_csv": written,
    }


def _normalize_element(atom_name: str, elem_field: str) -> str:
    raw = (elem_field or "").strip()
    if raw:
        # Handle AutoDock PDBQT atom types: OA -> O, NA -> N, HD -> H, A -> C, SA -> S
        up = raw.upper()
        if up in ("HD", "H"):
            return "H"
        if up in ("A", "C"):
            return "C"
        if up in ("OA", "O"):
            return "O"
        if up in ("NA", "N"):
            return "N"
        if up in ("SA", "S"):
            return "S"
        if up in ("CL", "BR", "SI", "MG", "ZN", "FE", "CA"):
            return up[:1] + up[1:].lower()
        return up[0]
    letters = "".join(c for c in atom_name if c.isalpha()).upper()
    if letters.startswith(("CL", "BR")):
        return letters[:2].title()
    return letters[:1] or "C"


def _parse_heavy_atom_models(path: Path) -> list[dict[str, Any]]:
    """Parse heavy atoms (element, x, y, z) per MODEL from PDB, PDBQT, or SDF."""
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8", errors="replace")
    models: list[dict[str, Any]] = []

    if suffix == ".sdf":
        blocks = [b for b in text.split("$$$$") if b.strip()]
        for idx, blk in enumerate(blocks, start=1):
            lines = blk.splitlines()
            if len(lines) < 4:
                continue
            try:
                natoms = int(lines[3][:3].strip())
            except ValueError:
                continue
            atoms = []
            for al in lines[4 : 4 + natoms]:
                parts = al.split()
                if len(parts) < 4:
                    continue
                x, y, z, elem = float(parts[0]), float(parts[1]), float(parts[2]), parts[3].strip().upper()
                if elem != "H":
                    atoms.append((elem, x, y, z))
            models.append({"mode": idx, "affinity": None, "cnn_score": None, "cnn_affinity": None, "atoms": atoms})
        return models

    # PDB / PDBQT multi-model parser
    cur_atoms: list[tuple[str, float, float, float]] = []
    cur_mode = 1
    cur_aff: float | None = None
    cur_cnn: float | None = None
    cur_cnn_aff: float | None = None
    saw_model = False

    def _flush() -> None:
        if cur_atoms:
            models.append({
                "mode": cur_mode,
                "affinity": cur_aff,
                "cnn_score": cur_cnn,
                "cnn_affinity": cur_cnn_aff,
                "atoms": list(cur_atoms),
            })

    for line in text.splitlines():
        if line.startswith("MODEL"):
            if cur_atoms:
                _flush()
                cur_atoms.clear()
            saw_model = True
            parts = line.split()
            cur_mode = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else len(models) + 1
            cur_aff, cur_cnn, cur_cnn_aff = None, None, None
        elif line.startswith("ENDMDL"):
            _flush()
            cur_atoms.clear()
        elif line.startswith("REMARK VINA RESULT:"):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    cur_aff = float(parts[3])
                except ValueError:
                    pass
        elif "REMARK minimizedAffinity" in line:
            try:
                cur_aff = float(line.split()[-1])
            except ValueError:
                pass
        elif "REMARK CNNscore" in line:
            try:
                cur_cnn = float(line.split()[-1])
            except ValueError:
                pass
        elif "REMARK CNNaffinity" in line:
            try:
                cur_cnn_aff = float(line.split()[-1])
            except ValueError:
                pass
        elif line[:6].strip() in ("ATOM", "HETATM"):
            try:
                atom_name = line[12:16].strip()
                x = float(line[30:38].strip())
                y = float(line[38:46].strip())
                z = float(line[46:54].strip())
                elem_raw = line[76:79].strip() if len(line) >= 77 else ""
                elem = _normalize_element(atom_name, elem_raw)
                if elem != "H":
                    cur_atoms.append((elem, x, y, z))
            except ValueError:
                continue

    if cur_atoms and not saw_model:
        _flush()
    elif cur_atoms:
        _flush()
    return models


def _symmetry_aware_rmsd(
    ref_atoms: list[tuple[str, float, float, float]],
    pose_atoms: list[tuple[str, float, float, float]],
) -> float:
    """Compute element-matched permutation-invariant heavy-atom RMSD via optimal Hungarian assignment."""
    if not ref_atoms or not pose_atoms:
        raise ValueError("Empty heavy-atom set for RMSD calculation.")

    ref_by_el: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    pose_by_el: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for el, x, y, z in ref_atoms:
        ref_by_el[el].append((x, y, z))
    for el, x, y, z in pose_atoms:
        pose_by_el[el].append((x, y, z))

    if set(ref_by_el.keys()) != set(pose_by_el.keys()):
        raise ValueError(
            f"Heavy-atom element mismatch between reference ({dict((k, len(v)) for k, v in ref_by_el.items())}) "
            f"and docked pose ({dict((k, len(v)) for k, v in pose_by_el.items())})."
        )

    try:
        import numpy as np  # type: ignore
        from scipy.optimize import linear_sum_assignment  # type: ignore
        use_hungarian = True
    except Exception:
        use_hungarian = False

    sq_sum = 0.0
    n_total = 0
    for el, r_coords in ref_by_el.items():
        p_coords = pose_by_el[el]
        if len(r_coords) != len(p_coords):
            raise ValueError(f"Atom count mismatch for element '{el}': ref={len(r_coords)}, pose={len(p_coords)}.")
        n = len(r_coords)
        n_total += n
        if use_hungarian:
            r_arr = np.array(r_coords, dtype=float)
            p_arr = np.array(p_coords, dtype=float)
            diff = r_arr[:, None, :] - p_arr[None, :, :]
            cost = np.sum(diff * diff, axis=-1)
            row_ind, col_ind = linear_sum_assignment(cost)
            sq_sum += float(cost[row_ind, col_ind].sum())
        else:
            used = set()
            for rx, ry, rz in r_coords:
                best_j, best_d2 = -1, math.inf
                for j, (px, py, pz) in enumerate(p_coords):
                    if j in used:
                        continue
                    d2 = (rx - px) ** 2 + (ry - py) ** 2 + (rz - pz) ** 2
                    if d2 < best_d2:
                        best_d2, best_j = d2, j
                used.add(best_j)
                sq_sum += best_d2

    return round(math.sqrt(sq_sum / n_total), 3)


def evaluate_redocking_rmsd(
    reference_ligand_path: str,
    docked_poses_path: str,
    rmsd_threshold_A: float = 2.0,
) -> dict[str, Any]:
    """Compute symmetry- & atom-order-invariant heavy-atom RMSD between native reference ligand and docked poses."""
    ref_p = Path(reference_ligand_path)
    pose_p = Path(docked_poses_path)
    if not ref_p.exists():
        raise FileNotFoundError(f"Reference ligand not found: {reference_ligand_path}")
    if not pose_p.exists():
        raise FileNotFoundError(f"Docked poses file not found: {docked_poses_path}")

    ref_models = _parse_heavy_atom_models(ref_p)
    pose_models = _parse_heavy_atom_models(pose_p)
    if not ref_models:
        raise ValueError(f"No heavy atoms parsed from reference ligand: {reference_ligand_path}")
    if not pose_models:
        raise ValueError(f"No docked poses parsed from: {docked_poses_path}")

    ref_atoms = ref_models[0]["atoms"]
    evaluated: list[dict[str, Any]] = []
    for pm in pose_models:
        rmsd = _symmetry_aware_rmsd(ref_atoms, pm["atoms"])
        evaluated.append({
            "mode": pm["mode"],
            "rmsd_A": rmsd,
            "affinity_kcal_mol": pm["affinity"],
            "cnn_score": pm["cnn_score"],
            "cnn_affinity": pm["cnn_affinity"],
        })

    top1 = evaluated[0]
    best = min(evaluated, key=lambda x: x["rmsd_A"])
    return {
        "reference_path": str(ref_p.resolve()),
        "docked_poses_path": str(pose_p.resolve()),
        "heavy_atom_count": len(ref_atoms),
        "pose_count": len(evaluated),
        "rmsd_threshold_A": rmsd_threshold_A,
        "top1_rmsd_A": top1["rmsd_A"],
        "top1_affinity_kcal_mol": top1["affinity_kcal_mol"],
        "top1_passed": top1["rmsd_A"] <= rmsd_threshold_A,
        "best_rmsd_A": best["rmsd_A"],
        "best_rmsd_mode": best["mode"],
        "any_pose_passed": best["rmsd_A"] <= rmsd_threshold_A,
        "modes": evaluated,
    }
