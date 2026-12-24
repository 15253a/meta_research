import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { StageReadableOutput } from "./ReadableOutput";
import { ExecutionElapsed, type ExecutionClockSample } from "./ExecutionElapsed";
import { rootSessionStatusUncertain } from "./rootSessionObservation";
import { fetchRootOutput, fetchRootSession, fetchRootSessions, RootSessionError, type RootOperation, type RootOutput, type RootSession, type RootSessions } from "./rootSessionsApi";
import { spectrumStage, spectrumStages, type SpectrumStage } from "./Spectrum";
import { BoundedDetails, PageWindow } from "./BoundedDetails";
import { useOutputLanguage } from "./OutputLanguage";
import {
  extractExactMetricRows,
  type OverviewCycleTarget,
  type TargetRetryObservation,
} from "./targetResearchFacts";
import {
  resolveAuthoritativeBlockWithRefresh,
} from "./api";
import {
  createBlockCardLockController,
  findAuthoritativeBlocksForStage,
  findHardBlockAlerts,
  formatBlockActionLabelZh,
  formatSubmissionRevisionBanner,
  type AuthoritativeBlock,
  type HealthAlert,
  type HealthCheckItem,
  type SubmissionRevisionInfo,
} from "./runtimeAlerts";
import "./root-conversations.css";

const statusLabels = { executing: "正在执行", waiting: "等待继续", completed: "已完成", failed: "执行受阻", paused: "已暂停", pending: "等待启动" };
const reasoningRoles = ["reasoning", "deepfetch", "acquisition"] as const;
type ReasoningRole = typeof reasoningRoles[number];
const reasoningRoleLabels = { reasoning: "Reasoning", deepfetch: "DeepFetch", acquisition: "Acquisition" };
const reasoningRole = (session: RootSession): ReasoningRole => session.kind === "stage" ? "reasoning" : session.kind === "deepfetch" ? "deepfetch" : "acquisition";

const kindLabels = { stage: "阶段会话", target: "独立工作任务", deepfetch: "文献检索", acquisition: "全文获取" };
const sessionStage = (session: RootSession): SpectrumStage | null => session.kind === "target" ? "bundle" : spectrumStage(session.stage);
const childStatusLabels = { starting: "正在启动", running: "正在运行", completed: "已完成", failed: "已失败", cancelled: "已取消", unknown: "未知 · 待核实" };
const isHistoricalWaitingSession = (session: RootSession) => session.is_current === false && session.is_executing === false && session.status === "waiting";
export const rootSessionStatus = (session: RootSession, language: "zh" | "en" = "zh") => isHistoricalWaitingSession(session)
  ? language === "en" ? "Historical session" : "历史会话"
  : session.activity_label || statusLabels[session.status];
const timeText = (value: number | null) => value ? new Date(value * 1_000).toLocaleString("zh-CN", { hour12: false }) : "时间待确认";
const signedOutputIdentity = (page: RootOutput | null): string | null =>
  page?.transport_invocation_hash && /^[a-f0-9]{64}$/.test(page.transport_invocation_hash) && typeof page.phase === "string" && page.phase
    ? `${page.phase}:${page.transport_invocation_hash}` : null;

function RootOutputTimestamp({ sourceUpdatedAt }: { sourceUpdatedAt: number | null | undefined }) {
  return typeof sourceUpdatedAt === "number" && Number.isFinite(sourceUpdatedAt) && sourceUpdatedAt > 0
    ? <time>输出更新 · {timeText(sourceUpdatedAt)}</time>
    : <span>输出时间待确认</span>;
}

export type RootConversationContext = {
  questRef?: string | null;
  revisionDomain?: string;
  foreground: { quest_ref: string; cycle_ref: string; question_ref: string; stage: string; status?: string; grant_status?: string } | null;
  checks: readonly HealthCheckItem[];
  healthAlerts?: readonly HealthAlert[];
  authoritativeBlocks?: readonly AuthoritativeBlock[];
  submissionRevision?: SubmissionRevisionInfo | null;
  stale: boolean;
};

type OperationReadingState = {
  page: RootOutput | null; chunks: { offset: number; text: string }[]; browseOffset: number | null;
  tailOffset: number; clock: ExecutionClockSample | null; visibleCount: number;
};
type SessionReadingState = {
  historyEnd: number | null; follow: boolean; scrollTop: number | null; operations: Map<string, OperationReadingState>; detailsOpen: boolean;
};

function usePageVisible() {
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
  useEffect(() => {
    const change = () => setVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", change);
    return () => document.removeEventListener("visibilitychange", change);
  }, []);
  return visible;
}

