# 创建基准、宿主机材料与增量综合范围

## 1. 权限与上下文边界

- 实际权限由 `creation_context_kind`、`quest_ref` 与绑定请求共同决定；不可单凭 `scope.creation_basis` 存在而推断权限。
- `quest_ref=null`（建 Quest 前，如 `quest_initialization`）静态不授予一般 Quest 读者工具（`research_graph.questions.page`、`research_graph.literature.page`、`research_graph.literature.read`）。`manual_question_creation` 已归属对应 Quest。
- `autonomous_question_creation` 由 Reasoning 发起，默认只聚焦 Reasoning 指定范围，不默认读取 Quest 初始 `creation_basis`（除非显式传入或确有需要）。

## 2. 按需读取 `creation_basis` 与 `host-direct-v1` 挂载材料

- **`scope.creation_basis` 按需读取**：请求首包已提供检索投影（旧主张摘要、冲突/缺口、未决问题与适用条件）。仅当检索规划或证据核查确需补全细节时，再用精确 `basis_ref` 与 `expected_basis_hash` 调用 `research_memory.creation_basis.read(view="understanding")` 按需翻页，**无需首轮机械翻完所有分页**。
- **`host-direct-v1` 宿主机直读**：`mounted_material_references` 中的用户材料在宿主机持久只读可用，**直接读取其 `source.absolute_path`** 即可。目录型 `material_key` 描述覆盖范围且 `reader=null`（不对其加 `entry_path` 调 `view=source`，否则必报错）；仅当 `basis` 显式保留了已入库单文件且确需按版本读取时，再沿文件自身的精确 reader 或 `view=source`（仅单文件 `material_key`）读取。
- **历史文献快照（可选）**：仅当 `scope.inherited_literature` 中显式保留了先验快照时，才用同一精确 `basis`、`view="literature"` 与 `snapshot_ref`（配合 `entry_path`、`offset`、`limit`）分页读取，并原样保留其原始 `snapshot`、`hash`、`run` 与 `basis` 绑定。历史文献仅作背景，不计入本次新获取或新阅读产出；不编造或请求不存在的历史快照。

## 3. 文献综合与交回边界

- 聚焦新请求中发生变化的条件、待检验问题与相反证据；`provided_only` 严格限定在已提供材料集合内，不重复无关入库或旧实验。
- 用新获取与独立 Reader 核实过的论文确认、限定或推翻旧主张；在 `papers.json` 保留真实 `paper_id` 与 Reader `evidence_locators` 并在 `summary.md` 引用。无新发现时如实保留检索局限，不补造修正。
- **下游交回**：`quest_initialization` 与人发起的 `manual_question_creation` 交回 Companion 形成轻量增量理解（delta）及可编辑问题草稿供人确认；`autonomous_question_creation` 交回同一 Reasoning Session 自主决策并组织问题（不额外引入人工确认）。DeepFetch 本身不执行建题。
