# Idea 候选与闭包契约

## 研究结果

恰好形成单层平铺对象 `{kind, candidates, recommendation, no_viable, notes}`（`kind` 仅限 `IdeaSet | NoViableCandidate`，无双层信封，无第三出口）；`question_ref` 与 `context_pack_ref` 由适配器自动回填，wire 端不提交。

- **`IdeaSet`**：`candidates[]`（至少 1 项，精确 5 键：`key`、`direction`、`rationale`、`unknowns`、`evidence_refs`）、`recommendation: string | null`（仅作非绑定参考，但修改它视为实质修订）、`no_viable: null` 与 `notes`。
- **`NoViableCandidate`**：`candidates: null`、`recommendation: null`、`no_viable: {summary, considered:[{approach, why_unviable}], overturn_conditions, evidence_refs}` 与 `notes`。`considered` 与 `overturn_conditions` 均至少 1 项；严禁将等待人类或技术故障改写为不可行。
- **统一 `evidence_refs`**：引用本 Quest 已接受的精确短号（如 `target_commit_*`、`asset_version_*`、`literature_snapshot_*`、`paper_id`、`M1`/`M2`…、`human_response_*`、`soft_constraint_*`、`goal_rev_*`、`reasoning_outcome_*`），合计最多 100 个不同引用，允许为空数组 `[]`；严禁传入 64 位哈希或跨 Quest 引用。

历史集合读取与正式沿用边界见[输出与交接](io-contract.md#输出与交接)。

<!-- gate-c: idea -->
```json
{
  "kind": "IdeaSet",
  "candidates": [
    {
      "key": "cand-1",
      "direction": "Compare optimizer schedules on baseline split",
      "rationale": "Isolates learning-rate decay effect with minimal confounds.",
      "unknowns": "Exact optimal decay factor on target split.",
      "evidence_refs": []
    }
  ],
  "recommendation": "Start with cand-1.",
  "no_viable": null,
  "notes": ""
}
```

## 修订与接纳

按[Idea 主 Skill](../SKILL.md)在根会话内连续完成草稿、独立只读审阅与修订后交回唯一最终候选（适配器以单回合 `advisory_unobserved` 方式落盘校验，`reviewed_draft` 与 `final_outcome` 同源）。原生子智能体共享根的 MCP 通道，执行只读核验并返回意见，严禁调用任何 MCP 写操作。

同一 submission identity 仅绑定一个不可变规范 payload 与调用闭包；RM 内容、RG 决策、AR 执行与 AE `StageCommit` 各自持久保存。被 Owner 域驳回后在原根实质修订形成有来源后继——仅修改 `key`、`notes`、列表顺序或多余空格仍会被判为同一实质结论而拒收；数学符号、上标、运算符、小数点及 `recommendation` 的修改均被保留并视为实质变化；若本根主动发起的 MCP 写调用结果未知，重开后沿原 `effect_id` 调 `effects.reconcile` 只读对账再恢复。

确需改变 Quest 整体目标或完成标准时，按[正式 Quest 目标演化](../../references/cycle-work.md#正式-quest-目标演化)判断并提交演化；目标演化不替代 Question 建题或后继选题，新问题线索留给 Reasoning 综合。
