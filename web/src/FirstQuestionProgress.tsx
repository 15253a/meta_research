import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DeepFetchActivityEvent, QuestCreationView } from "./api";
import {
  deriveCurrentWorkSummary,
  formatClock,
  formatDeepFetchFreshness,
  mergeDeepFetchLedger,
  normalizeDeepFetchEvents,
  type DeepFetchLedger,
} from "./deepfetchActivity";
import { ProposalOutput } from "./ProposalOutput";
import { useSmoothFollowScroll } from "./useSmoothFollowScroll";
import "./first-question-progress.css";

export function currentDeepFetch(creation: QuestCreationView) {
  const value = creation.deepfetch;
  return creation.route === "deepfetch" && value?.basis_revision === creation.quest_draft.revision
    && value.basis_hash === creation.quest_draft.hash ? value : null;
}

export function currentProposalGeneration(creation: QuestCreationView) {
  const value = creation.proposal_generation;
  return value?.basis_revision === creation.quest_draft.revision
    && value.basis_hash === creation.quest_draft.hash ? value : null;
}

export function preparationRetryBlocked(deepfetch: QuestCreationView["deepfetch"]) {
  return deepfetch?.status === "failed" && !deepfetch.run && deepfetch.preparation?.retry_permitted === false;
}

export function preparationReconciliationCopy(deepfetch: QuestCreationView["deepfetch"]) {
  return deepfetch?.preparation?.operation_state === "sealed"
    ? "资料理解已完成，研究依据仍需核对后再继续。"
    : "运行是否结束尚未确认，请等待核对后再重试。";
}

export function deepfetchRequiresSuccessorBasis(
  deepfetch: NonNullable<QuestCreationView["deepfetch"]>,
): boolean {
  return deepfetch.failure?.code === "deepfetch_run_identity_conflict"
    || deepfetch.run?.provider_operation_retry_permitted === false;
}

function generationFailureCopy(code: string) {
  const messages: Record<string, string> = {
    proposal_output_invalid: "系统未能完成本次准备结果的接纳，尚未形成可确认的问题草稿。",
    creation_input_stale: "材料集合或已读内容已经变化，未能保存本次准备结果。",
    creation_understanding_invalid: "资料初步理解结果格式校验未通过，系统未能保存该次理解。",
    creation_revision_invalid: "结合文献更新课题理解时校验未通过。",
    creation_reassessment_invalid: "重新评估资料变更时校验未通过。",
    protected_creation_input_linked: "资料读取保护检查未通过，请先检查运行环境后再重试。",
    protected_creation_launch_failed: "资料准备环境未能启动，请检查运行环境后再重试。",
    protected_creation_unknown_outcome: "运行是否结束尚未确认，请等待核对后再重试。",
    codex_cli_unavailable: "起草服务暂时不可用，请在服务恢复后重试。",
    proposal_drafter_unavailable: "起草服务暂时不可用，请在服务恢复后重试。",
    codex_cli_failed: "本次起草调用未完成，请查看运行记录后再重试。",
    deepfetch_web_evidence_invalid: "本次补充检索缺少可验证的网络检索证据，未能接纳结果。",
    codex_deepfetch_failed: "本次补充检索未能完成。",
    codex_deepfetch_timeout: "补充检索运行超时，系统未能接纳本次结果。",
    deepfetch_provider_stopped: "补充检索服务已停止，未能完成本轮检索。",
    deepfetch_run_identity_conflict: "补充检索的持久化运行身份与当前执行记录冲突。",
    deepfetch_provider_reconciliation_pending: "研究资料准备的结果仍待确认，系统会继续核对原调用。",
    deepfetch_hosted_acquisition_proof_missing: "文献获取记录尚未核对完整。",
    deepfetch_hosted_acquisition_proof_mismatch: "文献获取记录与阅读结果不一致。",
    deepfetch_hosted_acquisition_artifact_mismatch: "同一文献的文件内容或格式不一致，未能接纳结果。",
    web_search_temporarily_unavailable: "联网检索服务暂时不可用。",
    deepfetch_acquisition_not_ready: "补充检索正等待全文获取环境恢复就绪。",
    deepfetch_acquisition_waiting_user: "补充检索正在等待你完成浏览器机构登录。",
  };
  return messages[code] ?? "本次准备未能完成，请根据运行记录和原因代码检查后再重试。";
}

