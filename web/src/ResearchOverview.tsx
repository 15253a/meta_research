import { useCallback, useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { BundleSummaryView, PublicSnapshot } from "./api";
import "./research-overview.css";
import { SpectrumStages, spectrumStage } from "./Spectrum";
import { StageRootSessions, focusResearchOutput, rootSessionStatus, type RootConversationsModel } from "./RootConversations";
import { BoundedDetails, PageWindow } from "./BoundedDetails";
import type { RootSession } from "./rootSessionsApi";
import { rootSessionStatusUncertain } from "./rootSessionObservation";
import { useTimelineSummaries, type TimelineSummaryNode } from "./timelineSummaries";
import { MetaTrace } from "./MetaTrace";
import { useResearchMotion } from "./ResearchMotion";
import { useTimelineHistory } from "./timelineHistoryApi";
import {
  mergeOverviewTimelineTargets,
  type MergedTimelineTarget,
  type OverviewCycleTarget,
  type OverviewTargetMetricRow,
} from "./targetResearchFacts";
import {
  describeQuestCompletionState,
  findAuthoritativeBlocksForStage,
  findHardBlockAlerts,
  formatSubmissionRevisionBanner,
} from "./runtimeAlerts";

export type OverviewStage = "idea" | "plan" | "bundle" | "reasoning";
export type OverviewSource = {
  commit_ref?: string | null;
  request_ref?: string | null;
  run_ref?: string | null;
  outcome_ref?: string | null;
  content_ref?: string | null;
  content_hash?: string | null;
  [key: string]: unknown;
};
export type OverviewFinding = {
  text: string;
  text_field?: string;
  quest_ref: string;
  question_ref: string;
  cycle_ref: string;
  cycle_ordinal: number | null;
  stage: "reasoning";
  epoch: number;
  source: OverviewSource;
};
export type OverviewStageArtifact = {
  stage: OverviewStage;
  status: "accepted" | "report_accepted" | "skipped" | "unavailable";
  epoch: number;
  source: OverviewSource;
  content: Record<string, unknown> | null;
  transition?: Record<string, unknown> | null;
  reason: { code: string } | null;
};
export type OverviewIdeaSkeleton = {
  kind?: string | null;
  candidates: { key?: string; title: string; summary?: string | null; unknowns?: string }[];
  recommendation?: string | null;
  no_viable?: { summary?: string; considered?: { approach?: string; why_unviable?: string }[] } | null;
};
export type OverviewPlanSkeleton = {
  rationale?: string | null;
  obligations?: { key: string; statement: string; status?: string }[];
  work_briefs: { key: string; title: string; goal?: string | null; obligation_keys?: string[]; metric_keys?: string[] }[];
  bundle_disposition?: string | null;
};
export type OverviewReasoningSkeleton = {
  essence?: string | null;
  big_picture?: string | null;
  key_findings_count?: number | null;
  cruxes_count?: number | null;
  reframing?: string | null;
  transition_kind?: string | null;
  transition_label?: string | null;
};
export type OverviewCycle = {
  cycle_ref: string;
  question_ref: string;
  ordinal: number | null;
  stages: Partial<Record<OverviewStage, OverviewStageArtifact[]>>;
  idea?: OverviewIdeaSkeleton;
  plan?: OverviewPlanSkeleton;
  bundle_summary?: BundleSummaryView | null;
  targets?: OverviewCycleTarget[];
  reasoning?: OverviewReasoningSkeleton;
  stage_sessions?: Partial<Record<OverviewStage, string>>;
};
export type ResearchOverviewData = {
  schema_ref: "meta-research/research-overview/v1";
  projection_hash?: string;
  status: "ready" | "limited" | "idle";
  quest_ref: string | null;
  question_ref: string | null;
  cycle_ref: string | null;
  cycle_ordinal: number | null;
  foreground: PublicSnapshot["research_control"]["foreground"];
  findings: { quest: OverviewFinding[]; question: OverviewFinding[]; cycle: OverviewFinding[] };
  cycles: OverviewCycle[];
  reason: { code: string } | null;
};

export function overviewQuestRef(snapshot: PublicSnapshot | null): string | null {
  const current = snapshot?.research_space.current_quest;
  if (current?.status === "ready" && current.quest_ref) return current.quest_ref;
  return snapshot?.research_control.foreground?.quest_ref ?? snapshot?.research_control.quest_ref ?? null;
}

/** Read-only projection. Request identity is checked before exposing a result. */
export function useResearchOverview(snapshot: PublicSnapshot | null, active = true, refreshOnRevision = true, milestoneTick = 0) {
  const questRef = overviewQuestRef(snapshot);
  const cycleRef = snapshot?.research_control.foreground?.cycle_ref ?? null;
  const questionRef = snapshot?.research_control.foreground?.question_ref ?? null;
  // Visible summaries refresh when a stage/result/target commit changes or a milestone fires.
  const revision = refreshOnRevision ? snapshot?.revision : undefined;
  const resultVersion = JSON.stringify([
    snapshot?.research_control.foreground?.stage, snapshot?.research_control.foreground?.epoch,
    snapshot?.idea_stage?.stage_commit, snapshot?.idea_stage?.outcome_acceptance?.outcome_ref,
    snapshot?.plan_stage?.stage_commit, snapshot?.plan_stage?.plan_acceptance?.outcome_ref,
    snapshot?.bundle_stage?.stage_commit, snapshot?.bundle_stage?.disposition?.report_disposition,
    snapshot?.bundle_stage?.target_commits.length, snapshot?.bundle_stage?.target_graph.targets.length,
    snapshot?.reasoning_stage?.stage_commit, snapshot?.reasoning_stage?.reasoning_acceptance?.outcome_ref,
    milestoneTick,
  ]);
  const identity = JSON.stringify([snapshot?.revision_domain, questRef, cycleRef, questionRef]);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ identity: string; data: ResearchOverviewData | null; error: string | null; loading: boolean }>({ identity: "", data: null, error: null, loading: false });
  const retry = useCallback(() => setAttempt(value => value + 1), []);
  const queryVersion = JSON.stringify([resultVersion, revision, attempt]);
  const latestQueryVersion = useRef(queryVersion);
  latestQueryVersion.current = queryVersion;
  const refresh = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (!active || !questRef) return;
    const controller = new AbortController();
    let running = false;
    let failures = 0;
    let retryAt = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let requestedVersion: string | null = null;
    const read = async () => {
      if (controller.signal.aborted || running || requestedVersion === latestQueryVersion.current) return;
      clearTimeout(retryTimer);
      if (Date.now() < retryAt) {
        retryTimer = setTimeout(() => { requestedVersion = null; void read(); }, retryAt - Date.now());
        return;
      }
      running = true;
      requestedVersion = latestQueryVersion.current;
      const request = new AbortController();
      const cancel = () => request.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const deadline = setTimeout(cancel, 22_000);
      let retryAfter = 0;
      setResult(previous => ({ identity, data: previous.identity === identity ? previous.data : null, error: null, loading: true }));
      try {
        const response = await fetch(`/api/v1/research-overview?${new URLSearchParams({ quest_ref: questRef })}`, {
          credentials: "same-origin", headers: { Accept: "application/json" }, signal: request.signal,
        });
        if (response.status === 503) {
          const value = response.headers.get("Retry-After");
          const seconds = value === null ? NaN : Number(value);
          retryAfter = Number.isFinite(seconds) ? Math.max(0, seconds * 1000) : Math.max(0, Date.parse(value ?? "") - Date.now()) || 0;
        }
        if (!response.ok) throw new Error(`research_overview_unavailable:${response.status}`);
        const data = await response.json() as ResearchOverviewData;
        if (data.schema_ref !== "meta-research/research-overview/v1" || !Array.isArray(data.cycles)
          || !data.findings || !Array.isArray(data.findings.quest) || !Array.isArray(data.findings.question) || !Array.isArray(data.findings.cycle)) {
          throw new Error("research_overview_invalid_response");
        }
        if (data.quest_ref !== questRef || (cycleRef && data.cycle_ref !== cycleRef) || (questionRef && data.question_ref !== questionRef)) {
          throw new Error("research_overview_scope_changed");
        }
        if (!controller.signal.aborted) { failures = 0; retryAt = 0; setResult({ identity, data, error: null, loading: false }); }
      } catch (caught) {
        if (!controller.signal.aborted) {
          failures++;
          setResult(previous => ({ identity, data: previous.identity === identity ? previous.data : null, error: caught instanceof Error ? caught.message : "research_overview_unavailable", loading: false }));
          retryAt = Date.now() + Math.max(retryAfter, Math.min(2_000 * 2 ** Math.min(failures - 1, 4), 30_000));
          retryTimer = setTimeout(() => { requestedVersion = null; void read(); }, retryAt - Date.now());
        }
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener("abort", cancel);
        running = false;
        // Same-scope revisions must not cancel a slow history read. Deliver
        // that cut first, then coalesce intervening updates into one new read.
        if (!controller.signal.aborted && requestedVersion !== latestQueryVersion.current) void read();
      }
    };
    refresh.current = read;
    void read();
    return () => { controller.abort(); clearTimeout(retryTimer); if (refresh.current === read) refresh.current = null; };
  }, [active, questRef, cycleRef, questionRef, identity]);
  useEffect(() => { refresh.current?.(); }, [queryVersion]);

  const current = active && questRef && result.identity === identity;
  return { data: current ? result.data : null, error: current ? result.error : null, loading: current ? result.loading : false, retry };
}

const stages: OverviewStage[] = ["idea", "plan", "bundle", "reasoning"];
const stageNames: Record<OverviewStage, string> = { idea: "研究思路", plan: "研究计划", bundle: "执行与证据", reasoning: "研究判断" };
const dispositionNames: Record<string, string> = {
  supported: "已有证据支持",
  refuted: "已有反证",
  inconclusive: "尚无确定结论",
  answered: "已形成回答",
  unresolved: "尚待解决",
  completed: "已完成",
  committed: "已交付",
  closed: "已收口",
  close_bundle: "已收口",
  semantic_barrier: "遇到科学障碍",
  SemanticBarrier: "遇到科学障碍",
  technical_blocker: "执行遇阻",
  TechnicalBlocker: "执行遇阻",
  authorization_declined: "授权已拒绝",
  dependency_cancelled: "上游未启动，已取消",
  goal_cancelled: "目标调整，已取消",
  goal_work_disposition: "按目标调整停机",
  full: "已完成",
  none: "未执行",
  superseded: "已被新方案替代",
  cancel_pending: "正在中止",
  cancelled: "已取消",
  running: "运行中",
  pending: "待启动",
  no_new_work_required: "本轮无需新增工作",
  work_required: "需要开展工作",
  next_cycle: "建议进入下一轮",
  complete_quest: "建议结题确认",
  confirmed: "已确认",
  rejected: "已驳回，继续重新评估",
  ended: "已收口结束",
  partial: "部分完成",
};
const acceptedStatusNames: Record<OverviewStageArtifact["status"], string> = { accepted: "结果已接纳", report_accepted: "报告已接纳", skipped: "本轮已跳过", unavailable: "结果暂不可用" };

