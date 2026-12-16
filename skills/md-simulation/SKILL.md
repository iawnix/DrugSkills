---
name: md-simulation
description: All-atom AMBER molecular dynamics workflow covering DFT RESP or AM1-BCC ligand parameterization, ff14SB/GAFF2/TIP3P system construction (including optional endogenous cofactors such as InsP5), 4-stage minimization, heating, NPT density equilibration, GPU production MD dispatch, and trajectory convergence auditing (mdout & RMSD).
---

# All-Atom Molecular Dynamics Simulation Protocol

Use this skill after molecular docking to prepare, dispatch, monitor, and audit explicit-solvent all-atom MD trajectories for protein–ligand or multi-subunit co-receptor complexes.

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/md-simulation/scripts/md_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **MCP**: `prepare_md_system`, `submit_md_pipeline`, `check_job_status`, `fetch_job_outputs`, `analyze_md_output`.
- **CLI (Pi Agent / Bash)**: `cadd-cli call <tool_name> --args-json '<json>'`, `cadd-cli md analyze --mdout ... --rmsd ...`.

## Standardized MD Workflow

1. **Always Include Matched Controls**
   - For reliable interpretation, pair candidate holo complexes with:
     - **Apo control** (`ligand_pdb=None`) to establish unliganded backbone/degron dynamics;
     - **Native ligand positive control** (e.g., anionic `JA-Ile`, `ligand_net_charge=-1`) to benchmark pocket stability.

2. **System Construction & Parameterization (`prepare_md_system`)**
   - Verify formal charge (`ligand_net_charge`) at physiological pH 7.0 (`-1` for carboxylate JA-Ile; `0` for neutral synthetic leads like `E216-0810`).
   - Select `charge_method="resp"` (Gaussian 16 `B3LYP/6-31G*` SMD water) for publication-grade simulations, or `charge_method="bcc"` (AM1-BCC) for fast triage.
   - Include endogenous structural cofactors (`cofactor_mol2`, `cofactor_frcmod`, `cofactor_resname`, e.g., `IHP` / InsP5) whenever they lie near or stabilize the active site.
   - Prefer **`ensemble="NPT"`** (`ntb=2, ntp=1`, `300 K`, `1.0 atm`, `cut=12.0 Å`, `dt=2 fs`, `production_ns=100–200`) for production runs. All input PDB/mol2/frcmod files are automatically staged into `inputs/` with portable relative paths for both local and remote SSH clusters.

3. **Equilibration & GPU Production Dispatch (`submit_md_pipeline`)**
   - Select an AMBER GPU cluster profile (e.g., `ssh_hpc_amber` or `slurm_gpu` — never stack Amber's isolated Pixi environment with other Conda/Pixi environments).
   - Run `stage="equilibration"` (4-stage minimization → 100 ps NVT heating → 4×50 ps NPT density equilibration → `cpptraj` clash check) before or together with `stage="production"` (`stage="full"`).

4. **Convergence & Stability Audit (`analyze_md_output`)**
   - Parse equilibration `dens4out.out` to verify solution density convergence (~0.99–1.01 g/cm³) and zero steric clashes in `check.log`.
   - Parse production `prod.out` and `cpptraj` RMSD tables (`rmsd_protein.dat`, `rmsd_ligand.dat`): confirm `completed=True`, stable temperature (~300 K), plateaued protein backbone RMSD, and **ligand heavy-atom RMSD < 2.0 Å** in the equilibrated second half before advancing the trajectory to the **`mmgbsa-mechanism`** skill.
