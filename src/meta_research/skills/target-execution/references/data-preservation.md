# 数据保存

获取、整理与保存本身可以是 Target 的正式科研工作。按研究价值、替代成本与预计复用保留源材料、派生数据、环境制品、文献与说明，不必逐中间文件登记。

人类提交、挂载目录与回复附件的持续可见性及读取按[材料与保管](../../references/materials-and-custody.md)与[人类材料与研究用途](../../references/human-guidance.md#人类材料与研究用途)执行。Target 不具备直接向全局 RG 写入或材料入库权限：需要加工或试跑挂载材料时，用原生文件能力读取或复制所需部分到本 Target 可写工作区；凡需跨轮留存或供下游使用的产物，一律写入工作区常规目录（`outputs/data/`、`outputs/checkpoints/`、`outputs/environments/`、`outputs/literature/`、`outputs/analysis/`、`logs/`）或在 `outputs/result.json` 中通过 6 类 `retained_artifacts` 声明，交由 Finalizer 统一冻结保存。其中非说明类的 `data`、`environment`、`literature`、`checkpoint` 与未显式声明的 `analysis` 产物须归属到 `formal_runs` 对应 Run/Evaluation；独立 Target 级阅读笔记/综合说明通过在 `retained_artifacts` 中显式声明单个文件路径且 `role="analysis"` 即可作为 Target 级产物留存（混合目录不豁免）。

按 `execution_contract.artifact_limits` 核实大小限制：当前仅约束 `result_document_bytes` / `result_canonical_bytes`（256 KiB）与 `scientific_tree_depth`，`artifact_bytes` 与 `artifact_set_bytes` 为 `null`（RM 流式保存大型文件与目录，多 GB 本身不构成拆包或请人导入的理由）。交接前完成全部写入并保持路径稳定至 Owner 接纳；耐久保存以 Owner 接纳版本与 receipt 为准，临时未选文件留在工作区。

需要编辑 `linked_local` 资产时，按[阅读、工作副本与保管选择](../../references/materials-and-custody.md#阅读工作副本与保管选择)在工作区另建工作文件而不改写原件；Target 交接仅结束本 Target，后续 Bundle/Reasoning 仍可沿授权读取本轮资料，物理回收规则见[交接与工作区收尾](../../references/materials-and-custody.md#交接与工作区收尾)。

确需人类提供权限、现实操作或外部资源时，先完成独立可推进部分，再按[主动发起与接续 HumanRequest](../../references/human-guidance.md#主动发起与接续-humanrequest)调 `human_request.open` 并立即交回系统等待；真实获取或保存失败应保留已保存位置、缺口与恢复条件。
