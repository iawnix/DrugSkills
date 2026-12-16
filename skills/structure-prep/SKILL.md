---
name: structure-prep
description: Structure acquisition, PDB quality auditing (missing loops, backbone breaks, endogenous cofactors like InsP5), AlphaFold3/Boltz/ColabFold complex prediction, pocket box extraction, and receptor preparation for virtual screening.
---

# Structure Preparation & Complex Modeling Protocol

Use this skill whenever preparing a protein receptor, co-receptor complex (e.g., ASK1–COI1–JAZ1, TIR1–AUX/IAA, NPR1/NPR4), or homology/multimer model prior to molecular docking.

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/structure-prep/scripts/structure_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **If MCP tools are connected** (Antigravity, Codex, Claude Code, DeepSeek Harness): invoke the MCP tool names directly (`audit_structure`, `extract_pocket_box`, `prepare_receptor`, `submit_structure_prediction`, `fetch_pdb`).
- **If running in CLI-only mode** (e.g., Pi Agent): run `cadd-cli call <tool_name> --args-json '<json>'` (or `cadd-cli structure audit <pdb>`). Every command emits structured JSON.

## Mandatory Pre-Docking Workflow

1. **Detect Environment First**
   - Call `detect_environment` to see available local tools (`obabel`, `glide`, `boltz`, etc.) and configured cluster profiles (`local`, `pbs_gpu`, `slurm_gpu`, `ssh_hpc_docking`).

2. **Audit the Starting Structure (`audit_structure`)**
   - Never jump straight from raw PDB download to grid generation.
   - Check `missing_loops`: if disordered loops lie near the pocket or destabilize the fold (e.g., COI1 residues 550–562 in PDB `3OGL`), repair them via homology/loop modeling or predict the full-length complex with **AlphaFold3** or **Boltz**.
   - Check `cofactors_detected`: endogenous cofactors (such as `IHP`/`IP5` InsP5 at the base of COI1, or metal ions `MG`/`ZN`) strongly affect pocket electrostatics. Explicitly decide whether to retain them via `keep_resnames` in `prepare_receptor`.
   - Check `protein_chains`: for ternary molecular-glue co-receptors (e.g., COI1 + JAZ1 degron), decide intentionally whether Stage-1 coarse screening targets the holo co-receptor pocket (`keep_chains: ["B", "Q"]`) and Stage-2 precision re-docking includes the full complex.

3. **De Novo / Ortholog / Complex Prediction (`submit_structure_prediction`)**
   - Choose `backend="alphafold3"` or `backend="boltz"` when modeling **protein + small-molecule ligand** or **protein + cofactor + degron** complexes (e.g., tomato ortholog *Sl*COI1–JAZ1 or secondary target NPR1/NPR4).
   - Choose `backend="colabfold"` for rapid protein-only or multimer backbone modeling.
   - Always pass the appropriate GPU cluster profile (e.g., `profile_name="slurm_gpu"` or `pbs_gpu`). Use `dry_run=true` if validating input JSON/YAML and cluster scripts before submission.

4. **Define the Docking Pocket & Extract Reference Ligand (`extract_pocket_box`)**
   - Anchor the box on the native co-crystallized ligand (`ligand_resname`, e.g., `JAI`) or conserved pocket residues (`residue_ids`).
   - Always set `extract_ligand_path` so the native ligand is saved for **redocking quality control** (verify pose RMSD <= 2.0 Å and strong reference score before screening a large library).

5. **Prepare the Clean Receptor (`prepare_receptor`)**
   - Strip crystallographic waters (`remove_waters=true`) and the native ligand (`exclude_resnames=["JAI"]`), while preserving required cofactors (`keep_resnames`) and partner chains (`keep_chains`).
   - Protonate at physiological pH (`add_hydrogens_ph=7.0`) and export `pdbqt` (for Vina/GNINA/Smina) or `pdb` (for Glide Protein Preparation / grid generation).