function failureBannerDetails({
  failed,
  preparationBlocked,
  generation,
  deepfetch,
}: {
  failed: boolean;
  preparationBlocked: boolean;
  generation: QuestCreationView["proposal_generation"];
  deepfetch: QuestCreationView["deepfetch"];
}): { key: string; message: string; code: string | null } | null {
  if (!failed) return null;
  const generationFailure =
    generation?.status === "failed" || generation?.status === "capability_unavailable"
      ? generation.failure
      : null;
  const deepfetchFailure = !generationFailure && deepfetch?.status === "failed" ? deepfetch.failure : null;

  if (preparationBlocked && deepfetch) {
    return {
      key: `${deepfetch.request_ref}:${deepfetch.preparation?.ref ?? ""}:${deepfetchFailure?.code ?? "blocked"}`,
      message: preparationReconciliationCopy(deepfetch),
      code: deepfetchFailure?.code ?? null,
    };
  }
  if (generationFailure) {
    const base = generationFailureCopy(generationFailure.code);
    const tail = base.includes("重试")
      ? "目标、材料和已有草稿仍保留。"
      : "本次运行已结束，目标、材料和已有草稿仍保留，可以重新生成第一问。";
    return {
      key: `${generation?.ref ?? "gen"}:${generationFailure.code}`,
      message: `${base} ${tail}`,
      code: generationFailure.code,
    };
  }
  if (deepfetch?.status === "failed" && !deepfetch.run) {
    const code = deepfetchFailure?.code ?? null;
    const base = code ? generationFailureCopy(code) : "";
    const message = base
      ? base.includes("重试")
        ? `${base} 目标、材料和已有草稿仍保留。`
        : `${base} 本次运行已结束，目标、材料和已有草稿仍保留，可以重新生成第一问。`
      : "本次运行已结束，目标、材料和已有草稿仍保留，可以重新生成第一问。";
    return {
      key: `${deepfetch.request_ref}:${deepfetch.preparation?.ref ?? "prep"}:${code ?? "failed"}`,
      message,
      code,
    };
  }
  if (deepfetch?.status === "failed" && deepfetch.run) {
    const code = deepfetchFailure?.code ?? null;
    if (deepfetchRequiresSuccessorBasis(deepfetch)) {
      const hardFailure = code === "deepfetch_run_identity_conflict"
        ? generationFailureCopy(code)
        : "补充检索运行未完成；当前草稿与已接纳事实不会回滚。";
      return {
        key: `${deepfetch.request_ref}:${deepfetch.run.attempt_ref}:${code ?? "hard"}`,
        message: `${hardFailure} 当前记录不会自动重试。`
          + "请修改并保存当前 Draft，形成新的 DraftRevision；重新准备 acquisition session 后，"
          + "再次点击“生成第一个问题”创建 successor DeepFetch。"
          + "只有无法形成有效 successor basis 时，才取消当前 initialization 后新建。",
        code,
      };
    }
    const base = code ? generationFailureCopy(code) : "";
    const reason = base && !base.includes("重试") ? base : "本次补充检索未能完成。";
    return {
      key: `${deepfetch.request_ref}:${deepfetch.run.attempt_ref}:${code ?? "retryable"}`,
      message: `${reason} 目标、材料和已有草稿仍保留，重新点击“生成第一个问题”会沿同一 correlation 创建新 Attempt。`,
      code,
    };
  }
  return {
    key: `${generation?.ref ?? deepfetch?.request_ref ?? "progress"}:failed`,
    message: "本次运行已结束，目标、材料和已有草稿仍保留，可以重新生成第一问。",
    code: null,
  };
}

