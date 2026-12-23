# 数据保存

获取、整理与保存本身可以是 Target 的正式科研工作。按研究价值、替代成本与预计复用保留源材料、派生数据、环境制品、文献与说明，不必逐中间文件登记。

## 常规目录与留存角色

- Target 不具备直接写全局 RG 或材料入库的权限；需要加工或试跑挂载材料时，用原生文件能力读取或复制所需部分到本 Target 可写工作区。
- 跨轮留存产物写入常规目录（`outputs/data/`、`outputs/checkpoints/`、`outputs/environments/`、`outputs/literature/`、`outputs/analysis/`、`logs/`）或在 `outputs/result.json` 中通过 `retained_artifacts: [{path, role}]`（6 角色：`log | analysis | data | checkpoint | environment | literature`）声明，交由 Finalizer 统一冻结保存。
- 非说明类产物须归属到 `runs` 对应 Run/Evaluation；独立 Target 级分析文件通过在 `retained_artifacts` 显式声明单个文件路径且 `role="analysis"`，以 `subject_kind="target_commit"` 留存（混合目录不豁免）。

## 仿真器 / 基础架构与大代码仓分工

- `implementation/` **只保留干净源码与构建脚本**，交卷前清理临时编译垃圾；系统自动递归忽略 `{".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", "node_modules"}`（不忽略 `.gitignore`），显式在 `implementation_paths` 或 `retained_artifacts` 指定忽略项会被拒收。
- 可复用的运行环境或编译成品申报为 **`Environment` 候选（`E1`）**交由 Bundle/Reasoning 调用 `candidates.promote` 转正持久化，避免 3 轮 GC 后临时工位环境丢失。
- 超大规模外部框架或数据集优先走 **`M1` / `linked_local`** 零拷贝只读直透（原地直读，衍生输出写入工位）；仅在显式登记/转正精确版本时检测原件漂移。

## 大小限制与 `linked_local` 边界

- 当前仅约束 `result_document_bytes` / `result_canonical_bytes`（256 KiB）与 `scientific_tree_depth`；`artifact_bytes` 与 `artifact_set_bytes` 为 `null`（RM 流式保存大型文件与目录）。
- 非 `outputs/result.json` 的 `0o400` 只读硬链被 Finalizer 放行，支持大代码仓 `cp -al` 复用；`outputs/result.json` 必须保持 `st_nlink == 1`。
- 挂载目录可见性、只读原件保护与 3 轮工作区物理回收规则见[材料与保管](../../references/materials-and-custody.md)。
- 确需人类提供权限、现实操作或外部资源时，先完成独立可推进部分，再调 `human_request.open` 并立即结束本回合交回等待。
