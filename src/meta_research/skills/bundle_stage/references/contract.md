# Bundle 契约

## 调用闭包与阶段范围

`BundleStageRunRequest` 冻结 stage request、Cycle、epoch、Bundle Run、Fence、ContextPack ref/hash、已接纳 FormalPlan（三块：`rationale`、`obligations`、`work_briefs`）与 `selected_evidence_bindings`、授权及资源边界。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Bundle` 阶段与同一 `cycle_focus` 原文。提示中内联的 `Mounted server materials` 首页仅显示前 8 条，超限时附合规 `mounted_materials_page`（`offset=8`、`limit=20` 与共享 `query_revision`），续读按 `reader.arguments` 调用 `human_interaction.read(entry_kind="materials", offset=..., limit=20, query_revision=...)`；同会话续轮按原子基线推送 `mode: "delta"` 或在脏会话时推送 `mode: "replace_all"` 覆盖全集。

FormalPlan 中 `work_briefs=[]` 时由 AE 核验并跳过 Bundle 直交 Reasoning（详见[Plan 合同](../../plan_stage/references/contract.md)）；非空时进入本阶段。时间预算仅为 Appetite 软估计，Bundle 可在价值判断下带缺口调用 `close_bundle`（含零派单收口），唯一去向为 Reasoning。

## 平铺输出 Union 与 8 键 `TargetSpec`

首轮（`primary`）与后续批次（`target-batch`）统一返回**顶层平铺 5 键对象**（严禁外层包装 `provider_output`）：`{action, targets, brief_reports, notes, escalation}`：
- **`action="propose_targets"`**：提交非空 `targets[]`（1..N 项 8 键 `TargetSpec`），`brief_reports: null`、`notes` 非空、`escalation: null`。
- **`action="close_bundle"`**：无在途 Target 时收口（支持零派单收口），`targets: null`、`brief_reports` 必填且覆盖 FormalPlan 全部 `work_briefs`（每项 `{brief_key, execution: "full"|"partial"|"none", note}`）、`notes` 非空、`escalation` 必填（无跨层报请填 `null`；确需向上汇报科学前提变化、预算或计划外发现时填 `{kind, reason, details}`，**非空 `escalation` 属正常跨层沟通，不判为失败**）。

每个 `TargetSpec` 固定 8 键（不再预登记 Baseline/Variant/Evaluation，不手抄代码指纹或 64 位哈希）：
- `label`：当前 Bundle 内唯一语义标签；
- `brief_keys[]`：非空且全部命中当前 FormalPlan `work_briefs[].key`（一份 Brief 可拆多 Target，多份 Brief 也可共享一 Target；未安排 gap 不得虚构 Target）；
- `depends_on[]`：依赖的同批或已接纳 `TargetCommit` 标签列表（DAG 无环；零 Commit 的 `SemanticBarrier`/`TechnicalBlocker`/`cancelled` 严禁作前置依赖，其未启动下游自动撤回）；
- `input_refs[]`：单层冻结输入列表，直接接纳 `dataset_*`、`environment_*`、`asset_version_*`、`target_commit_*`、`M1/M2` 与 `content_selection_<12b36>`（Bundle 工作台临时文件须先经 `research_memory.assets.intake` 入库后传入）；
- `reference_baseline_refs[]`：可选已有 `baseline_ref` 列表（去重，最多 32 项；无推荐填 `[]`），系统自动展开摘要卡与只读 reader 放入 `research_context.reference_baselines`；
- `risk_class`：必填 `"normal" | "high"`（已授权本地实施、GPU、长耗时、合规数据与大产物为 `normal`；未批准破坏性修改、受限外传、扩权、外部费用或越界为 `high`）；
- `evaluation_protocol`：本 Target 的定量或定性评测协议说明（允许纯定性无指标评价；所有领域 JSON 不得为 `{}`，仅递归禁 5 个系统路由键：`adapter_kind`、`container_image`、`execution_payload`、`provider_registry`、`runtime_binding`）；
- `guidance`：非空引导说明字符串（`minLength: 1`，不可为 `null`；原样透传给 Target 作软引导，不约束其按实测灵活拆分多 Run 对照）。

## 方法骨架、调度与 6 字段 `BundleReport`

一切科研形态统一走 `Implementation → Run → Evaluation`（`Target × Baseline` 正交，见[研究导航](../../references/research-navigation.md#baseline复用方法实施与评价)），实际执行与评价交接归 Target `outputs/result.json`、`TargetRun` 与 `TargetCommit`。

前沿中 `risk_class="normal"` 且输入就绪的 Target 由系统确定性启动；仅未授权 `high` 风险或 `launch_input_errors` 唤起去噪 `dispatch`（`action`: `"dispatch" | "wait" | "revise_strategy"`；对未授权 `high` Target 走 Q3-slim `human_request.open({request_kind: "capability_authorization", target_ref, reason?, effect_id?})`）。

全部 Target 结算（含 `committed`、`semantic_barrier`、`technical_blocker`、`cancelled` 4+2 终态）后，读回完整多 Run 指标与研究笔记摘要，按需调 `research_graph.candidates.promote` 转正高价值 `D1/E1/L1` 候选，再提交 `action="close_bundle"`。系统确定性组装 6 字段 `BundleReport`（`bundle_report_ref`、`formal_plan_ref`、`target_outcomes` 无 12 条截断、`brief_reports`、`notes`、`escalation`），AE 核验生成 `StageCommit` 后唯一流向 Reasoning。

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

<!-- gate-c: bundle_close -->
```json
{
  "action": "close_bundle",
  "targets": null,
  "brief_reports": [
    {
      "brief_key": "__experiment__",
      "execution": "none",
      "note": "Zero-dispatch closure after confirming premise blocker with upstream evidence."
    }
  ],
  "notes": "Closing bundle cleanly for Reasoning reassessment without dispatching invalid work.",
  "escalation": {
    "kind": "scientific_premise",
    "reason": "Upstream dataset lacks required labels for this protocol.",
    "details": "Escalating to Reasoning for next-cycle pivot; not a technical failure."
  }
}
```
