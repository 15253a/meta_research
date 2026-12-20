# Plan 的工具使用与 Owner 操作

参数、分页与错误合同按需查 `tools.catalog.page` / `tools.contracts.read`、共享[研究导航](../../references/research-navigation.md)与[材料与保管](../../references/materials-and-custody.md)；科学输出语义见[Plan 合同](contract.md)。

## 发现、阅读与采用

只围绕会改变规划取舍的未知选用入口：已知引用直接读；近期草稿用 3 轮窗口原生工具；历史研究与积累查 RG 六入口（`questions`/`baselines`/`datasets`/`environments`/`literature.page` 与 `human_interaction.read`）；当前冻结输入用 `research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）与 `research_memory.research_notes.read`。

| 材料状态 | 研究用途与交接边界 |
| :--- | :--- |
| Workspace 工作副本 | 可读可加工，文件存在或脚本运行成功不代表正式结果已接纳。 |
| 草稿与暂存认识 | 可影响问题理解与安排，临时结论不因写入笔记变为 `covered` 正式依据。 |
| 正式保管内容 | RM 精确版本与 reader 提供正文，RG 表达研究关系；仅保管不证明支持主张。 |
| 本轮正式采用来源 | 科学支持来源与 Brief 计划复用材料统一写入 `selected_evidence_bindings`（仅填 `{"evidence_ref": "..."}`）。 |

五类支持来源的精确 `evidence_ref` 入口（由装配层从 Owner 核验回填完整五键，不手工拼对象）：
- **`TargetCommit`**：`evidence_<32hex>`（经 `research_graph.baselines.page` + `research_graph.formal_results.read` / `research_graph.target_formal_results.read` 或 `research_memory.content.read` 查得；同一 `VariantRun` 可挂载多个 `Evaluation`，逐条引用对应的精确 `evidence_<32hex>`，不要手填 `target_commit_...`）。
- **`AssetVersion`**：`asset_version_...`（经 `research_memory.assets.page` / `research_memory.content.read` 获取）。
- **`HumanInput`**：已答复的 `response_ref`（经 `human_interaction.read` 获取）。
- **`ScientificOutcome`**：`scientific_outcome_ref`（经 `research_graph.questions.page` / `question_history.read` 获取）。
- **`LiteratureSnapshot`**：`literature_snapshot_...`（经 `rg_overview.literature.snapshots` 或 `research_graph.literature.page` 返回的 `snapshots` 短卡发现，再沿其 `reader` 调 `research_memory.content.read` 读取综述正文并获 `selected_evidence_binding`；**切勿把 `evidence_catalog: []` 当成仓库为空**，查文献、基线与历史实验均直接按需走 RG 六入口）。

需要保管本阶段自产材料时走 `research_memory.assets.intake`；正式登记数据集/环境/文献走 RG 6 个对称资源写口；调整整体目标调用 `research_graph.quest_goal.read` 与 `.evolve`（见[Cycle 工作](../../references/cycle-work.md#正式-quest-目标演化)）。

## 正式交接、反馈和原工作续接

- **正常接纳与交接**：Plan 经 RM/RG/AR/AE 接纳后消费精确已接纳引用交后续阶段（有 Brief 进 Bundle，无 Brief 交 Reasoning）。
- **收到 Owner 驳回**：读具体字段与拒收原因在原根实质修订后重交（纯格式错直接改重交）。
- **输入或版本变化**：沿系统新请求切面重新核对变化后再提交。
- **等待人类输入**：无可独立工作且 `human_request.open` 成功后**立即结束本回合交回等待**，由系统在正式答复后 resume 原根。
- **结果未知对账**：宿主管理正式 Plan 提交，重开时按 `submission_ref` 核查已落盘的 RM 内容与 RG 决策；若属本根主动发起且支持对账的 MCP 写调用结果未知，沿原 `effect_id` 调 `effects.reconcile` 纯只读对账，明确后再动作。
- **技术阻塞**：保留已完成工作，修复或求助后继续，不冒充无历史或科学不可行。

人类求助历史、回复附件与在途指导统一按[人类协作](../../references/human-guidance.md)与[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)读取和反馈。
