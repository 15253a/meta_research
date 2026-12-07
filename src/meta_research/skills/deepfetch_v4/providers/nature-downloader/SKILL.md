# Nature Downloader（OA、机构浏览器与用户等待协作）

本 Provider 负责合法开放获取（OA）查找、受权机构浏览器下载、逐项交付核实及准确失败/用户待办回传。

## 1. 脚本入口与阶段输出速查

脚本位于本 Skill 目录下的 `scripts/`（所有脚本均须设置 `LIT_DL_CONFIG_DIR=<provider_state_dir>/nature-downloader-config`）：

- **主批量下载器**：环境存在 `HTTP_PROXY` / `HTTPS_PROXY` 时必须调用 `scripts/run_batch_download.py`（自动启用 Node `--use-env-proxy`），勿直接裸跑 `batch_download.mjs`。支持 `--dois`、`--title`、`--pdf-url`、`--topic` 与 `--out <dir>`，**必须二选一传入 `--no-si` 或 `--si`**（DeepFetch 绑定请求一律传 `--no-si`）；`oa_only` 模式必传 `--no-institutional-access`，可选 `--route`、`--open-access`、`--source-url`、`--proxy`。
- **原生 Shell 下载与快速回退**：在当前访问模式允许范围内，原生 Shell 联网下载与本地校验命令（如 `curl --connect-timeout 15 --max-time 60`、`file`、Python PDF 校验）均可直接使用，不受限于 MCP 目录。对 `arxiv.org`、OpenReview、PMC 等已知直接 OA PDF 链接，优先走轻量快速下载与文件头/文本核验；批量脚本遇超时或失败时应立即回退至直接 OA 传输，避免单批拖满调用超时。
- **配置与健康检查**：`scripts/configure_school.py`（`preset | url | show | health`）与 `scripts/configure_credentials.py`（`set | show`）。
- **CDP 浏览器传输（仅受权机构页面直取失败时）**：`scripts/direct_cdp_proxy.mjs`、`scripts/browser_pdf_downloader.mjs`、`scripts/browser_cdp_stream_downloader.mjs`（均支持 `--help` / `-h`，单文件默认上限 `--max-bytes 33554432`，即 32 MiB）。
- **`preflight` 阶段输出**：返回 `{"status": "ready|waiting_user|unavailable", "browser_context_ref": "<str|null>", "reason_code": "<str|null>", "evidence": {"configuration_health": "...", "browser_control": "...", "authorized_resource": "..."}}`。`ready` 时 `browser_context_ref` 必须非空；`oa_only` 与 `provided_only` 无需机构浏览器预检。
- **`batch` 阶段输出与字段分层**：Acquisition 根向宿主返回 `{"results": [{"paper_id": "...", "status": "obtained|waiting_user|missing", "path": "<abs_path|null>", "format": "pdf|html|xml|null", "failure": {"code": "...", "detail": "..."}|null}]}`。注意 `path` 为脚本与 Acquisition 根内部字段；经宿主获取网关冻结校验后，上游 DeepFetch 收到的是 `verified_path`、`content_sha256`、`content_bytes`。

## 2. 预检与浏览器上下文

- 仅在完成论文身份核实且具备结构化来源证据时发起机构浏览器下载。
- 若入口依赖已绑定的浏览器状态，须在预检与调用时核对结构化证据与非空 `browser_context_ref`；缺少必要上下文或无合法路径时，不得假冒已尝试访问。

## 3. 合法来源与下载路径

- 按当前 `literature_access_mode` 选择获取路径：`oa_only`（传 `--no-institutional-access`）仅排查合法 OA 正文，无果返回 `oa_not_found`；`oa_then_institution` 在无合法 OA 正文时继续走已授权的机构浏览器路线；`provided_only` 仅核实宿主机已提供材料。
- 使用机构浏览器访问出版商页面时，须遵守 [机构浏览器工作流](references/institutional-browser-workflow.md)：到达正文下载页后核对 DOI/标题/版本匹配与实际文件头/正文长度，严禁把登录跳转页、摘要页或错误页当成 `obtained`。
- 已到达授权页面但单次聚焦重试后仍未取得有效正文时，按真实失败码（如 `failed_after_retry` 或 `pdf_fetch_failed`）返回 `missing`。

## 4. 会话级用户求助与 `waiting_user` 模型

- **Acquisition 根直接调用 `human_request.open`**：遇到机构登录失效、无授权登录态、CAPTCHA/安全验证或缺失条件必须由用户介入才能继续时，由 **Acquisition 根自身直接调用 `human_request.open`** 发起请求并**立即让出控制权**（不要等待上游主流程代发）。若 `human_request.open` 调用超时或结果未知，一律用相同 `effect_id` 与 `operation_id="human_request.open"` 调用 `effects.reconcile` 核实；收到用户回应后先沿原 `effect_id` 对账再接续。
- **会话级挂起（不跳过继续）**：按照 [交付核实与失败规范](references/delivery-verification-and-failures.md)，单篇或多篇遇到可恢复人工阻塞时返回 `status="waiting_user"`（`path=null`、`format=null`、`failure={"code": "...", "detail": "..."}`）；**任意条目返回 `waiting_user` 都会使整条 Acquisition 会话与上游 DeepFetch 运行同步挂起等待恢复（`deepfetch_acquisition_waiting_user`），不会在同一会话内跳过阻塞项继续推进其余独立论文。** 确定性无全文/无权限/文件超限（> 32 MiB）等非人工阻塞则返回 `status="missing"`（同样 `path=null`、`format=null`、结构化 `failure`）。

## 5. 严禁边界

- 严禁绕过登录墙、自动破解验证码/反爬挑战，或用 AI 猜测补齐缺失全文内容。
- 严格区分元数据页面与可用全文，所有状态均以确定性文件与内容核验为准。
