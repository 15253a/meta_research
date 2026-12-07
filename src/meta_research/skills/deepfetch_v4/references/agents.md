# DeepFetch 子代理分工与调用契约

本文档定义 DeepFetch 主智能体与 Acquisition、独立 Reader 之间的调用契约、宿主机路径口径、终态封包与柔和降级规则。

## 1. Acquisition 子代理

- **入口与幂等恢复**：主智能体通过原生 MCP `tools.call` 调用 `operation_id="agent_runtime.acquisition.request"`（禁止旧式自定义 `action=acquire` 文本外壳）派发获取请求，并显式携带稳定 `effect_id`。若调用返回超时或结果未知，必须使用相同 `effect_id` 与 `operation_id="agent_runtime.acquisition.request"` 调用 `effects.reconcile` 查清真实结果，禁止直接重复下单；若对账返回 `status="running"` 表示后台仍在获取，应短暂等待后再用同一 `effect_id` 对账。
- **结构化请求字段**：

```json
{
  "operation_id": "agent_runtime.acquisition.request",
  "arguments": {
    "effect_id": "acq-<run>-<batch>",
    "targets": [
      {
        "paper_id": "doi:10.xxxx/...@<12hex>",
        "title": "Exact Verified Title",
        "doi": "10.xxxx/...",
        "arxiv_id": "2501.00001",
        "source_urls": ["https://..."]
      }
    ]
  }
}
```

  `paper_id` 必须**原样复制** `papers.py upsert` 返回的完整带版本哈希字符串（含 `@<12hex>` 后缀）；`doi`、`arxiv_id` 为可选平铺字段（`string | null`），无值时可直接省略或传 `null`（不传空字符串 `""`）。

- **结构化逐项返回**：Acquisition 在顶层 `results[]` 中对每个请求条目返回明确类型字段：
  - `paper_id`
  - `status`：`obtained | missing | waiting_user`
  - `verified_path`：仅 `obtained` 时返回绝对私有正文路径（上游脚本/Acquisition 根输出 `path`，经网关冻结校验后向 DeepFetch 返回 `verified_path`）
  - `format`：仅 `obtained` 时返回 `pdf | html | xml`
  - `content_sha256`、`content_bytes`：仅 `obtained` 时返回原字节哈希与长度
  - `failure`：仅 `missing` 或 `waiting_user` 时返回 `{"code": "...", "detail": "..."}`
  - 全文核实：**由 Acquisition 负责核对论文身份与实质正文（不得以登陆页、摘要页或 403 页面充数），Owner 负责校验冻结路径、字节长度与 SHA-256。**
- **宿主机直读与 `provided_only` 托管证明边界**：`provided_only` 及受权本地材料（`accepted_material_bindings` 与 `mounted_material_references`）由宿主机直读提供（无 OS 沙箱、`chroot` 或旁路复制），只使用宿主授予的精确引用与范围，不自行拼接宿主外部路径。**注意：`provided_only` 模式下凡需作为论文全文登记进入 `papers.json` / `fulltext/` / Reader 的本地文件，仍必须将精确本地路径作为 `file://` `source_urls` 传给 `agent_runtime.acquisition.request`，保留 Acquisition + Owner 的 `file://` 托管证明。**
- **会话级挂起与 `human_request.open` 分工**：`waiting_user` 是会话级挂起状态——一旦批次状态或任一条目为 `waiting_user`，整条 Acquisition 会话与上游 DeepFetch Run 会同步暂停等待人类操作（`deepfetch_acquisition_waiting_user`），**不会**在同一会话中跳过阻塞项继续推进其余独立论文。遇到登录、验证码/反爬或授权缺失时，**Acquisition 根自身直接调用 `human_request.open`** 发起请求并立即让出控制权（DeepFetch 主智能体仅在自身发现阶段遇非 Acquisition 阻塞时才直接调用 `human_request.open`）。

## 2. 独立 Reader 子代理

- **严格分工**：主智能体拥有任务编排、台账元数据、预理解、全文选择与运行配额；独立 Reader 按每份任务随附的 `patch_template` 提交逐篇结果——成功时填 `reading` 片段，失败时提交顶层 `status="failure"`、`reading=null` 与 `error`；由确定性合并工具写入台账终态（`complete | failed | not_read`）并完成错文隔离与清路径校验。
- **柔和降级（`limited`）与 `pending` Reader**：
  - 无全文论文保持 `not_read`；有正文论文正常终态为 `complete` 或 `failed`。
  - 若运行尾声仍有已分派但因超时或未完结而保持 `not_read` 的论文（`pending` Reader，允许 `reader_agent_ref: null`），严禁伪造 `claims`、`credibility` 或强行改写为 `complete`。
  - 主智能体必须如实保留这些条目状态，在 `summary.md` 与台账 `limitations` 写清未读范围与对结论的影响，最终导入柔和降级为 `completion="limited"`。

## 3. 终态输出封包与完成口径

最终回传 JSON 仅含以下 4 个顶层键（无历史废弃 `acquisition_request` 或 `prototype_commit` 字段）：

```json
{
  "action": "finalize",
  "completion": "complete | limited | honest_empty",
  "limitations": [],
  "workflow": {
    "main_agent_status": "complete",
    "reader_assignments": [
      {
        "paper_id": "doi:10.xxxx/...@<12hex>",
        "assignment_id": "reader-assignment-1",
        "reader_agent_ref": "reader-agent-1",
        "status": "complete | failed | file_invalid | paper_mismatch | pending"
      }
    ],
    "finalize_status": "passed",
    "finalized_at": "2026-08-22T00:00:00Z"
  }
}
```

- `complete`：`papers` 非空、每篇均取得全文且独立 Reader 成功完成（`reading.status="complete"`）、运行级与封包 `limitations` 均为空（外部发现模式还须记录全部 3 个 `dimensions_used`）。
- `limited`：`papers` 非空且存在缺失全文、未读/失败/`pending` Reader 或任何非空 `limitations`（外部发现模式允许非空维度子集；当 `reader_assignments[].status` 为 `file_invalid` 或 `paper_mismatch` 时，若由 `papers.py reader-apply` 隔离文件则 `fulltext_path=null` 且 `reading.status="not_read"`，若保留文件则 `papers.json` 写 `reading.status="failed"` 并在 `reading.notes` 记明原因，同时 `reader_assignments[].status` 保留原始诊断值）。
- `honest_empty`：`papers` 为空且 `limitations` 非空（外部发现模式允许 `[]` 或实际尝试的维度子集）。
