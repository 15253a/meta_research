# 研究导航：六个研究视角

查找已有积累、追溯依据或选择可复用资产时使用本文；已有准确正文、路径或读取入口时直接使用。

## 六个并列入口与维护边界

RG 通过 **Question、Baseline、Literature、Environment、Dataset、Human Interact** 六个并列入口组织当前 Quest 研究积累（近三轮工作区另有宿主列出的原生文件入口，不以材料年代强分路径）。六入口天然分为「系统自动维护的 3 条主干事实账本」与「上游 Agent 策展登记的 3 个科研资源柜」：

| RG 六入口 | 主体维护者 | Agent 写口 | 判断主体边界（系统判断 vs Agent 判断） |
| :--- | :--- | :--- | :--- |
| **Question**（问题树与历程） | **系统自动维护** | **0 个**（纯只读） | 建题/变更由 **系统**落账；跨题影响与转向判断记录在 Reasoning 交接中。 |
| **Baseline**（方法与实验事实） | **系统自动维护** | **0 个**（纯只读） | Target 交卷由 **Finalizer + RG（系统）** 自动建 `TargetCommit/Run/Evaluation/Baseline`。 |
| **Datasets**（数据集柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | **被作用物**：被剥离并固化的静态观测集合。查重、多父同型血缘（`source_dataset_refs`）与用途归 **上游 4 阶段**；Target 仅交 `dataset_candidates`。 |
| **Environments**（环境柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | **作用场**：执行前提、物理/虚拟规律、外部接入渠道或有状态交互载体。复现价值、多父同型血缘（`source_environment_refs`）与绑定归 **上游 4 阶段**；Target 仅交 `environment_candidates`。 |
| **Literature**（文献柜） | **上游 Agent 策展** | 2 写口（`register/reference`） | 查重、来源与阅读结论归 **上游 4 阶段**；Target 仅交 `literature_candidates`。 |
| **Human Interact**（协作与材料） | **系统自动维护** | 仅 3 协作口（`human_request.open`、`human_guidance.read/feedback`） | 上传/挂载、指导、答复与交付卡由 **系统**自动落账并全 Quest 只读（除非用户设不可见）。 |

### 首轮 `rg_overview` 地图语义（`<= 3,072 B` 永不折叠/淘汰）

首轮（及 Bundle 换代新会话）`rg_overview` 是在 64 KiB 预览裁剪完成后挂载的轻量计数地图（固定 `<= 3,072 B`、零磁盘 IO、永不折叠或丢弃），提供 13 项客观计数、简洁 `guide`（`surfaces`/`flow`）、6 入口 1 句 `for` 定位说明（清晰标注 `D1/E1/L1` 未转正候选在 Target 详情查）与获权静态 `next_reader`：
- **`status="ready"`**：完整给出 13 项客观计数与 `next_reader`；按计数直接决定进入哪个 `.page` / `.read` 检索，不需先试探空入口。
- **`status="unavailable"`**：保持同构 13 项计数全 `null` 并附无堆栈 `reason`（如 `overview_build_failed:...`），**绝不假装空 Quest**，直接沿首包获授的六入口分页读库。

### 词法检索口诀（`query` 通用用法）

RG 六入口与 `assets.page` 的 `query` 均为**词法关键词检索（非语义向量）**，仅检索已接纳（`accepted`）记录：
- 建议传 **2–5 个核心词**（支持无空格中英混杂），不要贴整段自然语言问题；超 32 词自动温和取前 32 词。
- 精确短语、DOI、版本号或复合标识符加双引号 `"..."`（如 `"10.1145/3580305"`、`"temp-scale-adamw"`）。
- **正例**：`query="ResNet50 跨域漂移 ECE"`、`query='"peak amplitude" ecg-7'`；**反例**：`query="帮我找一下上一轮关于提升模型泛化能力且可能和校准有关的全部实验笔记与相关结论"`（词多且含意图描述词，容易漏召回）。

## Question：理解问题与研究历程

