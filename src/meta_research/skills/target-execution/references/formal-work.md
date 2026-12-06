# 正式工作交接

Target 统一在 `outputs/result.json` 交接工作，呈现互斥二选一结构：
- **正常产出分支**：非空 `formal_runs`（`formal_runs: []` 或 `null` 均被拒收）+ 可选 `retained_artifacts` + 对称三类候选（`dataset_candidates`、`environment_candidates`、`literature_candidates`）。
- **科学障碍分支（`semantic_barrier`）**：仅当确认存在科学前提障碍导致零 Run 可行时提交 `{ "semantic_barrier": { "reason": "...", "attempted_work": "...", "evidence_refs": [...], "required_changes": [...] } }`，与 `formal_runs`、`metrics` 及三类候选严格互斥。

## 实际 Run、评价（含定性）与留存角色

`formal_runs` 为非空列表（最多 **100** 项，含未实施状态），每个 Run 内 `evaluations`（注意用复数 `evaluations`）最多 **100** 项；`run_key` 与各 Run 内 `attempt_key` 唯一、非空且不超过 128 字符。状态为 `executed | failed | blocked | cancelled | not_executed`，未评价 Run 填 `evaluations: []`，失败评价不补造 `MetricResult`。

支持**非数值定性评价**：当冻结 Protocol 允许空指标（`required_metric_keys: []`）且评价 `status="executed"`、`metrics: {}` 时，必须提供以下任一实质依据（裸 `metrics: {}` 无结论无产物将被拒收）：
1. 非空 `summary`（1..4000 字符，可附可选 `verdict` 1..128 字符）；或
2. 该评价自身 `artifact_paths` 绑定了非空的核查产物（角色属于 `analysis | data | environment | literature | log`，不含 Target 整体说明文件）。

Target 整体说明保留在 `outputs/analysis/research-note.md`。常规产物目录包括 `logs/`、`outputs/analysis/`、`outputs/data/`、`outputs/checkpoints/`、`outputs/environments/`、`outputs/literature/`；需要覆盖默认角色或选入其他工作区路径时，声明 `retained_artifacts`（每项仅含 `relative_path` 与 `role`，避开 `inputs/`、`handoff/`、`implementation/` 与 `outputs/result.json`）：
- **6 种用户留存角色**：`log | analysis | data | checkpoint | environment | literature`。

交卷前运行冻结合同中的 `read_frozen_manifest_argv`（如有）及 `--check-result '<PROTOCOL_JSON>'`：退出码 `0` 合法，退出码 `1` 说明声明或指标错，退出码 `2` 时按返回 `status` 分流——文件不可读或声明错误在同根修正后再交接，若返回 `status="requires_owner_verification"` 则保留原有效外部协议声明直接交由 Owner 核验。

<!-- gate-c: target -->
```json
{
  "formal_runs": [
    {
      "run_key": "lit-audit-1",
      "status": "executed",
      "artifact_paths": ["outputs/literature/sample-paper.txt"],
      "checkpoint_paths": [],
      "evaluations": [
        {
          "attempt_key": "qual-check-1",
          "status": "executed",
          "metrics": {},
          "summary": "Verified 1 primary paper directly answers the scope boundary; no conflicting results found.",
          "verdict": "sufficient",
          "artifact_paths": []
        }
      ]
    }
  ],
  "retained_artifacts": [
    {"relative_path": "outputs/literature/sample-paper.txt", "role": "literature"}
  ],
  "literature_candidates": [
    {
      "title": "Sample Paper Title",
      "source": "arXiv:2501.00001",
      "fulltext_status": "obtained",
      "artifact_path": "outputs/literature/sample-paper.txt",
      "reading_summary": "Demonstrates the baseline bound under matching assumptions."
    }
  ],
  "notes": "Qualitative literature review run completed."
}
```

## 方法与既有工作复用

Run 可选 `variant_ref`、`baseline_forward_contract`、`variant_recipe`、`variant_run_ref`、`input_refs`、`local_inputs`、`implementation_paths`、`checkpoint_paths`、`checkpoint_role_refs`、`checkpoint_version_refs`、`artifact_paths`：
- 声明新方法时 `baseline_forward_contract`（`baseline_ref` 或 `method_key`/`method_version`/`method_contract`）须配对 `variant_recipe`，且不可与 `variant_ref`/`variant_run_ref` 并用；
- `evaluation_ref`（指向精确 Variant × Protocol 配对）与 `evaluation_attempt_ref` + `metric_result_ref`（复用已接纳评价）严格分离。

## 实现快照、状态与局部输入

多版本实现放在 `implementation/run-a/` 等子目录并逐 Run 指定 `implementation_paths`；仅一份普通 `implementation/` 时可省略。各 Run 的状态归属由 `checkpoint_paths` 声明，无状态写 `[]`。

前一 Run 的产物供后一 Run 消费时，按真实执行顺序列 Run 并在消费者写 `{"local_inputs": [{"producer_run_key": "run-a", "artifact_path": "outputs/data/run-a.csv"}]}`；生产者必须在其 `artifact_paths` 或 `checkpoint_paths` 中声明该路径，前向引用与循环会被拒绝。

## 可复用 Dataset、Environment 与 Literature 的交接

三类候选均随 `outputs/result.json` 交接，先由 Finalizer 冻结入 RM、由 RG 接纳 `TargetCommit`（Run-only 工作可不填 `attempt_key`），再由 Bundle/Reasoning 按[资源整理与正式登记](../../references/materials-and-custody.md#资源整理与正式登记)登记进 RG：
- **`dataset_candidates[]` / `environment_candidates[]`**：每项必填 `artifact_path`、`name`、`purpose`（可选 `run_key`、`attempt_key`）。
- **`literature_candidates[]`**：每项必填 `title`、`source`、`fulltext_status`（`obtained | missing | waiting_user`）与 `reading_summary`，可选 `record_ref`、`run_key`、`attempt_key`；仅 `fulltext_status == "obtained"` 时必填单个 `artifact_path`（其余两态省略或为 `null`）。独立阅读笔记通过 `retained_artifacts(role="analysis")` 交接。

已有外部持久环境/设备的直接登记按[研究导航](../../references/research-navigation.md)处理；工作区回收边界见[交接与工作区收尾](../../references/materials-and-custody.md#交接与工作区收尾)。
