---
name: idea-stage
description: Idea 阶段形成供 Plan 选择的研究构想，或供 Reasoning 综合的 NoViableCandidate，连续完成独立审阅、修订与正式交接。
---

# Idea：形成研究构想

围绕 Question、有效 Goal、前驱交接与 `cycle_focus` 原文提出实质不同的构想；仅冻结范围内确无可行方向时提交 `NoViableCandidate` 交 Reasoning 综合。

## 1. 角色、输入与输出 Union

首轮收 Question 六字段、前驱 Reasoning 交接、`cycle_focus` 原文、`rg_overview` 六入口及挂载/工作区入口；有 `creation_basis` 时按需调 `research_memory.creation_basis.read`。已有正文直接使用。

输出闭合信封二选一：
- **`IdeaSet`**：`{"outcome": {"kind": "IdeaSet", "payload": {"candidates": [...], "recommendation": string | null, "notes": "..."}}}`（每项含唯一 `candidate_key`、`direction`、`rationale`、`evidence_boundary`）。
- **`NoViableCandidate`**：`{"outcome": {"kind": "NoViableCandidate", "payload": {"exploration_scope": "...", "candidate_families_considered": [...], "evidence_boundary": {...}, "overturn_conditions": [...], "why_plan_cannot_proceed": "...", "notes": "..."}}}`。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Plan / Bundle / Reasoning 对称） |
| :--- | :--- |
| **可读** | RG 六入口、`research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`human_interaction.read`、`research_memory.content.read`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.read` / `human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁创建 Question、Plan、Run、正式 selected Idea 或 StageCommit；严禁调用外部写作模型或立项复制接口；严禁改写挂载原件、读写内部库，或以技术故障冒充 `NoViableCandidate`。 |

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：从现象抽象底层问题结构；沿旧路线反复撞墙时跳回全局从第一性原理重审前提与约束。写清成立条件、风险、可证伪观察及已知/推断/未知边界，合并同义项；`recommendation` 不绑死 Plan，已有构想仍适用时说明延续理由。检索精读文献可作主工作，按需登记资源；草稿后委派原生独立子智能体审阅科学价值与原件语义（纯格式错直接重交）。
- **系统判断**：自动回填 `question_ref`、`context_pack_ref` 与哈希；硬校验权限、100 条去重引用上限与 `Owner` 接纳；执行 3 轮工作区清理。

## 4. 关键路由与输出合同直链

Union 速查：`outcome.kind = IdeaSet | NoViableCandidate`。详规见[输入与交接](references/io-contract.md)与[候选与闭包契约](references/contract.md)（含 `gate-c` 正例）。

## 5. 死锁红线与共享参考指针

- **求助红线**：仅无独立可做工作时调用 `human_request.open` 并**立即结束本回合交回等待**；未知效果调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；本阶段重点看 `Question`、`Literature` 与 `Baseline`/`Dataset`（总览裁剪或不可用时仍沿六入口分页）。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
