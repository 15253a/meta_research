# 研究导航：六个研究视角

查找已有积累、追溯依据或选择可复用资产时使用本文；已有准确正文、路径或读取入口时直接使用。

## 六个并列入口与维护边界

RG 通过 **Question、Baseline、Literature、Environment、Dataset、Human Interact** 六个并列入口组织当前 Quest 研究积累（近三轮工作区另有宿主列出的原生文件入口，不以材料年代强分路径）。六入口天然分为「系统自动维护的 3 条主干事实账本」与「上游 Agent 策展登记的 3 个科研资源柜」：

| RG 六入口 | 主体维护者 | Agent 写口 | 判断主体边界（系统判断 vs Agent 判断） |
| :--- | :--- | :--- | :--- |
| **Question**（问题树与历程） | **系统自动维护** | 仅 1 口：`question_relations.record` | 建题/变更由 **系统**落账；跨分支横向语义连边由 **上游 Agent** 按需记录。 |
| **Baseline**（方法与实验事实） | **系统自动维护** | **0 个**（纯只读） | Target 交卷由 **Finalizer + RG（系统）** 自动建 `TargetCommit/Run/Evaluation/Baseline`。 |
| **Datasets**（数据集柜） | **上游 Agent 策展** | 4 写口（`register/register_version/reference/derive`） | 查重、版本演进与用途归 **上游 4 阶段**；Target 仅交 `dataset_candidates`。 |
| **Environments**（环境柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | 复现价值与绑定归 **上游 4 阶段**；Target 仅交 `environment_candidates`。 |
| **Literature**（文献柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | 查重、来源与阅读结论归 **上游 4 阶段**；Target 仅交 `literature_candidates`。 |
| **Human Interact**（协作与材料） | **系统自动维护** | 仅 3 协作口（`human_request.open`、`human_guidance.read/feedback`） | 上传/挂载、指导、答复与交付卡由 **系统**自动落账并全 Quest 只读（除非用户设不可见）。 |

### 首轮 `rg_overview` 三态语义

首轮 `rg_overview` 是严格时间中立、上限 `2560 B` 的 **7 块**结构地图（`question_tree`、`baselines`、`datasets`、`environments`、`literature`、`human_requests`、`materials`），按以下三态解读：
- **`status="ready"` 且 `budget.trimmed=false`**：完整给出 7 块计数、代表指针（含 `materials` 计数；`human_requests` 仅统计请求与回复，不含正式 `guidance`）与 `next_reader`。
- **`status="ready"` 且 `budget.trimmed=true`**：系统两步裁剪保底——先缩短/清空资源柜与 `materials` 指针，若仍超限则仅留 `question_tree` 根+当前题与 `status="open"` 的 `human_requests`；**所有 7 块 `count` 与 `next_reader` 始终保留**，指针为空不代表没有积累，须沿 `next_reader` + `query` 分页检索。
- **`status="unavailable"`**：附带 `reason` 显式报错，**绝不假装空 Quest**，直接沿首包获授的六入口分页读库。

## Question：理解问题与研究历程

