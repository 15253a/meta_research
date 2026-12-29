# 任务上下文与交接

Writing Skill 由普通助手或研究 Agent 在其任务中使用。本文件说明写作所需的信息边界、模型调用与产物归属；普通会话的创建、恢复、工具权限和文件保管沿平台既有职责。

## 调用方提供什么

直接提供完整要求、输出类型和阶段、受众与用途、语言、选定研究范围、模板和输出位置。人类独立 Writing 的 `scientific_context` 按 3 层全量可达组织：
- **L1 全局目录（`questions[]`）**：包含本 Quest 的有效 Goal（含当前修订 `background`）、全部 Question 5 字段与 `lifecycle_status`、各 Cycle 目录（清晰区分 `stages_accepted` 与 `stages_skipped`）及精确 `ReaderRef`；目录超过 96 KiB UTF-8 时自动压缩并提供可直接调用的 `continuation_readers`。
- **L2 统一字节预算装载（`scientific_artifacts[]` 与 `target_outcomes[]`）**：在统一 UTF-8 字节预算内跨题跨轮装载 `idea`（保留 `NoViableCandidate.no_viable`）、`plan`、`bundle`、共享投影器生成的 4+2 态 `TargetOutcomeCard`（保留原始精度指标与尾零）与 `reasoning` 6 字段，优先保住 Reasoning 结论与 Target 原样指标不被旧散文挤出；超大字段完整保留在 `deferred_fields` 对应的精确 `reader` 后。
- **L3 省哈希直读与笔记读取**：`research_memory.content.read` 支持对 `idea_content_*`、`plan_content_*`、`reasoning_content_*` 及阶段提交记录省略 `version_ref` 直读；Companion 与 Writing 可通过 `research_memory.research_notes.read`（支持可选 `question_ref` 与获授跨 Quest `source_quest_ref`）读取研究笔记。

按写作要求从全部获授权研究材料中自主取材，沿研究目录查找相关问题、计划、实验、数据、环境、研究结论、文献、研究笔记和人类输入，再按论点读取原件。用户手选材料以只读短路径副本挂载于 `writing-inputs/`（不含内部哈希或回执），用于指定前稿、模板或重点来源；未手选也照常开展取材，页面和首包只是起点。

人类独立写作以首包 `scientific_context.basis_observed_at` 和所附准确来源为开始时的研究基准。后续查到材料时，优先沿已有历史、版本和接纳时间取得基准时已存在且与本稿相关的版本；当前目录或最新版本仅是发现入口，不证明它属于开始时状态。已有准确来源继续使用原版本。历史版本不可读、时间无法确定或只能取得后来资料时，说明缺项及实际采用范围，先交已有证据支持的稿件；后来资料如作为补充使用，要标明其时间及对结论的影响。始终核验当前读取授权。

长期写作或后续修改沿原基准、准确材料和稿件版本续接；人要求更新资料时，明确采用的新材料及其对稿件的影响。研究任务内写作沿调用者本次任务的材料与采用关系，不额外施加独立助手的开始时间。实时未完成日志如需引用，应保持其观察状态，不当作完成实验。版本读取和保存复用已有工具；开始基准不表示整项研究的所有资料都已冻结。

## 完成责任与操作边界

**人类独立发起：** Writing 界面为每次写作任务建立或复用独立的正式写作会话，与同项目下其他写作会话、研究助手会话及 `/side` 旁支真正并行运行、互不阻塞；多个并行写作会话共用同一项目持久化工作目录，手选输入材料各自挂载在 `writing-inputs/` 下按会话隔离的只读子路径（不含 64 位哈希），外部写作模型绑定与 401/403 原地换 Key 亦按会话严格隔离。助手完成现有证据能支撑的版本，实验建议另列交人，必要科学条件留在正式正文。写作交付到人为止；不等待补实验，不主动提交研究指导、创建实验任务、修改 Cycle focus 或向研究流程派工。

**写作 `/side` 临时只读旁支：** 任意正式写作会话可派生一个并行运行的 `/side` 临时只读旁支，首轮装载父会话精炼摘要、当前成稿路径与研究上下文；`/side` 严格处于只读边界（不修改磁盘成稿与交付目录、不写回主会话历史、不启用 `assistant.content.generate`、不产出指导提案），人类可随时清空即焚、一键将结论回填至主输入框审阅后再发，或通过 `/fork` 将其升格为独立正式写作会话以获得完整写作与落盘权限。

**研究任务内使用：** 研究 Agent 在已有任务中直接调用同一 Skill，按任务需要分工。提纲、初稿、修订或写作发现的问题返回原调用方。是否补实验、怎样安排后续研究，仍由该研究任务的现有职责决定。使用 Skill 本身既不创建人类独立会话，也不改变研究权限。

独立入口和研究任务都可以制作正式文件，也都可以仅完成请求的草稿或局部工作。完成程度取决于本次要求，不取决于调用入口。

## 模型、产物与后续修改

人类独立入口默认由当前内置研究助手写作。人选用自带 API 时，同一助手依据传入的地址、模型、协议和调用说明取得模型内容，再核对、修订和生成文件；任务携带凭据引用，实际凭据由普通会话可用的环境或配置提供。模型调用错误如实返回给人，不悄悄换成另一模型后声称按指定模型完成。

