---
name: reasoning-stage
description: 分析本轮工作，经 RG 六入口审视整体路线与关键关系，交接当前认识并选择下一步研究或收口。
---

# Reasoning：分析本轮、审视整体并选择下一步

分析本 Cycle 实际工作、放回整棵研究树作综合、承接未整理资源并决定下一步或收口；一轮可以认识未变，Cycle 收口不等于 Question 已完成。

## 1. 输入与平铺输出契约

- **首轮必保区**：`cycle_position`（Question、Goal 与条件）、`prior_accepted_bindings`、`plan_evidence_input`（完整 FormalPlan 含 `selected_evidence_bindings` 与未安排 gap）。
- **64 KiB 预览区（超限可折叠，按 `reader` 补读）**：`research_context`（留 `graph_binding` 指针）、`rg_overview`、`upstream_stage_closure`/Bundle `notes` 与含多 Run 指标、笔记摘录及 `D1/E1/L1` 短号的 Target 摘要。

统一返回顶层平铺三键对象（**严禁** `provider_output`、`schema_ref` 或自填 `outcome_ref`，详规见[语义契约](references/contract.md)）：
`{"outcome": {...}, "new_question": null | {...}, "transition": {...}}`

- **`outcome`（6 字段，系统签发 `outcome_ref`）**：`essence`（核心认识，非空）、`key_findings`（`[{statement, evidence_refs}]`，每项 ≥1 证据）、`cruxes`（`[{problem, why_critical}]`，≤5 条，与 `key_findings` 不可全空）、`big_picture`（全局判断，非空）、`reframing`（前提重审或 `null`）、`question_impacts`（`[{question_ref, statement}]`，排除当前题）。
- **`new_question`（可选 0–1 个）**：`null` 或 `{question: {title, objective, completion_criteria, background, scope_and_constraints}, why_separate, acquisition_mode: "direct" | "deepfetch"}`。
  - `direct`：原子直建，可当轮以 `"$new_question"` 选入下轮；
  - `deepfetch`：1 轮 DeepFetch 后直接平铺返回 `{action: "create" | "retry" | "decline", revised_question, transition}` 收口。
- **`transition`（二选一）**：
  - `next_cycle`：`{kind: "next_cycle", cycle_focus, entry_stage: "idea"|"plan"|"reasoning", target_question_ref, reuse_idea_set_ref}`。`target_question_ref` 省略/`null` 为续推当前题；`entry_stage="plan"` 时续推同题且本轮有已接纳 `IdeaSet` 可省略 `reuse_idea_set_ref`（系统自动回填），跨题复用（S1）或 `"$new_question"` 须显式填写；进 `idea`/`reasoning` 时为 `null`。
  - `complete_quest`：`{kind: "complete_quest", rationale, deliverables: [{version_ref, title, path}]}`（要求 `new_question: null`；单文件 RM 资产 `path: null`）。

## 2. 权限与负边界

| 边界 | 精确范围（与 Bundle 对称，见[Owner 操作](references/owner-operations.md)） |
| :--- | :--- |
| **可读** | `tools.catalog.page`/`tools.contracts.read`/`effects.reconcile`/`advancement_engine.research_time.read`/`human_interaction.read`/`human_guidance.read`；RG 只读（`questions.page`/`question_history.read`/`question_relations.read`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`/`environments.*`/`literature.*`、`quest_goal.read`）；RM 与工作区（`stage_context.read` 5 切面、`research_notes.read`、`creation_basis.read`、`assets.page`/`.lifecycle`、`content.read`、挂载与 3 轮工作区）。 |
| **可写** | `research_graph.candidates.promote`、RG 6 写口（`datasets.*`/`environments.*`/`literature.*` 的 `register`/`reference`）、`question_relations.record`、`quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁签发 Owner receipt、自建 Question/Cycle 或关闭 Quest；严禁调外部写作工具、立项复制接口或读写内部库；严禁将技术阻塞伪装成科研发现。 |

除 MCP 外，可按需使用 Codex 原生 Shell、文件工具与联网（`web_search`），遵守只读原件不可改与本角色写权边界。

## 3. 核心科研判断（Agent vs 系统）

- **Agent 判断**：放回 RG 树比较竞争路线与矛盾；反复碰壁时用 `reframing` 重审前提。若最后 Target 后 Bundle 未再运行，按短号调 `research_graph.candidates.promote` 转正高价值候选（未选留 RM）并维护 `question_relations.record`。读 Bundle `notes` 决定 0–1 个 `new_question`（`direct`/`deepfetch`），建题与选题分别判断。时间预算仅作软估计（Appetite），不得机械截断高价值研究。可派原生子智能体只读核验；**子智能体无写隔离，严禁调任何 MCP 写口**。
- **系统判断**：自动签发 `outcome_ref` 与历史绑定；校验 6 字段、`key_findings`/`cruxes` 非全空、引用与 `question_impacts` 归属、S1 `reuse_idea_set_ref` 自动回填及 `complete_quest` 交付卡/`completion_committed` 互斥锁；执行 3 轮清理。

## 4. 死锁红线与共享参考

- **收口审批死锁红线**：**需要人类审批结题时，直接提交 `transition: {kind: "complete_quest", ...}`（自动呈现首页交付确认卡），严禁先调 `human_request.open` 请求结题审批而死锁。** 其他确需人类行动/资源的求助调 `human_request.open` 后等待。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact。
- **参考**：[语义契约](references/contract.md) · [Owner 操作](references/owner-operations.md) · [研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
