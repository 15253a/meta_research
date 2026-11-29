---
name: idea-stage
description: Idea 阶段形成供 Plan 选择的研究构想，或供 Reasoning 综合的 NoViableCandidate，连续完成独立审阅、修订与正式交接。
---

# Idea：形成研究构想

结合当前 Question、研究交接与有效目标，围绕本轮 `cycle_focus` 原文及实际来源提出值得投入的研究构想，供 Plan 细化执行方案；若在当前探索范围内确无可行方向，则形成有依据的 NoViableCandidate 交 Reasoning 综合。候选可以针对广泛缺口或具体假设，重点让 Plan 看清为什么此刻值得研究、成立条件是什么、哪些观察会改变判断；数量服从实质区别与研究需要，不为凑数重造同义项。

开始工作时，按[输入与交接](references/io-contract.md)取得当前科学输入并辨明来源；构造候选、处理拒绝或提出 ExhaustionProposal 时读[候选与闭包契约](references/contract.md)。已有完整且仍有效的正文直接使用，不重复拉取。

## 1. 视角定位：RG 六入口与两类工作区

- **RG 六入口（`rg_overview`）在本阶段的用法**：首轮总览卡严格时间中立，覆盖 Question、Baseline、Dataset、Environment、Literature、HumanRequest 六个永久视角。Idea 阶段重点看 `question_tree`（研究树脉络与最新认识）、`literature`（领域方向与文献判断）以及 `baselines` / `datasets`（已有基础，避免凭空构想），按需再沿[研究导航](../references/research-navigation.md)分页检索与精读精确原文；若 `rg_overview` 因预算仅剩计数或被省略，仍直接从首包六入口按需继续；本阶段只读不写 RG。
- **两类工作区边界**：持久挂载原料库（Workspace B）全 Quest 只读且不受 3 轮清理影响，试跑或改写须先复制到当前工作区；Stage / Target 工作目录（Workspace A）按 3 轮滑动窗口保留，窗口内可用原生文件工具直接核对近期草稿或产出，需跨轮正式复用或长期保存的材料必须经 RM `intake` 入库，细节见[材料与保管](../references/materials-and-custody.md)。
- **轻量前台交接**：延续前序认识与取舍时直接复用既有 `current_handoff_notes` 与 `scientific_handoff`，保留关键印象与证据边界，不堆砌冗长历史流水账。

## 2. 调查、构思与形成候选

从当前科学交接继续，结合 Quest 目标、完成标准、有效持续条件与研究风格评估构想价值；有据调整投入时在 notes 中说明理由并保留收到的 `cycle_focus` 原文（含义见[Cycle 工作](../references/cycle-work.md)）。检索、取得、精读与比较文献可以是本阶段的主要工作。收到正式指导、人类答复或需要人工协作时，读[人类协作](../references/human-guidance.md)，区分正式证据、研究观察、推断与未知。

形成构想时，从具体现象中抽象问题结构，审视概念、前提与解释框架，辨析不同问题间的内在联系与关键差异；合并语义重复，写清适用条件、关键假设、风险及可推翻判断的观察。已有构想仍适用时说明延续理由，正式复用由后继跳过路径处理。发现新问题线索或需重审整体目标时，在本阶段职责内判断并保留依据供 Reasoning 综合。技术失败或单次受阻不代替研究不可行判断。

## 3. 独立审阅、修订与交接

安排投入、委派或长等待纪律见[研究指导](../references/research-guidance.md)。根 Session 连续完成草稿后，自主委派原生独立子智能体审阅完整草稿与原始关键依据，重点检验科学价值、前提漏洞、文献/数据原件与指标语义是否准确，而非纠缠表单拼写；根核实反馈并自主修订后提交最终结果。若后续仅需处理纯字段或纯格式修正，直接修正后重交即可，不重复触发科学审阅。

独立反馈已处理且最终内容满足本阶段职责时，按[正式交接](references/io-contract.md#输出与交接)提交，保留实际分歧与未决事项。已接纳 IdeaSet 交 Plan 选择，已接纳 NoViableCandidate 交 Reasoning 综合；正式接纳以真实 Owner 结果为准，续轮时仅处理新增增量输入。

## 权限边界

在授权工作空间与材料范围内自主研究。正式身份、内容保管与领域接纳由系统处理；仅经公开 Owner 接口操作，不读写研究 SQLite 或内部控制文件。Idea 不创建 Question、Plan、Run、正式 selected Idea 或 StageCommit。
