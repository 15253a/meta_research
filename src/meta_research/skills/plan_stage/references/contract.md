# Plan 输入、判断与交接合同

配合[Plan 主 Skill](../SKILL.md)与[工具和 Owner 操作](owner-operations.md)使用；材料保管与历史发现另见[研究导航](../../references/research-navigation.md)与[材料与保管](../../references/materials-and-custody.md)。

## 首轮输入

首轮与续轮/恢复开头按[本次阶段定位](../../references/cycle-work.md#本次阶段定位)标明 Cycle 身份/轮次、`Plan` 阶段与 `cycle_focus` 原文（若与当前冻结 Goal 完全一致，系统会省略 `cycle_focus` 并标为 `cycle_focus_same_as_goal: true`）。首轮直接提供：

| 内容 | 直接提供 | 按需读取与边界 |
| :--- | :--- | :--- |
| 当前 Question | 完整六字段正文与准确来源（见[新问题与后继 Cycle](../../references/cycle-work.md#新问题与后继-cycle)）。 | 相关问题从 RG Question 发现；Question 保持稳定。 |
| 当前 IdeaSet | 一份明确绑定的完整正文（含全部候选），或前驱 Reasoning 明确沿用的准确集合与来路。 | 其他历史集合经 RG Question 按需查阅；沿用不自动继承旧 Plan 覆盖。 |
| 目标、指导、立项与前驱 | 当前完整 Quest Goal、持续条件、研究风格、适用指导与回复、必要前驱 Reasoning 交接，以及可选 `context_pack.creation_basis`。 | 历史指导与材料按[研究导航](../../references/research-navigation.md)及[人类协作](../../references/human-guidance.md)展开；读 `creation_basis` 需传 `basis_ref`、必填 `expected_basis_hash` 与 `view="understanding"|"source"|"literature"`（含 `snapshot_ref`）。 |
| 材料与能力入口 | 已有材料引用与 3 轮窗口可读目录；常用操作摘要与 `tools.catalog.page` / `tools.contracts.read`。 | 仅按未知需要查证，不把整个目录预先塞入首轮。 |

## AnswerContract 与采用来源

`answer_contract.obligations`（1..64 项）声明本轮承担的义务：每项含 `obligation_key`、`statement`、`minimum_support`、`question_trace[]`（`unknown_statement | answer_shape | applicability_scope`）及 `idea_relevance[]`（`idea_ref` 为当前 `IdeaSet` 的 `candidate_key`，`role = query_lens | experiment_lens | not_relevant`，仅列实际有关的候选）。所有非空文本字段（`notes` 除外）单字段上限为 **8,192 字符**。

同级 `coverage[]` 与 `obligations[]` 一一对应：
- `disposition="covered"`：给出非空 `evidence_uses[]`（wire 端每项精确 4 键：`evidence_ref`、`supported_claim`、`support_boundary`、`contributing_idea_refs[]`；`obligation_key` 由适配器按父项自动回填），`insufficiency=null`。
- `disposition="gap"`：保留已有 `evidence_uses[]`（可为空 `[]`），并在 `insufficiency` 说明仍缺什么（未关联 Brief 的 gap 必须同时写清为何本轮不安排、实际依据与限制）。

正式采用来源统一写入 `selected_evidence_bindings`（涵盖科学支持与 Brief 计划复用材料）：**直出 JSON 每项仅填 `{"evidence_ref": "..."}`**，装配层向 Owner 核验并自动回填完整五键至 `source_bindings.selected_evidence_bindings`。五类合法 `evidence_ref` 前缀速查：
- `TargetCommit`：`evidence_<32hex>`（经 `research_graph.baselines.page` + `research_graph.formal_results.read` / `research_graph.target_formal_results.read` 或 `research_memory.content.read` 获取，不直接填 `target_commit_...`）
- `AssetVersion`：`asset_version_...`
- `HumanInput`：已答复的 `response_ref`
- `ScientificOutcome`：`scientific_outcome_ref`
- `LiteratureSnapshot`：`literature_snapshot_...`

`evidence_accounting` 为必传键（最多 256 项；无显式已阅未用 `TargetCommit` 处置说明时传 `null`，不可省略）。非空时**仅针对具体 `TargetCommit` 的 `evidence_<32hex>` 项记录**（不得填入其他四类来源，不要求全量覆盖），每项精确 3 键：
`{"evidence_ref": "evidence_<32hex>", "status": "considered" | "deferred" | "not_used", "reason": "..."}`
——wire 端**严禁**手填 `target_commit_ref` 或 `status="adopted"`（已采用 `TargetCommit` 由装配层自动对齐写入）。

## Brief、后继和最终交接

每份 `ExperimentBrief`（至多 64 项）含唯一 `experiment_key`、非空 `gap_obligation_keys[]`、`goal`、`characteristics`、`boundary_constraints`、`semantic_delta`、`contributing_idea_refs[]` 与必传 `reuse_material_refs[]`（引用 `selected_evidence_bindings` 中的 `evidence_ref`，无复用时传 `[]`）。同一 Brief 可关联多条 gap，也可由多个 Target 共同推进；已有明确科学对比条件按承诺处理，普通实现建议不构成硬锁。

| 本轮判断 | 交接与去向 |
| :--- | :--- |
| `experiment_briefs` 非空（含仍有未安排 gap） | 派生 `experiments_required` → 进入 Bundle 仅组织已列 Brief；未安排 gap 及其 `insufficiency` 完整保留给 Reasoning。 |
| `experiment_briefs=[]`（全部 covered 或有依据本轮不安排） | 派生 `no_new_experiment_required` → AE 核验后跳过 Bundle 直接交 Reasoning（跳过不代表义务全履行或 Question 完成）。 |
| 关键原件、权限或答复缺失且无可独立工作 | 完成可独立部分后调用 `human_request.open` 并立即交回系统等待，不提交残缺 Plan。 |

**写作两时点分界**：Plan 提交时已存在且符合要求的产物可支持 `covered`；Plan 之后由 Target 产出的文稿由 Target 交卷、Bundle 报告并交 Reasoning 综合，不回写旧 Plan 的 `coverage` 或采用快照。交付规范适配任务类型（提纲、初稿、报告、论文分别按相应要求）。

<!-- gate-c: plan -->
```json
{
  "plan": {
    "answer_contract": {
      "obligations": [
        {
          "obligation_key": "ob-1",
          "statement": "Measure primary accuracy delta on held-out split.",
          "minimum_support": "At least one accepted evaluation run under the frozen split.",
          "question_trace": ["unknown_statement", "answer_shape"],
          "idea_relevance": [
            {
              "idea_ref": "__idea_ref__",
              "role": "experiment_lens",
              "rationale": "Directly guides the controlled comparison."
            }
          ]
        }
      ]
    },
    "coverage": [
      {
        "obligation_key": "ob-1",
        "disposition": "gap",
        "evidence_uses": [],
        "insufficiency": "No accepted run exists yet for this split."
      }
    ],
    "experiment_briefs": [
      {
        "experiment_key": "exp-1",
        "gap_obligation_keys": ["ob-1"],
        "goal": "Run baseline vs candidate comparison on held-out split.",
        "characteristics": "Controlled single-axis sweep holding data and seed fixed.",
        "boundary_constraints": "Use frozen dataset only; no external test leakage.",
        "semantic_delta": "Tests candidate schedule against baseline schedule.",
        "contributing_idea_refs": ["__idea_ref__"],
        "reuse_material_refs": []
      }
    ],
    "notes": "",
    "selected_evidence_bindings": [],
    "evidence_accounting": null
  }
}
```

非空 `evidence_uses` 4 键片段示例（`disposition="covered"` 时使用，对应 `evidence_ref` 必须同时出现在 `selected_evidence_bindings`）：
```json
{
  "obligation_key": "ob-1",
  "disposition": "covered",
  "evidence_uses": [
    {
      "evidence_ref": "evidence_0123456789abcdef0123456789abcdef",
      "supported_claim": "Held-out baseline accuracy is 0.842 under frozen split.",
      "support_boundary": "Valid for seed=42 and current dataset version only.",
      "contributing_idea_refs": ["cand-1"]
    }
  ],
  "insufficiency": null
}
```

## 独立审阅、正式接纳与续接

根连续委派原生独立子智能体对草稿与关键原件执行只读科学核验（科学意义、指标语义与未安排取舍），将意见交回根修订后提交；RM 保管内容、RG 接纳 `FormalPlan`、AR/AE 形成 `StageCommit`。原生子智能体共享根的 MCP 通道，**严禁在子智能体中调用任何 MCP 写操作**（如 `human_request.open`、`human_guidance.feedback`、`research_graph.quest_goal.evolve`、`research_memory.assets.intake`、`research_graph.question_relations.record`、RG 资源写口或 `agent_runtime.acquisition.request`）。纯字段或纯格式错直接重交，不重复触发科学审阅；新指导、答复与拒绝反馈沿原根会话增量续接。
