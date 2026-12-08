# Bundle 契约

## 调用闭包与阶段范围

`BundleStageRunRequest` 冻结 stage request、Cycle、epoch、Bundle Run、Fence、ContextPack ref/hash、已接纳 FormalPlan、完整 `experiment_briefs` 与 `selected_evidence_bindings`、授权及资源边界。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Bundle` 阶段与同一 `cycle_focus` 原文。提示中内联的 `Mounted server materials` 首页仅显示前 8 条，存在 `next_offset` 时按 `human_interaction.read(entry_kind="materials", offset=..., limit=...)` 分页续读。

FormalPlan 中 `experiment_briefs=[]` 时由 AE 核验并跳过 Bundle；非空时进入本阶段（详情见[Plan 合同](../../plan_stage/references/contract.md#brief后继和最终交接)）。冻结科学承诺确需实质改变时，首轮可通过 `{"provider_output": {"replan_required": {"rationale": "...", "replan_basis": {...}}}}` 直接交 Reasoning 与后继 Cycle（`rationale` 必填 1..1000 非空字符，`replan_basis` 结构同批次重规划）。

## 从 Plan 到 Target 拆分与风险声明

首轮完整消费 FormalPlan 的 `answer_contract`、`coverage`、`experiment_briefs`、`notes` 与 `selected_evidence_bindings`（沿 Brief 可选的 `reuse_material_refs` 定位精确 reader，再按实际用途选入 `direct_accepted_input_asset_refs`）。

滚动拆派按独立执行、资源与复现边界组织：
- 计划与执行呈多对多关系：一份 Brief 可拆成多个 Target；多个 Brief 也可共享同一 Target；单 Target 内可含多条对照 `formal_runs` 与多个 `required_metrics`。未安排的 gap 不得造虚假 Brief 或 Target。
- 仅守 3 条系统底线：合法 Brief 映射（`experiment_keys` 非空且匹配当前 Plan）、依赖 DAG 无环（首批批级 `requires_accepted_labels` 必须为 `[]`，同批依赖仅写在候选 `depends_on_labels`；后续批次的 `requires_accepted_labels` 仅列出已通过正式 `TargetCommit` 接纳且本批每个新候选都共同依赖的标签——`SemanticBarrier` 无 Commit，严禁列入 `requires_accepted_labels`；其未启动下游依赖会自动撤回 `withdrawn`）、封口时无在途 Target。
- 每个候选必填 `risk_class=normal | high`（已授权内的本地实施、GPU、长耗时、已授权健康数据与大产物均为 `normal`；未批准的破坏性修改、受限外传、扩权、外部费用或越界为 `high`，缺失不默认 `normal`）。
- 每个候选内 `candidate.implementation_revision_ref` 为必传键，值填 `null` 或精确指纹（执行后由 `target_run_finalizer` 自动计算真实代码指纹）。

Bundle 工作台临时文件不是 Target 冻结输入：需跨轮或供 Target 正式消费的材料，必须先经 RM `assets.intake` 入库，再通过 `direct_accepted_input_asset_refs` 或任务合同正式交付。

## 方法合同、评价与 `TargetCommit`

一切科研形态统一走通用骨架 `Implementation → Run → Evaluation`（`Target × Baseline` 正交，`Baseline → Variant → VariantRun → ProtocolVersion → Evaluation → EvaluationAttempt → MetricResult`，见[研究导航](../../references/research-navigation.md#baseline复用方法实施与评价)），不论实验、数据整理、文献调研、环境搭建或推导写作均不得另造旁路；具体实测值与 `formal_runs` 留给 Target 自主实施交接。

`measurement_contract` 在 wire 端仅承载评价协议（`evaluation_protocol_lineage`、`protocol_version`、`result_schema` 三键，不再包含 `baseline_forward_contract` 与 `variant_recipe`，也不在派单时预登记 Baseline/Variant/Evaluation），并将全部领域文档编码为规范 JSON 对象字符串。所有领域文档字符串解析后**不得为空对象 `{}`**，且仅递归禁止以下 5 个系统运行路由键（大小写不敏感、`-` 视同 `_`；普通科学术语如 `image`、`adapter`、`execution`、`command`、`provider` 均允许）：`adapter_kind`、`container_image`、`execution_payload`、`provider_registry`、`runtime_binding`（`result_schema` 检查顶层键与数组元素，其余领域文档全树递归检查）：
- **`evaluation_protocol_lineage`**：评价协议谱系说明（非空规范 JSON 对象字符串）。
- **`protocol_version`**：包含 `evaluation_data`、`split`、`preprocessing`、有序 `required_metrics` 与 `optional_metrics`（二者 `metric_key` 严格互斥、严禁重叠；每项含 `metric_key` 与非空 `definition` JSON 对象字符串）、`internal_part_keys`（非空时 `aggregation` 必须为 `{"rule_ref": "...", "rule": "<JSON对象字符串>"}`，为空时 `aggregation=null`）及 `preregistered_stop_rules`（每项为 `{"rule_ref": "...", "rule": "<JSON对象字符串>"}`）；允许纯定性无指标评价（`required_metrics=[]`）。
- **`result_schema`**：保存结果参考结构（wire 端 `measurement_contract` 仅传 `evaluation_protocol_lineage`、`protocol_version`、`result_schema` 三键；`checkpoint_policy` 由装配层生成，wire 端不得传出，且不以 checkpoint 数量作门槛，实际 Baseline/Variant 归属与交接以 Target `outputs/result.json` 及 `TargetRun` / `TargetCommit` 为准）。

每个 Target 候选还支持两个完全可选的软引导字段（仅作参考，不约束 Target 实施）：
- **`reference_baseline_refs`**：可选的已有 `baseline_ref` 列表（去重，最多 32 项，每项 1..96 字符；无推荐时填 `[]`）。系统在派发 Target 时自动展开对应 Baseline 摘要与只读 reader 放入 `research_context.reference_baselines` 供参考。
- **`organization_guidance`**：完全可选的自由组织建议（字符串或 `null`，无推荐时填 `null`；系统不作结构校验、原样透传给 Target）。仅供软引导，Target 可按实测情况自由拆分、合并或调整 Run 与对照，无需声明偏离。

## 调度与继续策略

| `action` | 含义与条件 |
| :--- | :--- |
| `dispatch` | 从当前 `frontier` 一次性选出 `dispatch_allowed=true` 且无 `launch_input_errors` 的 `selected_target_refs` 并行派发；若存在 `risk_class="high"` 且 `dispatch_allowed=false` 的 Target，按 `frontier` 附带的 `human_request_command.arguments` **原样**（字段精确 `==` 匹配）调 `human_request.open` 申请授权，同时其余 `dispatch_allowed=true` Target 照常派发。 |
| `revise_strategy` | 策略未封口、`frontier` 为空、无在途或阻塞 Target 且已有 Target 均已结算时（`strategy_revision_available=true`），回原根提下一批或封口。 |
| `wait` | 等待在途工作、高风险 Target 授权、外部条件或有依据的研究暂缓。 |
| `replan_required` | 科学证据表明须修订冻结承诺时，附 `rationale` 与 `replan_basis` 交 Reasoning。 |

## 批次重规划交接与封口

`target-batch`（与首轮 `replan_required`）在确实需要改变冻结科学承诺时提交 `replan_required`（含 `rationale` 与 4 字段 `replan_basis`：`work_summary` 已实际开展工作含失败、`next_focus` 后续优先重点与如何消费既有结果、`limitations` 局限数组、`unfinished_work` 未完成义务数组）。工程排障、等人类答复、技术阻塞与真实负结果均在现有合同内如实处置，不误标为重规划。

全部 Target 结算（含正式 `TargetCommit` 与零 Commit 的 `SemanticBarrier`）后，完成资源整理并按需做只读审阅，以 `action="propose_targets"`、`candidates=[]`、`strategy_complete=true` 及非空汇总 `notes`（`synthesis_pending` 封口回合强检非空）封口；`BundleReport` 由 Daemon 按已结算 Target 列行确定性组装（若出现 `SemanticBarrier` 且 Bundle 选择以 `propose_targets(strategy_complete=true)` 封口而非提交 `action="replan_required"`，`BundleReport.disposition` 记为 `"realized"` 并保留 `semantic_barrier`/`withdrawn` 逐项结果交 Reasoning；提交 `action="replan_required"` 则记为 `"replan_required"` 并附 `replan_synthesis`），AE 核验后生成 `StageCommit`。

<!-- gate-c: bundle -->
```json
{
  "provider_output": {
    "target_plan": {
      "initial_strategy_update": {
        "notes": "Dispatch one initial target covering __experiment__.",
        "candidates": [
          {
            "candidate": {
              "local_label": "target-1",
              "experiment_keys": ["__experiment__"],
              "implementation_revision_ref": null,
              "code_changed": false,
              "routes": [
                {
                  "route_ref": "route-main",
                  "known_external_operation_refs": []
                }
              ],
              "depends_on_labels": [],
              "direct_accepted_input_asset_refs": []
            },
            "measurement_contract": {
              "evaluation_protocol_lineage": "{\"origin\":\"initial\"}",
              "protocol_version": {
                "evaluation_data": "{\"dataset\":\"demo\"}",
                "split": "{\"name\":\"val\"}",
                "preprocessing": "{\"norm\":\"standard\"}",
                "required_metrics": [
                  {
                    "metric_key": "accuracy",
                    "definition": "{\"higher_is_better\":true}"
                  }
                ],
                "optional_metrics": [],
                "internal_part_keys": [],
                "aggregation": null,
                "preregistered_stop_rules": []
              },
              "result_schema": "{\"type\":\"object\"}"
            },
            "risk_class": "normal",
            "reference_baseline_refs": [],
            "organization_guidance": null
          }
        ],
        "requires_accepted_labels": [],
        "strategy_complete": false
      }
    }
  }
}
```
