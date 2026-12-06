# Reasoning 语义契约

## 调用闭包

`ReasoningSkillRequest` 绑定 StageRunRequest、Run、Attempt、Fence、Session、Cycle、Question、Quest、Goal revision、epoch、ContextPack ref/hash 与冻结上下文。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Reasoning` 阶段与同一 `cycle_focus` 原文。

## 上下文与准确材料

首轮必保区直接提供完整 Question 六字段（见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）、有效 Goal 与持续条件、完整 FormalPlan（含全部 `selected_evidence_bindings` 与未安排 gap 的 `insufficiency`）、BundleReport、最后非空 Bundle 策略 `notes`、各 Target 关键结果（含无评价 Run-only、定性评价、失败与 `SemanticBarrier`）、重要限制、可引用叶（含 `implementation_revision_ref`）及阶段跳过原因。

历史协作沿[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)与 `human_interaction.read` 按需展开，保留各根反馈原版。Bundle 因 `experiment_briefs=[]` 跳过时，Reasoning 一并综合全部计划义务、不安排理由与已有工作，不把跳过当履行。续轮仅传增量变化与准确绑定；替换 epoch 使用新请求的完整绑定。

## 封闭输出与字段规则

主会话（`primary`）按 `oneOf` 包装于 `{"provider_output": ...}`：
- **常规闭合（`meta-research/reasoning-stage-output/v1`）**：顶层含 `schema_ref`、`scientific_outcome`、`next_cycle_proposal` 与 `candidate_completion`（后两项恰一项非 `null`）。
- **自主建题检查点（`meta-research/reasoning-autonomous-checkpoint/v1`）**：含 `schema_ref`、`scientific_outcome` 与 `autonomous_scope`（`mode="new"|"decompose"`、`question_blueprint`、`entry_stage` 及已知预算时的 `research_time_basis`；`mode="decompose"` 时额外必填 `parent_question_ref` 与非空 `decomposition_basis_refs[]`）。

`scientific_outcome` 关键规则：
- `evidence[]`：每项恰含 `{kind, ref, finding}`（`finding = supporting | negative | partial | context`）；技术阻塞不得伪装为 `insufficient_evidence`（四档 `disposition` 权威释义见[主 Skill](../SKILL.md)）。
- `causal_interpretation`：可为 `null`；非 `null` 时仅填 `attribution_basis_refs`（须全数出自 `evidence[].ref`）、`statement` 与 `confounders`。
- `research_synthesis`：`cycle.impact`、`current_question.progress`、`quest.impact` 与稀疏 `parent_questions`（**仅填本轮有实质或值得记录更新的冻结父题**，无则填 `[]`）。历史 `outcome` 绑定由系统自动注入。

`candidate_completion` 含 `rationale`、`deliverables`（`[{version_ref, path, title}]`）及已知预算时的 `research_time_basis`。已知预算时（`research_time_budget_revision != "unknown"`），`next_cycle_proposal` 与 `candidate_completion` 均须提交 `research_time_basis: {"decision": "continue" | "pause" | "redirect" | "ask_human" | "complete" | "undetermined", "decision_rationale": "..."}`（由装配层自动展开完整时间快照）。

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

提出 `autonomous_scope` 后系统保存初始 AR checkpoint 并触发 DeepFetch；同一 native Session 读回 `summary.md` 后决定：
- `create`：经 HC/RM/AE/RG 建题并挂接文献后，第三回合 `autonomous-resume` 仅返回后继选择（`next_cycle_proposal` 或 `candidate_completion`，不重抄 `ScientificOutcome`）；
- `decline`：拒绝建题并在 `decline.final_output` 返回完整常规 `meta-research/reasoning-stage-output/v1` 输出（含 `scientific_outcome` 与 `next_cycle_proposal` 或 `candidate_completion`）；
- **`retry`（D14）**：当 DeepFetch 失败、取消或无可用 `summary` 时，允许提交 `retry` 重新派发一次 DeepFetch（或选 `decline`）。

## 交付确认卡与完成锁

提交 `CandidateCompletion` 后由系统在首页渲染独立交付确认卡（支持单文件下载）：若用户在待审批期提交新全局指导，系统提供「继续研究，重新评估」（按新指导重开）或「仍按当前候选确认结束」（传 `acknowledge_pending_guidance=True`）；一旦确认收口并写入 `completion_committed` 乐观锁，该 Cycle 不再被误重开。
