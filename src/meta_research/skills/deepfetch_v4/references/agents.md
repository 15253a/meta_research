# DeepFetch 子代理分工与调用契约

本文档定义 DeepFetch 主智能体与 Acquisition、独立 Reader 之间的调用契约、宿主机路径口径与柔和降级规则。

## 1. Acquisition 子代理

- **入口与幂等恢复**：主智能体通过原生 MCP `tools.call` 调用 `operation_id="agent_runtime.acquisition.request"`（禁止旧式自定义 `action=acquire` 文本外壳）派发获取请求，并显式携带稳定 `effect_id`。若调用返回超时或结果未知，必须使用相同 `effect_id` 与 `operation_id="agent_runtime.acquisition.request"` 调用 `effects.reconcile` 查清真实结果，禁止直接重复下单。
- **结构化请求字段**：

```json
{
  "operation_id": "agent_runtime.acquisition.request",
  "arguments": {
    "effect_id": "acq-<run>-<batch>",
    "targets": [
      {
        "paper_id": "doi:10.xxxx/...",
        "title": "Exact Verified Title",
        "doi": "10.xxxx/...",
        "arxiv_id": "2501.00001",
        "source_urls": ["https://..."]
      }
    ]
  }
}
```

- **结构化逐项返回**：Acquisition 在顶层 `results[]` 中对每个请求条目返回明确类型字段（`doi`、`arxiv_id` 为请求侧可选平铺字符串）：
  - `paper_id`
  - `status`：`obtained | missing | waiting_user`
  - `verified_path`：仅 `obtained` 时返回绝对私有正文路径
  - `format`：仅 `obtained` 时返回 `pdf | html | xml`
  - `content_sha256`、`content_bytes`：仅 `obtained` 时返回原字节哈希与长度
  - `failure`：仅 `missing` 或 `waiting_user` 时返回 `{"code": "...", "detail": "..."}`
  - 全文核实：**由 Acquisition 负责核对论文身份与实质正文（不得以登陆页、摘要页或 403 页面充数），Owner 负责校验冻结路径、字节长度与 SHA-256。**
- **宿主机直读边界**：`provided_only` 及受权本地材料由宿主机直读提供（无 OS 沙箱、`chroot` 或旁路复制），只使用宿主授予的精确引用与范围，不自行拼接宿主外部路径。
- **逐项待办 vs 会话暂停**：`waiting_user` 是单篇条目的等待结果（仍附带恢复线索继续推进其余无阻断论文）；仅当整项研究必须挂起等待用户恢复登录、过验证码或补充材料时，由主智能体通过 `human_request.open` 发起请求并立即让出控制权。

## 2. 独立 Reader 子代理

- **严格分工**：主智能体拥有任务编排、台账元数据、预理解、全文选择与运行配额；独立 Reader 按每份任务随附的 `patch_template` 提交逐篇结果——成功时填 `reading` 片段，失败时提交顶层 `status="failure"`、`reading=null` 与 `error`；由确定性合并工具写入台账终态（`complete | failed | not_read`）并完成错文隔离与清路径校验。
- **柔和降级（`limited`）与 `pending` Reader**：
  - 无全文论文保持 `not_read`；有正文论文正常终态为 `complete` 或 `failed`。
  - 若运行尾声仍有已分派但因超时或未完结而保持 `not_read` 的论文（`pending` Reader，允许 `reader_agent_ref: null`），严禁伪造 `claims`、`credibility` 或强行改写为 `complete`。
  - 主智能体必须如实保留这些条目状态，在 `summary.md` 与台账 `limitations` 写清未读范围与对结论的影响，最终导入柔和降级为 `completion="limited"`。