从 `research_graph.questions.page` 与 `research_graph.question_history.read` 进入，了解问题脉络、Cycle 阶段产物、失败、负结果与未决事项（含暂放题）；需要时经 `question_relations.read` 查看跨问题关系。建题与后继见[Cycle 工作](cycle-work.md#新问题与后继-cycle)。

## Baseline：复用方法、实施与评价

Target 承担有目的、有实际执行与反馈的科研工作，全部形态统一沿以下通用层级组织：

| 对象 | 研究含义 |
| :--- | :--- |
| Baseline | 方法的目的、输入输出关系与适用边界。 |
| Variant | 采用的具体方案、配方或做法。 |
| VariantRun | 一次真实执行及实际输入、实现快照、输出产物与反馈。 |
| Evaluation | 对方案及精确 ProtocolVersion 所定义的评价。 |
| EvaluationAttempt | 针对指定执行或产物开展的实际评价（支持无指标定性评价）。 |
| MetricResult | 评价实际得到的数值指标（纯定性评价可无数值指标）。 |

通过 `research_graph.baselines.page` / `.read` 按 `relation` 展开 `variants`、`runs`、`evaluations`、`attempts`、`metrics`、`artifacts`；使用 `research_graph.formal_results.read`（返回经核验的 `target_commit_refs[]` 列表，支持多 Target 复用同 Run 或同 Attempt）与 `target_formal_results.read` 读取详情与 `implementation_artifacts`（代码 ZIP 按 `research_memory.content.read` 字节读完后在可写工作区解包）。Run 可以没有评价（Run-only）或仅含定性 `summary`/`verdict`。正式交接见[正式工作交接](../target-execution/references/formal-work.md)。

## Literature：理解外部研究及已有阅读

通过 `research_graph.literature.page` / `.read` 发现 DeepFetch `LiteratureSnapshot` 与普通登记文献，核对原文入口、阅读判断、主张、反证与适用范围；关键主张回到原文核实。登记与用途关联见[资源整理与正式登记](materials-and-custody.md#资源整理与正式登记)。

## Environment：理解可用研究资源

通过 `research_graph.environments.page` / `.read` 发现环境、设备设施、持久目录与服务；上游 4 阶段通过 `research_graph.environments.register` 登记，或已知另一 Quest 的精确 `environment_ref` 时显式调用 `research_graph.environments.reference` 引用到当前 Question（由 Owner 核验数字绑定在目标 Quest 的接纳后才可读，不据此遍历其他 Quest）。现成持久目录、安装或现有设备可直接按真实来源登记；有数字材料时传 `selections: [{asset_binding, path}]`（`path=null` 表整个资产；勿直接顶层传 `asset_binding`），无数字材料可为空。登记不代表当前机器或权限可用，使用前须实际核实。

## Dataset：理解数据身份、版本与派生

通过 `research_graph.datasets.page` / `.read` 检索语义身份、精确 `DatasetVersion` 与派生血缘。上游 4 阶段用 `datasets.register`、`register_version`（统一传 `selections: [{asset_binding, path}]`，`path=null` 表整个资产，勿直传 `asset_binding`）、`reference`、`derive` 维护；登记不复制原文件，正式消费仍须通过执行输入绑定。

## Human Interact：理解人类协作及其研究影响

通过统一入口 `human_interaction.read`（含 `entry_kind`：`requests`、`responses`、`guidance`、`treatments`、`materials`）发现并精读协作历史（纯只读，不产生已读/处理回执，不解除等待）：
1. `entry_kind="requests"`（支持 `status="open"|"closed"` 与 `query`）列出请求；`responses_reader` 或 `entry_kind="responses"` 分页读取完整回复——仅精确 `entry_kind="responses"` 精读返回 `upload_readers`（交给 `research_memory.content.read` 读附件）。
2. `entry_kind="guidance"` 列出指导；带 `constraint_ref` + `version_ref` 读完整原文、力度、范围、`treatment_count`、`treatment_state`、`treatments_reader` 及附带 `work_materials`（指导附件走 `entry_kind="materials"`，不返回 `upload_readers`）。
3. `entry_kind="treatments"` 无论列表或精读均**必填成对的 `constraint_ref` + `version_ref`**（精读单条另传 `treatment_ref`），读取各根反馈详情（`understanding`、`changes`、`continuing_work`、`reasons`、`disposition`、`goal_impact`）。
4. `entry_kind="materials"`（严限当前 Quest，自动过滤 `visible_to_agents=0` 项）列出并读取人类挂载与上传的工作资料；精读文件按 `offset` + `byte_limit`（非 `limit`）以 `bytes` 分页，以 **`eof: true`** 结束。

列表模式统一返回 `cursor`/`next_cursor`（无 `offset_unit`）；精确单条记录（`requests`/`responses`/`guidance`/`treatments`）使用 `offset` + **`byte_limit`**（非 `limit`），按 `offset_unit="utf8_bytes"` 分页，以 `next_offset=null` 结束。当前求助发起与指导处理见[人类协作](human-guidance.md)。

## 当前获授工具与准确入口

首包给出用途概览与常用摘要；需要寻找操作时调 `tools.catalog.page`（按 `purpose`/`topic`/`query` 或 `view="operations"|"all_contracts"`，支持 `detail=true` 内联精简 schema/returns 与 `include_reconcile=true`；无 `owning_module` 参数）。其中 4 个 reader 驱动精确读口（`research_graph.literature.read`、`research_graph.formal_results.read`、`research_graph.target_formal_results.read`、`research_memory.assets.lifecycle`）在对应 `.page` 可见时默认隐藏，可由 `.page` 返回的 reader 发现或通过 `view="all_contracts"` / `tools.contracts.read(operation_id)` 查阅。用 `tools.call(operation_id, arguments)` 执行（已知精确 reader 可直调，兼容旧 `operation/args` reader）。外部 MCP 走 `external_tools_catalog` / `external_tools_contract` / `external_tools_call`（故障恢复见[外部 MCP 故障协作与恢复](../external-mcp-recovery.md)）。

分页与检索统一语义：
- RG 列表分页使用 `offset_unit="items"`（`cursor` / `next_cursor` 或 `offset` / `next_offset`），`human_interaction.read` 列表使用 `cursor` / `next_cursor`（无 `offset_unit`）；正文 JSON 使用 `utf8_bytes`（以 `next_offset=null` 结束），资产目录使用 `offset_unit="entries"`（以 `next_offset=null` 结束），资产文件使用 `offset_unit="bytes"`（以 `complete=true` 及 `next_offset=null` 结束）；目录返回 `research_query_changed` 时无条件从首项重开。
- `result_state=page_pending` 表示仍在扫描，`exhausted` 结束；仅首个完整空查询可报告 `no_match` / `no_records`。
- 上游 4 阶段写 RG 资源、`assets.intake`、`quest_goal.evolve`、`human_guidance.feedback` 或 `human_request.open` 效果未知时，一律以原 `effect_id` 调用纯只读 `effects.reconcile(operation_id, effect_id, ...)` 查回执（续接 `human_request.open` 可条件传 `predecessor_request_ref`；`human_guidance.read`/`.feedback` 可条件传 `delivery_ref`）；普通文献登记与 Target 候选整理流程见[材料与保管](materials-and-custody.md#资源整理与正式登记)、[准确读取与错误](materials-and-custody.md#准确读取与错误)与[Plan 的 Owner 操作](../plan_stage/references/owner-operations.md)。
