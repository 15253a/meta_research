# 正式工作交接

Bundle 派发 Target 时仅冻结评价协议（`measurement_contract`），并可在 `research_context` 中附带可选的 `reference_baselines`（RG 展开的参考基线摘要与只读 reader）与 `organization_guidance`（自由组织建议）；这两项**仅供软引导**，Target 可按实测与科研判断自由拆分、合并或调整 Run，无需声明偏离。真实的 `Baseline / Variant` 归属由 Target 在 `outputs/result.json` 中按实际执行声明。

Target 统一在 `outputs/result.json` 交接工作，呈现互斥二选一结构：
- **正常产出分支**：可选顶层 `baseline_forward_contract` + 非空 `formal_runs`（`formal_runs: []` 或 `null` 均被拒收）+ 可选 `retained_artifacts` + 对称三类候选（`dataset_candidates`、`environment_candidates`、`literature_candidates`）。
- **科学障碍分支（`semantic_barrier`）**：仅当确认存在科学前提障碍导致零 Run 可行时提交 `{ "semantic_barrier": { "reason": "...", "attempted_work": "...", "evidence_refs": [...], "required_changes": [...] } }`，与 `formal_runs`、`metrics` 及三类候选严格互斥。

## 实际 Run、评价（含定性）与留存角色

`formal_runs` 为非空列表（最多 **100** 项，含未实施状态，且**至少包含 1 条 `status` 为 `executed` 或 `failed` 的 Run**——全为 `blocked | cancelled | not_executed` 会被拒收，除非改交互斥的 `semantic_barrier`）；每个 Run 内 `evaluations`（注意用复数 `evaluations`）最多 **100** 项；`run_key` 与各 Run 内 `attempt_key` 唯一、非空且不超过 128 字符。状态为 `executed | failed | blocked | cancelled | not_executed`，未评价 Run 填 `evaluations: []`，失败评价不补造 `MetricResult`。`outputs/result.json` 可选填 `notes` 总结本 Target 说明，且应省略系统自动附带的标识字段（`target_ref`、`target_run_ref`、`root_session_ref`、`graph_ref`、`question_ref`、`target_spec_hash`、`protocol_version_ref`、`schema_ref` 等）。

支持**非数值定性评价**：当冻结 Protocol 允许空指标（`required_metric_keys: []`）且评价 `status="executed"`、`metrics: {}` 时，必须提供以下任一实质依据（裸 `metrics: {}` 无结论无产物将被拒收）：
1. 非空 `summary`（1..4000 字符，可附可选 `verdict` 1..128 字符）；或
2. 该评价自身 `artifact_paths` 绑定了非空的核查产物（角色属于 `analysis | data | environment | literature | log`，不含 Target 整体说明文件）。

Target 整体说明保留在 `outputs/analysis/research-note.md`。常规产物目录包括 `logs/`、`outputs/analysis/`、`outputs/data/`、`outputs/checkpoints/`、`outputs/environments/`、`outputs/literature/`；需要覆盖默认角色、选入其他工作区路径，或将独立 Target 级阅读笔记/综合说明留存为 Target 级产物时，声明 `retained_artifacts`（每项仅含 `relative_path` 与 `role`，避开 `inputs/`、`handoff/`、`implementation/` 与 `outputs/result.json`）：
- **6 种用户留存角色**：`log | analysis | data | checkpoint | environment | literature`。
- **归属规则**：非说明类的 `data`、`environment`、`literature`、`checkpoint` 与未显式声明的 `analysis` 产物须在 `formal_runs[*].artifact_paths` / `checkpoint_paths`（或评价 `artifact_paths`）中指明实际生产者；在 `retained_artifacts` 中显式声明单个文件路径且 `role="analysis"` 的独立 Target 级阅读笔记/综合分析可作为 Target 级产物留存，无需硬挂单条 Run（含其他未归属产物的混合目录不能以此豁免，且若同时作为三类可复用候选的 `artifact_path`，仍须挂入生产者 Run/Evaluation）。

交卷前直接执行冻结合同中的 `read_frozen_manifest_argv`（如有）与 `execution_contract.result_draft_check.argv`（在 Target 工作目录运行）：
- **退出码 `0`**：合法（`keys_match` / `no_completed_assessment` / `semantic_barrier`）。
- **退出码 `1`**：`declaration_invalid`（含 JSON 格式、产物归属缺口或声明非法）、`metric_key_mismatch`、`metric_value_invalid` 或 `copied_identity_mismatch` —— 在同根修正后重测。
- **退出码 `2`**：`draft_unreadable`（无法读取 `outputs/result.json`）、命令行参数错误或 `status="requires_owner_verification"`（外部 `evaluation_ref`）；前两者在同根修正后重测，若确认是有效外部协议返回 `requires_owner_verification` 则保留原声明直接交由 Owner 核验。

