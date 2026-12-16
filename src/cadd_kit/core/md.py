"""All-atom AMBER MD preparation, pipeline dispatch, Dual-Perspective MM-GBSA, output parsing, and ternary mechanistic classification."""

from __future__ import annotations

import csv
import json
import math
import re
import shlex
import shutil
from pathlib import Path
from typing import Any

from cadd_kit.executors import JobStore, get_executor, load_profile
from cadd_kit.models import JobSpec


def _render_min_inputs(restraint_mask_solute: str, restraint_mask_protein: str) -> dict[str, str]:
    min1 = f"""min1: restrain protein + ligand
 &cntrl
  imin = 1, maxcyc = 1000, ncyc = 500,
  ntb = 1, ntr = 1, cut = 12.0,
  restraint_wt = 50.0,
  restraintmask = '{restraint_mask_solute}',
 /
"""
    min2 = f"""min2: restrain protein backbone/heavy atoms, relax ligand & solvent
 &cntrl
  imin = 1, maxcyc = 4000, ncyc = 2000,
  ntb = 1, ntr = 1, cut = 12.0,
  restraint_wt = 10.0,
  restraintmask = '{restraint_mask_protein}',
 /
"""
    min3 = """min3: unrestrained minimization stage 1
 &cntrl
  imin = 1, maxcyc = 8000, ncyc = 4000,
  ntb = 1, ntr = 0, cut = 12.0,
 /
"""
    min4 = """min4: unrestrained minimization stage 2
 &cntrl
  imin = 1, maxcyc = 8000, ncyc = 4000,
  ntb = 1, ntr = 0, cut = 12.0,
 /
"""
    return {"min1.in": min1, "min2.in": min2, "min3.in": min3, "min4.in": min4}


def _render_heat_and_dens_inputs(ligand_mask: str | None, temp_k: float) -> dict[str, str]:
    restraint_block = (
        f"  ntr = 1, restraint_wt = 10.0,\n  restraintmask = '{ligand_mask}',"
        if ligand_mask
        else "  ntr = 0,"
    )
    heat = f"""heat: 100 ps NVT heating 0 -> {temp_k} K
 &cntrl
  imin = 0, irest = 0, ntx = 1,
  ntb = 1, ntp = 0, iwrap = 1,
  cut = 12.0, ntc = 2, ntf = 2,
  tempi = 0.0, temp0 = {temp_k},
  ntt = 3, gamma_ln = 1.0,
  nstlim = 100000, dt = 0.001,
  ntpr = 500, ntwx = 500, ntwr = 1000,
{restraint_block}
 /
 &wt TYPE='TEMP0', istep1=0, istep2=80000, value1=0.0, value2={temp_k} /
 &wt TYPE='TEMP0', istep1=80001, istep2=100000, value1={temp_k}, value2={temp_k} /
 &wt TYPE='END' /
"""
    files = {"heat.in": heat}
    restraints = [10.0, 5.0, 2.0, 0.0]
    for idx, wt in enumerate(restraints, start=1):
        rblock = (
            f"  ntr = 1, restraint_wt = {wt}, restraintmask = '{ligand_mask}',"
            if (wt > 0 and ligand_mask)
            else "  ntr = 0,"
        )
        files[f"dens{idx}.in"] = f"""dens{idx}: 50 ps NPT density equilibration stage {idx}
 &cntrl
  imin = 0, irest = 1, ntx = 5,
  ntb = 2, pres0 = 1.0, ntp = 1, taup = 2.0,
  iwrap = 1, cut = 10.0, ntc = 2, ntf = 2,
  tempi = {temp_k}, temp0 = {temp_k},
  ntt = 3, gamma_ln = 1.0,
  nstlim = 25000, dt = 0.002,
  ntpr = 1000, ntwx = 1000, ntwr = 1000,
{rblock}
 /
"""
    return files


def _render_prod_input(production_ns: float, ensemble: str, temp_k: float, cutoff: float, save_ps: float) -> str:
    dt_ps = 0.002
    nstlim = int(round((production_ns * 1000.0) / dt_ps))
    ntwx = max(1, int(round(save_ps / dt_ps)))
    ens = ensemble.upper()
    if ens == "NPT":
        ens_block = "  ntb = 2, ntp = 1, pres0 = 1.0, taup = 2.0,"
    elif ens == "NVT":
        ens_block = "  ntb = 1, ntp = 0,"
    else:
        raise ValueError(f"Ensemble must be 'NPT' or 'NVT' (got '{ensemble}').")

    return f"""prod_{int(production_ns)}ns_{ens}
 &cntrl
  ntxo = 1, ioutfm = 1,
  imin = 0, irest = 1, ntx = 5,
{ens_block}
  ntr = 0, iwrap = 1,
  cut = {cutoff}, ntc = 2, ntf = 2,
  tempi = {temp_k}, temp0 = {temp_k},
  ntt = 3, gamma_ln = 1.0,
  nstlim = {nstlim}, dt = {dt_ps},
  ntpr = {ntwx}, ntwx = {ntwx}, ntwr = {ntwx},
 /
"""


