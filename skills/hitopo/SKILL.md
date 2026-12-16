---
name: hitopo
description: "在 HITopo 仓库中开发或排查分层分子图、GCN/GAT/GINE 模型，执行预处理、训练、评估、预测、模型部署与推理服务封装，或残基归因。适用于该项目的代码与实验任务；一般分子建模问题不触发。"
---

# HITopo

帮助完成 HITopo（Hierarchical Interaction Topology）的开发与实验，保持图拓扑、消融定义和实验协议一致。按用户当前任务使用知识，不因启用 skill 自动执行完整实验流程。

## 定位与按需阅读

从当前工作区定位仓库根目录，确认存在 `model/build_model.py`、`data/dataset.py` 和 `config/`。仓库随附的本 skill 位于 `.agents/skills/hitopo/`；通过全局链接使用时，可解析链接找到所属仓库。以下源码路径均相对仓库根目录，命令也从根目录运行。

| 当前任务 | 阅读参考 | 主要源码入口 |
| --- | --- | --- |
| 改特征、构图、批处理、模型或消融 | [图与模型契约](references/graph-model.md) | `data/dataset.py`、`data/dataloader.py`、`model/` |
| 准备数据、训练、评估、预测、环境排错 | [实验工作流](references/workflows.md) | `utils/config.py`、`train.py`、`test.py`、`inference.py` |
| 打包模型、部署 CPU/GPU 推理、封装服务 | [模型部署](references/deployment.md) | `inference.py`、`dataprep_workflow.py`、`environment.yml` |
| 残基归因、能量最小化、MM/GBSA 对照 | [归因与物理分析](references/attribution.md) | `data/*_min.py`、`residue_attribution.py`、`analysis/` |

只读相关参考，再核对当前源码。参考描述的是已检查的实现，不替代后续版本的代码。README 的科学背景有用，但部分文件名、输入命名和运行方式与源码不同。

## 核心约束

- HITopo 分离成键/非键相互作用，并通过原子、键、角的层间关联建模高阶拓扑；GCN、GAT、GINE 是可替换骨干。修改共享机制时检查三种实现，用户只要求某个骨干时保持该范围。
- 六组图按同一个复合物顺序对应，不能独立过滤或洗牌。改构图时同时核对批量构图、`dataprep_workflow.py` 的单样本构图，以及受影响的最小化流程。
- 配置顺序是 JSON → CLI 覆盖 → `apply_variant()` → `build_model()`。消融预设会再次设置拓扑开关；不能把某个 CLI 开关的输入值当作最终生效值。
- 预测目标是 CSV 中的 `-logKd/Ki`。区分该亲和力尺度、归因换算的 kcal/mol 和 MM/GBSA 分解能量。
- checkpoint 是 `state_dict`，推理需要匹配的模型配置、特征语义和预处理；不要通过忽略不匹配权重掩盖配置问题。
- 当前推理缓存不校验配体或参数。涉及新配体、结构或 cutoff 时，先核实缓存来源，优先使用独立工作目录。

## 完成与验证

按改动选择最小但有意义的验证：配置改动检查解析后与应用变体后的值；构图改动检查跨图对齐、索引范围和批处理偏移；模型改动检查相关骨干/变体的前向与必要的反向；归因改动检查实际消费的图是否被扰动。

`example_dataset/example.pt` 和示例结构可用于小规模验证，先检查文件内容和依赖是否适合当前任务。`test.py` 是模型评估入口，不是单元测试套件。训练包含 BatchNorm，训练态验证避免单样本批次；指标验证需足够样本，常量标签的 Pearson 相关系数没有解释意义。

复现实验时记录实际配置、数据划分、seed/fold、checkpoint 与输出路径，并报告缺失或跳过的样本。只做语法、配置或前向检查时，准确说明验证范围，不把它描述为完成训练或复现论文指标。

## DrugSkills 集成入口

- **项目源码默认位置**：`hpc.example.edu:/path/to/HITopo`（本地使用时可通过环境变量 `HITOPO_REPO=/path/to/HITopo` 指定）。
- **随附辅助脚本**：`python3 skills/hitopo/scripts/hitopo_tool.py status`（检查本机仓库与 Torch/PyG/RDKit 依赖）、`remote-status`（检查 `hpc.example.edu` 远端仓库）以及 `infer`（自动将 PDB/MOL2 复制到独立临时目录运行 `inference.py`，规避同目录 `inference_graph.pt` 缓存污染）。
- **与上下游 Skill 衔接**：可承接 `hierarchical-docking` 产出的已定位蛋白–配体复合物进行深度学习亲和力（`-logKd/Ki`）重打分与残基归因，并与 `mmgbsa-mechanism` 的物理分解能进行一致性对照。
