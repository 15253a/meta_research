import type { BundleTargetCommitProjection, BundleTargetProjection, HumanRequestItem } from "./api";
import type { RuntimeStatus } from "./runtimeStatusApi";
import type { RootSessions } from "./rootSessionsApi";

const record = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const records = (value: unknown) => Array.isArray(value) ? value.map(record) : [];
const ref = (value: unknown): string | null => typeof value === "string" && value.length > 0 ? value : null;
const refs = (value: unknown): string[] => Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];

// Snapshot JSON has already passed through JavaScript Number. Technical details
// expose identities and content references; scientific values belong in the
// exact original reader, where the source text is preserved.
function sourceIdentity(value: unknown): Record<string, unknown> {
  return Object.fromEntries(Object.entries(record(value)).filter(([key, item]) =>
    typeof item === "string" && (/(?:_ref|_hash|_sha256|_status)$/.test(key)
      || ["status", "role", "kind", "artifact_kind", "path", "relative_path", "declared_relative_path", "summary", "note"].includes(key))
    || key.endsWith("_refs") && Array.isArray(item) && item.every(entry => typeof entry === "string")));
}

type ExecutionScope = { quest_ref: string; cycle_ref: string; question_ref: string; stage: string; status: string };
export function exactTargetExecution(target: BundleTargetProjection) {
  const execution = target.current_execution;
  return execution?.target_ref === target.target_ref && execution.target_run_ref === target.target_run_ref ? execution : null;
}
export function targetIsExecuting(target: BundleTargetProjection, roots: RootSessions | null, foreground: ExecutionScope | null | undefined): boolean {
  const execution = exactTargetExecution(target);
  if (target.current_execution !== undefined && execution?.status !== "running") return false;
  if (!foreground || foreground.stage.toLowerCase() !== "bundle" || foreground.status !== "active"
    || !roots || roots.limited !== false || roots.quest_ref !== foreground.quest_ref) return false;
  return roots.sessions.some(session => session.kind === "target" && session.stage === "bundle"
    && session.target_ref === target.target_ref && session.run_ref === target.target_run_ref
    && (!execution || session.root_session_ref === execution.root_session_ref)
    && session.cycle_ref === foreground.cycle_ref && session.question_ref === foreground.question_ref
    && session.is_current === true && session.is_executing === true && session.status === "executing"
    && roots.active_session_refs.includes(session.session_ref));
}
export function selectTarget(targets: readonly BundleTargetProjection[], selectedRef: string | null | undefined,
  roots: RootSessions | null, foreground: ExecutionScope | null | undefined) {
  return targets.find(target => target.target_ref === selectedRef)
    ?? targets.find(target => targetIsExecuting(target, roots, foreground)) ?? targets.at(-1);
}

export type TargetRetryObservation = { target_ref: string; run_ref: string; checkName: string; reasonCode?: string; summary: string };

export function observedTargetRetry(status: RuntimeStatus | null, roots: RootSessions | null): TargetRetryObservation | null {
  const task = status?.current_task, foreground = status?.foreground;
  if (status?.state !== "failed" || task?.kind !== "target" || task.status !== "running" || !task.target_ref || !task.run_ref
    || foreground?.stage !== "bundle" || foreground.status !== "active" || !roots || roots.limited !== false
    || roots.quest_ref !== foreground.quest_ref) return null;
  const failure = status.health.checks.find(check => ["target_run_worker", "target_root_lifecycle"].includes(check.name) && check.status === "unavailable");
  const executing = roots.sessions.some(session => session.kind === "target" && session.stage === "bundle"
    && session.target_ref === task.target_ref && session.run_ref === task.run_ref
    && session.cycle_ref === foreground.cycle_ref && session.question_ref === foreground.question_ref
    && session.is_current === true && session.is_executing === true && session.status === "executing"
    && roots.active_session_refs.includes(session.session_ref));
  if (!failure || !executing) return null;
  return { target_ref: task.target_ref, run_ref: task.run_ref, checkName: failure.name, reasonCode: failure.reason?.code,
    summary: failure.reason?.code === "target_root_artifact_storage_unavailable" ? "Target 正在重试，上次入库受阻" : "Target 正在重试，上次推进受阻" };
}

export type ExactMetricPair = {
  key: string;
  value_text: string;
};

