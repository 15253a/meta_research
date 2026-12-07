# Reasoning 的 Owner 操作

当前获授目录与 `tools.contracts.read` 决定可用能力；输入已完整提供时不要求机械重读。权限与 Idea/Plan/Bundle 四阶段完全对称。

## 发现、阅读与资源承接

工作资料与挂载材料按[材料与保管](../../references/materials-and-custody.md)读取，协作历史按[Human Interact](../../references/research-navigation.md#human-interact理解人类协作及其研究影响)与 `human_interaction.read`（含 `treatments` 与上传附件）展开；当前指导与反馈走 `human_guidance.read` / `human_guidance.feedback`。

| 操作 | 用途 |
| :--- | :--- |
| `tools.catalog.page` / `tools.contracts.read` | 按需发现获授工具与精确契约（`detail=true`、`include_reconcile=true`）。 |
| `advancement_engine.research_time.read` | 读取 Quest 共用规划总时长、已用、余量、计量精度与 `budget_revision`。 |
| `research_graph.questions.page` / `question_history.read` / `question_relations.read` | 发现同 Quest 问题（含暂放题）、历史综合与横向关系。 |
| `research_graph.baselines.page` / `read`、`formal_results.read`、`target_formal_results.read` | 按精确对象展开 Run（含 Run-only 与定性评价）、评价与指标，并沿 reader 核对原件。 |
| `research_graph.datasets.*` / `environments.*` / `literature.*` | 查重并策展登记有复用价值的资源与阅读用途。 |
| `research_graph.quest_goal.read` / `evolve` | 读取或正式演化整体目标（见[Cycle 工作](../../references/cycle-work.md#正式-quest-目标演化)）。 |
| `research_graph.question_relations.record` | 维护跨问题横向关系：对称关系 `related`、`overlaps`、`competes`；有向关系 `depends_on`、`subquestion_of`、`refines`、`supersedes`（按 `left_question_ref <kind> right_question_ref` 解读）。 |
| `research_memory.stage_context.read` / `research_notes.read` / `creation_basis.read` | 读冻结交接（本阶段 5 切面，Bundle 共 8 切面）、阶段笔记与建题理解/文献视图。 |
| `research_memory.assets.page` / `assets.lifecycle` / `assets.intake` / `content.read` | 资产目录检索、版本演进状态、自产/挂载材料入库与精确正文分页。 |
| `human_interaction.read`、`human_guidance.read` / `feedback`、`human_request.open`、`agent_runtime.acquisition.request`、`effects.reconcile` | 读取协作历史与附件、处理正式指导、发起阻塞式求助、触发定向文献获取与纯只读幂等对账。 |

若最后一个 Target 后 Bundle 未再运行，Reasoning 须承接整理（见[Reasoning 主 Skill](../SKILL.md)与[资源整理与正式登记](../../references/materials-and-custody.md#资源整理与正式登记)）：
- 沿 `target_formal_results.read` 读回 Target 交接的 `dataset_candidates`、`environment_candidates` 与平铺 `literature_candidates`（候选上的 `artifact_path` 只是工作区相对路径线索，不等同于已登记的 `resource_candidates` 或 `asset_binding`；正式登记须使用 `target_formal_results.read` 返回的已接纳 `asset_binding`、`research_memory.assets.page` 或 Target manifest 绑定）；
- 按实际价值调用 `datasets.*` / `environments.*`（数字材料统一传 `selections: [{asset_binding, path}]`）与 `literature.register`（传 `asset_bindings`）/ `.reference` 登记并沿 `datasets.read` / `environments.read` / `literature.read` 读回核实，文献写作/笔记绑定分开保留；无保留价值或阻塞如实说明。

效果未知时一律沿原 `effect_id` 调 `effects.reconcile` 纯只读对账，不换身份重做或重传整包 payload。

## Owner 分工及收口锁

AE 管阶段请求、epoch、`StageCommit`、后继 Cycle 与 Quest 结束；AR 管 Run/Session/Fence 与恢复；RM 管不可变内容；RG 管科学接纳与目标；HC 管人类请求、交付确认卡与正式指导。各边界独立幂等，禁止读写内部 SQLite、spool 或密钥文件。

**`CandidateCompletion` 提交后由系统自动在首页呈现交付确认卡并等待用户明确确认，切勿在提交前另开 `human_request.open` 询问能否完成。** 待审批期若新全局指导到达，用户可在确认卡选择「继续研究，重新评估」或传 `acknowledge_pending_guidance=True` 确认收口；正式完成由 `completion_committed` 乐观锁原子锁定，旧记录保留历史可读，不重开同轮 Reasoning。
