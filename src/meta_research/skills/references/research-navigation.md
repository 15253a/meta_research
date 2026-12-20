# 研究导航：六个研究视角

查找已有积累、追溯依据或选择可复用资产时使用本文；已有准确正文、路径或读取入口时直接使用。

## 六个并列入口与维护边界

RG 通过 **Question、Baseline、Literature、Environment、Dataset、Human Interact** 六个并列入口组织当前 Quest 研究积累（近三轮工作区另有宿主列出的原生文件入口，不以材料年代强分路径）。六入口天然分为「系统自动维护的 3 条主干事实账本」与「上游 Agent 策展登记的 3 个科研资源柜」：

| RG 六入口 | 主体维护者 | Agent 写口 | 判断主体边界（系统判断 vs Agent 判断） |
| :--- | :--- | :--- | :--- |
| **Question**（问题树与历程） | **系统自动维护** | 仅 1 口：`question_relations.record` | 建题/变更由 **系统**落账；跨分支横向语义连边由 **上游 Agent** 按需记录。 |
| **Baseline**（方法与实验事实） | **系统自动维护** | **0 个**（纯只读） | Target 交卷由 **Finalizer + RG（系统）** 自动建 `TargetCommit/Run/Evaluation/Baseline`。 |
| **Datasets**（数据集柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | **被作用物**：被剥离并固化的静态观测集合。查重、多父同型血缘（`source_dataset_refs`）与用途归 **上游 4 阶段**；Target 仅交 `dataset_candidates`。 |
| **Environments**（环境柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | **作用场**：执行前提、物理/虚拟规律、外部接入渠道或有状态交互载体。复现价值、多父同型血缘（`source_environment_refs`）与绑定归 **上游 4 阶段**；Target 仅交 `environment_candidates`。 |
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

## Environment：作用场（执行条件与交互介质）

通过 `research_graph.environments.page` / `.read` 发现单层不可变 Environment 快照（设备设施、持久目录、仿真器与服务；卡片主 `reader` 永指 `.read`）。上游 4 阶段通过 `research_graph.environments.register` 登记（`source` 必填；`selections` 可选 `0..256`，仅传 `{version_ref, path?}`，`path=null` 或省略表整个资产，系统门后自动恢复 RM 权威绑定，零 64 位哈希；纯同类型多父血缘传 `source_environment_refs: [environment_*]` 与可选 `processing`），或已知另一 Quest 的精确 `environment_ref` 时显式调用 `research_graph.environments.reference` 引用到当前 Question（由 Owner 核验数字绑定在目标 Quest 的接纳后才可读，不据此遍历其他 Quest）。登记不代表当前机器或权限可用，使用前须实际核实。

## Dataset：被作用物（静态观测快照）

通过 `research_graph.datasets.page` / `.read` 检索单层不可变 Dataset 快照与血缘（卡片主 `reader` 永指 `.read`）。上游 4 阶段用对称 2 写口 `datasets.register`（`selections` 必填 `1..256`，仅传 `{version_ref, path?}`，`path=null` 或省略表整个资产，系统门后自动恢复 RM 权威绑定，零 64 位哈希；`source` 可选；纯同类型多父血缘传 `source_dataset_refs: [dataset_*]` 与可选 `processing`）与 `datasets.reference` 维护；登记不复制原文件，正式消费仍须通过执行输入绑定。跨类型生产关系由 Target `input_refs`、`TargetCommit`、`*.reference` 与 `source`/`processing` 表达。

## Human Interact：理解人类协作及其研究影响

通过统一入口 `human_interaction.read`（含 `entry_kind`：`requests`、`responses`、`guidance`、`treatments`、`materials`）发现并精读协作历史（纯只读，不产生已读/处理回执，不解除等待）：
1. `entry_kind="requests"`（支持 `status="open"|"closed"` 与 `query`）列出请求；`responses_reader` 或 `entry_kind="responses"` 分页读取完整回复——仅精确 `entry_kind="responses"` 精读返回 `upload_readers`（交给 `research_memory.content.read` 读附件）。
2. `entry_kind="guidance"` 列出指导；带 `constraint_ref` + `version_ref` 读完整原文、力度、范围、`treatment_count`、`treatment_state`、`treatments_reader` 及附带 `work_materials`（指导附件走 `entry_kind="materials"`，不返回 `upload_readers`）。
3. `entry_kind="treatments"` 列表与精读均传成对的 `constraint_ref` + `version_ref`（列表支持 `query` 与 `offset + limit`；精读单条传 `treatment_ref` 并在唯一不可变时可省 `version_ref`），读取各根反馈详情（`understanding`、`changes`、`continuing_work`、`reasons`、`disposition`、`goal_impact`）。
4. `entry_kind="materials"`（严限当前 Quest，自动过滤 `visible_to_agents=0` 项）用 `offset` + `limit` 列出，对外返回 `M1/M2` 等短号；传入 `reference_ref` 后系统按目标真实类型自动路由——目录按 `{items, total, offset, limit, next_offset}` 分页，文件按 UTF-8 字节 `offset` + `limit`（默认 `16384`、上限 `65536`）分页。