export function useRootConversations(context: RootConversationContext, active: boolean) {
  const questRef = context.foreground?.quest_ref ?? context.questRef ?? null;
  const scope = JSON.stringify([context.revisionDomain, questRef]);
  const visible = usePageVisible();
  const [result, setResult] = useState<{ scope: string; data: RootSessions } | null>(null);
  const [failure, setFailure] = useState<{ scope: string; message: string } | null>(null);
  const error = failure?.scope === scope ? failure.message : null;
  const [retry, setRetry] = useState(0);
  const [selection, setSelection] = useState<{ scope: string; cycleRef: string | null; stage: SpectrumStage | null; ref: string | null; role?: ReasoningRole;
    timelineKind?: "stage" | "target"; questionRef?: string; targetRef?: string; runRef?: string | null } | null>(null);
  const retainedSelection = useRef<{ scope: string; session: RootSession } | null>(null);
  const [resolvedDirect, setResolvedDirect] = useState<{ scope: string; ref: string; session: RootSession } | null>(null);
  const readingCache = useMemo(() => new Map<string, SessionReadingState>(), [scope]);
  const refresh = useCallback(() => setRetry(value => value + 1), []);
  useEffect(() => {
    if (!active || !visible || !questRef) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let failures = 0;
    const load = async () => {
      try {
        const data = await fetchRootSessions(questRef, controller.signal);
        if (controller.signal.aborted) return;
        setResult({ scope, data }); setFailure(null); failures = 0;
      } catch (caught) {
        if (controller.signal.aborted) return;
        failures += 1;
        setFailure({ scope, message: caught instanceof Error ? caught.message : "root_sessions_unavailable" });
      }
      if (!controller.signal.aborted) timer = window.setTimeout(load, Math.min(10_000, 2_500 * 2 ** failures));
    };
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [questRef, scope, active, visible, retry]);
  const data = result?.scope === scope ? result.data : null;
  const sessions = data?.sessions ?? [];
  const cycleRef = context.foreground?.cycle_ref ?? null;
  const currentStage = spectrumStage(context.foreground?.stage);
  const chosen = selection?.scope === scope ? selection : null;
  const reasoningDeepFetch = (session: RootSession) => {
    if (session.creation_context_kind !== "autonomous_question_creation" || spectrumStage(session.stage) !== "reasoning"
      || !session.cycle_ref || !session.owner_session_ref) return false;
    const owner = sessions.find(item => item.session_ref === session.owner_session_ref);
    return owner?.kind === "stage" && spectrumStage(owner.stage) === "reasoning" && owner.cycle_ref === session.cycle_ref
      && (!session.question_ref || !owner.question_ref || owner.question_ref === session.question_ref);
  };
  const forStage = (stage: SpectrumStage, historical = false, selectedCycle = cycleRef) => sessions.filter(session => {
    const belongs = session.kind === "acquisition" || (session.kind === "deepfetch" ? stage === "reasoning" && reasoningDeepFetch(session)
      : session.kind === "target" ? stage === "bundle" : spectrumStage(session.stage) === stage);
    const isHistory = Boolean(session.cycle_ref && session.cycle_ref !== selectedCycle);
    return belongs && isHistory === historical;
  }).sort((a, b) => {
    const rank = (session: RootSession) => ({ stage: 0, target: 1, deepfetch: 1, acquisition: 2 }[session.kind]);
    return rank(a) - rank(b) || (a.short_title || a.title).localeCompare(b.short_title || b.title, undefined, { numeric: true })
      || (a.created_at ?? 0) - (b.created_at ?? 0) || a.session_ref.localeCompare(b.session_ref);
  });
  const defaultRoot = (stage: SpectrumStage | null, selectedCycle = cycleRef) => {
    if (!stage) return null;
    const candidates = forStage(stage, false, selectedCycle);
    const own = candidates.filter(item => item.kind === "stage").sort((a, b) =>
      Number(b.is_current === true) - Number(a.is_current === true) || Number(b.is_executing) - Number(a.is_executing)
      || (b.created_at ?? 0) - (a.created_at ?? 0) || b.session_ref.localeCompare(a.session_ref));
    if (stage === "reasoning") return own[0] ?? null;
    return own[0] ?? candidates.find(item => item.is_executing) ?? candidates[0] ?? null;
  };
  const executing = sessions.filter(session => session.is_executing).sort((a, b) =>
    Number(Boolean(cycleRef) && b.cycle_ref === cycleRef) - Number(Boolean(cycleRef) && a.cycle_ref === cycleRef)
    || Number(Boolean(currentStage) && sessionStage(b) === currentStage) - Number(Boolean(currentStage) && sessionStage(a) === currentStage)
    || Number(b.kind === "stage") - Number(a.kind === "stage")
    || (a.created_at ?? 0) - (b.created_at ?? 0) || a.session_ref.localeCompare(b.session_ref));
  const current = executing[0]
    ?? defaultRoot(currentStage);
  const selectedStage = chosen?.stage ?? (current ? sessionStage(current) : null) ?? currentStage;
  const roleRoot = (role: ReasoningRole, selectedCycle = cycleRef) => role === "reasoning" ? defaultRoot("reasoning", selectedCycle) : forStage("reasoning", false, selectedCycle).find(item => reasoningRole(item) === role) ?? null;
  const selectedRole = selectedStage === "reasoning" ? chosen?.role ?? "reasoning" : null;
  const timelineCandidates = chosen?.timelineKind ? sessions.filter(session => session.cycle_ref === chosen.cycleRef
    && (!session.question_ref || session.question_ref === chosen.questionRef)
    && (chosen.timelineKind === "target" ? session.kind === "target" && session.target_ref === chosen.targetRef
      && (!chosen.runRef || session.run_ref === chosen.runRef) : session.kind === "stage" && spectrumStage(session.stage) === chosen.stage))
    .sort((a, b) => Number(b.is_current === true) - Number(a.is_current === true)
      || Number(b.is_executing) - Number(a.is_executing) || (b.created_at ?? 0) - (a.created_at ?? 0)
      || b.session_ref.localeCompare(a.session_ref)) : [];
  // A timeline click binds its exact work, including an empty stage or Target.
  // Never substitute the foreground's current root for that selection.
  const observedSelection = chosen?.timelineKind ? (chosen.ref ? timelineCandidates.find(item => item.session_ref === chosen.ref) : timelineCandidates[0]) ?? null
    : chosen?.ref ? sessions.find(item => item.session_ref === chosen.ref) ?? null
    : !chosen ? current : selectedRole ? roleRoot(selectedRole, chosen.cycleRef) : defaultRoot(selectedStage, chosen.cycleRef);
  const directSelection = chosen?.ref && resolvedDirect?.scope === scope && resolvedDirect.ref === chosen.ref
    ? resolvedDirect.session
    : null;
  const resolvedSelection = observedSelection ?? directSelection;
  const pendingRoot = chosen && !chosen.ref ? observedSelection : null;
  const selected = resolvedSelection ?? (chosen?.ref && retainedSelection.current?.scope === scope
    && retainedSelection.current.session.session_ref === chosen.ref ? retainedSelection.current.session : null);
  const selectedUnavailable = Boolean(chosen?.ref && !resolvedSelection);
  useEffect(() => {
    if (!questRef || !chosen?.ref || observedSelection || !data) return;
    if (resolvedDirect?.scope === scope && resolvedDirect.ref === chosen.ref) return;
    const controller = new AbortController();
    void fetchRootSession(questRef, chosen.ref, controller.signal)
      .then(session => {
        if (!controller.signal.aborted) {
          setResolvedDirect({ scope, ref: chosen.ref!, session });
        }
      })
      .catch(() => { /* keep graceful unavailable state */ });
    return () => controller.abort();
  }, [questRef, scope, chosen?.ref, observedSelection, data, resolvedDirect, retry]);
  useEffect(() => {
    if (questRef && chosen?.ref && resolvedSelection) retainedSelection.current = { scope, session: resolvedSelection };
  }, [questRef, scope, chosen?.ref, resolvedSelection]);
  // A pending role has no invented session identity. Bind it once its real root appears,
  // then keep that exact root through subsequent index refreshes and new roots.
  useEffect(() => {
    if (!pendingRoot || !chosen) return;
    setSelection(previous => previous === chosen ? { ...previous, ref: pendingRoot.session_ref } : previous);
  }, [chosen, pendingRoot?.session_ref]);
  const selectStage = (stage: SpectrumStage, ref: string | null = null) => setSelection(questRef ? { scope, cycleRef, stage, ref: ref ?? defaultRoot(stage)?.session_ref ?? null } : null);
  const selectTimelineStage = (stage: SpectrumStage, selectedCycle: string, questionRef: string, ref: string | null = null) => setSelection(questRef
    ? { scope, cycleRef: selectedCycle, questionRef, stage, ref, timelineKind: "stage" } : null);
  const selectTimelineTarget = (targetRef: string, selectedCycle: string, questionRef: string, ref: string | null = null, runRef: string | null = null) => setSelection(questRef
    ? { scope, cycleRef: selectedCycle, questionRef, stage: "bundle", ref, targetRef, runRef, timelineKind: "target" } : null);
  const selectReasoningRole = (role: ReasoningRole) => setSelection(questRef ? { scope, cycleRef, stage: "reasoning", ref: null, role } : null);
  const returnCurrent = () => setSelection(null);
  const pinReading = () => {
    if (!chosen && questRef && selected) setSelection({ scope, cycleRef: selected.cycle_ref, stage: selectedStage, ref: selected.session_ref });
  };
  return { context, questRef, scope, data, sessions, error, refresh, current, selected, selectedStage, currentStage, selectedRole,
    selectedRef: chosen?.ref ?? null, selectedCycleRef: chosen?.cycleRef ?? selected?.cycle_ref ?? null,
    selectedTimelineKind: chosen?.timelineKind ?? null, selectedTargetRef: chosen?.targetRef ?? selected?.target_ref ?? null,
    selectedUnavailable, manualSelection: Boolean(chosen), readingCache, pinReading, forStage, selectStage, selectTimelineStage, selectTimelineTarget, selectReasoningRole, returnCurrent, active: active && visible };

}

export type RootConversationsModel = ReturnType<typeof useRootConversations>;
type Model = RootConversationsModel;

export function focusResearchOutput(): void {
  requestAnimationFrame(() => {
    const output = document.getElementById("research-activity");
    output?.focus({ preventScroll: true });
    output?.scrollIntoView({ block: "start" });
  });
}

export function StageRootSessions({ model, stage, onOpenOutput }: { model: Model; stage: SpectrumStage; onOpenOutput?: () => void }) {
  const { language } = useOutputLanguage();
  const sessions = model.forStage(stage), historical = model.forStage(stage, true);
  const stageName = spectrumStages.find(item => item.id === stage)!.name;
  const choices = (items: RootSession[], history = false) => items.map(session => {
    const label = session.short_title || (session.kind === "stage" ? stageName : kindLabels[session.kind]);
    const sameLabel = (history ? historical : sessions).filter(item => (item.short_title || (item.kind === "stage" ? stageName : kindLabels[item.kind])) === label);
    const ordinal = sameLabel.length > 1 ? ` ${sameLabel.findIndex(item => item.session_ref === session.session_ref) + 1}` : "";
    const scope = sessionScope(session, model.context);
    const executing = !model.context.stale && !model.error && !rootSessionStatusUncertain(model.data, session) && session.is_executing;
    return <button type="button" key={session.session_ref} data-session-ref={session.session_ref}
      data-executing={executing}
      aria-pressed={model.selectedStage === stage && model.selected?.session_ref === session.session_ref}
      aria-label={`${label}${ordinal} · ${scope} · ${model.error ? "上次记录" : rootSessionStatus(session, language)}`}
      title={`${session.title} · ${scope} · ${rootSessionStatus(session, language)}`}
      onClick={() => { model.selectStage(stage, session.session_ref); onOpenOutput?.(); }}>
      {executing ? <i className="root-running-spinner" aria-hidden="true" /> : null}
      <span>{label}{ordinal}</span><small>{session.kind === "acquisition" ? "共享" : session.kind === "deepfetch" && !session.cycle_ref ? scope : history ? "历史" : ""}</small>
    </button>;
  });
  const missingRoles = stage === "reasoning" ? reasoningRoles.filter(role => !sessions.some(session => reasoningRole(session) === role)) : [];
  const uncertain = Boolean(model.context.stale || model.error || model.data?.limited);
  const roleStatus = !model.data ? uncertain ? "状态待确认" : "正在读取" : uncertain ? "状态待确认" : "待启动";
  return <details className="stage-root-sessions">
    <summary>研究会话{model.data ? ` · ${sessions.length}` : ""}</summary>
    <p className="stage-root-count">{stage === "reasoning" ? `3 个根 session 入口 · ${model.data ? `${sessions.length} 个已建立 · ${uncertain ? "其余状态待确认" : `${missingRoles.length} 个待启动`}` : roleStatus}`
      : model.data ? `${sessions.length} 个根 session${uncertain ? " · 上次记录" : ""}` : model.error ? "会话暂不可用" : "正在读取会话…"}</p>
    <div className="stage-root-links" role="group" aria-label={`${stageName} 本轮根会话`}>
      {stage === "reasoning" ? reasoningRoles.map(role => {
        const actual = sessions.filter(session => reasoningRole(session) === role);
        return actual.length ? choices(actual) : <button type="button" key={`pending-${role}`} data-root-role={role}
          aria-pressed={model.selectedStage === "reasoning" && model.selectedRole === role && !model.selected && !model.selectedRef}
          aria-label={`${reasoningRoleLabels[role]} · ${roleStatus}`} onClick={() => { model.selectReasoningRole(role); onOpenOutput?.(); }}>
          <span>{reasoningRoleLabels[role]}</span><small>{roleStatus}</small>
        </button>;
      }) : <PageWindow items={sessions} label={`${stageName} 本轮会话分页`} render={session => choices([session])} />}
    </div>
    {stage !== "reasoning" && model.data && !sessions.length ? <small className="stage-root-empty">尚未建立</small> : null}
    {historical.length ? <BoundedDetails className="stage-root-history" summary={`历史会话 · ${historical.length}`}>{() => <div className="stage-root-links" role="group" aria-label={`${stageName} 历史根会话`}><PageWindow items={[...historical].sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0))} label={`${stageName} 历史会话分页`} render={session => choices([session], true)} /></div>}</BoundedDetails> : null}
  </details>;
}

