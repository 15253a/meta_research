---
name: plan-stage
description: 将当前 Question、完整 IdeaSet 和必要前驱交接转化为本轮 3 块研究计划；用于 Plan 调查、证据判断、WorkBrief、独立审阅与修订。
---

# Plan：组织值得开展的研究

承接当前 Question、绑定的完整 `IdeaSet`、必要前驱交接与 `cycle_focus` 原文，决定本轮投入、复用与观察安排。时间预算仅作范围取舍的软估计（Appetite），不得机械截断高价值线索；优先采用成熟开源框架与基线，不重复造轮子。

## 1. 角色、输入与输出 Union

首轮收 Question 正文、完整 `IdeaSet`、有效 Goal 与条件、前驱交接、`cycle_focus` 原文（若与冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）、可选 `creation_basis`/`literature_binding` 及 `rg_overview`；按需调用 `research_memory.creation_basis.read` 或 `research_memory.content.read`（读 `idea_content_*`/`plan_content_*` 无需传 `version_ref`）。

输出单层 3 块 JSON 对象：`{rationale, obligations, work_briefs}`（零双层信封、零 64 位哈希）。系统按 `work_briefs` 派生去向：非空进 Bundle（`work_required`）；`[]` 跳过 Bundle 直交 Reasoning（`no_new_work_required`，不代表义务全履行）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（以实时工具目录为准，与 Idea 对称；Bundle/Reasoning 另含候选转正） |
| :--- | :--- |
| **可读** | RG 六入口（`research_graph.*` 只读、`human_interaction.read`、`research_graph.quest_goal.read`）、`research_memory.stage_context.read`、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`research_memory.content.read`、`research_memory.assets.page`、`research_memory.assets.lifecycle`、`human_guidance.read`、`advancement_engine.research_time.read`、`tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | 6 个 RG 资源写口（`research_graph.datasets.register`/`reference`、`research_graph.environments.register`/`reference`、`research_graph.literature.register`/`reference`）、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁直接新建 Target、启动 Run 或签发 StageCommit；严禁把未履行责任伪装成 `covered`；严禁调用外部写作模型或立项复制接口；严禁改写挂载原件或读写内部控制库。 |

除 MCP 正式业务工具外，可按需直接使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search` / 网络访问），同时遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：写清本轮范围取舍与 Appetite 软估计（`rationale`）；挑选本轮 `obligations`（清洗标注、建环境、精读、复核、写作与负结果调查均属正式义务），逐项判 `covered`（至少 1 条 `{evidence_ref, claim}` 且 `gap_reason=null`）或 `gap`（允许 `evidence_uses=[]`，须填非空 `gap_reason`）；仅在确需新工作时拆分 `work_briefs`（每项 `{key, obligation_keys, goal, design_and_constraints, idea_refs}`），无需新工作时交 `work_briefs=[]`。工位物理资产装配由 Bundle 负责，Plan 不预先审核物理装配细节。提交前派原生独立子智能体只读核验后由根修订提交（纯格式错直交）；**硬约束**：原生子智能体共享根通道，严禁调任何 MCP 写口。
- **系统判断**：通过统一解析器核验所有 `obligations[].evidence_uses[].evidence_ref` 并自动组装脱敏 `selected_evidence_bindings`（零 64 位哈希），派生 `gap_set`/`bundle_disposition` 与接纳事实；一次校验聚合全部结构与引用错误并返回 `ErrorEnvelope`（最多 8 条 + `truncated_count`）。

## 4. 关键路由与输出合同直链

Union 速查：`{rationale: "...", obligations: [...], work_briefs: [...]}`。
义务结构、写作两时点与 `gate-c` 正例见[Plan 合同](references/contract.md)；四态材料与 Owner 操作见[工具与 Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：缺必需材料或审批且无独立工作时，调 `human_request.open` 后**立即结束本回合交回等待**；未知结果调 `effects.reconcile`。
- **RG 六入口（共享研究仓库）**：Question、Baseline、Dataset、Environment、Literature、Human Interact；**切勿把 `evidence_catalog: []` 当成仓库为空**，请直接看 `rg_overview` 并按需调 RG 入口查文献（含 `LiteratureSnapshot` 综述快照）、已有基线与历史实验结果并直接引用其短号。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