function isCycleReassessmentActive(
  foreground: PublicSnapshot["research_control"]["foreground"],
  cycle: OverviewCycle | null | undefined,
  node?: TimelineSummaryNode,
): boolean {
  if (node?.reassessment_pending) return true;
  if (!foreground || !cycle || foreground.cycle_ref !== cycle.cycle_ref) return false;
  if (foreground.stage.toLowerCase() !== "reasoning") return false;
  const reasoningEpochs = (cycle.stages.reasoning ?? []).map(item => item.epoch);
  const latestEpoch = reasoningEpochs.length ? Math.max(...reasoningEpochs) : 0;
  return foreground.epoch > latestEpoch;
}

export function cycleOrdinalLabel(ordinal: number | null | undefined): string {
  return typeof ordinal === "number" && Number.isInteger(ordinal) && ordinal > 0 ? `第 ${ordinal} 轮` : "轮次待确认";
}

function scopedOverview(snapshot: PublicSnapshot, overview?: ResearchOverviewData | null) {
  const foreground = snapshot.research_control.foreground;
  return overview?.quest_ref === overviewQuestRef(snapshot)
    && (!foreground || (overview?.cycle_ref === foreground.cycle_ref && overview?.question_ref === foreground.question_ref)) ? overview : null;
}

function latestFinding(items: OverviewFinding[]) {
  // The authenticated projection returns newest-first, retaining its source order.
  return items.find(item => typeof item.text === "string" && item.text.trim());
}

export type ResearchRuntimeState =
  | "absent"
  | "unknown"
  | "paused"
  | "waiting"
  | "running"
  | "advancing"
  | "completed"
  | "awaiting_quest_completion"
  | "awaiting_bundle_synthesis"
  | "awaiting_reasoning"
  | "idle"
  | "blocked";

export function cycleRuntime(snapshot: PublicSnapshot): { state: ResearchRuntimeState; label: string; running: boolean; executionPrevented?: boolean } {
  const foreground = snapshot.research_control.foreground;
  const completion = snapshot.quest_completion?.current;
  const completionMatchesQuest = Boolean(
    completion && (!foreground?.quest_ref || !completion.quest?.quest_ref || completion.quest.quest_ref === foreground.quest_ref),
  );
  if (completion && completionMatchesQuest) {
    const phase = describeQuestCompletionState(completion);
    if (phase.phase === "ended") {
      return { state: "completed", label: phase.runtimeLabel, running: false, executionPrevented: true };
    }
    if (phase.phase === "verifying") {
      return { state: "advancing", label: phase.runtimeLabel, running: false, executionPrevented: true };
    }
    if (phase.phase === "awaiting") {
      return { state: "awaiting_quest_completion", label: phase.runtimeLabel, running: false, executionPrevented: true };
    }
  }
  if (!foreground) return { state: "absent", label: "尚未进入研究轮次", running: false };
  if (snapshot.research_control.status !== "ready") return { state: "unknown", label: "当前运行状态暂不可确认", running: false, executionPrevented: true };
  const stageKey = foreground.stage.toLowerCase() as OverviewStage;
  const stage = stageNames[stageKey] ?? "当前阶段";
  if (["completed", "closed"].includes(foreground.status)) return { state: "completed", label: "本轮已结束", running: false, executionPrevented: true };
  if (["paused", "suspended"].includes(foreground.status) || foreground.grant_status === "suspended") return { state: "paused", label: `${stage} · 已暂停`, running: false, executionPrevented: true };
  if (["blocked", "waiting", "revoked", "abandoned"].includes(foreground.status) || ["revoked", "abandoned"].includes(foreground.grant_status)) return { state: "waiting", label: `${stage} · 等待继续条件`, running: false, executionPrevented: true };
  const projection = ({ idea: snapshot.idea_stage, plan: snapshot.plan_stage, bundle: snapshot.bundle_stage, reasoning: snapshot.reasoning_stage })[stageKey];
  const request = projection?.stage_run_request;
  const binding = request?.accepted_question_binding;
  // A previous stage or epoch can remain active in managed_runs. It is not evidence
  // that the currently displayed stage is executing.
  const exact = projection && (request?.cycle_ref === foreground.cycle_ref || projection.eligibility.cycle_ref === foreground.cycle_ref)
    && (!projection.eligibility.cycle_ref || projection.eligibility.cycle_ref === foreground.cycle_ref)
    && (!projection.eligibility.question_ref || projection.eligibility.question_ref === foreground.question_ref)
    && (!request?.cycle_ref || request.cycle_ref === foreground.cycle_ref)
    && (request?.epoch == null || request.epoch === foreground.epoch)
    && (!binding?.question_ref || binding.question_ref === foreground.question_ref)
    && (!binding?.quest_ref || binding.quest_ref === foreground.quest_ref);
  const run = exact ? projection.run : null;
  const current = run?.run_ref ? snapshot.research_control.managed_runs.filter(item => item.run_ref === run.run_ref && item.quest_ref === foreground.quest_ref && item.cycle_ref === foreground.cycle_ref && (item.epoch == null || item.epoch === foreground.epoch)) : [];
  const statuses = [run?.status, ...current.map(item => item.status)];
  if (statuses.some(status => status === "paused" || status === "suspended")) return { state: "paused", label: `${stage} · 已暂停`, running: false, executionPrevented: true };
  if (run?.blocker || statuses.some(status => status === "blocked" || status === "waiting" || status?.startsWith("waiting_"))) return { state: "waiting", label: `${stage} · 等待继续条件`, running: false };
  if (statuses.some(status => status === "active" || status === "running")) return { state: "running", label: `${stage} · 执行中`, running: true };
  if (statuses.some(status => status === "completed" || status === "succeeded")) return { state: "completed", label: `${stage} · 本次输出已结束`, running: false };
  return { state: "idle", label: `${stage} · 暂无新的执行状态`, running: false };
}

type OverviewProps = {
  snapshot: PublicSnapshot;
  overview?: ResearchOverviewData | null;
  error?: string | null;
  onRetry?: () => void;
  onOpenWriting: () => void;
  connected?: boolean;
  rootConversations?: RootConversationsModel;
};

export function ResearchOverview({ snapshot, overview, error, onRetry, onOpenWriting, connected = true, rootConversations }: OverviewProps) {
  const data = scopedOverview(snapshot, overview);
  const scope = JSON.stringify([overviewQuestRef(snapshot), snapshot.research_control.foreground?.cycle_ref, snapshot.research_control.foreground?.question_ref]);
  const [detailSelection, setDetailSelection] = useState<{ scope: string; kind: "quest" | "question" | "cycle" } | null>(null);
  const detail = detailSelection?.scope === scope ? detailSelection.kind : null;
  const setDetail = (kind: "quest" | "question" | "cycle" | null) => setDetailSelection(kind ? { scope, kind } : null);
  useEffect(() => setDetailSelection(null), [scope]);
  const findings = data?.findings ?? { quest: [], question: [], cycle: [] };
  const quest = latestFinding(findings.quest);
  const question = latestFinding(findings.question);
  const cycle = latestFinding(findings.cycle);
  const latestMilestone = data?.cycles.flatMap(item => stages.flatMap(stage =>
    (item.stages[stage] ?? []).filter(result => ["accepted", "report_accepted"].includes(result.status))
      .map(result => ({ cycle: item, stage: result.stage })),
  )).at(-1);
  const milestoneCopy = latestMilestone
    ? `${cycleOrdinalLabel(latestMilestone.cycle.ordinal)}已形成${stageNames[latestMilestone.stage]}结果`
    : null;
  const currentStage = spectrumStage(snapshot.research_control.foreground?.stage);
  const runtime = currentStage ? currentStageStatus(currentStage, snapshot, rootConversations) : cycleRuntime(snapshot);
  const motion = useResearchMotion<HTMLElement>(connected && runtime.state === "running");
  const runtimeLabel = connected ? runtime.label : `上次确认：${runtime.label}`;
  const labels = { quest: "研究进展", question: "本题发现", cycle: "本轮进展" };
  const empty = !overviewQuestRef(snapshot) ? "尚未建立研究" : data?.status === "limited" ? "发现暂不可确认" : data ? "尚未形成研究发现" : error ? "发现暂不可用" : "正在读取研究发现";
  const selectedFindings = detail ? findings[detail] : [];
  return <>
    <section className="research-overview" aria-label="研究进展、发现与写作产物" ref={motion.ref} data-motion-active={motion.active}>
      <button className="research-overview-item" onClick={() => setDetail("quest")}><span>研究进展 <MetaTrace variant="entry" /></span><strong>{quest?.text ?? milestoneCopy ?? empty}</strong><small>{quest ? "整个研究 · 最近进展" : milestoneCopy ? "阶段产物已形成 · 尚无研究结论" : "整个研究 · 最近进展"}</small></button>
      <button className="research-overview-item" onClick={() => setDetail("question")}><span>本题发现 <MetaTrace variant="entry" /></span><strong>{question?.text ?? empty}</strong><small>当前问题 · 已接纳的研究判断</small></button>
      <button className="research-overview-item research-overview-cycle" onClick={() => setDetail("cycle")}><span><i className={`research-overview-dot${motion.active ? " is-running" : ""}`} data-state={runtime.state} aria-hidden="true" />{cycleOrdinalLabel(data?.cycle_ordinal)} <MetaTrace variant="entry" working={connected && runtime.state === "running"} active={motion.active} /></span><strong>{runtimeLabel}</strong><small className="research-overview-finding">{cycle?.text ?? (error || data?.status === "limited" ? "本轮发现暂不可确认" : data ? "本轮发现尚未形成" : "本轮发现待载入")}</small></button>
      <button className="research-overview-item" onClick={onOpenWriting}><span>研究写作 <MetaTrace variant="entry" /></span><strong>报告、论文与演示稿</strong><small>在研究助手中制作和接续稿件</small></button>
    </section>
    {error && <p className="research-overview-availability" role="status">{data ? "发现更新暂不可用，保留已收到的结果。" : "研究发现暂不可用；对话与日志仍可阅读。"}{onRetry && <button onClick={onRetry}>重试</button>}</p>}
    {detail && <OverviewDialog title={labels[detail]} subtitle={detail === "quest" ? "整个研究的已接纳进展" : detail === "question" ? "当前问题的已接纳发现" : `${cycleOrdinalLabel(data?.cycle_ordinal)} · ${runtimeLabel}`} onClose={() => setDetail(null)}>
      {detail === "quest" && !quest && milestoneCopy ? <p className="overview-readable-text">{milestoneCopy}。可从顶部阶段入口查看对应产物。</p> : null}
      {detail === "cycle" && <p className="overview-readable-text">{runtimeLabel}。{!connected ? "连接中断，当前是否继续执行暂不可确认。" : "运行记录与科学发现分别展示。"}</p>}
      {selectedFindings.length ? <PageWindow key={detail} items={selectedFindings} size={8} label="研究判断分页" render={(finding, index) => <article className="overview-finding" key={`${finding.source.commit_ref ?? finding.source.content_ref}-${index}`}><div className="overview-result-meta"><span>{cycleOrdinalLabel(finding.cycle_ordinal)}</span><span>已接纳研究判断</span></div><p className="overview-readable-text">{finding.text}</p><SourceDetails source={{ ...finding.source, quest_ref: finding.quest_ref, question_ref: finding.question_ref, cycle_ref: finding.cycle_ref, epoch: finding.epoch, text_field: finding.text_field }} /></article>} /> : <p className="overview-empty">{empty}。形成正式结果后，将在这里显示原文和依据。</p>}
      {error && <p className="research-overview-availability">结果更新暂不可用。{onRetry && <button onClick={onRetry}>重试</button>}</p>}
    </OverviewDialog>}
  </>;
}

