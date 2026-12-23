---
name: bundle-stage
description: 在已接纳 FormalPlan 内组织并滚动启用 Target，开展探索、材料整理、实验或其他研究，用真实接纳结果收口或说明跨层报请。
---

# Bundle：组织实际研究

在已接纳 FormalPlan 内按通用科研骨架（`Implementation → Run → Evaluation`，`Target × Baseline` 正交）滚动组织 Target 派发与资源整理；Target 按 `target-execution` 与 `evaluation_protocol` 实施并交由 `Owner` 接纳 `TargetRun` 与 `TargetCommit`。本阶段保持 Plan 承诺与 `cycle_focus` 原文，时间预算仅作范围取舍的软估计（Appetite），取舍与后续新 Question 线索写入 `notes`。

## 1. 角色、输入与平铺输出 Union

首轮收 FormalPlan（`rationale`、`obligations`、`work_briefs`）、`selected_evidence_bindings`、Question、Goal、inbox 与 `rg_overview`；后续收 `frontier`、在途状态与已结算结果。按回合输出顶层平铺 JSON（不包 `provider_output`）：
- **首轮 (`primary`) 与批次 (`target-batch`)**：统一两动作：
  - **`propose_targets`**：提交 8 键 `TargetSpec` 列表（`label / brief_keys[] / depends_on[] / input_refs[] / reference_baseline_refs[] / risk_class / evaluation_protocol / guidance`），`brief_reports: null`、`notes`、`escalation: null`；`input_refs[]` 接纳单层 `dataset_*`、`environment_*`、`asset_version_*`、`target_commit_*`、`M1/M2`、`content_selection_<12b36>`。
  - **`close_bundle`**：完成收口或零派单收口，产出 6 字段 `BundleReport`（`bundle_report_ref`、`formal_plan_ref`、`target_outcomes` 无 12 条截断、`brief_reports[{brief_key, execution, note}]` 覆盖全部 `work_briefs`、`notes`、`escalation` 必填默认 `null`），唯一去向为 Reasoning。
- **调度 (`dispatch`)**：`risk_class="normal"` 且输入就绪的前沿 Target 由系统确定性启动；仅未授权 `high` 风险或 `launch_input_errors` 唤起去噪 `dispatch`（`action`: `"dispatch" | "wait" | "revise_strategy"` 或附 `escalation` 交 Reasoning）。

领域 JSON 不得为 `{}`，仅禁 5 个系统路由键（`adapter_kind`/`container_image`/`execution_payload`/`provider_registry`/`runtime_binding`；详表见[Bundle 契约](references/contract.md)）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（以实时工具目录为准，与 Reasoning 对称） |
| :--- | :--- |
| **可读** | `tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、`advancement_engine.research_time.read`、`human_interaction.read`（`materials` 首页 8 条续读）、`human_guidance.read`；RG 只读（`questions.page`/`question_history.read`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`、`environments.*`、`literature.*`、`quest_goal.read`）；RM 与工作区（`content.read`、`stage_context.read`、`creation_basis.read`、`research_notes.read`、`assets.page`/`.lifecycle`、挂载与 3 轮工作区）。 |
| **可写** | `research_graph.candidates.promote`（`commit_ref`+短号一键转正）、`research_memory.assets.intake`、RG 6 写口（`datasets.*`/`environments.*`/`literature.*` 各 `register`/`reference`）、`quest_goal.evolve`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁替未安排 gap 虚构 Target、把工作区临时路径当冻结输入、在途未结时封口、篡改 Plan/Commit，或调外部写作模型、Target 进度观察与立项复制接口。 |

除 MCP 工具外，可按需使用 Codex 原生 Shell、文件工具与联网（`web_search`），须遵守只读原件不可原位修改与本角色写权边界。

## 3. Agent 判断 vs 系统判断

- **Agent 判断**：按 `work_briefs` 与复现边界拆 Target（可多 Run 对照），填 `risk_class`（`normal | high`）、`evaluation_protocol`、可选 `reference_baseline_refs` 与软引导 `guidance`。结算后读回完整多 Run 指标与笔记摘要，逐 Brief 评定 `brief_reports[].execution`（`completed | partial | not_executed`），决定继续 `propose_targets` 或 `close_bundle`（确需向上跨层报请时填非空 `escalation`，不将其视为失败）。正式 `TargetCommit` 后独立复核 `D1/E1/L1` 候选，调 `research_graph.candidates.promote` 转正高价值项（未选留 RM），后续新 Question 线索写 `notes` 交 Reasoning。可派只读子智能体核验，**严禁子智能体调任何 MCP 写口**。
- **系统判断**：仅守 3 底线（合法 `brief_keys` 映射、依赖 DAG 无环、封口无在途）；执行后算代码指纹、自动启动就绪 `normal` 前沿并确定性建 `BundleReport`。

## 4. 关键路由、求助红线与共享参考

8 键 `TargetSpec`、`brief_reports`、`escalation` 与 `gate-c` 正例见[Bundle 契约](references/contract.md)；滚动操作与 Q3-slim 授权见[Owner 操作](references/owner-operations.md)。
- **求助与授权（Q3-slim）**：已启动 Target 受阻由原根求助，局部故障耗尽由系统发 `barrier.origin="system"` 的 `technical_blocker` 卡入 Inbox；未启动 `risk_class="high"` Target 仅传 `{request_kind: "capability_authorization", target_ref, reason?, effect_id?}` 调 `human_request.open`（缺省 `effect_id='cap-auth:{target_ref}'`），拒批落 `cancelled/authorization_declined` 卡入 Inbox，由 Bundle 自主改派安全 `normal` 替代、求助或带缺口 `close_bundle`。查障碍详情调 `research_memory.content.read({"source_ref": handoff_manifest_ref})`（7 键白名单）。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Bundle 重点看 Dataset、Environment、Baseline 与 Human Interact。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
