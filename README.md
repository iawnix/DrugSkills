# DrugSkills — Self-Contained Open Agent Skills, MCP Server & HPC Toolkit for Drug Discovery

![DrugSkills Conceptual Architecture](docs/architecture_concept.png)

A **100% self-contained, clone-and-run** scientific toolkit combining:
- **8 Open Agent Skills** (`skills/*/SKILL.md` + bundled executable `scripts/*_tool.py` + `references/`)
- **26 Deterministic Tools** exposed identically via **Zero-Dep MCP Server (`cadd-mcp`)** and **JSON CLI (`cadd-cli`)**
- **7 Declarative Cluster Profiles** (Local workstation, PBS Pro, Slurm, SSH+rsync HPC)
- **One-Click Environment Deployment** (`setup.sh`, `pyproject.toml`, `env/environment.yml`, `env/Dockerfile`, `env/deploy_to_hpc.sh`)

Seamlessly plugs into **Antigravity**, **OpenAI Codex**, **Pi Agent**, and **DeepSeek Harness** with zero custom agent framework lock-in.

---

## 1. Quick Environment Setup & Verification

```bash
# Option A: Instant zero-network check using existing Python environment
./setup.sh --check

# Option B: Create an isolated .venv (auto-uses uv or python3 -m venv) + run full tests
./setup.sh

# Option C: Install with full local open-source chemistry (RDKit + AutoDock Vina + SciPy)
./setup.sh --with-chem

# Option D: Create full Conda/Mamba environment (Python 3.12 + RDKit + OpenBabel + Vina)
./setup.sh --conda

# Option E: Deploy cleanly to a remote HPC cluster (e.g., hpc.example.edu)
./env/deploy_to_hpc.sh hpc.example.edu ~/soft/DrugSkills

# Option F: Build reproducible container image
docker build -f env/Dockerfile -t drugskills:latest .
```

---

## 2. Mount into Any Agent Harness

```bash
# Preview configs
python3 adapters/install_skills.py antigravity
python3 adapters/install_skills.py codex
python3 adapters/install_skills.py pi-agent
python3 adapters/install_skills.py deepseek-harness

# Or apply directly into Codex / Pi Agent in one command:
python3 adapters/install_skills.py codex --apply
python3 adapters/install_skills.py pi-agent --apply
```

---

## 3. Eight Modular Skills (Each with Bundled `SKILL.md` + `scripts/`)

| Stage | Skill | Skill Doc | Direct Runnable Script | Core Capabilities |
| :--- | :--- | :--- | :--- | :--- |
| **0 · Foundation** | `cluster-dispatch` | `skills/cluster-dispatch/SKILL.md` | `skills/cluster-dispatch/scripts/cluster_tool.py` | Live `probe_cluster`, Local/PBS/Slurm/SSH profiles, `/scratch` staging, GPU UUID binding, async `submit → poll → fetch` |
| **1 · Structure** | `structure-prep` | `skills/structure-prep/SKILL.md` | `skills/structure-prep/scripts/structure_tool.py` | PDB loop/cofactor (`InsP5`) audit, AlphaFold 3 / Boltz / ColabFold dispatch, pocket box, receptor PDBQT prep |
| **2 · Library** | `mollib-curation` | `skills/mollib-curation/SKILL.md` | `skills/mollib-curation/scripts/mollib_tool.py` | O(1) 10M+ streaming inspect, Tice/Lipinski/PAINS curation (RDKit / OpenBabel exact), sharding, pH 7.0 3D prep |
| **3 · Docking** | `hierarchical-docking` | `skills/hierarchical-docking/SKILL.md` | `skills/hierarchical-docking/scripts/docking_tool.py` | Redocking RMSD QC (`<= 2.0 Å`), parallel/resumable Glide / Vina / GNINA CNN / Smina docking, funnel & diversity picking |
| **4 · MD** | `md-simulation` | `skills/md-simulation/SKILL.md` | `skills/md-simulation/scripts/md_tool.py` | RESP/AM1-BCC parameterization, `ff14SB/GAFF2/TIP3P` + `InsP5` build, 4-stage min/heat/dens + NPT GPU MD, `mdout`/RMSD audit |
| **5 · Free Energy** | `mmgbsa-mechanism` | `skills/mmgbsa-mechanism/SKILL.md` | `skills/mmgbsa-mechanism/scripts/mmgbsa_tool.py` | `ante-MMPBSA.py`, single & dual-perspective MM-GBSA ($\Delta G_{\text{lig}}$ & $\Delta G_{\text{degron}}$), 3-zone decomp & polarity classification |
| **6 · AI Scoring & Attribution** | `hitopo` | `skills/hitopo/SKILL.md` | `skills/hitopo/scripts/hitopo_tool.py` | Hierarchical Interaction Topology GNN (GCN/GAT/GINE) `-logKd/Ki` scoring, ablation/deployment & edge-deletion residue attribution (`hpc.example.edu:/path/to/HITopo`) |
| **7 · Retrosynthesis** | `retro-t5` | `skills/retro-t5/SKILL.md` | `skills/retro-t5/scripts/retro_t5_tool.py` | Single-step retrosynthesis, multi-step inventory-guided route planning & SMILES lookup via Retro T5 MCP/HTTP (`hpc.example.edu:/path/to/retro_t5`, port `9007`) |

Example direct script invocation (works with zero MCP and zero `PYTHONPATH` setup):
```bash
python3 skills/cluster-dispatch/scripts/cluster_tool.py probe_cluster --args-json '{"profile_name": "local"}'
python3 skills/hierarchical-docking/scripts/docking_tool.py --list
```
