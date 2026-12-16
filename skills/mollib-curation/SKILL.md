---
name: mollib-curation
description: Streaming inspection, chemical standardization, drug-like or agrochemical (Tice) filtering, deterministic sharding, and pH-aware 3D ligand preparation for ultra-large (10^5–10^7+) compound libraries.
---

# Ultra-Large Chemical Library Curation & Sharding Protocol

Use this skill before docking any commercial or custom compound library (e.g., ChemDiv, Enamine, ZINC, natural products).

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/mollib-curation/scripts/mollib_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **MCP**: `inspect_library`, `curate_library`, `shard_library`, `prepare_ligands_3d`.
- **CLI (Pi Agent / Bash)**: `cadd-cli call <tool_name> --args-json '<json>'` or `cadd-cli mollib {inspect,curate,shard}`.

## Core Principles for 10M+ Scale Libraries

1. **Never Read Giant Libraries into Context (`inspect_library`)**
   - Always run `inspect_library` first. It streams in O(1) memory, detects SMILES/ID/score columns (`smile`/`SMILES`, `IAWID`/`name`), estimates invalid SMILES rate, and returns a compact JSON summary.

2. **Standardize & Choose the Right Chemical Filter (`curate_library`)**
   - Always enable `strip_salts=true` and `deduplicate=true` before paying docking compute.
   - Match the physicochemical rule to the biological domain:
     - **Plant immune inducers / green pesticides / foliar sprays**: use `rule="agrochemical"` (or `tice_fungicide` / `tice_herbicide` / `tice_insecticide`), which accounts for plant cuticle permeability (tighter HBD <= 3, MW 150–500).
     - **Oral pharmaceutical targets**: use `rule="lipinski"`.
     - **Exploratory / ultra-large preservation**: use `rule="none"` with optional `heavy_atom_range` to keep broad chemical diversity.
   - Enable `filter_pains=true` when RDKit is available in the active environment to flag frequent-hitter pan-assay interference compounds.

3. **Deterministic Sharding with Audit Manifest (`shard_library`)**
   - Split large libraries before HPC submission so every compute node processes an independent, resumable chunk (e.g., `shard_size=10000` for Glide SP or `shard_size=2000` for Vina/GNINA).
   - Downstream docking tools accept the generated `shard_manifest.json` directly—verify `total_rows_written` equals the curated input count so zero molecules are silently dropped.

4. **pH-Aware Protonation & 3D Conformer Generation (`prepare_ligands_3d`)**
   - Protonation state at `ph=7.0` is critical for electrostatically gated pockets (e.g., positively charged arginine clamps such as COI1 Arg85/Arg409/Arg496).
   - Use `backend="openbabel"` (`output_format="pdbqt"` or `"sdf"`) for open-source local/cluster docking (`vina`/`gnina`/`smina`).
   - Use `backend="ligprep"` with a cluster profile (e.g., `pbs_gpu`) for Schrödinger Epik ionization + OPLS_2005 3D generation prior to Glide docking.