type StageHistoryProps = {
  rootConversations?: RootConversationsModel;
  onOpenOutput?: () => void;
  snapshot: PublicSnapshot;
  overview?: ResearchOverviewData | null;
  error?: string | null;
  loading?: boolean;
  onRetry?: () => void;
  onRequestOverview?: () => void;
  onStageResult?: (stage: OverviewStage, cycle: OverviewCycle | null, artifact: OverviewStageArtifact | null) => void;
};

/** Read the current work separately from the recorder's interpretation and scientific findings. */
export function ResearchBrief({ snapshot, overview, error, rootConversations, onOpenOutput }: {
  snapshot: PublicSnapshot; overview?: ResearchOverviewData | null; error?: string | null; rootConversations?: RootConversationsModel; onOpenOutput?: () => void;
}) {
  const data = scopedOverview(snapshot, overview);
  const foreground = snapshot.research_control.foreground;
  const stage = spectrumStage(foreground?.stage);
  const stageState = stage ? currentStageStatus(stage, snapshot, rootConversations) : cycleRuntime(snapshot);
  const running = stageState.state === "running";
  const motion = useResearchMotion<HTMLElement>(running);
  const summaries = useTimelineSummaries(overviewQuestRef(snapshot), motion.visible);
  const nodeKey = `cycle:${foreground?.cycle_ref}`;
  const node = summaries.nodes[nodeKey];
  const requests = snapshot.human_collaboration?.human_requests;
  const ownRequests = foreground && requests?.status === "ready" ? requests.items.filter(request => request.status === "open"
    && request.quest_ref?.replace(/^quest:/, "") === foreground?.quest_ref.replace(/^quest:/, "")) : [];
  const paused = ["paused", "suspended"].includes(foreground?.status ?? "") || foreground?.grant_status === "suspended" || stageState.state === "paused";
  const projection = stage ? ({ idea: snapshot.idea_stage, plan: snapshot.plan_stage, bundle: snapshot.bundle_stage, reasoning: snapshot.reasoning_stage })[stage] : null;
  const exactCycle = (projection?.stage_run_request?.cycle_ref ?? projection?.eligibility.cycle_ref) === foreground?.cycle_ref;
  const failed = !rootConversations?.error && !rootConversations?.context.stale && !rootConversations?.data?.limited && exactCycle
    && rootConversations?.sessions.some(session => session.cycle_ref === foreground?.cycle_ref
      && session.question_ref === foreground?.question_ref && session.is_current !== false && spectrumStage(session.stage) === stage && session.status === "failed"
      && (session.kind === "target" ? snapshot.bundle_stage?.target_graph.targets.some(target => target.target_ref === session.target_ref && target.target_run_ref === session.run_ref && (target.canonical_status ?? target.status) === "technical_blocker")
        : session.kind === "stage" && projection?.run?.run_ref === session.run_ref));
  const authBlock = findAuthoritativeBlocksForStage(
    rootConversations?.context.authoritativeBlocks ?? snapshot.authoritative_blocks,
    stage,
  )[0] ?? null;
  const hardBlock = findHardBlockAlerts(rootConversations?.context.checks, foreground, rootConversations?.context.healthAlerts)[0] ?? null;
  const revisionBanner = formatSubmissionRevisionBanner(rootConversations?.context.submissionRevision);
  const wait = authBlock ? authBlock.summary_zh
    : hardBlock ? `${hardBlock.component_label}受阻：${hardBlock.reason_zh}`
      : ownRequests.length ? `${ownRequests.length} 项求助待处理`
        : revisionBanner ? revisionBanner.text
          : failed ? "有工作受阻" : "";
  const finding = latestFinding(data?.findings.cycle ?? []) ?? latestFinding((data?.findings.question ?? []).filter(item => item.question_ref === foreground?.question_ref));
  const [findingOpen, setFindingOpen] = useState(false);
  const scope = JSON.stringify([foreground?.quest_ref, foreground?.question_ref, foreground?.cycle_ref]);
  useEffect(() => setFindingOpen(false), [scope]);
  const currentCycle = data?.cycles.find(cycle => cycle.cycle_ref === data.cycle_ref);
  const reassessmentActive = isCycleReassessmentActive(foreground, currentCycle, node);
  const findingLabel = reassessmentActive ? "上次判断（重新评估中）" : "已接纳研究判断";
  const openCurrent = () => {
    if (stage) rootConversations?.selectStage(stage);
    (onOpenOutput ?? focusResearchOutput)();
  };
  return <section className="research-brief" aria-label="研究近况" ref={motion.ref} data-motion-active={motion.active}>
    <header><h2><MetaTrace variant="brief" active={motion.active} />研究近况</h2><span>{cycleOrdinalLabel(data?.cycle_ordinal)}</span></header>
    <div className="research-brief-process"><TimelineSummary nodeKey={nodeKey} node={node} className="research-brief-summary" unavailable={summaries.error} reassessmentActive={reassessmentActive} /></div>
    {finding ? <div className="research-brief-finding"><h3>{findingLabel}</h3><p>{finding.text}</p></div> : null}
    <footer><span className="research-brief-state" data-running={running} data-state={stageState.state}>{stageState.label}{!paused && wait ? ` · ${wait}` : ""}</span>{rootConversations && stage ? <button type="button" onClick={openCurrent}>查看当前工作 <MetaTrace variant="entry" working={running} /></button> : null}{finding ? <button type="button" onClick={() => setFindingOpen(true)}>查看发现依据 <MetaTrace variant="entry" /></button> : null}</footer>
    {summaries.error ? <p className="research-brief-availability" role="status">近况摘要读取暂不可用，保留已读取内容；稍后自动重试。</p> : null}
    {error && finding ? <p className="research-brief-availability" role="status">发现更新暂不可用，保留上次读取的发现与依据。</p> : null}
    {findingOpen && finding ? <OverviewDialog title="发现依据" subtitle={`${findingLabel} · ${cycleOrdinalLabel(finding.cycle_ordinal)}`} onClose={() => setFindingOpen(false)}><div className="overview-result-meta">{findingLabel}</div><p className="overview-readable-text">{finding.text}</p><SourceDetails source={{ ...finding.source, quest_ref: finding.quest_ref, question_ref: finding.question_ref, cycle_ref: finding.cycle_ref, epoch: finding.epoch, text_field: finding.text_field }} /></OverviewDialog> : null}
  </section>;
}

export function StageHistoryStrip({ snapshot, overview, error, loading, onRetry, onStageResult, onRequestOverview, rootConversations, onOpenOutput }: StageHistoryProps) {
  const data = scopedOverview(snapshot, overview);
  const current = data?.cycles.find(cycle => cycle.cycle_ref === data.cycle_ref) ?? null;
  const foregroundStage = spectrumStage(snapshot.research_control.foreground?.stage);
  const questRef = overviewQuestRef(snapshot);
  const [selected, setSelection] = useState<{ questRef: string | null; stage: OverviewStage; cycleRef: string | null; epoch: number | null } | null>(null);
  const selection = selected?.questRef === questRef ? selected : null;
  useEffect(() => {
    const initial = spectrumStage(new URLSearchParams(window.location.search).get("stage"));
    setSelection(initial ? { questRef, stage: initial, cycleRef: null, epoch: null } : null);
  }, [questRef]);
  const open = (stage: OverviewStage) => {
    onRequestOverview?.();
    const last = [...(current?.stages[stage] ?? [])].sort((a, b) => a.epoch - b.epoch).at(-1) ?? null;
    setSelection({ questRef, stage, cycleRef: current?.cycle_ref ?? null, epoch: last?.epoch ?? null });
    onStageResult?.(stage, current, last);
  };
  return <>
    {loading && data ? <p className="overview-empty" role="status">历史成果正在更新，以下保留已读取记录；当前运行状态见阶段会话。</p> : null}
    <SpectrumStages compact goal={snapshot.research_space.current_quest} goalScope={snapshot.revision_domain} goalStale={rootConversations?.context.stale} running={foregroundStage !== null && currentStageStatus(foregroundStage, snapshot, rootConversations).state === "running"} stageContent={rootConversations ? stage => <StageRootSessions model={rootConversations} stage={stage} onOpenOutput={onOpenOutput} /> : undefined} selected={rootConversations?.selectedStage} current={foregroundStage} onSelect={rootConversations ? stage => { rootConversations.selectStage(stage); onOpenOutput?.(); } : open} onResult={open} labels={Object.fromEntries((["idea", "plan", "bundle", "reasoning"] as const).map(stage => {
      const last = [...(current?.stages[stage] ?? [])].sort((a, b) => a.epoch - b.epoch).at(-1);
      const isCurrent = snapshot.research_control.foreground?.stage.toLowerCase() === stage;
      return [stage, isCurrent ? "当前阶段" : last ? acceptedStatusNames[last.status] : error || data?.status === "limited" ? "暂不可用" : data ? "尚无结果" : "查看结果"];
    }))} />
    {selection && <StageResultDialog data={data} selection={selection} onSelect={next => setSelection({ questRef, ...next })} onClose={() => setSelection(null)} error={error} loading={loading} onRetry={onRetry} />}
  </>;
}

