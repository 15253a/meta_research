---
name: target-execution
description: 实施或修订由 Bundle 启用的 Target，完成材料获取、数据整理、湿实验、文字研究、仿真器/基础架构或计算，并交接真实产物与评价。
---

# 实施已接纳的 Target

按通用科研骨架（`Implementation → Run → Evaluation`，`Target × Baseline` 正交）与 `execution_contract.evaluation_protocol`（兼容 `measurement_contract`）执行已接纳 Target 的实验、数据/材料整理、环境搭建、文献调研、推导或写作并交接真实产物；负结果、无定论和如实失败尝试（含 `status="failed"` Run-only）同样可能履责。

## 1. 角色、输入与 3 选 1 互斥交卷

首轮收冻结 `research_context`（含可选 `reference_baselines` 名片与软引导 `guidance`）、`execution_contract`（评测协议）、`inputs/manifest.json`（只读原件指针，可用 `read_frozen_manifest_argv` 校验读取；`M1`/`linked_local` 原地只读直透）与 `rg_overview`；工作区 `inputs/` 只读、`implementation/` 存干净实现、`outputs/` 存产物与 `outputs/analysis/research-note.md`。

交接写入 **`outputs/result.json`**，呈**顶层 3 选 1 互斥骨架**（严禁抄入系统字段如 `target_ref`、`schema_ref`、`origin` 等）：
1. **正常产出（committed）**：`{baseline?, runs[], retained_artifacts?[{path, role}], candidates?{datasets?, environments?, literature?}, notes}`。
   - `baseline` 通用化：`{key, version="v1", description}`、`baseline_ref` 或 `{key, version}`；逐 Run 省略继承顶层、给值整体替换、显式 `null` 建 Target 作用域轻量锚点。
   - `runs[]`：1..100 项，无实体文件可写 `implementation_paths: []`；`evaluations[]` 定性核查可省 `metrics`（系统补 `{}`），定量保留原始精度与尾零；内部 `attempt_key` 由系统按序派生（勿手写）。
   - `candidates`：`datasets[]`/`environments[]` 必填 `{path, summary}`，可选 `source_dataset_refs`/`source_environment_refs`（0..64 个同类型短号，严禁 `name` 与 `"$D1"` 互引）、`semantic_key`、`processing`；`literature[]` 必填 `{summary, fulltext_status: "obtained"|"abstract_only"|"missing"}`，仅 `obtained` 时填单个 `path`。
2. **科学障碍（`semantic_barrier`）**：科学/数据/方法前提硬障碍致不可推进时提交。
3. **Agent 技术障碍（`technical_blocker`）**：研究任务技术/环境障碍时提交。两者共用 5 键 `{reason, attempted_work, evidence_refs?, artifact_paths?, required_changes?}`，可附可选 `retained_artifacts` 与 `notes`；**严禁填写 `origin`**（系统固定标 `"agent"`）。

## 2. 本阶段权限与负边界

| 边界 | 精确范围 |
| :--- | :--- |
| **只读** | 目录/契约查询、`effects.reconcile`、科研时间、人类材料与指导、Target 进度与外配辅助生成；RG 六入口只读（`questions.*`、`baselines.*`、`formal_results.read`/`target_formal_results.read`、`datasets.*`、`environments.*`、`literature.*`、`quest_goal.read`）；RM 与工作区只读（`content.read`、`creation_basis.read`、`research_notes.read`、`assets.*`、挂载目录与 3 轮工作区窗口）。 |
| **可写** | `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`agent_runtime.acquisition.request`。 |
| **严禁** | 严禁直接写 RG 资产或入库；严禁改写冻结输入；严禁在 `outputs/result.json` 写 `origin`、`name`（候选）、`formal_` 旧字段或命中忽略集的 `implementation/` 路径。 |

除 MCP 正式业务工具外，可按需使用原生 Shell、脚本/文件工具与联网（`web_search`），同时遵守只读原件不可原位修改；时间预算仅为 Appetite 软估计，高价值线索可经 `human_request.open` 申请加时。

## 3. Agent 判断 vs 系统判断

- **Agent 判断**：结合 `evaluation_protocol` 自主拆分 `runs` 并归属 `baseline`/`variant`；仿真器/基础架构任务中，`implementation/` 只留干净源码与构建脚本（交卷前清理临时编译垃圾），可复用的运行环境或编译成品申报为 **`Environment` 候选 `E1`** 转正持久化，避免 3 轮 GC 后丢失；超大规模外部框架优先走 `M1`/`linked_local`。交卷前可用原生子智能体只读核验原始输出（**子智能体严禁调 MCP 写口**）。
- **系统判断**：`--check-result` 做非短路全量自检（`0/1/2`，不计正式拒收，忽略集仅输出本地聚合计数且不落库）；Finalizer 自动忽略 `implementation/` 任意深度 8 项忽略集并放行非 `result` 的 `0o400` 只读硬链；RG 在线验真 `candidates` 的 `source_*_refs`（不存在与跨 Quest 同构 `reference.invalid`）；障碍+缺字段并存时单次正式拒收退修（上限 8），保留工位产物。

## 4. 关键路由与共享参考

详细契约与 `gate-c` 正例见[正式工作交接](references/formal-work.md)；保存与仿真器分工规范见[数据保存](references/data-preservation.md)；外部 MCP 故障见[故障协作与恢复](../external-mcp-recovery.md)。

- **求助红线**：调用 `human_request.open` 后**立即结束本回合交回等待**；恢复后沿原 `effect_id` 调 `effects.reconcile`。
- **共享参考**：[研究导航](../references/research-navigation.md) · [研究指导](../references/research-guidance.md) · [人类协作](../references/human-guidance.md) · [Cycle 工作](../references/cycle-work.md) · [材料与保管](../references/materials-and-custody.md)