function DeepFetchActivityPanel({
  requestRef,
  attemptRef,
  events,
  active,
  status,
  enabled,
  lastActivityAt,
  lastStdoutAt,
  heartbeatAt,
  stdoutBytes,
}: {
  requestRef: string;
  attemptRef: string | null;
  events: DeepFetchActivityEvent[];
  active: boolean;
  status: string;
  enabled: boolean;
  lastActivityAt: number | null;
  lastStdoutAt: number | null;
  heartbeatAt: number | null;
  stdoutBytes: number | null;
}) {
  const logRef = useRef<HTMLDivElement>(null);
  const streamKey = `${requestRef}:${attemptRef ?? ""}`;
  const [ledger, setLedger] = useState<DeepFetchLedger>(() => ({
    streamKey,
    items: normalizeDeepFetchEvents(events),
    entering: [],
    observedAtMsBySequence: {},
  }));
  const currentLedger = mergeDeepFetchLedger(ledger, streamKey, events);
  if (currentLedger !== ledger) setLedger(currentLedger);
  const displayedEvents = currentLedger.items;
  const enteringSet = useMemo(() => new Set(currentLedger.entering), [currentLedger.entering]);
  const lastSequence = displayedEvents.at(-1)?.sequence ?? null;

  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!active || !enabled) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, enabled, streamKey]);

  const [clientLastActivityMs, setClientLastActivityMs] = useState<number | null>(null);
  const activityWatermarkRef = useRef<{
    streamKey: string;
    lastSequence: number | null;
    stdoutBytes: number | null;
    lastStdoutAt: number | null;
    lastActivityAt: number | null;
  }>({
    streamKey,
    lastSequence,
    stdoutBytes,
    lastStdoutAt,
    lastActivityAt,
  });
  useEffect(() => {
    const prev = activityWatermarkRef.current;
    if (prev.streamKey !== streamKey) {
      activityWatermarkRef.current = {
        streamKey,
        lastSequence,
        stdoutBytes,
        lastStdoutAt,
        lastActivityAt,
      };
      setClientLastActivityMs(null);
      return;
    }
    const advanced =
      (lastSequence !== null && (prev.lastSequence === null || lastSequence > prev.lastSequence)) ||
      (stdoutBytes !== null && stdoutBytes > 0 && (prev.stdoutBytes === null || stdoutBytes > prev.stdoutBytes)) ||
      (lastStdoutAt !== null && (prev.lastStdoutAt === null || lastStdoutAt > prev.lastStdoutAt)) ||
      (lastActivityAt !== null && (prev.lastActivityAt === null || lastActivityAt > prev.lastActivityAt));
    activityWatermarkRef.current = {
      streamKey,
      lastSequence,
      stdoutBytes,
      lastStdoutAt,
      lastActivityAt,
    };
    if (advanced) {
      setClientLastActivityMs(Date.now());
    }
  }, [streamKey, lastSequence, stdoutBytes, lastStdoutAt, lastActivityAt]);

  const freshnessLabel = formatDeepFetchFreshness({
    active,
    lastActivityAt,
    lastStdoutAt,
    heartbeatAt,
    clientLastActivityMs,
    nowMs,
  });
  const currentWorkSummary = deriveCurrentWorkSummary(displayedEvents, status, active);

  const { handleScroll, hasUnseen, jumpToLatest } = useSmoothFollowScroll({
    logRef,
    streamKey,
    itemCount: displayedEvents.length,
    lastKey: lastSequence,
    enabled,
  });

  const dotTone = active
    ? "is-live"
    : status === "failed" || status === "cancelled"
      ? "is-failed"
      : status === "succeeded"
        ? "is-done"
        : "";

  const statusText = ({
    queued: "排队中",
    running: "检索资料",
    accepting: "保留文献",
    succeeded: "已完成",
    failed: "已失败",
    cancelled: "已取消",
  } as Record<string, string>)[status] ?? status;

  return (
    <section
      className={`first-question-activity ${active ? "is-live" : ""}`}
      data-testid="deepfetch-live-events"
      aria-label="第一问运行活动"
    >
      <header>
        <b>
          <i className={`first-question-live-dot ${dotTone}`} aria-hidden="true" />
          最近活动
        </b>
        <span className="first-question-activity-meta">
          {freshnessLabel ? (
            <span className="first-question-activity-freshness">{freshnessLabel}</span>
          ) : null}
          {displayedEvents.length ? <span>{displayedEvents.length} 条</span> : null}
          <span>{statusText}</span>
        </span>
      </header>
      <div className="first-question-activity-body">
        {active ? (
          <div className="first-question-current-work" data-testid="deepfetch-current-work">
            <i className="first-question-live-dot is-live" aria-hidden="true" />
            <b>当前工作</b>
            <span>{currentWorkSummary}</span>
          </div>
        ) : null}
        <div
          ref={logRef}
          onScroll={handleScroll}
          className={`first-question-activity-log ${active || displayedEvents.length ? "has-stream" : ""}`}
          role="log"
          aria-label="第一问最近活动"
          aria-live="polite"
          aria-relevant="additions"
          aria-atomic="false"
        >
          {displayedEvents.length ? displayedEvents.map((event, index) => {
            const observedAtMs = currentLedger.observedAtMsBySequence?.[event.sequence];
            const clock = typeof observedAtMs === "number" ? formatClock(observedAtMs) : "";
            return (
              <div
                key={`${streamKey}:${event.sequence}`}
                className={`first-question-activity-row ${event.status} cat-${event.category} ${active && index === displayedEvents.length - 1 ? "is-latest" : ""}`}
                data-sequence={event.sequence}
                data-entering={enteringSet.has(event.sequence) ? "true" : undefined}
              >
                <i aria-hidden="true" />
                {clock ? <time className="first-question-activity-time">{clock}</time> : null}
                <span>{event.label}</span>
              </div>
            );
          }) : (
            <p className="first-question-activity-empty">
              {active
                ? "正在启动检索活动…"
                : status === "succeeded"
                  ? "补充检索已完成。"
                  : "本次运行未记录可展示的活动。"}
            </p>
          )}
        </div>
        {hasUnseen ? (
          <button type="button" className="quest-activity-jump" onClick={jumpToLatest}>
            查看最新 ↓
          </button>
        ) : null}
      </div>
    </section>
  );
}