function currentStageStatus(stage: OverviewStage, snapshot: PublicSnapshot, model?: RootConversationsModel): { state: ResearchRuntimeState; label: string } {
  const foreground = snapshot.research_control.foreground;
  const completion = snapshot.quest_completion?.current;
  const completionMatchesQuest = Boolean(
    completion && (!foreground?.quest_ref || !completion.quest?.quest_ref || completion.quest.quest_ref === foreground.quest_ref),
  );
  if (completion && completionMatchesQuest) {
    const phase = describeQuestCompletionState(completion);
    if (phase.phase === "ended") return { state: "completed", label: phase.runtimeLabel };
    if (phase.phase === "verifying") return { state: "advancing", label: phase.runtimeLabel };
    if (phase.phase === "awaiting") return { state: "awaiting_quest_completion", label: phase.runtimeLabel };
  }
  if (model?.context.stale || model?.error) return { state: "unknown", label: "状态待确认" };
  const observedControl = model?.context.foreground ?? foreground;
  if (["paused", "suspended"].includes(observedControl?.status ?? "") || observedControl?.grant_status === "suspended") return { state: "paused", label: "已暂停" };
  if (["completed", "closed"].includes(observedControl?.status ?? "")) return { state: "completed", label: "本轮已结束" };
  const authBlocks = findAuthoritativeBlocksForStage(
    model?.context.authoritativeBlocks ?? snapshot.authoritative_blocks,
    stage,
  );
  if (authBlocks.length > 0) return { state: "blocked", label: "受阻" };
  const hardBlocks = findHardBlockAlerts(
    model?.context.checks ?? snapshot.readiness.checks,
    { stage, status: observedControl?.status },
    model?.context.healthAlerts ?? snapshot.health_alerts,
  );
  const stageHardBlock = hardBlocks.find(alert =>
    !["target_run_worker", "target_runs", "target_root_lifecycle", "target_root"].includes(alert.check_name),
  );
  if (stageHardBlock) return { state: "blocked", label: "受阻" };
  if (["blocked", "waiting", "revoked", "abandoned"].includes(observedControl?.status ?? "")
    || ["revoked", "abandoned"].includes(observedControl?.grant_status ?? "")) return { state: "waiting", label: "等待继续条件" };
  const sessions = model?.sessions.filter(session => session.cycle_ref === foreground?.cycle_ref
    && (!session.question_ref || session.question_ref === foreground?.question_ref) && session.is_current !== false) ?? [];
  const projection = ({ idea: snapshot.idea_stage, plan: snapshot.plan_stage, bundle: snapshot.bundle_stage, reasoning: snapshot.reasoning_stage })[stage];
  const exactCycle = (projection?.stage_run_request?.cycle_ref ?? projection?.eligibility.cycle_ref) === foreground?.cycle_ref;
  const active = sessions.find(session => !rootSessionStatusUncertain(model?.data, session)
    && (session.kind === "stage" || stage === "bundle" && session.kind === "target")
    && exactCycle && session.is_executing && spectrumStage(session.stage) === stage
    && (session.kind === "target" ? snapshot.bundle_stage?.target_graph.targets.some(target => target.target_ref === session.target_ref
      && target.target_run_ref === session.run_ref && (target.canonical_status ?? target.status) === "running") : projection?.run?.run_ref === session.run_ref));
  const runtime = cycleRuntime(snapshot);
  const controlAllowsExecution = foreground?.status === "active" && foreground.grant_status === "active";
  if (active && controlAllowsExecution && !runtime.executionPrevented && (stage === "bundle" || runtime.running)) return { state: "running", label: "执行中" };
  if (hardBlocks.length > 0) return { state: "blocked", label: "受阻" };
  if (exactCycle && sessions.some(session => !rootSessionStatusUncertain(model?.data, session)
    && session.kind === "stage" && spectrumStage(session.stage) === stage
    && !session.is_executing && session.status === "waiting")) return { state: "waiting", label: "等待继续条件" };
  if (model?.data?.limited) return { state: "unknown", label: "状态待确认" };
  // A managed lease can remain running while its root has durably waited.
  // Animation requires a positively matched executing root or Target.
  if (runtime.state === "running") return { state: "unknown", label: "执行状态待确认" };
  return { state: runtime.state, label: runtime.label };
}

type StageSelection = { cycleRef: string | null; stage: OverviewStage; epoch: number | null };

/** One dialog serves both the spectrum strip and the research timeline; selection stays controlled. */
function StageResultDialog({ data, selection, onSelect, onClose, error, loading, onRetry }: {
  data: ResearchOverviewData | null;
  selection: StageSelection;
  onSelect: (selection: StageSelection) => void;
  onClose: () => void;
  error?: string | null;
  loading?: boolean;
  onRetry?: () => void;
}) {
  const current = data?.cycles.find(item => item.cycle_ref === data.cycle_ref) ?? null;
  const cycle = selection.cycleRef ? data?.cycles.find(item => item.cycle_ref === selection.cycleRef) ?? current : current;
  const artifacts = [...(cycle?.stages[selection.stage] ?? [])].sort((a, b) => a.epoch - b.epoch);
  const artifact = artifacts.find(item => item.epoch === selection.epoch) ?? artifacts.at(-1) ?? null;
  return <OverviewDialog title={stageNames[selection.stage]} subtitle={`${cycleOrdinalLabel(cycle?.ordinal)} · ${stageNames[selection.stage]}${artifact ? ` · 记录版本 ${artifact.epoch}` : ""}`} onClose={onClose}>
    {loading && data ? <p className="overview-empty" role="status">历史成果正在更新，以下保留已读取记录。</p> : null}
    <div className="overview-history-controls"><label>研究轮次<select value={cycle?.cycle_ref ?? ""} onChange={event => onSelect({ ...selection, cycleRef: event.target.value, epoch: null })}>{data?.cycles.length ? data.cycles.map(item => <option key={item.cycle_ref} value={item.cycle_ref}>{cycleOrdinalLabel(item.ordinal)}{item.cycle_ref === data.cycle_ref ? " · 当前" : ""}</option>) : <option value="">轮次记录暂不可用</option>}</select></label>{artifacts.length > 1 && <label>阶段记录<select value={artifact?.epoch ?? ""} onChange={event => onSelect({ ...selection, epoch: Number(event.target.value) })}>{artifacts.map(item => <option key={item.epoch} value={item.epoch}>版本 {item.epoch} · {acceptedStatusNames[item.status]}</option>)}</select></label>}</div>
    {artifact ? <><p className="overview-result-status">{acceptedStatusNames[artifact.status]}</p><StageCoreResult artifact={artifact} cycle={cycle} cycles={data?.cycles} /><SourceDetails source={{ ...artifact.source, cycle_ref: cycle?.cycle_ref, question_ref: cycle?.question_ref, epoch: artifact.epoch, reason: artifact.reason?.code }} />{artifact.content && <details className="overview-source-details"><summary>查看完整原始结果</summary><pre>{JSON.stringify(artifact.content, null, 2)}</pre></details>}</> : loading || (!data && !error) ? <p className="overview-empty" role="status">正在读取阶段结果与历史记录…</p> : <p className="overview-empty">{error || data?.status === "limited" ? "阶段结果暂不可用。" : "该轮次尚无此阶段的已接纳结果。"} 仍可查看当前阶段的对话。</p>}
    {error && onRetry && <button className="overview-text-button" onClick={onRetry}>重新读取阶段结果</button>}
  </OverviewDialog>;
}

const fieldLabels: Record<string, string> = {
  candidate_key: "候选编号", direction: "研究方向", rationale: "依据", assumptions: "假设", risks: "风险",
  evidence_boundary: "证据边界", falsification_hint: "如何证伪", test: "检验方式", would_refute: "可推翻该解释的结果",
  note: "说明", binding: "是否约束后续选择", obligations: "回答要求", obligation_key: "要求编号",
  statement: "需要确认的内容", minimum_support: "最低证据要求", experiment_key: "工作编号", goal: "目标",
  characteristics: "设计要点", boundary_constraints: "边界条件", semantic_delta: "相较已有工作的变化",
  quest: "整个研究", current_question: "当前问题", cycle: "本轮", impact: "进展与影响", progress: "进展",
  summary: "总结", text: "内容", description: "说明", evidence_refs: "证据引用", reason: "原因",
  status: "状态", conclusion: "结论", claim: "判断", exploration_scope: "已探索范围",
  overturn_conditions: "重新考虑的条件", coverage: "覆盖范围", gap_set: "证据缺口",
  bundle_disposition: "执行安排", blocker_refs: "阻碍依据", evidence: "判断依据",
  missing_evidence: "缺少的证据", uncertainty_basis: "不确定性", limitations: "适用限制",
  research_synthesis: "研究总结", source_bindings: "已选依据绑定", selected_evidence_bindings: "已选证据",
  target_outcomes: "各工作项结果", brief_reports: "计划工作完成情况", notes: "收口说明",
  escalation: "协调与升级说明", details: "详细说明", suggested_changes: "建议调整", semantic_barrier: "科学障碍",
  verdict: "定性判定", deliverables: "拟交付成果", research_time_basis: "研究时长依据",
  causal_interpretation: "因果归因", parent_questions: "父问题关联", decision: "审批决定",
  decided_at: "审批时间", work_summary: "工作摘要", unfinished_work: "未完成事项", next_focus: "下一步重点",
  human_decision: "人类审批意见", transition_kind: "收口/推进方式", kind: "类型", title: "名称",
  path: "路径", version_ref: "版本标识",
  essence: "核心判断", big_picture: "全局理解", key_findings: "关键发现", cruxes: "核心症结",
  reframing: "认知重构", question_impacts: "问题影响", problem: "问题", why_critical: "关键原因",
  question_ref: "问题标识", why_separate: "独立立题理由", acquisition_mode: "检索模式",
  created_question_ref: "新建问题标识", cycle_focus: "本轮重点", entry_stage: "起始阶段",
  target_question_ref: "目标问题标识", reuse_idea_set_ref: "复用思路集标识",
};

type CoreItem = { title?: string; text?: string; details?: Record<string, unknown> };
type CoreSection = { label: string; items: CoreItem[]; tone?: "neutral" };
function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
function text(value: unknown): string | undefined { return typeof value === "string" && value.trim() ? value : undefined; }
function rows(value: unknown): Record<string, unknown>[] { return Array.isArray(value) ? value.map(record) : []; }
function pick(value: Record<string, unknown>, fields: string[]): Record<string, unknown> {
  return Object.fromEntries(fields.filter(field => value[field] !== undefined && value[field] !== null).map(field => [field, value[field]]));
}