外部内容通过 `assistant.content.generate` 调用（仅面向绑定了外部写作模型的 Companion 会话，以及已配置凭据文件或内容模型环境变量的 Target 开放；未配置或 Companion 处于默认对话/`kind="current"` 时由目录自动隐藏并返回 `writing_model_unconfigured`，上游研究阶段不持有该操作）；按当前用途目录发现操作并取得合同。界面 Writing 的模型选择已绑定普通会话，Companion 调用只传本次需要的 `messages:[{role,content}]`，同根修订沿原选择继续。Target 任务合同没有结构化 `model` 槽位；当 Target 显式获授且已配置时，直接传入非密钥 `config_ref`，或完整 `task_api` `model` 对象（`kind:task_api`、完整 `endpoint`、`model` 名、`protocol`、`api_key_ref` 与可选 `instructions`）。支持 `openai_chat_completions`、`openai_responses`、`anthropic_messages` 三种非流式文本协议（自动跳过 Anthropic `thinking` / `redacted_thinking` 块）；调用说明是非秘密内容要求，不是任意 HTTP 参数、代码或新协议。密钥通过界面独立保存（`writing-*.json`）或受限环境变量（`META_RESEARCH_CONTENT_MODELS` / `META_RESEARCH_CONTENT_CREDENTIALS`）提供，不能读取密钥文件、在原生 shell 重建请求或把密钥放进消息与文件。主文和修订内容均由所选内容模型承担，助手保留核对、排版和文件制作职责。

**安全转发、发前记账与精准报错（零系统自动缩减重试）**：`assistant.content.generate` 失败时直接返回平铺 `ErrorEnvelope` JSON，键固定为 `code`、`owner`、`effect_status`、`path`、`message`（按需附 `expected`，**无 `details` 包装、无 `correction`、`effect_status="unknown"` 时无 `reconcile_reader`**）：
- **`context_overflow`**（`code="provider.failed"`、`owner="agent"`、`effect_status="not_applied"`、`path="messages"`）：输入超出所选模型上下文窗口。系统**绝不做自动精简重装重试**；由当前助手自主精简素材或拆段后重新调用。
- **三协议 `output_truncated`**（`code="output.invalid"`、`owner="agent"`、`effect_status="not_applied"`）：覆盖 Anthropic `stop_reason="max_tokens"`、OpenAI Chat `finish_reason="length"` 与 OpenAI Responses `status="incomplete"` 且 `reason="max_output_tokens"`。系统**绝不把截断残文静默当作成功正文返回**；由当前助手自主缩小单段输出范围或分节续写。
- **普通请求拒绝（HTTP 400 / 422 `request_rejected`）**：`code="input.invalid"`、`owner="agent"`、`effect_status="not_applied"`、`path="messages"`，检查消息格式与模型协议支持后修正再调。
- **凭据或权限拒绝（HTTP 401 `authentication_failed` / 403 `authorization_denied`）**：`code="provider.failed"`、`effect_status="not_applied"`（审计归属运维/人类修正凭据或权限，界面的“保存密钥”可更新原引用后继续同根任务，切勿擅自更换模型）。
- **限流/配额（HTTP 429 `rate_limited`）**：`code="resource.exhausted"`、`owner="system"`、`effect_status="not_applied"`，查额度或等待条件，保留原稿与模型选择。
- **结果未知与防重复计费（超时 / HTTP 408·504 / `IncompleteRead` / chunked EOF 半截 JSON）**：`code="provider.failed"`、`owner="system"`、`effect_status="unknown"`。发前记账台账跨重试、Target 换代与进程重启阻止相同请求的盲重发并在 `message` 给出未决 `extcall_*` 单号；**先核查远端账单/服务记录与已有草稿**，仅当确认远端未生效时，方可携带 `verified_unresolved_call_ref` 显式解阻重发。

使用用户所选模型时只传写作需要的相关要求、稿件、模板说明和来源。普通助手仍负责工具调用、准确事实与文件交付；外部 API 的文本回复不代表来源已核对或文件已生成。

Companion 独立写作的对话输出须符合精确双键 `{"reply", "agent_proposal"}`（`reply` 上限 12,000 字；超限最多触发 1 次同 `job_ref` 定向自修），长稿、长提纲和正式文件写入普通会话输出目录（默认 `deliverables/`，路径不含 `.` 开头分段，单文件下载上限 64 MiB）并在 `reply` 返回简洁摘要与文件路径；不得原地改写 `writing-inputs/` 中的输入副本。研究内 Target 写作须把成稿写入 `outputs/` 下的独立文件（避开 `outputs/analysis/research-note.md` 与 `handoff/final-message.md` 等笔记路径，且禁入 `inputs/`、`implementation/`、`handoff/`、`outputs`、`outputs/result.json`），并在 `outputs/result.json` 的 `retained_artifacts` 登记（6 种合法角色：`log`、`analysis`、`data`、`checkpoint`、`environment`、`literature`；成稿使用 `role="analysis"`），经 Finalizer 登记并回传上级调用方。多份稿件各有明确版本和依赖。修订继续使用准确前稿，保留已有交付版本。交付给用户与投稿、公开发布或发送第三方分别按实际授权执行。科研来源关系和需长期保存的研究产物继续使用现有材料保管能力。
