---
name: retro-t5
description: 使用 Retro T5 服务进行单步逆合成预测、多步路线规划及 SMILES 分子信息查询，适用于指定目标分子、起始物库存和搜索深度的计算任务。
---

# Retro T5

优先使用可用的 `retro_*` MCP 工具。没有这些工具时，用 HTTP 接口完成同样的任务，见 [references/http-api.md](references/http-api.md)。服务地址取用户指定值或 `RETRO_T5_URL`，默认 `http://127.0.0.1:9007`。模型运行在独立后端；此 skill 不包含权重。

## 调用流程

- 先检查 `retro_health`。`model_loaded=false` 表示 HTTP 服务可达但模型尚未加载；首次预测可能需要更长时间。连接失败时报告具体错误，不假装已经运行预测。
- 单步预测使用 `retro_predict`，候选数不超过健康检查中的 `max_candidates`。需要可取消时先生成唯一 `request_id` 并保存，再提交预测。
- 多步规划使用 `retro_create_plan`，默认 `strategy=search`、`max_depth=3`；只有用户选择或任务需要已配置的 LLM 时才用 `agent`。目标和库存传原始 SMILES。不要编造库存；未给库存可用空列表，并说明其无法据此闭合路线。
- 保存返回的任务 `id`，调用 `retro_get_plan` 查询。`queued` / `running` 才继续轮询，间隔约 2–5 秒；约 60 秒仍未完成时给出进度和任务 ID，按用户要求继续等待或返回当前状态。不要重复提交来查询进度。
- `closed`、`partial`、`cancelled`、`failed`、`interrupted` 为终止状态。报告 `reason`、路线步骤及未解决的 `open` 叶子。继续搜索时从最新路线复制 `steps` 和 `leaf`，使用 `retro_continue_plan`；深度已到上限或前缀已耗尽的叶子不能继续。
- 用户要求停止时调用相应取消工具，之后查询规划状态确认。客户端超时或断开不代表后端已取消；不要自动重试创建/继续任务。HTTP 409 表示状态冲突，503 表示队列满，应检查状态或等待后再按需调用。

## 解释结果

- `topk`、`score`、`log_prob` 按索引一一对应，过滤和去重后候选可能少于请求数量。点分隔的 SMILES 表示该候选中的多个前体片段。
- 单步接口的过滤仅保证 SMILES 可解析及整体候选去重。目标原样重复、没有有效拆解等候选应标注需审查，不能因相对分数较高就认定为合理反应。
- `score` 是单次生成内部归一化的相对分数，不是成功概率，不能直接跨前缀比较；`log_prob` 是包含 beam 惩罚的生成分数。
- `<RX_1>` 至 `<RX_10>` 的化学类别尚未核对，不能自行给编号指定反应名称。
- `closed` 仅表示某路线所有叶子均匹配用户库存，不代表实验验证、可采购性、收率或反应条件。`partial` 应保留已找到的路线，并指出开放前体与停止原因。
- 规范 SMILES、分子式、分子量可通过 `retro_molecules` 的实际返回值辅助展示；逐项检查无效 SMILES 的错误。不要把模型预测包装成已验证的实验事实。

## DrugSkills 集成入口

- **后端源码与服务位置**：`hpc.example.edu:/path/to/retro_t5`（内置 `manage_service.sh` HTTP 服务端口 `9007` 与独立 MCP 入口 `retro_mcp.py`）。
- **随附辅助脚本**：无 `retro_*` MCP 时可直接调用 `python3 skills/retro-t5/scripts/retro_t5_tool.py`（支持 `health`、`remote-health`、`predict`、`create-plan`、`get-plan`、`continue-plan`、`cancel-plan`、`molecules`，自动对本机回环地址绕过代理）。
- **与上下游 Skill 衔接**：可承接 `hierarchical-docking` / `hitopo` / `mmgbsa-mechanism` 遴选出的候选先导 SMILES，快速评估单步拆解与多步逆合成路线可行性。
