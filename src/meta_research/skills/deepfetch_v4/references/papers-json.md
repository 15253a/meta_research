# `papers.json` 台账契约

创建或修改公开台账前读取本文件；新版任务使用 `deepfetch.papers.v4.1`。历史台账仅作冻结证据，不为旧任务提供解析、转换或兼容路径，不补造来源回执。

## 顶层

恰含以下键：

```json
{
  "schema_version": "deepfetch.papers.v4.1",
  "topic": {
    "input": "原始任务",
    "interpretation": "简洁检索解释",
    "search_concepts": [],
    "scope_notes": []
  },
  "run": {
    "intensity": "medium",
    "active_search_budget_minutes": 13,
    "active_search_elapsed_seconds": 0,
    "dimensions_used": [],
    "stopping_reason": null
  },
  "paper_order": [],
  "papers": {},
  "missing_fulltexts": [],
  "limitations": []
}
```

`paper_order` 恰好包含 `papers` 的每个 key 一次。`missing_fulltexts` 按此顺序列出全部 `fulltext_path=null` 的论文。外部发现的 `dimensions_used` 取自 `text_queries`、`literature_roles`、`citation_graph`（OpenReview、OpenAlex 与 Web 均可参与，引文方向和深度由 Agent 选择）：`complete` 须包含全部 3 个维度；`limited` 允许记录实际开展的非空维度子集（至少 1 维，不强制凑齐 3 维）；`honest_empty` 允许 `[]` 或实际尝试的维度子集。`provided_only` 没有外部发现，`dimensions_used=[]`，主动检索耗时为 0，停止理由和限制说明只处理提供材料；故障或部分工作不补造未完成维度。`limitations` 记录简短运行级证据／覆盖限制。未知标量为 `null`，未知、空或不适用集合为 `[]`。

## 论文身份与元数据

每个新 `papers[paper_id]` 恰含 `identity`、`metadata`、`pre_understanding`、`fulltext_path`、`reading`、`paper_version`、`discovery_origins`。`paper_version` 是已核实的明确版本，如 `published`、`v2`；未知时为 `unverified`。`discovery_origins` 仅填写 `deepfetch_source_action` 实际返回的补充发现回执；宿主验证同一论文身份与版本后在 RM 中保留来源证明。`provided_only` 的该字段为 `[]`。材料接纳回执保留在宿主提供的准确输入文件及 accepted binding 中；Acquisition 获取回执用于全文证明，两者均不属于补充发现回执。

新记录由工具按最强已核实 DOI、arXiv 或 OpenAlex 标识及版本生成 `paper_id`，后续补全更强标识保留原 ID。跨源按相同稳定身份与相同 `paper_version`（含同为 `unverified`）匹配合并并保留全部回执；相似标题不合并，标题级或网页线索在论文身份核实前保留在研究笔记。arXiv 标识保存基础 ID，vN 保存在 `paper_version`；与正式版分开。不同版本（含 `unverified` 与已确认版本）不自动合并，再次更新也可明确指定现有 `paper_id`。DOI 不带 URL 前缀，OpenAlex token 为 `W...`，标题保持已核实原文。

`metadata` 只保存书目事实。`authors`、`institutions` 为名称数组；`citation_count_observed_at` 与 `cited_by_count` 配对，使用 RFC 3339 时间，缺时间的计数视为未知。`source_urls` 是元数据位置，不证明已取得全文。

## 预理解

主智能体填写：

- `summary`：仅由所列依据支持的谨慎概述。
- `evidence_level`：`title_only | citation_context | abstract_supported`。
- `basis`：`{"type":"title|citation_context|abstract|metadata","source":"...","locator":null}` 条目。
- `why_included`：与本任务的关联及保留理由。
- `uncertainty`：尚未核实之处。

较弱更新不能替换较强摘要或不确定性记录。`upsert` 阶段即要求 `evidence_level="abstract_supported"` 对应的合并后 `metadata.abstract` 非空；最终校验还要求摘要、依据、纳入理由及与证据级别匹配的 basis。

## 全文

`fulltext_path` 为 `null`，或 `fulltext/` 下以 `.pdf`、`.html`、`.xml` 结尾的相对路径。hash 与获取诊断放私有状态；路径只证明已登记核实的本地正文。最多 10 篇可有非空路径，不限制元数据占位条目。**硬性体积上限：单文件最大 32 MiB（33,554,432 字节），全部公开全文总计最大 96 MiB（100,663,296 字节），超出将被宿主导入拒绝。**

## 阅读

阅读前严格使用以下空结构：

```json
{
  "status": "not_read",
  "understanding_summary": null,
  "methods": [],
  "experimental_setup": {
    "datasets_samples": [],
    "protocols": [],
    "baselines_controls": [],
    "metrics": [],
    "hardware_software": []
  },
  "key_claims": [],
  "limitations": [],
  "artifacts": {
    "code": {"reported": null, "items": []},
    "data": {"reported": null, "items": []},
    "model": {"reported": null, "items": []},
    "project": {"reported": null, "items": []},
    "supplement": {"reported": null, "items": []}
  },
  "credibility": {
    "score": null,
    "assessment_confidence": null,
    "rationale": null,
    "strengths": [],
    "concerns": []
  },
  "evidence_locators": [],
  "notes": []
}
```

