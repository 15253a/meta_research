import * as React from "react";
import type { PublicSnapshot, QuestCompletionView } from "@/api";
import { canObserveActiveTarget, observedActiveTarget, TARGET_OBSERVATION_INTERVAL_MS } from "@/activeTargetStatus";
import type { OverviewCycle, OverviewStage, ResearchOverviewData } from "@/researchOverviewApi";
import type { RootConversationContext } from "@/rootConversationTypes";
import { rootSessionStatusUncertain } from "@/rootSessionObservation";
import {
  fetchRootSession,
  fetchRootSessions,
  type RootSession,
  type RootSessions,
} from "@/rootSessionsApi";
import {
  describeQuestCompletionState,
  findAuthoritativeBlocksForStage,
  findHardBlockAlerts,
} from "@/runtimeAlerts";
import type { RuntimeStatus } from "@/runtimeStatusApi";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import { STAGE_ORDER, type StageKey } from "@/design-system/mr";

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

export const STAGE_LABELS_ZH: Record<StageKey, string> = {
  idea: "研究思路",
  plan: "研究计划",
  bundle: "执行与证据",
  reasoning: "研究判断",
};

export const RUNTIME_STATE_LABELS: Record<string, string> = {
  running: "运行中",
  advancing: "推进中",
  awaiting_bundle_synthesis: "待执行汇总",
  awaiting_reasoning: "待研究判断",
  awaiting_quest_completion: "待确认结题",
  waiting: "等待继续条件",
  waiting_human: "等待你的回应",
  paused: "已暂停",
  completed: "已完成",
  pending: "等待接续",
  idle: "尚未开始",
  failed: "执行异常",
};

export const ROOT_SESSION_STATUS_LABELS: Record<RootSession["status"], string> = {
  executing: "正在执行",
  waiting: "等待继续",
  completed: "已完成",
  failed: "执行受阻",
  paused: "已暂停",
  pending: "等待启动",
};

export const ESCALATION_KIND_ZH: Record<string, string> = {
  scope_tradeoff: "范围与收益权衡",
  budget_tradeoff: "预算与投入权衡",
  resource_limit: "资源约束协调",
  missing_prerequisite: "前置条件缺口",
  evidence_conflict: "证据分歧待裁决",
  blocked_dependency: "上游依赖受阻",
  goal_clarification: "目标边界待澄清",
  scope_adjustment: "范围调整",
  resource_constraint: "资源约束",
  strategy_pivot: "策略调整",
  data_gap: "数据缺口",
  plan_revision: "计划修订",
  semantic_mismatch: "语义前提偏差",
};

export function describeEscalationKindZh(kind: string | null | undefined): string {
  if (!kind) return "";
  const cleaned = kind.trim();
  if (!cleaned) return "";
  return ESCALATION_KIND_ZH[cleaned] ?? "上层研究协调";
}

export function normalizeStageKey(value: string | null | undefined): StageKey | null {
  const lowered = (value ?? "").trim().toLowerCase();
  return (STAGE_ORDER as readonly string[]).includes(lowered) ? (lowered as StageKey) : null;
}

export function cycleOrdinalLabel(ordinal: number | null | undefined): string {
  return typeof ordinal === "number" && Number.isInteger(ordinal) && ordinal > 0
    ? `第 ${ordinal} 轮`
    : "轮次待确认";
}

export function formatIsoDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

export function formatUnixDateTime(seconds: number | null | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "时间待确认";
  return new Date(seconds * 1_000).toLocaleString("zh-CN", { hour12: false });
}

export function formatElapsedClock(totalSeconds: number | null | undefined): string {
  if (typeof totalSeconds !== "number" || !Number.isFinite(totalSeconds) || totalSeconds < 0) {
    return "—";
  }
  const s = Math.floor(totalSeconds);
  if (s < 60) return `${s} 秒`;
  const m = Math.floor(s / 60);
  const remS = s % 60;
  if (m < 60) return `${m} 分 ${String(remS).padStart(2, "0")} 秒`;
  const h = Math.floor(m / 60);
  const remM = m % 60;
  return `${h} 小时 ${String(remM).padStart(2, "0")} 分`;
}

export function isHistoricalWaitingSession(session: RootSession): boolean {
  return session.is_current === false && session.is_executing === false && session.status === "waiting";
}

