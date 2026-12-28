import * as React from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BellRing,
  CheckCircle2,
  Clock,
  Download,
  FileCheck2,
  FilePlus2,
  FolderOpen,
  History,
  LayoutDashboard,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";
import type { HomeHallWorkspaceProps } from "@/app/types";
import type { QuestCreationView } from "@/api";
import {
  describeQuestCompletionState,
  findHardBlockAlerts,
  formatSubmissionRevisionBanner,
} from "@/runtimeAlerts";
import { Badge, Button, Input, ProgressBar } from "@/design-system/ui";
import {
  BUNDLE_ESCALATION_TONE,
  BundleDistributionBar,
  LivePulseBeacon,
  MetaTrace,
  QUEST_COMPLETION_PHASE_META,
  STAGE_META,
  STAGE_ORDER,
  TechnicalDetailsFold,
  type StageKey,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { WiredAuthoritativeBlockList } from "./AuthoritativeBlockList";
import {
  completionBelongsToQuest,
  describeEscalationKindZh,
  extractCompletionCopy,
  formatElapsedClock,
  formatIsoDateTime,
  normalizeStageKey,
  RUNTIME_STATE_LABELS,
  STAGE_LABELS_ZH,
  useLiveElapsedSeconds,
  useObservedHomeStatus,
} from "./overviewHelpers";

function OpticalPrismArtwork({ animate }: { animate: boolean }) {
  return (
    <svg
      viewBox="0 0 1120 280"
      preserveAspectRatio="xMaxYMid slice"
      aria-hidden="true"
      focusable="false"
      className="pointer-events-none absolute inset-0 h-full w-full select-none"
    >
      <defs>
        <linearGradient id="mr-home-bg" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#0E1526" />
          <stop offset="48%" stopColor="#141E38" />
          <stop offset="100%" stopColor="#1B254A" />
        </linearGradient>
        <linearGradient id="mr-home-left-mask" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#0E1526" stopOpacity="0.96" />
          <stop offset="46%" stopColor="#121B32" stopOpacity="0.82" />
          <stop offset="72%" stopColor="#121B32" stopOpacity="0.14" />
          <stop offset="100%" stopColor="#121B32" stopOpacity="0" />
        </linearGradient>
        <radialGradient id="mr-home-caustic-violet" cx="72%" cy="48%" r="36%">
          <stop offset="0%" stopColor="#8B7FF6" stopOpacity="0.26" />
          <stop offset="55%" stopColor="#5349D6" stopOpacity="0.09" />
          <stop offset="100%" stopColor="#141E38" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="mr-home-caustic-jade" cx="88%" cy="22%" r="28%">
          <stop offset="0%" stopColor="#3ECFB2" stopOpacity="0.20" />
          <stop offset="100%" stopColor="#141E38" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="mr-home-ray-idea" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#B9F5E8" stopOpacity="0.92" />
          <stop offset="55%" stopColor="#3ECFB2" stopOpacity="0.82" />
          <stop offset="100%" stopColor="#3ECFB2" stopOpacity="0.06" />
        </linearGradient>
        <linearGradient id="mr-home-ray-plan" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#C8DFFF" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#5A97F5" stopOpacity="0.85" />
          <stop offset="100%" stopColor="#5A97F5" stopOpacity="0.06" />
        </linearGradient>
        <linearGradient id="mr-home-ray-bundle" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#DFDBFF" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#8B7FF6" stopOpacity="0.88" />
          <stop offset="100%" stopColor="#8B7FF6" stopOpacity="0.08" />
        </linearGradient>
        <linearGradient id="mr-home-ray-reasoning" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#FFE4CC" stopOpacity="0.92" />
          <stop offset="55%" stopColor="#F0A96C" stopOpacity="0.82" />
          <stop offset="100%" stopColor="#F0A96C" stopOpacity="0.06" />
        </linearGradient>
      </defs>

      <rect width="1120" height="280" fill="url(#mr-home-bg)" />
      <rect width="1120" height="280" fill="url(#mr-home-caustic-violet)" />
      <rect width="1120" height="280" fill="url(#mr-home-caustic-jade)" />

      <g className="hidden sm:inline">
        <circle
          cx="840"
          cy="140"
          r="156"
          fill="none"
          stroke="#CBD5E1"
          strokeOpacity="0.14"
          strokeWidth="1"
        />
        <circle
          cx="840"
          cy="140"
          r="108"
          fill="none"
          stroke="#9183F9"
          strokeOpacity="0.18"
          strokeWidth="1"
          strokeDasharray="16 8 2 8"
        />
        <path
          d="M 858,128 C 932,108 1020,76 1120,42"
          fill="none"
          stroke="url(#mr-home-ray-idea)"
          strokeWidth="2.1"
          strokeLinecap="round"
        />
        <path
          d="M 865,136 C 942,126 1028,110 1120,94"
          fill="none"
          stroke="url(#mr-home-ray-plan)"
          strokeWidth="2.3"
          strokeLinecap="round"
        />
        <path
          d="M 865,146 C 942,152 1028,164 1120,178"
          fill="none"
          stroke="url(#mr-home-ray-bundle)"
          strokeWidth="2.5"
          strokeLinecap="round"
        />
        <path
          d="M 858,155 C 932,176 1020,210 1120,242"
          fill="none"
          stroke="url(#mr-home-ray-reasoning)"
          strokeWidth="2.1"
          strokeLinecap="round"
        />
        <path
          d="M 590,164 L 780,134 L 865,146 C 942,152 1028,164 1116,177"
          pathLength={100}
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2"
          strokeLinecap="round"
          data-motion-active={animate ? "true" : "false"}
          className="mr-hero-optical-pulse"
        />
        <polygon
          points="828,44 898,194 756,194"
          fill="#FFFFFF"
          fillOpacity="0.11"
          stroke="#E2EAFF"
          strokeOpacity="0.52"
          strokeWidth="1.25"
        />
      </g>

      <rect width="1120" height="280" fill="url(#mr-home-left-mask)" />
    </svg>
  );
}

function describeDraftStatus(status: QuestCreationView["status"]): string {
  switch (status) {
    case "draft":
      return "草稿编辑中";
    case "proposal_generating":
      return "正在起草第一问";
    case "proposal_ready":
      return "第一问已就绪，待确认";
    case "proposal_stale":
      return "草稿已更新，待重新生成";
    case "dispatching":
      return "正在提交立项";
    case "recovering":
      return "正在恢复立项";
    case "partial":
      return "部分完成，待续接";
    case "unavailable":
      return "暂不可用，可查看草稿";
    default:
      return "进行中草稿";
  }
}

function describeNextWaiter(
  status: ReturnType<typeof useObservedHomeStatus>["effectiveStatus"],
  hasAuthBlock: boolean,
  hardBlockLabel: string | null,
): string {
  if (!status) return "待确认";
  if (hasAuthBlock) return "等待你处理当前阻塞项";
  if (hardBlockLabel) return `等待恢复${hardBlockLabel}`;
  if (status.state === "completed") return "本次研究已完成";
  if (
    status.state === "awaiting_quest_completion" ||
    (status.pending_quest_completion &&
      status.pending_quest_completion.decision !== "confirmed" &&
      status.pending_quest_completion.decision !== "rejected")
  ) {
    return "等待你审阅下方结题确认卡";
  }
  if (status.pending_requests > 0) return `等待你回应 ${status.pending_requests} 项协作请求`;
  if (status.state === "paused") return "研究已暂停，等待你决定恢复";
  if (status.state === "idle") return "等待你发起新的研究项目";
  if (status.state === "awaiting_bundle_synthesis") return "等待汇总各工作项成果";
  if (status.state === "awaiting_reasoning") return "等待研究判断综合本轮证据";
  if (status.state === "running" || status.state === "advancing") return "系统自动推进中";
  return status.waiting_reason ?? "等待系统接续";
}

function statusBadgeTone(state: string | undefined, error: boolean) {
  if (error) return "caution" as const;
  switch (state) {
    case "running":
    case "advancing":
      return "running" as const;
    case "awaiting_quest_completion":
    case "paused":
    case "waiting_human":
      return "caution" as const;
    case "completed":
      return "committed" as const;
    case "failed":
      return "blocker" as const;
    default:
      return "neutral" as const;
  }
}

/**
 * Unified `/` Home Hall workspace:
 * - Mobile 390px compact above-the-fold layout: current task heading, live elapsed timer, and 4+2 chips stay visible with zero horizontal overflow
 * - Active quest live command card with 4-stage progress ribbon, elapsed duration, 4+2 `BundleDistributionBar`, neutral `escalation` callout, and `WiredAuthoritativeBlockList`
 * - Quest completion & archived deliverables card (`#delivery-confirmation-card`) distinguishing `awaiting_quest_completion` vs `completed` and showing direct download links even when `pending_quest_completion: null`
 * - Unfinished initialization draft card (`snapshot?.quest_creation.current`)
 * - Historical quests catalog (`timelineHistory.quests`) + clean empty onboarding CTA (`创建 Quest`)
 */
export function HomeHallWorkspace({
  data,
  blocks,
  completion,
  stillMotion,
  onEnterOverview,
  onOpenCreation,
  onOpenHumanRequests,
  onOpenCompletionModal,
  onToast,
}: HomeHallWorkspaceProps) {
  const [searchQuery, setSearchQuery] = React.useState("");
  const [manualRefreshing, setManualRefreshing] = React.useState(false);
  const [deliveryPendingDecision, setDeliveryPendingDecision] = React.useState<
    "confirmed" | "rejected" | null
  >(null);
  const deliverySubmitRef = React.useRef(false);

  const { effectiveStatus: status, targetObservation } = useObservedHomeStatus(
    data.status,
    data.statusError,
  );

  const authBlocks = React.useMemo(
    () =>
      status?.authoritative_blocks ??
      data.snapshot?.authoritative_blocks ??
      [],
    [status?.authoritative_blocks, data.snapshot?.authoritative_blocks],
  );
  const primaryAuthBlock = authBlocks[0] ?? null;
  const checkAlert = React.useMemo(
    () =>
      findHardBlockAlerts(
        status?.health.checks ?? data.snapshot?.readiness.checks,
        status?.foreground ?? data.snapshot?.research_control.foreground,
        status?.health_alerts ?? data.snapshot?.health_alerts,
      )[0] ?? null,
    [status, data.snapshot],
  );
  const revisionBanner = formatSubmissionRevisionBanner(
    status?.submission_revision ?? data.snapshot?.submission_revision,
  );

  const executing =
    !data.statusError &&
    (status?.state === "running" || status?.state === "advancing") &&
    Boolean(
      status?.current_task &&
        ["active", "executing", "running", "starting", "finalizing"].includes(
          status.current_task.status,
        ),
    );

  const liveElapsedSeconds = useLiveElapsedSeconds(
    status?.current_task?.started_at,
    status?.observed_at,
    executing,
  );
  const liveElapsedText = liveElapsedSeconds !== null ? formatElapsedClock(liveElapsedSeconds) : null;

  const activeQuestRef =
    status?.foreground?.quest_ref ??
    data.snapshot?.research_space.current_quest.quest_ref ??
    data.activeQuestRef;
  const currentStageKey: StageKey | null = normalizeStageKey(
    status?.foreground?.stage ?? data.snapshot?.research_control.foreground?.stage,
  );
  const currentStageIdx = currentStageKey ? STAGE_ORDER.indexOf(currentStageKey) : -1;

  const isAwaitingCompletion = !data.statusError && status?.state === "awaiting_quest_completion";
  const isCompleted = !data.statusError && status?.state === "completed";
  const pendingCompletion = status?.pending_quest_completion ?? null;

  const completionView = React.useMemo(() => {
    const candidate = completion.completion;
    if (!candidate) return null;
    if (!completionBelongsToQuest(candidate, activeQuestRef)) return null;
    return candidate;
  }, [completion.completion, activeQuestRef]);

  const completionPhaseSummary = React.useMemo(
    () => (completionView ? describeQuestCompletionState(completionView) : null),
    [completionView],
  );

  const showCompletionCard = Boolean(
    completionView &&
      ((pendingCompletion && pendingCompletion.decision !== "rejected") ||
        (isCompleted && completionView.status === "ended") ||
        completionPhaseSummary?.phase === "awaiting" ||
        completionPhaseSummary?.phase === "verifying" ||
        completionPhaseSummary?.phase === "ended"),
  );

  const inProgressDraft = React.useMemo(() => {
    const draft = data.snapshot?.quest_creation?.current ?? null;
    if (!draft) return null;
    if (draft.status === "completed" || draft.status === "cancelled") return null;
    return draft;
  }, [data.snapshot?.quest_creation?.current]);

  const historicalQuests = data.timelineHistory.quests;
  const filteredQuests = React.useMemo(() => {
    const keyword = searchQuery.trim().toLowerCase();
    if (!keyword) return historicalQuests;
    return historicalQuests.filter(
      (q) =>
        q.goal.toLowerCase().includes(keyword) || q.quest_ref.toLowerCase().includes(keyword),
    );
  }, [historicalQuests, searchQuery]);

  const hasActiveQuest = Boolean(
    activeQuestRef ||
      (status && status.state !== "idle") ||
      data.snapshot?.research_space.status === "active",
  );
  const isTrulyEmpty = !hasActiveQuest && historicalQuests.length === 0 && !data.timelineHistory.loading;

  const currentTaskHeading = isAwaitingCompletion
    ? "研究成果已就绪，待你确认是否结题"
    : isCompleted
      ? "当前研究项目已完成并归档"
      : status?.current_task?.title ??
        (status
          ? status.state === "idle"
            ? "还没有运行中的研究任务"
            : data.activeQuestTitle
          : data.statusError
            ? "暂时无法读取运行状态"
            : "正在读取当前任务");

  const nextWaiterText = describeNextWaiter(
    status,
    Boolean(primaryAuthBlock),
    checkAlert?.component_label ?? null,
  );
  const bundleSummary = status?.bundle_summary ?? null;
  const escalationKindLabel = describeEscalationKindZh(bundleSummary?.escalation?.kind);

  const handleManualRefresh = async () => {
    setManualRefreshing(true);
    try {
      await data.refreshAll();
      await completion.refresh();
      data.timelineHistory.refresh();
    } finally {
      setManualRefreshing(false);
    }
  };

  const handleInlineCompletionDecision = async (
    decision: "confirmed" | "rejected",
    acknowledgePendingGuidance: boolean,
  ) => {
    if (deliverySubmitRef.current || completion.submitting) return;
    deliverySubmitRef.current = true;
    setDeliveryPendingDecision(decision);
    try {
      await completion.submitDecision(decision, { acknowledgePendingGuidance });
    } finally {
      deliverySubmitRef.current = false;
      setDeliveryPendingDecision(null);
    }
  };

  return (
    <div
      data-testid="home-hall-view"
      className="mx-auto w-full max-w-[1200px] px-3 py-3 sm:px-5 sm:py-5 space-y-4 min-w-0 overflow-x-hidden"
    >
      {/* ── 1. Compact Mobile-Friendly Optical Prism Brand Strip / Hero ── */}
      <section
        aria-label="Meta Research 品牌概览与快捷入口"
        data-testid="home-hero-banner"
        className="relative overflow-hidden rounded-[18px] sm:rounded-[22px] border border-[#232F52] shadow-[0_14px_38px_rgba(16,24,44,0.14)]"
      >
        <OpticalPrismArtwork animate={!stillMotion} />

        <div className="relative z-10 flex flex-col sm:flex-row sm:items-end justify-between gap-3 px-4 py-3.5 sm:px-6 sm:py-5">
          <div className="space-y-1.5 max-w-[640px] min-w-0">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/10 px-2.5 py-0.5 backdrop-blur-md">
              <MetaTrace variant="signature" className="h-3.5 w-3.5" />
              <span className="text-[12px] font-semibold tracking-[0.04em] text-[#E8EDFF]">
                META RESEARCH · LUMEN WORKSPACE
              </span>
            </div>
            <h2 className="m-0 text-[18px] sm:text-[24px] leading-[1.28] font-semibold tracking-[-0.02em] text-white">
              长期自主科研项目大厅
            </h2>
            <p className="hidden sm:block m-0 text-[13px] leading-[1.58] text-[#CBD5E1]">
              从提出问题到形成可核查的新发现——统一掌握当前运行任务、阶段进度、结题交付与全部历史项目。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              data-testid="home-new-quest-btn"
              onClick={() => onOpenCreation("new")}
              className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-white px-3.5 text-[13px] font-semibold text-[#121A2E] shadow-sm hover:bg-[#EEF2FF] transition-colors cursor-pointer"
            >
              <Plus className="h-4 w-4 text-[#5349D6]" aria-hidden="true" />
              <span>创建 Quest</span>
            </button>

            {inProgressDraft ? (
              <button
                type="button"
                data-testid="home-continue-draft-btn"
                onClick={() => onOpenCreation("current")}
                className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-white/25 bg-white/12 px-3.5 text-[13px] font-medium text-white backdrop-blur-sm hover:bg-white/20 transition-colors cursor-pointer"
              >
                <FolderOpen className="h-4 w-4 text-[#C4CEFF]" aria-hidden="true" />
                <span>继续草稿</span>
              </button>
            ) : null}
          </div>
        </div>
      </section>

      {/* ── 2. Clean Empty Onboarding State (when no active or historical quest exists) ── */}
      {isTrulyEmpty ? (
        <section
          data-testid="empty-onboarding-view"
          className="rounded-[20px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden"
        >
          <div className="mr-lumen-dialog-header border-b border-mr-border px-5 py-5 sm:px-6 space-y-2">
            <div className="inline-flex items-center gap-2">
              <MetaTrace variant="signature" className="h-6 w-6" />
              <Badge tone="accent">研究空间已就绪</Badge>
            </div>
            <h1 className="m-0 text-[20px] leading-[1.35] font-semibold text-mr-ink">
              开始你的第一项长期自主研究
            </h1>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              创建 Quest 后，系统将按「研究思路 → 研究计划 → 执行与证据 → 研究判断」持续推进，并在需要你拍板时第一时间提醒。
            </p>
          </div>
          <div className="p-5 sm:p-6 flex flex-wrap items-center gap-3">
            <Button variant="primary" size="lg" onClick={() => onOpenCreation("new")}>
              <FilePlus2 className="h-4 w-4" aria-hidden="true" />
              <span>创建 Quest</span>
            </Button>
            {inProgressDraft ? (
              <Button variant="outline" size="lg" onClick={() => onOpenCreation("current")}>
                <FolderOpen className="h-4 w-4" aria-hidden="true" />
                <span>继续未完成立项草稿</span>
              </Button>
            ) : null}
          </div>
        </section>
      ) : null}

      {/* ── 3. Active Quest Live Command Card (Compact Above-The-Fold on 390px!) ── */}
      {!isTrulyEmpty ? (
        <section
          aria-labelledby="current-task-title"
          data-testid="runtime-status"
          data-quest-state={data.statusError ? "stale" : status?.state ?? "pending"}
          className="rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0"
        >
          {/* Compact 4-stage spectrum ribbon */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider bg-mr-surface-subtle/70 px-4 py-2 text-[12px]">
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <span className="font-medium text-mr-ink-secondary shrink-0">
                {status?.current_task?.kind === "target" ? "当前工作任务" : "当前任务"}
              </span>
              <Badge
                tone={statusBadgeTone(status?.state, data.statusError)}
                dot
                pulse={executing && !stillMotion}
                data-state={data.statusError ? "stale" : status?.state ?? "pending"}
              >
                {data.statusError
                  ? "刷新失败"
                  : status
                    ? RUNTIME_STATE_LABELS[status.state] ?? "状态待确认"
                    : "读取状态…"}
              </Badge>
              {currentStageKey ? (
                <span
                  style={{ color: STAGE_META[currentStageKey].color }}
                  className="font-semibold truncate"
                >
                  {STAGE_META[currentStageKey].index} {STAGE_META[currentStageKey].englishName} ·{" "}
                  {STAGE_LABELS_ZH[currentStageKey]}
                </span>
              ) : null}
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <div
                aria-label="四阶段进度"
                className="hidden sm:flex items-center gap-1"
              >
                {STAGE_ORDER.map((sKey, idx) => {
                  const done = isCompleted || (currentStageIdx >= 0 && idx < currentStageIdx);
                  const active = !isCompleted && idx === currentStageIdx;
                  return (
                    <span
                      key={sKey}
                      title={`${STAGE_META[sKey].englishName} · ${STAGE_META[sKey].label}`}
                      className={cn(
                        "h-1.5 rounded-full transition-all",
                        active ? "w-6" : "w-3.5",
                        done
                          ? "bg-[#156B54]"
                          : active
                            ? primaryAuthBlock
                              ? "bg-[#9E2F2B]"
                              : isAwaitingCompletion
                                ? "bg-[#9A4E07]"
                                : "bg-[#5349D6]"
                            : "bg-mr-surface-muted",
                      )}
                    />
                  );
                })}
              </div>

              <Button
                variant="ghost"
                size="sm"
                disabled={manualRefreshing}
                onClick={() => void handleManualRefresh()}
                className="h-7 px-2 text-[12px]"
              >
                <RefreshCw
                  className={cn("h-3.5 w-3.5", manualRefreshing && "animate-spin")}
                  aria-hidden="true"
                />
                <span>{manualRefreshing ? "刷新中…" : "刷新状态"}</span>
              </Button>
            </div>
          </div>

          {/* Core Active Content: Heading + Elapsed + 4+2 Distribution + Escalation + Blocks */}
          <div className="p-4 sm:p-5 space-y-3.5 min-w-0">
            <div className="space-y-1.5 min-w-0">
              <h1
                id="current-task-title"
                className="m-0 text-[18px] sm:text-[21px] leading-[1.35] font-semibold tracking-[-0.015em] text-mr-ink break-words"
              >
                {currentTaskHeading}
              </h1>

              {/* Elapsed Duration & Next Step */}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-mr-ink-secondary">
                {liveElapsedText ? (
                  <span
                    data-testid="current-task-elapsed"
                    className="inline-flex items-center gap-1.5 font-medium text-mr-ink mr-tabular"
                  >
                    <Clock className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                    <span>
                      已持续运行 <strong className="font-mono font-semibold">{liveElapsedText}</strong>
                    </span>
                  </span>
                ) : null}

                <span className="text-[12px] text-mr-ink-secondary">
                  下一步：<strong className="font-medium text-mr-ink">{nextWaiterText}</strong>
                </span>

                {status?.updated_at ? (
                  <span className="text-[12px] text-mr-ink-muted mr-tabular">
                    更新于 <time dateTime={status.updated_at}>{formatIsoDateTime(status.updated_at)}</time>
                  </span>
                ) : null}
              </div>
            </div>

            {/* Phase Note for awaiting completion / completed */}
            {isAwaitingCompletion ? (
              <p
                role="status"
                data-tone="confirm"
                className="m-0 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg/85 px-3.5 py-2.5 text-[13px] leading-[1.55] text-mr-caution-fg"
              >
                研究团队已提交结题候选与交付物。请核对下方「研究交付物与结题确认」卡片，确认后才会正式结束项目。
              </p>
            ) : isCompleted ? (
              <p
                role="status"
                data-tone="completed"
                className="m-0 rounded-[12px] border-l-[3px] border-l-[#156B54] bg-mr-committed-bg/80 px-3.5 py-2.5 text-[13px] leading-[1.55] text-mr-committed-fg"
              >
                本次研究已经人类确认结题并归档，你仍可随时下载交付原件，或进入总览、研究资料与写作空间回看全部成果。
              </p>
            ) : null}

            {/* 4+2 Canonical Bundle Distribution Bar */}
            {bundleSummary && (bundleSummary.total > 0 || bundleSummary.skipped) ? (
              <div
                data-testid="status-home-bundle-distribution"
                className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2.5 space-y-2 min-w-0"
              >
                <div className="flex items-center justify-between gap-2 text-[12px]">
                  <span className="font-semibold text-mr-ink-secondary">本轮工作项分布</span>
                  {bundleSummary.report_accepted ? (
                    <Badge tone="committed">汇总报告已接纳</Badge>
                  ) : null}
                </div>
                {bundleSummary.skipped ? (
                  <Badge tone="cancelled">本轮无需新增工作</Badge>
                ) : (
                  <BundleDistributionBar total={bundleSummary.total} counts={bundleSummary.counts} />
                )}
              </div>
            ) : null}

            {/* Neutral Bundle Escalation Callout (NEVER Red) */}
            {bundleSummary?.escalation ? (
              <div
                data-testid="status-home-bundle-escalation"
                data-tone="neutral"
                className="rounded-[12px] border-l-[3px] border-l-mr-escalation-fg bg-mr-escalation-bg/85 px-3.5 py-2.5 text-[13px] leading-[1.55] text-mr-escalation-fg space-y-1 min-w-0"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={BUNDLE_ESCALATION_TONE}>需上层协调（非失败）</Badge>
                  {escalationKindLabel ? (
                    <span className="text-[12px] font-semibold">{escalationKindLabel}</span>
                  ) : null}
                </div>
                {bundleSummary.escalation.reason ? (
                  <p className="m-0 font-medium text-mr-ink">{bundleSummary.escalation.reason}</p>
                ) : null}
                {bundleSummary.escalation.details ? (
                  <p className="m-0 text-mr-ink-secondary">{bundleSummary.escalation.details}</p>
                ) : null}
                {bundleSummary.escalation.suggested_changes ? (
                  <p className="m-0 text-[12px] text-mr-escalation-fg">
                    建议调整：{bundleSummary.escalation.suggested_changes}
                  </p>
                ) : null}
              </div>
            ) : null}

            {/* Authoritative Blocks (Whole-Card Synchronous Lock) or Fallback Hard Block */}
            {authBlocks.length > 0 ? (
              <WiredAuthoritativeBlockList
                items={authBlocks}
                blockState={blocks}
                testId="status-home-authoritative-blocks"
              />
            ) : checkAlert ? (
              <div
                role="alert"
                data-testid="status-home-hard-block"
                className="rounded-[12px] border border-mr-blocker-border border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg/85 px-3.5 py-2.5 space-y-1 text-[13px] text-mr-blocker-fg"
              >
                <div className="font-semibold">
                  {checkAlert.component_label}受阻：{checkAlert.reason_zh}
                </div>
                <p className="m-0 text-mr-ink">{checkAlert.action_zh}</p>
              </div>
            ) : null}

            {authBlocks.length === 0 && !checkAlert && revisionBanner ? (
              <p
                role="status"
                data-severity={revisionBanner.severity}
                data-testid="status-home-submission-revision"
                className={cn(
                  "m-0 rounded-[11px] border-l-[3px] px-3.5 py-2 text-[12px] leading-[1.5]",
                  revisionBanner.severity === "warn"
                    ? "border-l-[#9A4E07] bg-mr-caution-bg text-mr-caution-fg"
                    : "border-l-mr-accent bg-mr-accent-soft/60 text-mr-ink",
                )}
              >
                {revisionBanner.text}
              </p>
            ) : null}

            {status?.autonomous_deepfetch ? (
              <p
                role="status"
                className="m-0 rounded-[11px] border border-mr-accent-border bg-mr-accent-soft/45 px-3.5 py-2 text-[12px] text-mr-ink mr-tabular"
              >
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

            {data.statusError ? (
              <p
                role="status"
                className="m-0 rounded-[11px] border border-mr-caution-border bg-mr-caution-bg px-3.5 py-2 text-[12px] text-mr-caution-fg"
              >
                暂时无法更新状态，将自动重试。
                {status ? "上面保留上次成功读取的状态，不代表此刻的最新进度。" : "尚未取得有效状态。"}
              </p>
            ) : null}

            {targetObservation ? (
              <p className="m-0 text-[12px] text-mr-ink-muted mr-tabular">
                执行观测时间：
                <time dateTime={targetObservation.observedAt}>
                  {formatIsoDateTime(targetObservation.observedAt)}
                </time>
              </p>
            ) : null}

            {/* Primary Action Row */}
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {isAwaitingCompletion && completionView ? (
                <Button
                  variant="caution"
                  size="md"
                  onClick={onOpenCompletionModal}
                >
                  <FileCheck2 className="h-4 w-4" aria-hidden="true" />
                  <span>审阅结题确认卡</span>
                </Button>
              ) : null}

              <Button
                variant={isAwaitingCompletion && completionView ? "outline" : "primary"}
                size="md"
                onClick={() =>
                  status?.state === "idle" && !activeQuestRef
                    ? onOpenCreation("new")
                    : onEnterOverview(activeQuestRef)
                }
              >
                <LayoutDashboard className="h-4 w-4" aria-hidden="true" />
                <span>
                  {status?.state === "idle" && !activeQuestRef
                    ? "开始研究"
                    : "进入研究总览与实时日志"}
                </span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>

              {status && status.pending_requests > 0 ? (
                <Button
                  variant="caution"
                  size="md"
                  onClick={() => onOpenHumanRequests("all")}
                >
                  <BellRing className="h-4 w-4" aria-hidden="true" />
                  <span>需要你回应 · {status.pending_requests} 项</span>
                </Button>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      {/* ── 4. Quest Completion Error Recovery Card ── */}
      {pendingCompletion && !completionView && completion.error ? (
        <section
          role="alert"
          data-testid="delivery-confirmation-error"
          className="rounded-[18px] border border-mr-blocker-border bg-mr-surface p-5 shadow-mr-card space-y-3"
        >
          <div className="text-[12px] font-semibold text-mr-blocker-fg">研究交付物与结题确认</div>
          <p className="m-0 text-[14px] text-mr-ink">
            结题确认视图暂时未能加载，请重试准备后再审阅交付物。
          </p>
          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              void completion.openConfirmation();
              onToast("正在重新读取结题确认卡…", "neutral");
            }}
          >
            重试准备
          </Button>
          <TechnicalDetailsFold fields={[{ label: "错误说明", value: completion.error }]} />
        </section>
      ) : null}

      {/* ── 5. Quest Completion & Archived Deliverables Card (#delivery-confirmation-card) ── */}
      {showCompletionCard && completionView && completionPhaseSummary ? (() => {
        const cardCopy = extractCompletionCopy(completionView);
        const phase = completionPhaseSummary.phase;
        const phaseMeta = QUEST_COMPLETION_PHASE_META[phase];
        const canDecide =
          phase === "awaiting" &&
          completionView.human_confirmation.preview?.status === "current" &&
          !completionView.human_confirmation.decision;
        const deliverables = Array.isArray(completionView.candidate_completion.deliverables)
          ? completionView.candidate_completion.deliverables
          : [];
        const hasPendingGuidance = Boolean(completionView.pending_guidance?.has_pending);
        const decisionLocked = completion.submitting || deliveryPendingDecision !== null;

        return (
          <section
            id="delivery-confirmation-card"
            data-testid="delivery-confirmation-card"
            data-card-state={completionPhaseSummary.cardState}
            data-completion-phase={phase}
            aria-labelledby="delivery-confirmation-title"
            className="relative overflow-hidden rounded-[20px] border border-mr-border bg-mr-surface shadow-mr-elevated min-w-0"
          >
            {phase === "verifying" ? (
              <ProgressBar
                label="结题最终核验与归档进行中"
                indeterminate
                tone="running"
                size="xs"
                flush
                className="h-[3px] [&>[role=progressbar]]:h-[3px]"
              />
            ) : phase === "awaiting" ? (
              <div aria-hidden="true" className="h-[3px] w-full bg-[#9A4E07]" />
            ) : phase === "ended" ? (
              <div aria-hidden="true" className="h-[3px] w-full bg-[#156B54]" />
            ) : (
              <div aria-hidden="true" className="h-[3px] w-full bg-[#8D98AD]" />
            )}

            <div className="divide-y divide-mr-divider px-4 sm:px-6">
              <div className="py-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-2 text-[12px] font-semibold text-mr-ink-secondary">
                    {phase === "ended" ? (
                      <CheckCircle2 className="h-4 w-4 text-mr-committed-fg shrink-0" aria-hidden="true" />
                    ) : (
                      <FileCheck2 className="h-4 w-4 text-mr-caution-fg shrink-0" aria-hidden="true" />
                    )}
                    <span>研究交付物与结题确认</span>
                  </span>

                  <Badge
                    tone={phaseMeta.tone}
                    dot
                    data-state={completionPhaseSummary.cardState}
                  >
                    {completionPhaseSummary.badgeText}
                  </Badge>
                </div>

                <h2
                  id="delivery-confirmation-title"
                  className="m-0 text-[17px] leading-[1.4] font-semibold text-mr-ink"
                >
                  {cardCopy.title}
                </h2>

                {cardCopy.rationale ? (
                  <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary whitespace-pre-line">
                    {cardCopy.rationale}
                  </p>
                ) : null}

                {cardCopy.background ? (
                  <div className="rounded-[12px] bg-mr-surface-subtle/80 px-3.5 py-2.5 text-[13px] leading-[1.6] text-mr-ink-secondary whitespace-pre-line">
                    <div className="text-[12px] font-semibold text-mr-ink mb-0.5">研究背景</div>
                    {cardCopy.background}
                  </div>
                ) : null}

                {cardCopy.completionCriteria ? (
                  <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                    <strong className="font-semibold text-mr-ink">完成标准：</strong>
                    {cardCopy.completionCriteria}
                  </p>
                ) : null}

                {hasPendingGuidance && phase === "awaiting" ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-3.5 py-2.5 text-[13px] text-mr-caution-fg"
                  >
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <div>
                      <strong className="font-semibold">
                        待审批期间收到新的研究指导或材料（
                        {completionView.pending_guidance?.pending_count ?? 1} 项）
                      </strong>
                      <p className="m-0 mt-0.5 text-mr-ink">
                        你可以先让研究结合新输入重新评估，也可以仍按当前结果确认结束。
                      </p>
                    </div>
                  </div>
                ) : null}

                {completionPhaseSummary.transitionNote ? (
                  <p
                    role="status"
                    data-phase={phase}
                    className="m-0 rounded-[12px] border-l-[3px] border-l-mr-border-strong bg-mr-surface-subtle px-3.5 py-2.5 text-[13px] text-mr-ink-secondary"
                  >
                    {completionPhaseSummary.transitionNote}
                  </p>
                ) : null}
              </div>

              {deliverables.length > 0 ? (
                <div className="py-3.5 space-y-2">
                  <div className="text-[12px] font-semibold text-mr-ink-secondary mr-tabular">
                    {phase === "ended" ? "已归档交付文件下载" : "拟交付文件下载"}（{deliverables.length} 项）
                  </div>
                  <ul className="m-0 p-0 list-none divide-y divide-mr-divider">
                    {deliverables.map((item, idx) => {
                      const query = item.path ? `?path=${encodeURIComponent(item.path)}` : "";
                      const href = `/api/v1/research-assets/${encodeURIComponent(
                        item.version_ref,
                      )}/content${query}`;
                      return (
                        <li
                          key={`${item.version_ref}:${item.path ?? idx}`}
                          className="flex flex-wrap items-center justify-between gap-2 py-2 first:pt-0.5 last:pb-0 text-[13px]"
                        >
                          <span className="min-w-0 flex-1 font-medium text-mr-ink break-words">
                            {item.title || item.path || item.version_ref}
                          </span>
                          <a
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 rounded-[8px] px-2.5 py-1 text-[12px] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft transition-colors shrink-0"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>下载原件</span>
                          </a>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ) : null}

              <div className="py-3.5 flex flex-wrap items-center justify-between gap-2">
                {canDecide ? (
                  <div className="flex flex-wrap items-center gap-2" aria-busy={decisionLocked}>
                    {hasPendingGuidance ? (
                      <>
                        <Button
                          variant="primary"
                          size="md"
                          disabled={decisionLocked}
                          loading={deliveryPendingDecision === "rejected"}
                          loadingText="正在退回研究…"
                          onClick={() => void handleInlineCompletionDecision("rejected", false)}
                        >
                          继续研究，重新评估
                        </Button>
                        <Button
                          variant="caution"
                          size="md"
                          disabled={decisionLocked}
                          loading={deliveryPendingDecision === "confirmed"}
                          loadingText="正在确认…"
                          onClick={() => void handleInlineCompletionDecision("confirmed", true)}
                        >
                          仍按当前结果确认结束
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button
                          variant="primary"
                          size="md"
                          disabled={decisionLocked}
                          loading={deliveryPendingDecision === "confirmed"}
                          loadingText="正在确认…"
                          onClick={() => void handleInlineCompletionDecision("confirmed", false)}
                        >
                          确认交付并结束研究
                        </Button>
                        <Button
                          variant="outline"
                          size="md"
                          disabled={decisionLocked}
                          loading={deliveryPendingDecision === "rejected"}
                          loadingText="正在退回研究…"
                          onClick={() => void handleInlineCompletionDecision("rejected", false)}
                        >
                          暂不结题，继续研究
                        </Button>
                      </>
                    )}
                  </div>
                ) : (
                  <span className="text-[12px] text-mr-ink-muted">
                    {completionPhaseSummary.eyebrowText}
                  </span>
                )}

                <Button variant="outline" size="sm" onClick={onOpenCompletionModal}>
                  <span>打开完整结题视图</span>
                </Button>
              </div>
            </div>
          </section>
        );
      })() : null}

      {/* ── 6. Unfinished Initialization Draft (snapshot?.quest_creation.current) ── */}
      {inProgressDraft ? (
        <section
          aria-label="未完成立项草稿"
          data-testid="home-drafts-section"
          className="rounded-[16px] border border-mr-accent-border/80 bg-gradient-to-r from-[#F4F3FF] via-white to-white p-4 shadow-mr-card space-y-2.5 min-w-0"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <FolderOpen className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
              <h2 className="m-0 text-[14px] font-semibold text-mr-ink">
                未完成立项草稿
              </h2>
              <Badge tone="pending">{describeDraftStatus(inProgressDraft.status)}</Badge>
              <Badge tone="neutral">
                {inProgressDraft.route === "deepfetch" ? "含文献深检" : "直接立项"}
              </Badge>
            </div>
            <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
              修订 #{inProgressDraft.quest_draft.revision}
            </span>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-mr-divider bg-white px-4 py-3">
            <div className="min-w-0 flex-1 space-y-1">
              <div className="text-[14px] font-semibold text-mr-ink break-words">
                {inProgressDraft.proposal?.content.title ||
                  inProgressDraft.quest_draft.value.goal?.trim() ||
                  "未命名研究立项草稿"}
              </div>
              {inProgressDraft.quest_draft.value.goal?.trim() ? (
                <p className="m-0 text-[13px] leading-[1.55] text-mr-ink-secondary line-clamp-2">
                  {inProgressDraft.quest_draft.value.goal.trim()}
                </p>
              ) : null}
            </div>
            <Button
              variant="primary"
              size="sm"
              onClick={() => onOpenCreation("current")}
              className="shrink-0"
            >
              <span>继续编辑草稿</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        </section>
      ) : null}

      {/* ── 7. Historical & All Quests Catalog (data.timelineHistory.quests) ── */}
      {historicalQuests.length > 0 || data.timelineHistory.loading || data.timelineHistory.error ? (
        <section aria-label="全部研究项目列表" className="space-y-3 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex items-center gap-2">
              <History className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
              <h2 className="m-0 text-[15px] font-semibold text-mr-ink">
                研究项目档案（{historicalQuests.length}）
              </h2>
            </div>

            {historicalQuests.length > 1 ? (
              <div className="relative w-full sm:w-[260px]">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                  aria-hidden="true"
                />
                <Input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="搜索研究目标或编号…"
                  aria-label="搜索研究项目"
                  className="h-8 pl-8 text-[13px] bg-white"
                />
              </div>
            ) : null}
          </div>

          {data.timelineHistory.error ? (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-mr-caution-border bg-mr-caution-bg px-3.5 py-2.5 text-[12px] text-mr-caution-fg"
            >
              <span>部分历史研究项目列表暂时无法读取。</span>
              <Button variant="outline" size="sm" onClick={data.timelineHistory.refresh}>
                重新读取
              </Button>
            </div>
          ) : null}

          {data.timelineHistory.loading && historicalQuests.length === 0 ? (
            <p className="m-0 text-[13px] text-mr-ink-muted">正在读取历史研究项目列表…</p>
          ) : filteredQuests.length === 0 ? (
            <div className="rounded-[14px] border border-dashed border-mr-border bg-white/80 p-6 text-center text-[13px] text-mr-ink-muted">
              {searchQuery.trim()
                ? `没有匹配「${searchQuery.trim()}」的研究项目。`
                : "当前尚无已归档的历史研究项目记录。"}
            </div>
          ) : (
            <div
              data-testid="home-quest-grid"
              className="grid grid-cols-1 md:grid-cols-2 gap-3"
            >
              {filteredQuests.map((quest) => {
                const isCurrent = Boolean(activeQuestRef && quest.quest_ref === activeQuestRef);
                return (
                  <article
                    key={quest.quest_ref}
                    data-testid={`quest-card-${quest.quest_ref}`}
                    onClick={() => onEnterOverview(isCurrent ? null : quest.quest_ref)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onEnterOverview(isCurrent ? null : quest.quest_ref);
                      }
                    }}
                    tabIndex={0}
                    role="button"
                    aria-label={`查看研究项目：${quest.goal || quest.quest_ref}`}
                    className={cn(
                      "group flex flex-col justify-between gap-2.5 rounded-[16px] border bg-white p-4 text-left transition-[border-color,box-shadow] duration-150 cursor-pointer min-w-0",
                      "hover:shadow-mr-card-hover hover:border-mr-accent-border focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
                      isCurrent
                        ? "border-mr-accent-border ring-1 ring-mr-accent-border/40 bg-gradient-to-b from-[#FAF9FF] to-white"
                        : "border-mr-border",
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        {isCurrent ? (
                          <Badge tone="accent" dot pulse={executing && !stillMotion}>
                            当前活跃研究
                          </Badge>
                        ) : (
                          <Badge tone="neutral">历史研究</Badge>
                        )}
                      </div>
                      <span className="font-mono text-[12px] text-mr-ink-muted truncate max-w-[180px]">
                        {quest.quest_ref}
                      </span>
                    </div>

                    <p className="m-0 text-[14px] leading-[1.55] font-semibold text-mr-ink group-hover:text-mr-accent-fg-soft line-clamp-2 break-words">
                      {quest.goal || quest.quest_ref}
                    </p>

                    <div className="flex items-center justify-between gap-2 border-t border-mr-divider pt-2 text-[12px]">
                      <span className="text-mr-ink-muted inline-flex items-center gap-1">
                        {isCurrent && executing ? (
                          <>
                            <LivePulseBeacon color="#159987" active={!stillMotion} size="sm" />
                            <span>后台推进中</span>
                          </>
                        ) : isCurrent && primaryAuthBlock ? (
                          <>
                            <AlertTriangle className="h-3.5 w-3.5 text-mr-blocker-fg" aria-hidden="true" />
                            <span className="text-mr-blocker-fg">有阻塞待处理</span>
                          </>
                        ) : (
                          <>
                            <Sparkles className="h-3.5 w-3.5 text-mr-ink-muted" aria-hidden="true" />
                            <span>查看研究脉络与产物</span>
                          </>
                        )}
                      </span>
                      <span className="inline-flex items-center gap-1 font-semibold text-mr-accent-fg-soft shrink-0">
                        <span>进入总览</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}