function sessionScope(session: RootSession, context: RootConversationContext) {
  const foreground = context.foreground;
  if (session.cycle_ref && session.cycle_ref === foreground?.cycle_ref) return "当前轮";
  if (session.cycle_ref) return "历史轮次";
  return session.scope_label || "Quest 资料会话";
}

export function RootConversations({ model, connected, polling = false, targetRetry, overviewTargets, onRefreshStatus, onHide, onReturnCurrent }: {
  model: Model; connected: boolean; polling?: boolean; targetRetry?: TargetRetryObservation | null; overviewTargets?: readonly OverviewCycleTarget[]; onRefreshStatus?: () => void | Promise<void>; onHide?: () => void; onReturnCurrent?: () => void;
}) {
  const foreground = model.context.foreground;
  const authBlocks = findAuthoritativeBlocksForStage(model.context.authoritativeBlocks, model.selectedStage ?? foreground?.stage);
  const hardBlockAlerts = findHardBlockAlerts(model.context.checks, foreground, model.context.healthAlerts);
  const hardBlock = hardBlockAlerts[0] ?? null;
  const blockLockRef = useRef(createBlockCardLockController());
  const submittedBlockGensRef = useRef<Set<string>>(new Set());
  const [lockedBlockActions, setLockedBlockActions] = useState<Record<string, string>>({});
  const [submittedBlockGens, setSubmittedBlockGens] = useState<Record<string, boolean>>({});
  const [blockErrors, setBlockErrors] = useState<Record<string, string>>({});
  const [blockFeedback, setBlockFeedback] = useState<Record<string, string>>({});
  const handleBlockAction = async (block: AuthoritativeBlock, action: string) => {
    const genKey = `${block.block_id}:${block.generation}`;
    if (submittedBlockGensRef.current.has(genKey)) return;
    if (!blockLockRef.current.tryAcquire(block.block_id, action)) return;
    setLockedBlockActions(blockLockRef.current.snapshot());
    setBlockErrors(prev => { const next = { ...prev }; delete next[block.block_id]; return next; });
    setBlockFeedback(prev => { const next = { ...prev }; delete next[block.block_id]; return next; });
    try {
      const result = await resolveAuthoritativeBlockWithRefresh(block, action, async () => {
        model.refresh();
        await onRefreshStatus?.();
      });
      if (result === null) {
        setBlockFeedback(prev => ({ ...prev, [block.block_id]: "该阻塞项状态已变化，正在刷新最新状态…" }));
      } else {
        submittedBlockGensRef.current.add(genKey);
        setSubmittedBlockGens(prev => ({ ...prev, [genKey]: true }));
        setBlockFeedback(prev => ({ ...prev, [block.block_id]: "已提交恢复操作，正在同步最新状态…" }));
      }
    } catch (error) {
      setBlockErrors(prev => ({ ...prev, [block.block_id]: error instanceof Error ? error.message : "unlock_failed" }));
    } finally {
      blockLockRef.current.release(block.block_id);
      setLockedBlockActions(blockLockRef.current.snapshot());
    }
  };
  const failure = hardBlock
    ? { name: hardBlock.check_name, status: hardBlock.status, reason: { code: hardBlock.reason_code } }
    : undefined;
  const usageLimit = hardBlock?.reason_code === "codex_usage_limit";
  const retrySummary = failure && targetRetry?.checkName === failure.name && targetRetry.reasonCode === failure.reason?.code ? targetRetry.summary : null;
  const revisionBanner = formatSubmissionRevisionBanner(model.context.submissionRevision);
  const choices = model.selected && !model.sessions.some(session => session.session_ref === model.selected?.session_ref)
    ? [...model.sessions, model.selected] : model.sessions;
  const select = (session: RootSession) => model.selectStage(sessionStage(session) ?? model.selectedStage ?? model.currentStage ?? "idea", session.session_ref);
  const targets = model.forStage("bundle").filter(session => session.kind === "target");
  const sessionKnown = (session: RootSession | null | undefined) => !model.context.stale && !model.error && !rootSessionStatusUncertain(model.data, session);
  const sessionDisplay = (session: RootSession) => {
    if (!sessionKnown(session)) return { executing: false, label: "状态待确认" };
    if (!session.is_executing) return { executing: false, label: rootSessionStatus(session) };
    const executing = session.status === "executing" && Boolean(model.data?.active_session_refs.includes(session.session_ref));
    return { executing, label: executing ? rootSessionStatus(session) : "状态待确认" };
  };
  const selectedExecuting = Boolean(model.selected && !model.selectedUnavailable && sessionDisplay(model.selected).executing);
  const activeExecutingSessions = choices.filter(session => sessionDisplay(session).executing);
  const selectedOverviewTarget = useMemo(() => {
    const ref = model.selected?.target_ref ?? model.selectedTargetRef;
    if (!ref || !overviewTargets?.length) return null;
    return overviewTargets.find(item => item.target_ref === ref) ?? null;
  }, [model.selected?.target_ref, model.selectedTargetRef, overviewTargets]);
  return <section className="research-flow root-conversations" id="research-activity" tabIndex={-1} aria-labelledby="research-trace-title">
    <header className="research-flow-heading"><div className="research-flow-title"><h2 id="research-trace-title">研究过程</h2>
      <span className="research-connection" data-connected={connected || polling}><i />{model.context.stale ? "状态待确认 · 保留记录" : connected ? "实时连接" : polling ? "定时更新" : "连接中断 · 保留记录"}</span></div>
      {activeExecutingSessions.length ? <nav className="root-working-now" aria-label="当前正在工作的会话"><span>正在工作</span>{activeExecutingSessions.map(session => {
        const name = session.short_title || session.title;
        const sameName = choices.filter(choice => (choice.short_title || choice.title) === name);
        const ordinal = sameName.length > 1 ? ` ${sameName.findIndex(choice => choice.session_ref === session.session_ref) + 1}` : "";
        const { label } = sessionDisplay(session);
        return <button key={session.session_ref} type="button" data-working-session-ref={session.session_ref}
          title={`${session.title} · ${label}`}
          aria-label={`切换到正在工作的 ${name}${ordinal}`}
          aria-pressed={model.selected?.session_ref === session.session_ref}
          onClick={() => select(session)}>
          <i className="root-running-spinner" aria-hidden="true" />
          <span>{name}{ordinal}</span>
        </button>;
      })}</nav> : null}
      {onHide ? <button type="button" className="research-panel-hide" aria-label="隐藏研究过程" aria-controls="research-output-panel" onClick={onHide}>−</button> : null}
    </header>
    <div className="root-session-controls" tabIndex={0} aria-label="会话选择与状态">
    <div className="root-view-toolbar">
      <label>查看会话<span className="root-session-select" data-executing={selectedExecuting}>
        {selectedExecuting ? <i className="root-running-spinner" aria-hidden="true" /> : null}
        <select aria-label="选择查看的会话" value={model.selected?.session_ref ?? ""} onChange={event => {
          const session = choices.find(item => item.session_ref === event.target.value);
          if (session) select(session);
        }}>
          {!model.selected ? <option value="">{model.data ? "暂无会话" : "正在读取…"}</option> : null}
          {choices.map(session => {
            const name = session.short_title || session.title;
            const sameName = choices.filter(choice => (choice.short_title || choice.title) === name);
            return <option key={session.session_ref} value={session.session_ref}>{name}{sameName.length > 1 ? ` ${sameName.findIndex(choice => choice.session_ref === session.session_ref) + 1}` : ""} · {sessionScope(session, model.context)} · {sessionDisplay(session).label}</option>;
          })}
        </select>
      </span></label>
      {model.manualSelection ? <button type="button" className="root-return-current" onClick={() => { model.returnCurrent(); onReturnCurrent?.(); }}>返回当前执行</button>
        : <span className="root-follow-label">{selectedExecuting ? "跟随当前执行" : "当前工作"}</span>}
    </div>
    {targets.length ? <nav className="root-parallel-targets" aria-label="并行 Target 会话"><span>Target</span>{targets.map(session => {
      const name = session.short_title || session.title;
      const sameName = targets.filter(target => (target.short_title || target.title) === name);
      const { executing, label } = sessionDisplay(session);
      const known = sessionKnown(session);
      const stateTag = !session.is_executing && session.status === "completed" ? { text: "已完成", cls: "root-target-completed" }
        : !executing && known && session.status === "failed" ? { text: "受阻", cls: "root-target-failed" }
        : !executing && known && session.status === "paused" ? { text: "已暂停", cls: "root-target-state" }
        : null;
      return <button key={session.session_ref} type="button" data-session-ref={session.session_ref} data-executing={executing}
        title={`${session.title} · ${label}`}
        aria-label={`${name} · ${executing ? "正在执行" : label}`}
        aria-pressed={model.selected?.session_ref === session.session_ref} onClick={() => select(session)}>
        {executing ? <i className="root-running-spinner" aria-hidden="true" /> : null}
        <span>{name}{sameName.length > 1 ? ` · ${sameName.findIndex(target => target.session_ref === session.session_ref) + 1}` : ""}</span>
        {stateTag ? <span className={stateTag.cls}>{stateTag.text}</span> : null}
      </button>;
    })}</nav> : null}
    {authBlocks.length > 0 ? <div className="authoritative-block-list root-auth-blocks" role="region" aria-label="需要你确认恢复的阻塞项" data-testid="research-authoritative-blocks">
      {authBlocks.map(block => {
        const genKey = `${block.block_id}:${block.generation}`;
        const activeAction = lockedBlockActions[block.block_id] ?? null;
        const alreadySubmitted = Boolean(submittedBlockGens[genKey]);
        const cardLocked = activeAction !== null || alreadySubmitted;
        const cardError = blockErrors[block.block_id] ?? null;
        const cardFeedback = blockFeedback[block.block_id] ?? null;
        const scopeLabel = block.scope_kind === "stage" ? "阶段推进" : block.scope_kind === "target" ? "工作项" : "共享资源";
        return (
          <article
            key={genKey}
            className="authoritative-block-card"
            data-submitting={cardLocked ? "true" : "false"}
            aria-busy={cardLocked}
            role="alert"
          >
            <div className="authoritative-block-card-head">
              <b>{block.summary_zh}</b>
              <span className="authoritative-block-scope">{scopeLabel}</span>
            </div>
            <p className="authoritative-block-hint">{block.action_hint_zh}</p>
            <div className="authoritative-block-actions">
              {block.allowed_actions.map(action => (
                <button
                  key={action}
                  type="button"
                  disabled={cardLocked}
                  onClick={() => void handleBlockAction(block, action)}
                >
                  {activeAction === action ? "正在提交…" : formatBlockActionLabelZh(action)}
                </button>
              ))}
            </div>
            {cardFeedback ? <p className="authoritative-block-feedback" role="status">{cardFeedback}</p> : null}
            {cardError ? (
              <div className="authoritative-block-error" role="alert">
                <span>未能完成解锁操作，请重试。</span>
                <details className="authoritative-block-tech"><summary>技术详情</summary><code>{cardError}</code></details>
              </div>
            ) : null}
            <details className="authoritative-block-tech"><summary>技术详情</summary><code>{block.block_id} · {block.block_reason} (gen={block.generation})</code></details>
          </article>
        );
      })}
    </div> : hardBlock ? <div className="root-worker-notice root-worker-hard-block" data-testid="research-current-worker-blocker">
      <div role="status">
        <b>{retrySummary ?? (usageLimit ? "模型额度已用尽" : `${hardBlock.component_label}受阻`)}</b>
        <span>{retrySummary ? "原会话正在继续；上次错误与研究记录仍保留。" : `${hardBlock.reason_zh}。${hardBlock.action_zh}`}</span>
      </div>
      <details><summary>技术详情</summary><code>{hardBlock.check_name} · {hardBlock.reason_code}</code></details>
    </div> : null}
    {authBlocks.length === 0 && !hardBlock && revisionBanner ? <div className="root-worker-notice root-submission-revision" data-severity={revisionBanner.severity} data-testid="research-submission-revision" role="status">
      <div>
        <b>{revisionBanner.text}</b>
        {revisionBanner.detail ? <span>{revisionBanner.detail}</span> : null}
      </div>
      <details><summary>技术详情</summary><code>{revisionBanner.code}</code></details>
    </div> : null}
    {model.error || model.data?.limited ? <div className="root-session-warning" role="status">{model.error ? "会话暂时无法更新，保留已读取记录。" : "部分会话记录未完整载入。"}<button onClick={model.refresh}>重新读取</button>{model.error ? <details><summary>状态详情</summary><code>{model.error}</code></details> : null}</div> : null}
    {selectedExecuting && model.selected?.output_pending ? <p className="root-follow-label root-output-pending" role="status">当前输出仍在写入，已有记录可继续阅读；新内容会自动更新。</p> : null}
    {model.selectedUnavailable && model.selected ? <div className="root-session-warning" role="status">所选根会话暂不可读取，保留已读取内容和阅读位置。<button onClick={model.refresh}>重新读取所选会话</button></div> : null}
    </div>
    {model.selected && model.questRef ? <RootSessionTimeline key={`${model.scope}:${model.selected.session_ref}`} questRef={model.questRef} session={model.selected} scope={sessionScope(model.selected, model.context)} active={model.active} stale={!sessionKnown(model.selected) || model.selectedUnavailable} readingCache={model.readingCache} followCurrent={!model.manualSelection} onReadHistory={model.pinReading} overviewTarget={selectedOverviewTarget} />
      : model.selectedTimelineKind ? <p className="research-output-empty">{model.selectedRef ? "所选会话暂不可读取。" : !model.data ? "正在读取所选工作会话…" : model.error || model.data.limited ? "所选工作会话暂不可确认，请重新读取。" : model.selectedTimelineKind === "target" ? "所选工作项尚无会话。" : "所选轮次的此阶段尚无会话。"}</p>
      : model.selectedStage === "reasoning" && model.selectedRole && !model.selectedRef ? <section className="research-conversation root-pending-role" aria-label={`${reasoningRoleLabels[model.selectedRole]} 待启动会话`} data-root-role={model.selectedRole}>
        <h3>{reasoningRoleLabels[model.selectedRole]}</h3>
        <p>{!model.data || model.error || model.data.limited ? "正在确认此入口的根会话状态。" : model.selectedRole === "deepfetch" ? "Reasoning 尚未建立由本阶段发起的 DeepFetch 根会话。" : model.selectedRole === "reasoning" ? "当前轮尚未建立 Reasoning 根会话。" : "此 Quest 尚未建立共享 Acquisition 根会话。"}</p>
        <small>{model.data && !model.error && !model.data.limited ? "待启动 · 建立后会自动显示该根会话的对话流。" : "确认后会显示对应的真实会话。"}</small>
      </section> : <p className="research-output-empty">{model.selectedRef ? "所选根会话暂不可读取，正在重新获取；也可在上方选择其他会话。" : model.data ? "所选阶段尚未建立根会话。产生后会自动显示；可在上方切换阶段。" : "正在读取研究会话…"}</p>}
  </section>;
}

