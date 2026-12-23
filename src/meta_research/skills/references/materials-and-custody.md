# 工作材料、正式保管与交接

接收、阅读、加工、保管材料或整理工作区时使用本文。可访问、已阅读、已采用、已保管和已验证分别代表不同事实；目录位置与相邻文件本身不赋予正式证据身份。

## 文档与读取位置

- **挂载与上传材料（唯一外部材料入口）**：创建 Quest、手动建题、主动指导与 HumanRequest 回复中挂载的服务器目录/文件或上传附件，在整个当前 Quest 内按当前授权持久只读可见（同时出现在运行条件的 `Mounted server materials` 与 `human_interaction.read(entry_kind="materials")` 中，即使立项阶段 `selection=[]`），不受 3 轮窗口限制，也受用户在界面设置的 `visible_to_agents` 开关过滤。需要编辑或试跑时，复制到当前可写工作区，绝不改写只读原件。
- **立项隔离窄通道说明**：`research_workspace.materials.discover` / `.read` / `.copy` 仅在立项（Creation）隔离通道内开放；进入常规研究阶段与 Target 后，一律直接通过宿主给出的只读挂载路径以及 `human_interaction.read(entry_kind="materials")`、`upload_readers`（`research_memory.content.read`）按需读取。

挂载或收到材料后由 Agent 自主判断何时理解与使用，无须预先全量扫描或复制整个目录。

## 阅读、工作副本与保管选择

理解逐步形成，先读当前判断所需部分并说明未读范围。RM 提供两种保管方式：

| 方式 | 选择时理解的事实 |
| :--- | :--- |
| `managed` | RM 管理独立副本及精确版本（同样支持 >64 MiB 大文件/目录流式入库），承担相应存储成本。 |
| `linked_local` | RM 保管本地读取位置与精确版本关系（同样支持 >64 MiB 大文件/目录流式入库），原件漂移或失效如实呈现。 |

编辑 `linked_local` 原件会触发漂移；需要改动时在可写工作区另建新文件后再按研究产物或 `assets.intake` 入库。

## 资源整理与正式登记

### 按六个研究入口组织积累

| 入口 | 保留的研究含义与关系 |
| :--- | :--- |
| Question | 当时的问题、实际工作、认识、失败、负结果与未决事项。 |
| Baseline | 方法、方案、真实执行、输入产物及定量/定性评价。 |
| Literature | 文献身份、原文、实际阅读判断、主张、分歧与采用背景。 |
| Environment | 作用场：提供执行前提、物理/虚拟规律、外部接入渠道或有状态交互反馈的载体（含来源、能力、同类型多父血缘 `source_environment_refs` 与用途）。 |
| Dataset | 被作用物：单层不可变观测快照、来源、同类型多父血缘（`source_dataset_refs`）、用途与局限。 |
| Human Interact | 真实请求、回复、已确认指导、挂载材料及处理影响。 |

六入口发现与复用见[研究导航](research-navigation.md)。登记遵循「保留来路、开放用途、沿职责确认、以可接续为尺度」：不同工作共用的相同字节由 RM 去重共享，生产记录保持区分。

### Stage 自产材料、正式阶段正文与独立保管归属

Idea、Plan、Bundle、Reasoning 的论证与判断沿阶段正式输出和 `StageCommit` 交接，无须普遍另行入库。确需独立长期保存的非 Target 文件或挂载材料，仅**上游 4 阶段**可调用 `research_memory.assets.intake`（Target 一律走 `outputs/result.json` 的 6 角色 `retained_artifacts` → Finalizer）：
- 顶层传 `{"effect_id": "...", "intake": {"source_kind": "local_path" | "directory" | "text" | "file", "custody_mode": "managed" | "linked_local", "display_name": "...", ...}}`：工作区文件/目录填 `source_kind="local_path"|"directory"` 与 `source: {kind: "workspace", workspace_ref, path}`，挂载材料填 `source: {kind: "material", reference_ref, path}`；纯 UTF-8 文本可用 `source_kind="text"|"file"` + `custody_mode="managed"` + `text`，入库已终态/非运行中 Target 笔记可用 `source_kind="text"|"file"` + `custody_mode="managed"` + `target_workspace_note: {target_ref, relative_path}`（上游 4 阶段必传 `target_ref`，仅 Target 本阶段可省；禁止传 `target_run_ref`/`workspace_ref` 或 64 位内容哈希参数，系统门后自动解析权威终态工位、算哈希并冻结版本，同键重放直接返回已冻结版本）（二进制文件须走工作区或材料选择器；`material` 入库会在尾部同步幂等挂接 `quest_source_material` 角色）。同一资产演进传 `asset_ref` 与 `change: {kind: "supplement"|"substantive_change"|"correction", predecessor_version_ref, expected_revision, explanation}`（`correction` 另必填 `error`、`scope`、`evidence_version_refs`，以及 `impact` 或 `no_affected_work_explanation`）。
- 结果未知时沿原 `effect_id` 调用纯只读 `effects.reconcile(operation_id="research_memory.assets.intake", effect_id=...)` 查 `rm_asset_intakes` 状态，不重传整包文件。

### Target 过程中积累的资源

