# Idea 输入与交接

## 当前科学输入

首轮及续轮/恢复的业务 `user` 正文开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Idea` 阶段与同一 `cycle_focus` 原文；续轮只追加变化与反馈，普通工具返回不新增消息。

首轮直接提供当前 Question 六字段全文（四项核心加两项按需可空补充，见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）及同一冻结前序 Reasoning 的完整 `notes` 与结构化摘要各一份。`cycle_focus` 原文随本轮各根传给 Plan，有据调整写入 `notes`，不改写 Question 正文或自造 focus 版本。已有完整交接正文直接使用；真正缺失或不可读时如实说明。

有 `creation_basis` 时，调用 `research_memory.creation_basis.read`（`view="understanding"` / `"source"`）分页读取已有理解与原材料；选中原件沿返回的 `research_memory.content.read` 入口读取。**目录引用保留材料描述与覆盖情况，`reader` 为 `null`**：其 `retained_files` 仅列本 basis 已保管的原文件，按各自精确 `reader` 读取，不得用目录 `material_key` 拼 `entry_path` 替代。

## 判断条件与材料发现

沿 `rg_overview`（若裁剪或不可用则直接沿 RG 六入口）按需读取：
- **Question / 历史研究**：`research_graph.questions.page`、`research_graph.question_history.read`、`research_graph.question_relations.read`、`research_graph.baselines.page`、`research_graph.datasets.page`、`research_graph.environments.page`、`research_graph.literature.page`。
- **人类协作与挂载材料**：`human_interaction.read`（`requests` / `guidance` / 当前 Quest `materials`）与[人类协作](../../references/human-guidance.md)。
- **Goal 与预算**：当前 Quest 目标与持续条件尚未完整提供时调 `research_graph.quest_goal.read`（参数 `{}`）；投入与预算见[研究预算与上下文](../../references/research-guidance.md#研究预算与上下文)。
- **工作区与保管**：3 轮窗口目录按[当前工作目录与回复材料](../../references/materials-and-custody.md#当前工作目录与回复材料)读取，只读挂载材料全 Quest 可见，跨轮留存走 `research_memory.assets.intake`（见[材料与保管](../../references/materials-and-custody.md)）。

`evidence_boundary.accepted_evidence_refs` 与 `NoViableCandidate.candidate_families_considered[].evidence_refs` 合计最多 **100** 个不同引用；未命中与分页未完不等于没有历史。

## 正式输入绑定

`IdeaStageInvocation` 绑定 `stage_request_ref`、ContextPack ref/hash、`AcceptedQuestionBinding`（与正文匹配）及 Goal、文献、历史和指导绑定。模型消费科学含义，Question 与 `StageCommit` 生命周期由 Owner 管理；优化后新版从头创建任务，不保留旧兼容路径。

## 输出与交接

提交前按[Idea 主 Skill](../SKILL.md)完成独立审阅与修订。`IdeaSet` 完整交付 Plan（由 Plan 选择候选与本轮投入）；`NoViableCandidate` 交 Reasoning 综合（不生成空 Plan，不自宣 Quest 耗尽）。已有构想仍适用时说明延续理由，正式跳过由前驱 Reasoning 与 AE 决定。后继只消费已接纳的 `IdeaOutcome`、RM/RG/AR receipts 与 AE `StageCommit`；草稿、审阅反馈与拒绝回执均不等于已接纳交接。