成功 Reader 设置 `status=complete`，填写全文支持的内容，`understanding_summary` 必填。`prepare-readers` 生成的 `patch_template` 默认仅包含 7 个核心字段：
- `status`（`"complete"`）与 `understanding_summary`（`string`，必填）
- `methods`（`string[]`，未涉及留 `[]`）
- `key_claims`（`object[]`）
- `limitations`（`object[]`）
- `credibility`（`object`，完整保留 `score`、`assessment_confidence`、`rationale`、`strengths`、`concerns`；`rationale` 必填，省略 `strengths`/`concerns` 自动补 `[]`）
- `evidence_locators`（`object[]`）

`experimental_setup`（5 项子数组）、`artifacts`（5 组制品记录）与 `notes`（`string[]`）为**按需可选字段**：仅当论文确有与本任务直接相关的关键实验设定或可复用代码/数据/模型/项目/补充材料链接时才选填，无相关内容直接省略即可，严禁为填表凑内容；`apply-reader` 门后会自动补齐标准 `v4.1` 空默认值再写入 `papers.json`。`methods`、`experimental_setup.*`、`credibility.strengths`、`credibility.concerns`、`notes` 若传入无害结构化对象（如 `{"name": "...", "description": "..."}`），会确定性展平为 `"name：description"` 字符串（协议标识字段 `evidence_locators` / `source_urls` 仍严格校验字符串）；提交前可用 `papers.py apply-reader --result <patch.json> --dry-run` 一次性查看全部校验错误。

每个关键主张：

```json
{
  "claim": "论文实际提出的主张",
  "evidence_locators": ["loc-1"],
  "internal_support": "supported",
  "support_rationale": "论文自身证据如何支持或限制该主张"
}
```

`internal_support` 为 `supported | partially_supported | unsupported | unclear`，判断论文内部支持，不宣告外部真理。**`key_claims[].evidence_locators` 必须非空（至少引用 1 个当前阅读对象内已定义的 locator ID）。** 局限条目为 `{"description":"...","source":"authors|reader","evidence_locators":[]}`。

各材料类别采用 `{"reported":true|false|null,"items":[]}`，条目为 `{"name":null,"url":null,"evidence_locators":[]}`（至少提供 `name` 或有效 `url` 之一）。**约束：`reported=true` 时 `items` 至少包含 1 项；`reported=false` 时 `items` 必须为空 `[]`。** Reader 记录论文是否报告材料，不替链接证明当前可访问性。

定位条目为 `{"id":"loc-1","page":null,"section":null,"element":null,"description":"..."}`（`page` 为整数、非空字符串或 `null`），**`id` 必须匹配 `^loc-[A-Za-z0-9._-]+$` 且在同篇阅读内唯一**，主张引用同一阅读对象内的 ID；无页码时用章节或元素。

`credibility.score` 是 1–5 的整数，无可辩护判断时为 `null`：1 表示核心推断存在严重方法错配或缺乏支持；2 表示重大设计威胁；3 表示可用但有重要不确定性；4 表示主要结论有强证据；5 表示证据异常稳健、透明且内部一致。内部证据优先，期刊、机构、作者、引用和年代只是弱背景。`assessment_confidence` 为 `low | medium | high | null`（`score` 非空时 `assessment_confidence` 必填），**`credibility.rationale` 恒为非空字符串（即使 `score=null` 也必须写明原因）**。

终态 Reader 失败使用相同空结构，设 `status=failed` 并加一条简短失败说明，不推断理解、主张、材料或评分；成功重试可替换失败记录。

## 终态输出封包与不变量

主智能体拥有任务、运行、排序、身份、元数据、预理解、全文选择和运行限制；Acquisition 返回文件和简短状态，确定性工具登记路径；Reader patch 只拥有所分配论文的 `reading`，错文隔离及清路径由合并工具完成。终态回传封包仅包含 3 个字段：`action`（`"finalize"`）、`completion`（`complete | limited | honest_empty`，由 DeepFetch Agent 自主判定）与 `limitations`（不含 `workflow`、`reader_assignments`、已废弃的 `acquisition_request` 或 `prototype_commit`；`papers.py finalize` 自动落盘 `pending` 阅读状态）。

运行内最多 10 个不同 `paper_id` 首次分配 Reader，同文重试不新增，首次分配后的失败仍占名额。无全文论文终态必为 `not_read`；有路径论文正常终态为 `complete` 或 `failed`，若因超时或未完结而保持 `not_read`（含 `pending` Reader），须如实保留并在导入时柔和降级为 `limited`、写明缺口。元数据预理解可贡献文献图景，不能建立全文实验细节、材料事实、内部支持或可信度。
