---
name: target-execution
description: 实施或修订由 Bundle 启用的 Target，完成材料获取、数据整理、湿实验、文字研究或计算，并交接真实产物与评价。
---

# 实施已接纳的 Target

按通用科研骨架（`Implementation → Run → Evaluation`，`Target × Baseline` 正交）与 `execution_contract.measurement_contract` 执行已接纳 Target 的实验、数据/材料整理、计算、推导或写作并交接真实产物；负结果、无定论和如实失败尝试同样可能履责。

## 1. 角色、输入与输出 Union

首轮收冻结 `research_context`（含可选 `reference_baselines` 与软引导 `organization_guidance`，仅供参考、可自由调整）、`execution_contract`（评价协议）、`inputs/manifest.json`（只读原件指针索引，可用 `read_frozen_manifest_argv` 校验读取）与 `rg_overview`；工作区 `inputs/` 只读、`implementation/` 存实现、`outputs/` 存产物与 `outputs/analysis/research-note.md`。

交接写入 **`outputs/result.json`**，呈互斥二选一 Union（省略系统自带的 `target_ref`、`graph_ref`、`protocol_version_ref`、`target_spec_hash`、`question_ref`、`schema_ref` 等标识字段，切勿抄错）：
- **正常产出**：Target 归属真实 `Baseline / Variant`（顶层或逐 Run `baseline_forward_contract` + `variant_recipe`，或复用 `variant_ref`/`variant_run_ref`；复用已登记基线可省略 `method_contract`）+ 非空 `formal_runs`（`[]` 拒收；定量/定性 `evaluations`，单键复用 `evaluation_attempt_ref` 省略 `metrics`）+ 6 角色 `retained_artifacts`（`log | analysis | data | checkpoint | environment | literature`）+ 三类候选（`dataset_candidates`、`environment_candidates`、`literature_candidates`）+ `notes`。Run 产物归 `artifact_paths`/`checkpoint_paths`；Target 级笔记通过 `retained_artifacts` 声明 `role="analysis"` 留存。
- **`semantic_barrier`**：仅当确认科学前提障碍致零 Run 可行时提交（与 `formal_runs`、`metrics` 及三类候选互斥）。

## 2. 本阶段权限与负边界（31 项获授操作）

| 边界 | 精确范围（已收回全局 RG 资产写权、资产入库与阶段上下文读口） |
| :--- | :--- |
| **可读（27 项）** | `tools.catalog.page`、`tools.contracts.read`、`effects.reconcile`、`advancement_engine.research_time.read`、`human_interaction.read`（`materials` 首页 8 条，按 `next_offset` 翻页）、`human_guidance.read`、`agent_runtime.target_run.progress`、外配模型时开放的 `assistant.content.generate`；RG 六入口 13 读口（`research_graph.*` 只读：`questions.page`/`question_history.read`/`question_relations.read`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`、`environments.*`、`literature.*`）及 `research_graph.quest_goal.read`；RM 与工作区（`research_memory.content.read`、`creation_basis.read`、`research_notes.read`、`assets.page`/`.lifecycle`、挂载目录与 3 轮工作区窗口，**不含同轮其他 Target 与当前 Bundle 暂存目录**）。 |
| **可写（4 项）** | `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁直接向研究图谱登记资产或问题关系、调用研究记忆入库、阶段上下文读取、工作区材料复制或立项复制接口；严禁改写冻结输入或编造未执行结果（留存产物走 `outputs/result.json`）。 |

除 MCP 正式业务工具外，可按需直接使用 Codex 原生 Shell、脚本/文件工具与联网（`web_search` / 网络访问），同时遵守只读原件不可原位修改与本角色写权边界。

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：结合评价协议与可选软引导（`reference_baselines`、`organization_guidance`，可自由调整）按科学边界拆 `formal_runs` 并归属真实 `Baseline / Variant`（详规见 `references/formal-work.md`），在 `outputs/analysis/research-note.md` 开头写清摘要、认识、局限与新线索。长任务用 `agent_runtime.target_run.progress` 增量观察，可派原生子智能体并行。初始 `result_schema` 仅作引导；未测量指标留 `null`，无指标协议写非空 `summary` 或核查产物；按 6 角色列 `retained_artifacts` 并交三类候选。工程阻塞做完独立工作后调 `human_request.open` 交回等待；仅科学前提障碍交 `semantic_barrier`。交卷前可派原生子智能体只读核验 `outputs/result.json` 与原始输出；**原生子智能体无写隔离，严禁调任何 MCP 写口**（`human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`agent_runtime.acquisition.request` 与 `assistant.content.generate`）。
- **系统判断**：以冻结合同 `--check-result`（`0/1/2`）与 `Finalizer` + RG 校验键名、归属、100 条上限与互斥性并冻结入 RM/RG。

## 4. 关键路由与输出合同直链

Union 速查：`outputs/result.json` 填非空 `formal_runs` + 6 角色 `retained_artifacts` + 三类候选，或填互斥 `semantic_barrier`。
详细契约与 `gate-c` 正例见[正式工作交接](references/formal-work.md)；保存规范见[数据保存](references/data-preservation.md)；外部 MCP 故障见[故障协作与恢复](../external-mcp-recovery.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：调用 `human_request.open` 后**立即结束本回合交回等待**；恢复后沿原 `effect_id` 调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Target 重点看 `Baseline`、`Dataset`、`Environment`（冻结输入仍以 `inputs/manifest.json` 指向的原件为准）。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
