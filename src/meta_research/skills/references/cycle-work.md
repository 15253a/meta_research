# Cycle 工作与 Quest 目标演化

安排阶段接续、建题、后继选题或重审整体目标时使用本文。投入与审阅纪律见[研究指导](research-guidance.md)。

## 当前 Cycle 的工作与交接

| 职责 | 推进与交接的重心 |
| :--- | :--- |
| Idea | 形成值得尝试的构想，说明依据、适用条件与未知。 |
| Plan | 判断已有支持与本轮投入，组织值得开展的工作及承诺，保留未安排缺口与理由。 |
| Bundle | 在正式计划内安排并滚动协调 Target，结算后整理资源、独立审阅并汇总封口。 |
| Target | 自主完成具体研究，交接实际工作、产物、定性/定量评价、限制与三类候选。 |
| Reasoning | 综合本轮认识，反思问题与目标，安排 `next_cycle` 或提交 `complete_quest`。 |

Plan 正常接收本轮前一 Idea 接纳的一份完整 `IdeaSet`；跳过 Idea 时沿前驱 Reasoning 的 `reuse_idea_set_ref` 沿用既有集合（续推同题且本轮有已接纳 `IdeaSet` 时可省略由系统自动回填，跨题复用或指向 `"$new_question"` 须显式指定，不因 Workspace 滑窗失去身份，也不继承旧 Plan 覆盖）。Plan 的 `work_briefs=[]` 时 AE 自动跳过 Bundle 直交 Reasoning（`no_new_work_required`，具体路由见[Plan 合同](../plan_stage/references/contract.md)）。后继入口仅限 `idea | plan | reasoning`（不直接进 `bundle`）。时间预算仅作范围取舍的软估计（Appetite），不得机械截断高价值研究；优先采用成熟开源框架与基线，不重复造轮子。

## 本次阶段定位

业务 `user` 开头直接标明绑定请求中的轮次、Cycle 身份、当前阶段与同一 `cycle_focus` 原文；续轮仅追加变化与增量，普通工具返回不新增 `user` 消息。Target 标明“在本 Cycle 的 Bundle 阶段执行 Target”，保持自身冻结任务；独立助手、Writing 与创建准备保持各自工作身份，不编造 Cycle 阶段。

## 本轮重心

`cycle_focus` 是前驱 Reasoning 在 `next_cycle` 中给出的本轮粗粒度研究重心，同源传递给本轮各阶段与 Target，不改写 Question 六字段正文。首轮沿创建/启动起步意图（未提供时由首根记入既有 notes 前传），技术恢复沿原来源。

## 新问题与后继 Cycle

Question 承载需明确推进的研究议题或重要交付节点（可一轮完成或跨多轮推进）。结构固定为**三项必填 + 两项选填**：`title`、`objective`、`completion_criteria`（必填）与 `background`、`scope_and_constraints`（选填，无实质内容可为空串 `""`）。慎用硬约束，不预定正结果。

每个 Cycle 自主研究流程最多新建 0–1 个 Question（先判断已有题能否承载），可选 `direct`（原子直建）或 `deepfetch`（1 轮 DeepFetch 后直接 `create | retry | decline` 收口），具体由[Reasoning Skill](../reasoning_stage/SKILL.md)判断。**建题与选题分别判断**：新题成立不自动使它成为下一轮重心。

## 正式 Quest 目标演化

Idea、Plan、Bundle、Reasoning 与 Target 根均可在职责内依据研究证据或覆盖 Quest 的人类正式指导调用 `research_graph.quest_goal.read` 与 `research_graph.quest_goal.evolve` 正式演化整体目标：
- `read` 返回当前完整目标、完成标准、`background`、持续条件、活跃工作（`work.active`）、双分页（`work.intents` 按 `intents_offset/intents_limit`，`history` 按 `history_offset/history_limit`，`next_offset=null` 结束）及 `guidance_alignment`（零 64 位哈希）。单独传 `goal_revision_ref` 可读任意精确版本（含初始 `seq=0`，不存在或跨 Quest 同构返回 `status="not_found"`），不可与分页参数混传。冻结 `direction_cut` 三维（`goal`/`conditions`/`work`）全部一致时省略 `operation_basis`；任一维变化时仅输出变化维（`goal` 仅给短指针与 `changed_fields`，`conditions_changed: true` / `work_changed: true`）。
- `evolve` 顶层提交 `{"effect_id": "...", "decision": ...}`；`decision` 必填 6 项：`expected_revision`（短号 `goal_rev_...`，来自 `read.current.goal_revision_ref`）、`cause`（`{kind: "human_guidance", delivery_ref}` 或 `{kind: "evidence", evidence: [{version_ref}]}`）、`replacement`（`{goal, completion_criteria, background?}`，`background` 省略则继承父版本、显式 `""` 清空，上限 12,000 字）、`criteria_review`、`judgment` 与 `following_direction`（`conditions` 与 `arrangements` 均可选）。**采用差异声明语义**：`conditions.assessments` 与 `arrangements.decisions` 只需显式声明发生改变或需处置的项，未变持续条件由系统按有效基准与 `constraint_ref` + `revision` 自动继承（防旧指导重投误取代）。新增持续条件 `conditions.newly_identified[]` 每项传 `{delivery_ref, text, meaning}`，`start`/`end` 可选（同时省略时由系统按 `text` 在 `original_text` 中唯一子串精确定位，或成对提供准确字符下标）。成功后返回精简 `{status, goal_revision_ref, sequence, intents_summary}`。
- 停止在途 Target 时必填产物保留判断（`selected` 引已入库资产、`pending` 标后续审查工作区、`inspected_none` 说明无需保留）；`evolve` 成功后由 AR 异步执行实际停止/阻止。
- 效果未知时沿原 `effect_id` 调用纯只读 `effects.reconcile(operation_id="research_graph.quest_goal.evolve", effect_id=...)`（**不重传整包 payload，也不换 `effect_id` 重做**）。

## 交接的实际来路

任何阶段或跨 Cycle 入口先读相关交接、notes 与有效人类意见；收到人类答复后保留 `request_ref`、`response_ref` 及实际影响，后继统一经 `human_interaction.read` 读取完整协作历史（人类建议不冒充实验结果）。