/** Only authored core fields are promoted. IDs and other structures stay folded. */
export function mapStageCoreResult(artifact: OverviewStageArtifact, cycle: OverviewCycle | null = null): { sections: CoreSection[]; supplementary: Record<string, unknown> } {
  const content = artifact.content ?? {};
  const sections: CoreSection[] = [];
  const add = (label: string, value: unknown) => { const prose = text(value); if (prose) sections.push({ label, items: [{ text: prose }] }); };
  let supplementary: Record<string, unknown> = {};
  if (artifact.stage === "idea") {
    const candidates = rows(content.candidates).flatMap(candidate => {
      const title = text(candidate.direction), rationale = text(candidate.rationale);
      return title || rationale ? [{ title, text: rationale, details: pick(candidate, ["key", "unknowns", "evidence_refs"]) }] : [];
    });
    if (candidates.length) sections.push({ label: "候选思路", items: candidates });
    add("研究建议", typeof content.recommendation === "string" ? content.recommendation : undefined);
    const nv = record(content.no_viable);
    if (text(nv.summary)) {
      add("暂无可推进路线", nv.summary);
    }
    const considered = rows(nv.considered).flatMap(item =>
      text(item.approach) || text(item.why_unviable)
        ? [{ title: text(item.approach), text: text(item.why_unviable) }]
        : []
    );
    if (considered.length) sections.push({ label: "已评估路线", items: considered });
    supplementary = pick(nv, ["overturn_conditions", "evidence_refs"]);
  } else if (artifact.stage === "plan") {
    add("本轮取舍说明", content.rationale);
    const obligations = rows(content.obligations).flatMap(item =>
      text(item.statement)
        ? [{ text: text(item.statement), details: pick(item, ["key", "minimum_support", "status", "gap_reason", "evidence_uses"]) }]
        : []
    );
    if (obligations.length) sections.push({ label: "需要回答什么", items: obligations });
    const briefs = rows(content.work_briefs).flatMap(item =>
      text(item.goal)
        ? [{ text: text(item.goal), details: pick(item, ["key", "obligation_keys", "design_and_constraints", "idea_refs"]) }]
        : []
    );
    if (briefs.length) sections.push({ label: "验证安排", items: briefs });
    supplementary = pick(content, ["gap_set", "bundle_disposition", "selected_evidence_bindings"]);
  } else if (artifact.stage === "bundle") {
    const disposition = text(content.disposition);
    if (disposition) add("执行状态", dispositionNames[disposition] ?? disposition);
    const formalPlanRef = text(content.formal_plan_ref);
    const matchingPlan = formalPlanRef ? cycle?.stages.plan?.find(item => item.source.outcome_ref === formalPlanRef || item.source.formal_plan_ref === formalPlanRef) : undefined;
    const labels = new Map(rows(matchingPlan?.content?.work_briefs).flatMap(item => text(item.key) && text(item.goal) ? [[String(item.key), String(item.goal)]] : []));
    const briefReports = rows(content.brief_reports);
    if (briefReports.length) {
      sections.push({
        label: "计划工作完成情况",
        items: briefReports.map(item => {
          const bk = text(item.brief_key) ?? "";
          const exec = text(item.execution) ?? "";
          const execLabel = dispositionNames[exec] ?? exec;
          const baseTitle = bk ? (labels.get(bk) ?? `工作编号：${bk}`) : "工作项";
          return {
            title: execLabel ? `${baseTitle} · ${execLabel}` : baseTitle,
            text: text(item.note) ?? execLabel,
            details: item,
          };
        }),
      });
    }
    add("收口说明", content.notes);
    const esc = record(content.escalation);
    const escReason = text(esc.reason);
    const escDetails = text(esc.details);
    const escKind = text(esc.kind);
    const escKindLabel = escKind ? (dispositionNames[escKind] ?? ({
      scope_adjustment: "范围调整",
      resource_constraint: "资源约束",
      strategy_pivot: "策略调整",
      data_gap: "数据缺口",
      plan_revision: "计划修订",
      evidence_conflict: "证据冲突",
      semantic_mismatch: "语义前提偏差",
    } as Record<string, string>)[escKind] ?? escKind) : null;
    const escSuggested = text(esc.suggested_changes);
    if (escReason || escDetails || escSuggested || escKind) {
      const escExtra = pick(esc, ["kind", "details", "suggested_changes", "evidence_refs"]);
      const escText = [escReason, escDetails && escDetails !== escReason ? escDetails : null, escSuggested ? `建议调整：${escSuggested}` : null]
        .filter(Boolean)
        .join("\n");
      sections.push({
        label: "需要上层协调说明",
        tone: "neutral",
        items: [
          {
            title: escKindLabel ? `协调事项 · ${escKindLabel}` : "协调事项",
            text: escText || escReason || escDetails || escSuggested,
            details: Object.keys(escExtra).length > 0 ? escExtra : undefined,
          },
        ],
      });
    }
    const targetOutcomes = rows(content.target_outcomes).map(item => {
      const outcomeLabel = text(item.label) ?? text(item.target_ref) ?? "工作项";
      const outcomeStatus = text(item.disposition) ?? text(item.status);
      const statusText = outcomeStatus ? (dispositionNames[outcomeStatus] ?? outcomeStatus) : "";
      const summaryText = text(item.summary) ?? text(item.reason) ?? statusText;
      return { title: statusText ? `${outcomeLabel} · ${statusText}` : outcomeLabel, text: summaryText, details: item };
    });
    if (targetOutcomes.length) sections.push({ label: "各工作项结果", items: targetOutcomes });
    supplementary = pick(content, ["blocker_refs"]);
  } else {
    add("核心判断", content.essence);
    add("全局理解", content.big_picture);
    add("认知重构", content.reframing);
    const keyFindings = rows(content.key_findings).flatMap(item => {
      const statement = text(item.statement);
      return statement ? [{ text: statement, details: pick(item, ["evidence_refs"]) }] : [];
    });
    if (keyFindings.length) sections.push({ label: "关键发现", items: keyFindings });
    const cruxes = rows(content.cruxes).flatMap(item => {
      const problem = text(item.problem);
      const whyCritical = text(item.why_critical);
      return problem || whyCritical ? [{ title: problem, text: whyCritical }] : [];
    });
    if (cruxes.length) sections.push({ label: "核心症结", items: cruxes });
    const questionImpacts = rows(content.question_impacts).flatMap(item => {
      const questionRef = text(item.question_ref);
      const statement = text(item.statement);
      return questionRef || statement ? [{ title: questionRef, text: statement }] : [];
    });
    if (questionImpacts.length) sections.push({ label: "问题影响", items: questionImpacts });
    if (artifact.transition) {
      const kind = text(artifact.transition.kind);
      if (kind) add("收口/推进方式", dispositionNames[kind] ?? kind);
      const decision = record(artifact.transition.human_decision);
      const decisionCode = text(decision.decision);
      if (decisionCode) {
        add("收口审批结果", `${dispositionNames[decisionCode] ?? decisionCode}${text(decision.reason) ? `：${text(decision.reason)}` : ""}`);
      }
      const deliverables = rows(artifact.transition.deliverables).map(item => ({
        title: text(item.title) ?? text(item.path) ?? "交付文件",
        text: text(item.path) ?? text(item.version_ref),
        details: item,
      }));
      if (deliverables.length) sections.push({ label: "拟交付成果", items: deliverables });
    }
    supplementary = artifact.transition ? { transition: artifact.transition } : {};
  }
  return { sections, supplementary };
}

function StageCoreResult({ artifact, cycle, cycles }: { artifact: OverviewStageArtifact; cycle: OverviewCycle | null; cycles?: OverviewCycle[] }) {
  if (artifact.stage === "bundle" && artifact.status === "skipped") {
    const formalPlanRef = text(artifact.source.formal_plan_ref) ?? text(artifact.content?.formal_plan_ref);
    const plan = formalPlanRef ? (cycles ?? (cycle ? [cycle] : [])).flatMap(item => item.stages.plan ?? []).find(item => item.status === "accepted"
      && (item.source.outcome_ref === formalPlanRef || item.source.formal_plan_ref === formalPlanRef)) : null;
    const content = plan?.content;
    const obligationsList = rows(content?.obligations);
    const obligations = new Map(obligationsList.map(item => [item.key, item.statement]));
    return <div className="overview-core-result">
      <p className="overview-readable-text">本轮未安排新的工作；这不表示研究问题已完成。</p>
      {content ? <>
        <section><h3>已接纳计划中的支持与未满足责任</h3>{obligationsList.map((item, index) => <article key={index}>
          <h4>{text(item.statement) ?? text(item.key)}</h4>
          <p>{item.status === "covered" ? "已有证据支持" : "仍有未满足责任"}</p>
          <ReadableValue value={item.evidence_uses} />
          {text(item.gap_reason) ? <p>{text(item.gap_reason)}</p> : null}
        </article>)}</section>
        <section><h3>仍待解决的缺口</h3><ReadableValue value={Array.isArray(content.gap_set)
          ? content.gap_set.map(key => obligations.get(key) ?? key) : content.gap_set} /></section>
        <section><h3>未安排新工作的说明</h3><p>{text(content.rationale) ?? text(content.notes) ?? "已接纳计划未附说明；不能由跳过状态推断原因。"}</p></section>
        <SourceDetails source={{ ...plan.source, formal_plan_ref: formalPlanRef }} />
      </> : <p className="overview-empty">该跳过安排的准确计划内容暂不可用；保留来源记录，不推断责任已满足。</p>}
    </div>;
  }
  if (!artifact.content) return <p className="overview-empty">{artifact.status === "skipped" ? "该阶段已按本轮安排跳过；来源记录保留在下方。" : "目前没有可展示的结果正文；可查看下方来源记录。"}</p>;
  const mapped = mapStageCoreResult(artifact, cycle);
  return <div className="overview-core-result">{mapped.sections.length ? mapped.sections.map(section => <section key={section.label} data-tone={section.tone}><h3>{section.label}</h3><div className="overview-core-items"><PageWindow items={section.items} label={`${section.label}分页`} render={(item, index) => <article key={index}>{item.title && <h4>{item.title}</h4>}{item.text && <p className="overview-readable-text">{item.text}</p>}{item.details && Object.keys(item.details).length > 0 && <BoundedDetails className="overview-source-details overview-core-extra" summary="展开条件与依据">{() => <ReadableValue value={item.details} />}</BoundedDetails>}</article>} /></div></section>) : <p className="overview-empty">这份结果尚无可映射的核心字段，完整正文保留在下方。</p>}{Object.keys(mapped.supplementary).length > 0 && <BoundedDetails className="overview-source-details" summary="展开证据、限制与其他说明">{() => <ReadableValue value={mapped.supplementary} />}</BoundedDetails>}</div>;
}

function ReadableValue({ value, depth = 0 }: { value: unknown; depth?: number }): ReactNode {
  if (value === null || value === undefined) return <span className="overview-muted">未提供</span>;
  if (typeof value === "string") return <p className="overview-readable-text">{dispositionNames[value] ?? value}</p>;
  if (typeof value === "number" || typeof value === "boolean") return <span>{typeof value === "boolean" ? value ? "是" : "否" : value}</span>;
  if (Array.isArray(value)) return value.length ? <div className="overview-readable-list"><PageWindow items={value} label="详细记录分页" render={(item, index) => <div key={index}><ReadableValue value={item} depth={depth + 1} /></div>} /></div> : <p className="overview-muted">未列出项目</p>;
  if (typeof value === "object") return depth > 5 ? <pre className="overview-long-value">{JSON.stringify(value, null, 2)}</pre> : <dl className="overview-readable-fields">{Object.entries(value).map(([key, item]) => <div key={key}><dt>{fieldLabels[key] ?? key}</dt><dd><ReadableValue value={item} depth={depth + 1} /></dd></div>)}</dl>;
  return null;
}

const sourceLabels: Record<string, string> = { quest_ref: "研究", question_ref: "问题", cycle_ref: "轮次记录", epoch: "阶段记录序号", commit_ref: "阶段提交", request_ref: "阶段请求", run_ref: "执行记录", outcome_ref: "结果", content_ref: "原文", content_hash: "原文校验值", text_field: "摘要原文字段", disposition: "结果状态原值", reason: "说明代码" };
function SourceDetails({ source }: { source: Record<string, unknown> }) {
  const entries = Object.entries(source).filter(([, value]) => value !== null && value !== undefined && value !== "");
  return <details className="overview-source-details"><summary>查看来源与核验记录</summary><dl>{entries.map(([key, value]) => <div key={key}><dt>{sourceLabels[key] ?? key}</dt><dd>{typeof value === "string" || typeof value === "number" ? String(value) : JSON.stringify(value)}</dd></div>)}</dl></details>;
}

function OverviewDialog({ title, subtitle, children, onClose }: { title: string; subtitle: string; children: ReactNode; onClose: () => void }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const subtitleId = useId();
  useEffect(() => {
    const returnTo = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
    closeRef.current?.focus({ preventScroll: true });
    return () => { if (dialog?.open) dialog.close(); if (returnTo?.isConnected) returnTo.focus({ preventScroll: true }); };
  }, []);
  return <dialog ref={dialogRef} className="research-overview-dialog" aria-labelledby={titleId} aria-describedby={subtitleId} onCancel={event => { event.preventDefault(); onClose(); }} onClose={onClose}><div className="research-overview-dialog-layout"><header><div><h2 id={titleId}>{title}</h2><p id={subtitleId}>{subtitle}</p></div><button ref={closeRef} type="button" onClick={onClose} aria-label={`关闭${title}`}>×</button></header><div className="research-overview-dialog-body">{children}</div><footer><button type="button" onClick={onClose}>返回研究</button></footer></div></dialog>;
}

