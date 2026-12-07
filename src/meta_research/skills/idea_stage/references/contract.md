# Idea 候选与闭包契约

## 研究结果

恰好形成 `IdeaSet | NoViableCandidate` 一项（无第三出口），顶层信封为 `{"outcome": {"kind": "...", "payload": {...}}}`；`question_ref` 与 `context_pack_ref` 由适配器自动回填，wire 端不提交。

- **`IdeaSet`**：`candidates[]`（至少 1 项，含唯一 `candidate_key`、`direction`、`rationale`、`evidence_boundary`）、`recommendation: string | null`（仅作非绑定参考，完整集合仍交 Plan 正式选择）与 `notes`。`evidence_boundary` 严格区分 `accepted_evidence_refs`、`supported`、`inferred` 与 `unknown`。
- **`NoViableCandidate`**：包含 `exploration_scope`、`candidate_families_considered[]`（**至少 1 项**，每项含 `family`、`why_not_viable`、`evidence_refs`）、`evidence_boundary`、`overturn_conditions[]`（**至少 1 条非空条件**）、`why_plan_cannot_proceed` 与 `notes`。仅限本次冻结范围，严禁将等待人类或技术故障改写为不可行。
- **`accepted_evidence_refs`（及 `evidence_refs`）红线**：仅接受本 Quest 在 Research Memory 已接纳的 `asset_version_...` 引用（合计最多 100 个不同引用）；文献快照（`literature_snapshot_...`）、`TargetCommit`、`ScientificOutcome` 与 `HumanReply` 等非 `asset_version_...` 来源严禁填入该字段（否则报 `asset_quest_scope_invalid`），应在 `supported` / `inferred` 正文中明确引用。

历史集合读取与正式沿用边界见[输出与交接](io-contract.md#输出与交接)。

<!-- gate-c: idea -->
```json
{
  "outcome": {
    "kind": "IdeaSet",
    "payload": {
      "candidates": [
        {
          "candidate_key": "cand-1",
          "direction": "Compare optimizer schedules on baseline split",
          "rationale": "Isolates learning-rate decay effect with minimal confounds.",
          "evidence_boundary": {
            "accepted_evidence_refs": [],
            "supported": "Baseline setup is defined in accepted question.",
            "inferred": "Schedule sensitivity may explain variance.",
            "unknown": "Exact optimal decay factor on target split."
          }
        }
      ],
      "recommendation": "Start with cand-1.",
      "notes": ""
    }
  }
}
```

## 修订与接纳

按[Idea 主 Skill](../SKILL.md)在根会话内连续完成草稿、独立只读审阅与修订后交回唯一最终候选（适配器以单回合 `advisory_unobserved` 方式落盘校验，`reviewed_draft` 与 `final_outcome` 同源）；独立反馈留在原生执行记录中，根负责最终判断，不另设审批表单。原生子智能体共享根的 MCP 通道，执行只读核验并返回意见，严禁调用任何 MCP 写操作（如 `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`research_graph.question_relations.record`、RG 资源写口或 `agent_runtime.acquisition.request`）。

同一 submission identity 仅绑定一个不可变规范 payload 与调用闭包；RM 内容、RG 决策、AR 执行与 AE `StageCommit` 各自持久保存。被 Owner 域驳回后在原根实质修订形成有来源后继——仅修改 `candidate_key`、`recommendation`、`notes`、列表顺序或标点空格仍会被判为同一实质结论而拒收，必须实质更新研究方向、论证或证据边界；输入或版本变化时沿新请求重验精确绑定；求助后交回系统等待答复；若本根主动发起的 `human_request.open` 或 `research_memory.assets.intake` 等 MCP 写调用结果未知，重开后沿原 `effect_id` 调 `effects.reconcile` 只读对账再恢复。

确需改变 Quest 整体目标或完成标准时，按[正式 Quest 目标演化](../../references/cycle-work.md#正式-quest-目标演化)判断并提交演化；目标演化不替代 Question 建题或后继选题，新问题线索留给 Reasoning 综合。
