---
name: bundle-stage
description: 在已接纳 FormalPlan 内组织并滚动启用 Target，开展探索、材料整理、实验或其他研究，用真实接纳结果收口或说明语义修订理由。
---

# Bundle：组织实际研究

在已接纳 FormalPlan 内按通用科研骨架（`Implementation → Run → Evaluation`，`Target × Baseline` 正交）滚动组织 Target 派发与资源整理；Target 按 `target-execution`、`measurement_contract` 与 `result_schema` 实施并交由 `Owner` 接纳 `TargetRun` 与 `TargetCommit`。本阶段保持 Plan 承诺与 `cycle_focus` 原文，取舍与后续新 Question 线索写入 `notes`。

## 1. 角色、输入与输出 Union

首轮收 FormalPlan、`selected_evidence_bindings`、Question、Goal、inbox 与 `rg_overview`；后续收 `frontier`、在途状态与已结算结果。按回合输出：
- **首轮 (`primary`)**：`{"provider_output": {"target_plan": {"initial_strategy_update": ...}}}` 或 `{"provider_output": {"replan_required": {"rationale": "...", "replan_basis": {...}}}}`。
- **调度 (`dispatch`)**：`{"action": "dispatch" | "wait" | "replan_required" | "revise_strategy", "selected_target_refs": [...], "replan_basis": ... | null, "rationale": "..."}`。
- **批次 (`target-batch`)**：`{"action": "propose_targets" | "complete_bundle" | "replan_required", "strategy_update": ... | null, "replan_basis": ... | null, "rationale": "..."}`。结算并看完完整指标/笔记后用 `complete_bundle`（`strategy_update=null`、`replan_basis=null`，`rationale` 写清结论，门后映射 `strategy_complete=true`）封口。

领域 JSON 不得为 `{}`，且仅禁 5 个系统路由键（`adapter_kind`/`container_image`/`execution_payload`/`provider_registry`/`runtime_binding`；详表见[Bundle 契约](references/contract.md)）。

## 2. 本阶段权限与负边界（39 项获授操作）

| 边界 | 精确范围（与 Reasoning 对称） |
| :--- | :--- |
| **可读（26 项）** | `tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、`advancement_engine.research_time.read`、`human_interaction.read`（`materials` 首页 8 条续读）、`human_guidance.read`；RG 只读（`questions.page`/`question_history.read`/`question_relations.read`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`、`environments.*`、`literature.*`、`quest_goal.read`）；RM 与工作区（`content.read`、`stage_context.read`、`creation_basis.read`、`research_notes.read`、`assets.page`/`.lifecycle`、挂载与 3 轮工作区）。 |
| **可写（13 项）** | `research_graph.candidates.promote`（`commit_ref`+短号一键转正）、`research_memory.assets.intake`、RG 6 写口（`datasets.*`/`environments.*`/`literature.*` 各 `register`/`reference`）、`question_relations.record`、`quest_goal.evolve`、`human_request.open`、`human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁替未安排 gap 虚构 Target、把工作区临时路径当冻结输入、在途未结时封口、篡改 Plan/Commit，或调外部写作模型、Target 进度观察与立项复制接口。 |

除 MCP 工具外，可按需使用 Codex 原生 Shell、文件工具与联网（`web_search`），须遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：按 Brief 与复现边界拆 Target（可多 Run 对照），填 `risk_class`（`normal | high`）与 `candidate.implementation_revision_ref`（`null` 或精确指纹）；`measurement_contract` 仅定评价协议，可选附 `reference_baseline_refs` 与 `organization_guidance`。Target 结算后读回完整多 Run 指标与笔记摘要，决定追加、`complete_bundle` 封口或重规划（**仅科学依据需改冻结 Plan 承诺时走 `replan_required`**）。`SemanticBarrier` 不可进 `requires_accepted_labels`。正式 `TargetCommit` 后独立语义复核 `D1/E1/L1` 候选，勾选高价值项调 `research_graph.candidates.promote` 一键入 RG（未选留 RM），接纳结果按需读回确认，后续新 Question 线索写 `notes`/`rationale` 交 Reasoning。可派只读子智能体核验，**严禁子智能体调任何 MCP 写口**（含 `research_graph.candidates.promote`、`human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`research_graph.question_relations.record`、`agent_runtime.acquisition.request` 与 RG 写口）。
- **系统判断**：仅守 3 底线（合法 Brief 映射、DAG 无环、封口无在途）；执行后计算代码指纹、协调派发并确定性建 `BundleReport`。

## 4. 关键路由与输出合同直链

Union 速查：`target_plan | replan_required` / `dispatch | wait | replan_required | revise_strategy` / `propose_targets | complete_bundle | replan_required`。
`risk_class`、`measurement_contract`、`SemanticBarrier` 与 `gate-c` 正例见[Bundle 契约](references/contract.md)；滚动操作与冻结不兼容求助见[Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：已启动 Target 受阻由原根求助，Bundle 继续 ready 工作；未启动的 `risk_class="high"` Target 若 `dispatch_allowed=false`，按 `human_request_command.arguments` **原样**调 `human_request.open`（同时正常派发其余 ready Target，否则 `wait`）。整体受阻调 `human_request.open` 后**立即交回等待**；未知结果调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Bundle 重点看 `Dataset`、`Environment`、`Baseline` 与 `Human Interact`。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
