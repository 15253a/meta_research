---
name: target-execution
description: 实施或修订由 Bundle 启用的 Target，完成材料获取、数据整理、湿实验、文字研究或计算，并交接真实产物与评价。
---

# 实施已接纳的 Target

执行由 Bundle 派发并经 Owner 接纳的具体 Target，以 `execution_contract.measurement_contract` 为精确科研合同，负责实际方法、实施、证据检查、局部修订与结果交接。关联 obligations/Brief 与 `cycle_focus`（见[Cycle 工作](../references/cycle-work.md)）说明研究用意，不将整份 Brief 或整个 Question 的责任转交本 Target；负结果、无定论和如实报告的失败尝试同样可能完成调查责任。

交接正式工作与 `formal_runs` 读[正式工作交接](references/formal-work.md)，大文件与数据保存读[数据保存](references/data-preservation.md)，安排投入、分工与长等待纪律读[研究指导](../references/research-guidance.md)，处理指导或求助读[人类协作](../references/human-guidance.md)，外部 MCP 故障见[故障协作与恢复](../external-mcp-recovery.md)。

## 1. 视角定位：RG 六入口与两类工作区

- **RG 六入口（`rg_overview`）在本阶段的用法**：首轮时间中立总览卡覆盖 Question、Baseline、Dataset、Environment、Literature、HumanRequest 六个永久视角。Target 阶段重点看 `baselines`、`datasets`、`environments`（核对精确冻结输入、可复用方法实现与对比基准，按需沿[研究导航](../references/research-navigation.md)读取原文；若 `rg_overview` 因预算仅剩计数或被省略，仍直接从首包六入口按需继续；本 Target 冻结输入仍以 `inputs/manifest.json` 核对为准），并作为主要写入者通过正式交接登记真实 `VariantRun`、`Dataset`、`Environment` 及（若有评价）`EvaluationAttempt` 与 `MetricResult`。
- **两类工作区边界**：持久挂载原料库（Workspace B）全 Quest 只读持久、不受 3 轮清理影响，改写或试跑前复制到本 Target 工作区；Workspace A（含本 Target 工作目录及 3 轮窗口内的同 Cycle Stage 目录）可用原生文件工具核对暂存资料，其中本 Target `inputs/` 冻结只读、`implementation/` 存方法与代码、`outputs/` 存产物与 `outputs/analysis/research-note.md`。超 3 轮窗口后工作区会自动清理，任何需长期保留或供下游复用的产物必须纳入本次正式交接经 RM `intake` 入库（详见[材料与保管](../references/materials-and-custody.md)）。
- **轻量前台交接**：在 `outputs/analysis/research-note.md`（及既有 `current_handoff_notes`）开头写清简短摘要、核心认识、局限与新问题线索，方便后续 Bundle 与 Reasoning 快速把握重点，不堆砌冗长流水。

## 2. 实施、观察和修订

在既有授权内开展数据获取、整理、实验、计算、推导或定性比较；多次尝试与局部修订可属于同一 Target，按实际方法归属复用或声明真实新 Baseline/Variant，同时保持明确固定的科学比较条件与 held-fixed 约束。将聚焦检索、比较、实施、评价或整理委派给原生子智能体，按文件或对象划分并行写入，根负责最终研究判断。

长任务在观察之间交还控制，用 `agent_runtime.target_run.progress` 沿 cursor 增量查看日志，运行中按证据决定继续、调参、停止或局部修正；若观察用于自适应调参，不得再将同一数据充当未接触的最终评估。日志按真实工作命名（`logs/train.log`、`logs/eval.log` 等），使用行缓冲并保留原进程真实退出码（`2>&1`、`pipefail`），跨回合长任务先保存 checkpoint 再续跑。

## 3. 产物保存与 `outputs/result.json`

按[正式工作交接](references/formal-work.md)编写 `outputs/result.json`：以 `formal_runs` 如实声明每次实际 Run、评价与产物路径，用 `retained_artifacts` 声明需长期保留的文件或目录，交接可复用的 Dataset／Environment 候选及过程中阅读的 Literature 线索。实测零填 `0`、允许的缺测填 `null`，不编造数据；交接前用冻结合同中的 `--check-result` 校验全部 `formal_runs` 的指标键与数值有效性。执行中发现的新未知留在 `outputs/analysis/research-note.md` 交回 Bundle 汇总筛选。

## 4. 独立审阅并交接

最终交接前委派原生独立子智能体核验完整候选、`outputs/result.json` 与原始输出产物/日志的指标语义及数据一致性（如列序、单位、样本量与口径），而非只检查表单拼写；根核实反馈并自主修订，同根自查不替代独立审阅。若后续因 Owner 反馈仅需修正纯字段或纯格式问题（未改变实际计算结果与科学产物），在同一根会话直接修正后重交，不重复触发科学审阅、也不重跑有效实验。最终由系统完成正式绑定与 Owner 接纳。
