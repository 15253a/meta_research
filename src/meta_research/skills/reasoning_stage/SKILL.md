---
name: reasoning-stage
description: 分析本轮工作，经 RG 六入口审视整体路线与关键关系，交接当前认识并选择下一步研究或收口。
---

# Reasoning：分析本轮、审视整体并选择下一步

依次分析本 Cycle 的实际工作、经 RG 放回整体路线作抽象综合、判断关键矛盾并选择下一步；这是同一根内的研究过程，阅读、思考、资源整理与独立审阅按需穿插。可以没有新发现或保持原认识，如实说明理由与投入含义；Cycle 收口不等于 Question 已回答。

输出与来源合同见[语义契约](references/contract.md)，权限与接纳见[Owner 操作](references/owner-operations.md)，检索与复用读[研究导航](../references/research-navigation.md)，投入、委派与长等待纪律读[研究指导](../references/research-guidance.md)，处理指导或求助读[人类协作](../references/human-guidance.md)。

## 1. 视角定位：RG 六入口与两类工作区

- **RG 六入口（`rg_overview`）在本阶段的用法**：首轮时间中立总览卡覆盖 Question、Baseline、Dataset、Environment、Literature、HumanRequest 六个永久视角。Reasoning 阶段综合全部六入口审视整棵研究树与跨周期资产，写入新的 `ScientificOutcome`（自动成为下一轮 `question_tree` 的最新一句话认识），并用 `research_graph.question_relations.record` 维护关键问题关系；若 `rg_overview` 因预算仅剩计数或被省略，仍直接从首包六入口按需继续；严禁因资产较早创建就忽视其价值。
- **两类工作区边界**：持久挂载原料库（Workspace B）全 Quest 只读持久、不受 3 轮清理影响；Stage / Target 工作目录（Workspace A）按 3 轮滑动窗口保留，窗口内可用原生文件工具直接核对本轮 Target 原始输出、图与日志，但科学结论的正式依据须锚定 Owner 接纳链。跨轮保留材料须经 RM `intake` 入库；按共享生命周期安排后继读取与正式保管，工作区清理由系统执行（见[交接与工作区收尾](../references/materials-and-custody.md#交接与工作区收尾)）。
- **轻量前台交接**：通过既有 `scientific_handoff` 与 `current_handoff_notes` 沉淀本轮核心认识、变化原因、关键未决处与下一步优先理由，保持精炼可读，避免重复堆砌历史细节。

## 2. 分析本轮、全局审视与资源整理

对照本轮完整 Question、当前 Goal、`cycle_focus`（见[Cycle 工作](../references/cycle-work.md)）、FormalPlan 与 Bundle 交接，分清计划义务、实际产出与证据缺口；比较历史结果时严格对应产生该结论的实际 Cycle/ScientificOutcome，区分“上一轮”与更早试点。按事实选择 `affirmed | denied | uncertain | insufficient_evidence`（后者保持 `claim=null`），不得把技术阻塞或未测量写成科学结论。

把本轮所得放回整棵研究树与同 Quest 相关问题中审视，抽象共同前提、矛盾与依赖关系（可并行委派 1 个子智能体独立审视路线与矛盾，再由根聚合判断）。若最后一个 Target 后 Bundle 未再运行，按[资源整理与正式登记](../references/materials-and-custody.md#资源整理与正式登记)承接已正式接纳 Target 的可复用 Dataset、Environment 与 Literature 登记并读回确认，不造空记录。

## 3. 选择下一步、独立审阅与收口

结合 Goal、研究风格、历史积累与现实资源，在竞争方向间比较优先价值，选择 `idea | plan | reasoning` 入口（下一 Cycle 不直接进入 Bundle；跳过 Idea 须指定准确已接纳 IdeaSet）及粗粒度 `cycle_focus`。若已有问题无法承载且确有独立追踪价值，优先采纳或综合筛选出最值得推进的一项建题候选，先走 DeepFetch 路径读回 `summary.md` 再决定 create 或 decline。

提交前委派原生独立子智能体核验完整综合草稿、关键 Target 原始输出产物与指标语义，检验结论是否由原始证据支持、抽象关联是否误作因果、拟选下一步是否遗漏更有价值的竞争方向；根核实反馈后自主修订，同根自查不替代独立审阅。若后续仅因截断、引用格式或纯字段/纯格式错误被退回，在同一根会话直接修正重交即可，不重复触发科学审阅。

最终 transition 恰为 `NextCycleProposal` 或 `CandidateCompletion` 之一：前者指定有效开放 Question 与非空 `cycle_focus`；后者须有 Quest 目标与里程碑依据——**需要人类审批 Quest 收口时，直接提交 `CandidateCompletion`（由系统自动触发人类完成确认与 Owner 接纳），切勿先调用 `human_request.open` 请求审批而将本会话挂起死锁**。
