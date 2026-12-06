---
name: plan-stage
description: 将当前 Question、完整 IdeaSet 和必要前驱交接转化为本轮研究计划；用于 Plan 调查、证据判断、Brief、独立审阅与修订。
---

# Plan：组织值得开展的研究

承接当前 Question、绑定的完整 `IdeaSet`、必要前驱交接与 `cycle_focus` 原文，决定本轮投入、复用与观察安排。

## 1. 角色、输入与输出 Union

首轮收 Question 六字段、完整 `IdeaSet`、有效 Goal 与条件、前驱交接及 `rg_overview`。输出唯一闭合信封 `{"plan": PlanDocument}`，含 `answer_contract.obligations`、同级 `coverage`、`experiment_briefs`、`selected_evidence_bindings`、`notes` 与必传 `evidence_accounting`（无处置说明传 `null`）。系统按 `experiment_briefs` 派生去向：非空进 Bundle（`experiments_required`）；`[]` 跳过 Bundle 交 Reasoning（`no_new_experiment_required`，不代表义务全履行）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Idea / Bundle / Reasoning 对称） |
| :--- | :--- |
| **可读** | RG 六入口（`research_graph.*`、`human_interaction.read`）、`research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`research_memory.content.read`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.read` / `human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁直接新建 Target、启动 Run 或签发 StageCommit；严禁把未履行责任伪装成 `covered`；严禁调用外部写作模型或立项复制接口；严禁改写挂载原件或读写内部控制库。 |

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：挑选本轮 `obligations`（清洗标注、建环境、精读、复核、写作与负结果调查均属正式义务）；仅查改变取舍的未知，不继承旧 Plan 结论。采用来源与 Brief 复用材料统一列入 `selected_evidence_bindings`，**直出 JSON 每项只填 `{"evidence_ref": "..."}`**；`evidence_accounting` 为必传键，无处置说明时传 `null`。逐项判 `covered`（附 `evidence_uses`）或 `gap`；需推进的 gap 写 `ExperimentBrief`（含必传 `reuse_material_refs`，无复用传 `[]`），未安排 gap 须在 `insufficiency` 写明不足、理由与限制。提交前委派原生独立子智能体核验科研意义、指标语义与取舍（纯格式错直接重交）。
- **系统判断**：向 Owner 核验并自动回填 `selected_evidence_bindings` 完整五键、派生 `answer_contract_hash`/`gap_set`/`bundle_disposition` 与接纳事实。

## 4. 关键路由与输出合同直链

Union 速查：`{"plan": {"answer_contract": {"obligations": [...]}, "coverage": [...], "experiment_briefs": [...], "selected_evidence_bindings": [{"evidence_ref": "..."}], "evidence_accounting": null, "notes": "..."}}`。
义务结构、写作两时点与 `gate-c` 正例见[Plan 合同](references/contract.md)；四态材料与 Owner 操作见[工具与 Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：缺必需材料或审批且无独立工作时，调 `human_request.open` 后**立即结束本回合交回等待**；未知结果调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Plan 重点看 `Baseline`、`Dataset`、`Environment` 与 `Question`。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
