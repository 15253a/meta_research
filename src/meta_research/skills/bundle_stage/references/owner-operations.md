# Bundle 的 Owner 操作

调用与对账沿当前获授目录、`tools.contracts.read` 与 `effects.reconcile` 执行；科学合同见[Bundle 契约](contract.md)。

## 职责分工

读取或保管材料见[材料与保管](../../references/materials-and-custody.md)；处理人类求助或指导见[人类协作](../../references/human-guidance.md)。AE 管阶段请求、epoch 与 `StageCommit`（并由 Daemon 按已结算 Target 列行确定性组装 `BundleReport`）；RG 管 FormalPlan、Target 依赖、frontier 与领域接纳；RM 管不可变内容与保管；AR 管 TargetRun、Fence 与恢复；Bundle 管候选、范围与跨 Target 编排；Target 根管实际实施与最终交接。

子智能体在明确任务与授权内读取、分析、实施或整理（审阅子智能体必须仅作只读核验、严禁调任何 MCP 写口）；未接纳 Target 中间产物留在工作区，不提前入库。**仅正式 `TargetCommit` 会产出 RG 资源候选**：Target 接纳 `TargetCommit` 后，Bundle 审阅摘要卡片中的候选短号（`D1..Dn`、`E1..En`、`L1..Ln`），对有复用价值的条目直接调用 `research_graph.candidates.promote(commit_ref=..., candidate_ids=["D1","E1"], effect_id=...)` 零哈希一键幂等入 RG（未选条目静默留 RM 不污染 RG；需要精细自定义时仍可用基础 RG 写口）；零 Commit `SemanticBarrier` 与资源候选互斥（若其留存了通用材料，由 Bundle 另走 `research_memory.assets.intake` 入库，不得走 RG 候选登记）。确需演化整体目标时调用 `research_graph.quest_goal.read` 与 `.evolve`（见[Cycle 工作](../../references/cycle-work.md#正式-quest-目标演化)）。

## 滚动流程与汇总封口

1. 核对当前 `FormalPlan` 绑定与候选；RG 接纳后重读 `frontier`。
2. 仅对 `dispatch_allowed=true` 且就绪的 Target 发起 `dispatch`；已在途或已完成工作沿宿主交付的 `frontier`、TargetRun 状态与收件回执观察确认，不重复创建。若 `frontier` 中存在 `risk_class="high"` 且 `dispatch_allowed=false` 的 Target，Bundle 根须按其 `human_request_command.arguments` **原样**（字段精确 `==` 匹配）调用 `human_request.open` 申请授权，同时正常派发其余 `dispatch_allowed=true` Target；若结果未知则用原 `effect_id` 调 `effects.reconcile`。
3. Target 全部结算后若仍需下批提案，按[调度与继续策略](contract.md#调度与继续策略)选择 `revise_strategy`（注意 `SemanticBarrier` 不可写入 `requires_accepted_labels`，其下游未启动依赖会自动撤回）；若科学依据要求修订冻结承诺，按[批次重规划交接](contract.md#批次重规划交接与封口)提交 `replan_required`。
4. 全部 Target 结算后保留最后一次汇总回合：审阅完整多 Run 指标与 `research-note` 摘要、用 `research_graph.candidates.promote` 完成高价值候选转正，并按复杂度与风险自主决定是否派只读审阅子智能体，再以 `action="complete_bundle"`（`strategy_update=null`、`replan_basis=null`，非空 `rationale` 写清总结，门后映射 `strategy_complete=true`）封口，由系统构建 `BundleReport`（见[批次重规划交接与封口](contract.md#批次重规划交接与封口)）与 AE 核验收口。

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

若核验确认已冻结 `FormalPlan`/`ContextPack` 与系统校验存在不兼容且修订候选无法解决，保留绑定与错误码发起 `human_request.open(request_kind="system_operation_help")`，**不得截断篡改 Plan 或把技术故障伪装成 `replan_required`**。外部 MCP 故障见[故障协作与恢复](../../external-mcp-recovery.md)：已启动且受影响的 Target 由其原根求助，未启动的高风险授权阻塞按第 2 步由 Bundle 根原样发起 `human_request.open`，Bundle 继续其余 ready 工作。
