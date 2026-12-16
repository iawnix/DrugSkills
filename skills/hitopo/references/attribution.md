# 残基归因与物理一致性分析

## 独立数据流程

普通数据包不保证包含归因所需 `atom_graph.res_ids`。`data/dataset_min.py` 从最小化结构构图，将每个原子映射到残基编号，配体 `MOL` 记为 `-1`。不要对普通图随意补编号后声称复现了最小化实验。

以下命令从仓库根目录运行，替换路径并检查 AmberTools 程序可用后，按任务执行所需阶段：

```bash
python -m data.dataprep_min --index_file /path/to/index.csv --work_dir /path/to/data_root --num_workers 1
python -m data.dataset_min --index_file /path/to/index.csv --work_dir /path/to/data_root --output /path/to/min_graphs.pt
bash analysis/run_gbas.sh /path/to/data_root
python residue_attribution.py --config /path/to/training_config.json --graph_pt_path /path/to/min_graphs.pt --save_dir /path/to/attr --model_paths '["/path/to/best.pt"]'
```

两个 `_min` 模块包含相对导入，使用 `python -m data...`；README 的直接脚本运行方式可能导入失败。仓库实际脚本名是 **`run_gbas.sh`**，不是 README 写的 `run_gbsa.sh`。该脚本消费每个复合物的 `com.top`、`pro.top`、`lig.top`、`min.pdb`，在 `gbsa/` 下调用 `MMPBSA.py -O`，会覆盖已有相应结果。复用已有产物前确认来源，不能把脚本最后的完成提示当作所有子任务成功。

`dataset_min.py` 读取 `complex_5A_em.pdb`、移除氢并写 `complex_5A_em_noH.pdb`。仅需分析现有归因 CSV 时，无须重跑最小化或模型推理。

## 归因定义与实现核验

算法删除某一残基与配体之间的边，再与基线预测比较；不是删掉残基节点，也不是梯度归因。当前公式是：

```text
delta = base_pred - pred_cut
ddG(kcal/mol) = -1.363 * delta
```

输出 `<pdbid>_residue_attribution.csv`，字段为 `resid`、`label`、`base_pred`、`pred_cut`、`delta`、`ddG(kcal/mol)`。按该约定，正 delta 对应负 ddG，即有利贡献；解释或改公式时核对后续符号指标。

当前源码存在需要在相关任务中处理的图选择不一致：

| variant | 模型用于原子消息传递的图 | 当前归因选择的删边图 |
| --- | --- | --- |
| `full` / `noci` / `noho` | `nb_atom` + `bd_atom` | `nb_atom` |
| `unig` | `atom` | `nb_atom` |
| `base` | `atom` | `atom` |
| `nb` | `nb_atom` | `atom` |

`residue_attribution.py` 当前用 `variant in ["base", "nb"]` 选择 atom 图，与 `nb` / `unig` 的实际模型分支不符。处理这两种变体的归因时先重新核对当前实现，并按任务修正或明确结果限制；不要默认全零贡献是物理结论。验证扰动发生于实际消费的图、删除边的两方向及对应 `edge_attr`，保留其余节点和属性。预测差值不必对每个残基都非零，测试不应强制这一点。

## 与 MM/GBSA 对齐

```bash
python analysis/summary.py --model_attr_dir /path/to/attr --work_dir /path/to/data_root --out_dir /path/to/energy
python analysis/spearman.py --attr_dir /path/to/attr --energy_dir /path/to/energy --energy_suffix pocket_decomp --out_csv /path/to/spearman.csv
python analysis/accuracy_recall.py --attr_dir /path/to/attr --energy_dir /path/to/energy --out_csv /path/to/accuracy_recall.csv
```

`summary.py` 导出 `<pdbid>_pocket_decomp.csv`。后两个脚本按 `resid` 做 inner join，对比归因 `ddG(kcal/mol)` 与分解能 `ETOTAL`。先确认结构处理和 Amber 的残基编号一致；当前图仅存数字残基编号，未编码链/插入码，多链编号重复时不能仅凭合并成功认定匹配正确。

Spearman 至少需要 3 个匹配残基；符号准确率/有利残基召回率至少需要 5 个。报告匹配与排除数量；没有有利残基时 recall 为 NaN。物理与模型的有利贡献均用能量 `< 0` 判定，不改用 `delta < 0`。

这些结果度量残基层面的相对一致性。不要将模型亲和力、边删除贡献和 MM/GBSA 能量视为可互换的观测量。
