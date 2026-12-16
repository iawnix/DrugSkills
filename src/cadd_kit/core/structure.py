"""Structure preparation, PDB quality auditing, pocket box extraction, and AlphaFold3/Boltz/ColabFold dispatch."""

from __future__ import annotations

import json
import math
import shlex
import shutil
import subprocess
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from cadd_kit.executors import JobStore, get_executor, load_profile
from cadd_kit.models import JobSpec

STANDARD_AA = {
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE",
    "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL",
    "HID", "HIE", "HIP", "CYX", "ASH", "GLH", "MSE", "SEC", "PYL",
}
WATER_RESNAMES = {"HOH", "WAT", "TIP3", "SOL", "DOD"}
ION_RESNAMES = {"NA", "CL", "K", "MG", "CA", "ZN", "FE", "MN", "CU", "CO", "NI", "SO4", "PO4"}
KNOWN_COFACTORS = {
    "IHP": "Inositol hexakisphosphate / InsP5-family cofactor",
    "IP5": "Inositol pentakisphosphate (InsP5)",
    "ATP": "Adenosine triphosphate",
    "ADP": "Adenosine diphosphate",
    "AMP": "Adenosine monophosphate",
    "GTP": "Guanosine triphosphate",
    "GDP": "Guanosine diphosphate",
    "NAD": "Nicotinamide adenine dinucleotide",
    "NAP": "NADP+",
    "FAD": "Flavin adenine dinucleotide",
    "HEM": "Heme group",
    "SAM": "S-Adenosylmethionine",
    "SAH": "S-Adenosylhomocysteine",
    "PLP": "Pyridoxal-5'-phosphate",
    "FMN": "Flavin mononucleotide",
}