export function rootSessionStatusLabel(session: RootSession, language: "zh" | "en" = "zh"): string {
  if (isHistoricalWaitingSession(session)) {
    return language === "en" ? "Historical session" : "历史会话";
  }
  return session.activity_label || ROOT_SESSION_STATUS_LABELS[session.status] || session.status;
}

/** Monotonic live elapsed seconds anchored to server started_at & observed_at (never resets on polls). */
export function useLiveElapsedSeconds(
  startedAt: string | null | undefined,
  observedAt: string | null | undefined,
  running: boolean,
): number | null {
  const receivedRef = React.useRef<{ key: string; at: number }>({ key: "", at: Date.now() });
  const anchorKey = `${startedAt ?? ""}|${observedAt ?? ""}`;
  if (receivedRef.current.key !== anchorKey) {
    receivedRef.current = { key: anchorKey, at: Date.now() };
  }
  const [clockNow, setClockNow] = React.useState(() => Date.now());

  React.useEffect(() => {
    if (!running || !startedAt) return;
    const tick = () => setClockNow(Date.now());
    tick();
    const timer = window.setInterval(tick, 1_000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [running, startedAt]);

  if (!startedAt) return null;
  const startMs = Date.parse(startedAt);
  if (!Number.isFinite(startMs)) return null;
  const obsMs = observedAt ? Date.parse(observedAt) : NaN;
  const baseMs = Number.isFinite(obsMs) ? obsMs : Date.now();
  const deltaMs = running ? Math.max(0, clockNow - receivedRef.current.at) : 0;
  return Math.max(0, Math.floor((baseMs - startMs + deltaMs) / 1_000));
}

export function extractCompletionCopy(view: QuestCompletionView): {
  title: string;
  rationale: string | null;
  background: string | null;
  completionCriteria: string | null;
} {
  const goalObj =
    typeof view.goal_revision.goal === "object" && view.goal_revision.goal !== null
      ? view.goal_revision.goal
      : null;
  const candidateTitle =
    typeof view.candidate_completion.title === "string" && view.candidate_completion.title.trim()
      ? view.candidate_completion.title.trim()
      : null;
  const goalTitle =
    typeof view.goal_revision.goal === "string" && view.goal_revision.goal.trim()
      ? view.goal_revision.goal.trim()
      : typeof goalObj?.goal === "string" && goalObj.goal.trim()
        ? goalObj.goal.trim()
        : null;
  const completionCriteria =
    typeof view.goal_revision.completion_criteria === "string" &&
    view.goal_revision.completion_criteria.trim()
      ? view.goal_revision.completion_criteria.trim()
      : typeof goalObj?.completion_criteria === "string" &&
          goalObj.completion_criteria.trim()
        ? goalObj.completion_criteria.trim()
        : null;

  let background: string | null = null;
  for (const candidate of [
    view.goal_revision.background,
    goalObj?.background,
    goalObj?.background_and_initial_direction,
  ]) {
    if (typeof candidate === "string" && candidate.trim()) {
      background = candidate.trim();
      break;
    }
  }
  const rationale =
    typeof view.candidate_completion.rationale === "string" &&
    view.candidate_completion.rationale.trim()
      ? view.candidate_completion.rationale.trim()
      : null;

  return {
    title: candidateTitle ?? goalTitle ?? "研究成果已整理完成，请核对后决定是否结束项目",
    rationale,
    background,
    completionCriteria,
  };
}

/** Check whether a completion record genuinely belongs to the active quest_ref. */
export function completionBelongsToQuest(
  completion: QuestCompletionView | null | undefined,
  questRef: string | null | undefined,
): boolean {
  if (!completion) return false;
  if (!questRef) return true;
  const compQuestRef = completion.quest?.quest_ref ?? completion.source?.quest_ref ?? null;
  if (!compQuestRef) return true;
  return compQuestRef === questRef;
}

export function isCycleReassessmentActive(
  foreground: PublicSnapshot["research_control"]["foreground"] | null | undefined,
  cycle: OverviewCycle | null | undefined,
  node?: TimelineSummaryNode,
): boolean {
  if (node?.reassessment_pending) return true;
  if (!foreground || !cycle || foreground.cycle_ref !== cycle.cycle_ref) return false;
  if (foreground.stage.toLowerCase() !== "reasoning") return false;
  const reasoningEpochs = (cycle.stages.reasoning ?? []).map((item) => item.epoch);
  const latestEpoch = reasoningEpochs.length ? Math.max(...reasoningEpochs) : 0;
  return foreground.epoch > latestEpoch;
}

export function cycleRuntime(
  snapshot: PublicSnapshot | null,
  completionOverride?: QuestCompletionView | null,
): { state: ResearchRuntimeState; label: string; running: boolean; executionPrevented?: boolean } {
  const foreground = snapshot?.research_control.foreground ?? null;
  const completion = completionOverride ?? snapshot?.quest_completion?.current ?? null;
  if (completion && completionBelongsToQuest(completion, foreground?.quest_ref)) {
    const phase = describeQuestCompletionState(completion);
    if (phase.phase === "ended") {
      return { state: "completed", label: phase.runtimeLabel, running: false, executionPrevented: true };
    }
    if (phase.phase === "verifying") {
      return { state: "advancing", label: phase.runtimeLabel, running: false, executionPrevented: true };
    }
    if (phase.phase === "awaiting") {
      return {
        state: "awaiting_quest_completion",
        label: phase.runtimeLabel,
        running: false,
        executionPrevented: true,
      };
    }
    // rejected / stale deliberately fall through to the active stage!
  }
  if (!snapshot || !foreground) return { state: "absent", label: "尚未进入研究轮次", running: false };
  if (snapshot.research_control.status !== "ready") {
    return { state: "unknown", label: "当前运行状态暂不可确认", running: false, executionPrevented: true };
  }
  const stageKey = normalizeStageKey(foreground.stage);
  const stage = stageKey ? STAGE_LABELS_ZH[stageKey] : "当前阶段";
  if (["completed", "closed"].includes(foreground.status)) {
    return { state: "completed", label: "本轮已结束", running: false, executionPrevented: true };
  }
  if (["paused", "suspended"].includes(foreground.status) || foreground.grant_status === "suspended") {
    return { state: "paused", label: `${stage} · 已暂停`, running: false, executionPrevented: true };
  }
  if (
    ["blocked", "waiting", "revoked", "abandoned"].includes(foreground.status) ||
    ["revoked", "abandoned"].includes(foreground.grant_status)
  ) {
    return { state: "waiting", label: `${stage} · 等待继续条件`, running: false, executionPrevented: true };
  }
  const projection = stageKey
    ? {
        idea: snapshot.idea_stage,
        plan: snapshot.plan_stage,
        bundle: snapshot.bundle_stage,
        reasoning: snapshot.reasoning_stage,
      }[stageKey]
    : null;
  const request = projection?.stage_run_request;
  const binding = request?.accepted_question_binding;
  const exact =
    projection &&
    (request?.cycle_ref === foreground.cycle_ref || projection.eligibility.cycle_ref === foreground.cycle_ref) &&
    (!projection.eligibility.cycle_ref || projection.eligibility.cycle_ref === foreground.cycle_ref) &&
    (!projection.eligibility.question_ref || projection.eligibility.question_ref === foreground.question_ref) &&
    (!request?.cycle_ref || request.cycle_ref === foreground.cycle_ref) &&
    (request?.epoch == null || request.epoch === foreground.epoch) &&
    (!binding?.question_ref || binding.question_ref === foreground.question_ref) &&
    (!binding?.quest_ref || binding.quest_ref === foreground.quest_ref);
  const run = exact ? projection.run : null;
  const current = run?.run_ref
    ? snapshot.research_control.managed_runs.filter(
        (item) =>
          item.run_ref === run.run_ref &&
          item.quest_ref === foreground.quest_ref &&
          item.cycle_ref === foreground.cycle_ref &&
          (item.epoch == null || item.epoch === foreground.epoch),
      )
    : [];
  const statuses = [run?.status, ...current.map((item) => item.status)];
  if (statuses.some((s) => s === "paused" || s === "suspended")) {
    return { state: "paused", label: `${stage} · 已暂停`, running: false, executionPrevented: true };
  }
  if (run?.blocker || statuses.some((s) => s === "blocked" || s === "waiting" || s?.startsWith("waiting_"))) {
    return { state: "waiting", label: `${stage} · 等待继续条件`, running: false };
  }
  if (statuses.some((s) => s === "active" || s === "running")) {
    return { state: "running", label: `${stage} · 执行中`, running: true };
  }
  if (statuses.some((s) => s === "completed" || s === "succeeded")) {
    return { state: "completed", label: `${stage} · 本次输出已结束`, running: false };
  }
  return { state: "idle", label: `${stage} · 暂无新的执行状态`, running: false };
}

export function currentStageStatus(
  stage: OverviewStage,
  snapshot: PublicSnapshot | null,
  status: RuntimeStatus | null,
  model?: RootConversationsModel,
  completionOverride?: QuestCompletionView | null,
): { state: ResearchRuntimeState; label: string } {
  const foreground = snapshot?.research_control.foreground ?? null;
  const fgQuestRef = status?.foreground?.quest_ref ?? foreground?.quest_ref ?? null;
  const completion = completionOverride ?? snapshot?.quest_completion?.current ?? null;
  if (completion && completionBelongsToQuest(completion, fgQuestRef)) {
    const phase = describeQuestCompletionState(completion);
    if (phase.phase === "ended") return { state: "completed", label: phase.runtimeLabel };
    if (phase.phase === "verifying") return { state: "advancing", label: phase.runtimeLabel };
    if (phase.phase === "awaiting") return { state: "awaiting_quest_completion", label: phase.runtimeLabel };
    // rejected / stale fall through to active stage!
  }
  if (model?.context.stale || model?.error) return { state: "unknown", label: "状态待确认" };
  const observedControl = model?.context.foreground ?? foreground;
  if (
    ["paused", "suspended"].includes(observedControl?.status ?? "") ||
    observedControl?.grant_status === "suspended" ||
    status?.state === "paused"
  ) {
    return { state: "paused", label: "已暂停" };
  }
  if (["completed", "closed"].includes(observedControl?.status ?? "")) {
    return { state: "completed", label: "本轮已结束" };
  }
  const authBlocks = findAuthoritativeBlocksForStage(
    model?.context.authoritativeBlocks ?? status?.authoritative_blocks ?? snapshot?.authoritative_blocks,
    stage,
  );
  if (authBlocks.length > 0) return { state: "blocked", label: "受阻" };
  const hardBlocks = findHardBlockAlerts(
    model?.context.checks ?? status?.health.checks ?? snapshot?.readiness.checks,
    { stage, status: observedControl?.status },
    model?.context.healthAlerts ?? status?.health_alerts ?? snapshot?.health_alerts,
  );
  const stageHardBlock = hardBlocks.find(
    (alert) =>
      !["target_run_worker", "target_runs", "target_root_lifecycle", "target_root"].includes(
        alert.check_name,
      ),
  );
  if (stageHardBlock) return { state: "blocked", label: "受阻" };
  if (
    ["blocked", "waiting", "revoked", "abandoned"].includes(observedControl?.status ?? "") ||
    ["revoked", "abandoned"].includes(observedControl?.grant_status ?? "")
  ) {
    return { state: "waiting", label: "等待继续条件" };
  }
  const sessions =
    model?.sessions.filter(
      (session) =>
        session.cycle_ref === (foreground?.cycle_ref ?? status?.foreground?.cycle_ref) &&
        (!session.question_ref ||
          session.question_ref === (foreground?.question_ref ?? status?.foreground?.question_ref)) &&
        session.is_current !== false,
    ) ?? [];
  const projection = snapshot
    ? {
        idea: snapshot.idea_stage,
        plan: snapshot.plan_stage,
        bundle: snapshot.bundle_stage,
        reasoning: snapshot.reasoning_stage,
      }[stage]
    : null;
  const exactCycle =
    !snapshot ||
    (projection?.stage_run_request?.cycle_ref ?? projection?.eligibility.cycle_ref) ===
      foreground?.cycle_ref;
  const active = sessions.find(
    (session) =>
      !rootSessionStatusUncertain(model?.data, session) &&
      (session.kind === "stage" || (stage === "bundle" && session.kind === "target")) &&
      exactCycle &&
      session.is_executing &&
      normalizeStageKey(session.stage) === stage &&
      (session.kind === "target"
        ? !snapshot?.bundle_stage ||
          snapshot.bundle_stage.target_graph.targets.some(
            (target) =>
              target.target_ref === session.target_ref &&
              target.target_run_ref === session.run_ref &&
              (target.canonical_status ?? target.status) === "running",
          )
        : !projection?.run?.run_ref || projection.run.run_ref === session.run_ref),
  );
  const runtime = cycleRuntime(snapshot, completion);
  const controlAllowsExecution =
    !foreground || (foreground.status === "active" && foreground.grant_status === "active");
  if (
    active &&
    controlAllowsExecution &&
    !runtime.executionPrevented &&
    (stage === "bundle" || runtime.running || status?.state === "running" || status?.state === "advancing")
  ) {
    return { state: "running", label: "执行中" };
  }
  if (hardBlocks.length > 0) return { state: "blocked", label: "受阻" };
  if (
    exactCycle &&
    sessions.some(
      (session) =>
        !rootSessionStatusUncertain(model?.data, session) &&
        session.kind === "stage" &&
        normalizeStageKey(session.stage) === stage &&
        !session.is_executing &&
        session.status === "waiting",
    )
  ) {
    return { state: "waiting", label: "等待继续条件" };
  }
  if (model?.data?.limited) return { state: "unknown", label: "状态待确认" };
  if (status?.state === "running" || status?.state === "advancing") {
    if (normalizeStageKey(status.foreground?.stage) === stage) {
      return { state: "running", label: "推进中" };
    }
  }
  if (runtime.state === "running") return { state: "unknown", label: "执行状态待确认" };
  return { state: runtime.state, label: runtime.label };
}

/* ── Active Target Status Observation for HomeHall ───────────────── */

export function useObservedHomeStatus(rawStatus: RuntimeStatus | null, statusError: boolean) {
  const [rootObservation, setRootObservation] = React.useState<{
    scope: string;
    data: RootSessions;
  } | null>(null);

  const rootScope =
    !statusError && canObserveActiveTarget(rawStatus) && rawStatus?.foreground
      ? JSON.stringify([
          rawStatus.foreground.quest_ref,
          rawStatus.foreground.cycle_ref,
          rawStatus.foreground.question_ref,
          rawStatus.revision_domain ?? "",
        ])
      : "";

  React.useEffect(() => {
    setRootObservation(null);
    if (!rootScope) return;
    const [questRef] = JSON.parse(rootScope) as string[];
    let stopped = false;
    let timer: number | undefined;
    const controller = new AbortController();

    const load = async () => {
      if (stopped || document.visibilityState === "hidden") return;
      try {
        const data = await fetchRootSessions(questRef, controller.signal);
        if (!stopped && data) setRootObservation({ scope: rootScope, data });
      } catch {
        if (!stopped) setRootObservation(null);
      } finally {
        if (!stopped && !document.hidden) {
          timer = window.setTimeout(() => void load(), TARGET_OBSERVATION_INTERVAL_MS);
        }
      }
    };

    const onVisible = () => {
      if (document.visibilityState !== "hidden") void load();
      else window.clearTimeout(timer);
    };
    document.addEventListener("visibilitychange", onVisible);
    void load();

    return () => {
      stopped = true;
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [rootScope]);

  const observation = observedActiveTarget(
    rawStatus,
    rootObservation?.scope === rootScope ? rootObservation.data : null,
  );
  return {
    effectiveStatus: observation?.status ?? rawStatus,
    targetObservation: observation,
  };
}

/* ── Root Conversations Model Hook (shared by Timeline & LiveStream) ── */

export type ReasoningRole = "reasoning" | "deepfetch" | "acquisition";

export const REASONING_ROLES: readonly ReasoningRole[] = ["reasoning", "deepfetch", "acquisition"];

export const REASONING_ROLE_LABELS: Record<ReasoningRole, string> = {
  reasoning: "Reasoning",
  deepfetch: "DeepFetch",
  acquisition: "Acquisition",
};

export function reasoningRoleOf(session: RootSession): ReasoningRole {
  return session.kind === "stage"
    ? "reasoning"
    : session.kind === "deepfetch"
      ? "deepfetch"
      : "acquisition";
}

export function sessionStageOf(session: RootSession): StageKey | null {
  return session.kind === "target" ? "bundle" : normalizeStageKey(session.stage);
}

export function sessionScopeLabel(session: RootSession, context: RootConversationContext): string {
  const foreground = context.foreground;
  if (session.cycle_ref && session.cycle_ref === foreground?.cycle_ref) return "当前轮";
  if (session.cycle_ref) return "历史轮次";
  return session.scope_label || "Quest 资料会话";
}

export type OperationReadingCache = {
  page: import("@/rootSessionsApi").RootOutput | null;
  chunks: { offset: number; text: string }[];
  browseOffset: number | null;
  tailOffset: number;
  visibleCount: number;
};

export type SessionReadingCache = {
  historyEnd: number | null;
  follow: boolean;
  scrollTop: number | null;
  operations: Map<string, OperationReadingCache>;
  detailsOpen: boolean;
};

export function useRootConversations(context: RootConversationContext, active: boolean) {
  const questRef = context.foreground?.quest_ref ?? context.questRef ?? null;
  const scope = JSON.stringify([context.revisionDomain ?? "", questRef ?? ""]);

  const [visible, setVisible] = React.useState(() => document.visibilityState !== "hidden");
  React.useEffect(() => {
    const change = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", change);
    return () => document.removeEventListener("visibilitychange", change);
  }, []);

  const [result, setResult] = React.useState<{ scope: string; data: RootSessions } | null>(null);
  const [failure, setFailure] = React.useState<{ scope: string; message: string } | null>(null);
  const error = failure?.scope === scope ? failure.message : null;
  const [retry, setRetry] = React.useState(0);
  const [selection, setSelection] = React.useState<{
    scope: string;
    cycleRef: string | null;
    stage: StageKey | null;
    ref: string | null;
    role?: ReasoningRole;
    timelineKind?: "stage" | "target";
    questionRef?: string;
    targetRef?: string;
    runRef?: string | null;
  } | null>(null);

  const retainedSelection = React.useRef<{ scope: string; session: RootSession } | null>(null);
  const [resolvedDirect, setResolvedDirect] = React.useState<{
    scope: string;
    ref: string;
    session: RootSession;
  } | null>(null);
  const readingCache = React.useMemo(() => new Map<string, SessionReadingCache>(), [scope]);
  const refresh = React.useCallback(() => setRetry((v) => v + 1), []);

  React.useEffect(() => {
    if (!active || !visible || !questRef) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let failures = 0;

    const load = async () => {
      try {
        const data = await fetchRootSessions(questRef, controller.signal);
        if (controller.signal.aborted) return;
        setResult({ scope, data });
        setFailure(null);
        failures = 0;
      } catch (caught) {
        if (controller.signal.aborted) return;
        failures += 1;
        setFailure({
          scope,
          message: caught instanceof Error ? caught.message : "root_sessions_unavailable",
        });
      }
      if (!controller.signal.aborted) {
        timer = window.setTimeout(() => void load(), Math.min(10_000, 2_500 * 2 ** failures));
      }
    };

    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [questRef, scope, active, visible, retry]);

  const data = result?.scope === scope ? result.data : null;
  const sessions = data?.sessions ?? [];
  const cycleRef = context.foreground?.cycle_ref ?? null;
  const currentStage = normalizeStageKey(context.foreground?.stage);
  const chosen = selection?.scope === scope ? selection : null;

  const reasoningDeepFetch = React.useCallback(
    (session: RootSession) => {
      if (
        session.creation_context_kind !== "autonomous_question_creation" ||
        normalizeStageKey(session.stage) !== "reasoning" ||
        !session.cycle_ref ||
        !session.owner_session_ref
      ) {
        return false;
      }
      const owner = sessions.find((item) => item.session_ref === session.owner_session_ref);
      return (
        owner?.kind === "stage" &&
        normalizeStageKey(owner.stage) === "reasoning" &&
        owner.cycle_ref === session.cycle_ref &&
        (!session.question_ref || !owner.question_ref || owner.question_ref === session.question_ref)
      );
    },
    [sessions],
  );

  const forStage = React.useCallback(
    (stage: StageKey, historical = false, selectedCycle = cycleRef) =>
      sessions
        .filter((session) => {
          const belongs =
            session.kind === "acquisition" ||
            (session.kind === "deepfetch"
              ? stage === "reasoning" && reasoningDeepFetch(session)
              : session.kind === "target"
                ? stage === "bundle"
                : normalizeStageKey(session.stage) === stage);
          const isHistory = Boolean(session.cycle_ref && session.cycle_ref !== selectedCycle);
          return belongs && isHistory === historical;
        })
        .sort((a, b) => {
          const rank = (s: RootSession) => ({ stage: 0, target: 1, deepfetch: 1, acquisition: 2 }[s.kind]);
          return (
            rank(a) - rank(b) ||
            (a.short_title || a.title).localeCompare(b.short_title || b.title, undefined, { numeric: true }) ||
            (a.created_at ?? 0) - (b.created_at ?? 0) ||
            a.session_ref.localeCompare(b.session_ref)
          );
        }),
    [sessions, cycleRef, reasoningDeepFetch],
  );

  const defaultRoot = React.useCallback(
    (stage: StageKey | null, selectedCycle = cycleRef) => {
      if (!stage) return null;
      const candidates = forStage(stage, false, selectedCycle);
      const own = candidates
        .filter((item) => item.kind === "stage")
        .sort(
          (a, b) =>
            Number(b.is_current === true) - Number(a.is_current === true) ||
            Number(b.is_executing) - Number(a.is_executing) ||
            (b.created_at ?? 0) - (a.created_at ?? 0) ||
            b.session_ref.localeCompare(a.session_ref),
        );
      if (stage === "reasoning") return own[0] ?? null;
      return own[0] ?? candidates.find((item) => item.is_executing) ?? candidates[0] ?? null;
    },
    [forStage, cycleRef],
  );

  const executing = React.useMemo(
    () =>
      sessions
        .filter((session) => session.is_executing)
        .sort(
          (a, b) =>
            Number(Boolean(cycleRef) && b.cycle_ref === cycleRef) -
              Number(Boolean(cycleRef) && a.cycle_ref === cycleRef) ||
            Number(Boolean(currentStage) && sessionStageOf(b) === currentStage) -
              Number(Boolean(currentStage) && sessionStageOf(a) === currentStage) ||
            Number(b.kind === "stage") - Number(a.kind === "stage") ||
            (a.created_at ?? 0) - (b.created_at ?? 0) ||
            a.session_ref.localeCompare(b.session_ref),
        ),
    [sessions, cycleRef, currentStage],
  );

  const current = executing[0] ?? defaultRoot(currentStage);
  const selectedStage = chosen?.stage ?? (current ? sessionStageOf(current) : null) ?? currentStage;
  const roleRoot = (role: ReasoningRole, selectedCycle = cycleRef) =>
    role === "reasoning"
      ? defaultRoot("reasoning", selectedCycle)
      : forStage("reasoning", false, selectedCycle).find((item) => reasoningRoleOf(item) === role) ?? null;
  const selectedRole = selectedStage === "reasoning" ? chosen?.role ?? "reasoning" : null;

  const timelineCandidates = chosen?.timelineKind
    ? sessions
        .filter(
          (session) =>
            session.cycle_ref === chosen.cycleRef &&
            (!session.question_ref || session.question_ref === chosen.questionRef) &&
            (chosen.timelineKind === "target"
              ? session.kind === "target" &&
                session.target_ref === chosen.targetRef &&
                (!chosen.runRef || session.run_ref === chosen.runRef)
              : session.kind === "stage" && normalizeStageKey(session.stage) === chosen.stage),
        )
        .sort(
          (a, b) =>
            Number(b.is_current === true) - Number(a.is_current === true) ||
            Number(b.is_executing) - Number(a.is_executing) ||
            (b.created_at ?? 0) - (a.created_at ?? 0) ||
            b.session_ref.localeCompare(a.session_ref),
        )
    : [];

  const observedSelection = chosen?.timelineKind
    ? (chosen.ref ? timelineCandidates.find((item) => item.session_ref === chosen.ref) : timelineCandidates[0]) ??
      null
    : chosen?.ref
      ? sessions.find((item) => item.session_ref === chosen.ref) ?? null
      : !chosen
        ? current
        : selectedRole
          ? roleRoot(selectedRole, chosen.cycleRef)
          : defaultRoot(selectedStage, chosen.cycleRef);

  const directSelection =
    chosen?.ref && resolvedDirect?.scope === scope && resolvedDirect.ref === chosen.ref
      ? resolvedDirect.session
      : null;
  const resolvedSelection = observedSelection ?? directSelection;
  const pendingRoot = chosen && !chosen.ref ? observedSelection : null;
  const selected =
    resolvedSelection ??
    (chosen?.ref &&
    retainedSelection.current?.scope === scope &&
    retainedSelection.current.session.session_ref === chosen.ref
      ? retainedSelection.current.session
      : null);
  const selectedUnavailable = Boolean(chosen?.ref && !resolvedSelection);

  React.useEffect(() => {
    if (!questRef || !chosen?.ref || observedSelection || !data) return;
    if (resolvedDirect?.scope === scope && resolvedDirect.ref === chosen.ref) return;
    const controller = new AbortController();
    void fetchRootSession(questRef, chosen.ref, controller.signal)
      .then((session) => {
        if (!controller.signal.aborted) {
          setResolvedDirect({ scope, ref: chosen.ref!, session });
        }
      })
      .catch(() => {
        /* keep graceful unavailable state */
      });
    return () => controller.abort();
  }, [questRef, scope, chosen?.ref, observedSelection, data, resolvedDirect, retry]);

  React.useEffect(() => {
    if (questRef && chosen?.ref && resolvedSelection) {
      retainedSelection.current = { scope, session: resolvedSelection };
    }
  }, [questRef, scope, chosen?.ref, resolvedSelection]);

  React.useEffect(() => {
    if (!pendingRoot || !chosen) return;
    setSelection((previous) =>
      previous === chosen ? { ...previous, ref: pendingRoot.session_ref } : previous,
    );
  }, [chosen, pendingRoot?.session_ref]);

  const selectStage = React.useCallback(
    (stage: StageKey, ref: string | null = null) =>
      setSelection(questRef ? { scope, cycleRef, stage, ref: ref ?? defaultRoot(stage)?.session_ref ?? null } : null),
    [questRef, scope, cycleRef, defaultRoot],
  );

  const selectTimelineStage = React.useCallback(
    (stage: StageKey, selectedCycle: string, questionRef: string, ref: string | null = null) =>
      setSelection(
        questRef ? { scope, cycleRef: selectedCycle, questionRef, stage, ref, timelineKind: "stage" } : null,
      ),
    [questRef, scope],
  );

  const selectTimelineTarget = React.useCallback(
    (
      targetRef: string,
      selectedCycle: string,
      questionRef: string,
      ref: string | null = null,
      runRef: string | null = null,
    ) =>
      setSelection(
        questRef
          ? {
              scope,
              cycleRef: selectedCycle,
              questionRef,
              stage: "bundle",
              ref,
              targetRef,
              runRef,
              timelineKind: "target",
            }
          : null,
      ),
    [questRef, scope],
  );

  const selectReasoningRole = React.useCallback(
    (role: ReasoningRole) =>
      setSelection(questRef ? { scope, cycleRef, stage: "reasoning", ref: null, role } : null),
    [questRef, scope, cycleRef],
  );

  const returnCurrent = React.useCallback(() => setSelection(null), []);

  const pinReading = React.useCallback(() => {
    if (!chosen && questRef && selected) {
      setSelection({
        scope,
        cycleRef: selected.cycle_ref,
        stage: selectedStage,
        ref: selected.session_ref,
      });
    }
  }, [chosen, questRef, selected, scope, selectedStage]);

  return {
    context,
    questRef,
    scope,
    data,
    sessions,
    error,
    refresh,
    current,
    selected,
    selectedStage,
    currentStage,
    selectedRole,
    selectedRef: chosen?.ref ?? null,
    selectedCycleRef: chosen?.cycleRef ?? selected?.cycle_ref ?? null,
    selectedTimelineKind: chosen?.timelineKind ?? null,
    selectedTargetRef: chosen?.targetRef ?? selected?.target_ref ?? null,
    selectedUnavailable,
    manualSelection: Boolean(chosen),
    readingCache,
    pinReading,
    forStage,
    selectStage,
    selectTimelineStage,
    selectTimelineTarget,
    selectReasoningRole,
    returnCurrent,
    active: active && visible,
  };
}

export type RootConversationsModel = ReturnType<typeof useRootConversations>;

export function scopedLiveOverview(
  snapshot: PublicSnapshot | null,
  overview: ResearchOverviewData | null,
  liveQuestRef: string | null,
): ResearchOverviewData | null {
  if (!overview || !liveQuestRef) return null;
  if (overview.quest_ref !== liveQuestRef) return null;
  const foreground = snapshot?.research_control.foreground;
  if (foreground && (overview.cycle_ref !== foreground.cycle_ref || overview.question_ref !== foreground.question_ref)) {
    return null;
  }
  return overview;
}
