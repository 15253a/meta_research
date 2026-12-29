import * as React from "react";
import {
  ChevronDown,
  ChevronRight,
  Crosshair,
  ExternalLink,
  FileText,
  History,
  Info,
  PanelLeftClose,
  RefreshCw,
  Sparkles,
  Terminal,
} from "lucide-react";
import type { PublicSnapshot, ResearchLibraryItem } from "@/api";
import type {
  OverviewCycle,
  OverviewStage,
  ResearchOverviewData,
} from "@/researchOverviewApi";
import type { RuntimeStatus } from "@/runtimeStatusApi";
import {
  mergeOverviewTimelineTargets,
  targetResearchFacts,
  type MergedTimelineTarget,
  type OverviewTargetMetricRow,
} from "@/targetResearchFacts";
import { rootSessionStatusUncertain } from "@/rootSessionObservation";
import type { TimelineQuest } from "@/timelineHistoryApi";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import { Badge, Button } from "@/design-system/ui";
import {
  BUNDLE_ESCALATION_TONE,
  BundleDistributionBar,
  formatBundleCountParts,
  MetaTrace,
  STAGE_META,
  STAGE_ORDER,
  SUMMARY_KIND_META,
  TARGET_STATUS_META,
  type StageKey,
  type SummaryKind,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  currentStageStatus,
  cycleOrdinalLabel,
  describeEscalationKindZh,
  isCycleReassessmentActive,
  rootSessionStatusLabel,
  STAGE_LABELS_ZH,
  type RootConversationsModel,
} from "./overviewHelpers";

export type ResearchTimelinePaneProps = {
  questRef: string | null;
  liveQuestRef: string | null;
  snapshot: PublicSnapshot | null;
  status: RuntimeStatus | null;
  overview: ResearchOverviewData | null;
  overviewLoading: boolean;
  overviewError: string | null;
  summaryNodes: Record<string, TimelineSummaryNode>;
  summaryError: boolean;
  summaryObservedAt: number;
  historicalQuests: readonly TimelineQuest[];
  historicalQuestsLoading: boolean;
  historicalQuestsError: boolean;
  historyQuestions: readonly ResearchLibraryItem[];
  historyQuestionsLoading: boolean;
  historyQuestionsError: boolean;
  roots: RootConversationsModel;
  onSelectQuestRef: (questRef: string | null) => void;
  onReturnToCurrent: () => void;
  onSelectTimelineStage: (
    stage: StageKey,
    cycleRef: string,
    questionRef: string,
    sessionRef: string | null,
  ) => void;
  onSelectTimelineTarget: (
    targetRef: string,
    cycleRef: string,
    questionRef: string,
    sessionRef: string | null,
    runRef: string | null,
  ) => void;
  onOpenTargetLogs?: (targetRef: string) => void;
  onInspectStageResult: (cycleRef: string, stage: OverviewStage, epoch: number | null) => void;
  onInspectQuestionOverview: (questionRef: string, title: string) => void;
  onRetry: () => void;
  onHidePane?: () => void;
};

type QuestionGroup = {
  key: string;
  questionRef: string;
  ordinal: number;
  revisit: boolean;
  cycles: OverviewCycle[];
};

const ACCEPTED_STATUS_LABELS: Record<string, string> = {
  accepted: "结果已接纳",
  report_accepted: "报告已接纳",
  skipped: "本轮已跳过",
  unavailable: "结果暂不可用",
};

const LIFECYCLE_LABELS: Record<string, string> = {
  retired: "已退役",
  superseded: "已由新问题接续",
  completed: "已完成",
  closed: "已关闭",
  active: "进行中",
};

