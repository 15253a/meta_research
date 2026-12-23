# 正式工作交接

Bundle 派发 Target 时冻结评测协议（`evaluation_protocol`），并在 `research_context` 中附可选 `reference_baselines` 名片（含 `key`、`version`、`description` 与只读 `reader`）和 `guidance`。真实的 `Baseline / Variant` 归属由 Target 在 `outputs/result.json` 中按实际执行声明。

Target 统一在 `outputs/result.json` 交接工作，顶层呈**严格 3 选 1 互斥结构**：
1. **正常产出（committed）**：`baseline?`、`runs[]`（必填非空 1..100）、`retained_artifacts?[{path, role}]`、`candidates?{datasets?, environments?, literature?}`、`notes`（必填字符串）。
2. **科学障碍（`semantic_barrier`）**：科学/数据/方法前提硬障碍致不可推进时提交。
3. **Agent 技术障碍（`technical_blocker`）**：研究任务技术/环境障碍时提交。

障碍分支共用同构 5 键 `{reason, attempted_work, evidence_refs?, artifact_paths?, required_changes?}`，可附可选 `retained_artifacts` 与 `notes`；**严禁提交 `origin` 字段**（系统固定标 `"agent"`）。

## 实际 Run、评价（含定性）与留存角色

- `runs[]` 状态为 `executed | failed | not_executed`（支持 `status="failed"` Run-only）；`evaluations[]` 状态为 `executed | failed | not_executed`，**不要填写 `attempt_key`、`evaluation_ref`、`metric_result_ref`**（系统按 `evaluations[]` 顺序派生 `eval_0`、`eval_1`…）。
- **定性核查**：无指标要求时可省略 `metrics`（系统补 `{}`），须提供非空 `summary`（1..4000 字符）或至少一个非空核查产物。
- **定量指标**：严格按冻结协议匹配必选/可选键，字符串数值保留原始精度与尾零。
- **`retained_artifacts`**：每项精确 `{path, role}`（6 角色：`log | analysis | data | checkpoint | environment | literature`），避开 `inputs/`、`handoff/`、`implementation/` 与 `outputs/result.json`；**落在 `implementation/` 下命中 8 项忽略集的路径一律退 `input.invalid`**。独立 Target 级分析文件声明 `role="analysis"`，入库归属 `subject_kind="target_commit"`。

交卷前在 Target 工作目录执行 `execution_contract.result_draft_check.argv`（`--check-result` 做**非短路全量自检**，不计入正式拒收）：
- **退出码 `0`**：合法（`keys_match` / `no_completed_assessment` / `semantic_barrier` / `technical_blocker`）。
- **退出码 `1`**：`declaration_invalid`、`metric_key_mismatch` 或 `metric_value_invalid`——返回全量 `errors[]`（`truncated_count: 0`），若遍历 `implementation/` 实际跳过忽略项，附 1 行本地客观忽略聚合计数（不落库、不入回执）。
- **退出码 `2`**：`draft_unreadable` 或 `requires_owner_verification`。

<!-- gate-c: target -->
```json
{
  "baseline": {
    "key": "qualitative-literature-audit",
    "version": "v1",
    "description": "Verify primary paper scope boundary and check for conflicting results."
  },
  "runs": [
    {
      "run_key": "lit-audit-1",
      "label": "Primary paper audit",
      "status": "executed",
      "summary": "Audited primary paper against scope boundary.",
      "variant": {
        "scope": "primary-paper-check"
      },
      "implementation_paths": [],
      "artifact_paths": ["outputs/literature/sample-paper.pdf"],
      "checkpoint_paths": [],
      "evaluations": [
        {
          "status": "executed",
          "summary": "Verified 1 primary paper directly answers the scope boundary; no conflicting results found.",
          "verdict": "sufficient",
          "artifact_paths": []
        }
      ]
    }
  ],
  "retained_artifacts": [
    {"path": "outputs/literature/sample-paper.pdf", "role": "literature"}
  ],
  "candidates": {
    "literature": [
      {
        "path": "outputs/literature/sample-paper.pdf",
        "summary": "Demonstrates the baseline bound under matching assumptions.",
        "paper_id": "arXiv:2501.00001",
        "title": "Sample Paper Title",
        "source": "arXiv:2501.00001",
        "fulltext_status": "obtained"
      }
    ]
  },
  "notes": "Qualitative literature review run completed."
}
```

## Baseline 通用化与复用

- 新建只写 `{key, version (默认 v1), description}`；复用传 `baseline_ref` 或 `{key, version}`。
- 逐 Run 省略 `baseline` 继承顶层，给值整体替换，显式 `null` 脱离顶层建 Target 作用域轻量锚点。
- `variant` 独占参数/消融/范围/切片；省略补默认单变体。
- 进阶复用保留 `runs[].variant_ref`、`runs[].variant_run_ref`、`evaluations[].evaluation_attempt_ref`。

## 实现快照（`implementation/`）与仿真器/基础架构分工

- 无实体文件可写 `implementation_paths: []`；目录为空或过滤后为空签 `no-implementation` 指纹，不冻结空目录。
- 系统在预检与冻结双遍扫描时自动忽略 `implementation/` 任意深度的 8 项构件：`{".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", "node_modules"}`（不误删 `.gitignore`）。
- 放行非 `outputs/result.json` 的 `0o400` 只读硬链，支持大代码仓 `cp -al` 复用；`outputs/result.json` 仍要求 `st_nlink == 1`。
- **仿真器/基础架构实操分工**：`implementation/` 只留干净源码与构建脚本，交卷前清理临时编译垃圾；可复用的运行环境或编译成品申报为 **`Environment` 候选（`E1`）**交由 Bundle/Reasoning 转正持久化，避免 3 轮 GC 后临时工位环境丢失；超大规模外部框架优先走 `M1`/`linked_local` 零拷贝引用。

## 可复用候选（`candidates`）

- **`candidates.datasets[]` / `candidates.environments[]`**：必填 `path` 与 `summary`；可选 `source_dataset_refs` / `source_environment_refs`（0..64 个唯一同类型短号，严禁 `"$D1"` 互引）、`semantic_key`、`processing`。**严禁填写 `name`**。离线 `--check-result` 验格式/去重/≤64/前缀，RG 接纳在线验真 Quest 可见性（不存在或跨 Quest 同构 `reference.invalid` 反 Oracle）。
- **`candidates.literature[]`**：必填 `summary` 与 `fulltext_status`（`obtained | abstract_only | missing`）；可选 `paper_id`、`title`、`source`、`record_ref`；仅 `fulltext_status == "obtained"` 时必填单个 `path`（支持目录内单 PDF 精确选区）。
