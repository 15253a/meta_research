# DeepFetch v4：文献证据梳理

DeepFetch 按研究请求完成论文发现、台账维护、全文获取、独立全文科学阅读与证据综合，向创建/研究主流程交回可核验快照与来源证明。

## 1. 边界、上下文与恢复

- **输入与范围核查**：实际授权边界由 `creation_context_kind`、`quest_ref` 与绑定请求共同决定；不可仅因存在 `scope.creation_basis` 推断权限。`quest_ref=null`（建 Quest 前）静态不授予一般 Quest 读者工具（`research_graph.questions.page`、`research_graph.literature.page`、`research_graph.literature.read`）。`autonomous_question_creation` 默认只聚焦 Reasoning 指定范围，不默认读取 Quest 初始 `creation_basis`（除非显式传入或确有需要）。详见 [创建基准范围](references/creation-basis.md)。
- **默认外部渠道与工具边界**：MCP 目录（`tools.catalog.page` / `tools.call`）仅承载宿主台账、全文获取（`agent_runtime.acquisition.request`）、人机协作（`human_request.open`、`effects.reconcile`）与 `research_memory.*` / `research_graph.*` 等系统账本操作；外部发现优先使用非 MCP 的稳定低延迟本地直连脚本（Shell 运行 `scripts/openalex.py`、`scripts/arxiv.py`），必要时结合原生 `web_search` 与 OpenReview 公开接口补盲，不要求特定触发条件，补充来源清单为空时宿主自动隐藏 `deepfetch_source_action`。
- **模式区分**：`provided_only` 仅围绕受权提供的本地/托管材料（`accepted_material_bindings` 与 `mounted_material_references` 宿主机只读路径）运行，不开展外部发现（`dimensions_used=[]`、`active_search_elapsed_seconds=0`、`discovery_origins=[]`）；**凡需作为论文全文纳入 `papers.json` / `fulltext/` / 独立 Reader 的本地材料，仍须以精确 `file://` URL 通过 `agent_runtime.acquisition.request` 交由 Acquisition 与 Owner 完成 `file://` 托管证明后，再行登记阅读。** 外部发现模式按语义维度检索并保留真实局限。
- **人类协作与幂等恢复**：确实被登录/验证码/权限/缺失条件阻断且需挂起整会话等待人类时，通过 `human_request.open` 求助并**立即让出控制权**，详见 [Human Interact 指南](../references/human-guidance.md#主动发起与接续-humanrequest)。若 `human_request.open`、`agent_runtime.acquisition.request` 等有副作用 MCP 调用出现超时或结果未知，一律使用相同 `effect_id` 调用 `effects.reconcile` 核实，不盲目重发；若对账返回 `status="running"`，说明后台 Acquisition 仍在获取，应短暂等待后沿同一 `effect_id` 再次对账，切勿直接按 0 全文放弃。

## 2. 发现

- 先用简洁文本查询覆盖目标主题、方法族、基准与相反证据；按角色需要结合 [OpenAlex 发现](references/openalex.md) 与 [多源发现契约](references/search-sources.md)。在 `oa_only` / 机构访问模式下，**不得因 MCP 清单无搜索接口或本地挂载了参考笔记就停止外部发现**；本地笔记线索只能作种子起点，必须主动运行 Shell `scripts/openalex.py`、`scripts/arxiv.py`（必要时结合原生 `web_search` 与 OpenReview 公开接口）充分开展多角度发现，**合理利用主动检索预算**（如 `medium` 约 13 分钟 / `high` 约 20 分钟，覆盖经典基线、代表方法族、评测基准、近两年新进展、反向/批评证据与双向引文邻域），切勿仅搜 1–2 分钟就草率收手；且对笔记中提及的 arXiv / DOI 编号与标题须通过外部检索或下载核验真实性。
- 每录一条稳定论文前须核实 DOI / arXiv / OpenAlex 标识与明确 `paper_version`（未知填 `unverified`）；仅标题或网页线索未核实身份前留在研究笔记。
- **严守 `discovery_origins` 边界**：`discovery_origins` **仅**用于填写调用宿主补充来源工具 `deepfetch_source_action` 实际返回的宿主回执（且须核对同一身份与同一 `version`，缺 `version` 不写入）；通过 `scripts/openalex.py`、`scripts/arxiv.py`、`web_search` 或本地材料发现的论文，`discovery_origins` 一律留空 `[]`（发现依据记录在 `pre_understanding.basis`），严禁自造 `receipt_ref` 字符串。

## 3. 维护台账并选择全文

- 使用 `scripts/papers.py upsert` 维护运行台账，在结束发现并冻结已选篇目时使用 `scripts/papers.py update-run --stopping-reason ... --freeze-paper-id ...`；子命令契约见 [台账工具参考](references/ledger-tools.md)，字段与合并规则见 [论文台账契约](references/papers-json.md)。
- **交付目录边界（严禁用 `$PWD`）**：当前工作目录 `$PWD` 仅用于临时脚本与受权输入材料；所有 `scripts/papers.py` 命令、`papers.json`、`fulltext/` 与 `summary.md` 均必须面向宿主动态指定的 `public_output_root`（宿主同时已注入 `META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT`，省略 `--out-dir` 时默认写入该目录，传入不一致的 `--out-dir` 会立即报错）。
- **两层文献台账原则（广度摘要图景 + 核心全文精读）**：
  1. **摘要/元数据图景层（不限篇数）**：将多角度检索中筛选出的全部高相关、已核实身份的论文（通常十几至二十余篇，涵盖综述、基准、经典基线、近作、替代路线与反证）通过 `scripts/papers.py upsert` 登记入 `papers.json`（带真实 `metadata.abstract` 与 `pre_understanding`，`fulltext_path=null` 属正常摘要级条目），不要把未选精读的有价值候选丢弃在私有临时文件里；
  2. **核心全文精读层（最多 10 篇）**：从台账中筛选最关键的高价值篇目（核心基线、关键方法、争议/反证结论、直接支撑本轮决策的论文，受运行上限约束最多 10 篇），发起全文获取并在取得后用 `scripts/papers.py register-fulltext` 登记正文、交由独立 Reader 精读；结束发现时以 `--freeze-paper-id` 冻结仍在获取中的目标。

## 4. 并行获取和阅读

- **Acquisition 获取全文**：通过原生 MCP 调用 `tools.call` 传入 `operation_id="agent_runtime.acquisition.request"` 请求获取全文，不传本地拼造路径或非契约字段；若 Acquisition 遇到登录/验证码等阻塞需用户处理，由 **Acquisition 根自身直接调用 `human_request.open`** 并返回 `waiting_user`，整条会话与 DeepFetch 将同步挂起等待恢复（不会跳过该项继续推进同会话其他论文）。获取成功后按 `obtained` / `missing` 如实回流，详见 [子代理分工与调用契约](references/agents.md) 与 [Nature 下载器](providers/nature-downloader/SKILL.md)。
- **独立 Reader 负责全文科学阅读**：严禁主代理越过独立 Reader 直接充当全文精读结论生产者；每篇新分派论文按标准结构记录局部定位证据、材料声明、可信度评分（1–5 或 `null`）与失败说明。
- **柔和降级不硬卡死**：若运行内确实无法取得全文（`not_read`）或部分篇目 Reader 超时/未完结（保持 `not_read`、允许 `pending` Reader 且 `reader_agent_ref: null`），须如实保留状态并在最终导入时柔和降级为 `completion="limited"`、写明缺口，禁止伪造 `complete` 或空白填充结论。

## 5. 综合并验证

- 按 [综合输出规范](references/summary.md) 将 `summary.md` 写入 `public_output_root`（严禁写入 `$PWD`），清晰区分全文已验证结论、仅摘要/元数据线索、否定/相反证据、逐篇局限与未解决问题。
- 运行结束前必须执行 `scripts/papers.py finalize --out-dir "<public_output_root>" --literature-access-mode <mode>` 完成台账确定性校验与收敛（宿主终态严禁携带 `--keep-debug-state`），并按终态封包契约输出 `{"action":"finalize","completion":...,"limitations":...,"workflow":{"main_agent_status":"complete","reader_assignments":[...],"finalize_status":"passed","finalized_at":...}}`（见 [论文台账契约](references/papers-json.md) 与 [子代理分工与调用契约](references/agents.md)）。
- 仅在 `papers` 非空、每篇均取得全文且独立 Reader 均成功完成（`reading.status="complete"`）、运行级与封包 `limitations` 均为空（外部发现模式须完整记录全部 3 个 `dimensions_used`）时标记 `complete`；**严禁为凑 `complete` 而删除有价值的仅摘要相关文献**——当台账按预期同时包含“核心精读全文（≤10 篇）+ 仅摘要背景图景（`fulltext_path=null` / `not_read`）”时，按契约如实标记 `limited` 并在 `limitations` 中写明“已对核心篇目完成全文精读，其余相关文献保留摘要级图景覆盖”属完全正常行为；存在未读全文、`pending` Reader 或其他局限时同样如实标记 `limited`；0 篇有效论文时如实标记 `honest_empty` 并写明 `limitations`。
