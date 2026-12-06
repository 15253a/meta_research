---
name: reasoning-stage
description: 分析本轮工作，经 RG 六入口审视整体路线与关键关系，交接当前认识并选择下一步研究或收口。
---

# Reasoning：分析本轮、审视整体并选择下一步

分析本 Cycle 实际工作、经 RG 放回整棵研究树作抽象综合、承接未整理资源并决定下一步或收口；一轮可以认识未变，Cycle 收口不等于 Question 已回答。

## 1. 角色、输入与输出 Union

首轮必保区提供 Question、Goal 与条件、FormalPlan、BundleReport、最后非空 Bundle notes、各 Target 关键结果/限制/可引用叶（含 `implementation_revision_ref`）、`rg_overview` 六入口及跳过或 `SemanticBarrier` 原因。

按路由输出封闭结构：
- **常规闭合（`meta-research/reasoning-stage-output/v1`）**：`{"provider_output": {"schema_ref": ..., "scientific_outcome": ..., "next_cycle_proposal" | "candidate_completion"}}`（后两项互斥；`CandidateCompletion` 附 `rationale` 与 `deliverables`；已知预算填 `research_time_basis`）。
- **自主建题检查点（`meta-research/reasoning-autonomous-checkpoint/v1`）**：`autonomous_scope`（`new | decompose`）→ DeepFetch 读回 `summary.md` → 同根决定 `create | retry | decline`（第三回合不重抄 `ScientificOutcome`）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Idea / Plan / Bundle 对称） |
| :--- | :--- |
| **可读** | RG 六入口、`research_memory.stage_context.read`（本阶段 5 切面，Bundle 共 8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`human_interaction.read`、`research_memory.content.read`、`effects.reconcile`、挂载目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.read` / `human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁签发 Owner receipt、自建 Question/Cycle 或关闭 Quest；严禁把技术阻塞或未测量冒充 `insufficient_evidence`；严禁调用外部写作模型、立项复制接口或读写内部控制库。 |

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：放回 RG 研究树比较竞争方向、抽象前提与矛盾；**反复碰壁或收益递减时，跳回全局从第一性原理重审是否解假问题或错前提**。仅对有实质更新的父题写 `parent_questions`（否则 `[]`），无可靠归因则 `causal_interpretation=null`。
  `ScientificOutcome.disposition` 四档权威释义：
  - `affirmed`：现有证据足以支持明确主张 → 必填非空 `claim` 与支持证据；
  - `denied`：现有证据足以反驳明确主张 → 必填非空 `claim` 与反证；
  - `uncertain`：已有明确 `claim` 但证据尚难定论 → 必填非空 `claim` 与非空 `uncertainty_basis`；
  - `insufficient_evidence`：现有材料不足以形成明确主张 → 必须 `claim=null` 且填写非空 `missing_evidence`（技术失败不得冒充此项）。
  若最后一个 Target 后 Bundle 未再运行，承接 Target 的 Dataset/Environment/Literature（含 `literature_candidates`）登记并读回，维护 `research_graph.question_relations.record`。选 `entry_stage = idea | plan | reasoning`（不进 Bundle；进 `plan` 仅传 `reuse_idea_set_ref`）与非空 `cycle_focus`，至多发起 0–1 个自主建题。提交前委派原生独立子智能体核验草稿、Target 原始输出与指标语义（纯格式/引用错直接重交）。
- **系统判断**：自动注入历史 `outcome` 绑定与展开 `research_time_basis`；校验引用、转换及首页交付确认卡/`completion_committed` 互斥锁；执行 3 轮工作区清理。

## 4. 关键路由与输出合同直链

Union 速查：`NextCycleProposal`（`idea | plan | reasoning` + `cycle_focus`）或 `CandidateCompletion`（含 `deliverables`）；自主建题 `autonomous_scope` → DeepFetch → `create | retry | decline`。
D14 恢复、交付卡重评与 `gate-c` 正例见[语义契约](references/contract.md)；Target 文献承接与 Owner 分工见[Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **收口审批死锁红线**：**需要人类审批 Quest 收口时，直接提交 `CandidateCompletion`（系统自动呈现首页交付确认卡等待确认），切勿先调 `human_request.open` 询问审批而将本会话挂起死锁。** 其他求助调 `human_request.open` 后立即交回等待。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Reasoning 综合全部六入口审视研究树。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