def prepare_md_system(
    name: str,
    receptor_pdb: str,
    out_dir: str,
    ligand_pdb: str | None = None,
    ligand_resname: str = "LIG",
    ligand_net_charge: int = 0,
    charge_method: str = "resp",
    cofactor_mol2: str | None = None,
    cofactor_frcmod: str | None = None,
    cofactor_resname: str | None = None,
    protein_res_range: str = "1-759",
    degron_res_range: str | None = "742-759",
    ligand_resnum: int | None = 760,
    water_model: str = "TIP3P",
    box_buffer: float = 20.0,
    production_ns: float = 200.0,
    ensemble: str = "NPT",
    temp_k: float = 300.0,
    cutoff: float = 12.0,
    save_ps: float = 10.0,
) -> dict[str, Any]:
    """Generate complete AMBER ff14SB/GAFF2/TIP3P system build, equilibration, and production input files (supporting optional InsP5 cofactor and NPT/NVT)."""
    rec = Path(receptor_pdb)
    if not rec.exists():
        raise FileNotFoundError(f"Receptor PDB not found: {receptor_pdb}")

    root = Path(out_dir) / name
    sbatch_dir = root / "inputs"
    sbatch_dir.mkdir(parents=True, exist_ok=True)

    artifacts: dict[str, str] = {}

    # Stage receptor into inputs/ so the system directory is 100% self-contained for both local & SSH runs
    staged_rec = sbatch_dir / rec.name
    if rec.resolve() != staged_rec.resolve():
        shutil.copy2(rec, staged_rec)
    rec_rel = f"inputs/{rec.name}"
    artifacts["staged_receptor_pdb"] = str(staged_rec.resolve())

    # 1. Ligand parameterization scripts (Gaussian 16 RESP or AM1-BCC)
    param_commands: list[str] = []
    if ligand_pdb:
        lig = Path(ligand_pdb)
        if not lig.exists():
            raise FileNotFoundError(f"Ligand structure not found: {ligand_pdb}")
        staged_lig = sbatch_dir / lig.name
        if lig.resolve() != staged_lig.resolve():
            shutil.copy2(lig, staged_lig)
        lig_rel = f"inputs/{lig.name}"
        artifacts["staged_ligand_pdb"] = str(staged_lig.resolve())

        cm = charge_method.lower()
        if cm == "resp":
            # Generate Gaussian 16 RESP input template (B3LYP/6-31G* SMD water)
            gjf_path = sbatch_dir / f"{ligand_resname}_resp.gjf"
            gjf_text = (
                f"%nprocshared=16\n"
                f"%mem=32GB\n"
                f"%chk={ligand_resname}_resp.chk\n"
                f"#p opt b3lyp/6-31g* scrf=(smd,solvent=water) pop=mk iop(6/33=2,6/42=6)\n\n"
                f"{name} {ligand_resname} RESP optimization\n\n"
                f"{ligand_net_charge} 1\n"
                f"<!-- Populate XYZ coordinates from {lig.name} via antechamber -fo gcrt -->\n\n"
            )
            gjf_path.write_text(gjf_text, encoding="utf-8")
            artifacts["gaussian_resp_template"] = str(gjf_path.resolve())
            param_commands.extend([
                f"antechamber -i {shlex.quote(lig_rel)} -fi pdb -o inputs/{ligand_resname}_resp.gjf -fo gcrt -nc {ligand_net_charge} -gv 1 -ge inputs/{ligand_resname}.gesp",
                f"g16 inputs/{ligand_resname}_resp.gjf",
                f"antechamber -i inputs/{ligand_resname}_resp.log -fi gout -o inputs/{ligand_resname}.mol2 -fo mol2 -c resp -rn {ligand_resname} -at gaff2 -nc {ligand_net_charge}",
                f"parmchk2 -i inputs/{ligand_resname}.mol2 -f mol2 -o inputs/{ligand_resname}.frcmod -s gaff2",
            ])
        elif cm == "bcc":
            param_commands.extend([
                f"antechamber -i {shlex.quote(lig_rel)} -fi pdb -o inputs/{ligand_resname}.mol2 -fo mol2 -c bcc -rn {ligand_resname} -at gaff2 -nc {ligand_net_charge}",
                f"parmchk2 -i inputs/{ligand_resname}.mol2 -f mol2 -o inputs/{ligand_resname}.frcmod -s gaff2",
            ])
        else:
            raise ValueError(f"Unsupported charge_method '{charge_method}'. Choose 'resp' or 'bcc'.")

        param_sh = sbatch_dir / "01_param_ligand.sh"
        param_sh.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\ncd \"$(dirname \"$0\")/..\"\n" + "\n".join(param_commands) + "\n",
            encoding="utf-8",
        )
        param_sh.chmod(0o755)
        artifacts["ligand_param_script"] = str(param_sh.resolve())

    # 2. tleap.in (supports Apo, Holo, and Holo + Cofactor e.g. InsP5) using portable relative paths
    water_leap = "leaprc.water.tip3p" if water_model.upper() == "TIP3P" else "leaprc.water.opc"
    water_box = "TIP3PBOX" if water_model.upper() == "TIP3P" else "OPCBOX"
    tleap_lines = [
        "source leaprc.protein.ff14SB",
        "source leaprc.gaff2",
        f"source {water_leap}",
        f"rec = loadpdb {rec_rel}",
    ]
    combine_units = ["rec"]
    if ligand_pdb:
        tleap_lines.extend([
            f"loadamberparams inputs/{ligand_resname}.frcmod",
            f"lig = loadmol2 inputs/{ligand_resname}.mol2",
        ])
        combine_units.append("lig")
    if cofactor_mol2 and cofactor_frcmod:
        cof_tag = (cofactor_resname or "COF").upper()
        cof_m2_src = Path(cofactor_mol2)
        cof_fr_src = Path(cofactor_frcmod)
        if cof_m2_src.exists():
            staged_m2 = sbatch_dir / cof_m2_src.name
            if cof_m2_src.resolve() != staged_m2.resolve():
                shutil.copy2(cof_m2_src, staged_m2)
            cof_m2_ref = f"inputs/{cof_m2_src.name}"
        else:
            cof_m2_ref = cofactor_mol2
        if cof_fr_src.exists():
            staged_fr = sbatch_dir / cof_fr_src.name
            if cof_fr_src.resolve() != staged_fr.resolve():
                shutil.copy2(cof_fr_src, staged_fr)
            cof_fr_ref = f"inputs/{cof_fr_src.name}"
        else:
            cof_fr_ref = cofactor_frcmod
        tleap_lines.extend([
            f"loadamberparams {cof_fr_ref}",
            f"cof = loadmol2 {cof_m2_ref}",
        ])
        combine_units.append("cof")
        artifacts["cofactor_included"] = cof_tag

    if len(combine_units) == 1:
        tleap_lines.append("complex = rec")
    else:
        tleap_lines.append(f"complex = combine {{{' '.join(combine_units)}}}")

    tleap_lines.extend([
        "savepdb complex complex_dry.pdb",
        "saveamberparm complex complex_dry.prmtop complex_dry.inpcrd",
        f"solvatebox complex {water_box} {box_buffer}",
        "addions complex Na+ 0",
        "addions complex Cl- 0",
        "savepdb complex model.pdb",
        "saveamberparm complex model.prmtop model.inpcrd",
        "quit",
    ])
    tleap_path = sbatch_dir / "tleap.in"
    tleap_path.write_text("\n".join(tleap_lines) + "\n", encoding="utf-8")
    artifacts["tleap_in"] = str(tleap_path.resolve())

    # 3. Minimization, Heating, Density Equilibration, Production MD inputs
    solute_mask = f":{protein_res_range},{ligand_resnum}" if (ligand_pdb and ligand_resnum) else f":{protein_res_range}"
    prot_mask = f":{protein_res_range}"
    lig_mask = f":{ligand_resnum}" if (ligand_pdb and ligand_resnum) else None

    all_in: dict[str, str] = {}
    all_in.update(_render_min_inputs(solute_mask, prot_mask))
    all_in.update(_render_heat_and_dens_inputs(lig_mask, temp_k))
    all_in["prod.in"] = _render_prod_input(production_ns, ensemble, temp_k, cutoff, save_ps)

    for fname, content in all_in.items():
        fp = sbatch_dir / fname
        fp.write_text(content, encoding="utf-8")
        artifacts[fname] = str(fp.resolve())

    # 4. cpptraj clash check & RMSD scripts
    check_traj = sbatch_dir / "check.traj"
    check_traj.write_text(
        "parm model.prmtop\n"
        "trajin dens/dens4/dens4out.rst\n"
        "check @* reportfile check.log\n"
        "go\n",
        encoding="utf-8",
    )
    rmsd_lines = [
        "parm model.prmtop",
        "trajin prod/prod.cdf",
        "autoimage",
        f"rms pro_bb :{protein_res_range}@CA,C,N,O first out rmsd_protein.dat",
    ]
    if degron_res_range:
        rmsd_lines.append(f"rms degron_bb :{degron_res_range}@CA,C,N,O first out rmsd_degron.dat")
    if ligand_pdb and ligand_resnum:
        rmsd_lines.append(f"rms lig_heavy :{ligand_resnum}&!@H= first nofit out rmsd_ligand.dat")
    rmsd_lines.append("go\n")
    rmsd_traj = sbatch_dir / "rmsd.cpptraj"
    rmsd_traj.write_text("\n".join(rmsd_lines), encoding="utf-8")
    artifacts["check_traj"] = str(check_traj.resolve())
    artifacts["rmsd_cpptraj"] = str(rmsd_traj.resolve())

    manifest = {
        "name": name,
        "workdir": str(root.resolve()),
        "inputs_dir": str(sbatch_dir.resolve()),
        "receptor_pdb": str(rec.resolve()),
        "ligand_pdb": str(Path(ligand_pdb).resolve()) if ligand_pdb else None,
        "ligand_resname": ligand_resname if ligand_pdb else None,
        "ligand_net_charge": ligand_net_charge,
        "charge_method": charge_method,
        "cofactor_resname": cofactor_resname,
        "ensemble": ensemble.upper(),
        "production_ns": production_ns,
        "water_model": water_model,
        "box_buffer_A": box_buffer,
        "protein_res_range": protein_res_range,
        "degron_res_range": degron_res_range,
        "ligand_resnum": ligand_resnum if ligand_pdb else None,
        "artifacts": artifacts,
    }
    manifest_path = root / "md_system_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {**manifest, "manifest_path": str(manifest_path.resolve())}


