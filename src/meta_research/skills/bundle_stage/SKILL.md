---
name: bundle-stage
description: 在已接纳 FormalPlan 内组织并滚动启用 Target，开展探索、材料整理、实验或其他研究，用真实接纳结果收口或说明语义修订理由。
---

# Bundle：组织实际研究

在已接纳 FormalPlan 内滚动组织 Target 派发与资源整理；Target 按 `target-execution`、`measurement_contract` 与 `result_schema` 实施并交由 `Owner` 接纳 `TargetRun` 与 `TargetCommit`。本阶段保持 Plan 承诺与 `cycle_focus` 原文，取舍写入 `notes`。

## 1. 角色、输入与输出 Union

首轮收 FormalPlan、`selected_evidence_bindings`、Question、Goal、inbox 与 `rg_overview`；后续收 frontier、在途状态与已结算结果。按回合输出：
- **首轮 (`primary`)**：`{"provider_output": {"target_plan": {"initial_strategy_update": ...}}}` 或 `{"provider_output": {"replan_required": ...}}`。
- **调度 (`dispatch`)**：`{"action": "dispatch" | "wait" | "replan_required" | "revise_strategy", "selected_target_refs": [...], "replan_basis": ... | null, "rationale": "..."}`。
- **批次 (`target-batch`)**：`{"action": "propose_targets" | "replan_required", "strategy_update": ... | null, "replan_basis": ... | null, "rationale": "..."}`。全部 Target 结算后以 `propose_targets` + `candidates=[]` + `strategy_complete=true` 与非空 `notes` 封口；`BundleReport` 由 Daemon 确定性组装。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（与 Idea / Plan / Reasoning 对称） |
| :--- | :--- |
| **可读** | RG 六入口、`research_memory.stage_context.read`（8 切面）、`research_memory.research_notes.read`、`research_memory.creation_basis.read`、`human_interaction.read`、`research_memory.content.read`、`effects.reconcile`、挂载目录与 3 轮窗口工作区。 |
| **可写** | 8 个 RG 资源写口、`research_graph.question_relations.record`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`human_request.open`、`human_guidance.read` / `human_guidance.feedback`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁替未安排 gap 虚构 Target；严禁把工作区临时路径充当 Target 冻结输入（须先经 RM 入库或写入合同）；严禁有在途 Target 时封口；严禁篡改已接纳 Plan/Commit，或调用外部写作模型与立项复制接口。 |

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：围绕 Brief 责任与独立执行/复现边界多对多拆分 Target（支持多 Run 对照），不按单指标或单条 run 切碎；填 `risk_class`（`normal | high`）与 `candidate.implementation_revision_ref`（键必传，值为 `null` 或精确指纹）。Target 结算（含 `TargetCommit` 与零 Commit `SemanticBarrier`）后决定追加、重规划或封口：**工程排障、等人类答复、技术阻塞与真实负结果均如实处理；仅当科学依据要求改变冻结 Plan 承诺时走 `replan_required`**。Target 接纳后策展登记可复用 Dataset/Environment/Literature 并读回确认，推荐 0–1 个新 Question；封口前委派原生独立子智能体核验真实 Target 输出与指标语义（纯格式错直接重交）。
- **系统判断**：仅守 3 底线（合法 Brief 映射、DAG 无环、封口无在途）；执行后计算代码指纹、协调派发并确定性建 `BundleReport`。

## 4. 关键路由与输出合同直链

Union 速查：`target_plan | replan_required` / `dispatch | wait | replan_required | revise_strategy` / `propose_targets | replan_required`。
`risk_class`、`measurement_contract` 与 `gate-c` 正例见[Bundle 契约](references/contract.md)；滚动操作与冻结不兼容求助见[Owner 操作](references/owner-operations.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：单 Target 受阻由该 Target 原根求助，Bundle 继续 ready 工作；仅整体受阻才调 `human_request.open` 并**立即交回等待**；未知结果调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Bundle 重点看 `Dataset`、`Environment`、`Baseline` 与 `Human Interact`。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