function ElapsedBadge({
  active,
  preparationBlocked,
  started,
  ended,
  resetKey,
}: {
  active: boolean;
  preparationBlocked: boolean;
  started: number | null;
  ended: number | null;
  resetKey?: string;
}) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, started, resetKey]);
  const seconds = started === null ? null : Math.max(0, Math.floor((ended ?? now / 1000) - started));
  const elapsed = seconds === null ? null : `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  const label = elapsed
    ? `${active ? "已用时" : preparationBlocked ? "已记录用时" : "本轮耗时"} ${elapsed}`
    : active
      ? "准备中"
      : "";
  return <span>{label}</span>;
}

export function FirstQuestionProgress({ creation, pending, enabled }: {
  creation: QuestCreationView; pending: boolean; enabled: boolean;
}) {
  const generation = currentProposalGeneration(creation);
  const deepfetch = currentDeepFetch(creation);
  const outputRef = generation?.ref ?? deepfetch?.preparation?.ref ?? deepfetch?.request_ref;
  const [observation, setObservation] = useState<{ ref?: string; phase: "understanding" | "drafting" | null }>({ phase: null });
  const phase = observation.ref === outputRef ? observation.phase : null;
  const observePhase = useCallback((next: "understanding" | "drafting" | null) => {
    setObservation({ ref: outputRef, phase: next });
  }, [outputRef]);
  const basis = creation.creation_basis;
  const currentBasis = basis?.freshness === "current";
  const ready = Boolean(creation.proposal?.status === "current" && generation?.status === "succeeded");
  const failed = generation?.status === "failed" || generation?.status === "capability_unavailable" || deepfetch?.status === "failed";
  const preparationBlocked = preparationRetryBlocked(deepfetch);
  const cancelled = deepfetch?.status === "cancelled" || creation.status === "cancelled";
  const currentAttempt = ["queued", "running"].includes(generation?.status ?? "")
    || deepfetch?.freshness === "current" && ["queued", "running", "accepting"].includes(deepfetch.status);
  const stale = !currentAttempt && !failed && (creation.status === "proposal_stale" || creation.proposal?.status === "stale" || basis?.freshness === "stale" || deepfetch?.freshness === "stale");
  const active = !failed && !cancelled && !ready && !stale && (pending || creation.status === "proposal_generating" || currentAttempt);
  const hasMaterials = Boolean(
    creation.work_materials?.length
    || creation.quest_draft.value.material_manifest?.entries?.length
    || creation.quest_draft.value.literature.accepted_material_bindings.length,
  );
  const direct = creation.route === "direct";
  const searchDone = deepfetch?.status === "succeeded" && Boolean(deepfetch.literature_snapshot);
  const steps = [
    { label: "理解已有资料", done: !hasMaterials || Boolean(currentBasis) || phase === "drafting", skipped: !hasMaterials },
    { label: "补充检索", done: direct || searchDone, skipped: direct },
    { label: "准备研究依据", done: ready || Boolean(currentBasis && (direct || searchDone && basis?.kind === "literature_revised")) || direct && phase === "drafting", skipped: false },
    { label: "起草第一问", done: ready, skipped: false },
  ];
  const completed = steps.filter(step => step.done).length;
  const firstGap = steps.findIndex(step => !step.done);
  const starts = [generation?.started_at, deepfetch?.preparation?.started_at, deepfetch?.run?.attempt_started_at]
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const completions = [generation?.completed_at, deepfetch?.preparation?.completed_at, deepfetch?.run?.attempt_completed_at]
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const started = starts.length ? Math.min(...starts) : null;
  const ended = !active && completions.length ? Math.max(...completions) : null;
  const title = stale ? "研究依据已变化，需要重新准备" : failed ? "本次准备未完成" : cancelled ? "本次准备已停止" : ready ? "第一个问题准备好了" : generation?.status === "succeeded" ? "问题草稿仍需补全" : pending && !generation && !deepfetch ? "正在保存目标并准备运行" : generation?.status === "queued" ? "等待开始准备第一问" : phase === "understanding" && !deepfetch?.run ? "正在理解已有资料" : deepfetch && !searchDone ? ({ queued: "正在准备检索", running: "正在检索与阅读资料", accepting: "正在保留可用文献" } as Record<string, string>)[deepfetch.status] ?? "正在准备第一问" : hasMaterials && !currentBasis && phase !== "drafting" ? "正在理解资料并准备第一问" : direct ? "正在起草第一个研究问题" : "正在整理研究依据与起草第一问";
  const failureBanner = failureBannerDetails({ failed, preparationBlocked, generation, deepfetch });
  const staleNotice = !failed && stale ? "保留此前的活动记录；更新依据后重新生成第一问。" : null;
  const historicalDeepFetchEvents = useMemo(
    () => normalizeDeepFetchEvents(deepfetch?.recent_events ?? []),
    [deepfetch?.recent_events],
  );
  if (!pending && !generation && !deepfetch) return null;
  return <section className={`first-question-progress ${active ? "is-active" : ""} ${failed ? "is-failed" : ""} ${ready ? "is-ready" : ""}`}
    data-testid="first-question-progress" aria-label="第一问准备进度">
    <header>
      <h3 role="status">{title}</h3>
      <ElapsedBadge active={active} preparationBlocked={preparationBlocked} started={started} ended={ended} resetKey={generation?.ref} />
    </header>
    <div className="first-question-stage-meter" role="progressbar" aria-label="第一问流程位置" aria-valuemin={0} aria-valuemax={4}
      aria-valuenow={completed} aria-valuetext={failed || stale || cancelled ? title : ready ? "四个阶段已完成" : steps[firstGap]?.label}>
      {steps.map((step, index) => {
        const state = step.done ? (step.skipped ? "skipped" : "done") : active && index === firstGap ? "current" : "pending";
        const stopped = failed && !step.done && index === firstGap;
        return <div key={step.label} data-state={state} data-stopped={stopped ? "true" : undefined}
          aria-current={state === "current" ? "step" : undefined}
          title={step.skipped ? `${step.label}（已跳过）` : step.label}>
          <i aria-hidden="true" data-step={index + 1} />
          <b>{step.label}</b>
        </div>;
      })}
    </div>
    {staleNotice ? <p className="first-question-notice">{staleNotice}</p> : null}
    {failureBanner ? <div className="first-question-failure" role="alert">
      <p>{failureBanner.message}</p>
      {failureBanner.code ? (
        <details key={failureBanner.key}>
          <summary>查看原因代码</summary>
          <code>{failureBanner.code}</code>
        </details>
      ) : null}
    </div> : null}
    {deepfetch?.literature_snapshot ? (
      <div className="first-question-deepfetch-summary" data-testid="deepfetch-summary">
        <div className="first-question-deepfetch-summary-head">
          <i className="first-question-live-dot is-done" aria-hidden="true" />
          <b>
            补充检索完成：本轮保留 {deepfetch.literature_snapshot.paper_count} 篇论文，
            {deepfetch.literature_snapshot.fulltext_count} 篇有全文
          </b>
        </div>
        {(deepfetch.literature_snapshot.limitations ?? []).length ? (
          <div className="first-question-deepfetch-limitations">
            {(deepfetch.literature_snapshot.limitations ?? []).map((limit) => <p key={limit}>{limit}</p>)}
          </div>
        ) : null}
        {generation && historicalDeepFetchEvents.length ? (
          <details className="first-question-deepfetch-history">
            <summary>查看本轮检索记录（{historicalDeepFetchEvents.length} 条）</summary>
            <ul className="first-question-deepfetch-history-list">
              {historicalDeepFetchEvents.map((event) => (
                <li key={event.sequence} className={event.status}>{event.label}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    ) : null}
    {generation ? (
      <ProposalOutput
        key={generation.ref}
        initializationId={creation.initialization_id}
        generationRef={generation.ref}
        status={generation.status}
        enabled={enabled}
        onPhase={observePhase}
      />
    ) : deepfetch && deepfetch.run ? (
      <DeepFetchActivityPanel
        requestRef={deepfetch.request_ref}
        attemptRef={deepfetch.run.attempt_ref}
        events={deepfetch.recent_events ?? []}
        active={["queued", "running", "accepting"].includes(deepfetch.status)}
        status={deepfetch.status}
        enabled={enabled}
        lastActivityAt={deepfetch.last_activity_at ?? null}
        lastStdoutAt={deepfetch.last_stdout_at ?? null}
        heartbeatAt={deepfetch.heartbeat_at ?? null}
        stdoutBytes={deepfetch.stdout_bytes ?? null}
      />
    ) : deepfetch ? (
      <ProposalOutput
        key={outputRef}
        initializationId={creation.initialization_id}
        generationRef={deepfetch.preparation?.ref ?? deepfetch.request_ref}
        preparationRequestRef={deepfetch.request_ref}
        preparationNeedsReview={preparationBlocked}
        status={deepfetch.status}
        enabled={enabled}
        onPhase={observePhase}
        preparation
      />
    ) : null}
  </section>;
}