def _parse_pdb_atoms(pdb_path: Path) -> list[dict[str, Any]]:
    atoms: list[dict[str, Any]] = []
    with open(pdb_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            rec = line[:6].strip()
            if rec not in ("ATOM", "HETATM"):
                continue
            try:
                serial = int(line[6:11].strip() or "0")
                atom_name = line[12:16].strip()
                altloc = line[16:17].strip()
                resname = line[17:20].strip().upper()
                chain = line[21:22].strip() or "_"
                resseq = int(line[22:26].strip())
                icode = line[26:27].strip()
                x = float(line[30:38].strip())
                y = float(line[38:46].strip())
                z = float(line[46:54].strip())
                element = line[76:78].strip().upper() if len(line) >= 78 else ""
                if not element:
                    element = "".join(c for c in atom_name if c.isalpha())[:1].upper()
                atoms.append({
                    "record": rec,
                    "serial": serial,
                    "atom_name": atom_name,
                    "altloc": altloc,
                    "resname": resname,
                    "chain": chain,
                    "resseq": resseq,
                    "icode": icode,
                    "x": x,
                    "y": y,
                    "z": z,
                    "element": element,
                    "raw_line": line,
                })
            except ValueError:
                continue
    return atoms


def fetch_pdb(pdb_id: str, out_dir: str, fmt: str = "pdb", overwrite: bool = False) -> dict[str, Any]:
    """Download a structure from RCSB PDB (pdb or cif) with local caching."""
    code = pdb_id.strip().upper()
    if len(code) != 4 or not code.isalnum():
        raise ValueError(f"Invalid 4-character PDB ID: '{pdb_id}'")
    ext = "cif" if fmt.lower() in ("cif", "mmcif") else "pdb"
    out_path = Path(out_dir) / f"{code}.{ext}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and not overwrite:
        return {"pdb_id": code, "path": str(out_path), "cached": True, "size_bytes": out_path.stat().st_size}

    url = f"https://files.rcsb.org/download/{code}.{ext}"
    urllib.request.urlretrieve(url, out_path)
    return {"pdb_id": code, "path": str(out_path), "cached": False, "size_bytes": out_path.stat().st_size}


def audit_structure(pdb_path: str, peptide_bond_cutoff: float = 2.5) -> dict[str, Any]:
    """Audit a PDB/PDBQT structure for chains, missing loops, cofactors, ligands, and hydrogens."""
    p = Path(pdb_path)
    if not p.exists():
        raise FileNotFoundError(f"Structure file not found: {pdb_path}")

    atoms = _parse_pdb_atoms(p)
    if not atoms:
        raise ValueError(f"No ATOM/HETATM records parsed from {pdb_path}")

    chain_residues: dict[str, dict[int, str]] = defaultdict(dict)
    chain_ca_coords: dict[str, dict[int, tuple[float, float, float]]] = defaultdict(dict)
    chain_c_coords: dict[str, dict[int, tuple[float, float, float]]] = defaultdict(dict)
    chain_n_coords: dict[str, dict[int, tuple[float, float, float]]] = defaultdict(dict)
    non_protein: dict[tuple[str, str, int], int] = defaultdict(int)
    water_count = 0
    ion_list: list[str] = []
    altlocs: set[str] = set()
    hydrogen_count = 0

    for a in atoms:
        if a["altloc"]:
            altlocs.add(a["altloc"])
        if a["element"] == "H" or a["atom_name"].startswith("H"):
            hydrogen_count += 1

        res = a["resname"]
        ch = a["chain"]
        rseq = a["resseq"]
        if res in STANDARD_AA:
            chain_residues[ch][rseq] = res
            if a["atom_name"] == "CA":
                chain_ca_coords[ch][rseq] = (a["x"], a["y"], a["z"])
            elif a["atom_name"] == "C":
                chain_c_coords[ch][rseq] = (a["x"], a["y"], a["z"])
            elif a["atom_name"] == "N":
                chain_n_coords[ch][rseq] = (a["x"], a["y"], a["z"])
        elif res in WATER_RESNAMES:
            water_count += 1
        elif res in ION_RESNAMES:
            ion_list.append(f"{res}:{ch}:{rseq}")
        else:
            non_protein[(res, ch, rseq)] += 1

    chains_summary: list[dict[str, Any]] = []
    missing_loops: list[dict[str, Any]] = []
    geometry_breaks: list[dict[str, Any]] = []

    for ch, res_map in sorted(chain_residues.items()):
        rseqs = sorted(res_map.keys())
        chains_summary.append({
            "chain": ch,
            "residue_count": len(rseqs),
            "start_resseq": rseqs[0],
            "end_resseq": rseqs[-1],
        })
        for prev_r, next_r in zip(rseqs, rseqs[1:]):
            if next_r - prev_r > 1:
                missing_loops.append({
                    "chain": ch,
                    "missing_start": prev_r + 1,
                    "missing_end": next_r - 1,
                    "missing_length": next_r - prev_r - 1,
                    "flanking": f"{res_map[prev_r]}{prev_r}-{res_map[next_r]}{next_r}",
                })
            elif prev_r in chain_c_coords[ch] and next_r in chain_n_coords[ch]:
                c_xyz = chain_c_coords[ch][prev_r]
                n_xyz = chain_n_coords[ch][next_r]
                dist = math.dist(c_xyz, n_xyz)
                if dist > peptide_bond_cutoff:
                    geometry_breaks.append({
                        "chain": ch,
                        "between": f"{res_map[prev_r]}{prev_r}-{res_map[next_r]}{next_r}",
                        "c_n_distance_A": round(dist, 2),
                    })

    ligands: list[dict[str, Any]] = []
    cofactors_detected: list[dict[str, Any]] = []
    for (res, ch, rseq), natoms in sorted(non_protein.items()):
        entry = {
            "resname": res,
            "chain": ch,
            "resseq": rseq,
            "atom_count": natoms,
            "known_cofactor": KNOWN_COFACTORS.get(res),
        }
        ligands.append(entry)
        if res in KNOWN_COFACTORS:
            cofactors_detected.append(entry)

    warnings: list[str] = []
    if missing_loops:
        warnings.append(
            f"Detected {len(missing_loops)} missing loop segment(s); inspect before grid generation or repair with AlphaFold/Boltz/Modeller."
        )
    if geometry_breaks:
        warnings.append(
            f"Detected {len(geometry_breaks)} peptide-bond break(s) (> {peptide_bond_cutoff} A); check for chain breaks or concatenated multi-chain numbering."
        )
    if altlocs:
        warnings.append(f"Alternate atom locations present ({sorted(altlocs)}); keep highest occupancy before docking.")
    if hydrogen_count == 0:
        warnings.append("Structure contains no hydrogens; run protonation at target pH before docking.")

    return {
        "path": str(p.resolve()),
        "total_atoms": len(atoms),
        "hydrogen_atoms": hydrogen_count,
        "has_hydrogens": hydrogen_count > 0,
        "water_atoms": water_count,
        "ions_count": len(set(ion_list)),
        "altlocs": sorted(altlocs),
        "protein_chains": chains_summary,
        "missing_loops": missing_loops,
        "geometry_breaks": geometry_breaks,
        "ligands_and_heteroatoms": ligands,
        "cofactors_detected": cofactors_detected,
        "warnings": warnings,
    }


def extract_pocket_box(
    pdb_path: str,
    ligand_resname: str | None = None,
    chain: str | None = None,
    residue_ids: list[int] | None = None,
    padding: float = 6.0,
    min_size: float = 20.0,
    glide_inner_size: float = 10.0,
    contact_cutoff: float = 5.0,
    extract_ligand_path: str | None = None,
) -> dict[str, Any]:
    """Compute docking grid center and box dimensions from a reference ligand or residue list."""
    p = Path(pdb_path)
    atoms = _parse_pdb_atoms(p)
    if not atoms:
        raise ValueError(f"No atoms parsed from {pdb_path}")

    target_atoms: list[dict[str, Any]] = []
    if ligand_resname:
        target_res = ligand_resname.strip().upper()
        for a in atoms:
            if a["resname"] == target_res and (chain is None or a["chain"] == chain):
                target_atoms.append(a)
    elif residue_ids:
        id_set = set(residue_ids)
        for a in atoms:
            if a["resseq"] in id_set and (chain is None or a["chain"] == chain):
                target_atoms.append(a)
    else:
        # Auto-pick largest non-water, non-ion, non-standard-AA heteroatom residue
        groups: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
        for a in atoms:
            if a["resname"] not in STANDARD_AA and a["resname"] not in WATER_RESNAMES and a["resname"] not in ION_RESNAMES:
                groups[(a["resname"], a["chain"], a["resseq"])].append(a)
        if not groups:
            raise ValueError("No reference ligand found automatically; specify ligand_resname or residue_ids.")
        best_key = max(groups.keys(), key=lambda k: len(groups[k]))
        ligand_resname = best_key[0]
        target_atoms = groups[best_key]

    if not target_atoms:
        raise ValueError(f"No atoms matched selection (ligand_resname={ligand_resname}, residue_ids={residue_ids}, chain={chain}).")

    xs = [a["x"] for a in target_atoms]
    ys = [a["y"] for a in target_atoms]
    zs = [a["z"] for a in target_atoms]

    cx = (min(xs) + max(xs)) / 2.0
    cy = (min(ys) + max(ys)) / 2.0
    cz = (min(zs) + max(zs)) / 2.0

    sx = max(min_size, (max(xs) - min(xs)) + 2.0 * padding)
    sy = max(min_size, (max(ys) - min(ys)) + 2.0 * padding)
    sz = max(min_size, (max(zs) - min(zs)) + 2.0 * padding)

    # Identify protein pocket residues within contact_cutoff of any target heavy atom
    target_heavy = [(a["x"], a["y"], a["z"]) for a in target_atoms if a["element"] != "H"] or list(zip(xs, ys, zs))
    pocket_residues: set[tuple[str, int, str]] = set()
    cutoff_sq = contact_cutoff * contact_cutoff
    for a in atoms:
        if a["resname"] not in STANDARD_AA or a["element"] == "H":
            continue
        ax, ay, az = a["x"], a["y"], a["z"]
        for tx, ty, tz in target_heavy:
            dx, dy, dz = ax - tx, ay - ty, az - tz
            if dx * dx + dy * dy + dz * dz <= cutoff_sq:
                pocket_residues.add((a["chain"], a["resseq"], a["resname"]))
                break

    extracted_path = None
    if extract_ligand_path:
        out_lig = Path(extract_ligand_path)
        out_lig.parent.mkdir(parents=True, exist_ok=True)
        out_lig.write_text("".join(a["raw_line"] for a in target_atoms) + "END\n", encoding="utf-8")
        extracted_path = str(out_lig.resolve())

    return {
        "source_structure": str(p.resolve()),
        "selection": {
            "ligand_resname": ligand_resname,
            "chain": chain,
            "residue_ids": residue_ids,
            "matched_atoms": len(target_atoms),
        },
        "center": {"x": round(cx, 3), "y": round(cy, 3), "z": round(cz, 3)},
        "size": {"x": round(sx, 3), "y": round(sy, 3), "z": round(sz, 3)},
        "glide_inner_box": {"x": glide_inner_size, "y": glide_inner_size, "z": glide_inner_size},
        "pocket_residues": [f"{res}{rseq}:{ch}" for ch, rseq, res in sorted(pocket_residues)],
        "pocket_residue_count": len(pocket_residues),
        "extracted_ligand_path": extracted_path,
    }


def prepare_receptor(
    pdb_path: str,
    out_path: str,
    keep_chains: list[str] | None = None,
    keep_resnames: list[str] | None = None,
    exclude_resnames: list[str] | None = None,
    remove_waters: bool = True,
    add_hydrogens_ph: float | None = 7.0,
    output_format: str = "pdbqt",
) -> dict[str, Any]:
    """Clean a receptor PDB (preserving optional cofactors/degron chains) and optionally convert to PDBQT via OpenBabel."""
    src = Path(pdb_path)
    if not src.exists():
        raise FileNotFoundError(f"Receptor PDB not found: {pdb_path}")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    clean_pdb = out.with_suffix(".clean.pdb") if output_format.lower() != "pdb" else out

    keep_chain_set = set(keep_chains) if keep_chains else None
    keep_res_set = {r.upper() for r in (keep_resnames or [])}
    exclude_res_set = {r.upper() for r in (exclude_resnames or [])}

    kept_lines: list[str] = []
    removed_res: set[str] = set()
    kept_atoms = 0

    with open(src, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            rec = line[:6].strip()
            if rec in ("ATOM", "HETATM"):
                altloc = line[16:17].strip()
                if altloc not in ("", "A", "1"):
                    continue
                resname = line[17:20].strip().upper()
                chain = line[21:22].strip() or "_"
                if keep_chain_set is not None and chain not in keep_chain_set:
                    continue
                if resname in exclude_res_set:
                    removed_res.add(resname)
                    continue
                if remove_waters and resname in WATER_RESNAMES:
                    removed_res.add(resname)
                    continue
                if resname not in STANDARD_AA and resname not in keep_res_set:
                    removed_res.add(resname)
                    continue
                kept_lines.append(line)
                kept_atoms += 1
            elif rec == "TER":
                kept_lines.append(line)

    clean_pdb.write_text("".join(kept_lines) + "END\n", encoding="utf-8")

    backend_used = "pure_python"
    warnings: list[str] = []
    final_path = clean_pdb

    fmt = output_format.lower()
    if fmt == "pdbqt":
        obabel = shutil.which("obabel")
        if not obabel:
            warnings.append("OpenBabel (obabel) not found; returning cleaned PDB instead of PDBQT.")
        else:
            cmd = [obabel, "-ipdb", str(clean_pdb), "-opdbqt", "-O", str(out), "-xr"]
            if add_hydrogens_ph is not None:
                cmd.extend(["-p", str(add_hydrogens_ph)])
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
                raise RuntimeError(f"OpenBabel receptor conversion failed: {proc.stderr.strip()}")
            backend_used = "openbabel"
            final_path = out
    elif fmt == "pdb" and add_hydrogens_ph is not None:
        obabel = shutil.which("obabel")
        if obabel:
            tmp_h = out.with_suffix(".protonated.pdb")
            cmd = [obabel, "-ipdb", str(clean_pdb), "-opdb", "-O", str(tmp_h), "-p", str(add_hydrogens_ph)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode == 0 and tmp_h.exists():
                tmp_h.replace(out)
                backend_used = "openbabel"
                final_path = out

    return {
        "source_pdb": str(src.resolve()),
        "cleaned_pdb": str(clean_pdb.resolve()),
        "output_path": str(final_path.resolve()),
        "output_format": final_path.suffix.lstrip("."),
        "kept_atoms": kept_atoms,
        "removed_resnames": sorted(removed_res),
        "kept_cofactors": sorted(keep_res_set),
        "backend_used": backend_used,
        "warnings": warnings,
    }


def submit_structure_prediction(
    backend: str,
    name: str,
    protein_sequences: list[dict[str, str]],
    out_dir: str,
    ligands: list[dict[str, str]] | None = None,
    profile_name: str = "local",
    dry_run: bool = False,
    num_seeds: int = 1,
    use_msa_server: bool = True,
    extra_args: list[str] | None = None,
    resources_override: dict[str, Any] | None = None,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """Generate official AlphaFold3 / Boltz / ColabFold input specs and dispatch via ClusterProfile."""
    backend_l = backend.strip().lower()
    if backend_l not in ("alphafold3", "boltz", "colabfold"):
        raise ValueError(f"Unsupported structure prediction backend '{backend}'. Choose: alphafold3, boltz, colabfold.")

    workdir = Path(out_dir) / name
    workdir.mkdir(parents=True, exist_ok=True)
    profile = load_profile(profile_name)
    executor = get_executor(profile)
    store = JobStore(state_dir=state_dir)
    job_id = store.new_job_id(f"{backend_l}_{name}")

    input_file: Path
    commands: list[str]
    expected_outputs: list[str]
    extra = " ".join(shlex.quote(a) for a in (extra_args or []))

    if backend_l == "alphafold3":
        # Official AlphaFold 3 JSON input schema (dialect: alphafold3, version: 1)
        seq_entries: list[dict[str, Any]] = []
        for idx, prot in enumerate(protein_sequences):
            chain_id = prot.get("id") or chr(ord("A") + idx)
            seq_entries.append({"protein": {"id": chain_id, "sequence": prot["sequence"].strip().upper()}})
        for idx, lig in enumerate(ligands or []):
            lig_id = lig.get("id") or chr(ord("L") + idx)
            if "smiles" in lig:
                seq_entries.append({"ligand": {"id": lig_id, "smiles": lig["smiles"].strip()}})
            elif "ccd" in lig:
                seq_entries.append({"ligand": {"id": lig_id, "ccdCodes": [lig["ccd"].strip().upper()]}})

        af3_payload = {
            "name": name,
            "modelSeeds": list(range(1, max(1, num_seeds) + 1)),
            "sequences": seq_entries,
            "dialect": "alphafold3",
            "version": 1,
        }
        input_file = workdir / f"{name}_af3_input.json"
        input_file.write_text(json.dumps(af3_payload, indent=2), encoding="utf-8")
        af3_cmd = profile.resolve_tool("alphafold3", "python3 run_alphafold.py")
        # Use relative paths when staging over SSH so the remote compute node finds synced files
        if profile.scheduler == "ssh":
            json_arg = f"./{input_file.name}"
            out_arg = "./af3_out"
        else:
            json_arg = str(input_file.resolve())
            out_arg = str((workdir / "af3_out").resolve())
        model_dir = profile.env.get("AF3_MODEL_DIR")
        db_dir = profile.env.get("AF3_DB_DIR")
        dir_flags = []
        if model_dir:
            dir_flags.append(f"--model_dir={shlex.quote(model_dir)}")
        if db_dir:
            dir_flags.append(f"--db_dir={shlex.quote(db_dir)}")
        flags_str = " ".join(dir_flags)
        af3_out = workdir / "af3_out"
        commands = [
            f"mkdir -p {shlex.quote(out_arg)}",
            f"{af3_cmd} --json_path={shlex.quote(json_arg)} --output_dir={shlex.quote(out_arg)} {flags_str} {extra}".strip(),
        ]
        expected_outputs = [str(af3_out / name.lower() / f"{name.lower()}_model.cif")]

    elif backend_l == "boltz":
        # Official Boltz-1 / Boltz-2 YAML input schema
        seq_entries = []
        for idx, prot in enumerate(protein_sequences):
            chain_id = prot.get("id") or chr(ord("A") + idx)
            seq_entries.append({"protein": {"id": chain_id, "sequence": prot["sequence"].strip().upper()}})
        for idx, lig in enumerate(ligands or []):
            lig_id = lig.get("id") or chr(ord("L") + idx)
            if "smiles" in lig:
                seq_entries.append({"ligand": {"id": lig_id, "smiles": lig["smiles"].strip()}})
            elif "ccd" in lig:
                seq_entries.append({"ligand": {"id": lig_id, "ccd": lig["ccd"].strip().upper()}})

        boltz_payload = {"version": 1, "sequences": seq_entries}
        input_file = workdir / f"{name}_boltz.yaml"
        input_file.write_text(yaml.safe_dump(boltz_payload, sort_keys=False), encoding="utf-8")
        boltz_cmd = profile.resolve_tool("boltz", "boltz")
        boltz_out = workdir / "boltz_out"
        msa_flag = "--use_msa_server" if use_msa_server else ""
        commands = [
            f"mkdir -p {shlex.quote(str(boltz_out))}",
            f"{boltz_cmd} predict {shlex.quote(str(input_file))} --out_dir {shlex.quote(str(boltz_out))} --diffusion_samples {num_seeds} {msa_flag} {extra}".strip(),
        ]
        expected_outputs = [str(boltz_out / f"boltz_results_{name}_boltz" / "predictions")]

    else:
        # ColabFold multimer FASTA (`:`-separated chains)
        joined_seq = ":".join(p["sequence"].strip().upper() for p in protein_sequences)
        input_file = workdir / f"{name}.fasta"
        input_file.write_text(f">{name}\n{joined_seq}\n", encoding="utf-8")
        cf_cmd = profile.resolve_tool("colabfold", "colabfold_batch")
        cf_out = workdir / "colabfold_out"
        commands = [
            f"mkdir -p {shlex.quote(str(cf_out))}",
            f"{cf_cmd} {shlex.quote(str(input_file))} {shlex.quote(str(cf_out))} --num-seeds {num_seeds} {extra}".strip(),
        ]
        expected_outputs = [str(cf_out)]

    # Check if backend binary exists locally when running on local profile
    warnings: list[str] = []
    effective_dry_run = dry_run
    if profile.scheduler == "local" and not dry_run:
        first_bin = shlex.split(profile.resolve_tool(backend_l, backend_l))[0]
        if shutil.which(first_bin) is None:
            effective_dry_run = True
            warnings.append(
                f"Backend executable '{first_bin}' not found on local host; rendered input & runnable script in dry_run mode."
            )

    spec = JobSpec(
        name=f"{backend_l}_{name}",
        kind="structure_prediction",
        backend=backend_l,
        workdir=str(workdir.resolve()),
        commands=commands,
        profile_name=profile.name,
        resources_override={"ngpus": 1, **(resources_override or {})},
        inputs=[str(input_file.resolve())],
        expected_outputs=expected_outputs,
        metadata={"protein_chains": len(protein_sequences), "ligands": len(ligands or [])},
    )
    record = executor.submit(spec, job_id=job_id, dry_run=effective_dry_run)
    store.put(record)

    return {
        "job": record.model_dump(mode="json"),
        "input_spec_path": str(input_file.resolve()),
        "warnings": warnings,
    }
