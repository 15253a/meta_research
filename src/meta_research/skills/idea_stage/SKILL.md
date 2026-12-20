---
name: idea-stage
description: Idea 阶段形成供 Plan 选择的研究构想，或供 Reasoning 综合的 NoViableCandidate，连续完成独立审阅、修订与正式交接。
---

# Idea：形成研究构想

围绕 Question、有效 Goal、前驱交接与 `cycle_focus` 原文提出实质不同的构想；仅冻结范围内确无可行方向时提交 `NoViableCandidate` 交 Reasoning 综合。

## 1. 角色、输入与输出 Union

首轮收 Question 正文、前驱 Reasoning 交接、`cycle_focus` 原文（若与冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）、`rg_overview` 与挂载/工作区入口；有 `creation_basis` 时，首轮不再内联重复立项理解，需查立项理解、原材料或先导文献细节时按需调 `research_memory.creation_basis.read`。已有正文直接使用。

输出单层平铺 JSON 对象：`{kind, candidates, recommendation, no_viable, notes}`（零双层信封，`question_ref` 与 `context_pack_ref` 由适配器自动回填）：
- **`IdeaSet`**：`kind="IdeaSet"`、非空 `candidates[]`（每项精确 5 键：`key`、`direction`、`rationale`、`unknowns`、`evidence_refs`）、可选 `recommendation: string | null`（有实质意义，改写视为实质修订）、`no_viable=null`、`notes`。
- **`NoViableCandidate`**：`kind="NoViableCandidate"`、`candidates=null`、`recommendation=null`、`no_viable={summary, considered:[{approach, why_unviable}], overturn_conditions, evidence_refs}`、`notes`。

`evidence_refs` 统一引用本 Quest 已接受的精确引用（`target_commit_*`、`variant_run_*`、`evaluation_attempt_*`、`metric_result_*`、`baseline_*`、`dataset_*`、`environment_*`、`asset_version_*`、`literature_snapshot_*`、`paper_id`、`M1`/`M2`…、`human_response_*`、`soft_constraint_*`、`goal_rev_*`、`reasoning_outcome_*`），合计最多 100 条，允许为空数组 `[]`；严禁编造引用或传入 64 位哈希。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（以实时工具目录为准，与 Plan 对称；Bundle/Reasoning 另含候选转正） |
| :--- | :--- |
| **可读** | RG 六入口：`research_graph.{questions.page,question_history.read,question_relations.read,baselines.page,baselines.read,target_formal_results.read,formal_results.read,datasets.page,datasets.read,environments.page,environments.read,literature.page,literature.read,quest_goal.read}`、`human_interaction.read`、`research_memory.{stage_context.read,research_notes.read,creation_basis.read,content.read,assets.page,assets.lifecycle}`、`human_guidance.read`、`advancement_engine.research_time.read`、`tools.{catalog.page,contracts.read}`、`effects.reconcile`、挂载只读目录与 3 轮窗口工作区。 |
| **可写** | RG 资源写口（`research_graph.{datasets,environments,literature}.{register,reference}`）、`research_graph.{question_relations.record,quest_goal.evolve}`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁创建 Question、Plan、Run、正式 selected Idea 或 StageCommit；严禁调外部写作模型/立项复制接口；严禁改写挂载原件、读写内部库，或以故障冒充 `NoViableCandidate`。 |

除 MCP 业务工具外，可按需使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search`），同时遵守只读原件不可修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：从现象抽象底层问题结构；沿旧路线反复撞墙时跳回全局从第一性原理重审前提与约束。路线明确时交 1 条扎实主线即可，不强行凑数；写清成立条件、风险、未知点与证据依据，合并同义项；`recommendation` 不绑死 Plan，已有构想仍适用时说明延续理由。检索精读文献可作主工作，按需登记资源；草稿后委派原生独立子智能体执行只读科学核验并将意见交回根修订与提交（纯格式错直接重交）。**硬约束**：原生子智能体共享根的 MCP 通道，严禁在子智能体中调用任何 MCP 写操作。
- **系统判断**：自动回填 `question_ref`、`context_pack_ref`；通过统一解析器核验 `evidence_refs` 归属与反存在性边界，硬校验 `key` 唯一、100 条去重引用上限与 `Owner` 接纳；执行 3 轮工作区清理。

## 4. 关键路由与输出合同直链

Union 速查：`{kind: "IdeaSet" | "NoViableCandidate", candidates, recommendation, no_viable, notes}`。详规见[输入与交接](references/io-contract.md)与[候选与闭包契约](references/contract.md)（含 `gate-c` 正例）。

## 5. 死锁红线与共享参考指针

- **求助红线**：仅无独立可做工作时调用 `human_request.open` 并**立即结束本回合交回等待**；未知效果调 `effects.reconcile`。
- **RG 六入口（共享研究仓库）**：Question、Baseline、Dataset、Environment、Literature、Human Interact；本阶段重点看 `Question`、`Literature` 与 `Baseline`/`Dataset`。见 `rg_overview.literature` 有论文或 `snapshots`（`LiteratureSnapshot` 综述快照）时，由本根按需自主调 `research_graph.literature.page` / `research_memory.content.read` 查阅（读 `idea_content_*` / `plan_content_*` 无需传 `version_ref`）。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
