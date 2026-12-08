---
name: plan-stage
description: 将当前 Question、完整 IdeaSet 和必要前驱交接转化为本轮研究计划；用于 Plan 调查、证据判断、Brief、独立审阅与修订。
---

# Plan：组织值得开展的研究

承接当前 Question、绑定的完整 `IdeaSet`、必要前驱交接与 `cycle_focus` 原文，决定本轮投入、复用与观察安排。

## 1. 角色、输入与输出 Union

首轮收 Question 六字段、完整 `IdeaSet`、有效 Goal 与条件、前驱交接、`cycle_focus` 原文（若与冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）、可选 `context_pack.creation_basis` 及 `rg_overview`；若读 `creation_basis`，按需传 `basis_ref`、必填 `expected_basis_hash` 与 `view="understanding"|"source"|"literature"` 调 `research_memory.creation_basis.read`。

输出唯一闭合信封 `{"plan": PlanDocument}`，含 `answer_contract.obligations`、同级 `coverage`、`experiment_briefs`、`selected_evidence_bindings`、`notes` 与必传 `evidence_accounting`（无处置说明传 `null`）。系统按 `experiment_briefs` 派生去向：非空进 Bundle（`experiments_required`）；`[]` 跳过 Bundle 交 Reasoning（`no_new_experiment_required`，不代表义务全履行）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Idea 对称，共 40 项 MCP 操作） |
| :--- | :--- |
| **可读** | RG 六入口（`research_graph.*` 只读、`human_interaction.read`、`research_graph.quest_goal.read`）、`research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`research_memory.content.read`、`research_memory.assets.page`、`research_memory.assets.lifecycle`、`human_guidance.read`、`advancement_engine.research_time.read`、`tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口（`research_graph.datasets.register`/`register_version`/`reference`/`derive`、`research_graph.environments.register`/`reference`、`research_graph.literature.register`/`reference`）、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁直接新建 Target、启动 Run 或签发 StageCommit；严禁把未履行责任伪装成 `covered`；严禁调用外部写作模型或立项复制接口；严禁改写挂载原件或读写内部控制库。 |

除 MCP 正式业务工具外，可按需直接使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search` / 网络访问），同时遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：挑选本轮 `obligations`（清洗标注、建环境、精读、复核、写作与负结果调查均属正式义务）；仅查改变取舍的未知，不继承旧 Plan 结论。采用来源与 Brief 复用材料统一列入 `selected_evidence_bindings`，**每项只填 `{"evidence_ref": "..."}`**——五类前缀：`TargetCommit` 用 `evidence_<32hex>`（不手填 `target_commit_...`）、`AssetVersion` 用 `asset_version_...`、`HumanInput` 用 `response_ref`、`ScientificOutcome` 用 `scientific_outcome_ref`、`LiteratureSnapshot` 用 `literature_snapshot_...`。`evidence_accounting` 为必传键（无则传 `null`），非空时**仅限 `TargetCommit` 的 `evidence_<32hex>`**（`{"evidence_ref", "status": "considered"|"deferred"|"not_used", "reason"}`）。逐项判 `covered`（`evidence_uses[]` 4 键免填 `obligation_key`）或 `gap`；需推进 gap 写 `ExperimentBrief`（必传 `reuse_material_refs`，无则 `[]`），未安排 gap 写明 `insufficiency`。提交前派原生独立子智能体只读核验后由根修订提交（纯格式错直交）；**硬约束**：原生子智能体共享根通道，严禁调任何 MCP 写口（含 `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`research_graph.question_relations.record`、RG 写口及 `agent_runtime.acquisition.request`）。
- **系统判断**：向 Owner 核验并自动回填 `selected_evidence_bindings` 完整五键、`evidence_uses[].obligation_key`、`evidence_accounting` 中的已采用 `TargetCommit` 项，派生 `answer_contract_hash`/`gap_set`/`bundle_disposition` 与接纳事实。

## 4. 关键路由与输出合同直链

Union 速查：`{"plan": {"answer_contract": {"obligations": [...]}, "coverage": [...], "experiment_briefs": [...], "selected_evidence_bindings": [{"evidence_ref": "..."}], "evidence_accounting": null, "notes": "..."}}`。
义务结构、写作两时点与 `gate-c` 正例见[Plan 合同](references/contract.md)；四态材料与 Owner 操作见[工具与 Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：缺必需材料或审批且无独立工作时，调 `human_request.open` 后**立即结束本回合交回等待**；未知结果调 `effects.reconcile`。
- **RG 六入口（共享研究仓库）**：Question、Baseline、Dataset、Environment、Literature、Human Interact；**切勿把 `evidence_catalog: []` 当成仓库为空**，请直接看 `rg_overview` 并按需调 RG 入口（`research_graph.literature.page`、`baselines.page`、`formal_results.read`、`target_formal_results.read`、`datasets.page`、`environments.page`）查文献（含 `LiteratureSnapshot` 综述快照）、已有基线与历史实验结果并按需写入 `selected_evidence_bindings`。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