<!-- gate-c: target -->
```json
{
  "baseline_forward_contract": {
    "method_key": "qualitative-literature-audit",
    "method_version": "v1",
    "method_contract": {
      "procedure": "Verify primary paper scope boundary and check for conflicting results."
    }
  },
  "formal_runs": [
    {
      "run_key": "lit-audit-1",
      "variant_recipe": {
        "scope": "primary-paper-check"
      },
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

Target 对每条 Run 负责真实的 `Baseline / Variant` 归属（Bundle 不再预登记 Baseline/Variant）。Run 可选 `variant_ref`、`baseline_forward_contract`、`variant_recipe`、`variant_run_ref`、`input_refs`、`local_inputs`、`implementation_paths`、`checkpoint_paths`、`checkpoint_role_refs`、`checkpoint_version_refs`、`artifact_paths`：
- **三种合法归属写法**（每条 Run 须明确其一）：
  1. **顶层共享 `baseline_forward_contract` + 逐 Run `variant_recipe`**：多条消融/对照 Run 属于同一 Baseline 时，把 `baseline_forward_contract` 放在 `outputs/result.json` 顶层即可，避免在每条 Run 中重复抄写；单条 Run 仍可声明自己的 `baseline_forward_contract` 覆盖顶层默认值；
  2. **逐 Run `baseline_forward_contract` + `variant_recipe`**：单条 Run 独立声明其所属 Baseline 与变体配方；
  3. **直接复用既有 `variant_ref` 或 `variant_run_ref`**：复用精确 Variant 或已执行的 VariantRun，且不可与 `baseline_forward_contract` / `variant_recipe` 并用。
- **复用已登记 Baseline 可省略 `method_contract`**：声明新方法版本时填写 `{"method_key": "...", "method_version": "...", "method_contract": {...}}`；若复用当前 Quest 中已登记的 `baseline_ref`（`{"baseline_ref": "..."}`）或已登记的 `(method_key, method_version)`（`{"method_key": "...", "method_version": "..."}`），**可直接省略 `method_contract`**，系统自动绑定已登记的方法合同（若显式传入 `method_contract`，则须与已登记内容完全一致）。
- **复用已接纳评价（单键 `evaluation_attempt_ref` 省略 `metrics`）**：`evaluation_ref`（指向精确 Variant × Protocol 配对）与 `evaluation_attempt_ref`（复用已接纳的历史评价尝试）严格分离。通过 `evaluation_attempt_ref` 复用已接纳评价时，**建议直接省略 `metrics`**——系统单键自动从 RG 回填已接纳的 `metrics`、`metric_result_ref`、`variant_run_ref` 与 `evaluation_ref`；若显式传入 `metrics`，则必须与历史已接纳的 `MetricResult` 规范等价，否则 RG 以 `target_formal_reused_evaluation_invalid` 拒收。

## 实现快照、状态与局部输入

多版本实现放在 `implementation/run-a/` 等子目录并逐 Run 指定 `implementation_paths`；仅一份普通 `implementation/` 时可省略。各 Run 的状态归属由 `checkpoint_paths` 声明，无状态写 `[]`。

前一 Run 的产物供后一 Run 消费时，按真实执行顺序列 Run 并在消费者写 `{"local_inputs": [{"producer_run_key": "run-a", "artifact_path": "outputs/data/run-a.csv"}]}`；生产者必须在其 `artifact_paths` 或 `checkpoint_paths` 中声明该路径，前向引用与循环会被拒绝。

## 可复用 Dataset、Environment 与 Literature 的交接

三类候选均随 `outputs/result.json` 交接，先由 Finalizer 冻结入 RM、由 RG 接纳 `TargetCommit`（Run-only 工作可不填 `attempt_key`），再由 Bundle/Reasoning 按[资源整理与正式登记](../../references/materials-and-custody.md#资源整理与正式登记)登记进 RG。**系统不读取候选上的 `run_key` / `attempt_key` 字段**，而是按 `artifact_path` 反查 `formal_runs[*].artifact_paths` / `checkpoint_paths` / 评价 `artifact_paths`（`environment_candidates` 亦支持 `implementation_paths`）并强检 manifest 角色白名单：
- **`dataset_candidates[]`**：每项必填 `artifact_path`、`name`、`purpose`（对应资产角色须为 `data | analysis`，且须挂入生产者 Run/Evaluation）。
- **`environment_candidates[]`**：每项必填 `artifact_path`、`name`、`purpose`（对应资产角色须为 `environment | data | analysis | implementation | checkpoint | log`，且须挂入生产者 Run/Evaluation）。
- **`literature_candidates[]`**：每项必填 `title`、`source`、`fulltext_status`（`obtained | missing | waiting_user`）与 `reading_summary`，可选 `record_ref`；仅 `fulltext_status == "obtained"` 时必填单个 `artifact_path`（其余两态省略或为 `null`，对应资产角色须为 `literature | analysis` 且须挂入生产者 Run/Evaluation）。独立 Target 级阅读笔记（非文献全文候选）通过在 `retained_artifacts` 显式声明 `role="analysis"` 交接。

已有外部持久环境/设备的直接登记按[研究导航](../../references/research-navigation.md)处理；工作区回收边界见[交接与工作区收尾](../../references/materials-and-custody.md#交接与工作区收尾)。
