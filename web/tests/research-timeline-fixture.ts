import { expect, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";
import type { RootSession, RootSessions } from "../src/rootSessionsApi.js";
import type { ResearchOverviewData } from "../src/researchOverviewApi.js";
import type { TimelineSummaries, TimelineSummaryNode } from "../src/timelineSummaries.js";

type JsonRecord = Record<string, any>;
const QUEST_REF = "quest-143";
const CYCLE_REF = "cycle-143";
const QUESTION_REF = "question-143-current";
const SOURCE_TIME = Date.parse("2026-09-09T18:47:15+08:00") / 1_000;
function currentCycleSnapshot(base: JsonRecord): JsonRecord {
  const foreground = {
    quest_ref: QUEST_REF,
    cycle_ref: CYCLE_REF,
    question_ref: QUESTION_REF,
    stage: "reasoning",
    epoch: 4,
    status: "active",
    grant_ref: "foreground-grant-143",
    grant_status: "active",
    safe_point_ref: null,
    pending_operation_ref: null,
    owner_revision: 143,
  };
  return {
    ...base,
    revision: Number(base.revision) + 143,
    owners: {
      ...base.owners,
      research_graph: {
        ...base.owners.research_graph,
        status: "ready",
        revision: 143,
      },
    },
    research_space: {
      ...base.research_space,
      status: "active",
      quest_count: 1,
      question_count: 2,
      foreground_cycle_count: 1,
      current_quest: {
        status: "ready",
        quest_ref: QUEST_REF,
        goal_revision_ref: "goal-revision-143",
        draft_revision: 2,
        draft_hash: "1".repeat(64),
        goal: "把当前 Cycle 的真实研究事实放在同一个界面",
        completion_criteria: "四个可能 Stage 与当前 Question 保持精确绑定",
        projection_digest: "2".repeat(64),
        reason: null,
      },
      current_question: {
        quest_ref: QUEST_REF,
        question_ref: QUESTION_REF,
        graph_revision: 143,
        title: "非完整路径的可信研究问题",
        objective: "非完整 Stage 路径下，哪些事实已经被正式接纳？",
        completion_criteria: "按来源分离事实、活动和不可用边界。",
        scope_and_constraints: "仅覆盖当前 foreground Cycle。",
      },
    },
    research_control: {
      status: "ready",
      quest_ref: QUEST_REF,
      foreground,
      managed_runs: [{
        run_ref: "reasoning-run-143",
        run_kind: "reasoning_stage",
        quest_ref: QUEST_REF,
        cycle_ref: CYCLE_REF,
        epoch: 4,
        status: "running",
        attempt_ref: "reasoning-attempt-143",
        root_session_ref: "reasoning-root-session-143",
        fence_ref: "reasoning-fence-143",
        control_revision: 3,
        safe_point_ref: null,
        terminal_reason: null,
        cleanup_status: "none",
        updated_at: 1_788_200_100,
      }, {
        run_ref: "acquisition-run-143",
        run_kind: "acquisition",
        quest_ref: QUEST_REF,
        cycle_ref: CYCLE_REF,
        epoch: 4,
        status: "completed",
        attempt_ref: "acquisition-attempt-143",
        root_session_ref: "acquisition-root-session-143",
        fence_ref: "acquisition-fence-143",
        control_revision: 1,
        safe_point_ref: null,
        terminal_reason: "completed",
        cleanup_status: "completed",
        updated_at: 1_788_200_000,
      }, {
        run_ref: "deepfetch-run-143",
        run_kind: "deepfetch",
        quest_ref: QUEST_REF,
        cycle_ref: CYCLE_REF,
        epoch: 4,
        status: "running",
        attempt_ref: "deepfetch-attempt-143",
        root_session_ref: "deepfetch-root-session-143",
        fence_ref: "deepfetch-fence-143",
        control_revision: 2,
        safe_point_ref: null,
        terminal_reason: null,
        cleanup_status: "none",
        updated_at: 1_788_200_025,
      }, {
        run_ref: "bundle-run-143",
        run_kind: "bundle_stage",
        quest_ref: QUEST_REF,
        cycle_ref: CYCLE_REF,
        epoch: 3,
        status: "completed",
        attempt_ref: "bundle-attempt-143",
        root_session_ref: "bundle-root-session-143",
        fence_ref: "bundle-fence-143",
        control_revision: 2,
        safe_point_ref: null,
        terminal_reason: "completed",
        cleanup_status: "completed",
        updated_at: 1_788_200_075,
      }],
      recovery_records: [],
      actions: [],
    },
    question_tree: {
      status: "ready",
      reason: null,
      items: [{
        question_ref: QUESTION_REF,
        quest_ref: QUEST_REF,
        parent_question_ref: null,
        title: "非完整路径的可信研究问题",
        objective: "非完整 Stage 路径下，哪些事实已经被正式接纳？",
        content_ref: "question-content-143-current",
        content_hash: "3".repeat(64),
        schema_ref: "meta-research/question/v1",
        question_receipt_ref: "question-receipt-143-current",
        lifecycle_status: "active",
        lifecycle_revision: 7,
        furthest_accepted_stage_result: {
          status: "accepted",
          source: "stage_projection",
          stage: "Bundle",
          kind: "BundleReport",
          result_ref: "bundle-report-143",
          disposition: "realized",
        },
        cycle_binding: {
          status: "bound",
          cycle_ref: CYCLE_REF,
          foreground,
          reason: null,
        },
        related_human_requests: {
          status: "ready",
          items: [{
            request_ref: "human-request-143-current",
            issuer: "agent_runtime",
            kind: "offline_action",
            status: "open",
            revision: 1,
            bindings: [{
              source: "direct_waiter",
              waiter_ref: "waiter-143-current",
              field: "question_ref",
              ref: QUESTION_REF,
            }],
          }],
          reason: null,
        },
      }, {
        question_ref: "question-143-sibling",
        quest_ref: QUEST_REF,
        parent_question_ref: QUESTION_REF,
        title: "尚未绑定的旁支问题",
        objective: "这个旁支不应被误标为当前攻克。",
        content_ref: "question-content-143-sibling",
        content_hash: "4".repeat(64),
        schema_ref: "meta-research/question/v1",
        question_receipt_ref: "question-receipt-143-sibling",
        lifecycle_status: "active",
        lifecycle_revision: 1,
        cycle_binding: {
          status: "not_bound",
          cycle_ref: null,
          foreground: null,
          reason: { code: "current_foreground_not_bound" },
        },
        related_human_requests: { status: "ready", items: [], reason: null },
      }],
    },
    human_collaboration: {
      ...base.human_collaboration,
      companion: {
        ...base.human_collaboration.companion,
        status: "ready",
        scope_ref: `quest:${QUEST_REF}`,
      },
      human_requests: {
        ...base.human_collaboration.human_requests,
        status: "ready",
        waiting: {
          scope: "local",
          safe_meaningful_runnable_exists: true,
          other_blockers: [],
        },
        items: [],
      },
    },
    idea_stage: {
      eligibility: {
        status: "not_eligible",
        cycle_ref: CYCLE_REF,
        question_ref: QUESTION_REF,
        reason: { code: "idea_route_unavailable" },
      },
      stage_run_request: null,
      run: null,
      outcome_acceptance: {
        status: "not_attempted",
        content: { status: "not_attempted" },
        domain: { status: "not_attempted" },
      },
      stage_commit: null,
      typed_skip: { status: "skipped", basis_refs: ["idea-set-143"] },
    },
    plan_stage: {
      eligibility: {
        status: "not_eligible",
        cycle_ref: CYCLE_REF,
        question_ref: QUESTION_REF,
        reason: { code: "plan_route_unavailable" },
      },
      stage_run_request: null,
      run: null,
      plan_acceptance: {
        status: "not_attempted",
        content: { status: "not_attempted" },
        domain: { status: "not_attempted" },
      },
      stage_commit: null,
      typed_skip: { status: "skipped", basis_refs: ["formal-plan-143"] },
    },
    bundle_stage: {
      eligibility: {
        status: "consumed",
        cycle_ref: CYCLE_REF,
        question_ref: QUESTION_REF,
        formal_plan_ref: "formal-plan-143",
        reason: null,
      },
      stage_run_request: null,
      run: null,
      target_graph: {
        status: "accepted",
        targets: [{
          target_ref: "target-143-a",
          target_key: "检验关键假设 A",
          spec_hash: "4".repeat(64),
          dependency_refs: [],
          target_run_ref: "target-run-143-a",
          status: "running",
        }],
        frontier: ["target-143-a"],
      },
      target_commits: [],
      baseline_pool: [],
      disposition: {
        status: "realized",
        target_count: 1,
        target_commit_count: 0,
        reason: null,
      },
      bundle_report: {
        status: "accepted",
        report_ref: "bundle-report-143",
        disposition: "realized",
      },
      stage_commit: {
        status: "committed",
        commit_ref: "bundle-stage-commit-143",
        cycle_ref: CYCLE_REF,
        stage: "Bundle",
        disposition: "completed",
        next_stage: "Reasoning",
      },
    },
    reasoning_stage: {
      eligibility: {
        status: "eligible",
        cycle_ref: CYCLE_REF,
        question_ref: QUESTION_REF,
        reason: null,
      },
      stage_run_request: null,
      run: null,
      reasoning_acceptance: {
        status: "not_attempted",
        content: { status: "not_attempted" },
        domain: { status: "not_attempted" },
      },
      transition: { status: "not_attempted" },
      stage_commit: null,
    },
  };
}

// Exercise the research timeline over the same read-only public contracts.
function timelineSession(ref: string, kind: RootSession["kind"], title: string, cycleRef: string | null,
  status: RootSession["status"], extras: Partial<RootSession> = {}): RootSession {
  return {
    session_ref: ref, root_session_ref: ref, kind, title, stage: kind === "target" ? "bundle" : null,
    related_stages: kind === "target" ? ["bundle"] : [], scope_label: cycleRef ? "当前轮" : "Quest 共享",
    status, is_executing: status === "executing", is_current: null, owner_session_ref: null,
    run_ref: `run-${ref}`, target_ref: kind === "target" ? `target-${ref}` : null,
    cycle_ref: cycleRef, question_ref: cycleRef ? `question-${cycleRef}` : null,
    created_at: SOURCE_TIME, updated_at: SOURCE_TIME, operations: [], ...extras,
  };
}

function timelineArtifact(stage: "idea" | "plan" | "bundle" | "reasoning",
  epoch: number, content: Record<string, unknown> | null, status: "accepted" | "skipped" = "accepted") {
  return { stage, status, epoch, source: { outcome_ref: `outcome-${stage}-${epoch}` }, content, reason: null };
}

const CURRENT_QUESTION_SUMMARY = "确认跨模态一致性约束在异质基准上的迁移增益能否复现。";
const CURRENT_PLAN_SUMMARY = "在五个异质基准上验证迁移增益，并通过消融实验辨别一致性约束的作用。";
const CURRENT_BUNDLE_SUMMARY = "核验被试划分和预处理口径，排除实验评测中的数据泄漏。";
const CURRENT_TARGET_SUMMARY = "使用被试独立划分复核脑电评测，优先核验训练集与测试集的边界。";

function recorderNode(kind: TimelineSummaryNode["kind"], questionRef: string, cycleRef: string | null,
  summary: string | null, extra: Partial<TimelineSummaryNode> = {}): TimelineSummaryNode {
  const node = { kind, question_ref: questionRef, cycle_ref: cycleRef, stage: null, target_ref: null, summary,
    status: "ready" as const, source_hash: "source-v1", summarized_source_hash: "source-v1", updated_at: SOURCE_TIME,
    sources: [{ ref: `record-${cycleRef ?? questionRef}`, label: "研究记录与已接纳结果" }], ...extra };
  const node_key = kind === "question" ? `question:${questionRef}` : kind === "cycle" ? `cycle:${cycleRef}`
    : kind === "stage" ? `stage:${cycleRef}:${node.stage}` : `target:${cycleRef}:${node.target_ref}`;
  return { ...node, node_key };
}

async function openTimeline(page: Page, { runningBundle = false, secondTargetFirst = false, summaryMode = "ready" as "ready" | "pending" } = {}) {
  await page.setViewportSize({ width: 1440, height: 900 });
  const snapshot = currentCycleSnapshot(JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8")));
  const foreground = snapshot.research_control.foreground;
  const currentQuestionCopy = { title: "异质基准下的一致性约束增益能否复现？", objective: "在五个异质基准上，跨模态一致性约束的迁移增益能否复现？" };
  Object.assign(snapshot.research_space.current_question, currentQuestionCopy);
  Object.assign(snapshot.question_tree.items[0], currentQuestionCopy);
  snapshot.bundle_stage.target_graph.targets[0].target_key = "五基准扩展评测";
  if (runningBundle) {
    foreground.stage = "bundle";
    foreground.epoch = 3;
    snapshot.idea_stage.typed_skip = null;
    snapshot.plan_stage.typed_skip = null;
    snapshot.bundle_stage.stage_commit = null;
    snapshot.bundle_stage.bundle_report = null;
    snapshot.bundle_stage.disposition.status = "running";
    snapshot.bundle_stage.run = { status: "running", run_ref: "bundle-run-143" };
    snapshot.bundle_stage.target_graph.targets[0].target_key = "pilot_subject_level_eeg";
    snapshot.reasoning_stage.eligibility.status = "not_eligible";
    snapshot.research_control.managed_runs = [{
      ...snapshot.research_control.managed_runs.find((run: JsonRecord) => run.run_kind === "bundle_stage"),
      status: "running", terminal_reason: null, cleanup_status: "none",
    }];
  }
  const overview: ResearchOverviewData = {
    schema_ref: "meta-research/research-overview/v1", status: "ready", quest_ref: QUEST_REF, question_ref: QUESTION_REF,
    cycle_ref: CYCLE_REF, cycle_ordinal: 3, foreground, findings: { quest: [], question: [], cycle: [] }, reason: null,
    cycles: [
      { cycle_ref: "cycle-r1", question_ref: "question-r1", ordinal: 1, stages: {
        idea: [timelineArtifact("idea", 1, { kind: "IdeaSet", candidates: [
          { key: "C1", direction: "以跨模态一致性损失对齐表征", rationale: "已有工作缺少跨模态一致性的可控检验，先在小规模基准上验证增益是否稳定。", unknowns: "一致性约束可能损害模态内判别", evidence_refs: [] },
          { key: "C2", direction: "仅微调投影层", rationale: "改动最小，作为对照组保留。", unknowns: "", evidence_refs: [] }],
          recommendation: "优先验证候选一，保留候选二作为对照，两周内给出初步结论。", no_viable: null })],
        plan: [timelineArtifact("plan", 2, {
          rationale: "优先覆盖核心增益与消融归因。",
          obligations: [
            { key: "O1", statement: "对齐后的表征是否带来稳定的零样本迁移增益？", minimum_support: "两个基准同时为正", status: "gap", evidence_uses: [], gap_reason: "待评测" },
            { key: "O2", statement: "增益是否主要来自一致性约束本身？", minimum_support: "消融对照", status: "gap", evidence_uses: [], gap_reason: "待消融" },
          ],
          work_briefs: [
            { key: "E1", obligation_keys: ["O1"], goal: "在两个公开基准上评测对齐增益与方差", design_and_constraints: "固定种子三组", idea_refs: ["C1"] },
            { key: "E2", obligation_keys: ["O2"], goal: "消融一致性损失项，定位增益来源", design_and_constraints: "单因素对照", idea_refs: ["C1", "C2"] },
          ],
          bundle_disposition: "work_required",
        })],
        bundle: [timelineArtifact("bundle", 3, { disposition: "completed", realized_experiment_keys: ["E1", "E2"], remaining_experiment_keys: [] })],
        reasoning: [timelineArtifact("reasoning", 4, { essence: "跨模态一致性约束带来稳定的零样本迁移增益，且增益主要来自该约束本身。", big_picture: "为扩大验证范围提供直接依据。", key_findings: [{ statement: "跨模态一致性约束带来稳定增益。", evidence_refs: ["ev-1"] }], cruxes: [], reframing: null, question_impacts: [] })],
      } },
      { cycle_ref: "cycle-r2", question_ref: "question-r2", ordinal: 2, stages: {
        idea: [timelineArtifact("idea", 1, null, "skipped")],
        plan: [timelineArtifact("plan", 2, {
          rationale: "扩大样本验证稳定性。",
          obligations: [{ key: "O3", statement: "更大样本下增益是否保持？", minimum_support: "十个基准", status: "gap", evidence_uses: [], gap_reason: "待扩展" }],
          work_briefs: [{ key: "E3", obligation_keys: ["O3"], goal: "扩大到十个基准的一致性评测", design_and_constraints: "固定协议", idea_refs: [] }],
          bundle_disposition: "work_required",
        })],
        bundle: [timelineArtifact("bundle", 3, { disposition: "partial", realized_experiment_keys: ["E3"], remaining_experiment_keys: ["E4"] })],
        reasoning: [timelineArtifact("reasoning", 4, { essence: "多数基准增益为正，但小样本基准出现回落，证据尚不充分。", big_picture: "需在异质基准上补足样本。", key_findings: [], cruxes: [{ problem: "小样本回落", why_critical: "影响泛化判断" }], reframing: null, question_impacts: [] })],
      } },
      { cycle_ref: CYCLE_REF, question_ref: QUESTION_REF, ordinal: 3, stages: {
        idea: [timelineArtifact("idea", 1, { kind: "IdeaSet", candidates: [
          { key: "C3", direction: "延续第二轮方向，补足样本规模并控制基准异质性", rationale: "直接回应上一轮证据不足的问题。", unknowns: "", evidence_refs: [] }],
          recommendation: "本轮先完成扩展评测，再决定是否调整一致性约束形式。", no_viable: null })],
        plan: [timelineArtifact("plan", 2, {
          rationale: "补足异质基准验证。",
          obligations: [{ key: "O4", statement: "异质基准上的增益是否可复现？", minimum_support: "五个基准", status: "gap", evidence_uses: [], gap_reason: "待验证" }],
          work_briefs: [
            { key: "E5", obligation_keys: ["O4"], goal: "五个异质基准上的扩展评测", design_and_constraints: "控制异质性", idea_refs: ["C3"] },
            { key: "E6", obligation_keys: ["O4"], goal: "约束形式的敏感性分析", design_and_constraints: "参数扫描", idea_refs: ["C3"] },
          ],
          bundle_disposition: "work_required",
        })],
        bundle: [timelineArtifact("bundle", 3, { disposition: "partial", realized_experiment_keys: ["E5"], remaining_experiment_keys: ["E6", "E7"] })],
      } },
    ],
  };
  const catalog: RootSessions = {
    schema_ref: "meta-research/root-sessions/v1", quest_ref: QUEST_REF, observed_at: SOURCE_TIME + 60,
    sessions: [
      timelineSession("target-r1", "target", "Target T1 · 小规模基准验证", "cycle-r1", "completed", { short_title: "Target T1", question_ref: "question-r1" }),
      timelineSession("target-r2", "target", "Target T2 · 扩大样本试点", "cycle-r2", "completed", { short_title: "Target T2", question_ref: "question-r2" }),
      timelineSession("target-r3a", "target", "Target T3 · 五基准扩展评测", CYCLE_REF, "executing", { short_title: "Target T3", question_ref: QUESTION_REF, target_ref: "target-143-a", run_ref: "target-run-143-a" }),
      timelineSession("target-r3b", "target", "Target T4 · 约束敏感性补测", CYCLE_REF, "pending", { short_title: "Target T4", question_ref: QUESTION_REF }),
    ],
    active_session_refs: ["target-r3a"], limited: false, reasons: [],
  };
  if (runningBundle) {
    delete overview.cycles[2].stages.bundle;
    catalog.sessions = [timelineSession("target-r3a", "target", "Target T1 · pilot_subject_level_eeg", CYCLE_REF, "executing", {
      short_title: "Target T1", question_ref: QUESTION_REF,
      target_ref: "target-143-a", run_ref: "target-run-143-a", is_current: true,
    })];
  }
  if (secondTargetFirst) {
    snapshot.bundle_stage.target_graph.targets[0].status = "pending";
    snapshot.bundle_stage.target_graph.targets[0].target_run_ref = null;
    snapshot.bundle_stage.target_graph.targets.push({
      target_ref: "target-143-b", target_key: "约束敏感性补测", spec_hash: "5".repeat(64), dependency_refs: [], target_run_ref: "target-run-143-b", status: "running",
    });
    catalog.sessions = [timelineSession("target-r3b", "target", "Target T2 · 约束敏感性补测", CYCLE_REF, "executing", {
      short_title: "Target T2", question_ref: QUESTION_REF, target_ref: "target-143-b", run_ref: "target-run-143-b", is_current: true,
    })];
    catalog.active_session_refs = ["target-r3b"];
  }
  const recorder: { data: TimelineSummaries; httpStatus: number } = {
    httpStatus: 200,
    data: { schema_ref: "meta-research/timeline-summaries/v1", quest_ref: QUEST_REF, revision: 1, observed_at: SOURCE_TIME,
      nodes: overview.cycles.flatMap(cycle => [
        recorderNode("question", cycle.question_ref, null, cycle.question_ref === QUESTION_REF ? CURRENT_QUESTION_SUMMARY
          : cycle.ordinal === 1 ? "验证跨模态一致性约束能否稳定改善零样本迁移。" : "考察扩大样本规模后迁移增益的稳定性。"),
        recorderNode("cycle", cycle.question_ref, cycle.cycle_ref, cycle.ordinal === 3 ? "扩展至五个异质基准，并补充约束形式的敏感性验证。" : `本轮已积累实验依据，继续检验跨模态增益的适用范围。`),
        ...(["idea", "plan", "bundle", "reasoning"] as const).map(stage => recorderNode("stage", cycle.question_ref, cycle.cycle_ref,
          stage === "idea" ? "保留一致性约束方向，优先补足样本规模和基准异质性的证据。"
            : stage === "plan" ? CURRENT_PLAN_SUMMARY : stage === "bundle" ? CURRENT_BUNDLE_SUMMARY
              : "结合实验发现辨别稳定增益与证据缺口，避免提前作出确定结论。", { stage })),
      ]) },
  };
  const targetRows = new Map<string, TimelineSummaryNode>();
  for (const session of catalog.sessions) {
    if (!session.target_ref || !session.cycle_ref || !session.question_ref) continue;
    targetRows.set(session.target_ref, recorderNode("target", session.question_ref, session.cycle_ref,
      session.target_ref === "target-143-a" ? CURRENT_TARGET_SUMMARY : `围绕${session.title.replace(/^Target\s+T\d+\s*[·:：]\s*/, "")}保留可核验的实验记录。`, { target_ref: session.target_ref }));
  }
  for (const target of snapshot.bundle_stage.target_graph.targets) {
    if (!targetRows.has(target.target_ref)) targetRows.set(target.target_ref, recorderNode("target", QUESTION_REF, CYCLE_REF,
      target.target_ref === "target-143-a" ? CURRENT_TARGET_SUMMARY : "补充约束敏感性实验，检验评测结论对方法选择的依赖。", { target_ref: target.target_ref }));
  }
  recorder.data.nodes.push(...targetRows.values());
  if (summaryMode === "pending") recorder.data.nodes = recorder.data.nodes.map(node => ({ ...node, summary: null, status: "pending", summarized_source_hash: null, updated_at: null }));
  const errors: string[] = [];
  const reads = { overview: 0, summaries: 0, roots: 0, summaryQuests: [] as string[] };
  const runtime: { status: JsonRecord | null } = { status: null };
  const history = { quests: [{ quest_ref: QUEST_REF, goal: snapshot.research_space.current_quest.goal }],
    questions: overview.cycles.map(cycle => ({ question_ref: cycle.question_ref, name: cycle.question_ref, status: "active" })),
    otherOverview: null as ResearchOverviewData | null, status: 200, pageSize: 100 };
  page.on("pageerror", error => errors.push(error.message));
  const webRoot = process.env.META_RESEARCH_WEB_DIST ?? resolve(import.meta.dirname, "../../src/meta_research/web_dist");
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (request.method() !== "GET") return route.abort();
    if (url.origin !== "http://timeline.test") return route.abort();
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/status" && runtime.status) return json(runtime.status);
    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: "event: snapshot.required\ndata: {}\n\n" });
    if (url.pathname === "/api/v1/research-timeline/quests" || url.pathname === "/api/v1/research-library/questions") {
      const requestedQuest = url.searchParams.get("quest_ref");
      const items = url.pathname.endsWith("/quests") ? history.quests : requestedQuest === QUEST_REF ? history.questions
        : requestedQuest === overview.quest_ref ? snapshot.question_tree.items.map((item: JsonRecord) => ({ question_ref: item.question_ref, name: item.title, status: "active" })) : [];
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const size = Math.min(history.pageSize, Number(url.searchParams.get("limit") ?? 100));
      return json({ schema_ref: "meta-research/timeline-quests/v1", items: items.slice(offset, offset + size), next_offset: offset + size < items.length ? offset + size : null }, history.status);
    }
    if (url.pathname === "/api/v1/research-overview") { reads.overview += 1; return json(url.searchParams.get("quest_ref") === overview.quest_ref ? overview : history.otherOverview, history.status); }
    if (/^\/api\/v1\/quests\/[^/]+\/timeline-summaries$/.test(url.pathname)) {
      reads.summaries += 1;
      reads.summaryQuests.push(decodeURIComponent(url.pathname.split("/")[4]));
      return json(recorder.data, recorder.httpStatus);
    }
    if (url.pathname === `/api/v1/quests/${QUEST_REF}/root-sessions`) { reads.roots += 1; return json(catalog); }
    if (url.pathname.startsWith("/api/")) return route.abort();
    if (url.pathname !== "/" && !/^\/assets\/[\w.-]+$/.test(url.pathname)) return route.abort();
    const file = resolve(webRoot, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: extname(file) === ".js" ? "application/javascript" : extname(file) === ".css" ? "text/css" : "text/html", body: await readFile(file) });
  });
  await page.goto("http://timeline.test/?workspace=1", { waitUntil: "domcontentloaded" });
  const timeline = page.getByRole("region", { name: "研究时间线", exact: true });
  await timeline.scrollIntoViewIfNeeded();
  return { timeline, errors, snapshot, overview, catalog, recorder, reads, runtime, history };
}

export { openTimeline, QUEST_REF, CYCLE_REF, QUESTION_REF, SOURCE_TIME, CURRENT_QUESTION_SUMMARY, CURRENT_PLAN_SUMMARY, CURRENT_BUNDLE_SUMMARY, CURRENT_TARGET_SUMMARY, timelineSession, recorderNode };