function RootTargetMetricsCard({ target }: { target: OverviewCycleTarget }) {
  const [expanded, setExpanded] = useState(false);
  const rows = extractExactMetricRows(target.metrics_rows);
  if (!rows.length && !target.research_note_excerpt) return null;
  const shown = expanded ? rows : rows.slice(0, 4);
  const totalCount = typeof target.metrics_rows_total === "number" ? target.metrics_rows_total : rows.length;
  return <details className="root-target-metrics-card" open data-testid="right-target-metrics-card">
    <summary><b>{target.target_key} · 指标与笔记</b><span className="tabular-nums">{rows.length ? `${totalCount} 组精确指标` : "研究笔记摘要"}</span></summary>
    <div className="root-target-metrics-body">
      {rows.length ? <table className="timeline-metrics-table">
        <thead><tr><th>方法 / 对照</th><th>精确指标</th><th>判定</th></tr></thead>
        <tbody>
          {shown.map((row, idx) => <tr key={`${row.run_key ?? ""}:${row.attempt_key ?? idx}`}>
            <td className="timeline-metric-method" data-label="方法 / 对照" title={row.summary ?? undefined}>{row.method_label}</td>
            <td className="timeline-metric-values" data-label="精确指标">{row.metrics.map(m => <span key={m.key} className="timeline-metric-chip"><em>{m.key}</em><code>{m.value_text}</code></span>)}</td>
            <td className="timeline-metric-verdict" data-label="判定">{row.verdict ?? "已记录"}</td>
          </tr>)}
        </tbody>
      </table> : null}
      {rows.length > 4 ? <button type="button" className="timeline-metrics-expand" onClick={() => setExpanded(open => !open)}>
        {expanded ? "收起指标明细" : `展开全部 ${rows.length} 条记录`}
      </button> : null}
      {totalCount > rows.length ? <p className="timeline-metrics-truncated tabular-nums">共 {totalCount} 条运行记录，已载入 {rows.length} 条，当前展示 {shown.length} 条。</p> : null}
      {target.research_note_excerpt ? <p className="timeline-target-note">{target.research_note_excerpt}</p> : null}
    </div>
  </details>;
}

