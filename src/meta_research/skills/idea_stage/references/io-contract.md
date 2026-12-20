# Idea 输入与交接

## 当前科学输入

首轮及续轮/恢复的业务 `user` 正文开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Idea` 阶段与同一 `cycle_focus` 原文（若与当前冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）；续轮只追加变化与反馈，普通工具返回不新增消息。

首轮直接提供当前 Question 正文及同一冻结前序 Reasoning 的完整 `notes` 与结构化摘要各一份。`cycle_focus` 原文随本轮各根传给 Plan，有据调整写入 `notes`，不改写 Question 正文或自造 focus 版本。已有完整交接正文直接使用；真正缺失或不可读时如实说明。

有 `creation_basis` 时，首包不再重复内联立项理解；需核查立项理解、原材料或先导文献细节时，按需调用 `research_memory.creation_basis.read`（传入 `basis_ref` 与 `view="understanding"|"source"|"literature"`）。选中原件沿返回的规范 `{"operation_id", "arguments"}` `ReaderRef`（`research_memory.content.read`）读取；读 `idea_content_*` / `plan_content_*` 可省略 `version_ref`，零 64 位哈希。

## 判断条件与材料发现

沿 `rg_overview`（若裁剪或不可用则直接沿 RG 六入口）按需读取：
- **Question / 历史研究**：`research_graph.questions.page`、`research_graph.question_history.read`、`research_graph.question_relations.read`、`research_graph.baselines.page`、`research_graph.datasets.page`、`research_graph.environments.page`、`research_graph.literature.page`。
- **资产与工具发现**：`research_memory.assets.page`、`research_memory.assets.lifecycle`、`advancement_engine.research_time.read`、`tools.catalog.page`、`tools.contracts.read`。
- **人类协作与挂载材料**：`human_interaction.read`（`requests` / `guidance` / 当前 Quest `materials`）与[人类协作](../../references/human-guidance.md)。
- **Goal 与预算**：当前 Quest 目标与持续条件尚未完整提供时调 `research_graph.quest_goal.read`（参数 `{}`）；投入与预算见[研究预算与上下文](../../references/research-guidance.md#研究预算与上下文)。
- **工作区与保管**：3 轮窗口目录按[当前工作目录与回复材料](../../references/materials-and-custody.md#当前工作目录与回复材料)读取，只读挂载材料全 Quest 可见，跨轮留存走 `research_memory.assets.intake`（见[材料与保管](../../references/materials-and-custody.md)）。

`evidence_refs` 统一接受本 Quest 已接受的精确短号（合计最多 **100** 个不同引用，可为空数组 `[]`）；未命中与分页未完不等于没有历史。

## 正式输入绑定

系统在正式请求中绑定 `stage_request_ref`、ContextPack 引用、当前 Question 及 Goal、文献、历史和指导引用（首包剥离 64 位哈希与 `schema_ref`）。模型消费科学含义，Question 与 `StageCommit` 生命周期由 Owner 管理。

## 输出与交接

提交前按[Idea 主 Skill](../SKILL.md)完成独立审阅与修订。`IdeaSet` 完整交付 Plan（由 Plan 选择候选与本轮投入）；`NoViableCandidate` 交 Reasoning 综合（不生成空 Plan，不自宣 Quest 耗尽）。已有构想仍适用时说明延续理由，正式跳过由前驱 Reasoning 与 AE 决定。后继只消费已接纳的 `IdeaOutcome`、RM/RG/AR receipts 与 AE `StageCommit`；草稿、审阅反馈与拒绝回执均不等于已接纳交接。
