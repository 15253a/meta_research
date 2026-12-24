import { useEffect, useRef, useState } from "react";
import {
  decideQuestCompletion,
  fetchCurrentQuestCompletion,
  ProductError,
  resolveAuthoritativeBlockWithRefresh,
  startQuestCompletion,
  type BundleSummaryView,
  type QuestCompletionView,
} from "./api";
import { ResearchIcon, SpectrumStages, spectrumStage } from "./Spectrum";
import { fetchRootSessions, type RootSessions } from "./rootSessionsApi";
import { canObserveActiveTarget, observedActiveTarget, TARGET_OBSERVATION_INTERVAL_MS } from "./activeTargetStatus";
import {
  describeHealthCheckZh,
  findHardBlockAlerts,
  formatBlockActionLabelZh,
  formatSubmissionRevisionBanner,
  type AuthoritativeBlock,
  type HealthAlert,
  type HealthCheckItem,
  type SubmissionRevisionInfo,
} from "./runtimeAlerts";
import "./status-home.css";
import { ResearchMotionControl } from "./ResearchMotion";
import { MetaTrace } from "./MetaTrace";
import { HostResources } from "./HostResources";

type Health = { status: string; checks: HealthCheckItem[] };
export type RuntimeStatus = {
  schema_ref: "meta-research/runtime-status/v1";
  revision: number;
  revision_domain?: string;
  observed_at: string;
  updated_at: string;
  state: string;
  phase?: string | null;
  current_task: {
    kind: string;
    title: string;
    run_ref: string | null;
    target_ref: string | null;
    status: string;
    started_at?: string | null;
  } | null;
  waiting_reason: string | null;
  pending_requests: number;
  foreground: { quest_ref: string; stage: string; question_ref: string; cycle_ref: string; status?: string } | null;
  bundle_summary?: BundleSummaryView | null;
  autonomous_deepfetch?: {
    request_ref: string;
    context_ref: string;
    quest_ref: string;
    status: string;
    run_ref: string | null;
    acquisition_status: string | null;
    started_at: string | null;
    updated_at: string | null;
  } | null;
  pending_quest_completion?: {
    quest_ref: string;
    source_outcome_ref: string;
    candidate_completion_ref: string;
    context_ref: string | null;
    decision: string | null;
  } | null;
  submission_revision?: SubmissionRevisionInfo | null;
  health_alerts?: HealthAlert[];
  authoritative_blocks?: AuthoritativeBlock[];
  health: Health;
};

// Shared across StrictMode remounts. A discarded view does not start a duplicate GET.
let pendingStatus: Promise<RuntimeStatus> | null = null;
export function readStatus(): Promise<RuntimeStatus> {
  if (pendingStatus) return pendingStatus;
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), 4_000);
  const request = (async () => {
    const response = await fetch("/api/v1/status", {
      credentials: "same-origin", headers: { Accept: "application/json" }, signal: controller.signal,
    });
    if (!response.ok) throw new Error(`status_unavailable:${response.status}`);
    const value = await response.json() as RuntimeStatus;
    if (value.schema_ref !== "meta-research/runtime-status/v1" || !Number.isInteger(value.revision)
      || !value.observed_at || !value.updated_at || !value.health?.checks) throw new Error("status_response_invalid");
    return value;
  })().finally(() => {
    window.clearTimeout(deadline);
    if (pendingStatus === request) pendingStatus = null;
  });
  pendingStatus = request;
  return request;
}

const states: Record<string, string> = {
  running: "运行中",
  advancing: "推进中",
  awaiting_bundle_synthesis: "等 Bundle 汇总",
  awaiting_reasoning: "待研究判断",
  awaiting_quest_completion: "待确认结题",
  waiting: "等待继续条件",
  paused: "已暂停",
  completed: "已完成",
  pending: "等待接续",
  idle: "尚未开始",
  failed: "执行异常",
};
const stages: Record<string, string> = { idea: "研究思路", plan: "研究计划", bundle: "执行与证据", reasoning: "研究判断" };