export type OverviewTargetMetricRow = {
  run_key?: string | null;
  method_label: string;
  attempt_key?: string | null;
  metrics: ExactMetricPair[];
  summary?: string | null;
  verdict?: string | null;
  run_status?: string | null;
  evaluation_status?: string | null;
};

export type OverviewCycleTarget = {
  target_ref: string;
  target_key: string;
  ordinal?: number | null;
  status: string;
  commit_ref?: string | null;
  target_run_ref?: string | null;
  root_session_ref?: string | null;
  metrics_rows?: OverviewTargetMetricRow[];
  metrics_rows_total?: number;
  metrics_rows_truncated?: boolean;
  research_note_excerpt?: string | null;
  notes?: string | null;
  summary?: string | null;
  blocker?: { code?: string; summary_zh?: string } | null;
  drilldown?: {
    cycle_ref?: string;
    question_ref?: string;
    target_ref?: string;
    run_ref?: string | null;
    session_ref?: string | null;
    research_note_version_ref?: string | null;
    research_note_entry_path?: string | null;
    result_asset_version_ref?: string | null;
  } | null;
};

/** Preserve backend exact string `value_text` verbatim without passing through JS Number formatting. */
export function extractExactMetricRows(rawRows: readonly OverviewTargetMetricRow[] | null | undefined): OverviewTargetMetricRow[] {
  if (!Array.isArray(rawRows)) return [];
  const rows: OverviewTargetMetricRow[] = [];
  for (const row of rawRows) {
    if (!row || typeof row !== "object") continue;
    const metrics: ExactMetricPair[] = [];
    if (Array.isArray(row.metrics)) {
      for (const pair of row.metrics) {
        if (!pair || typeof pair !== "object") continue;
        if (typeof pair.key === "string" && pair.key && typeof pair.value_text === "string") {
          metrics.push({ key: pair.key, value_text: pair.value_text });
        }
      }
    }
    const methodLabel = (typeof row.method_label === "string" && row.method_label.trim())
      || (typeof row.attempt_key === "string" && row.attempt_key.trim())
      || (typeof row.run_key === "string" && row.run_key.trim())
      || "方法运行";
    rows.push({
      run_key: typeof row.run_key === "string" ? row.run_key : null,
      method_label: methodLabel,
      attempt_key: typeof row.attempt_key === "string" ? row.attempt_key : null,
      metrics,
      summary: typeof row.summary === "string" && row.summary.trim() ? row.summary.trim() : null,
      verdict: typeof row.verdict === "string" && row.verdict.trim() ? row.verdict.trim() : null,
      run_status: typeof row.run_status === "string" ? row.run_status : null,
      evaluation_status: typeof row.evaluation_status === "string" ? row.evaluation_status : null,
    });
  }
  return rows;
}

export type CanonicalTargetStatus =
  | "committed"
  | "semantic_barrier"
  | "technical_blocker"
  | "cancelled"
  | "running"
  | "pending";

export type MergedTimelineTarget = {
  ref: string;
  label: string;
  status: string;
  canonicalStatus: CanonicalTargetStatus;
  blocked: boolean;
  executing: boolean;
  session: RootSessions["sessions"][number] | undefined;
  sessionRef: string | null;
  runRef: string | null;
  metricsRows: OverviewTargetMetricRow[];
  metricsRowsTotal: number;
  researchNoteExcerpt: string | null;
  notes: string | null;
  summary: string | null;
  blockerSummary: string | null;
  researchNoteVersionRef: string | null;
  researchNoteEntryPath: string | null;
  resultAssetVersionRef: string | null;
};

