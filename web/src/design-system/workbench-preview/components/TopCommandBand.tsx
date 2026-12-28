import * as React from "react";
import {
  AlertTriangle,
  ArrowRight,
  BellRing,
  Check,
  CheckCircle2,
  Clock,
  Download,
  FileCheck2,
  FileText,
  History,
  SkipForward,
  Target,
} from "lucide-react";
import type { HumanRequestItem, QuestCompletionView } from "@/api";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import { Badge, Button } from "@/design-system/ui";
import {
  AuthoritativeBlockCard,
  formatElapsedDuration,
  LivePulseBeacon,
  MetaTrace,
  resolveQuestCompletionPhase,
  STAGE_META,
  STAGE_ORDER,
  type BlockCardLockController,
  type SpectrumStageItem,
  type StageKey,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type { PreviewHumanRequestRecord } from "../scenarios";

export type TopCommandBandProps = {
  goalText: string;
  goalVersion: string;
  goalVersionCount: number;
  goalBackground?: string;
  onOpenGoalHistory: () => void;
  questionTitle: string;
  cycleLabel: string;
  liveHeadline: string;
  stages: readonly SpectrumStageItem[];
  selectedStage: StageKey;
  isLiveRunning: boolean;
  isPaused: boolean;
  stillMotion: boolean;
  elapsedSeconds: number;
  authoritativeBlocks: readonly AuthoritativeBlock[];
  blockLockController: BlockCardLockController;
  simulateConflict409: boolean;
  onToggleSimulateConflict409: () => void;
  onResolveBlock: (block: AuthoritativeBlock, action: string) => Promise<void>;
  openHumanRequests: readonly PreviewHumanRequestRecord[];
  completionView?: QuestCompletionView | null;
  onInspectQuestionOverview: () => void;
  onSelectStage: (stage: StageKey) => void;
  onInspectStageResult: (stage: StageKey) => void;
  onOpenHumanRequestModal: (requestRef?: string, showList?: boolean) => void;
  onOpenCompletionModal: () => void;
  onDownloadDeliverable: (title: string, path?: string) => void;
};

/** Organic 4-bar living cadence indicator — prime-ratio nonlinear spring rhythm, never a hospital EKG. */
function LivingCadenceBars({
  color,
  active,
}: {
  color: string;
  active: boolean;
}) {
  const durations = ["1.38s", "1.74s", "1.52s", "1.96s"];
  const delays = ["0ms", "180ms", "390ms", "95ms"];
  const heights = ["h-2.5", "h-3.5", "h-3", "h-2"];
  return (
    <span
      aria-hidden="true"
      className="inline-flex items-end gap-[2.5px] h-3.5 shrink-0 select-none"
    >
      {heights.map((hClass, idx) => (
        <span
          key={idx}
          data-motion-active={active ? "true" : "false"}
          style={{
            backgroundColor: color,
            animationDuration: durations[idx],
            animationDelay: delays[idx],
          }}
          className={cn(
            "mr-organic-bar inline-block w-[2.5px] rounded-full",
            hClass,
          )}
        />
      ))}
    </span>
  );
}

/** Plain-Chinese newcomer-friendly framing for every HumanRequest kind (strictly non-red). */
function describeUrgentCallout(kind: HumanRequestItem["kind"], questScoped: boolean): {
  headline: string;
  scopeExplanation: string;
  ctaLabel: string;
  isCaution: boolean;
} {
  const scopeExplanation = questScoped
    ? "当前整个研究项目已暂停，等待你的决定后才会继续"
    : "仅对应子任务暂停等待你的决定，其余研究仍在后台自动推进";
  switch (kind) {
    case "capability_authorization":
      return {
        headline: "需要你审批 · AI 请求放行一项受控操作",
        scopeExplanation,
        ctaLabel: "查看详情并审批",
        isCaution: true,
      };
    case "research_time_extension":
      return {
        headline: "需要你拍板 · AI 申请调整研究参考时长",
        scopeExplanation,
        ctaLabel: "查看进度并决定",
        isCaution: false,
      };
    case "external_material_api_access":
      return {
        headline: "需要你协助 · AI 缺少外部资料或接口条件",
        scopeExplanation,
        ctaLabel: "查看原因并回复",
        isCaution: false,
      };
    case "offline_action":
      return {
        headline: "需要你配合 · AI 需要线下核查或专家判断",
        scopeExplanation,
        ctaLabel: "查看说明并回复",
        isCaution: false,
      };
    case "library_reconnect":
      return {
        headline: "需要你协助 · 机构文献库访问需要重新登录",
        scopeExplanation,
        ctaLabel: "去查看并恢复",
        isCaution: false,
      };
    case "system_operation_help":
      return {
        headline: "需要你协助 · 系统操作等待核查后重试",
        scopeExplanation,
        ctaLabel: "查看详情并处理",
        isCaution: true,
      };
  }
}

export function TopCommandBand({
  goalText,
  goalVersion,
  goalVersionCount,
  onOpenGoalHistory,
  questionTitle,
  cycleLabel,
  stages,
  selectedStage,
  isLiveRunning,
  isPaused,
  stillMotion,
  elapsedSeconds,
  authoritativeBlocks,
  blockLockController,
  simulateConflict409,
  onToggleSimulateConflict409,
  onResolveBlock,
  openHumanRequests,
  completionView,
  onInspectQuestionOverview,
  onSelectStage,
  onInspectStageResult,
  onOpenHumanRequestModal,
  onOpenCompletionModal,
  onDownloadDeliverable,
}: TopCommandBandProps) {
  const byStage = React.useMemo(
    () => new Map(stages.map((s) => [s.stage, s])),
    [stages],
  );
  const effectiveLive = isLiveRunning && !isPaused;
  const animateLive = effectiveLive && !stillMotion;

  const urgentRequest = openHumanRequests[0] ?? null;
  const totalOpenCount = openHumanRequests.length;
  const urgentMeta = urgentRequest
    ? describeUrgentCallout(
        urgentRequest.item.kind,
        Boolean(
          urgentRequest.item.direct_waiters?.some(
            (w) => w.wait_scope === "quest",
          ),
        ),
      )
    : null;

  const completionPhase = completionView
    ? resolveQuestCompletionPhase(completionView)
    : null;
  const completionTitle =
    typeof completionView?.candidate_completion.title === "string" &&
    completionView.candidate_completion.title.trim().length > 0
      ? completionView.candidate_completion.title.trim()
      : "研究成果已整理完毕，请审阅决定";

  const hasTier2 =
    authoritativeBlocks.length > 0 ||
    urgentRequest !== null ||
    completionPhase === "awaiting" ||
    completionPhase === "verifying" ||
    completionPhase === "ended";

  return (
    <section
      aria-label="研究目标、当前轮次四阶段与重点行动区"
      className="shrink-0 space-y-2 pb-2 min-w-0"
    >
      {/* Tier 0: Unmistakable Full Research Goal Anchor + Version Pill (Shown ONCE, fully readable!) */}
      <div
        data-testid="goal-anchor-strip"
        className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5 rounded-[14px] border border-mr-border bg-mr-surface px-3.5 py-2 shadow-mr-card min-w-0"
      >
        <div className="flex items-start gap-2.5 min-w-0 flex-1">
          <span className="mt-0.5 inline-flex items-center gap-1 rounded-[7px] bg-mr-surface-muted px-2 py-0.5 text-[12px] font-semibold text-mr-ink-secondary shrink-0">
            <Target className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
            <span>研究目标</span>
          </span>
          <p
            data-testid="goal-full-text"
            className="m-0 text-[13.5px] leading-[1.52] font-medium text-mr-ink min-w-0 flex-1"
          >
            {goalText}
          </p>
        </div>

        <button
          type="button"
          onClick={onOpenGoalHistory}
          data-testid="compact-goal-pill"
          title="查看目标背景、完成标准及 v1→v2 演进历史"
          className="inline-flex items-center gap-1.5 rounded-[9px] border border-mr-border bg-mr-surface-subtle px-2.5 py-1 text-[12px] font-medium text-mr-ink-secondary hover:border-mr-accent-border hover:bg-mr-accent-soft/55 hover:text-mr-accent-fg-soft transition-colors cursor-pointer shrink-0"
        >
          <span className="font-mono font-semibold text-mr-accent-fg-soft">
            {goalVersion}
          </span>
          <span className="text-mr-divider" aria-hidden="true">
            ·
          </span>
          <History className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            {goalVersionCount > 1
              ? `共 ${goalVersionCount} 版 · 背景与历史`
              : "查看背景与标准"}
          </span>
        </button>
      </div>

      {/* Tier 1: Unified 4-Stage Cycle Module (Compact Cycle Header + Connected Luminous Track + 4 Stage Cards) */}
      <div className="rounded-[16px] border border-mr-border bg-mr-surface/95 p-2.5 shadow-mr-card space-y-2 min-w-0">
        {/* Cycle Context + Overall Elapsed Clock */}
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-0.5 min-w-0">
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <span className="inline-flex items-center gap-1 rounded-full bg-mr-accent-soft px-2 py-0.5 text-[12px] font-semibold text-mr-accent-fg-soft shrink-0 mr-tabular">
              <MetaTrace
                variant="active"
                working={effectiveLive}
                active={false}
                className="h-3.5 w-3.5"
              />
              <span>{cycleLabel}</span>
            </span>

            <button
              type="button"
              onClick={onInspectQuestionOverview}
              data-testid="question-overview-trigger"
              title="点击查看当前子课题概览"
              className="truncate text-left text-[13px] leading-[1.35] font-semibold text-mr-ink hover:text-mr-accent-fg-soft transition-colors cursor-pointer min-w-0"
            >
              {questionTitle}
            </button>
          </div>

          <div className="flex items-center gap-2.5 text-[12px] text-mr-ink-secondary shrink-0">
            {effectiveLive ? (
              <span
                data-testid="heartbeat-indicator"
                className="inline-flex items-center gap-1.5 rounded-full bg-mr-surface-subtle border border-mr-divider px-2 py-0.5 text-[12px] font-medium text-mr-accent-fg-soft"
              >
                <LivingCadenceBars color="#5349D6" active={animateLive} />
                <span>运行中</span>
              </span>
            ) : null}
            <span
              className="inline-flex items-center gap-1 font-mono text-[12px] font-medium text-mr-ink mr-tabular whitespace-nowrap"
              aria-label="本轮已运行耗时"
            >
              <Clock
                className="h-3.5 w-3.5 text-mr-ink-muted shrink-0"
                aria-hidden="true"
              />
              <span>{formatElapsedDuration(elapsedSeconds)}</span>
            </span>
          </div>
        </div>

        {/* Sculptural Smooth Optical Arch Canopy (Pure G2-continuous cubic Bézier arch peaking gracefully over active stage; zero stiff straight lines, zero harsh ticks, fluid kinetic comet) */}
        {(() => {
          const runningIdx = STAGE_ORDER.findIndex(
            (key) => byStage.get(key)?.status === "running",
          );
          const blockedIdx = STAGE_ORDER.findIndex(
            (key) => byStage.get(key)?.status === "blocked",
          );
          const activeIdx = STAGE_ORDER.findIndex(
            (key) => byStage.get(key)?.status === "active",
          );
          const allCompleted = STAGE_ORDER.every((key) => {
            const st = byStage.get(key)?.status;
            return st === "completed" || st === "skipped";
          });
          const focusIdx =
            runningIdx >= 0
              ? runningIdx
              : blockedIdx >= 0
                ? blockedIdx
                : activeIdx >= 0
                  ? activeIdx
                  : -1;
          const isRunningLive = runningIdx >= 0 && !isPaused;
          const isRunningPaused = runningIdx >= 0 && isPaused;

          // Center of the focused stage card across the 1000-unit span (125, 375, 625, 875; centered 500 if idle/allCompleted)
          const peakX = focusIdx >= 0 ? focusIdx * 250 + 125 : 500;
          const peakY = focusIdx >= 0 ? 6 : 12;
          const baseY = 35;

          // Pure G2-continuous organic cubic Bézier arch (horizontal tangents at left foot, crown apex, and right foot)
          const leftC1X = Math.round(peakX * 0.44);
          const leftC2X = Math.round(peakX * 0.64);
          const rightSpan = 1000 - peakX;
          const rightC1X = Math.round(peakX + rightSpan * 0.36);
          const rightC2X = Math.round(peakX + rightSpan * 0.56);

          const SMOOTH_ARCH = `M 0,${baseY} C ${leftC1X},${baseY} ${leftC2X},${peakY} ${peakX},${peakY} C ${rightC1X},${peakY} ${rightC2X},${baseY} 1000,${baseY}`;
          const SMOOTH_ARCH_FILL = `${SMOOTH_ARCH} L 1000,${baseY} L 0,${baseY} Z`;

          // Subtle inner silk echo contour for optical glass depth (no vertical wobble)
          const echoPeakY = peakY + 7;
          const ECHO_ARCH = `M 40,${baseY} C ${Math.round(40 + (peakX - 40) * 0.46)},${baseY} ${Math.round(40 + (peakX - 40) * 0.68)},${echoPeakY} ${peakX},${echoPeakY} C ${Math.round(peakX + (960 - peakX) * 0.32)},${echoPeakY} ${Math.round(peakX + (960 - peakX) * 0.54)},${baseY} 960,${baseY}`;

          // Energized runway: smoothly sweeps from left origin over the graceful crest right past the focused stage
          const activeColor =
            blockedIdx >= 0
              ? "#9E2F2B"
              : isRunningPaused
                ? "#9A4E07"
                : allCompleted
                  ? "#156B54"
                  : "#5349D6";

          const activeGlow =
            blockedIdx >= 0
              ? "#D15853"
              : isRunningPaused
                ? "#D97706"
                : allCompleted
                  ? "#3ECFB2"
                  : "#8B7FF6";

          const gradPrefix = "mr-canopy";

          return (
            <div
              aria-hidden="true"
              data-testid="cycle-nonlinear-ribbon"
              className="relative h-[38px] w-full select-none -mb-0.5"
            >
              <svg
                viewBox="0 0 1000 38"
                preserveAspectRatio="none"
                className="block h-full w-full overflow-visible"
              >
                <defs>
                  {/* Soft translucent glass canopy veil fading effortlessly into card space */}
                  <linearGradient id={`${gradPrefix}-veil`} x1="0%" y1="0%" x2="0%" y2="100%">
                    <stop offset="0%" stopColor={activeGlow} stopOpacity={isRunningLive ? "0.18" : "0.11"} />
                    <stop offset="68%" stopColor={activeGlow} stopOpacity="0.035" />
                    <stop offset="100%" stopColor={activeGlow} stopOpacity="0" />
                  </linearGradient>

                  {/* Soft horizon fade hairline (no rigid end-to-end wireframe bar) */}
                  <linearGradient id={`${gradPrefix}-horizon`} x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#DCE3F0" stopOpacity="0" />
                    <stop offset="14%" stopColor="#DCE3F0" stopOpacity="0.7" />
                    <stop offset="86%" stopColor="#DCE3F0" stopOpacity="0.7" />
                    <stop offset="100%" stopColor="#DCE3F0" stopOpacity="0" />
                  </linearGradient>

                  {/* Smooth mineral-to-ultraviolet luminous ribbon stroke (quiet resting arch so the kinetic comet pops) */}
                  <linearGradient id={`${gradPrefix}-track`} x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#3ECFB2" stopOpacity="0.45" />
                    <stop offset="36%" stopColor="#5A97F5" stopOpacity="0.52" />
                    <stop offset="68%" stopColor={activeColor} stopOpacity="0.58" />
                    <stop offset="100%" stopColor="#CBD5E1" stopOpacity="0.34" />
                  </linearGradient>

                  {/* High-contrast fluid kinetic comet body gradient */}
                  <linearGradient id={`${gradPrefix}-comet`} x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#1CA58D" />
                    <stop offset="36%" stopColor="#3574E8" />
                    <stop offset="72%" stopColor="#4A3FD6" />
                    <stop offset="100%" stopColor="#7E72F8" />
                  </linearGradient>

                  {/* Gentle optical refraction bloom ONLY for the moving comet glow */}
                  <filter id={`${gradPrefix}-bloom`} x="-8%" y="-60%" width="116%" height="220%">
                    <feGaussianBlur stdDeviation="2.8" />
                  </filter>
                </defs>

                {/* Whisper-soft horizon baseline fading out at both edges */}
                <line
                  x1="0"
                  y1={baseY}
                  x2="1000"
                  y2={baseY}
                  stroke={`url(#${gradPrefix}-horizon)`}
                  strokeWidth="1"
                  vectorEffect="non-scaling-stroke"
                />

                {/* Translucent luminous canopy fill smoothly hugging the arch */}
                <path d={SMOOTH_ARCH_FILL} fill={`url(#${gradPrefix}-veil)`} />

                {/* Subtle secondary glass depth contour */}
                <path
                  d={ECHO_ARCH}
                  fill="none"
                  stroke={activeGlow}
                  strokeOpacity="0.14"
                  strokeWidth="1"
                  vectorEffect="non-scaling-stroke"
                />

                {/* Primary silky G2-continuous optical arch contour */}
                <path
                  d={SMOOTH_ARCH}
                  fill="none"
                  stroke={
                    blockedIdx >= 0 || isRunningPaused || allCompleted
                      ? activeColor
                      : `url(#${gradPrefix}-track)`
                  }
                  strokeOpacity={isRunningLive ? "0.75" : "0.68"}
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  vectorEffect="non-scaling-stroke"
                />

                {/* Fluid Nonlinear Kinetic Comet gliding across the smooth arch (soft bloom + crisp luminous body + subtle leading crest glint) */}
                {isRunningLive ? (
                  <>
                    <path
                      d={SMOOTH_ARCH}
                      pathLength={100}
                      fill="none"
                      stroke={`url(#${gradPrefix}-comet)`}
                      strokeOpacity="0.56"
                      strokeWidth="7.5"
                      strokeLinecap="round"
                      filter={`url(#${gradPrefix}-bloom)`}
                      vectorEffect="non-scaling-stroke"
                      data-motion-active={animateLive ? "true" : "false"}
                      className="mr-arch-bolt-wake"
                    />
                    <path
                      d={SMOOTH_ARCH}
                      pathLength={100}
                      fill="none"
                      stroke={`url(#${gradPrefix}-comet)`}
                      strokeWidth="3.6"
                      strokeLinecap="round"
                      vectorEffect="non-scaling-stroke"
                      data-motion-active={animateLive ? "true" : "false"}
                      className="mr-arch-bolt-core"
                    />
                    <path
                      d={SMOOTH_ARCH}
                      pathLength={100}
                      fill="none"
                      stroke="#EEF2FF"
                      strokeOpacity="0.95"
                      strokeWidth="2.4"
                      strokeLinecap="round"
                      vectorEffect="non-scaling-stroke"
                      data-motion-active={animateLive ? "true" : "false"}
                      className="mr-arch-bolt-tip"
                    />
                  </>
                ) : null}
              </svg>
            </div>
          );
        })()}

        {/* 4 Equal-Width Crisp Stage Cards (Unified calm instrument aesthetic) */}
        <nav
          aria-label="本轮四阶段主卡片"
          data-testid="four-stage-cards"
          className="grid grid-cols-2 lg:grid-cols-4 gap-2 min-w-0"
        >
          {STAGE_ORDER.map((stageKey) => {
            const meta = STAGE_META[stageKey];
            const item = byStage.get(stageKey) ?? {
              stage: stageKey,
              status: "idle" as const,
            };
            const isRunning = item.status === "running" && !isPaused;
            const isPausedHere = item.status === "running" && isPaused;
            const isBlocked = item.status === "blocked";
            const isCompleted = item.status === "completed";
            const isSkipped = item.status === "skipped";
            const isActive = item.status === "active";
            const isSelected = selectedStage === stageKey;
            const isHighlighted = isRunning || isActive || isPausedHere;
            const hasResult =
              isCompleted || isActive || isRunning || isBlocked || isPausedHere;

            return (
              <div
                key={stageKey}
                data-command-stage={stageKey}
                data-command-status={item.status}
                data-motion-active={isRunning && animateLive ? "true" : "false"}
                className={cn(
                  "group relative flex min-h-[82px] min-w-0 flex-col justify-between overflow-hidden rounded-[12px] border px-2.5 py-2 transition-[border-color,box-shadow,background-color] duration-150",
                  isBlocked
                    ? "border-mr-blocker-border bg-mr-blocker-bg/65"
                    : isRunning
                      ? "mr-active-stage-halo border-mr-accent-border bg-gradient-to-b from-[#F5F4FF] to-white"
                      : isHighlighted
                        ? "border-mr-accent-border bg-mr-accent-soft/35"
                        : isSelected
                          ? "border-mr-border-strong bg-mr-surface-subtle"
                          : "border-mr-divider bg-mr-surface-subtle/50 hover:bg-mr-surface hover:border-mr-border",
                )}
              >
                {/* Synchronized Fluid Top-Edge Light Sweep + Crisp Prism Sheen across Active Running Stage Card */}
                {isRunning ? (
                  <>
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-x-0 top-0 h-[2px] overflow-hidden"
                    >
                      <span
                        data-motion-active={animateLive ? "true" : "false"}
                        style={{
                          background:
                            "linear-gradient(90deg, transparent 0%, #5A97F5 28%, #5349D6 62%, #C7D2FE 88%, transparent 100%)",
                        }}
                        className="mr-stage-edge-sweep block h-full w-[58%]"
                      />
                    </span>
                    <span
                      aria-hidden="true"
                      data-motion-active={animateLive ? "true" : "false"}
                      style={{
                        background:
                          "linear-gradient(105deg, transparent 16%, rgba(90,151,245,0.08) 42%, rgba(255,255,255,0.74) 52%, rgba(139,127,246,0.09) 62%, transparent 82%)",
                      }}
                      className="mr-stage-card-sheen pointer-events-none absolute inset-y-0 left-0 w-[62%]"
                    />
                  </>
                ) : null}

                {/* Top Row: Stage Index + Name + Crisp Status */}
                <div className="flex items-center justify-between gap-1.5 min-w-0">
                  <button
                    type="button"
                    onClick={() => onSelectStage(stageKey)}
                    aria-current={isRunning || isActive ? "step" : undefined}
                    aria-pressed={isSelected}
                    className="flex items-baseline gap-1.5 min-w-0 text-left cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent"
                  >
                    <span className="font-mono text-[12px] font-medium text-mr-ink-muted mr-tabular shrink-0">
                      {meta.index}
                    </span>
                    <span
                      className={cn(
                        "truncate text-[13.5px] leading-[1.3] font-semibold tracking-[-0.01em]",
                        isBlocked
                          ? "text-mr-blocker-fg"
                          : isRunning || isActive
                            ? "text-mr-accent-fg-soft"
                            : "text-mr-ink",
                      )}
                    >
                      {meta.englishName}
                    </span>
                  </button>

                  <span
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[12px] leading-[1.15] font-medium shrink-0",
                      isRunning
                        ? "bg-white text-mr-accent-fg-soft border border-mr-accent-border/80 font-semibold"
                        : isPausedHere
                          ? "bg-mr-caution-bg text-mr-caution-fg"
                          : isBlocked
                            ? "bg-mr-blocker-bg text-mr-blocker-fg"
                            : isCompleted
                              ? "text-mr-ink-secondary"
                              : "text-mr-ink-muted",
                    )}
                  >
                    {isRunning ? (
                      <>
                        <LivePulseBeacon
                          color="#5349D6"
                          active={!stillMotion}
                          size="sm"
                        />
                        <span>推进中</span>
                      </>
                    ) : isPausedHere ? (
                      <span>已暂停</span>
                    ) : isCompleted ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-mr-committed-fg shrink-0" aria-hidden="true" />
                        <span>已完成</span>
                      </>
                    ) : isSkipped ? (
                      <>
                        <SkipForward className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>已跳过</span>
                      </>
                    ) : isBlocked ? (
                      <>
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>受阻</span>
                      </>
                    ) : isActive ? (
                      <span>当前</span>
                    ) : (
                      <span>待进入</span>
                    )}
                  </span>
                </div>

                {/* Middle Row: Chinese Label + Result Trigger */}
                <div className="flex items-center justify-between gap-2 min-w-0">
                  <button
                    type="button"
                    onClick={() => onSelectStage(stageKey)}
                    className="truncate text-left text-[12px] leading-[1.35] text-mr-ink-muted hover:text-mr-ink cursor-pointer"
                  >
                    {meta.label}
                  </button>

                  {hasResult ? (
                    <button
                      type="button"
                      onClick={() => onInspectStageResult(stageKey)}
                      aria-label={`查看 ${meta.label} 正式结果`}
                      title={`查看 ${meta.label} 正式结果`}
                      className="inline-flex items-center gap-1 rounded-[6px] px-1.5 py-0.5 text-[12px] font-medium text-mr-ink-muted hover:bg-white hover:text-mr-accent-fg-soft transition-colors cursor-pointer shrink-0"
                    >
                      <FileText className="h-3 w-3" aria-hidden="true" />
                      <span>结果</span>
                    </button>
                  ) : null}
                </div>

                {/* Bottom Row: Concise 1-line status or stage summary */}
                <button
                  type="button"
                  onClick={() => onSelectStage(stageKey)}
                  className={cn(
                    "m-0 truncate text-left text-[12px] leading-[1.4] cursor-pointer",
                    isRunning
                      ? "font-medium text-mr-ink"
                      : "text-mr-ink-secondary hover:text-mr-ink",
                  )}
                >
                  {item.caption ?? meta.description}
                </button>
              </div>
            );
          })}
        </nav>
      </div>

      {/* Tier 2: Unmistakable, Self-Explanatory Action Callout (Zero guesswork for a newcomer; strictly non-red for HumanRequest!) */}
      {hasTier2 ? (
        <div className="space-y-2 min-w-0" data-testid="pinned-action-strip">
          {/* Authoritative Blocks (Brick Red, whole-card lock) */}
          {authoritativeBlocks.map((block) => (
            <div key={block.block_id} className="space-y-1">
              <AuthoritativeBlockCard
                block={block}
                lockController={blockLockController}
                onAction={onResolveBlock}
              />
              <div className="flex items-center justify-end gap-2 px-1 text-[12px] text-mr-ink-muted">
                <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={simulateConflict409}
                    onChange={onToggleSimulateConflict409}
                    className="h-3.5 w-3.5 accent-mr-accent cursor-pointer"
                  />
                  <span>预览模式：下次点击模拟 409 版本代次冲突反馈</span>
                </label>
              </div>
            </div>
          ))}

          {/* Single Most Urgent Open Human Request — Unmistakable Tinted Callout Card (Never Red) */}
          {urgentRequest && urgentMeta ? (
            <div
              role="region"
              aria-label="需要你拍板的研究事项"
              data-testid="urgent-human-request-bar"
              className={cn(
                "flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-[14px] border border-l-[4px] px-4 py-2.5 shadow-[0_6px_22px_rgba(138,74,8,0.08)] min-w-0",
                urgentMeta.isCaution
                  ? "border-mr-caution-border border-l-[#9A4E07] bg-gradient-to-r from-[#FEF6E6] via-[#FFFBF2] to-white"
                  : "border-mr-accent-border border-l-[#5349D6] bg-gradient-to-r from-[#F0EFFF] via-[#F8F7FF] to-white",
              )}
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <span
                    className={cn(
                      "inline-flex items-center gap-1.5 font-semibold",
                      urgentMeta.isCaution
                        ? "text-mr-caution-fg"
                        : "text-mr-accent-fg-soft",
                    )}
                  >
                    <BellRing
                      data-motion-active={animateLive ? "true" : "false"}
                      className="mr-orbit-breath h-3.5 w-3.5 shrink-0"
                      aria-hidden="true"
                    />
                    <span>{urgentMeta.headline}</span>
                  </span>
                  <span aria-hidden="true" className="text-mr-border-strong">
                    ·
                  </span>
                  <span className="text-mr-ink-secondary">
                    {urgentMeta.scopeExplanation}
                  </span>
                </div>

                <p className="m-0 text-[14px] leading-[1.45] font-semibold text-mr-ink truncate">
                  {urgentRequest.item.obligation}
                </p>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                {totalOpenCount > 1 ? (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => onOpenHumanRequestModal(undefined, true)}
                    className="h-9 bg-white/90"
                  >
                    查看全部待办（{totalOpenCount}）
                  </Button>
                ) : null}
                <Button
                  variant={urgentMeta.isCaution ? "caution" : "primary"}
                  size="md"
                  onClick={() =>
                    onOpenHumanRequestModal(
                      urgentRequest.item.request_ref,
                      false,
                    )
                  }
                  className="shadow-sm font-semibold"
                >
                  <span>{urgentMeta.ctaLabel}</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </Button>
              </div>
            </div>
          ) : null}

          {/* Awaiting / Verifying Quest Completion (Warm Amber Gold, NEVER Forest Green) */}
          {completionView &&
          (completionPhase === "awaiting" || completionPhase === "verifying") ? (
            <div
              role="region"
              aria-label="待你确认结题提醒"
              data-testid="awaiting-completion-bar"
              className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-[14px] border border-mr-caution-border border-l-[4px] border-l-[#9A4E07] bg-gradient-to-r from-[#FEF6E6] via-[#FFFBF2] to-white px-4 py-2.5 shadow-[0_6px_22px_rgba(138,74,8,0.08)] min-w-0"
            >
              <div className="flex flex-wrap items-center gap-2 min-w-0 flex-1">
                <Badge
                  tone={completionPhase === "verifying" ? "running" : "caution"}
                  dot
                >
                  {completionPhase === "verifying"
                    ? "结题核验归档中"
                    : "需要你确认结题"}
                </Badge>
                <FileCheck2
                  className="h-4 w-4 text-mr-caution-fg shrink-0"
                  aria-hidden="true"
                />
                <span className="text-[14px] font-semibold text-mr-ink truncate">
                  {completionTitle}
                </span>
                {completionView.pending_guidance?.has_pending ? (
                  <Badge tone="accent">
                    待审批期间新收到 {completionView.pending_guidance.pending_count ?? 1} 项指导
                  </Badge>
                ) : null}
              </div>

              <Button
                variant="caution"
                size="md"
                onClick={onOpenCompletionModal}
                className="font-semibold"
              >
                <span>审阅报告并决定是否结题</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </div>
          ) : null}

          {/* Ended / Archived Quest Banner (Forest Emerald + direct deliverable downloads) */}
          {completionView && completionPhase === "ended" ? (
            <div
              role="region"
              aria-label="项目已结题归档"
              data-testid="ended-archive-bar"
              className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-[14px] border border-mr-committed-border border-l-[4px] border-l-[#156B54] bg-mr-committed-bg/80 px-4 py-2.5 shadow-mr-card min-w-0"
            >
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <Badge tone="committed" dot>
                  已确认结题并归档
                </Badge>
                <CheckCircle2
                  className="h-4 w-4 text-mr-committed-fg shrink-0"
                  aria-hidden="true"
                />
                <span className="text-[14px] font-semibold text-mr-ink truncate">
                  {completionTitle}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                {(completionView.candidate_completion.deliverables ?? []).map(
                  (item, idx) => (
                    <button
                      key={`${item.version_ref}:${idx}`}
                      type="button"
                      onClick={() =>
                        onDownloadDeliverable(
                          item.title || item.path || item.version_ref,
                          item.path ?? undefined,
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-[9px] border border-mr-committed-border bg-mr-surface px-2.5 py-1 text-[12px] font-medium text-mr-committed-fg hover:bg-mr-committed-bg transition-colors cursor-pointer"
                    >
                      <Download
                        className="h-3.5 w-3.5 shrink-0"
                        aria-hidden="true"
                      />
                      <span className="max-w-[160px] truncate">
                        {item.path?.split("/").pop() ?? item.title ?? "交付原件"}
                      </span>
                    </button>
                  ),
                )}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={onOpenCompletionModal}
                >
                  查看归档单
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
