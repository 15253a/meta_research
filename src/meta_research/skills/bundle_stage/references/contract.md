# Bundle 契约

## 调用闭包与阶段范围

`BundleStageRunRequest` 冻结 stage request、Cycle、epoch、Bundle Run、Fence、ContextPack、已接纳 FormalPlan（3 块：`rationale`、`obligations`、`work_briefs`）与 `selected_evidence_bindings`、授权及资源边界。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Bundle` 阶段与同一 `cycle_focus` 原文。提示中内联的 `Mounted server materials` 首页仅显示前 8 条，超限时附合规 `mounted_materials_page`（`offset=8`、`limit=20` 与共享 `query_revision`），续读按 `reader.arguments` 调用 `human_interaction.read(entry_kind="materials", offset=..., limit=20, query_revision=...)`；同会话续轮按原子基线推送 `mode: "delta"`（含 `added`、`removed`、`added_total` 及按 `added_all[8]` 定位的 `mounted_materials_page`）或在脏会话时推送 `mode: "replace_all"` 覆盖全集。

FormalPlan 中 `work_briefs=[]` 时由 AE 核验并跳过 Bundle 直达 Reasoning；非空时进入本阶段（详情见[Plan 合同](../../plan_stage/references/contract.md#brief后继和最终交接)）。

## 首轮 (`primary`) 与批次 (`target-batch`) 统一扁平契约

首轮与批次共用同一顶层扁平 5 键 JSON 对象（**无外层包装**，必填 5 键 `action`、`targets`、`brief_reports`、`notes`、`escalation`）：

| `action` | 必填组合与语义 |
| :--- | :--- |
| `propose_targets` | `targets` 为 1..64 个 8 键 `TargetSpec`；`brief_reports` 填 `null`；`notes` 非空（1..4000 字符）；`escalation` 为 `null` 或 `{kind, reason, details}`。 |
| `close_bundle` | 支持首轮零派单或全部 Target 结算后收口：`targets` 填 `null`；`brief_reports` 为覆盖当前 Plan 全部 `work_briefs` 的评价列表；`notes` 非空（写清总结、缺口与后续新 Question 线索）；`escalation` 为 `null` 或 `{kind, reason, details}`。唯一去向为 Reasoning，产出 6 字段 `BundleReport`（`bundle_report_ref`、`formal_plan_ref`、`target_outcomes`、`brief_reports`、`notes`、`escalation`）。 |

### 8 键 `TargetSpec` 拆分与风险声明

一切科研形态统一走通用骨架 `Implementation → Run → Evaluation`（`Target × Baseline` 正交，见[研究导航](../../references/research-navigation.md#baseline复用方法实施与评价)），具体实测值与 Run 组织留给 Target 自主实施交接。每个 `targets[]` 项严格包含以下 8 键：
- **`label`**：当前 Bundle 内唯一非空短标签。
- **`brief_keys`**：非空去重数组，须全部映射当前 Plan 的 `work_briefs[].key`（一份 Brief 可拆多 Target，多份 Brief 也可共享同一 Target；未安排 gap 不得虚构 Target）。
- **`depends_on`**：前置依赖的 Target `label` 列表（无依赖填 `[]`）；系统硬守 DAG 无环。**`SemanticBarrier` 与 `technical_blocker` 无正式 `TargetCommit`**，不可作为后续批次的已接纳前置依赖；其未启动下游依赖自动撤回。
- **`input_refs`**：精确冻结输入引用列表（接纳单层 `dataset_*`、`environment_*`、`asset_version_*`、`target_commit_*`、`M1/M2`、`content_selection_<12b36>`）。Bundle 工作台临时文件不是冻结输入，需交付 Target 时先经 `research_memory.assets.intake` 入库。
- **`reference_baseline_refs`**：可选推荐的已有 `baseline_ref` 列表（去重，最多 32 项，每项 1..96 字符；无推荐填 `[]`），系统派发时自动展开摘要与只读 reader 放入 `research_context.reference_baselines` 作软参考。
- **`risk_class`**：必填 `"normal"` 或 `"high"`（已授权内本地实施、GPU、长耗时、已授权数据与大产物均为 `"normal"`；未批准的破坏性修改、受限外传、扩权、外部费用或越界为 `"high"`，缺失不默认 `"normal"`）。
- **`evaluation_protocol`**：非空自然语言/结构化评价协议说明（含定量必测指标或纯定性核查标准；允许无指标定性评价，不以 checkpoint 数量作门槛）。
- **`guidance`**：非空软引导文本，说明本次 Target 的目标、范围、对照思路与注意事项；Target 可按实测情况自由组织 Run 与对照。

### `brief_reports` 与 `escalation`（收口与上层协调）

- **`brief_reports`**：`close_bundle` 时必填且须精确 1:1 覆盖当前 Plan 全部 `work_briefs`（不漏不重），每项含 `{brief_key, execution: "full" | "partial" | "none", note}`：
  - `execution` 归 Bundle Agent 按真实成果语义判断（系统仅核键覆盖与客观零执行规则：没有任何已执行 Target 的 brief 只能评 `"none"`，评 `"partial"` 或 `"none"` 时 `note` 必须非空）。
- **`escalation`**：`null` 或 `{kind, reason, details}`。用于向 Reasoning 报请科学前提不可行、策略转向、范围重评估或跨题协调；**`escalation` 非空表示需上层协调或策略取舍，绝不等于失败**。工程排障、等人类答复与真实负结果均如实记录，不误标为系统故障。

## 调度 (`dispatch`) 独立扁平契约

前沿中 `risk_class="normal"` 且输入就绪的 Target 由系统确定性直接启动；**仅当存在未授权 `risk_class="high"` Target、瞬时 `launch_input_errors` 或会话换代时，才唤起 `dispatch`**。`dispatch` 统一返回顶层扁平 4 键对象 `{action, selected_target_refs, replan_basis, rationale}`：

| `action` | 含义与条件 |
| :--- | :--- |
| `dispatch` | 从当前 `frontier` 选出 `dispatch_allowed=true` 且无 `launch_input_errors` 的非空 `selected_target_refs` 并行派发；未授权 `high` 风险 Target 按[Owner 操作](owner-operations.md)调 `human_request.open` 申请单工位授权，`replan_basis` 填 `null`。 |
| `revise_strategy` | 策略未封口、`frontier` 为空、无在途或阻塞 Target 且已有 Target 均已结算时（`strategy_revision_available=true`），回到 `target-batch` 提下一批或 `close_bundle`，`selected_target_refs` 填 `[]`、`replan_basis` 填 `null`。 |
| `wait` | 等待在途工作、高风险 Target 授权、外部条件或有依据的研究暂缓，`selected_target_refs` 填 `[]`、`replan_basis` 填 `null`。 |
| `replan_required` | **仅 `dispatch` 线缆支持**：科学证据表明无法在当前冻结 Plan 边界继续调度时提交，附非空 `rationale`（1..1000 字符）与 4 字段 `replan_basis`（`work_summary`、`next_focus`、`limitations[]`、`unfinished_work[]`）交 Reasoning，`selected_target_refs` 填 `[]`。 |

<!-- gate-c: bundle -->
```json
{
  "action": "propose_targets",
  "targets": [
    {
      "label": "target-1",
      "brief_keys": ["__experiment__"],
      "depends_on": [],
      "input_refs": [],
      "reference_baseline_refs": [],
      "risk_class": "normal",
      "evaluation_protocol": "Report exact validation metrics and qualitative observations.",
      "guidance": "Execute initial target covering __experiment__."
    }
  ],
  "brief_reports": null,
  "notes": "Dispatch one initial target covering __experiment__.",
  "escalation": null
}
```
