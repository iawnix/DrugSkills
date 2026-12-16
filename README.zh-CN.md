<div align="center">

# DrugSkills

**开箱即用的药物发现 Open Agent Skills、MCP 服务器、JSON CLI 与可插拔 HPC 调度工具集**

[![CI](https://github.com/iawnix/DrugSkills/actions/workflows/ci.yml/badge.svg)](https://github.com/iawnix/DrugSkills/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Skills: 8](https://img.shields.io/badge/Open%20Skills-8-2ea44f.svg)](SKILL_INDEX.json)

[English](README.md) | **简体中文**

</div>

![DrugSkills 极简概念架构图](docs/architecture_concept.png)

**DrugSkills** 是一套 **100% 自包含、克隆即用** 的计算药物与农药发现协议栈。我们不重复造轮子开发封闭的 Agent 框架，而是将确定性的计算化学、分子模拟与 AI 算法引擎封装为标准 **Open Agent Skills**、零依赖 **MCP 服务器（`cadd-mcp`）** 与 **JSON CLI（`cadd-cli`）**，底层通过可插拔算力执行器无缝对接本地 GPU 工作站与远端 HPC 超算集群。

- **8 个模块化 Open Skills**（`skills/*/SKILL.md` + 独立可执行脚本 `scripts/*_tool.py` + `references/`），贯通「靶点结构准备 → 虚拟筛选 → AI 打分归因 → 分子动力学 → 自由能机制 → 逆合成规划」全流程
- **26 个确定性核心工具**，通过标准 MCP（`stdio` JSON-RPC 2.0）与 JSON CLI 同源暴露
- **7 套声明式算力配置模板**，覆盖本地工作站、PBS Pro、Slurm 以及 SSH + `rsync` 远端超算集群
- **一键部署与验证**：内置 `setup.sh`、`pyproject.toml`、`env/environment.yml`、`env/Dockerfile` 与 `env/deploy_to_hpc.sh`
- **零框架绑定**：无缝挂载至 **Antigravity**、**OpenAI Codex**、**Pi Agent** 与 **DeepSeek Harness**

---

## 1. 快速安装与环境自检

```bash
git clone https://github.com/iawnix/DrugSkills.git
cd DrugSkills

# 方式 A：零联网快速自检（使用当前系统 Python 环境校验工具与测试集）
./setup.sh --check

# 方式 B：一键创建隔离虚拟环境 .venv（自动优先使用 uv 或 python3 -m venv）并运行全量测试
./setup.sh

# 方式 C：安装本地开源化学后端（RDKit + AutoDock Vina + SciPy）
./setup.sh --with-chem

# 方式 D：创建完整 Conda/Mamba 环境（Python 3.12 + RDKit + OpenBabel + Vina）
./setup.sh --conda

# 方式 E：一键同步并部署至远端 HPC 集群（如 hpc.example.edu）
./env/deploy_to_hpc.sh hpc.example.edu ~/soft/DrugSkills

# 方式 F：构建可复现 Docker 容器镜像
docker build -f env/Dockerfile -t drugskills:latest .
```

---

## 2. 一键挂载到主流 Agent 平台

通过内置适配器脚本，一键生成或写入对应 Agent 平台的 MCP 与 Skills 配置：

```bash
# 预览各平台挂载配置
python3 adapters/install_skills.py antigravity
python3 adapters/install_skills.py codex
python3 adapters/install_skills.py pi-agent
python3 adapters/install_skills.py deepseek-harness

# 直接一键写入 Codex 或 Pi Agent 本地配置
python3 adapters/install_skills.py codex --apply
python3 adapters/install_skills.py pi-agent --apply
```

---

## 3. 八大模块化 Skills（Target-to-Synthesis 全流程）

每个 Skill 均包含独立的规范文档 `SKILL.md` 与可直接运行的独立脚本 `scripts/*_tool.py`：

| 阶段 | Skill 名称 | 规范文档 | 独立运行脚本 | 核心能力 |
| :--- | :--- | :--- | :--- | :--- |
| **0 · 算力底座** | `cluster-dispatch` | [`SKILL.md`](skills/cluster-dispatch/SKILL.md) | [`cluster_tool.py`](skills/cluster-dispatch/scripts/cluster_tool.py) | `probe_cluster` 实时环境探测、Local/PBS/Slurm/SSH 配置管理、`/scratch` 暂存、GPU UUID 绑定、异步 `submit → poll → fetch` 生命周期调度 |
| **1 · 靶点结构** | `structure-prep` | [`SKILL.md`](skills/structure-prep/SKILL.md) | [`structure_tool.py`](skills/structure-prep/scripts/structure_tool.py) | PDB 缺失环与辅因子（如 `InsP5`）审计、AlphaFold 3 / Boltz / ColabFold 预测派发、口袋网格框提取、受体 PDBQT 准备 |
| **2 · 分子库清洗** | `mollib-curation` | [`SKILL.md`](skills/mollib-curation/SKILL.md) | [`mollib_tool.py`](skills/mollib-curation/scripts/mollib_tool.py) | 千万级分子库 $O(1)$ 内存流式巡检、Tice/Lipinski/PAINS 规则清洗（RDKit / OpenBabel）、并行分片、pH 7.0 3D 构象准备 |
| **3 · 分层对接** | `hierarchical-docking` | [`SKILL.md`](skills/hierarchical-docking/SKILL.md) | [`docking_tool.py`](skills/hierarchical-docking/scripts/docking_tool.py) | 重对接 RMSD 质控（`<= 2.0 Å`）、Glide / Vina / GNINA CNN / Smina 并行断点续跑对接、漏斗汇总与骨架多样性优选 |
| **4 · HITopo** | `hitopo` | [`SKILL.md`](skills/hitopo/SKILL.md) | [`hitopo_tool.py`](skills/hitopo/scripts/hitopo_tool.py) | 层次相互作用拓扑图神经网络（GCN/GAT/GINE）$-\log K_d/K_i$ 亲和力重打分、消融与部署模型推理、边删减残基级可解释性归因 |
| **5 · 分子动力学** | `md-simulation` | [`SKILL.md`](skills/md-simulation/SKILL.md) | [`md_tool.py`](skills/md-simulation/scripts/md_tool.py) | RESP/AM1-BCC 配体参数化、`ff14SB/GAFF2/TIP3P` + `InsP5` 体系构建、四步最小化/升温/平衡与 GPU NPT 生产模拟、`mdout`/RMSD 稳定性审计 |
| **6 · MM-GBSA** | `mmgbsa-mechanism` | [`SKILL.md`](skills/mmgbsa-mechanism/SKILL.md) | [`mmgbsa_tool.py`](skills/mmgbsa-mechanism/scripts/mmgbsa_tool.py) | `ante-MMPBSA.py` 拓扑剥离、单/双视角 MM-GBSA（$\Delta G_{\text{lig}}$ 与 $\Delta G_{\text{degron}}$）自由能计算、三区域残基分解与激动/拮抗极性判定 |
| **7 · Retro-T5** | `retro-t5` | [`SKILL.md`](skills/retro-t5/SKILL.md) | [`retro_t5_tool.py`](skills/retro-t5/scripts/retro_t5_tool.py) | 基于 Retro-T5 MCP/HTTP 服务（端口 `9007`）的单步逆合成预测、原料库约束多步路线规划与分子 SMILES 检索 |

---

## 4. 直接调用方式（Skill 脚本 / CLI / MCP）

### 直接运行 Skill 独立脚本（无需启动 MCP，无需手动设置 `PYTHONPATH`）
```bash
python3 skills/cluster-dispatch/scripts/cluster_tool.py probe_cluster --args-json '{"profile_name": "local"}'
python3 skills/hierarchical-docking/scripts/docking_tool.py --list
python3 skills/hitopo/scripts/hitopo_tool.py status
python3 skills/retro-t5/scripts/retro_t5_tool.py health
```

### 统一 CLI 与零依赖 MCP 服务器
```bash
# 通过 CLI 查看全部 26 个核心工具
cadd-cli list-tools

# 启动零依赖 stdio MCP 服务器（同时暴露 Tools 及 cadd://skills/* Resources/Prompts）
cadd-mcp
```

---

## 5. 可插拔 HPC 集群配置模板

声明式 YAML 模板位于 [`configs/profiles/`](configs/profiles/)：
- `local.yaml` — 本地工作站 / GPU 直接运行
- `pbs_gpu.yaml`、`pbs_amber_gpu.yaml` — PBS Pro 队列直投模板
- `slurm_gpu.yaml` — Slurm 队列直投模板
- `ssh_hpc_docking.yaml`、`ssh_hpc_amber.yaml`、`ssh_hpc_af3.yaml` — 远端 SSH + `rsync` 跨机调度模板

如需配置私有集群主机名或内部路径，请新建 `*.local.yaml`（已被 `.gitignore` 自动忽略），并通过 `register_cluster_profile` 注册，确保开源仓库零隐私泄露。

---

## 6. 仓库目录结构

```text
DrugSkills/
├── docs/                  # 极简概念架构图（PNG/JPG）
├── skills/                # 8 个自包含 Open Skills（SKILL.md + scripts/ + references/）
├── src/cadd_kit/          # 确定性核心计算引擎、算力执行器、CLI 与零依赖 MCP 服务器
├── configs/profiles/      # Local / PBS / Slurm / SSH 声明式集群配置模板
├── adapters/              # Antigravity / Codex / Pi Agent / DeepSeek 一键挂载器
├── env/                   # Conda environment.yml、Dockerfile 与 HPC 远程部署脚本
├── tests/                 # 自动化 pytest 验证测试集
├── SKILL_INDEX.json       # 机器可读的 8-Skill 与工具注册索引
└── setup.sh               # 一键环境引导与自检脚本
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源发布。