Target 沿[正式工作交接](../target-execution/references/formal-work.md)提交产物、6 角色 `retained_artifacts` 及 `dataset_candidates`、`environment_candidates`、`literature_candidates`。正式接纳后由 Bundle（若 Bundle 不再运行则由 Reasoning）读回并按研究价值登记进 RG，同时读回核实；外部文献保留外部出版来源与阅读笔记绑定分离，不把外部论文算作本 Target 原创。

## 交接与工作区收尾

宿主按 Quest 前台序列（跨不同 Question 与重激活统一滑窗计数）保留**最近 3 个不同 Cycle** 的近期工作区窗口；退出三轮窗口后由系统自动安全清理，**只在原位保留 RM 正式以 `linked_local` 保管的资产原件及必要父目录**（语义退役或原件暂时离线均不解除位置保护），其余临时文件整目录删除。退出 3 轮窗口清理后，已入库的受管资产仍可通过 `research_memory.content.read` 查阅（遇到 `access_path_omitted_reason="subtree_exceeds_limit"` 时，传入较窄 `entry_path` 如 `"src"` 即可获得子树只读 `access_path`）。人提供的只读原目录与 Companion/Acquisition/Recorder 持久工作区不受此 3 轮窗口清理影响。Agent 无需遍历或代为清理目录。

## 工作资料的当前处理与后继交接

人类上传附件、挂载目录与回复材料保留原接收工作区与来源归属，统一经 `human_interaction.read(entry_kind="materials")` 与 `upload_readers`（`research_memory.content.read`）在当前 Quest 内持久只读访问；接收根直接在既有阶段交接、`notes` 或 `human_guidance.feedback` 中说明阅读范围、影响与限制，无需额外材料反馈专口。

## 当前工作目录与回复材料

宿主在 `Work directories` 中列出本根可达的工作目录及 `access`（仅在 `read_write` 目录内写入，`read` 目录只读；Target `inputs/` 冻结只读）。普通目录读取直接用原生文件/shell 能力，未列出目录不代表无历史或已读完。同会话续轮按原子基线推送授权变更：`mode: "delta"` 仅含 `added`、`removed`（挂载材料另附 `added_total` 与超 8 项时的合规 `mounted_materials_page`），若上次调用未闭环或失败则发送 `mode: "replace_all"` 覆盖全集；`Mounted server materials` 分页统一使用 `limit=20` 与共享 `query_revision`。

HumanRequest 回复交回后，原根用原 `effect_id` 调 `effects.reconcile(operation_id="human_request.open", effect_id=...)`，再按 `resolution.response_ref` 调 `human_interaction.read(entry_kind="responses", ...)` 读取正式回复；`delivery.reply_file` 与 `uploaded_files` 在对应工作区以原生工具读取，外部目录沿 `delivery.work_materials` 授权引用读取。提交回应不自动登记 RG 资产，是否入库由 Agent 判断。

## 准确读取与错误

- **`research_memory.stage_context.read`（仅上游 4 阶段，纯 `utf8_bytes`）**：必填 `context_pack_ref` 与 `source`，恰好涵盖 **8 个冻结切面**——5 个四阶段共享（`context_pack`、`question`、`literature_records`、`scientific_outcome`、`predecessor_closure`）+ 3 个 Bundle 专有（`bundle_initial_target_plan`、`bundle_target`、`bundle_target_commit`）。
- **`research_memory.research_notes.read`（五阶段与 Companion 通用）**：独立读取阶段或 Target 笔记列表（`source="research_notes"`，以 `index_offset` 翻页；翻动 `index_offset` 时须将字节 `offset` 重置为 `0`）与单版本正文（`source="research_note_body"`，`source_ref`）。**角色差异**：上游四阶段（Idea/Plan/Bundle/Reasoning）可传当前 `context_pack_ref`（通道已知时可省略），可选传 `predecessor_ref` 读取同 Quest 已接纳前驱的冻结笔记；Target 省略 `context_pack_ref` 与 `predecessor_ref`；Companion 省略 `context_pack_ref` / `predecessor_ref`，可按需传 `question_ref` 与 `source_quest_ref` 读取当前或获授权 Quest 的全量或单题研究笔记。`summary_only` 为外层展示标志，不作为参数传入。
- **`research_memory.assets.page` / `content.read`**：文本与 JSON 字节页返回 `text`、`next_offset`、`complete`（到末尾或空时 `complete=true` 且 `next_offset=null`）；二进制文件返回 `text=null`、`complete=true` 与只读 `access_path`；目录页返回 `kind="directory"` 与单层 `items[]`（以 `next_offset=null` 结束）；发现目录页（`assets.page` 等）按 `items` 以 `next_offset=null` 结束。
- **错误与对账**：按 `isError`、`code`、`message` 与 `hint` 判断（`capability_unavailable` 表未注册/未授权/不可用；`content_version_unbound` 表版本不匹配）。**`effects.reconcile` 仅适用于本根实际发起、持有原 `effect_id` 且支持对账的 MCP 写操作（宿主编排的阶段 submission 或 Target dispatch 由宿主 frontier/submission 状态核实）；效果未知时沿原 `effect_id` 调用纯只读 `effects.reconcile(operation_id, effect_id, ...)` 查真实回执（续接 `human_request.open` 可条件传 `predecessor_request_ref`，`human_guidance.read`/`.feedback` 可条件传 `delivery_ref`），无需重传整包 payload。**
