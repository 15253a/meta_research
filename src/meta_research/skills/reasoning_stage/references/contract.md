# Reasoning 语义契约

## 调用闭包

`ReasoningSkillRequest` 绑定 StageRunRequest、Run、Attempt、Fence、Session、Cycle、Question、Quest、Goal revision、epoch、ContextPack ref/hash 与冻结上下文。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Reasoning` 阶段与同一 `cycle_focus` 原文。

## 上下文与准确材料

首轮**必保内联区**直接提供完整 `accepted_question` 六字段（见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）、有效 Goal 与持续条件（`required_material.quest_goal_revision`）、`cycle_position`、`prior_accepted_bindings` 与 `plan_evidence_input`（完整 FormalPlan 含全部 `selected_evidence_bindings`、未安排 gap 的 `insufficiency` 及 `evidence_reuse_closure`）。

以下内容位于 **64 KiB 预览区**（可能被标记为 `preview` 或 `omitted`，需要完整内容时沿对应 `reader` 补读）：`research_context`（被折叠时仍保留 `graph_binding` 指针）、受优先保护的 `rg_overview`（7 入口）、`upstream_stage_closure` / Bundle 策略 `notes` 与 `accepted_target_commit_closures`（及 `target_result_summaries`，直接包含全部多 Run 指标、定性评价、`research-note` 摘录与 `D1/E1/L1` 候选短号，不再把 `accepted_measurement_closures` 折叠成 `summary_only`）。

历史协作沿[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)与 `human_interaction.read` 按需展开，保留各根反馈原版。Bundle 因 `experiment_briefs=[]` 跳过时，Reasoning 一并综合全部计划义务、不安排理由与已有工作，不把跳过当履行。续轮仅传增量变化与准确绑定；替换 epoch 使用新请求的完整绑定。

## 封闭输出与字段规则

仅当对应 JSON Schema 的 `oneOf` 变体数 > 1 时外层包装 `{"provider_output": ...}`（如 `primary` 与含 2 变体的 `autonomous-resume`；单变体输出直接为顶层对象，不包装 `provider_output`）：
- **常规闭合（`meta-research/reasoning-stage-output/v1`）**：顶层含 `schema_ref`、`scientific_outcome`、`next_cycle_proposal` 与 `candidate_completion`（后两项恰一项非 `null`）。
- **自主建题检查点（`meta-research/reasoning-autonomous-checkpoint/v1`）**：含 `schema_ref`、`scientific_outcome` 与 `autonomous_scope`（`mode="new"|"decompose"`、`question_blueprint`、`entry_stage` 及已知预算时的 `research_time_basis`；`mode="decompose"` 时额外必填 `parent_question_ref` 与非空 `decomposition_basis_refs[]`）。

`scientific_outcome` 关键规则：
- `evidence[]`：每项恰含 `{kind, ref, finding}`（`finding = supporting | negative | partial | context`）；引用 `current_target_evidence_closure` 或 `plan_evidence_input.evidence_reuse_closure` 中的 `EvidenceReuseLeaf` 时，映射为 **`ref = evidence_item_ref`、`kind = role`**；技术阻塞不得伪装为 `insufficient_evidence`（四档 `disposition` 权威释义见[主 Skill](../SKILL.md)）。
- `support_scope[]`：`affirmed | denied | uncertain` 必填非空唯一字符串数组；`insufficient_evidence` 允许 `support_scope: []`。
- `causal_interpretation`：可为 `null`；非 `null` 时仅填 `attribution_basis_refs`（须全数出自 `evidence[].ref`）、`statement` 与 `confounders`。
- `research_synthesis`：`cycle.impact`、`current_question.progress`、`quest.impact` 与稀疏 `parent_questions`（**仅填本轮有实质或值得记录更新的冻结 `graph_binding.parent_question_bindings` 父题**，每项固定 3 字段 `{question_ref, impact: "material"|"no_material"|"unknown", statement}`，无则填 `[]`）。历史 `outcome` 绑定由系统自动注入。

`candidate_completion` 含 `rationale`、`deliverables`（`[{version_ref, path, title}]`——**单文件 RM 资产填 `path: null`**，目录资产填有效相对 `path` 或 `null`）及已知预算时的 `research_time_basis`。已知预算时（`research_time_budget_revision != "unknown"`），`next_cycle_proposal` 与 `candidate_completion` 均须提交 `research_time_basis: {"decision": "continue" | "pause" | "redirect" | "ask_human" | "complete" | "undetermined", "decision_rationale": "..."}`（由装配层自动展开完整时间快照）。

<!-- gate-c: reasoning -->
```json
{
  "provider_output": {
    "schema_ref": "meta-research/reasoning-stage-output/v1",
    "scientific_outcome": {
      "outcome_ref": "reasoning_outcome_demo_1",
      "disposition": "insufficient_evidence",
      "claim": null,
      "evidence": [],
      "missing_evidence": ["No controlled run has been executed yet."],
      "uncertainty_basis": ["Key parameter sensitivity remains untested."],
      "support_scope": ["Initial cycle setup only."],
      "limitations": ["No empirical measurements collected yet."],
      "causal_interpretation": null,
      "research_synthesis": {
        "cycle": {"impact": "Established missing evidence scope for next cycle."},
        "current_question": {"progress": "Question remains open pending first experiment."},
        "parent_questions": [],
        "quest": {"impact": "Quest stays on track; next cycle should test baseline."}
      },
      "notes": ""
    },
    "next_cycle_proposal": {
      "cycle_focus": "Execute initial controlled baseline comparison.",
      "target_question_ref": "__question_ref__",
      "entry_stage": "idea",
      "research_time_basis": {
        "decision": "continue",
        "decision_rationale": "Ample research time remains for an initial experimental cycle."
      }
    },
    "candidate_completion": null
  }
}
```

## NextCycleProposal

`entry_stage` 只能为 `idea | plan | reasoning`（绝不直接进入 `bundle`），且必填非空 `cycle_focus` 与开放的 `target_question_ref`：
- 选 `plan` 时仅在 `next_cycle_proposal` 填 **`reuse_idea_set_ref`**（格式 `^idea_outcome_[A-Za-z0-9_-]+$`），由系统自动构造跳过依据；
- 选 `idea` 或 `reasoning` 时不提交多余跳过映射字段，由系统按本轮 `ScientificOutcome` 绑定转换。

`cycle_focus` 随 transition 参与哈希与公开投影，供下一 Cycle 各根同源继承；恢复仍沿原冻结绑定，不切换 `latest`。

## AutonomousCreation 与恢复（D14）

提出 `autonomous_scope` 后系统保存初始 AR checkpoint 并触发 DeepFetch；同一 native Session 读回 `summary.md` 后以平铺结构 `{"action": "create" | "decline" | "retry", "final_output": ...}` 返回决定（仅当存在 `create`/`retry` 与 `decline` 两个变体时外层包装 `provider_output`；若仅剩 `decline` 单变体则不包装）：
- `create`：`final_output` 为修订后的 `meta-research/reasoning-autonomous-checkpoint/v1`；经 HC/RM/AE/RG 建题并挂接文献后，第三回合 `autonomous-resume` 仅返回后继选择（`next_cycle_proposal` 或 `candidate_completion`，不重抄 `ScientificOutcome`）；
- `decline`：拒绝建题，将完整常规 `meta-research/reasoning-stage-output/v1`（含 `scientific_outcome` 与 `next_cycle_proposal` 或 `candidate_completion`）直接填入 `final_output`（无嵌套 `decline` 包装）；
- **`retry`（D14）**：当 DeepFetch 失败、取消或无可用 `summary` 时，可提交 `{"action": "retry", "final_output": null}` 重新派发一次 DeepFetch（或选 `decline`）。

## 交付确认卡与完成锁

提交 `CandidateCompletion` 后由系统在首页渲染独立交付确认卡（支持单文件下载）：若用户在待审批期提交新全局指导，系统提供「继续研究，重新评估」（按新指导重开）或「仍按当前候选确认结束」（传 `acknowledge_pending_guidance=True`）；一旦确认收口并写入 `completion_committed` 乐观锁，该 Cycle 不再被误重开。