def submit_md_pipeline(
    system_dir: str,
    stage: str = "full",
    prmtop_path: str | None = None,
    restart_path: str | None = None,
    profile_name: str = "pbs_amber_gpu",
    dry_run: bool = False,
    resources_override: dict[str, Any] | None = None,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """Dispatch AMBER MD equilibration, production, or full pipeline via any ClusterProfile."""
    st = stage.strip().lower()
    if st not in ("equilibration", "production", "full"):
        raise ValueError(f"stage must be 'equilibration', 'production', or 'full' (got '{stage}').")

    root = Path(system_dir)
    inputs_dir = root / "inputs"
    if not inputs_dir.exists():
        raise FileNotFoundError(f"Expected AMBER inputs directory at {inputs_dir}. Run prepare_md_system first.")

    profile = load_profile(profile_name)
    executor = get_executor(profile)
    store = JobStore(state_dir=state_dir)
    job_id = store.new_job_id(f"amber_{st[:4]}_{root.name}")

    pmemd = profile.resolve_tool("pmemd_cuda", "pmemd.cuda")
    tleap = profile.resolve_tool("tleap", "tleap")
    cpptraj = profile.resolve_tool("cpptraj", "cpptraj")

    top = prmtop_path or "model.prmtop"
    cmds: list[str] = []
    expected_outputs: list[str] = []

    if st in ("equilibration", "full"):
        if not prmtop_path:
            cmds.append(f"{tleap} -f inputs/tleap.in")
        cmds.extend([
            "mkdir -p min/min1 min/min2 min/min3 min/min4 heat dens/dens1 dens/dens2 dens/dens3 dens/dens4",
            f"{pmemd} -O -i inputs/min1.in -p {top} -c model.inpcrd -ref model.inpcrd -r min/min1/min1out.rst -o min/min1/min1out.out -x min/min1/min1out.cdf",
            f"{pmemd} -O -i inputs/min2.in -p {top} -c min/min1/min1out.rst -ref min/min1/min1out.rst -r min/min2/min2out.rst -o min/min2/min2out.out -x min/min2/min2out.cdf",
            f"{pmemd} -O -i inputs/min3.in -p {top} -c min/min2/min2out.rst -ref min/min2/min2out.rst -r min/min3/min3out.rst -o min/min3/min3out.out -x min/min3/min3out.cdf",
            f"{pmemd} -O -i inputs/min4.in -p {top} -c min/min3/min3out.rst -ref min/min3/min3out.rst -r min/min4/min4out.rst -o min/min4/min4out.out -x min/min4/min4out.cdf",
            f"{pmemd} -O -i inputs/heat.in -p {top} -c min/min4/min4out.rst -ref min/min4/min4out.rst -r heat/heatout.rst -o heat/heatout.out -x heat/heatout.cdf",
            f"{pmemd} -O -i inputs/dens1.in -p {top} -c heat/heatout.rst -ref heat/heatout.rst -r dens/dens1/dens1out.rst -o dens/dens1/dens1out.out -x dens/dens1/dens1out.cdf",
            f"{pmemd} -O -i inputs/dens2.in -p {top} -c dens/dens1/dens1out.rst -ref dens/dens1/dens1out.rst -r dens/dens2/dens2out.rst -o dens/dens2/dens2out.out -x dens/dens2/dens2out.cdf",
            f"{pmemd} -O -i inputs/dens3.in -p {top} -c dens/dens2/dens2out.rst -ref dens/dens2/dens2out.rst -r dens/dens3/dens3out.rst -o dens/dens3/dens3out.out -x dens/dens3/dens3out.cdf",
            f"{pmemd} -O -i inputs/dens4.in -p {top} -c dens/dens3/dens3out.rst -ref dens/dens3/dens3out.rst -r dens/dens4/dens4out.rst -o dens/dens4/dens4out.out -x dens/dens4/dens4out.cdf",
            f"{cpptraj} -i inputs/check.traj",
        ])
        expected_outputs.append(str(root / "dens" / "dens4" / "dens4out.rst"))

    if st in ("production", "full"):
        rst = restart_path or "dens/dens4/dens4out.rst"
        cmds.extend([
            "mkdir -p prod",
            f"{pmemd} -O -i inputs/prod.in -p {top} -c {rst} -ref {rst} -r prod/prod.rst -o prod/prod.out -x prod/prod.cdf",
            f"{cpptraj} -i inputs/rmsd.cpptraj",
        ])
        expected_outputs.extend([
            str(root / "prod" / "prod.out"),
            str(root / "prod" / "prod.cdf"),
            str(root / "rmsd_protein.dat"),
        ])

    warnings: list[str] = []
    effective_dry = dry_run
    if profile.scheduler == "local" and not dry_run and shutil.which(shlex.split(pmemd)[0]) is None:
        effective_dry = True
        warnings.append(f"AMBER binary '{pmemd}' not found locally; rendered runnable script in dry_run mode.")

    spec = JobSpec(
        name=f"md_{st[:4]}_{root.name}",
        kind="md",
        backend="amber",
        workdir=str(root.resolve()),
        commands=cmds,
        profile_name=profile.name,
        resources_override={"ngpus": 1, **(resources_override or {})},
        expected_outputs=expected_outputs,
        metadata={"stage": st},
    )
    rec = executor.submit(spec, job_id=job_id, dry_run=effective_dry)
    store.put(rec)
    return {"job": rec.model_dump(mode="json"), "warnings": warnings}


def submit_dual_mmgbsa(
    name: str,
    solvated_prmtop: str,
    trajectory_path: str,
    out_dir: str,
    mode: str = "dual",
    receptor_mask_lig: str = ":1-759",
    ligand_mask_lig: str = ":760",
    receptor_mask_degron: str = ":1-741,760",
    degron_mask: str = ":742-759",
    startframe: int = 8000,
    endframe: int = 10000,
    interval: int = 10,
    igb: int = 2,
    saltcon: float = 0.100,
    idecomp: int = 1,
    mpi_procs: int = 1,
    profile_name: str = "pbs_amber_gpu",
    dry_run: bool = False,
    resources_override: dict[str, Any] | None = None,
    state_dir: str | None = None,
) -> dict[str, Any]:
    """Generate ante-MMPBSA topology stripping & Dual-Perspective MM-GBSA (dG_lig + dG_degron + per-residue decomp) jobs."""
    m = mode.strip().lower()
    if m not in ("dual", "lig", "degron", "apo"):
        raise ValueError(f"mode must be 'dual', 'lig', 'degron', or 'apo' (got '{mode}').")

    work = Path(out_dir) / name
    work.mkdir(parents=True, exist_ok=True)
    profile = load_profile(profile_name)
    executor = get_executor(profile)
    store = JobStore(state_dir=state_dir)

    mmpbsa_bin = profile.resolve_tool("mmpbsa_mpi", "MMPBSA.py.MPI") if mpi_procs > 1 else profile.resolve_tool("mmpbsa", "MMPBSA.py")
    run_prefix = f"mpirun -np {mpi_procs} {mmpbsa_bin}" if mpi_procs > 1 else mmpbsa_bin

    def _mmpbsa_in_text(do_decomp: bool) -> str:
        lines = [
            f"Dual MM-GBSA input ({name})",
            "&general",
            f"  startframe={startframe}, endframe={endframe}, interval={interval},",
            "  verbose=2, keep_files=0, strip_mask=':WAT,Na+,Cl-',",
            "/",
            "&gb",
            f"  igb={igb}, saltcon={saltcon},",
            "/",
        ]
        if do_decomp and idecomp > 0:
            lines.extend([
                "&decomp",
                f"  idecomp={idecomp}, dec_verbose=1,",
                "/",
            ])
        return "\n".join(lines) + "\n"

    perspectives: list[tuple[str, str, str, bool]] = []
    if m in ("dual", "lig"):
        perspectives.append(("lig", receptor_mask_lig, ligand_mask_lig, True))
    if m in ("dual", "degron"):
        perspectives.append(("degron", receptor_mask_degron, degron_mask, False))
    if m == "apo":
        apo_rec = receptor_mask_degron.split(",")[0]
        perspectives.append(("degron", apo_rec, degron_mask, False))

    warnings: list[str] = []
    effective_dry = dry_run
    if profile.scheduler == "local" and not dry_run and shutil.which(shlex.split(mmpbsa_bin)[0]) is None:
        effective_dry = True
        warnings.append(f"'{mmpbsa_bin}' not found locally; rendered Dual MM-GBSA scripts in dry_run mode.")

    is_ssh = profile.scheduler == "ssh"
    # On SSH profiles, preserve remote prmtop/trajectory paths verbatim (large trajectories live on cluster)
    top_ref = solvated_prmtop if is_ssh else str(Path(solvated_prmtop).resolve())
    traj_ref = trajectory_path if is_ssh else str(Path(trajectory_path).resolve())

    jobs_out: list[dict[str, Any]] = []
    for p_name, rec_mask, lig_mask, do_decomp in perspectives:
        p_dir = work / f"mmgbsa_{p_name}"
        p_dir.mkdir(parents=True, exist_ok=True)
        in_file = p_dir / "mmpbsa.in"
        in_file.write_text(_mmpbsa_in_text(do_decomp), encoding="utf-8")

        final_dat = p_dir / f"FINAL_RESULTS_MMPBSA_{p_name}.dat"
        decomp_dat = p_dir / f"FINAL_DECOMP_MMPBSA_{p_name}.dat"
        if is_ssh:
            in_ref = "./mmpbsa.in"
            final_ref = f"./FINAL_RESULTS_MMPBSA_{p_name}.dat"
            eo_ref = "./energy_per_frame.csv"
            decomp_ref = f"./FINAL_DECOMP_MMPBSA_{p_name}.dat"
        else:
            in_ref = str(in_file.resolve())
            final_ref = str(final_dat.resolve())
            eo_ref = str((p_dir / "energy_per_frame.csv").resolve())
            decomp_ref = str(decomp_dat.resolve())

        decomp_flag = f"-eo {shlex.quote(eo_ref)} -do {shlex.quote(decomp_ref)}" if do_decomp else ""

        # ante-MMPBSA.py builds matching complex/receptor/ligand prmtops cleanly from solvated prmtop
        cmds = [
            (
                f"ante-MMPBSA.py -p {shlex.quote(top_ref)} "
                f"-c complex.prmtop -r receptor.prmtop -l ligand.prmtop "
                f"-s ':WAT,Na+,Cl-' -n {shlex.quote(lig_mask)} --radii=mbondi2"
            ),
            (
                f"{run_prefix} -O -i {shlex.quote(in_ref)} "
                f"-o {shlex.quote(final_ref)} {decomp_flag} "
                f"-sp {shlex.quote(top_ref)} "
                f"-cp complex.prmtop -rp receptor.prmtop -lp ligand.prmtop "
                f"-y {shlex.quote(traj_ref)}"
            ).strip(),
        ]
        job_id = store.new_job_id(f"gbsa_{p_name}_{name}")
        spec = JobSpec(
            name=f"gbsa_{p_name}_{name}",
            kind="mmgbsa",
            backend="mmpbsa",
            workdir=str(p_dir.resolve()),
            commands=cmds,
            profile_name=profile.name,
            resources_override={"ncpus": max(mpi_procs, 4), "ngpus": 0, **(resources_override or {})},
            expected_outputs=[str(final_dat.resolve())] + ([str(decomp_dat.resolve())] if do_decomp else []),
            metadata={"perspective": p_name, "receptor_mask": rec_mask, "ligand_mask": lig_mask},
        )
        rec = executor.submit(spec, job_id=job_id, dry_run=effective_dry)
        store.put(rec)
        jobs_out.append(rec.model_dump(mode="json"))

    manifest = {
        "name": name,
        "mode": m,
        "solvated_prmtop": top_ref,
        "trajectory_path": traj_ref,
        "frame_sampling": {"startframe": startframe, "endframe": endframe, "interval": interval},
        "jobs": jobs_out,
    }
    manifest_path = work / "dual_mmgbsa_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {**manifest, "manifest_path": str(manifest_path.resolve()), "warnings": warnings}


def _stats(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0}
    n = len(values)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    return {
        "count": n,
        "mean": round(mean, 4),
        "sd": round(math.sqrt(var), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }


def analyze_md_output(
    mdout_path: str | None = None,
    rmsd_dat_path: str | None = None,
    mmpbsa_dat_path: str | None = None,
) -> dict[str, Any]:
    """Parse real AMBER mdout, cpptraj RMSD .dat, and/or MMPBSA.py FINAL_RESULTS_MMPBSA.dat into compact JSON."""
    if not any([mdout_path, rmsd_dat_path, mmpbsa_dat_path]):
        raise ValueError("Provide at least one of mdout_path, rmsd_dat_path, or mmpbsa_dat_path.")

    result: dict[str, Any] = {}

    if mdout_path:
        p = Path(mdout_path)
        if not p.exists():
            raise FileNotFoundError(f"AMBER mdout not found: {mdout_path}")
        times_ps: list[float] = []
        temps: list[float] = []
        etots: list[float] = []
        epots: list[float] = []
        densities: list[float] = []
        completed = False
        in_averages = False

        re_time = re.compile(r"TIME\(PS\)\s*=\s*([-\d\.]+)\s+TEMP\(K\)\s*=\s*([-\d\.]+)")
        re_etot = re.compile(r"Etot\s*=\s*([-\d\.]+)\s+EKtot\s*=\s*([-\d\.]+)\s+EPtot\s*=\s*([-\d\.]+)")
        re_dens = re.compile(r"Density\s*=\s*([-\d\.]+)")

        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "A V E R A G E S   O V E R" in line:
                    in_averages = True
                if "5.  TIMINGS" in line or "Total wall time:" in line:
                    completed = True
                if in_averages:
                    continue
                m1 = re_time.search(line)
                if m1:
                    times_ps.append(float(m1.group(1)))
                    temps.append(float(m1.group(2)))
                m2 = re_etot.search(line)
                if m2:
                    etots.append(float(m2.group(1)))
                    epots.append(float(m2.group(3)))
                m3 = re_dens.search(line)
                if m3:
                    densities.append(float(m3.group(1)))

        elapsed_ns = round((max(times_ps) - min(times_ps)) / 1000.0, 3) if len(times_ps) >= 2 else 0.0
        result["mdout"] = {
            "path": str(p.resolve()),
            "completed": completed,
            "steps_logged": len(times_ps),
            "start_time_ps": round(min(times_ps), 2) if times_ps else None,
            "end_time_ps": round(max(times_ps), 2) if times_ps else None,
            "elapsed_ns": elapsed_ns,
            "temperature_K": _stats(temps),
            "etot_kcal_mol": _stats(etots),
            "epot_kcal_mol": _stats(epots),
            "density_g_cm3": _stats(densities) if densities else None,
        }

    if rmsd_dat_path:
        p = Path(rmsd_dat_path)
        if not p.exists():
            raise FileNotFoundError(f"RMSD file not found: {rmsd_dat_path}")
        vals: list[float] = []
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                if len(parts) >= 2:
                    try:
                        vals.append(float(parts[1]))
                    except ValueError:
                        continue
        st = _stats(vals)
        second_half = _stats(vals[len(vals) // 2:]) if len(vals) >= 4 else st
        result["rmsd"] = {
            "path": str(p.resolve()),
            "all_frames": st,
            "second_half": second_half,
            "stable_under_2A": (second_half.get("mean", 99.0) < 2.0) if second_half.get("count") else None,
        }

    if mmpbsa_dat_path:
        p = Path(mmpbsa_dat_path)
        if not p.exists():
            raise FileNotFoundError(f"MM-GBSA output not found: {mmpbsa_dat_path}")
        text = p.read_text(encoding="utf-8", errors="replace")
        # Parse Differences (Complex - Receptor - Ligand) block
        diff_idx = text.find("Differences (Complex - Receptor - Ligand):")
        section = text[diff_idx:] if diff_idx != -1 else text
        terms: dict[str, dict[str, float]] = {}
        for key in ("VDWAALS", "EEL", "EGB", "ESURF", "DELTA G gas", "DELTA G solv", "DELTA TOTAL"):
            m = re.search(rf"{re.escape(key)}\s+([-\d\.]+)\s+([-\d\.]+)", section)
            if m:
                terms[key] = {"mean": float(m.group(1)), "sd": float(m.group(2))}
        result["mmgbsa"] = {"path": str(p.resolve()), "terms": terms}

    return result


def evaluate_ternary_mechanism(
    summary_csv: str,
    residue_decomp_csv: str | None = None,
    apo_system_id: str = "Apo",
    native_agonist_id: str = "JA-Ile",
    agonist_gap_threshold: float = 10.0,
    ligand_rmsd_cutoff: float = 2.0,
    strong_binder_dg_cutoff: float = -25.0,
) -> dict[str, Any]:
    """Classify ternary molecular-glue candidates (agonist vs competitive antagonist/modulator) from Dual MM-GBSA + 3-zone residue decomposition."""
    p = Path(summary_csv)
    if not p.exists():
        raise FileNotFoundError(f"Summary CSV not found: {summary_csv}")

    with open(p, "r", encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))

    def _f(row: dict[str, str], key: str) -> float | None:
        raw = (row.get(key) or "").strip()
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    apo_row = next((r for r in rows if r.get("System_ID") == apo_system_id or r.get("Short_Name", "").startswith(apo_system_id)), None)
    nat_row = next((r for r in rows if r.get("System_ID") == native_agonist_id or r.get("Short_Name", "").startswith(native_agonist_id)), None)

    apo_degron = _f(apo_row, "JAZ1_dG_mean") if apo_row else None
    nat_degron = _f(nat_row, "JAZ1_dG_mean") if nat_row else None
    nat_lig = _f(nat_row, "Lig_dG_mean") if nat_row else None

    evaluations: list[dict[str, Any]] = []
    for r in rows:
        sid = r.get("System_ID", "")
        short = r.get("Short_Name", sid)
        if sid in (apo_system_id, native_agonist_id):
            continue

        lig_dg = _f(r, "Lig_dG_mean")
        deg_dg = _f(r, "JAZ1_dG_mean")
        lig_rmsd = _f(r, "Lig_RMSD_mean")
        vdw = _f(r, "Lig_VDW")
        eel = _f(r, "Lig_EEL")

        gain_vs_apo = round(deg_dg - apo_degron, 2) if (deg_dg is not None and apo_degron is not None) else None
        gap_vs_native = round(deg_dg - nat_degron, 2) if (deg_dg is not None and nat_degron is not None) else None
        vdw_dominated = (abs(vdw) > abs(eel)) if (vdw is not None and eel is not None) else None

        # Deterministic mechanistic decision tree
        if lig_dg is None or deg_dg is None:
            classification = "incomplete_data"
            recommendation = "Complete both dG_lig and dG_degron MM-GBSA partitions."
        elif (lig_rmsd is not None and lig_rmsd > ligand_rmsd_cutoff) or lig_dg > strong_binder_dg_cutoff:
            classification = "weak_or_unstable_binder"
            recommendation = "Deprioritize; pocket retention or affinity is insufficient."
        elif gap_vs_native is not None and gap_vs_native <= agonist_gap_threshold:
            classification = "putative_full_agonist"
            recommendation = "Test standalone agonist activation and dose-response in receptor assay."
        else:
            classification = "putative_competitive_antagonist_modulator"
            recommendation = (
                "Orthosteric pocket occupancy is strong & stable, but degron gluing falls below native agonist threshold. "
                "Test BOTH standalone AND native-hormone competition bioassays (e.g., MeJA co-treatment + pathway crosstalk)."
            )

        evaluations.append({
            "system_id": sid,
            "short_name": short,
            "lig_rmsd_A": lig_rmsd,
            "dG_lig_kcal_mol": lig_dg,
            "dG_degron_kcal_mol": deg_dg,
            "gluing_gain_vs_apo": gain_vs_apo,
            "gluing_gap_vs_native": gap_vs_native,
            "vdw_kcal_mol": vdw,
            "eel_kcal_mol": eel,
            "vdw_dominated": vdw_dominated,
            "classification": classification,
            "recommendation": recommendation,
        })

    # Optional 3-zone per-residue decomposition audit
    zone_summary: dict[str, dict[str, float]] = {}
    if residue_decomp_csv:
        rp = Path(residue_decomp_csv)
        if not rp.exists():
            raise FileNotFoundError(f"Residue decomposition CSV not found: {residue_decomp_csv}")
        with open(rp, "r", encoding="utf-8", errors="replace", newline="") as f:
            drows = list(csv.DictReader(f))
        total_cols = [c for c in (drows[0].keys() if drows else []) if c.endswith("_Total")]
        for dr in drows:
            zone = dr.get("Pocket_Zone", "Other")
            zone_summary.setdefault(zone, {c.replace("_Total", ""): 0.0 for c in total_cols})
            for c in total_cols:
                val = _f(dr, c)
                if val is not None:
                    zone_summary[zone][c.replace("_Total", "")] = round(zone_summary[zone][c.replace("_Total", "")] + val, 2)

    return {
        "references": {
            "apo_system_id": apo_system_id,
            "apo_dG_degron": apo_degron,
            "native_agonist_id": native_agonist_id,
            "native_dG_lig": nat_lig,
            "native_dG_degron": nat_degron,
            "native_gluing_gain": round(nat_degron - apo_degron, 2) if (nat_degron is not None and apo_degron is not None) else None,
        },
        "thresholds": {
            "agonist_gap_threshold_kcal_mol": agonist_gap_threshold,
            "ligand_rmsd_cutoff_A": ligand_rmsd_cutoff,
            "strong_binder_dg_cutoff_kcal_mol": strong_binder_dg_cutoff,
        },
        "candidates": evaluations,
        "pocket_zone_totals_kcal_mol": zone_summary,
    }
