---
name: target-execution
description: 实施或修订由 Bundle 启用的 Target，完成材料获取、数据整理、湿实验、文字研究或计算，并交接真实产物与评价。
---

# 实施已接纳的 Target

按 `execution_contract.measurement_contract` 执行已接纳 Target 的实验、数据/材料整理、计算、推导或写作并交接真实产物；负结果、无定论和如实失败尝试同样可能履责。

## 1. 角色、输入与输出 Union

首轮收冻结 `research_context`、`execution_contract`、`inputs/manifest.json`（可用 `read_frozen_manifest_argv` 校验）与 `rg_overview`；工作区 `inputs/` 只读、`implementation/` 存实现、`outputs/` 存产物与 `outputs/analysis/research-note.md`。

交接写入 **`outputs/result.json`**，呈互斥二选一 Union：
- **正常产出**：非空 `formal_runs`（`formal_runs: []` 拒收；支持定量或定性 `evaluations`）+ 6 角色 `retained_artifacts`（`log | analysis | data | checkpoint | environment | literature`）+ 对称三类候选（`dataset_candidates`、`environment_candidates`、`literature_candidates`）+ `notes`。
- **`semantic_barrier`**：仅当确认科学前提障碍致零 Run 可行时提交（与 `formal_runs`、`metrics` 及三类候选互斥）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围（已收回全局 RG 资产写权与资产入库） |
| :--- | :--- |
| **可读** | RG 六入口（`Human Interact` 走 `human_interaction.read`）、`research_memory.content.read`、`research_memory.creation_basis.read`、`research_memory.research_notes.read`、`agent_runtime.target_run.progress`、外配写作模型时开放的 `assistant.content.generate`、挂载目录与工作区。 |
| **可写** | `human_request.open`、`human_guidance.read` / `human_guidance.feedback`、`research_graph.quest_goal.evolve`、`agent_runtime.acquisition.request`、`effects.reconcile`。 |
| **严禁** | 严禁直接向研究图谱登记资产或问题关系；严禁直接调用研究记忆入库、阶段上下文读取或立项复制接口；严禁改写冻结输入或编造未执行结果（留存产物统一走 `outputs/result.json` 交 Finalizer）。 |

## 3. 本阶段核心科研判断（Agent 判断 vs 系统判断）

- **Agent 判断**：按科学边界拆分 `formal_runs`，在 `outputs/analysis/research-note.md` 开头写清摘要、认识、局限与新线索；声明复用或新 `baseline_forward_contract`。长任务用 `agent_runtime.target_run.progress` 增量观察，可委派原生独立子智能体按文件并行，根负责最终判断。初始 `result_schema` 是表达指导；未测量指标保留 `null`，无指标协议在 `evaluations[]` 写非空 `summary`（可选 `verdict`）或绑定核查产物，绝不把未测量填 `0`；留存路径按 6 角色列入 `retained_artifacts` 并交三类候选。**工程 vs 科学边界**：工程问题先自主排查；有真实 Run 完成即如实交卷；若零 Run 可行且系未解工程阻塞，留痕并做完独立工作后调 `human_request.open` 立即交回等待（`TechnicalBlocker` 仅系统触发）；仅确认科学前提障碍时交 `semantic_barrier`。交卷前委派原生独立子智能体核验 `outputs/result.json` 与原始输出/日志/指标语义（纯格式错直接重交）。
- **系统判断**：以冻结合同 `--check-result`（`0/1/2`）与 `Finalizer` + RG 校验键名、归属、100 条上限与互斥性并冻结入 RM/RG。

## 4. 关键路由与输出合同直链

Union 速查：`outputs/result.json` 填非空 `formal_runs` + 6 角色 `retained_artifacts` + 三类候选，或填互斥 `semantic_barrier`。
详细契约与 `gate-c` 正例见[正式工作交接](references/formal-work.md)；保存规范见[数据保存](references/data-preservation.md)；外部 MCP 故障见[故障协作与恢复](../external-mcp-recovery.md)。

## 5. 死锁红线与共享参考指针

- **求助红线**：调用 `human_request.open` 后**立即结束本回合交回等待**；恢复后沿原 `effect_id` 调 `effects.reconcile`。
- **RG 六入口**：Question、Baseline、Dataset、Environment、Literature、Human Interact；Target 重点看 `Baseline`、`Dataset`、`Environment`（冻结输入仍以 `inputs/manifest.json` 为准）。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
