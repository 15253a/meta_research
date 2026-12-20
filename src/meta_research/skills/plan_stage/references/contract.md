# Plan 输入、判断与交接合同

配合[Plan 主 Skill](../SKILL.md)与[工具和 Owner 操作](owner-operations.md)使用；材料保管与历史发现另见[研究导航](../../references/research-navigation.md)与[材料与保管](../../references/materials-and-custody.md)。

## 首轮输入

首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Plan` 阶段与 `cycle_focus` 原文（若与当前冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）。首轮直接提供：

| 内容 | 直接提供 | 按需读取与边界 |
| :--- | :--- | :--- |
| 当前 Question | 完整正文与准确来源（见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）。 | 相关问题从 RG Question 发现；Question 保持稳定。 |
| 当前 IdeaSet | 一份明确绑定的完整正文（含全部候选），或前驱 Reasoning 明确沿用的准确集合与来路。 | 其他历史集合经 RG Question 按需查阅；沿用不自动继承旧 Plan 覆盖。 |
| 目标、指导、立项与前驱 | 当前完整 Quest Goal、持续条件、研究风格、适用指导与回复、必要前驱 Reasoning 交接，以及可选 `creation_basis` / `literature_binding`。 | 读 `creation_basis` 按需传 `basis_ref` 与 `view="understanding"|"source"|"literature"`；读 `idea_content_*` / `plan_content_*` 无需传 `version_ref`。 |
| 材料与能力入口 | 已有材料引用与 3 轮窗口可读目录；常用操作摘要与 `tools.catalog.page` / `tools.contracts.read`。 | 仅按未知需要查证，不把整个目录预先塞入首轮。 |

## 3 块 Plan 输出结构（无双层信封）

模型直出单层 3 块 JSON 对象：`{rationale, obligations, work_briefs}`。适配器自动补全 `schema_ref`、`kind="PlanDocument"`、`question_ref`、`idea_set_ref`、`context_pack_ref`、`gap_set`、`bundle_disposition` 及经统一解析器核验的 `selected_evidence_bindings`（零 64 位哈希）。

- **`rationale`**：非空字符串（上限 **8,192 字符**），交代本轮范围取舍、Appetite 软时间预算考量与是否复用成熟框架/开源基线。
- **`obligations[]`（1..64 项）**：每项精确 6 键：`key`、`statement`、`minimum_support`、`status`（`"covered" | "gap"`）、`evidence_uses[]`（每项 `{evidence_ref, claim}`）、`gap_reason`（`string | null`）。
  - `status="covered"`：至少 1 条 `evidence_uses` 且 `gap_reason=null`。
  - `status="gap"`：允许 `evidence_uses=[]`（不强加非空证据门槛），须填非空 `gap_reason`（未安排 Brief 的 gap 需同时说明为何本轮不安排）。
- **统一 `evidence_ref`**：在 `evidence_uses[].evidence_ref` 直接引用本 Quest 已接受的短号（`target_commit_*`、`variant_run_*`、`evaluation_attempt_*`、`metric_result_*`、`baseline_*`、`dataset_*`、`environment_*`、`asset_version_*`、`literature_snapshot_*`、`paper_id`、`M1`/`M2`…、`human_response_*`、`soft_constraint_*`、`goal_rev_*`、`reasoning_outcome_*`），严禁传入 64 位哈希或编造引用。
- **`work_briefs[]`（0..64 项，允许 `[]`）**：每项精确 5 键：`key`、`obligation_keys[]`（非空且全部为 `gap` 义务）、`goal`、`design_and_constraints`（含方法取舍与成熟框架偏好；不预先审核工位物理装配）、`idea_refs[]`（引用当前 `IdeaSet` 的 `key`，可为空）。

## 路由与最终交接

| 本轮判断 | 交接与去向 |
| :--- | :--- |
| `work_briefs` 非空（含仍有未安排 gap） | 派生 `work_required` → 进入 Bundle 仅组织已列 Brief；未安排 gap 及其 `gap_reason` 完整保留给 Reasoning。 |
| `work_briefs=[]`（全部 covered 或有依据本轮不安排） | 派生 `no_new_work_required` → AE 核验后跳过 Bundle 直接交 Reasoning（跳过不代表义务全履行或 Question 完成）。 |
| 关键原件、权限或答复缺失且无可独立工作 | 完成可独立部分后调用 `human_request.open` 并立即交回系统等待，不提交残缺 Plan。 |

**写作两时点分界**：Plan 提交时已存在且符合要求的产物可支持 `covered`；Plan 之后由 Target 产出的文稿由 Target 交卷、Bundle 报告并交 Reasoning 综合，不回写旧 Plan。交付规范适配任务类型（提纲、初稿、报告、论文分别按相应要求）。

<!-- gate-c: plan -->
```json
{
  "rationale": "Focus Cycle 1 on ob-1 using a mature baseline framework within advisory appetite.",
  "obligations": [
    {
      "key": "ob-1",
      "statement": "Measure primary accuracy delta on held-out split.",
      "minimum_support": "At least one accepted evaluation run under the frozen split.",
      "status": "gap",
      "evidence_uses": [],
      "gap_reason": "No accepted run exists yet for this split."
    }
  ],
  "work_briefs": [
    {
      "key": "brief-1",
      "obligation_keys": ["ob-1"],
      "goal": "Run baseline vs candidate comparison on held-out split.",
      "design_and_constraints": "Use frozen dataset split only; prefer mature framework; hold seed fixed.",
      "idea_refs": ["__idea_ref__"]
    }
  ]
}
```

## 独立审阅、正式接纳与续接

根连续委派原生独立子智能体对草稿与关键原件执行只读科学核验，将意见交回根修订后提交；RM 保管内容、RG 接纳 `FormalPlan`、AR/AE 形成 `StageCommit`。原生子智能体共享根的 MCP 通道，**严禁在子智能体中调用任何 MCP 写操作**。一次校验聚合全部结构与引用错误并返回 `ErrorEnvelope`（最多 8 条 + `truncated_count`）；新指导、答复与拒绝反馈沿原根会话增量续接。