// Keep one bounded index request across StrictMode remounts and manual refreshes.
type HomeRootObservation = {
  scope: string; startedAt: number; data: RootSessions | null;
  pending: Promise<RootSessions> | null; controller: AbortController;
};
let homeRoots: HomeRootObservation | null = null;
async function readHomeRoots(questRef: string, scope: string): Promise<RootSessions | null> {
  if (homeRoots?.scope !== scope) {
    homeRoots?.controller.abort();
    homeRoots = { scope, startedAt: -Infinity, data: null, pending: null, controller: new AbortController() };
  }
  const observation = homeRoots;
  if (observation.pending) return observation.pending;
  if (Date.now() - observation.startedAt < TARGET_OBSERVATION_INTERVAL_MS) return observation.data;
  observation.startedAt = Date.now();
  const promise = fetchRootSessions(questRef, observation.controller.signal).then(data => {
    observation.data = data;
    return data;
  }).catch(error => {
    observation.data = null;
    throw error;
  }).finally(() => { observation.pending = null; });
  observation.pending = promise;
  return promise;
}

function timeLabel(value: string): string {
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? value : time.toLocaleString("zh-CN", { hour12: false });
}

function formatElapsedMinutes(startedAt: string | null | undefined, observedAt: string | null | undefined): string | null {
  if (!startedAt || !observedAt) return null;
  const startMs = Date.parse(startedAt);
  const obsMs = Date.parse(observedAt);
  if (!Number.isFinite(startMs) || !Number.isFinite(obsMs)) return null;
  const totalSeconds = Math.max(0, Math.floor((obsMs - startMs) / 1_000));
  if (totalSeconds < 60) return `${totalSeconds} 秒`;
  const minutes = Math.floor(totalSeconds / 60);
  if (minutes < 60) return `${minutes} 分`;
  const hours = Math.floor(minutes / 60);
  return `${hours} 小时 ${minutes % 60} 分`;
}

function formatBundleDistribution(summary: BundleSummaryView): string {
  const { counts } = summary;
  const parts: string[] = [];
  if (counts.committed > 0) parts.push(`已交付 ${counts.committed}`);
  if (counts.semantic_barrier > 0) parts.push(`科学障碍 ${counts.semantic_barrier}`);
  if (counts.technical_blocker > 0) parts.push(`执行遇阻 ${counts.technical_blocker}`);
  if (counts.cancelled > 0) parts.push(`已取消 ${counts.cancelled}`);
  if (counts.running > 0) parts.push(`运行中 ${counts.running}`);
  if (counts.pending > 0) parts.push(`待启动 ${counts.pending}`);
  return parts.length ? `共 ${summary.total} 项 · ${parts.join(" / ")}` : `共 ${summary.total} 项`;
}

export function completionCardCopy(view: QuestCompletionView): {
  title: string;
  completionCriteria: string | null;
  background: string | null;
} {
  const goalObj = typeof view.goal_revision.goal === "object" && view.goal_revision.goal !== null
    ? view.goal_revision.goal
    : null;
  const candidateTitle = typeof view.candidate_completion.title === "string" && view.candidate_completion.title.trim()
    ? view.candidate_completion.title
    : null;
  const goalTitle = typeof view.goal_revision.goal === "string" && view.goal_revision.goal.trim()
    ? view.goal_revision.goal
    : (typeof goalObj?.goal === "string" && goalObj.goal.trim() ? goalObj.goal : null);
  const completionCriteria = typeof view.goal_revision.completion_criteria === "string" && view.goal_revision.completion_criteria.trim()
    ? view.goal_revision.completion_criteria
    : (typeof goalObj?.completion_criteria === "string" && goalObj.completion_criteria.trim() ? goalObj.completion_criteria : null);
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
  return {
    title: candidateTitle ?? goalTitle ?? "研究成果已整理完成，请核对后决定是否结束项目",
    completionCriteria,
    background,
  };
}