const stageAccents: Record<OverviewStage, string> = { idea: "#257c70", plan: "#3b67ab", bundle: "#6656a6", reasoning: "#995a32" };
const summaryKindNames = { process: "过程摘要", tentative_finding: "待确认发现", accepted_conclusion: "已确认科研结论", insufficient_evidence: "证据不足" };
const sourceLabelTranslations: Record<string, string> = {
  "Cycle identity and focus": "本轮研究重点",
  "Accepted Question": "已立项研究问题",
  "Public research Session": "研究根会话状态",
  "Public root explanation": "研究公开进展",
  "Public root output unavailable": "研究公开进展暂不可用",
  "Target research context": "工作目标与背景",
  "Accepted Target result and research notes": "已接纳工作结果与研究笔记",
  "Accepted Bundle report": "执行汇总报告",
  "idea stage observation": "研究思路阶段状态",
  "plan stage observation": "研究计划阶段状态",
  "bundle stage observation": "执行与证据阶段状态",
  "reasoning stage observation": "研究判断阶段状态",
  "idea outcome": "研究思路正式结果",
  "plan outcome": "研究计划正式结果",
  "bundle outcome": "执行与证据正式结果",
  "reasoning outcome": "研究判断正式结果",
};

function chineseSourceLabel(label?: string): string {
  if (!label) return "研究来源";
  return sourceLabelTranslations[label] ?? label;
}

function IdeaSkeletonStrip({ idea }: { idea?: OverviewIdeaSkeleton }) {
  const candidates = idea?.candidates ?? [];
  if (!candidates.length) {
    if (idea?.no_viable) {
      return <div className="timeline-skeleton timeline-skeleton-idea" data-testid="timeline-idea-skeleton">
        <p className="timeline-skeleton-note">当前前提下暂无可行路线，已转交研究判断审视方向。</p>
      </div>;
    }
    return null;
  }
  const hiddenCount = Math.max(0, candidates.length - 4);
  return <div className="timeline-skeleton timeline-skeleton-idea" data-testid="timeline-idea-skeleton">
    <ul className="timeline-skeleton-list">
      {candidates.slice(0, 4).map((item, idx) => <li key={`${item.key ?? idx}`}>
        <b>{item.title}</b>
        {item.summary ? <span>：{item.summary}</span> : null}
      </li>)}
    </ul>
    {hiddenCount > 0 ? <p className="timeline-skeleton-more">另有 {hiddenCount} 条候选路线，可点击右侧详情查看全文。</p> : null}
  </div>;
}

function PlanSkeletonStrip({ plan }: { plan?: OverviewPlanSkeleton }) {
  const briefs = plan?.work_briefs ?? [];
  if (!briefs.length) {
    if (plan?.bundle_disposition === "no_new_work_required") {
      return <div className="timeline-skeleton timeline-skeleton-plan" data-testid="timeline-plan-skeleton">
        <p className="timeline-skeleton-note">本轮计划判定无需新增工作，直接进入研究判断。</p>
      </div>;
    }
    return null;
  }
  const hiddenCount = Math.max(0, briefs.length - 5);
  return <div className="timeline-skeleton timeline-skeleton-plan" data-testid="timeline-plan-skeleton">
    <ul className="timeline-skeleton-list">
      {briefs.slice(0, 5).map((item, idx) => <li key={`${item.key}-${idx}`}>
        <b>{item.title}</b>
        {item.metric_keys?.length ? <span className="timeline-metric-keys">指标：{item.metric_keys.join(" / ")}</span> : null}
      </li>)}
    </ul>
    {hiddenCount > 0 ? <p className="timeline-skeleton-more">另有 {hiddenCount} 项计划工作，可点击右侧详情查看。</p> : null}
  </div>;
}

function ReasoningSkeletonStrip({ reasoning }: { reasoning?: OverviewReasoningSkeleton }) {
  const hasCounts = typeof reasoning?.key_findings_count === "number" || typeof reasoning?.cruxes_count === "number";
  if (!reasoning || (!reasoning.essence && !reasoning.big_picture && !reasoning.reframing && !reasoning.transition_label && !hasCounts)) return null;
  const countParts = [
    typeof reasoning.key_findings_count === "number" ? `${reasoning.key_findings_count} 项发现` : null,
    typeof reasoning.cruxes_count === "number" ? `${reasoning.cruxes_count} 项症结` : null,
  ].filter(Boolean);
  return <div className="timeline-skeleton timeline-skeleton-reasoning" data-testid="timeline-reasoning-skeleton">
    <div className="timeline-reasoning-head">
      {reasoning.transition_label ? <span className="timeline-transition-tag">{reasoning.transition_label}</span> : null}
      {countParts.length ? <span className="timeline-skeleton-counts tabular-nums">{countParts.join(" · ")}</span> : null}
    </div>
    {reasoning.essence || reasoning.big_picture ? <p className="timeline-skeleton-note">{reasoning.essence || reasoning.big_picture}</p> : null}
    {reasoning.reframing ? <p className="timeline-skeleton-note">{reasoning.reframing}</p> : null}
  </div>;
}

function BundleSkeletonStrip({ bundleSummary }: { bundleSummary?: BundleSummaryView | null }) {
  if (!bundleSummary || (bundleSummary.total === 0 && !bundleSummary.escalation && !bundleSummary.notes && !bundleSummary.skipped)) {
    return null;
  }
  const escalationKindLabels: Record<string, string> = {
    scope_adjustment: "范围调整",
    resource_constraint: "资源约束",
    strategy_pivot: "策略调整",
    data_gap: "数据缺口",
    plan_revision: "计划修订",
    evidence_conflict: "证据冲突",
    semantic_mismatch: "语义前提偏差",
  };
  const { counts } = bundleSummary;
  const chips: { status: string; label: string; count: number }[] = [
    { status: "committed", label: "已交付", count: counts.committed },
    { status: "running", label: "运行中", count: counts.running },
    { status: "pending", label: "待启动", count: counts.pending },
    { status: "semantic_barrier", label: "科学障碍", count: counts.semantic_barrier },
    { status: "technical_blocker", label: "执行遇阻", count: counts.technical_blocker },
    { status: "cancelled", label: "已取消", count: counts.cancelled },
  ].filter(item => item.count > 0);
  const escKind = bundleSummary.escalation?.kind;
  const escKindLabel = escKind ? (escalationKindLabels[escKind] ?? escKind) : null;
  return <div className="timeline-skeleton timeline-skeleton-bundle" data-testid="timeline-bundle-skeleton" data-tone="neutral">
    <div className="timeline-reasoning-head">
      {bundleSummary.skipped ? <span className="timeline-transition-tag">本轮无需新增工作</span>
        : chips.length ? <div className="bundle-count-chips">
          <span className="bundle-count-total">共 {bundleSummary.total} 项</span>
          {chips.map(chip => <span key={chip.status} className="bundle-count-chip" data-status={chip.status}>{chip.label} {chip.count}</span>)}
        </div> : null}
    </div>
    {bundleSummary.escalation ? <p className="timeline-skeleton-note escalation-callout" data-testid="bundle-escalation-notice" data-tone="neutral">
      <strong>需要上层协调说明</strong>
      {escKindLabel ? `（${escKindLabel}）` : ""}
      ：{bundleSummary.escalation.reason || bundleSummary.escalation.details}
      {bundleSummary.escalation.reason && bundleSummary.escalation.details ? ` — ${bundleSummary.escalation.details}` : ""}
      {bundleSummary.escalation.suggested_changes ? <><br /><span>建议调整：{bundleSummary.escalation.suggested_changes}</span></> : null}
    </p> : null}
    {bundleSummary.notes ? <p className="timeline-skeleton-note">{bundleSummary.notes}</p> : null}
  </div>;
}

function TargetExactMetricsBlock({ target }: { target: MergedTimelineTarget }) {
  const [expanded, setExpanded] = useState(false);
  const rows: OverviewTargetMetricRow[] = target.metricsRows;
  const qualitativeFallback = !rows.length && !target.researchNoteExcerpt ? (target.summary || target.notes) : null;
  if (!rows.length && !target.researchNoteExcerpt && !target.blockerSummary && !qualitativeFallback) return null;
  const visibleRows = expanded ? rows : rows.slice(0, 4);
  const hiddenCount = Math.max(0, rows.length - visibleRows.length);
  const backendTruncated = target.metricsRowsTotal > rows.length;
  const isTechnicalBlocker = target.canonicalStatus === "technical_blocker";
  const isSemanticBarrier = target.canonicalStatus === "semantic_barrier";
  const isCancelled = target.canonicalStatus === "cancelled";
  return <div className="timeline-target-facts" data-testid="timeline-target-metrics" data-status={target.canonicalStatus}>
    {target.blockerSummary ? (
      isTechnicalBlocker
        ? <p className="timeline-target-blocker">执行遇阻说明：{target.blockerSummary}</p>
        : <p className="timeline-target-callout" data-tone={isSemanticBarrier ? "semantic_barrier" : isCancelled ? "cancelled" : "neutral"}>
            <strong>{isSemanticBarrier ? "科学障碍说明" : isCancelled ? "取消说明" : target.canonicalStatus === "pending" ? "等待说明" : "状态说明"}：</strong>{target.blockerSummary}
          </p>
    ) : null}
    {rows.length ? <div className="timeline-metrics-table-wrap">
      <table className="timeline-metrics-table">
        <thead><tr><th>方法 / 对照</th><th>精确指标</th><th>判定</th></tr></thead>
        <tbody>
          {visibleRows.map((row, index) => <tr key={`${row.run_key ?? ""}:${row.attempt_key ?? index}`}>
            <td className="timeline-metric-method" data-label="方法 / 对照" title={row.summary ?? undefined}>{row.method_label}</td>
            <td className="timeline-metric-values" data-label="精确指标">{row.metrics.length
              ? row.metrics.map(m => <span key={m.key} className="timeline-metric-chip"><em>{m.key}</em><code>{m.value_text}</code></span>)
              : <span className="timeline-metric-empty">—</span>}</td>
            <td className="timeline-metric-verdict" data-label="判定">{row.verdict ?? (row.evaluation_status === "measurement_accepted" ? "已验证" : "已记录")}</td>
          </tr>)}
        </tbody>
      </table>
      {rows.length > 4 ? <button type="button" className="timeline-metrics-expand" onClick={() => setExpanded(open => !open)}>
        {expanded ? "收起指标明细" : `展开全部 ${rows.length} 条记录（还有 ${hiddenCount} 条）`}
      </button> : null}
      {backendTruncated ? <p className="timeline-metrics-truncated tabular-nums">共 {target.metricsRowsTotal} 条运行记录，已载入 {rows.length} 条，当前展示 {visibleRows.length} 条；完整记录可查看下方原文。</p> : null}
    </div> : null}
    {target.researchNoteExcerpt ? <p className="timeline-target-note">{target.researchNoteExcerpt}</p>
      : qualitativeFallback ? <p className="timeline-target-note">{qualitativeFallback}</p> : null}
    {target.researchNoteVersionRef || target.resultAssetVersionRef ? <div className="timeline-target-links">
      {target.researchNoteVersionRef ? <a href={`/api/v1/research-assets/${encodeURIComponent(target.researchNoteVersionRef)}/content${target.researchNoteEntryPath ? `?path=${encodeURIComponent(target.researchNoteEntryPath)}` : ""}`} target="_blank" rel="noreferrer">查看完整研究笔记</a> : null}
      {target.resultAssetVersionRef ? <a href={`/api/v1/research-assets/${encodeURIComponent(target.resultAssetVersionRef)}/content`} target="_blank" rel="noreferrer">查看原始结果文件</a> : null}
    </div> : null}
  </div>;
}

