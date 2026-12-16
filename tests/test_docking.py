"""Tests for Glide/Vina/GNINA batch dispatch, streaming funnel aggregation, and diversity selection."""

from __future__ import annotations

from pathlib import Path

from cadd_kit.core import docking, mollib


def test_docking_batch_glide_and_vina(tmp_path: Path):
    # Prepare sharded SMILES for Glide SP on PBS
    src = tmp_path / "mols.csv"
    src.write_text("smile,IAWID\nCCCC,M1\nCCCO,M2\nCCCN,M3\n", encoding="utf-8")
    sh = mollib.shard_library(str(src), str(tmp_path / "shards"), shard_size=2)

    grid = tmp_path / "grid.zip"
    grid.write_text("dummy", encoding="utf-8")

    glide_res = docking.submit_docking_batch(
        backend="glide",
        receptor_path=str(grid),
        ligands_input=sh["manifest_path"],
        out_dir=str(tmp_path / "glide_run"),
        precision="SP",
        run_ligprep=True,
        profile_name="pbs_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    assert glide_res["job_count"] == 2
    assert Path(glide_res["batch_manifest_path"]).exists()

    # Glide over SSH must stage grid & shard into sub_dir/inputs/ and use relative paths
    glide_ssh = docking.submit_docking_batch(
        backend="glide",
        receptor_path=str(grid),
        ligands_input=sh["manifest_path"],
        out_dir=str(tmp_path / "glide_ssh_run"),
        precision="SP",
        run_ligprep=True,
        profile_name="ssh_hpc_docking",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    assert glide_ssh["job_count"] == 2
    shard1 = tmp_path / "glide_ssh_run" / "shard_0001"
    assert (shard1 / "inputs" / "grid.zip").exists()
    glide_in_txt = (shard1 / "glide_sp_0001.in").read_text(encoding="utf-8")
    assert "GRIDFILE   ./inputs/grid.zip" in glide_in_txt
    assert "LIGANDFILE   ./ligprep_0001.maegz" in glide_in_txt
    assert "OUTPUTDIR   ." in glide_in_txt

    # Vina batch with PDBQT directory
    lig_dir = tmp_path / "pdbqts"
    lig_dir.mkdir()
    (lig_dir / "L1.pdbqt").write_text("ATOM\n", encoding="utf-8")
    (lig_dir / "L2.pdbqt").write_text("ATOM\n", encoding="utf-8")
    rec = tmp_path / "rec.pdbqt"
    rec.write_text("ATOM\n", encoding="utf-8")

    vina_res = docking.submit_docking_batch(
        backend="vina",
        receptor_path=str(rec),
        ligands_input=str(lig_dir),
        out_dir=str(tmp_path / "vina_run"),
        center=[10.0, 20.0, 30.0],
        size=[22.0, 22.0, 22.0],
        max_ligands_per_job=1,
        resume=True,
        profile_name="slurm_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    assert vina_res["job_count"] == 2
    assert (tmp_path / "vina_run" / "shard_0001" / "vina_box.cfg").exists()
    cfg_txt = (tmp_path / "vina_run" / "shard_0001" / "vina_box.cfg").read_text(encoding="utf-8")
    assert "cpu = 16" in cfg_txt

    # GNINA GPU batch should set cnn_scoring = rescore, device = 0, and parse CNN columns
    gnina_res = docking.submit_docking_batch(
        backend="gnina",
        receptor_path=str(rec),
        ligands_input=str(lig_dir),
        out_dir=str(tmp_path / "gnina_run"),
        center=[10.0, 20.0, 30.0],
        size=[22.0, 22.0, 22.0],
        profile_name="ssh_hpc_docking",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    gcfg = (tmp_path / "gnina_run" / "gnina_box.cfg").read_text(encoding="utf-8")
    assert "cnn_scoring = rescore" in gcfg
    assert "device = 0" in gcfg
    gpbs = Path(gnina_res["jobs"][0]["script_path"]).read_text(encoding="utf-8")
    assert "best_cnn_score,best_cnn_affinity" in gpbs


def test_evaluate_redocking_rmsd_permutation_invariant(tmp_path: Path):
    ref = tmp_path / "ref.pdb"
    ref.write_text(
        "HETATM    1  C1  LIG A   1       1.000   2.000   3.000  1.00  0.00           C\n"
        "HETATM    2  C2  LIG A   1       2.500   2.000   3.000  1.00  0.00           C\n"
        "HETATM    3  O1  LIG A   1       3.500   2.500   3.000  1.00  0.00           O\n"
        "END\n",
        encoding="utf-8",
    )
    # Reordered C1/C2 atoms with tiny 0.1 A shift (mode 1) and large 5.0 A shift (mode 2)
    poses = tmp_path / "docked.pdbqt"
    poses.write_text(
        "MODEL 1\n"
        "REMARK VINA RESULT:   -9.123      0.000      0.000\n"
        "ATOM      1  O1  LIG A   1       3.600   2.500   3.000  1.00  0.00    -0.400 OA\n"
        "ATOM      2  C2  LIG A   1       2.600   2.000   3.000  1.00  0.00     0.100 C \n"
        "ATOM      3  C1  LIG A   1       1.100   2.000   3.000  1.00  0.00     0.000 C \n"
        "ENDMDL\n"
        "MODEL 2\n"
        "REMARK VINA RESULT:   -8.100      5.000      5.000\n"
        "ATOM      1  O1  LIG A   1       8.500   2.500   3.000  1.00  0.00    -0.400 OA\n"
        "ATOM      2  C2  LIG A   1       7.500   2.000   3.000  1.00  0.00     0.100 C \n"
        "ATOM      3  C1  LIG A   1       6.000   2.000   3.000  1.00  0.00     0.000 C \n"
        "ENDMDL\n",
        encoding="utf-8",
    )
    qc = docking.evaluate_redocking_rmsd(str(ref), str(poses), rmsd_threshold_A=2.0)
    assert qc["heavy_atom_count"] == 3
    assert qc["pose_count"] == 2
    assert qc["top1_rmsd_A"] == 0.1
    assert qc["top1_passed"] is True
    assert qc["top1_affinity_kcal_mol"] == -9.123
    assert qc["modes"][1]["rmsd_A"] == 5.0


def test_aggregate_funnel_and_diversity_pick(tmp_path: Path):
    f1 = tmp_path / "part1.csv"
    f1.write_text(
        "name,min_score,average_score\n"
        "M1,-10.5,-10.1\n"
        "M2,-9.8,-9.2\n"
        "M3,-6.0,-5.5\n",
        encoding="utf-8",
    )
    f2 = tmp_path / "part2.csv"
    f2.write_text(
        "name,min_score,average_score\n"
        "M4,-9.9,-9.6\n"
        "M5,-8.5,-8.1\n",
        encoding="utf-8",
    )
    xp = tmp_path / "xp.csv"
    xp.write_text(
        "IAW_ID,ChemDiv_Catalog,SP_Rank,Glide_SP_ave,Glide_XP,SMILES\n"
        "M1,CAT1,1,-10.1,-8.0,c1ccccc1CCC(=O)O\n"
        "M2,CAT2,3,-9.2,-9.5,c1ccccc1CCC(=O)OC\n"
        "M4,CAT4,2,-9.6,-8.8,O=C(Nc1ccc(F)cc1)c1ccncc1\n",
        encoding="utf-8",
    )

    agg = docking.aggregate_screening_funnel(
        score_files=[str(f1), str(f2)],
        score_cutoffs=[-8.0, -9.0, -10.0],
        top_k=3,
        output_csv=str(tmp_path / "top3.csv"),
        xp_scores_csv=str(xp),
    )
    assert agg["valid_scored_rows"] == 5
    assert agg["cutoff_counts"]["-9.0"] == 3
    assert agg["cutoff_counts"]["-10.0"] == 1
    assert agg["top_hits_preview"][0]["id"] == "M1"
    # M2 jumped from SP rank 3 to XP rank 1 (gain = +2)
    assert agg["sp_vs_xp_reranking"][0]["id"] == "M2"
    assert agg["sp_vs_xp_reranking"][0]["rank_gain"] == 2

    div = docking.select_diverse_candidates(
        str(xp),
        top_n=3,
        similarity_threshold=0.5,
        output_csv=str(tmp_path / "diverse.csv"),
    )
    # M2 is ranked #1 by XP; M1 is very similar to M2 so it should be skipped at threshold=0.5
    assert "M2" in div["selected_ids"]
    assert "M4" in div["selected_ids"]
    assert div["selected_count"] == 2