/** Merge persistent multi-cycle overview targets with live graph/session state so historical cycles never lose metrics or drilldown. */
export function mergeOverviewTimelineTargets(params: {
  overviewTargets?: readonly OverviewCycleTarget[] | null;
  liveGraphTargets?: readonly BundleTargetProjection[] | null;
  liveCommits?: readonly BundleTargetCommitProjection[] | null;
  sessions?: readonly RootSessions["sessions"][number][] | null;
  recordedNodes?: readonly { kind: string; cycle_ref?: string | null; question_ref?: string | null; target_ref?: string | null; summary?: string | null }[];
  cycleRef: string;
  questionRef: string;
  paused: boolean;
  sessionsUnavailable?: boolean;
  sessionsErrorOrStale?: boolean;
  sessionsLimited?: boolean;
  resolveSessionStatus?: (session: RootSessions["sessions"][number]) => string;
  isSessionUncertain?: (session: RootSessions["sessions"][number]) => boolean;
}): MergedTimelineTarget[] {
  const {
    overviewTargets,
    liveGraphTargets,
    liveCommits,
    sessions,
    recordedNodes,
    cycleRef,
    questionRef,
    paused,
    sessionsUnavailable,
    sessionsErrorOrStale,
    sessionsLimited,
    resolveSessionStatus,
    isSessionUncertain,
  } = params;
  const overviewList = Array.isArray(overviewTargets) ? overviewTargets : [];
  const graphList = Array.isArray(liveGraphTargets) ? liveGraphTargets : [];
  const commitList = Array.isArray(liveCommits) ? liveCommits : [];
  const sessionList = Array.isArray(sessions) ? sessions : [];
  const nodesList = Array.isArray(recordedNodes) ? recordedNodes : [];

  const uniqueSessions = new Map<string, RootSessions["sessions"][number]>();
  const prefer = (candidate: RootSessions["sessions"][number], previous: RootSessions["sessions"][number]) =>
    Number(previous.activity_label === "已由新会话接续") - Number(candidate.activity_label === "已由新会话接续")
    || Number(candidate.is_current === true) - Number(previous.is_current === true)
    || Number(candidate.is_executing) - Number(previous.is_executing)
    || (candidate.updated_at ?? candidate.created_at ?? 0) - (previous.updated_at ?? previous.created_at ?? 0);
  for (const session of [...sessionList].sort((a, b) => (a.created_at ?? 0) - (b.created_at ?? 0))) {
    if (session.kind === "target" && session.target_ref && session.cycle_ref === cycleRef
      && (!session.question_ref || session.question_ref === questionRef)) {
      const previous = uniqueSessions.get(session.target_ref);
      if (!previous || prefer(session, previous) >= 0) uniqueSessions.set(session.target_ref, session);
    }
  }
  const recordedSessions = [...uniqueSessions.values()].sort((a, b) =>
    (a.short_title || a.title).localeCompare(b.short_title || b.title, undefined, { numeric: true }),
  );
  const savedRefs = nodesList
    .filter(node => node.kind === "target" && node.cycle_ref === cycleRef && node.question_ref === questionRef && node.target_ref)
    .map(node => node.target_ref!);

  const refs = [...new Set([
    ...overviewList.map(item => item.target_ref),
    ...graphList.map(item => item.target_ref),
    ...recordedSessions.map(item => item.target_ref!),
    ...savedRefs,
  ])];

  return refs.map((targetRef, index) => {
    const ov = overviewList.find(item => item.target_ref === targetRef);
    const liveTarget = graphList.find(item => item.target_ref === targetRef);
    const session = uniqueSessions.get(targetRef);
    const expectedRunRef = liveTarget?.target_run_ref ?? ov?.target_run_ref ?? null;
    const currentSession = session && (!expectedRunRef || expectedRunRef === session.run_ref) ? session : undefined;
    const unavailable = Boolean(
      sessionsErrorOrStale
      || (currentSession ? isSessionUncertain?.(currentSession) : (sessionsLimited ?? sessionsUnavailable)),
    );
    const label = ov?.target_key
      || liveTarget?.target_key
      || (session?.title && session.title !== session.short_title ? session.title : session?.short_title)
      || `工作项 ${index + 1}`;
    const liveCommit = liveTarget && commitList.find(item => item.target_ref === targetRef && item.target_spec_hash === liveTarget.spec_hash
      && (!liveTarget.target_run_ref || item.target_run_ref === liveTarget.target_run_ref));
    const liveCanonical = (liveTarget?.canonical_status ?? liveTarget?.status ?? "").toLowerCase();
    const blockerCode = ref(liveTarget?.blocker?.code) ?? ref(ov?.blocker?.code);
    const isAuthBlocker = Boolean(blockerCode && blockerCode.startsWith("target_high_risk_authorization"));
    const isCoordinationBlocker = blockerCode === "target_coordination_required" || blockerCode === "target_semantic_change_required";
    const isCommitted = Boolean(liveCommit || ov?.status === "committed" || ov?.commit_ref || liveCanonical === "committed");
    const isSemanticBarrier = !isCommitted && (ov?.status === "semantic_barrier" || liveCanonical === "semantic_barrier");
    const isTechnicalBlocker = !isCommitted && !isSemanticBarrier && !isAuthBlocker && !isCoordinationBlocker
      && (ov?.status === "technical_blocker" || liveCanonical === "technical_blocker");
    const isCancelled = !isCommitted && !isSemanticBarrier && !isTechnicalBlocker && (ov?.status === "cancelled" || liveCanonical === "cancelled");
    const isBlocked = !isCommitted && !isSemanticBarrier && !isTechnicalBlocker && !isCancelled
      && !isAuthBlocker && !isCoordinationBlocker && Boolean(
      liveTarget?.blocker
      || ov?.blocker
      || (!unavailable && currentSession?.status === "failed"),
    );
    const hasSettledSummary = nodesList.some(node => node.kind === "target" && node.target_ref === targetRef && node.cycle_ref === cycleRef && Boolean(node.summary?.trim()));
    const status = isCommitted ? "结果已接纳"
      : isSemanticBarrier ? "遇到科学障碍"
      : isTechnicalBlocker ? "执行遇阻"
      : isCancelled ? "已取消"
      : isAuthBlocker ? (blockerCode === "target_high_risk_authorization_declined" ? "高风险授权已拒绝" : "等待高风险授权")
      : isCoordinationBlocker ? "等待研究协调"
      : isBlocked ? "受阻"
      : unavailable && !ov ? "状态待确认"
      : paused && currentSession?.is_executing ? "已暂停"
      : currentSession && !unavailable ? (resolveSessionStatus ? resolveSessionStatus(currentSession) : (currentSession.activity_label || "执行中"))
      : ov?.status === "running" ? "执行中"
      : ov?.status === "completed" ? "已结束"
      : !liveTarget && !ov ? (hasSettledSummary ? "已形成记录" : "状态待确认")
      : liveCanonical === "running" ? "等待执行记录"
      : "等待启动";
    const executing = !unavailable && !paused && !isCommitted && !isSemanticBarrier && !isTechnicalBlocker && !isCancelled && !isBlocked && !isAuthBlocker && !isCoordinationBlocker && Boolean(currentSession?.is_executing);
    const canonicalStatus: CanonicalTargetStatus = isCommitted ? "committed"
      : isSemanticBarrier ? "semantic_barrier"
      : isTechnicalBlocker || isBlocked ? "technical_blocker"
      : isCancelled ? "cancelled"
      : isAuthBlocker || isCoordinationBlocker ? "pending"
      : executing || ov?.status === "running" || liveCanonical === "running" ? "running"
      : "pending";
    const metricsRows = extractExactMetricRows(ov?.metrics_rows);
    return {
      ref: targetRef,
      label,
      status,
      canonicalStatus,
      blocked: isBlocked,
      executing,
      session: currentSession,
      sessionRef: currentSession?.session_ref ?? ov?.drilldown?.session_ref ?? ov?.root_session_ref ?? null,
      runRef: liveTarget?.target_run_ref ?? ov?.drilldown?.run_ref ?? ov?.target_run_ref ?? session?.run_ref ?? null,
      metricsRows,
      metricsRowsTotal: typeof ov?.metrics_rows_total === "number" ? ov.metrics_rows_total : metricsRows.length,
      researchNoteExcerpt: typeof ov?.research_note_excerpt === "string" && ov.research_note_excerpt.trim() ? ov.research_note_excerpt.trim() : null,
      notes: typeof ov?.notes === "string" && ov.notes.trim() ? ov.notes.trim() : null,
      summary: typeof ov?.summary === "string" && ov.summary.trim() ? ov.summary.trim() : null,
      blockerSummary: typeof ov?.blocker?.summary_zh === "string" && ov.blocker.summary_zh.trim() ? ov.blocker.summary_zh.trim() : null,
      researchNoteVersionRef: ov?.drilldown?.research_note_version_ref ?? null,
      researchNoteEntryPath: ov?.drilldown?.research_note_entry_path ?? null,
      resultAssetVersionRef: ov?.drilldown?.result_asset_version_ref ?? null,
    };
  });
}