function TimelineSummary({ nodeKey, node, className, unavailable, reassessmentActive = false, hasDeterministicFacts = false }: {
  nodeKey: string; node?: TimelineSummaryNode; className: string; unavailable: boolean; reassessmentActive?: boolean; hasDeterministicFacts?: boolean;
}) {
  const sentence = node?.summary?.trim() ? node.summary : null;
  if (!sentence && hasDeterministicFacts) {
    return null;
  }
  const stale = Boolean(node?.source_hash && node.source_hash !== node.summarized_source_hash);
  const status = node?.status ?? "pending";
  const rawKind = node?.summary_kind ?? "process";
  const isReassessingConclusion = rawKind === "accepted_conclusion" && (reassessmentActive || Boolean(node?.reassessment_pending));
  const kindLabel = isReassessingConclusion
    ? "历史结论（重新评估中）"
    : rawKind === "accepted_conclusion" && stale
      ? "历史结论（待更新）"
      : summaryKindNames[rawKind];
  const note = unavailable && sentence ? "连接暂不可用"
    : !sentence ? null : status === "failed" ? "暂时不可用"
      : status === "updating" ? "整理中"
        : status === "pending" || stale ? "总结待更新" : null;
  const sourceTitle = node?.sources.map(source => chineseSourceLabel(source.label)).join("、");
  const savedAt = node?.updated_at != null ? `上次更新于 ${new Date(node.updated_at * 1_000).toLocaleString("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  })}` : "既有总结";
  const title = [sentence, sentence ? `记录员独立摘要 · ${savedAt}` : null,
    sourceTitle ? `依据来源：${sourceTitle}` : null].filter(Boolean).join("\n");
  return <span className={`${className} timeline-summary`} data-summary-key={nodeKey} data-summary-kind={rawKind} data-summary-status={status} data-summary-stale={stale}>
    {sentence ? <small className="timeline-summary-kind">{kindLabel}</small> : null}
    {sentence && node?.milestone ? <small className="timeline-summary-kind">重要发现</small> : null}
    <span className="timeline-summary-text" title={title || undefined}>{sentence ?? (status === "failed" ? "暂时不可用" : "记录员正在整理…")}</span>
    {sentence ? <small className="timeline-summary-saved-at">{savedAt}</small> : null}
    {note ? <small className="timeline-summary-status">{note}</small> : null}
  </span>;
}

type TimelineProps = {
  snapshot: PublicSnapshot;
  overview?: ResearchOverviewData | null;
  error?: string | null;
  onRetry?: () => void;
  rootConversations?: RootConversationsModel;
  browsingQuestRef: string | null;
  onBrowseQuest: (questRef: string | null) => void;
  historicalConversations: RootConversationsModel;
  onHistoricalTargetsChange?: (targets: OverviewCycleTarget[]) => void;
  onOpenOutput: (historical: boolean) => void;
};

function timelineTargets(snapshot: PublicSnapshot, cycle: OverviewCycle, roots: RootConversationsModel | undefined, recordedNodes: TimelineSummaryNode[], paused: boolean): MergedTimelineTarget[] {
  const bundle = snapshot.bundle_stage;
  const exact = (bundle?.stage_run_request?.cycle_ref ?? bundle?.eligibility.cycle_ref) === cycle.cycle_ref
    && (!bundle?.eligibility.question_ref || bundle.eligibility.question_ref === cycle.question_ref);
  return mergeOverviewTimelineTargets({
    overviewTargets: cycle.targets,
    liveGraphTargets: exact ? bundle?.target_graph.targets ?? [] : [],
    liveCommits: exact ? bundle?.target_commits ?? [] : [],
    sessions: roots?.sessions ?? [],
    recordedNodes,
    cycleRef: cycle.cycle_ref,
    questionRef: cycle.question_ref,
    paused,
    sessionsErrorOrStale: Boolean(roots?.error || roots?.context.stale),
    sessionsLimited: Boolean(roots?.data?.limited),
    resolveSessionStatus: rootSessionStatus,
    isSessionUncertain: session => rootSessionStatusUncertain(roots?.data, session),
  });
}

