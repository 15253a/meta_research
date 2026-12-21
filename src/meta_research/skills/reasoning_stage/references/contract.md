# Reasoning 语义契约

## 调用闭包

`ReasoningSkillRequest` 绑定 StageRunRequest、Run、Attempt、Fence、Session、Cycle、Question、Quest、Goal revision、epoch、ContextPack ref/hash 与冻结上下文。首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Reasoning` 阶段与同一 `cycle_focus` 原文。

## 上下文与准确材料

首轮**必保内联区**直接提供完整 `accepted_question` 六字段（见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）、有效 Goal 与持续条件（`required_material.quest_goal_revision`）、`cycle_position`、`prior_accepted_bindings` 与 `plan_evidence_input`（完整 FormalPlan 含全部 `selected_evidence_bindings`、未安排 gap 的 `insufficiency` 及 `evidence_reuse_closure`）。

以下内容位于 **64 KiB 预览区**（可能被标记为 `preview` 或 `omitted`，需要完整内容时沿对应 `reader` 补读）：`research_context`（被折叠时仍保留 `graph_binding` 指针）、受优先保护的 `rg_overview`、`upstream_stage_closure` / Bundle 策略 `notes` 与 `accepted_target_commit_closures`（含 `target_result_summaries`，直接提供全部多 Run 指标、定性评价、`research-note` 摘录与 `D1/E1/L1` 候选短号）。

历史协作沿[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)与 `human_interaction.read` 按需展开，保留各根反馈原版。Bundle 因 `work_briefs=[]` 跳过时，Reasoning 一并综合全部计划义务、不安排理由与已有工作，不把跳过当履行。续轮仅传增量变化与准确绑定；替换 epoch 使用新请求的完整绑定。

## 平铺输出协议与字段规则

Reasoning 统一返回顶层平铺三键对象 **`{outcome, new_question, transition}`**：
- **严禁**外层包装 `provider_output`；
- **严禁**提交 `schema_ref`；
- **严禁**在 `outcome` 中提交 `outcome_ref` 或旧字段（`disposition`、`claim`、`missing_evidence`、`uncertainty_basis`、`support_scope`、`limitations`、`causal_interpretation`、`research_synthesis`、`research_time_basis`）；`outcome_ref` 由系统门后自动签发。

### `outcome`（严格 6 字段）

- `essence`：非空字符串，本轮核心认识概括；
- `key_findings`：`[{statement, evidence_refs}]` 数组；每项 `statement` 非空、`evidence_refs` 为非空且项内去重的已接受证据引用列表；
- `cruxes`：`[{problem, why_critical}]` 数组；最多 5 项，每项两字段均非空；**`key_findings` 与 `cruxes` 不可同时为空**；
- `big_picture`：非空字符串，放回整棵 Quest 研究树后的全局判断；
- `reframing`：`null` 或非空字符串，记录前提重审或研究视角转向；
- `question_impacts`：`[{question_ref, statement}]` 数组；仅记录本轮产生实质影响的其他同 Quest 问题（须属于当前 Quest、不可重复、**排除当前 `question_ref`**）。

### `new_question`（`null` 或并行建题对象）

非 `null` 时固定三键 `{question, why_separate, acquisition_mode}`：
- `question`：五字段正式问题 `{title, objective, completion_criteria, background, scope_and_constraints}`（前三项必填非空，后两项选填字符串）；
- `why_separate`：非空字符串，说明为何独立建题而非留在当前题；
- `acquisition_mode`：`"direct"` 或 `"deepfetch"`。

### `transition`（`next_cycle` | `complete_quest`）

- **`next_cycle`**：
  - `kind`: `"next_cycle"`
  - `cycle_focus`: 非空字符串（随 transition 参与哈希与公开投影，供下一 Cycle 各根同源继承）
  - `entry_stage`: `"idea"` | `"plan"` | `"reasoning"`（绝不直接进 `"bundle"`；若 `target_question_ref == "$new_question"` 仅允许 `"idea"` 或 `"plan"`）
  - `target_question_ref`: `null`（等价于当前题）、同 Quest 开放问题引用，或 `"$new_question"`（须同时提供非 `null` `new_question`）
  - `reuse_idea_set_ref`: 仅 `entry_stage == "plan"` 时允许非 `null`。**续推当前题且本轮存在已接纳 `IdeaSet` 时可传 `null` 或省略，由系统自动回填**；跨题复用（S1）、指向 `"$new_question"` 或当前轮无已接纳 `IdeaSet` 时必须显式填入合法 `IdeaSet` 引用。`entry_stage` 为 `"idea"` 或 `"reasoning"` 时须为 `null`。
- **`complete_quest`**：
  - `kind`: `"complete_quest"`（要求 `new_question: null`）
  - `rationale`: 非空字符串
  - `deliverables`: `[{version_ref, title, path}]`（最多 64 项，`(version_ref, path)` 唯一；单文件 RM 资产填 `path: null`，目录资产填合法相对 POSIX `path` 或 `null`）。

<!-- gate-c: reasoning -->
```json
{
  "outcome": {
    "essence": "Initial cycle framed the baseline scope and identified the primary unmeasured bottleneck.",
    "key_findings": [],
    "cruxes": [
      {
        "problem": "No controlled baseline run has been executed yet.",
        "why_critical": "Downstream comparisons require a reproducible reference measurement first."
      }
    ],
    "big_picture": "The Quest remains open on track; the next cycle should establish a reproducible baseline before optimizing.",
    "reframing": null,
    "question_impacts": []
  },
  "new_question": null,
  "transition": {
    "kind": "next_cycle",
    "cycle_focus": "Execute initial controlled baseline comparison.",
    "entry_stage": "idea",
    "target_question_ref": "__question_ref__",
    "reuse_idea_set_ref": null
  }
}
```

## DeepFetch 1 轮收口（`new_question.acquisition_mode = "deepfetch"`）

提交 `acquisition_mode: "deepfetch"` 后，系统保存 checkpoint 并触发 DeepFetch；同一 native Session 读回 `summary.md` 后直接返回平铺 3 键对象 **`{action, revised_question, transition}`**（不再触发第三回合重问）：
- **`action: "create"`**：须已有已接纳 DeepFetch 文献快照；`revised_question` 为修订后的五字段正式问题对象；`transition` 须为 `kind: "next_cycle"`（可指向 `"$new_question"`，且 `entry_stage` 为 `"idea"` 或 `"plan"`）。
- **`action: "retry"`**：仅当 DeepFetch 失败或取消且无快照时可用；`revised_question: null`、`transition: null`，重新派发一次 DeepFetch。
- **`action: "decline"`**：放弃建题；`revised_question: null`；`transition` 为合法 `next_cycle` 或 `complete_quest`（不可指向 `"$new_question"`）。

当 `new_question.acquisition_mode == "direct"` 时，系统同步原子建题；若 `transition.target_question_ref == "$new_question"`，系统自动将其绑定至新建 `question_ref` 并写入 `created_question_ref`。

## 交付确认卡与完成锁

提交 `transition.kind = "complete_quest"` 后由系统在首页渲染独立交付确认卡（支持单文件下载）：若用户在待审批期提交新全局指导，系统提供「继续研究，重新评估」（按新指导重开）或「仍按当前候选确认结束」（传 `acknowledge_pending_guidance=True`）；一旦确认收口并写入 `completion_committed` 乐观锁，该 Cycle 不再被误重开。**切勿在提交 `complete_quest` 前调 `human_request.open` 询问结题审批。**
