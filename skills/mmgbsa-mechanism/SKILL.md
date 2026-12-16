---
name: mmgbsa-mechanism
description: Endpoint binding free-energy calculations (MM-GBSA / Dual-Perspective MM-GBSA via ante-MMPBSA.py and MMPBSA.py.MPI), per-residue energy decomposition, and 3-zone mechanistic classification (agonist vs. orthosteric competitive antagonist/modulator) for protein–ligand and ternary molecular-glue complexes.
---

# MM-GBSA Free-Energy & Mechanistic Analysis Protocol

Use this skill on converged MD trajectories (prepared and audited via the `md-simulation` skill) to quantify binding energetics, decompose per-residue driving forces, and diagnose functional polarity (agonism vs. competitive antagonism).

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/mmgbsa-mechanism/scripts/mmgbsa_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **MCP**: `submit_dual_mmgbsa`, `check_job_status`, `fetch_job_outputs`, `analyze_md_output`, `evaluate_ternary_mechanism`.
- **CLI (Pi Agent / Bash)**: `cadd-cli call <tool_name> --args-json '<json>'`, `cadd-cli md analyze --mmpbsa ...`, `cadd-cli md evaluate <summary_csv> --decomp-csv <tableS2_csv>`.

## Free-Energy & Mechanism Workflow

1. **Choose the Right MM-GBSA Partition Mode (`submit_dual_mmgbsa`)**
   - **Standard binary receptor–ligand complex**: use `mode="lig"` to compute $\Delta G_{\text{lig}}$ with per-residue decomposition (`idecomp=1`, `igb=2`, `saltcon=0.100`).
   - **Ternary molecular-glue co-receptor (e.g., ASK1–COI1–JAZ1, TIR1–AUX/IAA)**: use `mode="dual"` to compute **both** partitions on the equilibrated window (e.g., last 20–40 ns, ~200 snapshots):
     1. **$\Delta G_{\text{lig}}$**: `(Protein + Degron)` vs. `Small Molecule` — quantifies orthosteric pocket occupancy and per-residue energy decomposition.
     2. **$\Delta G_{\text{degron}}$** (e.g., $\Delta G_{\text{JAZ1}}$): `(Protein + Small Molecule)` vs. `Degron Peptide` — quantifies small-molecule-mediated gluing strength.
   - **Apo negative control**: use `mode="apo"` to measure the ligand-free baseline $\Delta G_{\text{degron}}$.
   - When submitting over SSH (`ssh_hpc_amber`), pass the remote cluster `solvated_prmtop` and `trajectory_path` directly—large trajectories are processed in place on the cluster without transferring multi-GB `.cdf` files.

2. **Parse Energy Terms (`analyze_md_output`)**
   - Parse `FINAL_RESULTS_MMPBSA_*.dat` into `VDWAALS`, `EEL`, `EGB`, `ESURF`, `DELTA G gas`, `DELTA G solv`, and `DELTA TOTAL` (± SD).
   - Compare physical driving forces (`VDWAALS` vs. `EEL`): anionic native hormones (e.g., `JA-Ile`) are typically electrostatically driven, whereas neutral synthetic modulators (e.g., `E216-0810`) rely predominantly on hydrophobic van der Waals packing.

3. **3-Zone Per-Residue Decomposition & Functional Classification (`evaluate_ternary_mechanism`)**
   - Stratify `idecomp=1` residue energies across functional pocket zones:
     - **Basal Electrostatic Clamp** (e.g., COI1 Arg85 / Arg409 / Arg496): salt-bridge activation switch for anionic hormones;
     - **Hydrophobic Pocket Wall** (e.g., Phe89 / Tyr386 / Val411 / Tyr444 / Leu469): drives high-affinity neutral pocket occupancy;
     - **Degron Cap Interface** (e.g., JAZ1 Ile203 / Ala204): mediates upper-pocket peptide contact.
   - Evaluate candidates quantitatively against the **Apo baseline** and **Native Agonist threshold**:
     - Strong, stable pocket occupancy (ligand RMSD `< 2.0 Å`, favorable vdW-dominated $\Delta G_{\text{lig}}$) paired with a > 10 kcal/mol $\Delta G_{\text{degron}}$ deficit relative to the native agonist due to basal salt-bridge loss → classify as **`putative_competitive_antagonist_modulator`** and recommend **both standalone and agonist-competition bioassays**.