function renderSummaryKindTag(
  summaryKind: SummaryKind | undefined,
  reassessmentPending?: boolean,
  stale?: boolean,
) {
  const kind: SummaryKind = summaryKind ?? "process";
  const meta = SUMMARY_KIND_META[kind];
  if (reassessmentPending) {
    return (
      <span className="inline-flex items-center rounded-full border border-mr-caution-border bg-mr-caution-bg/70 px-2 py-0 text-[12px] leading-[1.45] font-medium text-mr-caution-fg">
        {kind === "accepted_conclusion" ? "历史结论 · 重评中" : `${meta.label} · 重评中`}
      </span>
    );
  }
  if (kind === "accepted_conclusion" && stale) {
    return (
      <span className="inline-flex items-center rounded-full border border-mr-border bg-mr-surface-subtle px-2 py-0 text-[12px] leading-[1.45] font-medium text-mr-ink-secondary">
        历史结论 · 待更新
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full border border-mr-divider bg-mr-surface-subtle px-2 py-0 text-[12px] leading-[1.45] font-medium text-mr-ink-muted">
      {meta.label}
    </span>
  );
}

/**
 * Target exact metrics + qualitative fallback + semantic/pending/technical status callout.
 * Strictly enforces:
 * - `pending` (auth/coordination) -> neutral callout (`data-status="pending"`), ZERO red blocker
 * - `semantic_barrier` -> neutral lavender-plum callout (`科学障碍说明`), ZERO red blocker
 * - `technical_blocker` -> red blocker (`执行遇阻说明`)
 * - Exact trailing-zero `value_text` preserved verbatim
 * - Honest truncation notice: `共 {total} 条运行记录，已载入 {loaded} 条，当前展示 {visible} 条`
 * - Qualitative fallback (`summary || notes`) when `metricsRows` is empty
 */
function TimelineTargetEvidence({
  target,
  liveFactSummary,
  onOpenLogs,
}: {
  target: MergedTimelineTarget;
  liveFactSummary: string | null;
  onOpenLogs?: (targetRef: string) => void;
}) {
  const [expanded, setExpanded] = React.useState(false);
  const rows: OverviewTargetMetricRow[] = target.metricsRows;
  const qualitativeFallback =
    rows.length === 0 && !target.researchNoteExcerpt
      ? target.summary || target.notes || liveFactSummary
      : null;

  const pendingConditionFallback =
    target.canonicalStatus === "pending" &&
    !target.blockerSummary &&
    ["等待高风险授权", "高风险授权已拒绝", "等待研究协调"].includes(target.status)
      ? target.status
      : null;
  const effectiveBlockerNote = target.blockerSummary ?? pendingConditionFallback;
  const hasContent =
    rows.length > 0 ||
    Boolean(target.researchNoteExcerpt) ||
    Boolean(effectiveBlockerNote) ||
    Boolean(qualitativeFallback) ||
    Boolean(target.researchNoteVersionRef) ||
    Boolean(target.resultAssetVersionRef);

  if (!hasContent) return null;

  const visibleRows = expanded ? rows : rows.slice(0, 4);
  const hiddenCount = Math.max(0, rows.length - visibleRows.length);
  const backendTruncated = target.metricsRowsTotal > rows.length;
  const isTechnicalBlocker = target.canonicalStatus === "technical_blocker";
  const isSemanticBarrier = target.canonicalStatus === "semantic_barrier";
  const isCancelled = target.canonicalStatus === "cancelled";
  const isPending = target.canonicalStatus === "pending";

  const noteHref = target.researchNoteVersionRef
    ? `/api/v1/research-assets/${encodeURIComponent(target.researchNoteVersionRef)}/content${
        target.researchNoteEntryPath
          ? `?path=${encodeURIComponent(target.researchNoteEntryPath)}`
          : ""
      }`
    : null;
  const resultHref = target.resultAssetVersionRef
    ? `/api/v1/research-assets/${encodeURIComponent(target.resultAssetVersionRef)}/content`
    : null;

  return (
    <div
      data-testid="timeline-target-metrics"
      data-status={target.canonicalStatus}
      className="mt-1.5 space-y-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 text-[12px] min-w-0"
    >
      {/* Blocker / Barrier / Pending Callout */}
      {effectiveBlockerNote ? (
        isTechnicalBlocker ? (
          <p
            data-testid="timeline-target-technical-blocker"
            className="m-0 rounded-[8px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg/85 px-2.5 py-1.5 leading-[1.55] text-mr-blocker-fg"
          >
            <strong className="font-semibold">执行遇阻说明：</strong>
            <span>{effectiveBlockerNote}</span>
          </p>
        ) : (
          <p
            data-testid="timeline-target-neutral-callout"
            data-tone={isSemanticBarrier ? "semantic_barrier" : isCancelled ? "cancelled" : "neutral"}
            className={cn(
              "m-0 rounded-[8px] border-l-[3px] px-2.5 py-1.5 leading-[1.55]",
              isSemanticBarrier
                ? "border-l-mr-barrier-fg bg-mr-barrier-bg/80 text-mr-barrier-fg"
                : isPending
                  ? "border-l-mr-pending-fg bg-mr-pending-bg/80 text-mr-pending-fg"
                  : "border-l-mr-border-strong bg-mr-surface text-mr-ink-secondary",
            )}
          >
            <strong className="font-semibold">
              {isSemanticBarrier
                ? "科学障碍说明"
                : isCancelled
                  ? "取消说明"
                  : isPending
                    ? "等待说明"
                    : "状态说明"}
              ：
            </strong>
            <span>{effectiveBlockerNote}</span>
          </p>
        )
      ) : null}

      {/* Exact Verbatim Metrics Table */}
      {rows.length > 0 ? (
        <div className="space-y-1.5 min-w-0">
          <div className="overflow-x-auto rounded-[8px] border border-mr-divider bg-mr-surface">
            <table className="w-full border-collapse text-[12px] leading-[1.45] mr-tabular">
              <thead>
                <tr className="border-b border-mr-divider bg-mr-surface-subtle text-mr-ink-secondary">
                  <th scope="col" className="px-2.5 py-1.5 text-left font-semibold whitespace-nowrap">
                    方法 / 对照
                  </th>
                  <th scope="col" className="px-2.5 py-1.5 text-left font-semibold whitespace-nowrap">
                    精确指标
                  </th>
                  <th scope="col" className="px-2.5 py-1.5 text-right font-semibold whitespace-nowrap">
                    判定
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-mr-divider">
                {visibleRows.map((row, index) => (
                  <tr key={`${row.run_key ?? ""}:${row.attempt_key ?? index}`}>
                    <td
                      className="px-2.5 py-1.5 align-top font-medium text-mr-ink"
                      title={row.summary ?? undefined}
                    >
                      <div className="whitespace-nowrap">{row.method_label}</div>
                      {row.summary ? (
                        <div className="mt-0.5 max-w-[240px] whitespace-normal font-normal text-mr-ink-muted">
                          {row.summary}
                        </div>
                      ) : null}
                    </td>
                    <td className="px-2.5 py-1.5 align-top">
                      {row.metrics.length > 0 ? (
                        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 font-mono">
                          {row.metrics.map((m) => (
                            <span key={m.key} className="inline-flex items-baseline gap-1">
                              <span className="text-mr-ink-muted">{m.key}</span>
                              <code
                                data-metric-value={m.value_text}
                                className="rounded-[4px] bg-mr-surface-subtle px-1 py-0 font-semibold text-mr-ink"
                              >
                                {m.value_text}
                              </code>
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-mr-ink-muted">定性核查 · 无数值指标</span>
                      )}
                    </td>
                    <td className="px-2.5 py-1.5 align-top text-right whitespace-nowrap text-mr-ink-secondary">
                      {row.verdict ??
                        (row.evaluation_status === "measurement_accepted" ? "已验证" : "已记录")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {rows.length > 4 ? (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="text-[12px] font-medium text-mr-accent-fg-soft hover:underline cursor-pointer"
            >
              {expanded ? "收起指标明细" : `展开全部 ${rows.length} 条记录（还有 ${hiddenCount} 条）`}
            </button>
          ) : null}

          {backendTruncated ? (
            <p
              role="note"
              data-testid="timeline-metrics-truncated"
              className="m-0 text-[12px] text-mr-ink-muted mr-tabular"
            >
              共 {target.metricsRowsTotal} 条运行记录，已载入 {rows.length} 条，当前展示{" "}
              {visibleRows.length} 条；完整记录可查看下方原文。
            </p>
          ) : null}
        </div>
      ) : null}

      {/* Research Note Excerpt or Qualitative Fallback */}
      {target.researchNoteExcerpt ? (
        <p className="m-0 border-l-2 border-l-mr-accent-border pl-2.5 leading-[1.58] text-mr-ink-secondary">
          {target.researchNoteExcerpt}
        </p>
      ) : qualitativeFallback ? (
        <p
          data-testid="timeline-target-qualitative-fallback"
          className="m-0 border-l-2 border-l-mr-border-strong pl-2.5 leading-[1.58] text-mr-ink-secondary"
        >
          {qualitativeFallback}
        </p>
      ) : null}

      {/* Direct Asset Links + Run Log Trigger */}
      {noteHref || resultHref || (onOpenLogs && target.runRef) ? (
        <div className="flex flex-wrap items-center gap-3 pt-0.5 text-[12px]">
          {noteHref ? (
            <a
              href={noteHref}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-medium text-mr-accent-fg-soft hover:underline"
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看完整研究笔记</span>
            </a>
          ) : null}
          {resultHref ? (
            <a
              href={resultHref}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-medium text-mr-accent-fg-soft hover:underline"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看原始结果文件</span>
            </a>
          ) : null}
          {onOpenLogs && target.runRef ? (
            <button
              type="button"
              onClick={() => onOpenLogs(target.ref)}
              className="inline-flex items-center gap-1 font-medium text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer"
            >
              <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看运行日志</span>
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * C-position Chronological Research Recorder Timeline Pane:
 * - Preserves unique group keys `${cycle.question_ref}#${visitIndex}` for revisited questions
 * - Renders deterministic skeletons (`idea.no_viable`, `plan.bundle_disposition === "no_new_work_required"`,
 *   `bundle_summary.skipped`, Chinese escalation labels) alongside Recorder summaries
 * - Strictly separates `pending` (neutral), `semantic_barrier` (neutral lavender), and `technical_blocker` (red)
 */
export function ResearchTimelinePane({
  questRef,
  liveQuestRef,
  snapshot,
  status,
  overview,
  overviewLoading,
  overviewError,
  summaryNodes,
  summaryError,
  summaryObservedAt,
  historicalQuests,
  historicalQuestsLoading,
  historicalQuestsError,
  historyQuestions,
  historyQuestionsLoading,
  historyQuestionsError,
  roots,
  onSelectQuestRef,
  onReturnToCurrent,
  onSelectTimelineStage,
  onSelectTimelineTarget,
  onOpenTargetLogs,
  onInspectStageResult,
  onInspectQuestionOverview,
  onRetry,
  onHidePane,
}: ResearchTimelinePaneProps) {
  const isLiveQuest = Boolean(questRef && liveQuestRef && questRef === liveQuestRef);
  const foreground = snapshot?.research_control.foreground ?? null;
  const observedControl = roots.context.foreground ?? foreground;
  const paused =
    ["paused", "suspended"].includes(observedControl?.status ?? "") ||
    observedControl?.grant_status === "suspended" ||
    status?.state === "paused";

  const [milestonesOnly, setMilestonesOnly] = React.useState(false);
  const [openCycles, setOpenCycles] = React.useState<Record<string, boolean>>({});
  const [openBundlePanels, setOpenBundlePanels] = React.useState<Record<string, boolean>>({});
  const [openTargetDetails, setOpenTargetDetails] = React.useState<Record<string, boolean>>({});

  const currentCycleAnchorRef = React.useRef<HTMLDivElement | null>(null);
  const retainedOverviewRef = React.useRef<{ questRef: string | null; data: ResearchOverviewData } | null>(
    null,
  );
  if (overview && overview.quest_ref === questRef) {
    retainedOverviewRef.current = { questRef, data: overview };
  }
  const effectiveOverview =
    overview ?? (retainedOverviewRef.current?.questRef === questRef ? retainedOverviewRef.current.data : null);
  const cycles = effectiveOverview?.cycles ?? [];

  // Auto-open current cycle when first discovered without wiping user manual toggles.
  React.useEffect(() => {
    const activeCycleRef = isLiveQuest
      ? foreground?.cycle_ref ?? effectiveOverview?.cycle_ref ?? cycles.at(-1)?.cycle_ref
      : cycles.at(-1)?.cycle_ref;
    if (!activeCycleRef) return;
    setOpenCycles((prev) =>
      activeCycleRef in prev ? prev : { ...prev, [activeCycleRef]: true },
    );
  }, [questRef, isLiveQuest, foreground?.cycle_ref, effectiveOverview?.cycle_ref, cycles.length]);

  // Unique chronological grouping preserving consecutive question visits (`${question_ref}#${visitIndex}`).
  const groups = React.useMemo<QuestionGroup[]>(() => {
    const result: QuestionGroup[] = [];
    const questionOrdinals = new Map<string, number>();
    const questionVisits = new Map<string, number>();

    for (const cycle of cycles) {
      const previous = result.at(-1);
      if (previous?.questionRef === cycle.question_ref) {
        previous.cycles.push(cycle);
        continue;
      }
      const visitIndex = questionVisits.get(cycle.question_ref) ?? 0;
      questionVisits.set(cycle.question_ref, visitIndex + 1);
      const revisit = visitIndex > 0;
      if (!revisit) {
        questionOrdinals.set(cycle.question_ref, questionOrdinals.size + 1);
      }
      result.push({
        key: `${cycle.question_ref}#${visitIndex}`,
        questionRef: cycle.question_ref,
        ordinal: questionOrdinals.get(cycle.question_ref)!,
        revisit,
        cycles: [cycle],
      });
    }

    for (const item of historyQuestions) {
      const qRef = String(item.question_ref || item.ref || "");
      if (!qRef || questionOrdinals.has(qRef)) continue;
      questionOrdinals.set(qRef, questionOrdinals.size + 1);
      result.push({
        key: `${qRef}#0`,
        questionRef: qRef,
        ordinal: questionOrdinals.get(qRef)!,
        revisit: false,
        cycles: [],
      });
    }
    return result;
  }, [cycles, historyQuestions]);

  const questionMetaMap = React.useMemo(() => {
    const map = new Map<string, ResearchLibraryItem>();
    for (const item of historyQuestions) {
      const qRef = String(item.question_ref || item.ref || "");
      if (qRef) map.set(qRef, item);
    }
    return map;
  }, [historyQuestions]);

  const recordedNodesList = React.useMemo(() => Object.values(summaryNodes), [summaryNodes]);
  const sessionsUnavailable = Boolean(roots.error || roots.data?.limited || roots.context.stale);
  const sourcesObservedAtText =
    summaryObservedAt > 0
      ? new Date(summaryObservedAt * 1_000).toLocaleString("zh-CN", {
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        })
      : null;

  const handleLocateCurrent = () => {
    setMilestonesOnly(false);
    if (!isLiveQuest) {
      onSelectQuestRef(null);
    }
    const targetCycleRef = foreground?.cycle_ref ?? cycles.at(-1)?.cycle_ref;
    if (targetCycleRef) {
      setOpenCycles((prev) => ({ ...prev, [targetCycleRef]: true }));
    }
    onReturnToCurrent();
    window.requestAnimationFrame(() => {
      currentCycleAnchorRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  };

  const buildTargetsForCycle = (cycle: OverviewCycle, isCurrent: boolean): MergedTimelineTarget[] => {
    const bundle = isLiveQuest ? snapshot?.bundle_stage : null;
    const exact =
      Boolean(bundle) &&
      (bundle?.stage_run_request?.cycle_ref ?? bundle?.eligibility.cycle_ref) === cycle.cycle_ref &&
      (!bundle?.eligibility.question_ref || bundle.eligibility.question_ref === cycle.question_ref);

    return mergeOverviewTimelineTargets({
      overviewTargets: cycle.targets,
      liveGraphTargets: exact ? bundle?.target_graph.targets ?? [] : [],
      liveCommits: exact ? bundle?.target_commits ?? [] : [],
      sessions: roots.sessions,
      recordedNodes: recordedNodesList,
      cycleRef: cycle.cycle_ref,
      questionRef: cycle.question_ref,
      paused: isCurrent && paused,
      sessionsErrorOrStale: Boolean(roots.error || roots.context.stale),
      sessionsLimited: Boolean(roots.data?.limited),
      resolveSessionStatus: (session) => rootSessionStatusLabel(session),
      isSessionUncertain: (session) => rootSessionStatusUncertain(roots.data, session),
    });
  };

  const resolveLiveTargetFactSummary = (cycle: OverviewCycle, targetRef: string): string | null => {
    if (!isLiveQuest || !snapshot?.bundle_stage) return null;
    const bundle = snapshot.bundle_stage;
    const exact =
      (bundle.stage_run_request?.cycle_ref ?? bundle.eligibility.cycle_ref) === cycle.cycle_ref;
    if (!exact) return null;
    const liveTarget = bundle.target_graph.targets.find((t) => t.target_ref === targetRef);
    if (!liveTarget) return null;
    const commit = bundle.target_commits.find((c) => c.target_ref === targetRef);
    const reqs =
      snapshot.human_collaboration?.human_requests?.status === "ready"
        ? snapshot.human_collaboration.human_requests.items
        : [];
    return targetResearchFacts(liveTarget, commit, reqs, status).summary;
  };

  return (
    <aside
      aria-label="研究时间线"
      data-testid="pane-timeline"
      className="flex h-full min-h-0 flex-col rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Header + Controls */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <History className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
            <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
              研究时间线
            </h2>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => setMilestonesOnly((prev) => !prev)}
              aria-pressed={milestonesOnly}
              data-testid="timeline-milestones-filter"
              className={cn(
                "inline-flex h-7 items-center gap-1 rounded-[8px] border px-2 text-[12px] font-medium transition-colors cursor-pointer",
                milestonesOnly
                  ? "border-mr-accent-border bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                  : "border-transparent text-mr-ink-secondary hover:bg-mr-surface hover:text-mr-ink",
              )}
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              <span>只看 ★ 发现</span>
            </button>

            <button
              type="button"
              onClick={handleLocateCurrent}
              data-testid="timeline-locate-current"
              title="滚动定位到当前活跃轮次并回到当前执行"
              className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-mr-border bg-mr-surface px-2 text-[12px] font-medium text-mr-ink-secondary hover:border-mr-accent-border hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
            >
              <Crosshair className="h-3.5 w-3.5" aria-hidden="true" />
              <span>定位当前</span>
            </button>

            {onHidePane ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={onHidePane}
                aria-label="隐藏研究时间线"
                title="隐藏研究时间线"
                className="h-7 w-7 p-0"
              >
                <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
              </Button>
            ) : null}
          </div>
        </div>

        {/* Historical Quest Switcher */}
        <div className="flex items-center gap-2 min-w-0">
          <select
            aria-label="切换研究项目时间线"
            value={questRef ?? ""}
            onChange={(e) => {
              const next = e.target.value;
              onSelectQuestRef(!next || next === liveQuestRef ? null : next);
            }}
            className="h-8 flex-1 min-w-0 rounded-[9px] border border-mr-border bg-mr-surface px-2.5 text-[12px] text-mr-ink truncate"
          >
            {questRef && !historicalQuests.some((q) => q.quest_ref === questRef) ? (
              <option value={questRef}>
                {isLiveQuest
                  ? snapshot?.research_space.current_quest.goal?.trim() || questRef
                  : questRef}
              </option>
            ) : null}
            {historicalQuests.map((q) => (
              <option key={q.quest_ref} value={q.quest_ref}>
                {(q.goal || q.quest_ref).slice(0, 80)}
                {q.quest_ref === liveQuestRef ? " · 当前工作" : ""}
              </option>
            ))}
          </select>

          {sourcesObservedAtText ? (
            <span
              className="hidden xl:inline text-[12px] text-mr-ink-muted shrink-0 mr-tabular"
              title={`记录员最近扫描开始于 ${sourcesObservedAtText}`}
            >
              已同步
            </span>
          ) : null}
        </div>
      </header>

      {/* Scrollable Body */}
      <div className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3">
        {(historicalQuestsError || historyQuestionsError || overviewError || summaryError) ? (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
          >
            <span>
              {overviewError
                ? "时间线更新暂不可用，以下保留已读取记录。"
                : summaryError
                  ? "记录员摘要暂不可用，保留既有总结与确定性事实。"
                  : "部分历史项目或问题列表读取受限，列表可能不完整。"}
            </span>
            <Button variant="outline" size="sm" className="h-7 px-2" onClick={onRetry}>
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
              <span>重新读取</span>
            </Button>
          </div>
        ) : null}

        {sessionsUnavailable ? (
          <p role="status" className="m-0 text-[12px] text-mr-ink-muted">
            部分工作会话暂不可确认，以下保留已读取记录。
          </p>
        ) : null}

        {!effectiveOverview && overviewLoading ? (
          <p role="status" className="m-0 py-6 text-center text-[13px] text-mr-ink-muted">
            正在读取研究时间线…
          </p>
        ) : !effectiveOverview && overviewError ? (
          <div className="py-6 text-center space-y-2">
            <p className="m-0 text-[13px] text-mr-ink-secondary">研究时间线暂不可用。</p>
            <Button variant="outline" size="sm" onClick={onRetry}>
              重新读取
            </Button>
          </div>
        ) : groups.length === 0 ? (
          <p className="m-0 py-6 text-center text-[13px] text-mr-ink-muted">
            {historicalQuestsLoading || historyQuestionsLoading
              ? "正在读取正式问题与轮次…"
              : "尚无正式问题或轮次记录。"}
          </p>
        ) : (
          <div className="space-y-5">
            {groups.map((group) => {
              const isActiveGroup =
                isLiveQuest &&
                group.cycles.some((c) => c.cycle_ref === foreground?.cycle_ref);
              const qItem = questionMetaMap.get(group.questionRef);
              const qTitle =
                String(qItem?.name || qItem?.label || "").trim() ||
                (group.questionRef === snapshot?.research_space.current_question?.question_ref
                  ? snapshot.research_space.current_question.title || ""
                  : "") ||
                `研究问题 ${group.ordinal}`;
              const lifecycle = typeof qItem?.status === "string" ? qItem.status : null;
              const lifecycleLabel = lifecycle ? LIFECYCLE_LABELS[lifecycle] ?? lifecycle : null;
              const qNode = summaryNodes[`question:${group.questionRef}`];
              const qStale = Boolean(
                qNode?.source_hash && qNode.source_hash !== qNode.summarized_source_hash,
              );

              return (
                <section
                  key={group.key}
                  data-timeline-level="question"
                  data-question-ref={group.questionRef}
                  data-group-key={group.key}
                  data-current={isActiveGroup ? "true" : "false"}
                  className="space-y-3 min-w-0"
                >
                  {/* Question Header */}
                  <div className="border-b border-mr-divider pb-2.5 space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono text-[12px] font-semibold text-mr-ink-muted mr-tabular">
                          问题 {group.ordinal}
                        </span>
                        {isActiveGroup ? (
                          <Badge tone="accent">
                            当前问题{group.revisit ? " · 再次进入" : ""}
                          </Badge>
                        ) : group.revisit ? (
                          <Badge tone="neutral">继续研究</Badge>
                        ) : null}
                        {lifecycle && lifecycle !== "active" && lifecycleLabel ? (
                          <Badge tone="cancelled">{lifecycleLabel}</Badge>
                        ) : null}
                      </div>
                      {qNode?.summary
                        ? renderSummaryKindTag(
                            qNode.summary_kind,
                            qNode.reassessment_pending,
                            qStale,
                          )
                        : null}
                    </div>

                    <button
                      type="button"
                      onClick={() => onInspectQuestionOverview(group.questionRef, qTitle)}
                      className="text-left text-[13.5px] leading-[1.45] font-semibold text-mr-ink hover:text-mr-accent-fg-soft transition-colors cursor-pointer break-words"
                    >
                      {qTitle}
                    </button>

                    {qNode?.summary ? (
                      <p className="m-0 text-[13px] leading-[1.62] text-mr-ink-secondary">
                        {qNode.summary}
                      </p>
                    ) : !group.cycles.length ? (
                      <p className="m-0 text-[12px] text-mr-ink-muted">
                        {typeof qItem?.summary === "string" && qItem.summary.trim()
                          ? qItem.summary
                          : "正式问题已建立，尚未开始首轮研究。"}
                      </p>
                    ) : null}
                  </div>

                  {/* Single 2px Continuous Vertical Spine for Cycles */}
                  {group.cycles.length > 0 ? (
                    <div
                      data-testid="timeline-spine"
                      className="relative pl-6 space-y-4 before:content-[''] before:absolute before:left-[6px] before:top-2 before:bottom-3 before:w-[2px] before:bg-mr-border"
                    >
                      {group.cycles.map((cycle) => {
                        const isCurrentCycle =
                          isLiveQuest && cycle.cycle_ref === foreground?.cycle_ref;
                        const cNode = summaryNodes[`cycle:${cycle.cycle_ref}`];
                        const cycleReassessing = isCycleReassessmentActive(
                          isLiveQuest ? foreground : null,
                          cycle,
                          cNode,
                        );
                        const cStale = Boolean(
                          cNode?.source_hash && cNode.source_hash !== cNode.summarized_source_hash,
                        );
                        const cOpen = openCycles[cycle.cycle_ref] ?? isCurrentCycle;
                        const targets = buildTargetsForCycle(cycle, isCurrentCycle);

                        const cycleHasMilestone =
                          Boolean(cNode?.milestone) ||
                          STAGE_ORDER.some((st) =>
                            Boolean(summaryNodes[`stage:${cycle.cycle_ref}:${st}`]?.milestone),
                          );
                        if (milestonesOnly && !cycleHasMilestone) {
                          return null;
                        }

                        return (
                          <div
                            key={cycle.cycle_ref}
                            ref={isCurrentCycle ? currentCycleAnchorRef : undefined}
                            data-timeline-level="cycle"
                            data-cycle-ref={cycle.cycle_ref}
                            data-current={isCurrentCycle ? "true" : "false"}
                            className="relative space-y-2 min-w-0"
                          >
                            {isCurrentCycle ? (
                              <span
                                aria-hidden="true"
                                className="absolute -left-[24px] top-[3px] h-3.5 w-3.5 rounded-full bg-mr-accent ring-4 ring-mr-accent-soft"
                              />
                            ) : (
                              <span
                                aria-hidden="true"
                                className="absolute -left-[23px] top-[4px] h-3 w-3 rounded-full bg-[#3E4A61] ring-4 ring-mr-surface"
                              />
                            )}

                            {/* Cycle Toggle Header */}
                            <div className="space-y-1.5 min-w-0">
                              <button
                                type="button"
                                onClick={() =>
                                  setOpenCycles((prev) => ({
                                    ...prev,
                                    [cycle.cycle_ref]: !cOpen,
                                  }))
                                }
                                aria-expanded={cOpen}
                                data-testid={`cycle-toggle-${cycle.cycle_ref}`}
                                className="flex w-full items-center justify-between gap-2 rounded-[7px] py-0.5 text-left hover:bg-mr-surface-subtle transition-colors cursor-pointer min-w-0"
                              >
                                <span className="flex flex-wrap items-center gap-1.5 min-w-0">
                                  <span
                                    className={cn(
                                      "font-mono text-[12px] font-semibold mr-tabular shrink-0",
                                      isCurrentCycle
                                        ? "text-mr-accent-fg-soft"
                                        : "text-mr-ink-secondary",
                                    )}
                                  >
                                    {cycle.ordinal ? `C${cycle.ordinal}` : "轮次"}
                                  </span>
                                  <span className="text-[12px] font-semibold text-mr-ink-secondary truncate">
                                    {cycleOrdinalLabel(cycle.ordinal)}
                                    {isCurrentCycle ? " · 当前轮" : ""}
                                  </span>
                                  {cNode?.summary
                                    ? renderSummaryKindTag(
                                        cNode.summary_kind,
                                        cycleReassessing,
                                        cStale,
                                      )
                                    : null}
                                  {cNode?.milestone ? (
                                    <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-mr-accent-fg-soft">
                                      <MetaTrace variant="milestone" className="h-3 w-3" />
                                      <span>★ 重要发现</span>
                                    </span>
                                  ) : null}
                                </span>

                                <span className="inline-flex items-center gap-1 text-[12px] text-mr-ink-muted shrink-0">
                                  <span>{cOpen ? "收起" : "展开 4 阶段"}</span>
                                  {cOpen ? (
                                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                  ) : (
                                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                                  )}
                                </span>
                              </button>

                              {!cOpen && (cNode?.summary || cycle.reasoning?.essence) ? (
                                <p className="m-0 text-[13.5px] leading-[1.65] text-mr-ink">
                                  {cNode?.summary || cycle.reasoning?.essence}
                                </p>
                              ) : null}
                            </div>

                            {/* Stages Mounted Along the Vertical Spine */}
                            {cOpen ? (
                              <div className="pt-1 space-y-3 min-w-0">
                                {STAGE_ORDER.map((stage) => {
                                  const meta = STAGE_META[stage];
                                  const artifacts = [...(cycle.stages[stage] ?? [])].sort(
                                    (a, b) => a.epoch - b.epoch,
                                  );
                                  const latest = artifacts.at(-1) ?? null;
                                  const liveStatus =
                                    isLiveQuest &&
                                    isCurrentCycle &&
                                    foreground?.stage.toLowerCase() === stage
                                      ? currentStageStatus(stage, snapshot, status, roots)
                                      : null;
                                  const stageRunning = liveStatus?.state === "running";
                                  const stageBlocked = liveStatus?.state === "blocked";
                                  const stageNode = summaryNodes[`stage:${cycle.cycle_ref}:${stage}`];
                                  const stageKey = `${cycle.cycle_ref}:${stage}`;
                                  const isStageSelected =
                                    roots.selectedTimelineKind === "stage" &&
                                    roots.selectedCycleRef === cycle.cycle_ref &&
                                    roots.selectedStage === stage;

                                  if (milestonesOnly && !stageNode?.milestone) {
                                    return null;
                                  }

                                  const bundleSummary = stage === "bundle" ? cycle.bundle_summary : null;
                                  const bundlePanelOpen = openBundlePanels[stageKey] ?? true;
                                  const countParts = bundleSummary
                                    ? formatBundleCountParts(bundleSummary.counts)
                                    : [];
                                  const escKindLabel = describeEscalationKindZh(
                                    bundleSummary?.escalation?.kind,
                                  );

                                  return (
                                    <div
                                      key={stageKey}
                                      data-timeline-level="stage"
                                      data-timeline-stage={stage}
                                      data-blocked={stageBlocked ? "true" : undefined}
                                      className="relative space-y-1.5 min-w-0"
                                    >
                                      {/* Stage Spine Dot */}
                                      {stageRunning ? (
                                        <span
                                          aria-hidden="true"
                                          className="absolute -left-[22px] top-[7px] h-2.5 w-2.5 rounded-full bg-mr-accent ring-4 ring-mr-accent-soft"
                                        />
                                      ) : stageBlocked ? (
                                        <span
                                          aria-hidden="true"
                                          className="absolute -left-[22px] top-[7px] h-2.5 w-2.5 rounded-full bg-[#9E2F2B] ring-4 ring-mr-blocker-bg"
                                        />
                                      ) : latest ? (
                                        <span
                                          aria-hidden="true"
                                          className="absolute -left-[21px] top-[8px] h-2 w-2 rounded-full bg-[#525E75] ring-3 ring-mr-surface"
                                        />
                                      ) : (
                                        <span
                                          aria-hidden="true"
                                          className="absolute -left-[21px] top-[8px] h-2 w-2 rounded-full border-[1.5px] border-mr-border-strong bg-mr-surface"
                                        />
                                      )}

                                      {/* Stage Header Row */}
                                      <div
                                        className={cn(
                                          "flex items-center justify-between gap-1.5 rounded-[7px] px-1.5 py-0.5 -ml-1.5 transition-colors min-w-0",
                                          isStageSelected
                                            ? "bg-mr-accent-soft/50"
                                            : "hover:bg-mr-surface-subtle",
                                        )}
                                      >
                                        <button
                                          type="button"
                                          aria-label={`查看${STAGE_LABELS_ZH[stage]}输出`}
                                          aria-pressed={isStageSelected}
                                          onClick={() =>
                                            onSelectTimelineStage(
                                              stage,
                                              cycle.cycle_ref,
                                              cycle.question_ref,
                                              cycle.stage_sessions?.[stage] ?? null,
                                            )
                                          }
                                          className="flex flex-1 items-center gap-1.5 min-w-0 text-left cursor-pointer"
                                        >
                                          <span className="font-mono text-[12px] font-medium text-mr-ink-muted shrink-0">
                                            {meta.index}
                                          </span>
                                          <span
                                            className={cn(
                                              "text-[12px] font-semibold truncate",
                                              stageRunning || isStageSelected
                                                ? "text-mr-ink"
                                                : "text-mr-ink-secondary",
                                            )}
                                          >
                                            {meta.englishName} · {meta.label}
                                          </span>
                                          <span
                                            className={cn(
                                              "text-[12px] shrink-0",
                                              stageRunning
                                                ? "font-semibold text-mr-accent-fg-soft"
                                                : stageBlocked
                                                  ? "font-semibold text-mr-blocker-fg"
                                                  : "text-mr-ink-muted",
                                            )}
                                          >
                                            {liveStatus
                                              ? stageBlocked
                                                ? "推进受阻"
                                                : liveStatus.label
                                              : latest
                                                ? ACCEPTED_STATUS_LABELS[latest.status] ?? latest.status
                                                : "尚无记录"}
                                          </span>
                                          {stageNode?.milestone ? (
                                            <span
                                              title="阶段里程碑发现"
                                              className="text-[12px] font-semibold text-mr-accent-fg-soft shrink-0"
                                            >
                                              ★
                                            </span>
                                          ) : null}
                                        </button>

                                        <button
                                          type="button"
                                          onClick={() =>
                                            onInspectStageResult(
                                              cycle.cycle_ref,
                                              stage,
                                              latest?.epoch ?? null,
                                            )
                                          }
                                          aria-label={`查看${STAGE_LABELS_ZH[stage]}结果与历史`}
                                          title="查看正式结果与历史"
                                          className="inline-flex items-center gap-1 rounded-[7px] px-1.5 py-0.5 text-[12px] font-medium text-mr-ink-muted hover:bg-mr-surface hover:text-mr-ink transition-colors cursor-pointer shrink-0"
                                        >
                                          <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                                          <span>结果</span>
                                        </button>
                                      </div>

                                      {/* Recorder Narrative Summary */}
                                      {stageNode?.summary ? (
                                        <p className="m-0 text-[13.5px] leading-[1.64] text-mr-ink">
                                          {stageNode.summary}
                                        </p>
                                      ) : null}

                                      {/* Idea Deterministic Skeleton (incl. explicit idea.no_viable card!) */}
                                      {stage === "idea" && cycle.idea ? (
                                        cycle.idea.no_viable ? (
                                          <div
                                            data-testid="timeline-idea-no-viable"
                                            className="rounded-[10px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg/85 px-3 py-2 text-[12px] leading-[1.55] space-y-1"
                                          >
                                            <div className="font-semibold text-mr-caution-fg">
                                              当前前提下暂无可行路线，已转交研究判断审视方向
                                            </div>
                                            {cycle.idea.no_viable.summary ? (
                                              <p className="m-0 text-mr-ink">
                                                {cycle.idea.no_viable.summary}
                                              </p>
                                            ) : null}
                                            {cycle.idea.no_viable.considered &&
                                            cycle.idea.no_viable.considered.length > 0 ? (
                                              <ul className="m-0 pl-4 list-disc space-y-0.5 text-mr-ink-secondary">
                                                {cycle.idea.no_viable.considered.map((c, idx) => (
                                                  <li key={idx}>
                                                    {c.approach ? (
                                                      <strong className="text-mr-ink">{c.approach}：</strong>
                                                    ) : null}
                                                    {c.why_unviable}
                                                  </li>
                                                ))}
                                              </ul>
                                            ) : null}
                                          </div>
                                        ) : cycle.idea.candidates.length > 0 ? (
                                          <div
                                            data-testid="timeline-idea-skeleton"
                                            className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px] leading-[1.55]"
                                          >
                                            <ul className="m-0 pl-4 list-disc space-y-1 text-mr-ink-secondary">
                                              {cycle.idea.candidates.slice(0, 4).map((cand, idx) => (
                                                <li key={cand.key ?? idx}>
                                                  <strong className="font-semibold text-mr-ink">
                                                    {cand.title}
                                                  </strong>
                                                  {cand.summary ? `：${cand.summary}` : ""}
                                                </li>
                                              ))}
                                            </ul>
                                            {cycle.idea.candidates.length > 4 ? (
                                              <p className="m-0 mt-1 text-mr-ink-muted">
                                                另有 {cycle.idea.candidates.length - 4} 条候选路线，可点击「结果」查看全文。
                                              </p>
                                            ) : null}
                                          </div>
                                        ) : null
                                      ) : null}

                                      {/* Plan Deterministic Skeleton (incl. explicit no_new_work_required card!) */}
                                      {stage === "plan" && cycle.plan ? (
                                        cycle.plan.bundle_disposition === "no_new_work_required" ? (
                                          <div
                                            data-testid="timeline-plan-no-new-work"
                                            className="flex items-start gap-2 rounded-[10px] border-l-[3px] border-l-mr-stage-plan-glow bg-mr-stage-plan-soft px-3 py-2 text-[12px] leading-[1.55] text-mr-ink-secondary"
                                          >
                                            <Info
                                              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-mr-stage-plan"
                                              aria-hidden="true"
                                            />
                                            <span>
                                              本轮计划判定无需新增工作，直接进入研究判断；这不表示研究问题已完成。
                                            </span>
                                          </div>
                                        ) : cycle.plan.work_briefs.length > 0 ? (
                                          <div
                                            data-testid="timeline-plan-skeleton"
                                            className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px] leading-[1.55]"
                                          >
                                            <ul className="m-0 pl-4 list-disc space-y-1 text-mr-ink-secondary">
                                              {cycle.plan.work_briefs.slice(0, 5).map((wb, idx) => (
                                                <li key={`${wb.key}-${idx}`}>
                                                  <strong className="font-semibold text-mr-ink">
                                                    {wb.title}
                                                  </strong>
                                                  {wb.metric_keys?.length ? (
                                                    <span className="ml-1.5 font-mono text-mr-ink-muted">
                                                      指标：{wb.metric_keys.join(" / ")}
                                                    </span>
                                                  ) : null}
                                                </li>
                                              ))}
                                            </ul>
                                            {cycle.plan.work_briefs.length > 5 ? (
                                              <p className="m-0 mt-1 text-mr-ink-muted">
                                                另有 {cycle.plan.work_briefs.length - 5} 项计划工作，可点击「结果」查看。
                                              </p>
                                            ) : null}
                                          </div>
                                        ) : null
                                      ) : null}

                                      {/* Bundle Deterministic Skeleton (skipped, 4+2 distribution, neutral escalation, targets) */}
                                      {stage === "bundle" ? (
                                        <div className="space-y-2 min-w-0">
                                          {bundleSummary?.skipped ? (
                                            <div
                                              data-testid="timeline-bundle-skipped"
                                              className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2 text-[12px] text-mr-ink-secondary"
                                            >
                                              <Badge tone="neutral">本轮无需新增工作</Badge>
                                              <span className="ml-2">
                                                已跳过执行阶段，直接交由研究判断综合已有证据。
                                              </span>
                                            </div>
                                          ) : null}

                                          {bundleSummary?.escalation ? (
                                            <div
                                              data-testid="bundle-escalation-notice"
                                              data-tone="neutral"
                                              className="rounded-[10px] border-l-[3px] border-l-mr-escalation-fg bg-mr-escalation-bg/80 px-3 py-2 text-[12px] leading-[1.55] text-mr-escalation-fg space-y-1"
                                            >
                                              <div className="flex flex-wrap items-center gap-1.5">
                                                <Badge tone={BUNDLE_ESCALATION_TONE}>
                                                  需要上层协调（非失败）
                                                </Badge>
                                                {escKindLabel ? (
                                                  <strong className="font-semibold">
                                                    {escKindLabel}
                                                  </strong>
                                                ) : null}
                                              </div>
                                              {bundleSummary.escalation.reason ? (
                                                <p className="m-0 font-medium text-mr-ink">
                                                  {bundleSummary.escalation.reason}
                                                </p>
                                              ) : null}
                                              {bundleSummary.escalation.details ? (
                                                <p className="m-0 text-mr-ink-secondary">
                                                  {bundleSummary.escalation.details}
                                                </p>
                                              ) : null}
                                              {bundleSummary.escalation.suggested_changes ? (
                                                <p className="m-0 text-mr-escalation-fg">
                                                  建议调整：{bundleSummary.escalation.suggested_changes}
                                                </p>
                                              ) : null}
                                            </div>
                                          ) : null}

                                          {bundleSummary &&
                                          !bundleSummary.skipped &&
                                          (bundleSummary.total > 0 || targets.length > 0) ? (
                                            <div className="space-y-1.5 min-w-0">
                                              <button
                                                type="button"
                                                onClick={() =>
                                                  setOpenBundlePanels((prev) => ({
                                                    ...prev,
                                                    [stageKey]: !bundlePanelOpen,
                                                  }))
                                                }
                                                aria-expanded={bundlePanelOpen}
                                                className="flex w-full items-center gap-1.5 rounded-[7px] py-0.5 text-left text-[12px] text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer mr-tabular"
                                              >
                                                {bundlePanelOpen ? (
                                                  <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                                                ) : (
                                                  <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                                                )}
                                                <span className="truncate">
                                                  <strong className="font-semibold text-mr-ink">
                                                    共 {Math.max(bundleSummary.total, targets.length)} 项任务
                                                  </strong>
                                                  {countParts.length > 0
                                                    ? ` · ${countParts
                                                        .map((p) => `${p.count} ${p.meta.shortLabel}`)
                                                        .join(" · ")}`
                                                    : ""}
                                                </span>
                                              </button>

                                              {bundlePanelOpen ? (
                                                <div className="space-y-2 border-l-2 border-l-mr-divider pl-2.5 min-w-0">
                                                  {bundleSummary.total > 0 ? (
                                                    <BundleDistributionBar
                                                      total={bundleSummary.total}
                                                      counts={bundleSummary.counts}
                                                    />
                                                  ) : null}

                                                  {targets.length > 0 ? (
                                                    <ul className="m-0 p-0 list-none space-y-2">
                                                      {targets.map((target) => {
                                                        const tMeta =
                                                          TARGET_STATUS_META[target.canonicalStatus];
                                                        const tNode =
                                                          summaryNodes[
                                                            `target:${cycle.cycle_ref}:${target.ref}`
                                                          ];
                                                        const tSelected =
                                                          roots.selectedTimelineKind === "target" &&
                                                          roots.selectedCycleRef === cycle.cycle_ref &&
                                                          roots.selectedTargetRef === target.ref;
                                                        const detailKey = `${stageKey}:${target.ref}`;
                                                        const isExpanded =
                                                          openTargetDetails[detailKey] ?? true;

                                                        return (
                                                          <li
                                                            key={target.ref}
                                                            data-target-ref={target.ref}
                                                            data-status={target.canonicalStatus}
                                                            data-executing={
                                                              target.executing ? "true" : "false"
                                                            }
                                                            data-blocked={
                                                              target.blocked ? "true" : undefined
                                                            }
                                                            className="min-w-0"
                                                          >
                                                            <div
                                                              className={cn(
                                                                "flex items-center gap-1.5 rounded-[8px] px-1.5 py-1 transition-colors",
                                                                tSelected
                                                                  ? "bg-mr-accent-soft/55"
                                                                  : "hover:bg-mr-surface-subtle",
                                                              )}
                                                            >
                                                              <button
                                                                type="button"
                                                                onClick={() =>
                                                                  setOpenTargetDetails((prev) => ({
                                                                    ...prev,
                                                                    [detailKey]: !isExpanded,
                                                                  }))
                                                                }
                                                                aria-expanded={isExpanded}
                                                                aria-label={`展开或折叠 ${target.label} 指标与说明`}
                                                                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-[5px] text-mr-ink-muted hover:bg-mr-surface-muted cursor-pointer"
                                                              >
                                                                {isExpanded ? (
                                                                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                                                ) : (
                                                                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                                                                )}
                                                              </button>

                                                              <button
                                                                type="button"
                                                                aria-pressed={tSelected}
                                                                onClick={() =>
                                                                  onSelectTimelineTarget(
                                                                    target.ref,
                                                                    cycle.cycle_ref,
                                                                    cycle.question_ref,
                                                                    target.sessionRef,
                                                                    target.runRef,
                                                                  )
                                                                }
                                                                className="flex-1 text-left text-[12px] font-semibold text-mr-ink hover:text-mr-accent-fg-soft truncate cursor-pointer min-w-0"
                                                              >
                                                                {target.label}
                                                              </button>

                                                              <Badge
                                                                tone={tMeta.tone}
                                                                dot
                                                                data-status={target.canonicalStatus}
                                                                className="shrink-0"
                                                              >
                                                                {target.status}
                                                              </Badge>
                                                            </div>

                                                            {tNode?.summary ? (
                                                              <p className="m-0 mt-1 pl-6 text-[12px] leading-[1.55] text-mr-ink-secondary">
                                                                {tNode.summary}
                                                              </p>
                                                            ) : null}

                                                            {isExpanded ? (
                                                              <div className="pl-2">
                                                                <TimelineTargetEvidence
                                                                  target={target}
                                                                  liveFactSummary={resolveLiveTargetFactSummary(
                                                                    cycle,
                                                                    target.ref,
                                                                  )}
                                                                  onOpenLogs={onOpenTargetLogs}
                                                                />
                                                              </div>
                                                            ) : null}
                                                          </li>
                                                        );
                                                      })}
                                                    </ul>
                                                  ) : (
                                                    <p className="m-0 text-[12px] text-mr-ink-muted">
                                                      {sessionsUnavailable
                                                        ? "工作记录暂不可确认"
                                                        : "尚无可展示的工作记录"}
                                                    </p>
                                                  )}
                                                </div>
                                              ) : null}
                                            </div>
                                          ) : null}
                                        </div>
                                      ) : null}

                                      {/* Reasoning Deterministic Skeleton */}
                                      {stage === "reasoning" && cycle.reasoning ? (
                                        <div
                                          data-testid="timeline-reasoning-skeleton"
                                          className="rounded-[10px] border-l-[3px] border-l-mr-stage-reasoning-glow bg-mr-stage-reasoning-soft/75 px-3 py-2 text-[12px] leading-[1.58] space-y-1"
                                        >
                                          <div className="flex flex-wrap items-center gap-2">
                                            {cycle.reasoning.transition_label ? (
                                              <Badge tone="reasoning">
                                                {cycle.reasoning.transition_label}
                                              </Badge>
                                            ) : null}
                                            {typeof cycle.reasoning.key_findings_count === "number" ||
                                            typeof cycle.reasoning.cruxes_count === "number" ? (
                                              <span className="text-mr-ink-muted mr-tabular">
                                                {[
                                                  typeof cycle.reasoning.key_findings_count === "number"
                                                    ? `${cycle.reasoning.key_findings_count} 项发现`
                                                    : null,
                                                  typeof cycle.reasoning.cruxes_count === "number"
                                                    ? `${cycle.reasoning.cruxes_count} 项症结`
                                                    : null,
                                                ]
                                                  .filter(Boolean)
                                                  .join(" · ")}
                                              </span>
                                            ) : null}
                                          </div>
                                          {cycle.reasoning.essence || cycle.reasoning.big_picture ? (
                                            <p className="m-0 text-mr-ink">
                                              {cycle.reasoning.essence || cycle.reasoning.big_picture}
                                            </p>
                                          ) : null}
                                          {cycle.reasoning.reframing ? (
                                            <p className="m-0 text-mr-ink-secondary">
                                              <strong className="text-mr-stage-reasoning">
                                                认知重构：
                                              </strong>
                                              {cycle.reasoning.reframing}
                                            </p>
                                          ) : null}
                                        </div>
                                      ) : null}
                                    </div>
                                  );
                                })}
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </section>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
