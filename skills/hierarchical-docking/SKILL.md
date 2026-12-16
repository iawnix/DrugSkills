---
name: hierarchical-docking
description: Multi-tier virtual screening (Glide HTVS/SP/XP, AutoDock Vina, GNINA, Smina), sharded HPC batch dispatch, streaming funnel aggregation by mean score, SP-to-XP rank-shift analysis, and chemically diverse candidate selection.
---

# Hierarchical Molecular Docking & Funnel Selection Protocol

Use this skill to design, dispatch, aggregate, and audit multi-stage structure-based virtual screening campaigns.

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/hierarchical-docking/scripts/docking_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **MCP**: `submit_docking_batch`, `check_job_status`, `fetch_job_outputs`, `evaluate_redocking_rmsd`, `aggregate_screening_funnel`, `select_diverse_candidates`.
- **CLI (Pi Agent / Bash)**: `cadd-cli call <tool_name> --args-json '<json>'`, `cadd-cli docking redock-qc <ref> <poses>`, `cadd-cli docking aggregate ...`.

## Multi-Stage Screening Workflow

1. **Redocking QC Gate (Before Scaling Out)**
   - Dock the native reference ligand extracted via `extract_pocket_box` into the prepared receptor/grid first.
   - Run `evaluate_redocking_rmsd(reference_ligand_path=..., docked_poses_path=...)` to verify permutation- and symmetry-invariant heavy-atom **RMSD <= 2.0 Å** alongside a strong reference affinity (e.g., JA-Ile Glide XP ≈ −10.2 kcal/mol) before launching a million-compound batch.

2. **Stage 1: High-Throughput Coarse Enrichment (`submit_docking_batch`)**
   - Pass the `shard_manifest.json` (for Glide with `run_ligprep=true` and `precision="SP"`) or `ligands_3d_manifest.json` (for open-source `vina` / `gnina` / `smina`, using `max_ligands_per_job` to parallelize large batches across PBS/Slurm shards and `resume=true` for fault-tolerant restarts).
   - Dispatch through a registered cluster profile (`ssh_hpc_docking`, `pbs_gpu`, `slurm_gpu`, or `local`).
   - Track progress asynchronously with `check_job_status` and pull remote outputs via `fetch_job_outputs`.

3. **Streaming Funnel Aggregation (`aggregate_screening_funnel`)**
   - **Always rank by mean score across ligand states/poses (`score_col="average_score"`) rather than single-pose `min_score` alone** to suppress conformational outlier false positives.
   - Inspect enrichment tail counts across progressively stricter cutoffs (e.g., `-8.0`, `-9.0`, `-9.5`, `-10.0` kcal/mol) and retain the top 0.02%–0.1% for precision re-docking.

4. **Stage 2: Precision Re-Docking & Rank-Shift Audit**
   - Re-dock enriched candidates against the **full receptor complex** using higher precision (`backend="glide", precision="XP"` or `backend="gnina"` CNN rescoring).
   - Pass `xp_scores_csv` to `aggregate_screening_funnel` to quantify **SP → XP rank re-ordering** (true leads frequently ascend sharply under stricter scoring, e.g., E216-0810 rising from SP #20 to XP #6).

5. **Chemical Diversity Selection (`select_diverse_candidates`)**
   - Before procuring compounds for wet-lab assays, run `select_diverse_candidates` (default `similarity_threshold=0.70`) so the final 15–30 test set covers distinct scaffolds rather than redundant analogs.

6. **Critical Scientific Caveat (Binding != Agonism)**
   - For PPI / molecular-glue co-receptors (e.g., COI1–JAZ1), static docking identifies **orthosteric pocket binders**, NOT guaranteed agonists. Flag neutral scaffolds lacking native electrostatic anchors (e.g., missing carboxylate–Arg salt bridges) for downstream MD + dual MM-GBSA evaluation and **both standalone and agonist-competition bioassays**.