function RootSessionTimeline({ questRef, session, scope, active, stale, readingCache, followCurrent, onReadHistory, overviewTarget }: { questRef: string; session: RootSession; scope: string; active: boolean; stale: boolean; readingCache: Map<string, SessionReadingState>; followCurrent: boolean; onReadHistory: () => void; overviewTarget?: OverviewCycleTarget | null }) {
  const { language } = useOutputLanguage();
  const [reading] = useState(() => {
    const state = readingCache.get(session.session_ref) ?? { historyEnd: null, follow: true, scrollTop: null, operations: new Map<string, OperationReadingState>(), detailsOpen: false };
    if (followCurrent) {
      state.historyEnd = null; state.follow = true; state.scrollTop = null; state.detailsOpen = false;
      for (const output of state.operations.values()) { output.browseOffset = null; output.visibleCount = 80; }
    }
    readingCache.set(session.session_ref, state);
    return state;
  });
  const [historyEnd, setHistoryEnd] = useState<number | null>(reading.historyEnd);
  const [follow, setFollow] = useState(reading.follow);
  const [detailsOpen, setDetailsOpen] = useState(reading.detailsOpen);
  const [resumeSeq, setResumeSeq] = useState(0);
  const prevFollowCurrentRef = useRef(followCurrent);
  useEffect(() => {
    const wasFollowing = prevFollowCurrentRef.current;
    prevFollowCurrentRef.current = followCurrent;
    if (!wasFollowing && followCurrent) {
      reading.historyEnd = null;
      reading.follow = true;
      reading.scrollTop = null;
      reading.detailsOpen = false;
      for (const output of reading.operations.values()) {
        output.browseOffset = null;
        output.visibleCount = 80;
      }
      setHistoryEnd(null);
      setFollow(true);
      setDetailsOpen(false);
      setResumeSeq(v => v + 1);
    }
  }, [followCurrent, reading]);
  const [outputSources, setOutputSources] = useState(() => new Map([...reading.operations].flatMap(([ref, state]) => {
    const identity = signedOutputIdentity(state.page);
    return identity ? [[ref, identity] as const] : [];
  })));
  const recordOutputSource = useCallback((ref: string, identity: string | null) => {
    setOutputSources(previous => {
      if ((previous.get(ref) ?? null) === identity) return previous;
      const next = new Map(previous);
      if (identity) next.set(ref, identity); else next.delete(ref);
      return next;
    });
  }, []);
  const [detailsHost, setDetailsHost] = useState<HTMLDivElement | null>(null);
  const [clockHost, setClockHost] = useState<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const autoScroll = useRef<number | null>(null);
  const intentTimeout = useRef<number | null>(null);
  const readingIntent = useRef<{ top: number; pointerId?: number } | null>(null);
  const touchY = useRef<number | null>(null);
  const cancelAutoScroll = useCallback(() => {
    if (autoScroll.current !== null) cancelAnimationFrame(autoScroll.current);
    autoScroll.current = null;
  }, []);
  const clearReadingIntent = useCallback(() => {
    if (intentTimeout.current !== null) clearTimeout(intentTimeout.current);
    intentTimeout.current = null; readingIntent.current = null;
  }, []);
  const onOutput = useCallback(() => {
    cancelAutoScroll();
    if (reading.follow) autoScroll.current = requestAnimationFrame(() => {
      autoScroll.current = null;
      const node = scrollRef.current;
      if (node && reading.follow && !readingIntent.current) node.scrollTop = node.scrollHeight;
    });
  }, [reading, cancelAutoScroll]);
  const readIntent = (node: HTMLDivElement, pointerId?: number) => {
    // Passive wheel/touch handlers can run after the browser has already moved.
    const top = Math.max(node.scrollTop, reading.scrollTop ?? node.scrollTop);
    if (!reading.follow || top <= 0) return;
    cancelAutoScroll(); clearReadingIntent();
    readingIntent.current = { top, pointerId };
    // An input that never scrolls must not turn a later layout change into a pause.
    if (pointerId === undefined) intentTimeout.current = window.setTimeout(() => {
      clearReadingIntent(); onOutput();
    }, 300);
  };
  const children = (session.children ?? []).filter(child => child.parent_session_ref === session.session_ref);
  const operations = [...session.operations].sort((a, b) => (a.created_at ?? 0) - (b.created_at ?? 0) || a.operation_ref.localeCompare(b.operation_ref));
  const end = Math.min(historyEnd ?? operations.length, operations.length);
  const start = Math.max(0, end - 4);
  const pauseReading = (readingEnd = end) => {
    cancelAutoScroll(); clearReadingIntent();
    reading.follow = false; reading.historyEnd = readingEnd;
    reading.scrollTop = scrollRef.current?.scrollTop ?? null;
    setFollow(false); setHistoryEnd(readingEnd); onReadHistory();
  };
  useEffect(() => {
    reading.historyEnd = historyEnd; reading.follow = follow;
    const visibleOperations = new Set(operations.slice(start, end).map(operation => operation.operation_ref));
    // Keep each remembered session bounded to the four calls in its reading window.
    for (const ref of reading.operations.keys()) if (!visibleOperations.has(ref)) reading.operations.delete(ref);
    setOutputSources(previous => {
      const retained = new Map([...previous].filter(([ref]) => operations.some(operation => operation.operation_ref === ref)));
      return retained.size === previous.size ? previous : retained;
    });
  }, [reading, historyEnd, follow, start, end, session.operations]);
  useLayoutEffect(() => {
    const node = scrollRef.current;
    if (!node) return;
    if (!followCurrent && reading.scrollTop !== null) node.scrollTop = reading.scrollTop;
    return () => { reading.scrollTop = node.scrollTop; };
  }, [reading, followCurrent]);
  useEffect(() => {
    const releasePointer = (event: PointerEvent) => {
      if (readingIntent.current?.pointerId === event.pointerId) { clearReadingIntent(); onOutput(); }
    };
    const blur = () => { clearReadingIntent(); touchY.current = null; };
    document.addEventListener("pointerup", releasePointer, true);
    document.addEventListener("pointercancel", releasePointer, true);
    window.addEventListener("blur", blur);
    return () => {
      cancelAutoScroll(); clearReadingIntent();
      document.removeEventListener("pointerup", releasePointer, true);
      document.removeEventListener("pointercancel", releasePointer, true);
      window.removeEventListener("blur", blur);
    };
  }, [cancelAutoScroll, clearReadingIntent, onOutput]);
  useEffect(onOutput, [onOutput, operations.length, follow]);
  return <section className="research-conversation root-session-conversation" aria-label={`${session.title} 会话`} data-session-ref={session.session_ref}>
    <header className="root-session-heading">
      <div className="root-session-heading-main">
        <b>{session.title}</b>
        <small>{scope}{session.kind === "acquisition" ? " · 共享全文获取" : ""}</small>
        {operations.length ? <div className="root-session-live-time" ref={setClockHost} /> : null}
      </div>
      <span data-executing={!stale && session.is_executing}>{!stale && session.is_executing ? <i className="root-running-spinner" aria-hidden="true" /> : null}{stale ? `状态待确认 · 上次${rootSessionStatus(session, language)}` : rootSessionStatus(session, language)}</span>
    </header>
    {overviewTarget ? <RootTargetMetricsCard target={overviewTarget} /> : null}
    {children.length ? <section className="root-delegated-children" aria-label="委派子智能体">
      <h4>委派子智能体 <small>{children.length}</small></h4>
      <PageWindow items={children} label="子智能体分页" wrap={rows => <ul>{rows}</ul>} render={child => <li key={child.session_ref} data-child-session-ref={child.session_ref} data-child-status={stale ? "unknown" : child.status}>
        <div><b>{child.label || "子智能体"}</b></div>
        <span>{stale ? `待核实 · 上次${childStatusLabels[child.status]}` : childStatusLabels[child.status]}</span>
      </li>} />
    </section> : null}
    <div className="root-session-scroll" ref={scrollRef} role="log" tabIndex={0} aria-live="off" aria-label={`${session.title} 连续工作记录`}
      onWheel={event => {
        if (!event.defaultPrevented && event.deltaY < 0) readIntent(event.currentTarget);
        else clearReadingIntent();
      }}
      onKeyDown={event => {
        if (event.defaultPrevented || event.target instanceof HTMLElement && event.target.closest("input, textarea, select, [contenteditable=true]")) return;
        if (["ArrowUp", "PageUp", "Home"].includes(event.key) || event.key === " " && event.shiftKey) readIntent(event.currentTarget);
        else clearReadingIntent();
      }}
      onPointerDown={event => {
        const node = event.currentTarget;
        const bounds = node.getBoundingClientRect();
        if (event.button === 0 && event.clientX >= bounds.left + node.clientLeft + node.clientWidth) readIntent(node, event.pointerId);
        else clearReadingIntent();
      }}
      onTouchStart={event => { touchY.current = event.touches[0]?.clientY ?? null; }}
      onTouchMove={event => {
        const nextY = event.touches[0]?.clientY;
        if (nextY !== undefined && touchY.current !== null && nextY > touchY.current) readIntent(event.currentTarget);
        touchY.current = nextY ?? null;
      }}
      onTouchEnd={() => { touchY.current = null; }}
      onTouchCancel={() => { touchY.current = null; clearReadingIntent(); }}
      onScroll={event => {
      const node = event.currentTarget;
      reading.scrollTop = node.scrollTop;
      if (follow && readingIntent.current && node.scrollTop < readingIntent.current.top && node.scrollHeight - node.clientHeight - node.scrollTop > 48) pauseReading();
    }}>
      {start > 0 ? <button className="root-load-earlier" onClick={() => pauseReading(start)}>读取更早工作 · 还有 {start} 次</button> : null}
      {operations.slice(start, end).map((operation, index) => <RootOperationOutput key={operation.operation_ref} questRef={questRef} sessionRef={session.session_ref}
        repeatedSource={outputSources.has(operation.operation_ref) && operations.slice(0, start + index).some(earlier => outputSources.get(earlier.operation_ref) === outputSources.get(operation.operation_ref))}
        onOutputSource={recordOutputSource}
        operation={operation} sessionState={stale ? "unknown" : session.status} ordinal={start + index + 1} active={active} followLive={follow} resumeSeq={resumeSeq} onOutput={onOutput} readingCache={reading.operations} onReadHistory={() => pauseReading()}
        detailsHost={detailsHost} clockHost={index === end - start - 1 ? clockHost : null}
        onShowHistory={() => { reading.detailsOpen = true; setDetailsOpen(true); pauseReading(); }} />)}
      {end < operations.length ? <button className="root-load-earlier" onClick={() => setHistoryEnd(Math.min(operations.length, end + 4))}>读取后续工作 · 还有 {operations.length - end} 次</button> : null}
      {!operations.length ? <p className="research-output-empty">会话已建立，等待第一条公开工作记录。</p> : null}
    </div>
    {operations.length ? <details className="root-session-details" open={detailsOpen} onToggle={event => {
      reading.detailsOpen = event.currentTarget.open; setDetailsOpen(reading.detailsOpen); if (reading.detailsOpen) pauseReading();
    }}>
      <summary>执行详情与历史分页</summary><div ref={setDetailsHost} />
    </details> : null}
    <footer className="research-output-footer"><span>{follow ? "" : "正在回看"}</span><button type="button" aria-pressed={follow} onClick={() => { clearReadingIntent(); reading.follow = true; setFollow(true); setHistoryEnd(null); onOutput(); }}>{follow ? "跟随最新输出 ✓" : "回到最新输出 ↓"}</button></footer>
  </section>;
}

