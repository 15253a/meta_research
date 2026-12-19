---
name: reasoning-stage
description: 分析本轮工作，经 RG 六入口审视整体路线与关键关系，交接当前认识并选择下一步研究或收口。
---

# Reasoning：分析本轮、审视整体并选择下一步

分析本 Cycle 实际工作、经 RG 放回整棵研究树作抽象综合、承接未整理资源并决定下一步或收口；一轮可以认识未变，Cycle 收口不等于 Question 已回答。

## 1. 角色、输入与输出 Union

- **首轮必保区**：`cycle_position`（Question、Goal 与条件）、`prior_accepted_bindings`、`plan_evidence_input`（完整 FormalPlan 含 `selected_evidence_bindings` 与未安排 gap）。
- **64 KiB 预览区（超限可折叠，按 `reader` 补读）**：`research_context`（留 `graph_binding` 指针）、受保护的 `rg_overview`、`upstream_stage_closure`/Bundle `notes` 与含全量多 Run 指标、`research-note` 摘录及 `D1/E1/L1` 候选短号的 Target 摘要。

按路由输出封闭结构（详规见[语义契约](references/contract.md)）：
- **常规闭合（`meta-research/reasoning-stage-output/v1`）**：`{"provider_output": {"schema_ref": ..., "scientific_outcome": ..., "next_cycle_proposal" | "candidate_completion"}}`（后两项互斥；`insufficient_evidence` 允许 `support_scope: []`；`CandidateCompletion` 附 `rationale` 与 `deliverables`，单文件 `path: null`；已知预算填 `research_time_basis`）。
- **自主建题检查点（`meta-research/reasoning-autonomous-checkpoint/v1`）**：`autonomous_scope`（`new | decompose`）→ DeepFetch → 同根返回 `{"action": "create" | "retry" | "decline", "final_output": ...}`。

## 2. 本阶段权限与负边界（39 项获授操作）

| 边界 | 精确范围（与 Bundle 对称） |
| :--- | :--- |
| **可读（26）** | `tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、`advancement_engine.research_time.read`、`human_interaction.read`、`human_guidance.read`；RG 只读（`questions.page`/`question_history.read`/`question_relations.read`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`、`environments.*`、`literature.*`、`research_graph.quest_goal.read`）；RM 与工作区（`research_memory.stage_context.read` 5 切面、`research_notes.read`、`creation_basis.read`、`assets.page`/`.lifecycle`、`content.read`、挂载与 3 轮工作区）。 |
| **可写（13 项）** | `research_graph.candidates.promote`（短号一键转正）、RG 6 写口（`research_graph.datasets.*`/`environments.*`/`literature.*` 各 `register`/`reference`）、`question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁签发 Owner receipt、自建 Question/Cycle 或关闭 Quest；严禁以技术阻塞冒充 `insufficient_evidence`；严禁调外部写作工具、立项复制接口或读写内部库。 |

除 MCP 正式业务工具外，可按需直接使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search` / 网络访问），同时遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：放回 RG 研究树比较竞争方向与矛盾；反复碰壁时跳回第一性原理重审前提。仅对实质更新的父题写 `parent_questions`（否则 `[]`），无可靠归因则 `causal_interpretation=null`。
  `ScientificOutcome.disposition` 四档释义：
  - `affirmed`：证据支持主张 → 必填非空 `claim` 与支持证据；
  - `denied`：证据反驳主张 → 必填非空 `claim` 与反证；
  - `uncertain`：有明确 `claim` 但难定论 → 必填非空 `claim` 与非空 `uncertainty_basis`；
  - `insufficient_evidence`：材料不足 → 必须 `claim=null` 且非空 `missing_evidence`（技术失败不得冒充）。
  若最后 Target 后 Bundle 未再运行，独立核查并按短号调 `research_graph.candidates.promote` 转正高价值候选（未选留 RM），登记后按需读回，并维护 `question_relations.record`。读 Bundle `notes` 决定是否提 0–1 个新 Question；选 `entry_stage = idea | plan | reasoning`（进 `plan` 仅传 `reuse_idea_set_ref`）与非空 `cycle_focus`。按需派原生子智能体只读核验（纯格式错或 DeepFetch `retry` 无需审阅）；**原生子智能体无写隔离，严禁调任何 MCP 写口**（`research_graph.candidates.promote`、`human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`agent_runtime.acquisition.request`、RG 写口及外部写作工具）。
- **系统判断**：自动注入历史 `outcome` 绑定与展开 `research_time_basis`；校验引用、转换及首页交付确认卡/`completion_committed` 互斥锁；执行 3 轮工作区清理。

## 4. 关键路由与输出合同直链

Union 速查：`NextCycleProposal`（`idea | plan | reasoning` + `cycle_focus`）或 `CandidateCompletion`（含 `deliverables`）；自主建题 `autonomous_scope` → DeepFetch → `create | retry | decline`。
D14 恢复、交付卡重评与 `gate-c` 正例见[语义契约](references/contract.md)；Target 文献承接与 Owner 分工见[Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **收口审批死锁红线**：**需要人类审批 Quest 收口时，直接提交 `CandidateCompletion`（自动呈现首页交付确认卡等待确认），切勿先调 `human_request.open` 问审批而死锁。** 其他求助调 `human_request.open` 后立即交回等待。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；本阶段综合六入口审视研究树。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
