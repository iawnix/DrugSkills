# 图与模型契约

## 文件格式与索引空间

`data/dataset.py` 与 `data/dataset_min.py` 保存六个等长列表。`utils/data_utils.py` 将列表键映射为短名；`dataprep_workflow.prepare_and_build_graphs()` 则返回短名对应的单个 `Data`，另有 `pocket_pdb`，不是同一种 `.pt` 容器。

| 数据集键 | 加载后的短名 | `model.forward()` 键 | 含义 |
| --- | --- | --- | --- |
| `atom_graphs` | `atom` | `atom_graph` | 原子节点，成键边与非键边合并 |
| `nb_atom_graphs` | `nb_atom` | `nb_atom_graph` | 原子节点，蛋白–配体跨分子距离边 |
| `bd_atom_graphs` | `bd_atom` | `bd_atom_graph` | 原子节点，成键边 |
| `bond_graphs` | `bond` | `bond_graph` | 键作为节点，角关系作为边 |
| `angle_graphs` | `angle` | `angle_graph` | 角作为节点，二面角/非正常二面角关系作为边 |
| `dihedral_graphs` | `dihedral` | `dihedral_graph` | 保存原子特征与四原子 `face` 索引的辅助对象 |

`dihedral_graph` 不等同于第四条独立消息传递支路。当前模型主要在 atom、bond、angle 三层计算；解释架构前检查实际 `forward()`。

- 三个原子图共享原子顺序。`coord` 是 `[N, 3]`，原子特征当前为 35 维；不要依据特征函数的注释声称已编码配体标记或手性，核对实际拼接内容。
- `nonbond_extraction()` 只连接一端属于 `MOL`、另一端不属于 `MOL` 的原子，默认 cutoff 为 6 Å，不是全体系的所有非键原子对。
- 距离、角、二面角的原始边特征均为标量；角以弧度表示。配置 `edge_dim=8` 指模型内的 RBF/Fourier 编码宽度，不是原始 `.pt` 边特征宽度。
- 高阶角度编码生成 `2 * (edge_dim // 2)` 个分量；当前实现开启高阶图时应使用正偶数 `edge_dim`，或同步修改编码与投影维度。
- 边被双向展开，特征必须按同一顺序展开。成键边列与 bond 节点、角边列与 angle 节点的对应不能独立排序或去重。
- `atom_graph.face` / `bd_atom_graph.face` 存三原子索引，`dihedral_graph.face` 存四原子索引，均属于原子索引空间；`bond_graph.edge_index` 属于键节点索引空间，`angle_graph.edge_index` 属于角节点索引空间。当前构图包含共享反向几何节点映射，改写时追踪 `bond_to_node`、`angle_to_node` 和相关 `cat/flip`。

## 批处理与构图修改

`data/dataloader.py` 先生成一套排列作用于全部六组列表，再创建六个 `shuffle=False` 的 PyG loader。训练与评估通过 `zip` 同步消费它们。保留这一配对关系，或使用能保证相同不变量的替代实现。

针对改动验证：六组列表长度与逐项 `pdbid` 一致；三个原子图的节点顺序一致；边数与边特征数一致；索引在各自节点域内；跨层关联列数与对应表示数一致。用至少两个不同大小的复合物检查 PyG 的 `edge_index`、`face` 偏移，单样本前向不足以验证批处理。

特征修改需要一起检查 `node_features_dim`、模型输入投影和旧 checkpoint 的兼容性。普通构图、最小化构图和单样本构图存在重复代码，修复一处不代表另外两处已同步。

## 消融与模型配置

以 `model/variants.py::apply_variant()` 的最终结果为准：

| variant | cross interaction | high order | separate NB/BD | NB only |
| --- | --- | --- | --- | --- |
| `full` | true | true | true | false |
| `noci` | false | true | true | false |
| `noho` | false | false | true | false |
| `unig` | true | true | false | false |
| `base` | false | false | false | false |
| `nb` | false | false | true | true |

`nb` 的预设字典最初写 `separate_nb_bd=false`，随后被约束改成 true；不要只读字典得出结论。cross interaction 要求 high order；关闭 high order 时也关闭 cross interaction。

`build_model()` 从对应骨干的 JSON 字段构造模型。切换骨干时优先选择匹配的 `config/config_<协议>_<骨干>.json`，仅覆盖 `--model gat` 可能缺少 GAT 专用字段。新增骨干或变体时检查构造入口、配置、各运行入口和归因的图选择是否支持它。
