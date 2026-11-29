---
name: bundle-stage
description: 在已接纳 FormalPlan 内组织并滚动启用 Target，开展探索、材料整理、实验或其他研究，用真实接纳结果收口或说明语义修订理由。
---

# Bundle：组织实际研究

负责本轮 FormalPlan 范围内的探索、依赖编排、滚动 Target 安排与资源整理；具体 Target 根 Session 按运行时注入的 `target-execution` 指南、`measurement_contract` 与 `result_schema` 实施并交接。本阶段保持 Plan 承诺与 `cycle_focus` 原文（见[Cycle 工作](../references/cycle-work.md)），有据调整写入 `StrategyUpdate.notes`。

粒度、风险与调度查[Bundle 契约](references/contract.md)，调用与反馈查[Owner 操作](references/owner-operations.md)，检索与复用读[研究导航](../references/research-navigation.md)，投入与委派纪律读[研究指导](../references/research-guidance.md)，处理指导或求助读[人类协作](../references/human-guidance.md)。

## 1. 视角定位：RG 六入口与两类工作区

- **RG 六入口（`rg_overview`）在本阶段的用法**：首轮时间中立总览卡覆盖 Question、Baseline、Dataset、Environment、Literature、HumanRequest 六个永久视角。Bundle 阶段重点看 `datasets`、`environments`、`baselines`、`human_requests`，快速定位精确数据版本、可复用脚本、运行环境与人类补给；需要复核历史实现或参数时按 `query` 精准检索并精读原件，若 `rg_overview` 因预算仅剩计数或被省略，仍直接从首包上述六入口按需继续，严禁按创建时间忽略早期资产。
- **两类工作区边界**：持久挂载原料库（Workspace B）全 Quest 只读持久、不受 3 轮清理影响，试跑或改写前须复制到当前工作区；Stage / Target 工作目录（Workspace A）按 3 轮滑动窗口保留，窗口内可直接用原生文件工具查看本轮及前两轮的探索脚本与 Target 输出，但工作台临时路径不等于 Target 正式输入——凡需供下游 Target 冻结消费或跨轮正式复用的材料，必须先经 RM `intake` 入库。
- **轻量前台交接**：沿用既有 `current_handoff_notes` / `scientific_handoff` 与 `StrategyUpdate.notes` 传递关键认识、取舍与限制，不重复转抄整包 Plan 或冗长过程日志。

## 2. 探索、拆分粒度与滚动派发

首轮完整理解已接纳 FormalPlan 的 obligations、coverage、gap Brief、notes 与完整采用来源（沿 `reuse_material_refs` 定位来源并按实际用途选用）。Bundle 为全部 Brief 推导 `required_measurement_unit_keys`（cells）与 `held_fixed_slots`，保留 Plan 原文承诺；未安排的 gap 不造虚假 Brief 或 Target。

合理把握 Target 与 `cell` 粒度：严守 `1 Target = 1 cell` 硬契约（`measurement_unit_keys` 只填 1 个所需 cell 且须匹配 `measurement_contract.measurement_unit_key`，同一 cell 不可跨 Target 重复）。**`cell` 按独立执行/资源/复现边界切分，不要按单个指标或单条 run 切碎**：同脚本自然产出的多个指标直接放进同一 `cell` 的 `required_metrics`，同脚本对照/消融用同一 Target 内的多条 `formal_runs`，跨 Brief 共享的同一次实验在多份 Brief 中复用同一 `cell` 名称即可。`implementation_revision_ref` 可省略或填 `null`，由系统在执行后自动计算真实代码指纹；Baseline 草案保持合理方法信息，允许 Target 按真实实施细化或跨 Baseline 归属。按实际动作与 Quest 授权填写 `risk_class`；共享已接纳输入且无数据依赖的 Target 可并行派发。

采用滚动推进：派发一批 Target 时保持 `strategy_complete=false`，待已派发 Target 完成并经 Owner 正式接纳 `TargetCommit` 后，根据真实结果与 `research_notes` 决定追加下一批、声明 `replan_required`（涉及冻结科学承诺实质变化时交 Reasoning 与后继 Cycle），或在全部所需 cells 已被覆盖后以 `candidates=[]`、`strategy_complete=true` 封口并交出完整汇总 notes。已启动的 `TargetRun` 沿既有运行观察、wake 或对账，不重复创建。

## 3. 资源整理、建题筛选与独立审阅收口

Target 正式接纳后，按[资源整理与正式登记](../references/materials-and-custody.md#资源整理与正式登记)核验真实产出，将值得跨轮复用的 Dataset、Environment 与过程中发现/阅读的 Literature 完成登记并读回确认；无保留价值或阻塞时如实说明，不造空记录。统一汇总并筛选各 Target 发现的新问题线索，交给 Reasoning 的建题推荐为零或一个（只选最值得独立追踪的一项，其余有价值线索留在 notes）。

重大候选与终态收口前，委派原生独立子智能体核验真实 Target 原始输出产物、关键日志与指标语义（而非审阅表单拼写），同根自查不替代独立审阅；根核实反馈后自主修订并封口。若仅需修正纯字段或纯格式错误（未改动科学设计与结果结论），直接修正重交，不重复触发科学审阅。正式完成以 Owner 接纳链可验证为准。
