# Bundle 的 Owner 操作

调用与对账沿当前获授目录、`tools.contracts.read` 与 `effects.reconcile` 执行；科学合同见[Bundle 契约](contract.md)。

## 职责分工

读取或保管材料见[材料与保管](../../references/materials-and-custody.md)；处理人类求助或指导见[人类协作](../../references/human-guidance.md)。AE 管阶段请求、epoch 与 `StageCommit`（并由 Daemon 按已结算 Target 列行确定性组装 `BundleReport`）；RG 管 FormalPlan、Target 依赖、frontier 与领域接纳；RM 管不可变内容与保管；AR 管 TargetRun、Fence 与恢复；Bundle 管候选、范围与跨 Target 编排；Target 根管实际实施与最终交接。

子智能体在明确任务与授权内读取、分析、实施或整理；未接纳 Target 中间产物留在工作区，不提前入库。Target 结算（含 `TargetCommit` 与零 Commit `SemanticBarrier`）后，Bundle 按[资源整理与正式登记](../../references/materials-and-custody.md#资源整理与正式登记)登记可复用的 Dataset、Environment 与 Literature 并读回确认；确需演化整体目标时调用 `research_graph.quest_goal.read` 与 `.evolve`（见[Cycle 工作](../../references/cycle-work.md#正式-quest-目标演化)）。

## 滚动流程与汇总封口

1. 核对当前 `FormalPlan` 绑定与候选；RG 接纳后重读 `frontier`。
2. 仅对就绪且获授权的 Target 发起 `dispatch`；已在途或已完成工作沿宿主交付的 `frontier`、TargetRun 状态与收件回执观察确认，不重复创建。
3. Target 全部结算后若仍需下批提案，按[调度与继续策略](contract.md#调度与继续策略)选择 `revise_strategy`；若科学依据要求修订冻结承诺，按[批次重规划交接](contract.md#批次重规划交接)提交 `replan_required`。
4. 全部 Target 结算后保留最后一次汇总回合：读最后结果、完成资源整理与原生独立子智能体审阅，再以 `action="propose_targets"`、`candidates=[]`、`strategy_complete=true` 与非空汇总 `notes` 封口，由系统构建 `BundleReport` 与 AE 核验收口。

续轮仅传 frontier、在途状态、已结算结果与反馈增量；会话记忆不替代 Owner 当前状态，正式结果仅来自 Owner 接纳链。

## 恢复、反馈与冻结不兼容求助

| 返回语义 | 动作 |
| :--- | :--- |
| `accepted` / `already_accepted` | 保存精确引用并重读 frontier/覆盖。 |
| `rejected` | 读具体字段与原因修订可修改部分（纯格式错直接重交）。 |
| `stale` | 重验 request、spec 与绑定，不切到 `latest`。 |
| `needs_input` | 若调 `human_request.open` 立即交回等待，正式答复后沿 `effects.reconcile` 读回并继续。 |
| `outcome_unknown` | 若属本根发起且支持对账的 MCP 写调用，沿原 `effect_id` 调 `effects.reconcile` 纯只读对账（Target `dispatch` 等宿主协调状态改由重读 frontier/TargetRun 核实），明确前不重放。 |
| `technical_blocker` / `idempotency_conflict` | 保留现场与冲突，不重复写入或伪造恢复。 |

若核验确认已冻结 `FormalPlan`/`ContextPack` 与系统校验存在不兼容且修订候选无法解决，保留绑定与错误码发起 `human_request.open(request_kind="system_operation_help")`，**不得截断篡改 Plan 或把技术故障伪装成 `replan_required`**。外部 MCP 故障见[故障协作与恢复](../../external-mcp-recovery.md)：仅受影响 Target 由其原根求助，Bundle 继续其余 ready 工作。
