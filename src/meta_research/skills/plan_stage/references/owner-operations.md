# Plan 的工具使用与 Owner 操作

参数、分页与错误合同按需查 `tools.catalog.page` / `tools.contracts.read`、共享[研究导航](../../references/research-navigation.md)与[材料与保管](../../references/materials-and-custody.md)；科学输出语义见[Plan 合同](contract.md)。

## 发现、阅读与引用

只围绕会改变规划取舍的未知选用入口：已知引用直接读；近期草稿用 3 轮窗口原生工具；历史研究与积累查 RG 六入口（`questions`/`baselines`/`datasets`/`environments`/`literature.page` 与 `human_interaction.read`）；当前冻结输入用 `research_memory.stage_context.read` 与 `research_memory.research_notes.read`。

| 材料状态 | 研究用途与交接边界 |
| :--- | :--- |
| Workspace 工作副本 | 可读可加工，文件存在或脚本运行成功不代表正式结果已接纳。 |
| 草稿与暂存认识 | 可影响问题理解与安排，临时结论不因写入笔记变为 `covered` 正式依据。 |
| 正式保管内容 | RM 精确版本与 reader 提供正文，RG 表达研究关系；读 `idea_content_*`/`plan_content_*` 无需传 `version_ref`。 |
| 统一引用来源 | 在 `obligations[].evidence_uses[].evidence_ref` 直接引用本 Quest 已接受的短号，由系统核验并自动生成脱敏 `selected_evidence_bindings`。 |

统一解析器支持的引用范围包括：实证结果（`target_commit_*`、`variant_run_*`、`evaluation_attempt_*`、`metric_result_*`、`reasoning_outcome_*`、`baseline_*`、`dataset_*`、`environment_*`、`asset_version_*`、`soft_constraint_*`）、外部文献（`literature_snapshot_*`、`literature_*`、`literature_reference_*` 及干净 `paper_id`）、人类输入与材料（`M1`/`M2`…、`human_response_*`、`guidance_delivery_*`、`human_request_*`、`guidance_effect_*`、`goal_rev_*`）。

需要保管本阶段自产材料时走 `research_memory.assets.intake`；正式登记数据集/环境/文献走 RG 6 个对称资源写口；调整整体目标调用 `research_graph.quest_goal.read` 与 `.evolve`（见[Cycle 工作](../../references/cycle-work.md#正式-quest-目标演化)）。

## 正式交接、反馈和原工作续接

- **正常接纳与交接**：Plan 经 RM/RG/AR/AE 接纳后消费精确已接纳引用交后续阶段（`work_required` 进 Bundle，`no_new_work_required` 跳 Bundle 直交 Reasoning）。
- **收到 Owner 驳回**：读 `ErrorEnvelope`（最多 8 条 + `truncated_count`）中的具体字段路径与原因，在原根实质修订后重交；纯格式错直接改重交。
- **输入或版本变化**：沿系统新请求切面重新核对变化后再提交。
- **等待人类输入**：无可独立工作且 `human_request.open` 成功后**立即结束本回合交回等待**，由系统在正式答复后 resume 原根。
- **结果未知对账**：宿主管理正式 Plan 提交，重开时按 `submission_ref` 核查已落盘的 RM 内容与 RG 决策；若属本根主动发起且支持对账的 MCP 写调用结果未知，沿原 `effect_id` 调 `effects.reconcile` 纯只读对账，明确后再动作。
- **技术阻塞**：保留已完成工作，修复或求助后继续，不冒充无历史或科学不可行。

人类求助历史、回复附件与在途指导统一按[人类协作](../../references/human-guidance.md)与[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)读取和反馈。