/** Keep consecutive Question visits in time order: revisiting a Question never moves its new Cycle into the past. */
export function ResearchTimeline({ snapshot, overview, error, onRetry, rootConversations, browsingQuestRef, onBrowseQuest,
  historicalConversations, onHistoricalTargetsChange, onOpenOutput }: TimelineProps) {
  const liveQuestRef = overviewQuestRef(snapshot);
  const questRef = browsingQuestRef ?? liveQuestRef;
  const isLiveQuest = questRef === liveQuestRef;
  const questionVersion = isLiveQuest ? JSON.stringify(snapshot.question_tree.items.map(item => item.question_ref)) : "history";
  const history = useTimelineHistory(questRef, liveQuestRef, questionVersion);
  useEffect(() => {
    if (!onHistoricalTargetsChange) return;
    if (isLiveQuest || !history.overview) {
      onHistoricalTargetsChange([]);
      return;
    }
    onHistoricalTargetsChange(history.overview.cycles.flatMap(cycle => cycle.targets ?? []));
  }, [isLiveQuest, history.overview, onHistoricalTargetsChange]);
  const availableData = isLiveQuest ? scopedOverview(snapshot, overview) : history.overview;
  const retainedData = useRef<{ questRef: string | null; data: ResearchOverviewData } | null>(null);
  if (availableData) retainedData.current = { questRef, data: availableData };
  // A new live scope starts an overview read. Keep this Quest's existing tree
  // mounted so that its expanded rows and the reader's scroll survive that gap.
  const data = availableData ?? (retainedData.current?.questRef === questRef ? retainedData.current.data : null);
  const readError = isLiveQuest ? error : history.overviewError;
  const retryHistory = () => { history.retry(); if (isLiveQuest) onRetry?.(); };
  const roots = isLiveQuest ? rootConversations : historicalConversations;
  const cycles = data?.cycles ?? [];
  const foreground = snapshot.research_control.foreground;
  const sessions = roots?.sessions ?? [];
  const sessionsUnavailable = Boolean(roots?.error || roots?.data?.limited || roots?.context.stale);
  const stage = spectrumStage(foreground?.stage);
  const running = stage !== null && currentStageStatus(stage, snapshot, rootConversations).state === "running";
  const motion = useResearchMotion<HTMLElement>(running);
  const summaries = useTimelineSummaries(questRef, motion.visible);
  // A limited history can still contain this exact completed run. Only use
  // positive matched rows, and do not infer from a stale/failed Quest read.
  const summarySessions = !roots?.error && !roots?.context.stale
    && roots?.data?.quest_ref === questRef ? sessions : [];
  void summarySessions;
  const groups: { key: string; questionRef: string; ordinal: number; revisit: boolean; cycles: OverviewCycle[] }[] = [];
  const questionOrdinals = new Map<string, number>();
  const questionVisits = new Map<string, number>();
  for (const cycle of cycles) {
    const previous = groups.at(-1);
    if (previous?.questionRef === cycle.question_ref) { previous.cycles.push(cycle); continue; }
    const visitIndex = questionVisits.get(cycle.question_ref) ?? 0;
    questionVisits.set(cycle.question_ref, visitIndex + 1);
    const revisit = visitIndex > 0;
    if (!revisit) questionOrdinals.set(cycle.question_ref, questionOrdinals.size + 1);
    groups.push({ key: `${cycle.question_ref}#${visitIndex}`, questionRef: cycle.question_ref, ordinal: questionOrdinals.get(cycle.question_ref)!, revisit, cycles: [cycle] });
  }
  const questionItems = new Map(history.questions.map(item => [String(item.question_ref || item.ref), item]));
  for (const item of history.questions) {
    const questionRef = String(item.question_ref || item.ref);
    if (questionOrdinals.has(questionRef)) continue;
    questionOrdinals.set(questionRef, questionOrdinals.size + 1);
    groups.push({ key: `${questionRef}#0`, questionRef, ordinal: questionOrdinals.get(questionRef)!, revisit: false, cycles: [] });
  }
  const [selection, setSelection] = useState<StageSelection | null>(null);
  const treeRef = useRef<HTMLDivElement>(null);
  const currentCyclePresent = cycles.some(cycle => cycle.cycle_ref === foreground?.cycle_ref);
  useEffect(() => {
    if (!isLiveQuest || !currentCyclePresent) return;
    // A newly current question/cycle opens without closing history or moving the reader.
    // Ordinary refreshes do not override a deliberate disclosure toggle.
    treeRef.current?.querySelectorAll<HTMLDetailsElement>('[data-current="true"] > details')
      .forEach(details => { details.open = true; });
  }, [isLiveQuest, currentCyclePresent, foreground?.cycle_ref, foreground?.question_ref]);
  const [returnRequest, setReturnRequest] = useState(0);
  const returnedRequest = useRef(0);
  useEffect(() => {
    // Only an explicit return moves the reader; live updates retain their place.
    if (!isLiveQuest || !returnRequest || returnedRequest.current === returnRequest || !data) return;
    returnedRequest.current = returnRequest;
    const tree = treeRef.current;
    tree?.querySelectorAll<HTMLDetailsElement>('[data-current="true"] > details').forEach(details => { details.open = true; });
    requestAnimationFrame(() => {
    const current = tree?.querySelector<HTMLElement>('.research-timeline-cycle[data-current="true"]');
    if (tree && current) {
      if (getComputedStyle(tree).overflowY === "visible") current.scrollIntoView({ block: "start" });
      else tree.scrollTop += current.getBoundingClientRect().top - tree.getBoundingClientRect().top - 12;
      tree.focus({ preventScroll: true });
    }
    });
  }, [isLiveQuest, returnRequest, data]);
  useEffect(() => { setSelection(null); }, [questRef]);
  const observedControl = rootConversations?.context.foreground ?? foreground;
  const paused = ["paused", "suspended"].includes(observedControl?.status ?? "") || observedControl?.grant_status === "suspended";
  const sourcesObservedAt = summaries.observedAt > 0 ? new Date(summaries.observedAt * 1_000).toLocaleString("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }) : null;
  return <section className="research-timeline" aria-label="研究时间线" ref={motion.ref} data-motion-active={motion.active}>
    <header className="research-timeline-heading"><div><h2>研究时间线</h2><details className="research-timeline-note"><summary>摘要说明</summary><p>摘要按扫描资料独立整理；过程摘要、待确认发现与科研结论分别标明。阶段状态与正式成果请查看详情。{sourcesObservedAt ? <><br /><small>资料最近扫描开始于 {sourcesObservedAt}</small></> : null}</p></details></div></header>
    <div className="research-timeline-browse"><label>浏览研究<select value={questRef ?? ""} onChange={event => { onBrowseQuest(event.target.value === liveQuestRef ? null : event.target.value); }}>
      {questRef && !history.quests.some(item => item.quest_ref === questRef) ? <option value={questRef}>{isLiveQuest ? snapshot.research_space.current_quest.goal || questRef : questRef}</option> : null}
      {history.quests.map(item => <option key={item.quest_ref} value={item.quest_ref}>{item.goal || item.quest_ref}{item.quest_ref === liveQuestRef ? " · 当前工作" : ""}</option>)}
    </select></label><button type="button" className="overview-text-button" onClick={() => { onBrowseQuest(null); rootConversations?.returnCurrent(); onOpenOutput(false); setReturnRequest(value => value + 1); }}>返回当前工作</button></div>
    {history.questLoading || history.questionsLoading ? <p className="overview-empty" role="status">正在读取{history.questLoading ? "研究项目列表" : "全部正式问题"}…</p> : null}
    {history.questError || history.questionsError ? <p className="overview-empty" role="status">{history.questError ? "研究项目列表" : "问题历史"}读取失败，已显示的记录仍可阅读；列表可能不完整。<button className="overview-text-button" onClick={retryHistory}>重新读取</button></p> : null}
    {readError && data ? <p className="overview-empty" role="status">时间线更新暂不可用，保留已读取记录。<button className="overview-text-button" onClick={retryHistory}>重新读取</button></p> : null}
    {sessionsUnavailable ? <p className="overview-empty" role="status">部分工作会话暂不可确认，以下保留已读取记录。</p> : null}
    {summaries.error ? <p className="timeline-summary-availability" role="status">总结读取暂不可用，保留已读取内容；稍后自动重试。</p> : null}
    {!data && !readError ? <p className="overview-empty" role="status">正在读取研究时间线…</p>
      : !data ? <p className="overview-empty">研究时间线暂不可用。<button className="overview-text-button" onClick={retryHistory}>重新读取</button></p>
      : !groups.length ? <p className="overview-empty">{history.questionsLoading ? "正在读取正式问题…" : history.questionsError ? "问题历史暂不可确认。" : "尚无正式问题或轮次记录。"}</p>
      : <div className="research-timeline-scroll" ref={treeRef} tabIndex={0} aria-label="按时间排列的研究记录"><ol key={questRef} className="research-timeline-questions">{groups.map(group => {
        const active = isLiveQuest && group.cycles.some(cycle => cycle.cycle_ref === foreground?.cycle_ref);
        const questionItem = questionItems.get(group.questionRef);
        const lifecycle = typeof questionItem?.status === "string" ? questionItem.status : null;
        const lifecycleLabel = lifecycle ? ({ retired: "已退役", superseded: "已由新问题接续", completed: "已完成", closed: "已关闭", active: "进行中" } as Record<string, string>)[lifecycle] ?? lifecycle : null;
        const questionKey = `question:${group.questionRef}`;
        return <li key={group.key} className="research-timeline-question" data-question-ref={group.questionRef} data-current={active}>
          <BoundedDetails className="research-timeline-question-details" defaultOpen={active || groups.length === 1 || !isLiveQuest} summary={<>
            <span className="research-timeline-question-name">研究问题 {group.ordinal}<i className="research-timeline-chevron" aria-hidden="true">▸</i></span>
            <span className="research-timeline-question-copy">{(questionItem?.name || questionItem?.label) ? <span className="research-timeline-question-title">{String(questionItem.name || questionItem.label)}{lifecycle && lifecycle !== "active" ? <small>{lifecycleLabel}</small> : null}{!group.cycles.length ? <small>尚未开始首轮研究</small> : null}</span> : null}<TimelineSummary className="research-timeline-question-summary" nodeKey={questionKey} node={summaries.nodes[questionKey]} unavailable={summaries.error} /></span>
            {active || group.revisit ? <i className="research-timeline-badge">{active ? "当前问题" : "继续研究"}{active && group.revisit ? " · 再次进入" : ""}</i> : null}
          </>}>{() => group.cycles.length ? <ol className="research-timeline-cycles">{group.cycles.map(cycle => {
        const isCurrent = isLiveQuest && cycle.cycle_ref === foreground?.cycle_ref;
        const entries = stages.map(stage => {
          const artifacts = [...(cycle.stages[stage] ?? [])].sort((a, b) => a.epoch - b.epoch);
          return { stage, artifacts, latest: artifacts.at(-1) ?? null };
        });
        const targets = timelineTargets(snapshot, cycle, roots, Object.values(summaries.nodes), isCurrent && paused);
        const cycleSummaryNode = summaries.nodes[`cycle:${cycle.cycle_ref}`];
        const cycleReassessing = isCycleReassessmentActive(isLiveQuest ? foreground : null, cycle, cycleSummaryNode);
        return <li key={cycle.cycle_ref} className="research-timeline-cycle" data-cycle-ref={cycle.cycle_ref} data-current={isCurrent}>
          <BoundedDetails className="research-timeline-cycle-details" defaultOpen={isCurrent} summary={<>
            <span className="research-timeline-cycle-name">{isCurrent ? <MetaTrace variant="timeline" active={isLiveQuest && motion.active} /> : null}{cycle.ordinal ? `第 ${cycle.ordinal} 轮研究` : "研究轮次待确认"}<i className="research-timeline-chevron" aria-hidden="true">▸</i></span>
            <TimelineSummary className="research-timeline-cycle-meta" nodeKey={`cycle:${cycle.cycle_ref}`} node={cycleSummaryNode} unavailable={summaries.error} reassessmentActive={cycleReassessing} />
            {isCurrent ? <i className="research-timeline-badge">当前轮</i> : null}
          </>}>{() => <ol className="research-timeline-stages">{entries.map(({ stage, latest }) => {
              const liveStatus = isLiveQuest && isCurrent && foreground?.stage.toLowerCase() === stage
                ? currentStageStatus(stage, snapshot, rootConversations)
                : null;
              const stageRunning = liveStatus?.state === "running";
              const stageBlocked = liveStatus?.state === "blocked";
              const stageNode = summaries.nodes[`stage:${cycle.cycle_ref}:${stage}`];
              const hasDeterministicStageFacts = stage === "idea"
                ? Boolean(cycle.idea?.candidates?.length || cycle.idea?.no_viable)
                : stage === "plan"
                  ? Boolean(cycle.plan?.work_briefs?.length || cycle.plan?.bundle_disposition === "no_new_work_required")
                  : stage === "reasoning"
                    ? Boolean(
                      cycle.reasoning?.essence
                      || cycle.reasoning?.big_picture
                      || cycle.reasoning?.reframing
                      || cycle.reasoning?.transition_label
                      || typeof cycle.reasoning?.key_findings_count === "number"
                      || typeof cycle.reasoning?.cruxes_count === "number",
                    )
                    : targets.length > 0 || Boolean(cycle.bundle_summary?.skipped);
              return <li key={stage} className="research-timeline-stage" data-stage={stage} data-blocked={stageBlocked ? "true" : undefined} style={{ "--stage-accent": stageAccents[stage] } as CSSProperties}>
              <button type="button" className="research-timeline-stage-open" aria-label={`查看${stageNames[stage]}输出`}
                aria-pressed={roots?.selectedTimelineKind === "stage" && roots.selectedCycleRef === cycle.cycle_ref && roots.selectedStage === stage}
                onClick={() => { roots?.selectTimelineStage(stage, cycle.cycle_ref, cycle.question_ref, cycle.stage_sessions?.[stage] ?? null); onOpenOutput(!isLiveQuest); }}>
                <span className="research-timeline-stage-head"><b>{stageRunning ? <i className="root-running-spinner" aria-hidden="true" /> : null}{stageNames[stage]}</b></span>
                <TimelineSummary className="research-timeline-stage-summary" nodeKey={`stage:${cycle.cycle_ref}:${stage}`} node={stageNode} unavailable={summaries.error} reassessmentActive={stage === "reasoning" && cycleReassessing} hasDeterministicFacts={hasDeterministicStageFacts} />
                <small className="research-timeline-stage-state" data-blocked={stageBlocked ? "true" : undefined}>{liveStatus ? <><span>{stageBlocked ? "受阻" : "当前阶段"}</span><span>{stageBlocked ? "推进受阻" : liveStatus.label}</span></> : latest ? acceptedStatusNames[latest.status] : "尚无记录"}</small>
              </button>
              <button type="button" className="overview-text-button research-timeline-stage-result" aria-label={`查看${stageNames[stage]}结果与历史`} title="结果与历史" onClick={() => setSelection({ cycleRef: cycle.cycle_ref, stage, epoch: latest?.epoch ?? null })}><MetaTrace variant="entry" working={stageRunning} /></button>
              {stage === "idea" ? <IdeaSkeletonStrip idea={cycle.idea} /> : null}
              {stage === "plan" ? <PlanSkeletonStrip plan={cycle.plan} /> : null}
              {stage === "bundle" ? <BundleSkeletonStrip bundleSummary={cycle.bundle_summary} /> : null}
              {stage === "reasoning" ? <ReasoningSkeletonStrip reasoning={cycle.reasoning} /> : null}
              {stage === "bundle" && !cycle.bundle_summary?.skipped && (targets.length > 0 || isCurrent) ? <ul className="research-timeline-targets">
                {targets.map(target => <li key={target.ref} className="research-timeline-target" data-target-ref={target.ref} data-status={target.canonicalStatus} data-executing={target.executing} data-blocked={target.blocked ? "true" : undefined}>
                  <button className="research-timeline-target-open" type="button"
                    aria-pressed={roots?.selectedTimelineKind === "target" && roots.selectedCycleRef === cycle.cycle_ref && roots.selectedTargetRef === target.ref}
                    onClick={() => {
                    roots?.selectTimelineTarget(target.ref, cycle.cycle_ref, cycle.question_ref, target.sessionRef, target.runRef);
                    onOpenOutput(!isLiveQuest);
                  }}><b>{target.executing ? <i className="root-running-spinner" aria-hidden="true" /> : null}{target.label}</b><TimelineSummary className="research-timeline-target-summary" nodeKey={`target:${cycle.cycle_ref}:${target.ref}`} node={summaries.nodes[`target:${cycle.cycle_ref}:${target.ref}`]} unavailable={summaries.error} hasDeterministicFacts={target.metricsRows.length > 0 || Boolean(target.researchNoteExcerpt || target.summary || target.notes || target.blockerSummary)} /><small className="research-timeline-target-state" data-status={target.canonicalStatus} data-blocked={target.blocked ? "true" : undefined}>{target.status}</small></button>
                  <TargetExactMetricsBlock target={target} />
                </li>)}
                {!targets.length ? <li className="research-timeline-target"><span className="research-timeline-target-summary">{sessionsUnavailable ? "工作记录暂不可确认" : "尚无可展示的工作记录"}</span></li> : null}
              </ul> : null}
            </li>;
            })}</ol>}</BoundedDetails>
        </li>;
      })}</ol> : <p className="overview-readable-text">{questionItem?.summary || "正式问题已建立，尚未开始首轮研究。"}</p>}</BoundedDetails></li>;
      })}</ol></div>}
    {selection && data && <StageResultDialog data={data} selection={selection} onSelect={setSelection} onClose={() => setSelection(null)} />}
  </section>;
}
