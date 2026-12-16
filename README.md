<div align="center">

# DrugSkills

**Self-Contained Open Agent Skills, MCP Server, JSON CLI & Pluggable HPC Toolkit for Drug Discovery**

[![CI](https://github.com/iawnix/DrugSkills/actions/workflows/ci.yml/badge.svg)](https://github.com/iawnix/DrugSkills/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Skills: 8](https://img.shields.io/badge/Open%20Skills-8-2ea44f.svg)](SKILL_INDEX.json)

**English** | [简体中文](README.zh-CN.md)

</div>

![DrugSkills Conceptual Architecture](docs/architecture_concept.png)

**DrugSkills** is a **100% self-contained, clone-and-run** protocol stack for structure-based drug and agrochemical discovery. Rather than locking scientific workflows into a bespoke agent framework, DrugSkills packages deterministic computational chemistry and AI engines into standard **Open Agent Skills**, a zero-dependency **MCP Server (`cadd-mcp`)**, and a **JSON CLI (`cadd-cli`)** backed by pluggable local GPU and HPC executors.

- **8 Modular Open Skills** (`skills/*/SKILL.md` + standalone executable `scripts/*_tool.py` + `references/`) covering the full Target-to-Synthesis pipeline
- **26 Deterministic Tools** exposed identically through MCP (`stdio` JSON-RPC 2.0) and CLI
- **7 Declarative Cluster Profiles** supporting Local GPU workstations, PBS Pro, Slurm, and SSH + `rsync` HPC clusters
- **One-Click Deployment** via `setup.sh`, `pyproject.toml`, `env/environment.yml`, `env/Dockerfile`, and `env/deploy_to_hpc.sh`
- **Harness-Agnostic**: seamlessly plugs into **Antigravity**, **OpenAI Codex**, **Pi Agent**, and **DeepSeek Harness**

---

## 1. Quick Environment Setup & Verification

```bash
git clone https://github.com/iawnix/DrugSkills.git
cd DrugSkills

# Option A: Instant zero-network check using your existing Python environment
./setup.sh --check

# Option B: Create an isolated .venv (auto-uses uv or python3 -m venv) + run full tests
./setup.sh

# Option C: Install with local open-source chemistry (RDKit + AutoDock Vina + SciPy)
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

Generate or apply configuration files for your preferred agent harness in one command:

```bash
# Preview harness configs
python3 adapters/install_skills.py antigravity
python3 adapters/install_skills.py codex
python3 adapters/install_skills.py pi-agent
python3 adapters/install_skills.py deepseek-harness

# Apply directly into Codex or Pi Agent
python3 adapters/install_skills.py codex --apply
python3 adapters/install_skills.py pi-agent --apply
```

---

## 3. Eight Modular Skills (Target-to-Synthesis Pipeline)

Every skill is self-contained with its own `SKILL.md` operational protocol and runnable `scripts/*_tool.py` entry point:

| Stage | Skill | Skill Doc | Runnable Script | Core Capabilities |
| :--- | :--- | :--- | :--- | :--- |
| **0 · Foundation** | `cluster-dispatch` | [`SKILL.md`](skills/cluster-dispatch/SKILL.md) | [`cluster_tool.py`](skills/cluster-dispatch/scripts/cluster_tool.py) | Live `probe_cluster`, Local/PBS/Slurm/SSH profiles, `/scratch` staging, GPU UUID binding, async `submit → poll → fetch` |
| **1 · Structure** | `structure-prep` | [`SKILL.md`](skills/structure-prep/SKILL.md) | [`structure_tool.py`](skills/structure-prep/scripts/structure_tool.py) | PDB loop & cofactor (`InsP5`) audit, AlphaFold 3 / Boltz / ColabFold dispatch, pocket box extraction, receptor PDBQT prep |
| **2 · Library** | `mollib-curation` | [`SKILL.md`](skills/mollib-curation/SKILL.md) | [`mollib_tool.py`](skills/mollib-curation/scripts/mollib_tool.py) | $O(1)$-memory streaming inspect for 10M+ libraries, Tice/Lipinski/PAINS curation (RDKit / OpenBabel), sharding, pH 7.0 3D prep |
| **3 · Docking** | `hierarchical-docking` | [`SKILL.md`](skills/hierarchical-docking/SKILL.md) | [`docking_tool.py`](skills/hierarchical-docking/scripts/docking_tool.py) | Redocking RMSD QC (`<= 2.0 Å`), parallel/resumable Glide / Vina / GNINA CNN / Smina docking, funnel & diversity picking |
| **4 · HITopo** | `hitopo` | [`SKILL.md`](skills/hitopo/SKILL.md) | [`hitopo_tool.py`](skills/hitopo/scripts/hitopo_tool.py) | Hierarchical Interaction Topology GNN (GCN/GAT/GINE) $-\log K_d/K_i$ rescoring, ablation/deployment & edge-deletion residue attribution |
| **5 · MD Sim** | `md-simulation` | [`SKILL.md`](skills/md-simulation/SKILL.md) | [`md_tool.py`](skills/md-simulation/scripts/md_tool.py) | RESP/AM1-BCC parameterization, `ff14SB/GAFF2/TIP3P` + `InsP5` system build, 4-stage min/heat/dens + NPT GPU MD, `mdout`/RMSD audit |
| **6 · MM-GBSA** | `mmgbsa-mechanism` | [`SKILL.md`](skills/mmgbsa-mechanism/SKILL.md) | [`mmgbsa_tool.py`](skills/mmgbsa-mechanism/scripts/mmgbsa_tool.py) | `ante-MMPBSA.py`, single & dual-perspective MM-GBSA ($\Delta G_{\text{lig}}$ & $\Delta G_{\text{degron}}$), 3-zone decomp & polarity classification |
| **7 · Retro-T5** | `retro-t5` | [`SKILL.md`](skills/retro-t5/SKILL.md) | [`retro_t5_tool.py`](skills/retro-t5/scripts/retro_t5_tool.py) | Single-step retrosynthesis, multi-step inventory-guided route planning & SMILES lookup via Retro-T5 MCP/HTTP service (port `9007`) |

---

## 4. Direct Invocation (Skill Scripts, CLI & MCP)

### Direct Skill Script (Zero MCP, Zero `PYTHONPATH` Setup)
```bash
python3 skills/cluster-dispatch/scripts/cluster_tool.py probe_cluster --args-json '{"profile_name": "local"}'
python3 skills/hierarchical-docking/scripts/docking_tool.py --list
python3 skills/hitopo/scripts/hitopo_tool.py status
python3 skills/retro-t5/scripts/retro_t5_tool.py health
```

### Unified CLI & MCP Server
```bash
# List all 26 core tools via CLI
cadd-cli list-tools

# Start zero-dependency stdio MCP server (exposes tools + cadd://skills/* resources & prompts)
cadd-mcp
```

---

## 5. Pluggable HPC Cluster Profiles

Declarative YAML templates live in [`configs/profiles/`](configs/profiles/):
- `local.yaml` — local workstation / GPU execution
- `pbs_gpu.yaml`, `pbs_amber_gpu.yaml` — direct PBS Pro job submission
- `slurm_gpu.yaml` — direct Slurm job submission
- `ssh_hpc_docking.yaml`, `ssh_hpc_amber.yaml`, `ssh_hpc_af3.yaml` — remote SSH + `rsync` submission to external HPC clusters

To add private cluster credentials or hostnames without committing them to git, create a `*.local.yaml` file (automatically ignored by `.gitignore`) and register it via `register_cluster_profile`.

---

## 6. Repository Structure

```text
DrugSkills/
├── docs/                  # Conceptual architecture diagrams (PNG/JPG)
├── skills/                # 8 self-contained Open Skills (SKILL.md + scripts/ + references/)
├── src/cadd_kit/          # Deterministic core engines, executors, CLI & zero-dep MCP server
├── configs/profiles/      # Declarative Local / PBS / Slurm / SSH HPC profile templates
├── adapters/              # One-click installers for Antigravity, Codex, Pi Agent, DeepSeek
├── env/                   # Conda environment.yml, Dockerfile, HPC deploy script
├── tests/                 # Automated pytest verification suite
├── SKILL_INDEX.json       # Machine-readable registry of all 8 skills and tools
└── setup.sh               # One-click bootstrap and self-check script
```

---

## License

Released under the [MIT License](LICENSE).
