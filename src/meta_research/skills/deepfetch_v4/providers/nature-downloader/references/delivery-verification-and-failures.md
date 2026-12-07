# 交付验证与失败

传输需要内容验证、隔离、诊断、重试或具体终态时读取。DeepFetch 绑定请求传 `--no-si`，补充材料不在本获取合同内。

## 身份和内容

`obtained` 必须满足适用检查：请求 DOI／规范标题与元数据和正文匹配；返回的是正文而非落地、登录、拒绝、同意、摘要或安全验证页；PDF 有有效文件头并可解析为实质文档，HTML／XML 有文章章节和身份元数据；路径、MIME／格式、字节数、SHA-256 与 `manifest.json` 一致；文件在调用方指定私有目录内。**硬性体积上限：单文件不得超过 32 MiB（33,554,432 字节；脚本默认 `--max-bytes` 已对齐该上限），DeepFetch 单批全部公开全文总计不得超过 96 MiB（100,663,296 字节）；超限文件按 `pdf_too_large` 返回 `status="missing"`，禁止作为 `obtained` 交回。**

CAJ、单独补充材料、出版商落地页及错文不算正文。可疑文件留私有诊断区，只有核实 PDF／HTML／XML 可进入公开台账。脚本成功码 `full_text_html_available` 表示无 PDF 但有已核实 HTML，归类为 **`status="obtained", format="html"`**（不是失败）。

## 聚焦重试

临时网络故障、不完整传输或过期签名 URL 可沿同一合法路线重试一次。直接传输得到登录／拒绝页，而受控浏览器可见已授权正文时，改走[同浏览器传输](institutional-browser-workflow.md)。身份错配、无权限、登录过期或安全验证时停止自动路线重试并返回真实状态。

## 失败与待办状态码（对齐 `scripts/lib/status-codes.mjs`）

| code | 对应 `batch` 状态 | 真实含义 |
| --- | --- | --- |
| `metadata_ambiguous` | `missing` | 无法可靠解析 DOI／标题或元数据歧义。 |
| `oa_not_found` / `oa_resolution_inconclusive` | `missing` | 适用合法 OA 查找后没有可用正文或解析未决。 |
| `carsi_waiting_user` | `waiting_user` | 机构登录（CARSI / CAS / Shibboleth / SSO）缺失或过期。 |
| `publisher_verification_waiting_user` / `sciencedirect_robot_check` | `waiting_user` | CAPTCHA、QR、OTP、机器人或出版商安全验证阻塞。 |
| `publisher_blocked_waiting_user` / `api_fallback_confirmation_required` | `waiting_user` | 出版商访问拦截或需要用户确认后继续。 |
| `institutional_access_not_authorized` / `library_no_permission` | `missing` | 机构未授权或图书馆明确没有全文权限。 |
| `credentials_missing` / `credentials_invalid` / `api_not_entitled` / `api_fulltext_unavailable` / `rate_limited` | `missing` | 出版商 API 凭据缺失/无效、无 API 权限或限流不可用。 |
| `no_full_text_link` / `no_authorized_pdf_found` | `missing` | 未找到可用全文链接或有效授权 PDF（含 CNKI 路线）。 |
| `pdf_fetch_failed` / `pdf_corrupt` / `pdf_too_short` / `pdf_too_large` / `url_needs_repair` | `missing` | 文件拉取失败、损坏、过短、超过 32 MiB 上限或 URL 需修复。 |
| `failed_after_retry` | `missing` | 已核实路线经一次聚焦重试仍传输失败。 |

说明保持简洁可观察，不含凭据、cookie、token、签名查询串或浏览器状态。缺全文不证明论文不重要或结论错误。

## 两层返回结构与会话暂停

- **脚本 / Acquisition 根输出**：成功返回 `paper_id`、`status="obtained"`、绝对私有路径 `path`、`format="pdf|html|xml"`、`failure=null`；失败返回 `status="missing"`、`path=null`、`format=null` 与 `failure={"code":"...","detail":"..."}`（上游网关冻结校验后向 DeepFetch 暴露的是 `verified_path`、`content_sha256`、`content_bytes`）。
- **会话级 `waiting_user` 与 `human_request.open`**：需要用户登录、验证或补充材料才能恢复时，由 **Acquisition 根自身直接调用 `human_request.open`** 发起请求并立即让出控制权（未知结果用相同 `effect_id` 调用 `effects.reconcile` 核实），并在结果中返回 `status="waiting_user"`（`path=null`、`format=null`、结构化 `failure`）。`waiting_user` 会同步挂起整条 Acquisition 会话与上游 DeepFetch 运行，直到人类回应恢复，不会在同一会话内跳过该项继续推进其他论文。
- `manifest.json` 保持私有，DeepFetch 只记录对研究有影响的限制并经 `papers.py` 登记已核实正文。
