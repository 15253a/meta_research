# 人类协作：求助、指导与实际处理

发起或接续 HumanRequest、处理人的正式指导与材料时使用本文；历史协作追溯见 RG 的[Human Interact](research-navigation.md#human-interact理解人类协作及其研究影响)。

## 主动发起与接续 HumanRequest

需要人的判断、知识、权限、资源或现实行动时及时整合相关需求发起求助；按实际需要选择 `request_kind`：

| 类别 | 适用情形 |
| :--- | :--- |
| `library_reconnect` | 馆藏或机构文献访问需要人登录、连接或重连。 |
| `external_material_api_access` | 需要人获取外部资料、修复互联网/外部 MCP API 或选择替代路线。 |
| `offline_action` | 需要专家建议、现场观察、现实实验操作或其他由人组织的现实行动。 |
| `capability_authorization` | 下一步需要尚未取得的明确权限，写清能力、对象与期限。 |
| `system_operation_help` | Meta Research 自身运行或校验不兼容故障需要人介入，保留错误码与绑定。 |
| `research_time_extension` | **正式阻塞式人类审批**：调整 Quest 规划总时长，在 `condition.time_extension` 中仅传正数 `requested_additional_seconds`（系统门后自动冻结当前预算版本，无需手抄 `budget_revision`）。 |

提交 `human_request.open` 时：
- **通用请求**：顶层必填 `effect_id`、`request_kind`、`obligation`（简短标题）、`acceptance_conditions`（1..32 条非空唯一字符串数组）与 `condition`（必填 `impact`，可选 `background`、`problem`、`requested_delivery` 与 `attempted_work`——每项为 `{"action": "...", "result": "..."}` 对象数组）。仅当 `request_kind="capability_authorization"` 时必填且独占 `required_authorization`（含 `capability`、`destination`、`duration`、`exclusions`），其他 `request_kind` 必须省略该字段；续接已终态请求时才传 `predecessor_request_ref`（仅重复 `system_operation_help` 沿用前驱 `effect_id`）。
- **高风险单工位 Target 授权（仅 Bundle 根）**：仅传精简对象 `{request_kind: "capability_authorization", target_ref, reason?, effect_id?}`（缺省派生 `effect_id='cap-auth:{target_ref}'`，系统门后自动从活跃 frontier 绑定目标规格并跨换代承接已有正授权）。缺失必填组合时 handler 会给出人话提示。

**立即交回死锁红线**：**发起 `human_request.open` 前先做完所有可独立推进的工作；调用 `human_request.open` 成功挂起后必须立即结束本回合交回系统等待，严禁自行轮询。** 挂起通道仅放行协议帧、工具发现与纯只读 `effects.reconcile`（误调其他工具会被拒绝但不会吊销通道）。单 Target 受阻只挂起该 Target，其他独立 Target 继续运行。

恢复或结果未知时，沿原 `effect_id` 调用纯只读 `effects.reconcile(operation_id="human_request.open", effect_id=...)`（若属续接请求则一并传入 `predecessor_request_ref`）核对回执与 `resolution`，再按 `resolution.response_ref` 调用 `human_interaction.read(entry_kind="responses", ...)` 读取完整回复及 `upload_readers` 附件（无 Quest 时同用精确 `request_ref` + `response_ref`）。正式 `disposition` 才解除等待；预算调整回执及等待计费规则见[研究预算与上下文](research-guidance.md)。

## 人类输入、指导与材料合一

人类主动输入、聊天上传/挂载材料与正式指导统一在同一流转中处理，以**用户最终确认提交的正文、确认范围（`semantic_scope`）、力度（1–5）、持续条件及选中材料**为准；未确认前的助手草稿与讨论保留准备性质。

| 确认范围 | 适用工作 | 力度 | 处理尺度 |
| :--- | :--- | :--- | :--- |
| `quest` | 整个 Quest | 1 供参考 | 理解后自主取舍并说明理由。 |
| `question` | 该问题及其后继 Cycle | 2 有所倾向 | 优先考虑，偏离时说明依据。 |
| `cycle` | 仅该轮各阶段（不延伸） | 3 优先考虑 | 默认采用，调整时交代证据与理由。 |
| `target` | 仅该项研究工作 | 4 强烈要求 | 在授权内尽量满足，说明冲突与不可行处。 |
| — | — | 5 按我设定 | 严格遵循原文要求，明确实际差异与未决事项。 |

用户在前端关闭某条工作材料的 `visible_to_agents` 开关后，材料入口层自动将其隐藏（不影响历史已签指导的正文或字节分页位置）。

## 反馈与未决判断

根收到 `applies_to_work=true` 且 `needs_treatment=true` 的指导时，结合已交付原文（需补读则用 `human_guidance.read` 按 `utf8_bytes` 读完；返回严格区分 `complete`（本页到达正文末尾）与 `full_read`（累计阅读区间覆盖整份冻结正文，跳读末页时 `complete=true` 但 `full_read=false`），并在每次读取时实时投影当前可见的 `M1/M2` `materials`），调用 `human_guidance.feedback` 提交完整必填键（`delivery_ref`、`effect_id`、`understanding`、`reasons`、`disposition`—枚举 `applied | considered | deferred | goal_alignment_pending`）+ 可选文本（`changes`、`continuing_work`）与 `goal_impact`（成功后返回精简 `{status, delivery_ref, disposition, goal_impact}`）：

| `goal_impact` | 含义与接续动作 |
| :--- | :--- |
| `none` | 整体目标与完成标准保持，说明局部安排与依据。 |
| `requires_evolution` | 整体目标或完成标准需改变，启动正式目标演化（或保留待对齐状态）。 |
| `undetermined` | 目前无法确定，说明尚缺依据与可继续工作；后续解决时须先完整重读同版原文与未决回执再传 `resolves_receipts`。 |

省略 `goal_impact` 时优先看 `disposition`：若 `disposition="goal_alignment_pending"` 则持久化为 `requires_evolution`（确实尚待判断时须显式传 `goal_impact="undetermined"`）；其他 `disposition` 下对已确认 Quest 范围或历史 5 档指导保持 `undetermined`。仅当 `applies_to_work=true` 且 `needs_treatment=false` 时直接继续履行，不重复反馈；撤回指导本身不停止实验或回滚目标。原生子智能体共享根 MCP 通道与令牌（无系统侧写隔离）；委派只读审阅子智能体时须明确限定仅做只读核验、严禁调用 `human_guidance.feedback`、`human_request.open` 或其他 MCP 写口，所有 `human_guidance.feedback` 均由当前根亲自提交。读取或反馈结果未知时，沿原 `effect_id` 调 `effects.reconcile`（对 `human_guidance.read` / `human_guidance.feedback` 可条件传入 `delivery_ref`）。

## 人类材料与研究用途

材料进入视野不代表已阅读、已验证或已接纳；接收根说明实际读过范围与研究影响。上传附件与挂载目录在当前 Quest 持久只读可见（除用户设为不可见），按[材料与保管](materials-and-custody.md)读取与决定是否登记。

## 指导涉及整体目标时

任何一档力度都可能引发整体目标变化，局部严格要求也可只在局部履行。扩大会确认范围须由人重新确认；`quest` 范围持续条件须由同样覆盖整个 Quest 的人类新要求替代。确需演化整体目标时，按[正式 Quest 目标演化](cycle-work.md#正式-quest-目标演化)提出变更并继承有效持续条件。
