# 实验工作流

## 环境与运行入口

从仓库根目录运行。环境基线见 `environment.yml`：Python 3.12、PyTorch 2.6.0/cu124、PyG 2.7.0，包含对应 PyG 扩展 wheel 源。排查导入失败时先确认解释器、Torch/CUDA/扩展版本组合；不要把缺少依赖误判为模型实现问题。预处理还用到 RDKit、ParmEd、MDAnalysis、PDBFixer/OpenMM 和命令行 `obabel`；最小化与 MM/GBSA 另外依赖 AmberTools 可执行程序。

下面含 `/path/to/` 的命令是参数模板，实际运行前替换输入及输出位置。配置里的默认 `data_processed/`、`outputs/` 路径和论文 checkpoint 不保证存在；先核对当前文件，不假设示例包是完整 benchmark。

## 普通数据准备

批量预处理实际要求：

```text
data_root/<pdbid>/<pdbid>_protein.pdb
data_root/<pdbid>/<pdbid>_ligand.mol2
```

CSV 至少含 `pdbid` 和 `-logKd/Ki`。普通预处理把 ID 转成小写，构图直接使用 CSV 值，因此统一 CSV、目录和文件名的大小写。README 中未带 ID 的 `protein.pdb`/`ligand.mol2` 不是当前批量脚本的匹配规则。

```bash
python -m data.generate_data_csv --index_file /path/to/INDEX --output /path/to/index.csv
python -m data.dataprep --index_file /path/to/index.csv --work_dir /path/to/data_root --num_workers 1
python -m data.dataset --index_file /path/to/index.csv --work_dir /path/to/data_root --output /path/to/graphs.pt
```

`--num_workers 1` 适合初次小样本排错，可按任务资源调整。预处理输出 `complex_5A.pdb`，构图读取它，非键 cutoff 固定为 6 Å。这两个值与单样本构图的 `pocket_distance`、`cutoff` 应按实验语义一致设置；更改口袋距离需要同步核对文件名和读取位置。

预处理发现已有口袋文件会跳过；图构建也会跳过缺少口袋文件的 ID。核对生成数量与遗漏原因，不能只看退出码。修改输入后使用新的工作目录或有针对性地更新缓存。

## 配置与训练

`utils/config.py` 只接受 `--key value` 成对覆盖已有 JSON 字段；列表和字典使用 JSON 字符串。未定义的字段不能直接通过 CLI 添加；如需 `cutoff`，可先在任务专用配置副本中定义。`apply_variant()` 在覆盖后运行，会重新设置四个拓扑开关。

```bash
python train.py --config config/config_cleansplit_gine.json --variant full --fold 0 --out_dir /path/to/run
python train.py --config config/config_temporalsplit_gine.json --variant noci --seed 42 --out_dir /path/to/run
```

- CleanSplit/PDBbind2020：读取 `graph_pt_path`，按 `split_json_template.format(fold=...)` 中的 `train`、`validation` 划分。一次命令只训练一个 fold。缺失 ID 会被过滤，重复 `pdbid` 会在映射中覆盖，因此检查实际划分数量、唯一性和交集。
- Temporal split：分别读取 `train_graph_pt_path`、`valid_graph_pt_path`。保持协议，不用测试集选择 checkpoint。
- 最优 checkpoint 依据验证 MSE，保存裸 `state_dict`；同目录保存最终参数 JSON 和训练日志。CleanSplit/PDBbind 文件名用 `_f<fold>`，temporal 用 `_s<seed>`。选择不同 `out_dir` 区分同名实验。
- 训练 loader 调用没有传 `args.seed`，其排列使用 `data_loader()` 默认 seed 42；`set_seed()` 只设置 Torch 的随机种子。复现时区分这些行为，不声称 `--seed` 已覆盖全部随机源。
- 初步训练验证可覆盖 `--epochs 1 --device cpu`，但先提供有效的小型训练/验证数据和独立输出目录。默认 epochs 为 5000；不要把普通排错命令无意变成长训练。

## 评估与单复合物预测

```bash
python test.py --config /path/to/training_config.json --model_paths '["/path/to/best.pt"]' --out_dir /path/to/eval
python inference.py --config /path/to/training_config.json --protein_pdb /path/to/protein.pdb --ligand_mol2 /path/to/ligand.mol2 --model_paths '["/path/to/best.pt"]'
```

模型配置必须匹配 checkpoint；`model_paths` 是非空列表，多个 checkpoint 使用算术平均。`test.py` 按 `data_mode` 加载该协议的全部测试集合，输出逐复合物预测 CSV、Pearson r/MSE/RMSE 汇总与评估配置。

Temporal 评估实际使用 `test.py::get_test_sets()` 的 `pdbbind19_graph_pt_path`。`utils/data_utils.py` 中另有同名函数，使用 `test19_graph_pt_path`，但当前评估入口没有调用它。排错先追踪调用方，不只改同名工具函数。

单复合物预测在蛋白文件所在目录保存并直接复用 `inference_graph.pt`，缓存键不含配体、结构内容或构图参数。对新配体使用独立复合物目录并复制所需输入，避免旧缓存污染结果；预处理的 `complex.pdb` 等中间文件也写在输入附近。

训练和评估入口只对字面值 `device == "cuda"` 自动回退 CPU；推理和归因使用 `startswith("cuda")`。无 GPU 时显式用 `--device cpu`，不要假设 `cuda:0` 在所有入口都能自动回退。