export function targetResearchFacts(target: BundleTargetProjection, candidate?: BundleTargetCommitProjection, requests: readonly HumanRequestItem[] = [], runtimeStatus?: Pick<RuntimeStatus, "state" | "current_task" | "health"> | null, retry?: TargetRetryObservation | null, executionConfirmed?: boolean) {
  // A historical or mismatched Commit must never supply facts for the current Run.
  const commit = candidate?.target_ref === target.target_ref && candidate.target_spec_hash === target.spec_hash
    && (!target.target_run_ref || candidate.target_run_ref === target.target_run_ref) ? candidate : undefined;
  const closure = record(commit?.closure);
  const measurement = record(closure.root_measurement);
  const inventory = records(measurement.formal_entities);
  const manifest = record(closure.target_root_manifest);
  const notes = records(closure.research_notes).map(sourceIdentity);
  const inputs = sourceIdentity(measurement.variant_input_binding);
  const runRefs = [...new Set(inventory.length ? inventory.map(item => ref(item.variant_run_ref)).filter((item): item is string => Boolean(item)) : refs([measurement.variant_run_ref]))];
  const attemptRefs = [...new Set(inventory.length ? inventory.map(item => ref(item.evaluation_attempt_ref)).filter((item): item is string => Boolean(item)) : refs([measurement.evaluation_attempt_ref]))];
  const failedAttempts = new Set(inventory.filter(item => item.evaluation_status === "failed").map(item => item.evaluation_attempt_ref)).size
    || (measurement.evaluation_status === "failed" ? 1 : 0);
  const failedRuns = new Set(inventory.filter(item => item.run_status === "failed").map(item => item.variant_run_ref)).size
    || (measurement.execution_status === "failed" ? 1 : 0);
  const pendingEvaluation = measurement.evaluation_status === "pending" || inventory.some(item => item.variant_run_ref && !item.evaluation_attempt_ref);
  const evaluation = failedAttempts ? `${failedAttempts} 项评价执行失败 · 需复盘或重试${pendingEvaluation ? "；另有评价待办" : ""}`
    : pendingEvaluation ? attemptRefs.length ? "部分已评价 · 仍有待评价执行" : "执行已记录 · 评价待办"
    : measurement.evaluation_status === "completed" || attemptRefs.length ? "已形成评价记录" : "尚无可确认的评价记录";
  const related = requests.filter(request => request.target_assertion?.target_ref === target.target_ref
    || request.direct_waiters?.some(waiter => waiter.target_assertion?.target_ref === target.target_ref)
    || request.open_effect?.operation_binding.task_ref === target.target_ref
    || Boolean(target.target_run_ref && request.open_effect?.operation_binding.task_ref === target.target_run_ref));
  const openRequests = related.filter(request => request.status === "open" || request.status === "unsatisfied");
  const answered = related.filter(request => request.responses?.length);
  const blockerCode = ref(target.blocker?.code);
  const coordination = blockerCode === "target_coordination_required" || blockerCode === "target_semantic_change_required";
  // The caller supplies only the selected current scope observation. A worker
  // failure must still match this exact Target Run, never a historical result.
  const exactRuntimeTarget = !commit && runtimeStatus?.current_task?.kind === "target"
    && runtimeStatus.current_task.target_ref === target.target_ref && Boolean(target.target_run_ref)
    && runtimeStatus.current_task.run_ref === target.target_run_ref;
  const runtimePaused = exactRuntimeTarget && runtimeStatus?.state === "paused";
  const runtimeFailure = exactRuntimeTarget && runtimeStatus?.state === "failed"
    && runtimeStatus.health.checks.some(check => ["target_run_worker", "target_root_lifecycle"].includes(check.name) && check.status === "unavailable");
  const retrySummary = runtimeFailure && retry?.target_ref === target.target_ref && retry.run_ref === target.target_run_ref ? retry.summary : null;
  const execution = exactTargetExecution(target);
  const canonicalStatus = (target.canonical_status ?? target.status).toLowerCase();
  const isSemanticBarrier = !commit && canonicalStatus === "semantic_barrier";
  const technicalFailure = !commit && execution?.status === "failed" || Boolean(runtimeFailure) || !commit && !isSemanticBarrier && (canonicalStatus === "technical_blocker" || Boolean(blockerCode && !coordination && !blockerCode.startsWith("target_high_risk_authorization")));
  const result = commit ? null : "研究结果尚未接纳";
  const acceptance = "研究记录已接纳";
  const summary = runtimePaused ? "研究已暂停，保留 Target 记录" : retrySummary || (runtimeFailure ? "Target 推进受阻" : openRequests.length ? "有待人类答复的求助" : technicalFailure ? "技术执行受阻" : coordination ? "等待研究调整" : isSemanticBarrier ? "遇到科学障碍，等待研究调整" : commit ? acceptance : (execution?.status === "running" && executionConfirmed !== false || target.current_execution === undefined && executionConfirmed === true) ? "Target 正在开展工作" : execution?.status === "stopped" ? "Target 执行已停止，研究结果尚未接纳" : execution?.status === "completed" ? "Target 执行已结束，研究结果尚未接纳" : canonicalStatus === "cancelled" ? "Target 已取消" : canonicalStatus === "running" ? "Target 执行状态待确认" : "等待研究工作接续");
  const resultAsset = sourceIdentity(measurement.result_asset);
  const artifactRefs = [...new Set([...refs(measurement.checkpoint_refs), ...records(manifest.entries).map(item => ref(record(item.binding).version_ref)).filter((item): item is string => Boolean(item)), ...refs([resultAsset.version_ref])])];
  const readableAssets = [...new Map([
    ...(ref(resultAsset.version_ref) ? [{ versionRef: String(resultAsset.version_ref), label: "读取结果原文" }] : []),
    ...notes.filter(note => ref(note.version_ref)).map(note => ({ versionRef: String(note.version_ref), label: "读取交接说明" })),
    ...records(manifest.entries).filter(item => ref(record(item.binding).version_ref)).map(item => ({ versionRef: String(record(item.binding).version_ref), label: "读取产物" })),
  ].map(item => [item.versionRef, item])).values()];
  return {
    summary, result, technicalFailure, pendingEvaluation, failedRuns, failedAttempts, runRefs, attemptRefs, artifactRefs, notes, inputs, readableAssets,
    facts: [
      { label: "输入", text: refs(inputs.input_refs).length ? `${refs(inputs.input_refs).length} 项精确输入已绑定` : `${target.dependency_refs.length} 项上游依赖 · 资产见执行记录` },
      { label: "实际执行", text: runRefs.length ? `${runRefs.length} 项方法执行已记录${failedRuns ? ` · ${failedRuns} 项执行失败` : ""}` : target.target_run_ref ? "Target 工作已建立 · 方法执行待记录" : "尚未建立执行" },
      { label: "产物", text: artifactRefs.length ? `${artifactRefs.length} 项已记录资产引用` : manifest.manifest_ref ? "已有精确产物清单 · 可按引用读取" : "尚无可确认的产物清单" },
      { label: "评价", text: evaluation },
      { label: "接纳", text: commit ? acceptance : "尚未接纳研究结果" },
      { label: "交接", text: notes.length ? `${notes.length} 项版本化交接说明` : commit ? "结果与精确来源可供后续读取" : "工作记录中保留尝试与未决事项" },
      { label: "求助", text: openRequests.length ? `${openRequests.length} 项待人类答复 · 独立工作可继续` : answered.length ? `${answered.length} 项已有人类回复 · 见协作记录` : "当前未显示关联的待答复请求" },
    ],
    sources: { target_ref: target.target_ref, target_run_ref: target.target_run_ref, target_spec_hash: target.spec_hash, dependency_refs: target.dependency_refs,
      input_bindings: inputs, root_measurement: { ...sourceIdentity(measurement), formal_entities: inventory.map(sourceIdentity) }, variant_run_refs: runRefs, evaluation_attempt_refs: attemptRefs, result_asset: resultAsset, artifact_refs: artifactRefs,
      manifest: { ...sourceIdentity(manifest), entries: records(manifest.entries).map(entry => ({ ...sourceIdentity(entry), binding: sourceIdentity(entry.binding) })) },
      research_notes: notes, commit_ref: commit?.commit_ref, closure_hash: commit?.closure_hash,
      human_requests: related.map(request => ({ request_ref: request.request_ref, status: request.status, obligation: request.obligation, responses: records(request.responses).map(sourceIdentity) })) },
  };
}
