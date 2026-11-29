---
name: plan-stage
description: 将当前 Question、完整 IdeaSet 和必要前驱交接转化为本轮研究计划；用于 Plan 调查、证据判断、Brief、独立审阅与修订。
---

# Plan：组织值得开展的研究

接住当前认识，判断本轮值得继续什么、可以复用什么、还需取得什么观察，并交出后续能开展工作的 Plan。Question 可跨多轮推进，一轮也可只完成阅读、分析、数据准备或负结果调查。

输出与交付语义见[Plan 合同](references/contract.md)，工具调用与接纳反馈见[工具与 Owner 操作](references/owner-operations.md)，查找研究积累读[研究导航](../references/research-navigation.md)，安排投入与委派读[研究指导](../references/research-guidance.md)。

## 1. 视角定位：RG 六入口与两类工作区

- **RG 六入口（`rg_overview`）在本阶段的用法**：首轮时间中立总览卡覆盖 Question、Baseline、Dataset、Environment、Literature、HumanRequest 六个永久视角。Plan 阶段重点看 `baselines`、`datasets`、`environments`（快速判断哪些已有成果可直接复用、哪些关键缺口未补）与 `question_tree`（研究树全貌与最新认识），再按需用 `.page(query=...)` 无时间偏见地检索早期或近期资产并精读原文；若 `rg_overview` 因预算仅剩计数或被省略，仍直接从首包上述六入口按需继续。
- **两类工作区边界**：持久挂载原料库（Workspace B）全 Quest 只读且不受 3 轮清理影响，改写或试跑须先复制到当前工作区；Stage / Target 工作目录（Workspace A）按 3 轮滑动窗口保留，窗口内可用原生文件工具直接核对近期脚本、草稿或 Target 原始输出，跨轮正式复用与长期保存必须经 RM `intake` 入库，规则见[材料与保管](../references/materials-and-custody.md)。
- **轻量前台交接**：直接利用既有 `current_handoff_notes` 与 `scientific_handoff` 把握前序关键认识与限制，结合本轮 `cycle_focus` 原文（见[Cycle 工作](../references/cycle-work.md)）聚焦真正会改变规划取舍的未知，不自动继承旧 Plan 的 covered/gap 结论。

## 2. 围绕判断调查与采用证据

先明确哪项未知会改变本轮安排，再按需用 `research_memory.stage_context.read(source=...)`、`research_graph.*`、`human_interaction.read` 与 `research_memory.content.read` 查证冻结输入、人类协作或历史积累，不要为了走形式泛读全库。读已有工作时保留当时的目标、条件、实际结果与限制，优先复用仍适用的成果；工具的未命中、未完分页、无记录与原件不可读含义不同，不能由空页推出没有历史。

正式采用的来源统一写入 `selected_evidence_bindings`（涵盖科学支持与 Brief 计划复用材料）：只需提供准确 `evidence_ref`，装配层会自动从 Owner 核验并回填。**两种合法写法**：直出 JSON 须显式给其余 4 键填 `null`（如 `{"evidence_ref": "ev:1", "source_kind": null, "source_ref": null, "source_binding": null, "reader": null}`）；写入 `plan_candidate.json` 可只写 `{"evidence_ref": "ev:1"}`（也可原样提供 reader 返回的完整对象）。无需逐条对全库历史 TargetCommit 填报台账，`evidence_accounting` 为可选项，仅在确需显式记录处置理由时填写。

## 3. 形成义务、覆盖判断与 Brief

选择本轮承担的 obligations，说明要调查或交付什么、足以履责的最小支持及复盘边界；只追溯实际相关的 Question 字段与 Idea。逐项判断：`covered` 说明已实际履责的支持主张与边界；`gap` 如实保留已有支持与未履行部分。不能靠删除未完成责任或降低标准把失败改写成 covered。

值得本轮推进的缺口用 ExperimentBrief 承接，写清目的、边界条件、相对已有工作的增量及可选的 `reuse_material_refs`；未安排 Brief 的 gap 在 `insufficiency` 中写明实际不足、本轮不安排理由及限制。Brief 非空则进入 Bundle（由 Bundle 组织实际 Target 粒度与执行顺序）；Brief 为空则由系统核验后跳过 Bundle 直接交 Reasoning 综合（跳过不代表所有责任已履行）。若关键材料、权限或人工答复缺失且无可独立推进的工作，按[人类协作](../references/human-guidance.md)求助并等待，不提交未完成 Plan。

## 4. 独立审阅、修订与交接

提交前在连续工作中委派原生独立子智能体，提供完整草稿与关键原始依据/产物路径，重点核验：工作是否有实质研究意义、已有成果与原始指标语义是否被正确引用、已安排工作与未安排缺口的取舍是否充分，质疑遗漏与过早放弃；根核实反馈后自主修订并提交最终内容。若收到反馈后仅需修正纯字段或纯格式问题（未改变科学判断与计划承诺），直接修正重交，不重复触发科学审阅。

收到新指导、人工答复或拒绝反馈时沿原根会话修订受影响部分，保留仍适用的认识；正式绑定与阶段推进由 Owner 按实际内容接纳。
