# Idea 候选与闭包契约

## 研究结果

恰好形成 `IdeaSet | NoViableCandidate` 一项（无第三出口），顶层信封为 `{"outcome": {"kind": "...", "payload": {...}}}`；`question_ref` 与 `context_pack_ref` 由适配器自动回填，wire 端不提交。

- **`IdeaSet`**：`candidates[]`（至少 1 项，含唯一 `candidate_key`、`direction`、`rationale`、`evidence_boundary`）、`recommendation: string | null`（仅作非绑定参考，完整集合仍交 Plan 正式选择）与 `notes`。`evidence_boundary` 严格区分 `accepted_evidence_refs`、`supported`、`inferred` 与 `unknown`。
- **`NoViableCandidate`**：包含 `exploration_scope`、`candidate_families_considered[]`（`family`、`why_not_viable`、`evidence_refs`）、`evidence_boundary`、`overturn_conditions[]`、`why_plan_cannot_proceed` 与 `notes`。仅限本次冻结范围，严禁将等待人类或技术故障改写为不可行。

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

按[Idea 主 Skill](../SKILL.md)在根会话内连续完成草稿、独立审阅与修订。草稿与最终内容分别绑定实际哈希；独立反馈留在原生执行记录中，根负责最终判断，不另设审批表单。

同一 submission identity 仅绑定一个不可变规范 payload 与调用闭包；RM 内容、RG 决策、AR 执行与 AE `StageCommit` 各自持久保存。`rejected` 形成有来源后继；`stale` 沿新请求重验精确绑定；`needs_input` 交回系统等待；宿主会在重开前按 `submission_ref` 核查已落盘的 RM 内容与 RG 决策（若属本根发起的 `human_request.open` 或 `research_memory.assets.intake` 等 MCP 写调用结果未知，才由原根沿原 `effect_id` 调 `effects.reconcile` 对账）；`technical_blocker` 在副作用明确后按正常路径恢复。

确需改变 Quest 整体目标或完成标准时，按[正式 Quest 目标演化](../../references/cycle-work.md#正式-quest-目标演化)判断并提交演化；目标演化不替代 Question 建题或后继选题，新问题线索留给 Reasoning 综合。