function RootOperationOutput({ questRef, sessionRef, operation, sessionState, ordinal, active, followLive = true, resumeSeq = 0, onOutput, readingCache, onReadHistory, detailsHost, clockHost, onShowHistory, repeatedSource, onOutputSource }: { questRef: string; sessionRef: string; operation: RootOperation; sessionState?: RootSession["status"] | "unknown"; ordinal: number; active: boolean; followLive?: boolean; resumeSeq?: number; onOutput: () => void; readingCache: Map<string, OperationReadingState>; onReadHistory?: () => void; detailsHost: HTMLDivElement | null; clockHost: HTMLDivElement | null; onShowHistory: () => void; repeatedSource: boolean; onOutputSource: (ref: string, identity: string | null) => void }) {
  const [reading] = useState(() => {
    const state = readingCache.get(operation.operation_ref) ?? { page: null, chunks: [], browseOffset: null, tailOffset: 0, clock: null, visibleCount: 80 };
    readingCache.set(operation.operation_ref, state);
    return state;
  });
  const [page, setPage] = useState<RootOutput | null>(reading.page);
  const [chunks, setChunks] = useState<{ offset: number; text: string }[]>(reading.chunks);
  const [error, setError] = useState<string | null>(null);
  const [clock, setClock] = useState<ExecutionClockSample | null>(reading.clock);
  const [retry, setRetry] = useState(0);
  const [browseOffset, setBrowseOffset] = useState<number | null>(reading.browseOffset);
  const [visibleCount, setVisibleCount] = useState(reading.visibleCount);
  const last = useRef<RootOutput | null>(reading.page);
  const tailOffset = useRef(reading.tailOffset);
  const chunksRef = useRef<{ offset: number; text: string }[]>(reading.chunks);
  const retryRequested = useRef(false);
  const appliedResumeSeq = useRef(resumeSeq);
  useEffect(() => {
    if (resumeSeq === appliedResumeSeq.current) return;
    appliedResumeSeq.current = resumeSeq;
    setVisibleCount(80);
    if (browseOffset !== null) {
      chunksRef.current = [];
      last.current = null;
      setChunks([]);
      setPage(null);
      setBrowseOffset(null);
      reading.page = null;
      reading.chunks = [];
      reading.browseOffset = null;
    }
    setRetry(value => value + 1);
  }, [resumeSeq, browseOffset, reading]);
  useEffect(() => {
    onOutputSource(operation.operation_ref, signedOutputIdentity(page));
  }, [onOutputSource, operation.operation_ref, page?.transport_invocation_hash, page?.phase]);
  useEffect(() => {
    reading.page = page; reading.chunks = chunks; reading.browseOffset = browseOffset;
    reading.tailOffset = tailOffset.current; reading.clock = clock; reading.visibleCount = visibleCount;
  }, [reading, page, chunks, browseOffset, clock, visibleCount]);
  const browse = (offset: number | null) => {
    if (browseOffset === null) tailOffset.current = last.current?.offset ?? 0;
    if (offset === null || offset !== last.current?.next_offset) { chunksRef.current = []; setChunks([]); }
    last.current = null; setPage(null);
    setBrowseOffset(offset); setRetry(value => value + 1);
    reading.page = null; reading.chunks = chunksRef.current; reading.browseOffset = offset; reading.tailOffset = tailOffset.current;
    if (offset !== null) onReadHistory?.();
  };
  useEffect(() => {
    if (!active) return;
    const frozenRetry = !followLive && last.current && browseOffset === null && retryRequested.current;
    if (!followLive && last.current && browseOffset === null && !frozenRetry) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let failures = 0;
    let unchangedReads = 0;
    const readAt = async (offset: number) => {
      for (let adjustment = 0; ; adjustment += 1) {
        try { return await fetchRootOutput(questRef, sessionRef, operation.operation_ref, offset + adjustment, controller.signal); }
        catch (caught) {
          if (!(caught instanceof RootSessionError) || caught.code !== "root_session_output_cursor_invalid" || offset === 0 || adjustment >= 3) throw caught;
        }
      }
    };
    const load = async () => {
      try {
        if (frozenRetry) {
          // Check recovery without replacing the reader's retained page.
          await readAt(0);
          if (controller.signal.aborted) return;
          retryRequested.current = false; setError(null);
          return;
        }
        const previous = last.current;
        const after = browseOffset ?? previous?.next_offset ?? tailOffset.current;
        let next = await readAt(after);
        if (!previous && browseOffset === null && after === 0 && next.source_bytes > 512 * 1024) {
          next = await readAt(next.source_bytes - 256 * 1024);
        }
        if (controller.signal.aborted) return;
        if (previous && previous.stream_ref !== next.stream_ref && after !== 0) {
          last.current = null;
          tailOffset.current = 0;
          timer = window.setTimeout(load, 0);
          return;
        }
        const sameStream = !previous || previous.stream_ref === next.stream_ref;
        if (reading.page && reading.page.stream_ref !== next.stream_ref) { reading.visibleCount = 80; setVisibleCount(80); }
        const collected = [...(sameStream ? chunksRef.current.filter(chunk => chunk.offset < next.offset) : []), ...(next.text ? [{ offset: next.offset, text: next.text }] : [])];
        // Bound browser memory per call while retaining adjacent UTF-8 pages.
        let bytes = collected.reduce((sum, chunk) => sum + new TextEncoder().encode(chunk.text).length, 0);
        while (bytes > 512 * 1024 && collected.length > 1) bytes -= new TextEncoder().encode(collected.shift()!.text).length;
        chunksRef.current = collected; last.current = next;
        setChunks(collected); setPage(next); setError(null); failures = 0; retryRequested.current = false;
        if (next.source_updated_at && Number.isFinite(next.observed_at)) setClock(previousClock => previousClock?.sourceUpdatedAt === next.source_updated_at ? previousClock : { sourceUpdatedAt: next.source_updated_at!, observedAt: next.observed_at, receivedAt: performance.now() });
        unchangedReads = next.text ? 0 : unchangedReads + 1;
        if (browseOffset === null && (next.has_more || followLive && next.status !== "terminal")) timer = window.setTimeout(load, next.has_more ? 30 : Math.min(8_000, 1_000 * 2 ** Math.min(unchangedReads, 3)));
      } catch (caught) {
        if (controller.signal.aborted) return;
        retryRequested.current = false;
        if (frozenRetry) { setError(caught instanceof Error ? caught.message : "root_output_unavailable"); return; }
        if (caught instanceof RootSessionError && ["root_session_output_cursor_stale", "root_session_output_cursor_invalid"].includes(caught.code)) {
          last.current = null; tailOffset.current = 0;
          if (browseOffset !== null && browseOffset !== 0) { setBrowseOffset(0); return; }
          timer = window.setTimeout(load, 100);
          return;
        }
        failures += 1; setError(caught instanceof Error ? caught.message : "root_output_unavailable");
        timer = window.setTimeout(load, Math.min(10_000, 1_000 * 2 ** failures));
      }
    };
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [questRef, sessionRef, operation.operation_ref, operation.status, active, followLive, retry, browseOffset]);
  useEffect(onOutput, [page?.next_offset, page?.stream_ref, onOutput]);
  return <article className="root-operation" data-operation-ref={operation.operation_ref}>
    {repeatedSource ? <div className="root-worker-notice" role="note">
      <div><b>恢复时读回的原调用记录</b><span>这是已有调用的记录，并非新发起的调用。</span></div>
    </div> : null}
    {operation.reason === "provider_terminal_proof_missing" ? <div className="root-session-warning" role="status">
      {operation.terminal_proof_diagnostic?.provider_operation_ref === operation.operation_ref
        && operation.terminal_proof_diagnostic.reasons.includes("provider_local_tree_closed_after_host_reboot")
        ? "主机重启证据已确认本机进程树结束；原操作结果仍未知，系统不会重复投递。请沿原操作继续对账。"
        : "尚不能确认旧执行已结束，系统不会据此启动后续执行。原操作仍保留并等待对账。"}
      <details><summary>终态证据详情</summary><code>{operation.operation_ref}</code>
        {operation.terminal_proof_diagnostic?.provider_operation_ref === operation.operation_ref
          ? operation.terminal_proof_diagnostic.reasons.map(reason => <p key={reason}><code>{reason}</code></p>) : <p>缺少可信的进程树终态证明。</p>}
      </details>
    </div> : null}
    {operation.heartbeat ? <div className="root-heartbeat-strip" role="status" data-testid="research-provider-heartbeat" data-stale={operation.heartbeat.stale ? "true" : "false"}>
      <span>{operation.heartbeat.stale
        ? "运行心跳滞后，正在核对原操作"
        : operation.status === "waiting" ? "等待恢复对账"
        : operation.heartbeat.phase === "ready" ? "已就绪，等待模型响应" : "实时输出中"}</span>
      <span>最近更新 {Math.max(0, Math.round(operation.heartbeat.age_seconds))} 秒前</span>
      {typeof operation.heartbeat.stdout_bytes === "number" ? <span>· {operation.heartbeat.stdout_bytes} B</span> : null}
    </div> : null}
    {clockHost ? createPortal(page ? <ExecutionElapsed sample={clock} ended={page.status === "terminal"}
      state={error ? "unknown" : sessionState && sessionState !== "executing" ? sessionState : page.status === "waiting" ? "waiting" : "executing"}
      startedAt={operation.created_at} endedAt={operation.updated_at} />
      : <RootOutputTimestamp sourceUpdatedAt={null} />, clockHost) : null}
    {error ? <div className="root-session-warning" role="status">{page ? "记录暂时无法更新，已保留上次内容。" : "部分记录暂时无法读取，后续内容仍可继续查看。"}<button onClick={() => { retryRequested.current = true; setRetry(value => value + 1); }}>重试</button><details><summary>读取详情</summary><code>{error}</code></details></div> : null}
    {page ? <>{(chunks[0]?.offset ?? 0) > 0 && browseOffset === null ? <button type="button" className="root-load-earlier root-output-older" onClick={onShowHistory}>前文已收起 · 查看更早内容</button> : null}
      <StageReadableOutput rawText={page.text} chunks={chunks} streamKey={page.stream_ref} rootNativeSessionRef={page.native_session_ref} isTerminal={page.status === "terminal"} publicOnly
        visibleCount={visibleCount} onVisibleCountChange={count => { reading.visibleCount = count; setVisibleCount(count); }} onPauseFollow={onReadHistory} />
      {page.has_more && browseOffset === null ? <small className="root-operation-clock">正在读取后续记录…</small> : null}
      </> : !error ? <p className="root-output-loading" role="status">正在读取公开工作记录…</p> : null}
    {detailsHost ? createPortal(<section className="root-operation-details" data-operation-details-ref={operation.operation_ref}>
      <div className="root-operation-time"><span>执行 {ordinal}{operation.label ? ` · ${operation.label}` : ""}</span><RootOutputTimestamp sourceUpdatedAt={page?.source_updated_at} /></div>
      {page ? <>{(chunks[0]?.offset ?? 0) > 0 && browseOffset === null ? <p className="root-output-truncated">较早记录可分页回看。</p> : null}
      <nav className="root-output-pages" aria-label={`执行 ${ordinal} 历史分页`}>
        <button disabled={page.offset === 0} onClick={() => browse(0)}>最早记录</button>
        <button disabled={page.offset === 0} onClick={() => browse(Math.max(0, page.offset - 65536))}>上一页</button>
        <button disabled={!page.has_more} onClick={() => browse(page.next_offset)}>下一页</button>
        {browseOffset !== null ? <button onClick={() => browse(null)}>返回最新记录</button> : null}
      </nav></> : null}
    </section>, detailsHost) : null}
  </article>;
}