列表模式统一使用 `offset + limit`（默认 `0 / 20`、上限 `25`），返回 `PageEnvelope` `{items, total, offset, limit, next_offset}`（`next_offset == null` 判到底，`total == 0` 为无匹配；可选 `qrev_` `query_revision` 不绑 `limit`）；精确记录与文件读口统一使用 `offset + limit`（默认 `16384`、上限 `65536`）。当前求助发起与指导处理见[人类协作](human-guidance.md)。

## 当前获授工具与准确入口

首包给出用途概览与常用摘要；需要寻找操作时调 `tools.catalog.page`（按 `purpose`/`topic`/`query` 或 `view="operations"|"all_contracts"`，支持 `detail=true` 内联精简 schema/returns 与 `include_reconcile=true`；无 `owning_module` 参数）。空白/纯空格 `query` 保持在可分页的 `overview`；有效非空 `query` 覆盖当前已授权全集（含 reader 驱动精确读口）；`include_reconcile=true` 仅控制对账操作，不会错位暴露内部或隐藏读口。全系统返回的所有主/副/历史/目录子项/进度 `raw_reader`（含 HTTP 资料库与形式结果接口）**100% 统一为 `{"operation_id": "...", "arguments": {...}}`**，可直接原样传给 `tools.call(operation_id, arguments)`。外部 MCP 走 `external_tools_catalog` / `external_tools_contract` / `external_tools_call`（故障恢复见[外部 MCP 故障协作与恢复](../external-mcp-recovery.md)）。

分页与读页统一语义：
- 列表与目录发现（含 RG、Human Interact、`assets.page`、`tools.catalog.page`）：统一返回 `PageEnvelope` `{items, total, offset, limit, next_offset}`（默认 `0 / 20`、上限 `25`；`next_offset == null` 判到底，`total == 0` 为无匹配），卡片带 `{ref, label, kind, summary, reader}` 5 键通用摘要头；可选 `qrev_<12位Base36>` `query_revision` 不绑 `offset`/`limit`，变更时从 `offset=0` 重开。
- 正文 JSON 与文本文件（含 `research_memory.content.read`、`stage_context.read`、`research_notes.read`、`creation_basis.read`、`human_interaction.read`）：统一使用 `offset` + `limit`（默认 `16384`、上限 `65536`），严守 UTF-8 字符边界（截断或偏移落半字符退参），固定返回 8 键 `BytePageEnvelope` `{source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}`（空文件与末页统一 `complete=true` 且 `next_offset=null`，无宿主机路径置 `null`）。
- 二进制文件与附件：固定返回 `{source_ref, entry_path, text: null, next_offset: null, complete: true, media_type, total_bytes, access_path, hint}`，**不返回 base64**；`hint` 固定原文为只读原位读取提示；上传二进制按授权范围懒物化原子发布，可通过同权 `/api/v1/research-content/download` 下载。
- 精确版本与已知身份省略：`research_memory.content.read` 对唯一不可变源（AssetVersion、冻结 LiteratureSnapshot、Question、已接纳 ScientificOutcome、treatment、人类答复/上传、creation_basis）允许省略 `version_ref`（Question 自动绑定最新已接纳正文版本）；多资产/多版本源须由 `ReaderRef` 钉准，绝不猜最新。`stage_context.read` / `research_notes.read` 可省通道已知的 `context_pack_ref`，`agent_runtime.target_run.progress` 可省 `target_ref`（且剥离内部 `handle`，保留可用 `raw_reader`），`creation_basis.read` 无需手抄 64 位 `expected_basis_hash`。
- 精确读口收敛：`target_formal_results.read` 返回完整卡 `items[]` 与独立分页产物 `artifacts[]`；`formal_results.read` 统一经 `items[]` 展示不再在顶层重复 `primary`；`assets.lifecycle` 仅在顶层保留一份 `changes[]` 并在 `versions[]` 每项附 `reader`。
- 上游 4 阶段写 RG 资源、`assets.intake`、`quest_goal.evolve`、`human_guidance.feedback` 或 `human_request.open` 效果未知时，一律以原 `effect_id` 调用纯只读 `effects.reconcile(operation_id, effect_id, ...)` 查回执（续接 `human_request.open` 可条件传 `predecessor_request_ref`；`human_guidance.read`/`.feedback` 可条件传 `delivery_ref`）；普通文献登记与 Target 候选整理流程见[材料与保管](materials-and-custody.md#资源整理与正式登记)、[准确读取与错误](materials-and-custody.md#准确读取与错误)与[Plan 的 Owner 操作](../plan_stage/references/owner-operations.md)。