export function StatusHome() {
  const [rawStatus, setStatus] = useState<RuntimeStatus | null>(null);
  const [rootObservation, setRootObservation] = useState<{ scope: string; data: RootSessions } | null>(null);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(true);
  const refresh = useRef<() => void>(() => undefined);
  const refreshRoots = useRef<() => void>(() => undefined);
  const refreshCompletion = useRef<() => void>(() => undefined);
  const [completionView, setCompletionView] = useState<QuestCompletionView | null>(null);
  const [completionBusy, setCompletionBusy] = useState<"confirmed" | "rejected" | null>(null);
  const [completionError, setCompletionError] = useState<string | null>(null);
  const completionStartedRef = useRef<string | null>(null);
  useEffect(() => {
    let stopped = false;
    let running = false;
    let failures = 0;
    let timer: number | undefined;
    const reload = async () => {
      if (stopped || running) return;
      running = true;
      window.clearTimeout(timer);
      setLoading(true);
      try {
        const next = await readStatus();
        if (stopped) return;
        setStatus(current => current && current.revision_domain === next.revision_domain
          && current.revision > next.revision ? current : next);
        setError(false);
        failures = 0;
        refreshCompletion.current();
      } catch {
        if (!stopped) { setError(true); failures += 1; }
      } finally {
        running = false;
        if (!stopped) {
          setLoading(false);
          // Schedule from completion; slow or failed requests never accumulate.
          timer = window.setTimeout(() => void reload(), failures ? Math.min(5_000 * 2 ** (failures - 1), 30_000) : 5_000);
        }
      }
    };
    refresh.current = () => void reload();
    const onVisible = () => { if (!document.hidden) void reload(); };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    void reload();
    return () => {
      stopped = true; window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
    };
  }, []);
  const rootScope = !error && canObserveActiveTarget(rawStatus) ? JSON.stringify([
    rawStatus!.foreground!.quest_ref, rawStatus!.foreground!.cycle_ref, rawStatus!.foreground!.question_ref, rawStatus!.revision_domain,
  ]) : "";
  useEffect(() => {
    setRootObservation(null);
    if (!rootScope) { refreshRoots.current = () => undefined; return; }
    const [questRef] = JSON.parse(rootScope) as string[];
    let stopped = false;
    let reading = false;
    let timer: number | undefined;
    const load = async () => {
      clearTimeout(timer);
      if (stopped || reading || document.visibilityState === "hidden") return;
      reading = true;
      try {
        const data = await readHomeRoots(questRef, rootScope);
        if (!stopped && data) setRootObservation({ scope: rootScope, data });
      } catch {
        if (!stopped) setRootObservation(null);
      } finally {
        reading = false;
        if (!stopped && !document.hidden) {
          timer = window.setTimeout(load, Math.max(1_000, TARGET_OBSERVATION_INTERVAL_MS - (Date.now() - (homeRoots?.scope === rootScope ? homeRoots.startedAt : -Infinity))));
        }
      }
    };
    refreshRoots.current = () => void load();
    const onVisible = () => { if (document.visibilityState !== "hidden") void load(); else clearTimeout(timer); };
    document.addEventListener("visibilitychange", onVisible);
    void load();
    return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [rootScope]);
  const targetObservation = observedActiveTarget(rawStatus, rootObservation?.scope === rootScope ? rootObservation.data : null);
  const status = targetObservation?.status ?? rawStatus;
  const executing = !error && status?.state === "running"
    && Boolean(status.current_task && ["active", "executing", "running"].includes(status.current_task.status));
  const pendingCompletion = status?.pending_quest_completion ?? null;
  const pendingCandidateRef = pendingCompletion?.candidate_completion_ref ?? null;
  const pendingOutcomeRef = pendingCompletion?.source_outcome_ref ?? null;
  const pendingDecision = pendingCompletion?.decision ?? null;
  useEffect(() => {
    if (!pendingCandidateRef || !pendingOutcomeRef || pendingDecision === "rejected") {
      refreshCompletion.current = () => undefined;
      setCompletionView(null);
      setCompletionError(null);
      return;
    }
    let stopped = false;
    let loadingCompletion = false;
    const controller = new AbortController();
    const loadCompletion = async () => {
      if (stopped || loadingCompletion) return;
      loadingCompletion = true;
      try {
        const existing = await fetchCurrentQuestCompletion(controller.signal);
        if (stopped) return;
        if (existing && existing.candidate_completion_ref === pendingCandidateRef) {
          setCompletionView(existing);
          setCompletionError(null);
          return;
        }
        if (completionStartedRef.current !== pendingCandidateRef) {
          completionStartedRef.current = pendingCandidateRef;
          const started = await startQuestCompletion({
            source_outcome_ref: pendingOutcomeRef,
            candidate_completion_ref: pendingCandidateRef,
          });
          if (!stopped) {
            setCompletionView(started);
            setCompletionError(null);
          }
        }
      } catch (caught) {
        if (!stopped && !controller.signal.aborted) {
          setCompletionError(caught instanceof ProductError ? caught.code : "quest_completion_unavailable");
        }
      } finally {
        loadingCompletion = false;
      }
    };
    refreshCompletion.current = () => {
      void loadCompletion();
    };
    void loadCompletion();
    return () => {
      stopped = true;
      refreshCompletion.current = () => undefined;
      controller.abort();
    };
  }, [pendingCandidateRef, pendingOutcomeRef, pendingDecision]);
  const handleDeliveryDecision = async (
    decision: "confirmed" | "rejected",
    acknowledgePendingGuidance = false,
  ) => {
    const preview = completionView?.human_confirmation.preview;
    if (!completionView || !preview || preview.status !== "current") return;
    setCompletionBusy(decision);
    setCompletionError(null);
    try {
      const updated = await decideQuestCompletion(completionView.context_ref, {
        preview_ref: preview.ref,
        preview_hash: preview.hash,
        decision,
        ...(acknowledgePendingGuidance ? { acknowledge_pending_guidance: true } : {}),
      });
      setCompletionView(updated);
      refresh.current();
    } catch (caught) {
      setCompletionError(caught instanceof ProductError ? caught.code : "quest_completion_decision_unavailable");
    } finally {
      setCompletionBusy(null);
    }
  };
  const unhealthy = status?.health.checks.filter(check => check.status !== "ready") ?? [];
  const unhealthyAlerts = status?.health_alerts?.length
    ? status.health_alerts
    : unhealthy.map(check => describeHealthCheckZh(check));
  const authBlocks = status?.authoritative_blocks ?? [];
  const primaryAuthBlock = authBlocks[0] ?? null;
  const checkAlert = findHardBlockAlerts(status?.health.checks, status?.foreground, status?.health_alerts)[0] ?? null;
  const revisionBanner = formatSubmissionRevisionBanner(status?.submission_revision);
  const [unlockBusyKey, setUnlockBusyKey] = useState<string | null>(null);
  const [unlockError, setUnlockError] = useState<string | null>(null);
  const handleUnlockAction = async (block: AuthoritativeBlock, action: string) => {
    const busyKey = `${block.block_id}:${action}`;
    setUnlockBusyKey(busyKey);
    setUnlockError(null);
    try {
      await resolveAuthoritativeBlockWithRefresh(block, action, async () => {
        refresh.current();
        refreshRoots.current();
      });
    } catch (err) {
      setUnlockError(err instanceof Error ? err.message : "操作未能完成，请重试。");
    } finally {
      setUnlockBusyKey(null);
    }
  };
  return <div className="status-home">
    <header className="status-home-header">
      <a href="/" aria-label="Meta Research 首页"><span className="lumen-logo" aria-hidden="true"><MetaTrace variant="signature" /></span><span><b>Meta Research</b><small>LUMEN WORKSPACE</small></span></a>
      <nav aria-label="工作台导航"><a className="is-active" href="/" aria-current="page">工作台</a><a href="/?workspace=1">研究现场</a><a href="/?workspace=1&companion=1">研究助手 <MetaTrace variant="entry" /></a></nav>
      <ResearchMotionControl />
      <HostResources />
    </header>
    <main id="main-content">
      <div className="status-home-intro"><div><p className="home-eyebrow">从一个问题，到新的发现</p><h2>研究工作台<span> / Workspace</span></h2></div><p className="home-intro-note">思路、验证、证据与判断。<br />在同一条研究脉络里，继续探索。</p></div>
      <section className="status-home-current" aria-labelledby="current-task-title" data-testid="runtime-status">
        <SpectrumStages current={spectrumStage(status?.foreground?.stage)} stale={error}
          running={executing} />
        <div className="home-task-panel">
        <div className="home-task-copy">
        <div className="status-home-topline">
          <p className="status-home-caption">{status?.current_task?.kind === "target" ? "当前工作任务" : "当前任务"}</p>
          <span className="status-state" data-state={error ? "stale" : status?.state ?? "pending"}>
            <i />{error ? "刷新失败" : status ? states[status.state] ?? "状态待确认" : "读取状态…"}
          </span>
        </div>
        <h1 id="current-task-title">{status?.current_task?.title ?? (status ? "还没有运行中的研究任务" : error ? "暂时无法读取运行状态" : "正在读取当前任务")}</h1>
        {executing && status?.current_task?.started_at ? (() => {
          const elapsed = formatElapsedMinutes(status.current_task.started_at, status.observed_at);
          return elapsed ? <p className="status-home-elapsed" data-testid="current-task-elapsed">已运行 {elapsed}</p> : null;
        })() : null}
        {authBlocks.length > 0 ? (
          <div className="status-home-error" role="alert" data-testid="status-home-authoritative-blocks">
            {authBlocks.map(block => (
              <div key={`${block.block_id}:${block.generation}`}>
                <b>{block.summary_zh}</b>
                <p>{block.action_hint_zh}</p>
                <div className="status-home-actions">
                  {block.allowed_actions.map(action => (
                    <button
                      key={action}
                      type="button"
                      disabled={unlockBusyKey === `${block.block_id}:${action}`}
                      onClick={() => void handleUnlockAction(block, action)}
                    >
                      {unlockBusyKey === `${block.block_id}:${action}` ? "处理中…" : formatBlockActionLabelZh(action)}
                    </button>
                  ))}
                </div>
              </div>
            ))}
            {unlockError ? <p className="error">{unlockError}</p> : null}
          </div>
        ) : checkAlert ? (
          <div className="status-home-error" role="alert" data-testid="status-home-hard-block">
            <b>{checkAlert.component_label}受阻：{checkAlert.reason_zh}</b>
            <p>{checkAlert.action_zh}</p>
          </div>
        ) : null}
        {authBlocks.length === 0 && !checkAlert && revisionBanner ? (
          <p className="status-home-autonomous-deepfetch" role="status" data-severity={revisionBanner.severity} data-testid="status-home-submission-revision">
            {revisionBanner.text}
          </p>
        ) : null}
        {status?.autonomous_deepfetch ? (
          <p className="status-home-autonomous-deepfetch" role="status">
            {status.autonomous_deepfetch.acquisition_status === "waiting_user"
              ? "新子问题全文下载等待登录"
              : "正在为新子问题做文献检索 / 下载全文"}
            （已运行{" "}
            {Math.max(
              0,
              Math.floor(
                (Date.parse(status.observed_at) -
                  Date.parse(status.autonomous_deepfetch.started_at ?? status.observed_at)) /
                  60_000,
              ),
            )}{" "}
            分）
          </p>
        ) : null}
        {error ? <p className="status-home-error" role="status">暂时无法更新状态，将自动重试。{status ? "下面保留上次成功读取的状态，不代表此刻的最新进度。" : "尚未取得有效状态。"}</p> : null}
        <div className="status-home-primary">
          <a className="status-home-primary-link" href={status?.state === "idle" ? "/?panel=create-quest" : "/?workspace=1"}>{status?.state === "idle" ? "开始研究" : "当前任务与工作日志"} <MetaTrace variant="entry" working={executing} /></a>
          {status && status.pending_requests > 0 ? <a className="status-home-response" href="/?panel=human-requests">需要你回应 · {status.pending_requests} 项 <MetaTrace variant="entry" /></a> : null}
        </div>
        </div>
        <div className="home-task-details">
        <div className="home-detail-title"><span>运行摘要{status?.foreground ? ` / ${stages[status.foreground.stage] ?? status.foreground.stage}` : ""}</span><button type="button" disabled={loading} onClick={() => { refresh.current(); refreshRoots.current(); }}>{loading ? "刷新中…" : "刷新状态"}</button></div>
        <dl className="status-home-facts">
          <div><dt>任务状态{error && status ? " · 上次记录" : ""}</dt><dd>{status ? states[status.state] ?? status.state : "待确认"}</dd></div>
          {status?.bundle_summary && status.bundle_summary.total > 0 ? (
            <div data-testid="status-home-bundle-distribution">
              <dt>工作项分布</dt>
              <dd>{formatBundleDistribution(status.bundle_summary)}</dd>
            </div>
          ) : null}
          {status?.bundle_summary?.escalation ? (
            <div data-testid="status-home-bundle-escalation" data-tone="neutral">
              <dt>协调说明</dt>
              <dd>{status.bundle_summary.escalation.reason || status.bundle_summary.escalation.details}</dd>
            </div>
          ) : null}
          <div><dt>等待原因</dt><dd>{primaryAuthBlock ? primaryAuthBlock.summary_zh : checkAlert ? checkAlert.reason_zh : status ? status.waiting_reason ?? "未记录等待原因" : "待确认"}</dd></div>
          {targetObservation ? <div><dt>执行观测时间</dt><dd><time dateTime={targetObservation.observedAt}>{timeLabel(targetObservation.observedAt)}</time></dd></div> : null}
          <div><dt>数据更新时间</dt><dd><time dateTime={status?.updated_at}>{status ? timeLabel(status.updated_at) : "—"}</time></dd></div>
        </dl>
        </div>
        </div>
      </section>
      {pendingCompletion && !completionView && completionError ? (
        <section className="status-home-delivery-card" data-testid="delivery-confirmation-error" role="alert">
          <div className="home-task-panel">
            <div className="home-task-copy">
              <p className="status-home-caption">研究交付物与结题确认</p>
              <p className="error">交付确认视图加载失败（{completionError}）。</p>
            </div>
            <div className="status-home-actions">
              <button
                type="button"
                onClick={() => {
                  completionStartedRef.current = null;
                  setCompletionError(null);
                  refreshCompletion.current();
                }}
              >
                重试准备
              </button>
            </div>
          </div>
        </section>
      ) : null}
      {pendingCompletion && completionView ? (() => {
        const cardCopy = completionCardCopy(completionView);
        return (
        <section
          className="status-home-delivery-card"
          data-testid="delivery-confirmation-card"
          aria-labelledby="delivery-confirmation-title"
        >
          <div className="home-task-panel">
            <div className="home-task-copy">
              <div className="status-home-topline">
                <p className="status-home-caption">研究交付物与结题确认</p>
                <span className="status-state" data-state={completionView.status === "ended" ? "completed" : "pending"}>
                  <i />{completionView.status === "ended" ? "已确认结题" : "等待你的决定"}
                </span>
              </div>
              <h2 id="delivery-confirmation-title">{cardCopy.title}</h2>
              {typeof completionView.candidate_completion.rationale === "string" && completionView.candidate_completion.rationale.trim() ? (
                <p>{completionView.candidate_completion.rationale}</p>
              ) : null}
              {cardCopy.background ? (
                <p>研究背景：{cardCopy.background}</p>
              ) : null}
              {cardCopy.completionCriteria ? (
                <p>完成标准：{cardCopy.completionCriteria}</p>
              ) : null}
              {Array.isArray(completionView.candidate_completion.deliverables) && completionView.candidate_completion.deliverables.length > 0 ? (
                <div className="delivery-card-files">
                  <b>交付文件下载</b>
                  <ul>
                    {completionView.candidate_completion.deliverables.map((item, idx) => {
                      const query = item.path ? `?path=${encodeURIComponent(item.path)}` : "";
                      const href = `/api/v1/research-assets/${encodeURIComponent(item.version_ref)}/content${query}`;
                      return (
                        <li key={`${item.version_ref}:${item.path ?? idx}`}>
                          <a href={href} target="_blank" rel="noreferrer">{item.title || item.path || item.version_ref}</a>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ) : null}
              {completionView.pending_guidance?.has_pending ? (
                <div className="delivery-card-pending-guidance" role="alert">
                  <b>待审批期间收到新的研究指导或材料（{completionView.pending_guidance.pending_count} 项）</b>
                  <p>你可以让研究据此继续重新评估，也可以仍按当前候选结果直接确认结束。</p>
                </div>
              ) : null}
              {completionView.human_confirmation.preview?.status === "current" && !completionView.human_confirmation.decision ? (
                <div className="status-home-primary">
                  {completionView.pending_guidance?.has_pending ? (
                    <>
                      <button
                        type="button"
                        disabled={completionBusy !== null}
                        onClick={() => void handleDeliveryDecision("rejected", false)}
                      >
                        {completionBusy === "rejected" ? "正在退回研究…" : "继续研究，重新评估"}
                      </button>
                      <button
                        type="button"
                        disabled={completionBusy !== null}
                        onClick={() => void handleDeliveryDecision("confirmed", true)}
                      >
                        {completionBusy === "confirmed" ? "正在确认…" : "仍按当前候选确认结束"}
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={completionBusy !== null}
                        onClick={() => void handleDeliveryDecision("confirmed", false)}
                      >
                        {completionBusy === "confirmed" ? "正在确认…" : "确认交付并结束研究"}
                      </button>
                      <button
                        type="button"
                        disabled={completionBusy !== null}
                        onClick={() => void handleDeliveryDecision("rejected", false)}
                      >
                        {completionBusy === "rejected" ? "正在退回研究…" : "继续研究，重新评估"}
                      </button>
                    </>
                  )}
                </div>
              ) : null}
              {completionError ? <p role="alert">{completionError}</p> : null}
              <details>
                <summary>查看技术详情与里程碑依据</summary>
                <dl className="status-home-facts">
                  <div><dt>结题上下文</dt><dd>{completionView.context_ref}</dd></div>
                  <div><dt>候选交付</dt><dd>{completionView.candidate_completion_ref}</dd></div>
                  {completionView.human_confirmation.preview ? (
                    <div><dt>预览校验</dt><dd>{completionView.human_confirmation.preview.ref}</dd></div>
                  ) : null}
                </dl>
              </details>
            </div>
          </div>
        </section>
        );
      })() : null}
      <nav className="status-home-links" aria-label="按需查看研究详情">
        <a href="/?panel=question-tree&inspector=history"><ResearchIcon glyph="↺" /><div><b>研究历史 <MetaTrace variant="entry" /></b><p>回看问题、轮次与研究发现</p></div></a>
        <a href="/?panel=research-assets"><ResearchIcon glyph="▤" /><div><b>研究资料 <MetaTrace variant="entry" /></b><p>整理数据、文献与证据</p></div></a>
        <a href="/?panel=writing"><ResearchIcon glyph="✎" /><div><b>报告与写作 <MetaTrace variant="entry" /></b><p>查看交付物与写作进展</p></div></a>
      </nav>
      <footer className="status-home-footer">
        <div><b>{status ? error ? "工作器状态 · 上次记录" : status.health.status === "ready" ? "工作器在线" : "部分工作器暂不可用" : "工作器状态待确认"}</b>
          <p>上次成功查询：<time dateTime={status?.observed_at}>{status ? timeLabel(status.observed_at) : "尚无"}</time>{status ? ` · 状态版本 ${status.revision}` : ""}</p></div>
        {unhealthyAlerts.length ? <details><summary>技术详情 · {unhealthyAlerts.length} 项异常组件</summary><ul>{unhealthyAlerts.map(alert => <li key={alert.check_name}><b>{alert.component_label}</b>：{alert.reason_zh}（{alert.action_zh}）<small> [{alert.check_name} / {alert.reason_code}]</small></li>)}</ul></details> : null}
      </footer>
    </main>
  </div>;
}
