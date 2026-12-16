"""Tests for AMBER MD system prep, pipeline dispatch, Dual MM-GBSA, output parsing, and ternary mechanistic diagnosis."""

from __future__ import annotations

from pathlib import Path

from cadd_kit.core import md


SAMPLE_MDOUT = """\
 NSTEP =     5000   TIME(PS) =      10.000  TEMP(K) =   299.80  PRESS =     0.0
 Etot   =   -420000.0000  EKtot   =    105000.0000  EPtot      =   -525000.0000
 Density    =     0.9925
 NSTEP =    10000   TIME(PS) =      20.000  TEMP(K) =   300.20  PRESS =     0.0
 Etot   =   -420100.0000  EKtot   =    105100.0000  EPtot      =   -525200.0000
 Density    =     0.9931
      A V E R A G E S   O V E R       2 S T E P S
 NSTEP =    10000   TIME(PS) =      20.000  TEMP(K) =   300.00  PRESS =     0.0
   5.  TIMINGS
"""

SAMPLE_MMPBSA = """\
Differences (Complex - Receptor - Ligand):
Energy Component            Average              Std. Dev.   Std. Err. of Mean
-------------------------------------------------------------------------------
VDWAALS                    -55.5100                2.5500              0.1800
EEL                        -25.9400                3.4000              0.2400
EGB                         44.3200                2.9000              0.2000
ESURF                       -6.5000                0.3100              0.0200

DELTA G gas                -81.4500                4.1000              0.2900
DELTA G solv                37.8200                2.8000              0.2000

DELTA TOTAL                -43.6300                2.4300              0.1700
"""


def test_prepare_md_and_submit_pipeline_with_insp5_npt(tmp_path: Path):
    rec = tmp_path / "rec.pdb"
    lig = tmp_path / "lig.pdb"
    cof_mol2 = tmp_path / "IHP.mol2"
    cof_frc = tmp_path / "IHP.frcmod"
    for p in (rec, lig, cof_mol2, cof_frc):
        p.write_text("ATOM\nEND\n", encoding="utf-8")

    prep = md.prepare_md_system(
        name="E216_InsP5_NPT",
        receptor_pdb=str(rec),
        ligand_pdb=str(lig),
        ligand_resname="E21",
        ligand_net_charge=0,
        charge_method="resp",
        cofactor_mol2=str(cof_mol2),
        cofactor_frcmod=str(cof_frc),
        cofactor_resname="IHP",
        out_dir=str(tmp_path / "md"),
        production_ns=100.0,
        ensemble="NPT",
    )
    tleap_txt = Path(prep["artifacts"]["tleap_in"]).read_text(encoding="utf-8")
    prod_txt = Path(prep["artifacts"]["prod.in"]).read_text(encoding="utf-8")
    assert "rec = loadpdb inputs/rec.pdb" in tleap_txt
    assert "cof = loadmol2 inputs/IHP.mol2" in tleap_txt
    assert "combine {rec lig cof}" in tleap_txt
    assert (Path(prep["workdir"]) / "inputs" / "rec.pdb").exists()
    assert (Path(prep["workdir"]) / "inputs" / "IHP.mol2").exists()
    assert "ntb = 2, ntp = 1" in prod_txt
    assert "nstlim = 50000000" in prod_txt

    sub = md.submit_md_pipeline(
        system_dir=prep["workdir"],
        stage="full",
        profile_name="pbs_amber_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    pbs_txt = Path(sub["job"]["script_path"]).read_text(encoding="utf-8")
    assert "amber/amber.sh" in pbs_txt
    assert "pmemd.cuda" in pbs_txt
    assert "ngpus=1" in pbs_txt


def test_submit_dual_mmgbsa(tmp_path: Path):
    top = tmp_path / "model.prmtop"
    traj = tmp_path / "md200ns.cdf"
    top.write_text("prmtop", encoding="utf-8")
    traj.write_text("cdf", encoding="utf-8")

    res = md.submit_dual_mmgbsa(
        name="E216",
        solvated_prmtop=str(top),
        trajectory_path=str(traj),
        out_dir=str(tmp_path / "gbsa"),
        mode="dual",
        mpi_procs=8,
        profile_name="slurm_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    assert len(res["jobs"]) == 2
    perspectives = {j["metadata"]["perspective"] for j in res["jobs"]}
    assert perspectives == {"lig", "degron"}
    assert "mpirun -np 8 MMPBSA.py.MPI" in Path(res["jobs"][0]["script_path"]).read_text(encoding="utf-8")

    # SSH mode must preserve remote cluster trajectory path verbatim and use relative ./mmpbsa.in
    remote_top = "/remote/runs/E216/model.prmtop"
    remote_traj = "/remote/runs/E216/md200ns.cdf"
    ssh_res = md.submit_dual_mmgbsa(
        name="E216_remote",
        solvated_prmtop=remote_top,
        trajectory_path=remote_traj,
        out_dir=str(tmp_path / "gbsa_ssh"),
        mode="dual",
        mpi_procs=4,
        profile_name="ssh_hpc_amber",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    ssh_pbs = Path(ssh_res["jobs"][0]["script_path"]).read_text(encoding="utf-8")
    assert remote_top in ssh_pbs
    assert remote_traj in ssh_pbs
    assert "-i ./mmpbsa.in" in ssh_pbs
    assert "-o ./FINAL_RESULTS_MMPBSA_" in ssh_pbs


def test_analyze_md_output_and_evaluate_ternary(tmp_path: Path):
    mdout = tmp_path / "md.out"
    mdout.write_text(SAMPLE_MDOUT, encoding="utf-8")
    rmsd = tmp_path / "rmsd.dat"
    rmsd.write_text("#Frame RMSD\n1 1.10\n2 1.20\n3 1.15\n4 1.25\n", encoding="utf-8")
    gbsa = tmp_path / "FINAL_RESULTS_MMPBSA.dat"
    gbsa.write_text(SAMPLE_MMPBSA, encoding="utf-8")

    parsed = md.analyze_md_output(str(mdout), str(rmsd), str(gbsa))
    assert parsed["mdout"]["completed"] is True
    assert parsed["mdout"]["temperature_K"]["mean"] == 300.0
    assert parsed["mdout"]["density_g_cm3"]["mean"] == 0.9928
    assert parsed["rmsd"]["stable_under_2A"] is True
    assert parsed["mmgbsa"]["terms"]["DELTA TOTAL"]["mean"] == -43.63

    summary_csv = tmp_path / "summary.csv"
    summary_csv.write_text(
        "System_ID,Short_Name,Lig_RMSD_mean,Lig_VDW,Lig_EEL,Lig_dG_mean,JAZ1_dG_mean\n"
        "Apo,Apo,,,,,-63.39\n"
        "JA-Ile,JA-Ile,1.05,-50.03,-70.60,-53.12,-108.67\n"
        "E216,E216-0810,1.19,-55.51,-25.94,-43.63,-88.72\n"
        "AG1,FullAgonist,1.10,-48.0,-65.0,-50.0,-105.0\n",
        encoding="utf-8",
    )
    ev = md.evaluate_ternary_mechanism(str(summary_csv))
    by_id = {c["system_id"]: c for c in ev["candidates"]}
    assert by_id["E216"]["classification"] == "putative_competitive_antagonist_modulator"
    assert by_id["E216"]["vdw_dominated"] is True
    assert by_id["E216"]["gluing_gap_vs_native"] == 19.95
    assert by_id["AG1"]["classification"] == "putative_full_agonist"