从 `research_graph.questions.page` 与 `research_graph.question_history.read` 进入，了解问题脉络、Cycle 阶段产物、失败、负结果与未决事项（含暂放题）。
- `questions.page` 每张题卡带 `summary_source: "reasoning" | "objective"`（无已接纳 Reasoning 结论时仅呈现客观态，不冒充科学结论）；带 `query` 检索 7 层并在超 3 条命中时附 `more_hits_reader` 指向 `question_history.read(section="hits")`。
- `question_history.read` 为 `oneOf` 入口：① 传 `question_ref`（不传 `cycle_ref`）按 `section: "cycles"`（默认，含 `current_stage`、无 Reasoning 时 `reasoning_reader: null`）| `"targets"`（跨轮横比全部 Target，支持 `status` 过滤）| `"hits"`（必传 `query`）分页；② 传 `cycle_ref`（不传 `section`/`query`/`status`）读该轮完整 L3 `stages[]` 与同轮稳定排序 `targets`。建题与后继见[Cycle 工作](cycle-work.md#新问题与后继-cycle)。

## Baseline：复用方法、实施与评价

**通用 `Baseline` 与 `Target × Baseline` 正交**：MR 中的 `Baseline` **不是**狭窄的算法跑分基线——每次完成的工作（数据清洗、文献调研、环境/仿真器搭建、理论推导、外部方法或自己的前序工作）都是下一次工作的 `Baseline` 演进锚点。`Target` 是派单与工位执行管理轴（带工位、预算、依赖与交卷），`Baseline` 是跨 Target、跨 Cycle 的演进对照轴，二者正交并在 `Run / Evaluation` 处多对多交汇。全部科研形态统一沿以下通用层级组织：

| 对象 | 研究含义 |
| :--- | :--- |
| Baseline | 通用工作演进基准：方法或过程的目的、输入输出关系与适用边界（不限算法训练）。 |
| Variant | 采用的具体方案、配方或做法。 |
| VariantRun | 一次真实执行及实际输入、实现快照、输出产物与反馈。 |
| Evaluation | 对方案及精确 ProtocolVersion 所定义的评价。 |
| EvaluationAttempt | 针对指定执行或产物开展的实际评价（支持无指标定性评价）。 |
| MetricResult | 评价实际得到的数值指标（纯定性评价可无数值指标）。 |

通过 `research_graph.baselines.page`（支持精确 `key` 与 `query` 跨分支检索，返 Top 3 `matched_hits` + `matched_hit_count` + `matched_sections`）与 `research_graph.baselines.read` 按单轴 `section` 展开 `variants`、`runs`（含 Run-only 与精确 `target_ref`）、`evaluations`、`attempts`（区分 `failed → metrics: null` 与无指标 `executed → metrics: {}`，超 12 键标 `metrics_truncated`/`metrics_total`）、`metrics`（最多 64 键保尾零，完整字典沿 `reader` 读 `formal_results.read`）、`artifacts`（不传子过滤含 `target_commit` 级综合分析，传 Run/Eval 子过滤仅返该粒度直接产物）。使用 `research_graph.formal_results.read`（返回经核验的 `target_commit_refs[]` 与完整无截断指标）与 `target_formal_results.read` 读取详情与 `implementation_artifacts`。Run 可以没有评价（Run-only）或仅含定性 `summary`/`verdict`。正式交接见[正式工作交接](../target-execution/references/formal-work.md)。

## Literature：理解外部研究及已有阅读

通过 `research_graph.literature.page`（`entry_kind="papers"` 按单调序 `obtained > abstract_only > missing` 聚合 `fulltext_status`、`question_count`、`judgment_count`，有 `paper_id` 始终稳用 `paper_id` 定位；`entry_kind="snapshots"` 查 DeepFetch `LiteratureSnapshot`）与 `research_graph.literature.read(paper_id, section="judgments"|"selections"|"notes")` 按三抽屉核对一手结构化阅读判断、全文选区与阅读笔记；关键主张回到原文核实。登记与用途关联见[资源整理与正式登记](materials-and-custody.md#资源整理与正式登记)。

## Environment：作用场（执行条件与交互介质）

通过 `research_graph.environments.page`（极简拓扑 3 计数 `{source_count, derived_count, reference_count}` + `source`，主 `reader` 永指 `.read`）与 `research_graph.environments.read(environment_ref, section="selections"|"references"|"derived")`（默认 `selections`；头部带 `source_count`、可见 `sources[]` 与 `counts: {selections, references, derived}`）发现单层不可变 Environment 快照。上游 4 阶段通过 `research_graph.environments.register` 登记（`source` 必填；`selections` 可选 `0..256`，仅传 `{version_ref, path?}`，`path=null` 或省略表整个资产，系统门后自动恢复 RM 权威绑定，零 64 位哈希；纯同类型多父血缘传 `source_environment_refs: [environment_*]` 与可选 `processing`），或已知另一 Quest 的精确 `environment_ref` 时显式调用 `research_graph.environments.reference` 引用到当前 Question（由 Owner 核验数字绑定在目标 Quest 的接纳后才可读，不据此遍历其他 Quest）。登记不代表当前机器或权限可用，使用前须实际核实。

## Dataset：被作用物（静态观测快照）

通过 `research_graph.datasets.page`（极简拓扑 3 计数 `{source_count, derived_count, reference_count}`，主 `reader` 永指 `.read`）与 `research_graph.datasets.read(dataset_ref, section="selections"|"references"|"derived")`（默认 `selections`；头部带 `source_count`、可见 `sources[]` 与 `counts: {selections, references, derived}`）检索单层不可变 Dataset 快照与血缘。上游 4 阶段用对称 2 写口 `datasets.register`（`selections` 必填 `1..256`，仅传 `{version_ref, path?}`，`path=null` 或省略表整个资产，系统门后自动恢复 RM 权威绑定，零 64 位哈希；`source` 可选；纯同类型多父血缘传 `source_dataset_refs: [dataset_*]` 与可选 `processing`）与 `datasets.reference` 维护；登记不复制原文件，正式消费仍须通过执行输入绑定。跨类型生产关系由 Target `input_refs`、`TargetCommit`、`*.reference` 与 `source`/`processing` 表达。

## Human Interact：理解人类协作及其研究影响

通过统一入口 `human_interaction.read`（含 `entry_kind`：`requests`、`responses`、`guidance`、`treatments`、`materials`）发现并精读协作历史（纯只读，不产生已读/处理回执，不解除等待）：
1. `entry_kind="requests"`（支持 `status="open"|"closed"` 与 `query`）列出请求；`responses_reader` 或 `entry_kind="responses"` 分页读取完整回复——仅精确 `entry_kind="responses"` 精读返回 `upload_readers`（交给 `research_memory.content.read` 读附件）。
2. `entry_kind="guidance"` 列出指导；带 `constraint_ref` + `revision` 读完整原文、力度、范围、`treatment_count`、`treatment_state`、`treatments_reader` 及附带 `work_materials`（指导附件走 `entry_kind="materials"`，不返回 `upload_readers`）。
3. `entry_kind="treatments"` 列表与精读均传成对的 `constraint_ref` + `revision`（列表支持 `query` 与 `offset + limit`；精读单条传 `treatment_ref` 并在唯一不可变时可省 `revision`），读取各根反馈详情（`understanding`、`changes`、`continuing_work`、`reasons`、`disposition`、`goal_impact`）。
4. `entry_kind="materials"`（严限当前 Quest，自动过滤 `visible_to_agents=0` 项）用 `offset` + `limit` 列出，对外返回 `M1/M2` 等短号；传入 `reference_ref` 后系统按目标真实类型自动路由——目录按 `{items, total, offset, limit, next_offset}` 分页，文件按 UTF-8 字节 `offset` + `limit`（默认 `16384`、上限 `65536`）分页。

列表模式统一使用 `offset + limit`（默认 `0 / 20`、上限 `25`），返回 `PageEnvelope` `{items, total, offset, limit, next_offset}`（`next_offset == null` 判到底，`total == 0` 为无匹配；可选 `qrev_` `query_revision` 不绑 `limit`）；精确记录与文件读口统一使用 `offset + limit`（默认 `16384`、上限 `65536`）。当前求助发起与指导处理见[人类协作](human-guidance.md)。

## 当前获授工具与准确入口

首包给出用途概览与常用摘要；需要寻找操作时调 `tools.catalog.page`（按 `purpose`/`topic`/`query` 或 `view="operations"|"all_contracts"`，支持 `detail=true` 内联精简 schema/returns 与 `include_reconcile=true`；无 `owning_module` 参数）。空白/纯空格 `query` 保持在可分页的 `overview`；有效非空 `query` 覆盖当前已授权全集（含 reader 驱动精确读口）；`include_reconcile=true` 仅控制对账操作，不会错位暴露内部或隐藏读口。全系统返回的所有主/副/历史/目录子项/进度 `raw_reader`（含 HTTP 资料库与形式结果接口）**100% 统一为 `{"operation_id": "...", "arguments": {...}}`**，可直接原样传给 `tools.call(operation_id, arguments)`。外部 MCP 走 `external_tools_catalog` / `external_tools_contract` / `external_tools_call`（故障恢复见[外部 MCP 故障协作与恢复](../external-mcp-recovery.md)）。

分页与读页统一语义：
- 列表与目录发现（含 RG、Human Interact、`assets.page`、`tools.catalog.page`）：统一返回 `PageEnvelope` `{items, total, offset, limit, next_offset}`（默认 `0 / 20`、上限 `25`；`next_offset == null` 判到底，`total == 0` 为无匹配），卡片带 `{ref, label, kind, summary, reader}` 5 键通用摘要头；可选 `qrev_<12位Base36>` `query_revision` 不绑 `offset`/`limit`，若报 `version_stale` 说明数据已更新，省略 `query_revision` 从 `offset=0` 重查。全部 8 个 RG 详情读口（`quest_goal.read`、`question_history.read`、`baselines.read`、`target_formal_results.read`、`formal_results.read`、`datasets.read`、`environments.read`、`literature.read`）在目标不存在或不在当前授权 Quest 范围时统一返回 `{"status": "not_found", "result": null}`（无权 `source_quest_ref` 诚实返回 `access.denied`）。
- 正文 JSON 与文本文件（含 `research_memory.content.read`、`stage_context.read`、`research_notes.read`、`creation_basis.read`、`human_interaction.read`）：统一使用 `offset` + `limit`（默认 `16384`、上限 `65536`），严守 UTF-8 字符边界（截断或偏移落半字符退参），固定返回 8 键 `BytePageEnvelope` `{source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}`（空文件与末页统一 `complete=true` 且 `next_offset=null`，无宿主机路径置 `null`）。
- 二进制文件与附件：固定返回 `{source_ref, entry_path, text: null, next_offset: null, complete: true, media_type, total_bytes, access_path, hint}`，**不返回 base64**；`hint` 固定原文为只读原位读取提示；上传二进制按授权范围懒物化原子发布，可通过同权 `/api/v1/research-content/download` 下载。
- 目录与受管资产直读（`research_memory.content.read`）：目录按单层直接子项返回（子目录在前带递归 `size`、文件在后，`limit > 25` 钳制回显 `25`，复用 `entry_path` 逐层钻入）；受管子树在 `<= 256 MiB` 且 `<= 20,000` 文件时返回只读 `access_path` 供本地直搜，若 `access_path` 为 `null` 且带 `access_path_omitted_reason="subtree_exceeds_limit"`，收窄 `entry_path`（如 `"src"`）即可拿子树路径；**3 轮工作区 GC 回收临时目录后，已保留或转正的受管快照仍完整保存在 RM 中，可随时调 `content.read(entry_path=...)` 获取只读 `access_path`**；单二进制文件免受 256 MiB 目录上限直接返只读路径，未物化受管纯文本单文件 `access_path: null`，`linked_local` 资产附 `custody="linked_local"` 原位直透宿主路径且零缓存。
- 精确版本与已知身份省略：`research_memory.content.read` 对唯一不可变源（AssetVersion、冻结 LiteratureSnapshot、Question、已接纳 ScientificOutcome、treatment、人类答复/上传、creation_basis）允许省略 `version_ref`（Question 自动绑定最新已接纳正文版本）；多资产/多版本源须由 `ReaderRef` 钉准，绝不猜最新。`stage_context.read` / `research_notes.read` 可省通道已知的 `context_pack_ref`，`agent_runtime.target_run.progress` 可省 `target_ref`（且剥离内部 `handle`，保留可用 `raw_reader`），`creation_basis.read` 无需手抄任何 64 位哈希参数。
- 精确读口收敛：`target_formal_results.read` 返回完整卡 `items[]` 与独立分页产物 `artifacts[]`；`formal_results.read` 统一经 `items[]` 展示不再在顶层重复 `primary`；`assets.lifecycle` 仅在顶层保留一份 `changes[]` 并在 `versions[]` 每项附 `reader`。
- 上游 4 阶段写 RG 资源、`assets.intake`、`quest_goal.evolve`、`human_guidance.feedback` 或 `human_request.open` 效果未知时，一律以原 `effect_id` 调用纯只读 `effects.reconcile(operation_id, effect_id, ...)` 查回执（续接 `human_request.open` 可条件传 `predecessor_request_ref`；`human_guidance.read`/`.feedback` 可条件传 `delivery_ref`）；普通文献登记与 Target 候选整理流程见[材料与保管](materials-and-custody.md#资源整理与正式登记)、[准确读取与错误](materials-and-custody.md#准确读取与错误)与[Plan 的 Owner 操作](../plan_stage/references/owner-operations.md)。
