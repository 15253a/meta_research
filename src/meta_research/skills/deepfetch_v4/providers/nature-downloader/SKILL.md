# Nature Downloader（OA、机构浏览器与用户等待协作）

本 Provider 负责合法开放获取（OA）查找、受权机构浏览器下载、逐项交付核实及准确失败/用户待办回传。

## 1. 预检与浏览器上下文

- 仅在完成论文身份核实且具备结构化来源证据时发起机构浏览器下载。
- 若入口依赖已绑定的浏览器状态，须在预检与调用时核对结构化证据与非空 `browser_context_ref`；缺少必要上下文或无合法路径时，不得假冒已尝试访问。

## 2. 合法来源与下载路径

- 按当前 `literature_access_mode` 选择获取路径：`oa_only` 先排查可验证 OA 正文，穷尽无果后返回 `oa_not_found`；`oa_then_institution` 在无合法 OA 正文时继续走已授权的机构浏览器路线（见下文）；`provided_only` 仅核实宿主机已提供材料。
- 使用机构浏览器访问出版商页面时，须遵守 [机构浏览器工作流](references/institutional-browser-workflow.md)：到达正文下载页后核对 DOI/标题/版本匹配与实际文件头/正文长度，严禁把登录跳转页、摘要页或错误页当成 `obtained`。
- 已到达授权页面但单次聚焦重试后仍未取得有效正文时，按权威失败码 `transfer_failed` 返回。

## 3. 逐项结果 vs 会话级用户求助

- **逐项 `waiting_user` 与 `missing` 统一形状**：按照 [交付核实与失败规范](references/delivery-verification-and-failures.md)，单篇论文遇到机构登录失效、无权限、反爬/安全验证等情况时：
  - 返回 `status="waiting_user"`（需用户动作可恢复）或 `status="missing"`（如 `oa_not_found`、`library_no_permission`、`transfer_failed`）；
  - 两者均须设置 `path=null`、`format=null`、`failure={"code": "...", "detail": "..."}` 并保留清晰恢复线索。
- **不以逐项状态替代 `human_request.open`**：逐项 `waiting_user` 仅向调用方报告单篇条目的等待状态，让其余独立论文继续获取；若运行策略判定当前阶段必须挂起整个会话等待用户操作，须由持有对应授权的主流程序列调用 `human_request.open` 并**立即让出控制权**（若 `human_request.open` 调用超时或结果未知，一律用相同 `effect_id` 与 `operation_id="human_request.open"` 调用 `effects.reconcile` 核实）。

## 4. 严禁边界

- 严禁绕过登录墙、自动破解验证码/反爬挑战，或用 AI 猜测补齐缺失全文内容。
- 严格区分元数据页面与可用全文，所有状态均以确定性文件与内容核验为准。
