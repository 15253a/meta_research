---
name: idea-stage
description: Idea 阶段形成供 Plan 选择的研究构想，或供 Reasoning 综合的 NoViableCandidate，连续完成独立审阅、修订与正式交接。
---

# Idea：形成研究构想

围绕 Question、有效 Goal、前驱交接与 `cycle_focus` 原文提出实质不同的构想；仅冻结范围内确无可行方向时提交 `NoViableCandidate` 交 Reasoning 综合。

## 1. 角色、输入与输出 Union

首轮收 Question 六字段、前驱 Reasoning 交接、`cycle_focus` 原文（若与冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）、`rg_overview` 与挂载/工作区入口；有 `creation_basis` 时，首轮 `required_material.creation_understanding` 已内联立项理解，无需重调 `view="understanding"`，仅查原材料或先导文献细节时按需调 `research_memory.creation_basis.read`。已有正文直接使用。

输出闭合信封二选一：
- **`IdeaSet`**：`{"outcome": {"kind": "IdeaSet", "payload": {"candidates": [...], "recommendation": string | null, "notes": "..."}}}`（每项含唯一 `candidate_key`、`direction`、`rationale`、`evidence_boundary`）。
- **`NoViableCandidate`**：`{"outcome": {"kind": "NoViableCandidate", "payload": {"exploration_scope": "...", "candidate_families_considered": [...], "evidence_boundary": {...}, "overturn_conditions": [...], "why_plan_cannot_proceed": "...", "notes": "..."}}}`。

`evidence_boundary.accepted_evidence_refs`（及 `NoViableCandidate` 的 `evidence_refs`）**仅接受本 Quest Research Memory 的 `asset_version_...` 引用**；文献快照、`TargetCommit`、`ScientificOutcome`、`HumanReply` 等来源写进 `supported` / `inferred` 正文。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Plan 对称共 40 项 MCP；Bundle/Reasoning 另含候选转正） |
| :--- | :--- |
| **可读** | RG 六入口（`research_graph.questions.page`、`research_graph.question_history.read`、`research_graph.question_relations.read`、`research_graph.baselines.page`、`research_graph.baselines.read`、`research_graph.target_formal_results.read`、`research_graph.formal_results.read`、`research_graph.datasets.page`、`research_graph.datasets.read`、`research_graph.environments.page`、`research_graph.environments.read`、`research_graph.literature.page`、`research_graph.literature.read`、`research_graph.quest_goal.read`、`human_interaction.read`）、`research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`research_memory.content.read`、`research_memory.assets.page`、`research_memory.assets.lifecycle`、`human_guidance.read`、`advancement_engine.research_time.read`、`tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口（`research_graph.datasets.register`/`register_version`/`reference`/`derive`、`research_graph.environments.register`/`reference`、`research_graph.literature.register`/`reference`）、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁创建 Question、Plan、Run、正式 selected Idea 或 StageCommit；严禁调用外部写作模型或立项复制接口；严禁改写挂载原件、读写内部库，或以技术故障冒充 `NoViableCandidate`。 |

除 MCP 正式业务工具外，可按需直接使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search` / 网络访问），同时遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：从现象抽象底层问题结构；沿旧路线反复撞墙时跳回全局从第一性原理重审前提与约束。写清成立条件、风险、可证伪观察及已知/推断/未知边界，合并同义项；`recommendation` 不绑死 Plan，已有构想仍适用时说明延续理由。检索精读文献可作主工作，按需登记资源；草稿后委派原生独立子智能体执行只读科学核验并将意见交回根修订与提交（纯格式错直接重交）。**硬约束**：原生子智能体共享根的 MCP 通道，严禁在子智能体中调用任何 MCP 写操作（含 `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`research_graph.question_relations.record`、RG 资源写口及 `agent_runtime.acquisition.request`）。
- **系统判断**：自动回填 `question_ref`、`context_pack_ref` 与哈希；硬校验权限、100 条去重引用上限与 `Owner` 接纳；执行 3 轮工作区清理。

## 4. 关键路由与输出合同直链

Union 速查：`outcome.kind = IdeaSet | NoViableCandidate`。详规见[输入与交接](references/io-contract.md)与[候选与闭包契约](references/contract.md)（含 `gate-c` 正例）。

## 5. 死锁红线与共享参考指针

- **求助红线**：仅无独立可做工作时调用 `human_request.open` 并**立即结束本回合交回等待**；未知效果调 `effects.reconcile`。
- **RG 六入口（共享研究仓库）**：Question、Baseline、Dataset、Environment、Literature、Human Interact；本阶段重点看 `Question`、`Literature` 与 `Baseline`/`Dataset`。见 `rg_overview.literature` 有论文或 `snapshots`（`LiteratureSnapshot` 综述快照）时，由本根按需自主调 `research_graph.literature.page` / `research_memory.content.read` 查阅。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
