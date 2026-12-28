import * as React from "react";
import { AlertTriangle, Check, Clock, SkipForward } from "lucide-react";
import { cn } from "@/design-system/lib/cn";
import { MetaTrace } from "./meta-trace";
import { LivePulseBeacon } from "./runtime-pulse";
import {
  formatElapsedDuration,
  STAGE_META,
  STAGE_ORDER,
  type StageKey,
} from "./semantic";

export type StageStepStatus =
  | "idle"
  | "active"
  | "running"
  | "completed"
  | "skipped"
  | "blocked";

export type SpectrumStageItem = {
  stage: StageKey;
  status: StageStepStatus;
  /** Optional concise note shown in card subtitle or accessible title (e.g., "3 条候选路线已接纳"). */
  caption?: string;
};

export type SpectrumStageRailProps = {
  stages: readonly SpectrumStageItem[];
  selectedStage?: StageKey | null;
  onSelectStage?: (stage: StageKey) => void;
  /** Active task/stage elapsed seconds rendered in tabular-nums. */
  elapsedSeconds?: number | null;
  /** Optional cycle ordinal label on top-left (e.g. "第 2 轮"). */
  cycleLabel?: string | null;
  /**
   * "spectrum" (default): Iconic Lumen 76px silk 4-color glowing curve SVG + 4 airy stage cards.
   * "compact": Single-row 46px proportional 4-lane pipeline rail for deep sub-views.
   */
  variant?: "spectrum" | "compact";
  /** Strip outer floating card border/shadow when embedded directly inside a hero panel like StatusHome. */
  frameless?: boolean;
  className?: string;
};

/** Exact smooth 4-wave decorative spectrum geometry faithfully inherited from Lumen Spectrum.tsx. */
const SPECTRUM_CURVES: readonly string[] = [
  "M0,72 C55,72 95,10 158,8 S240,72 370,72",
  "M170,72 C230,72 275,5 335,3 S415,72 530,72",
  "M390,72 C450,72 495,2 558,1 S635,72 740,72",
  "M590,72 C648,72 685,9 745,7 S793,72 800,72",
];

function stageStatusCopy(status: StageStepStatus): string {
  switch (status) {
    case "running":
      return "当前推进中";
    case "active":
      return "当前阶段";
    case "completed":
      return "已完成";
    case "skipped":
      return "本轮跳过";
    case "blocked":
      return "已暂停受阻";
    default:
      return "待进入";
  }
}

/**
 * Lumen Workspace 2.0 Spectrum Stage Rail.
 * Default "spectrum" mode elevates the signature 76px 4-color silk spectrum curve
 * (#3ECFB2 / #5A97F5 / #9183F9 / #F0A96C) with a single restrained `.mr-spectrum-light` beam
 * sweeping along the active stage curve (obeys still-picture & prefers-reduced-motion)
 * above 4 airy rounded-14px stage cards.
 * "compact" mode offers the 46px single-row proportional 4-lane stepper for dense sub-pages.
 */
export function SpectrumStageRail({
  stages,
  selectedStage = null,
  onSelectStage,
  elapsedSeconds,
  cycleLabel,
  variant = "spectrum",
  frameless = false,
  className,
}: SpectrumStageRailProps) {
  const gradientPrefix = React.useId().replace(/:/g, "");
  const byKey = new Map(stages.map((item) => [item.stage, item]));
  const runningItem = stages.find((item) => item.status === "running");
  const activeOrBlockedItem =
    runningItem ??
    stages.find((item) => item.status === "active") ??
    stages.find((item) => item.status === "blocked") ??
    null;
  const focusStage: StageKey | null =
    activeOrBlockedItem?.stage ?? selectedStage ?? null;
  const isAnyRunning = Boolean(runningItem);
  const completedCount = stages.filter(
    (item) => item.status === "completed" || item.status === "skipped",
  ).length;

  if (variant === "compact") {
    return (
      <div
        role="navigation"
        aria-label="四阶段紧凑进程轨"
        className={cn(
          "@container flex flex-col sm:flex-row sm:items-stretch overflow-hidden rounded-[14px] border border-mr-border bg-mr-surface shadow-mr-card min-w-0",
          className,
        )}
      >
        {cycleLabel ? (
          <div className="flex items-center gap-1.5 px-3 py-2 sm:py-0 sm:min-h-[46px] border-b sm:border-b-0 sm:border-r border-mr-divider shrink-0 bg-mr-surface">
            <MetaTrace
              variant="active"
              working={isAnyRunning}
              active={false}
              className="h-4 w-4 text-mr-accent-fg-soft"
            />
            <span className="text-[13px] leading-[1.35] font-semibold text-mr-ink whitespace-nowrap mr-tabular">
              {cycleLabel}
            </span>
          </div>
        ) : null}

        <ol className="m-0 p-0 list-none grid flex-1 grid-cols-2 sm:grid-cols-4 divide-x divide-y sm:divide-y-0 divide-mr-divider min-w-0">
          {STAGE_ORDER.map((stageKey) => {
            const meta = STAGE_META[stageKey];
            const item = byKey.get(stageKey) ?? { stage: stageKey, status: "idle" as const };
            const isSelected = selectedStage === stageKey;
            const isRunning = item.status === "running";
            const isActive = item.status === "active";
            const isBlocked = item.status === "blocked";
            const isCompleted = item.status === "completed";
            const isSkipped = item.status === "skipped";

            const laneBg = isBlocked
              ? "#FDF1F0"
              : isRunning || isActive
                ? meta.softBg
                : isSelected
                  ? "#F7F9FD"
                  : undefined;

            return (
              <li key={stageKey} className="min-w-0 flex">
                <button
                  type="button"
                  onClick={() => onSelectStage?.(stageKey)}
                  aria-current={isRunning || isActive ? "step" : undefined}
                  aria-pressed={onSelectStage ? isSelected : undefined}
                  title={item.caption ? `${meta.label} · ${item.caption}` : meta.label}
                  style={{ backgroundColor: laneBg }}
                  className={cn(
                    "relative flex w-full min-h-[46px] items-center justify-between gap-1.5 px-3 pb-2.5 pt-2 text-left transition-colors duration-150 cursor-pointer min-w-0",
                    "focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-mr-accent",
                    !laneBg && "hover:bg-mr-surface-subtle",
                  )}
                >
                  <span className="flex items-baseline gap-1.5 min-w-0">
                    <span
                      style={{
                        color: isBlocked
                          ? "#9E2F2B"
                          : isRunning || isActive || isCompleted || isSelected
                            ? meta.color
                            : undefined,
                      }}
                      className="font-mono text-[12px] leading-[1.35] font-semibold text-mr-ink-muted shrink-0 mr-tabular"
                    >
                      {meta.index}
                    </span>
                    <span
                      className={cn(
                        "truncate text-[13px] leading-[1.35]",
                        isBlocked
                          ? "font-semibold text-mr-blocker-fg"
                          : isRunning || isActive || isSelected
                            ? "font-semibold text-mr-ink"
                            : isCompleted
                              ? "font-medium text-mr-ink"
                              : "font-normal text-mr-ink-secondary",
                      )}
                    >
                      <span className="hidden @[660px]:inline">{meta.label}</span>
                      <span className="inline @[660px]:hidden">{meta.shortLabel}</span>
                    </span>
                  </span>

                  <span className="shrink-0 flex items-center">
                    {isRunning ? (
                      <LivePulseBeacon color={meta.glowColor} active size="sm" />
                    ) : isCompleted ? (
                      <Check
                        aria-label="已完成"
                        className="h-3.5 w-3.5 text-mr-committed-fg"
                      />
                    ) : isSkipped ? (
                      <SkipForward
                        aria-label="已跳过"
                        className="h-3.5 w-3.5 text-mr-ink-muted"
                      />
                    ) : isBlocked ? (
                      <AlertTriangle
                        aria-label="受阻"
                        className="h-3.5 w-3.5 text-mr-blocker-fg"
                      />
                    ) : null}
                  </span>

                  <span
                    aria-hidden="true"
                    className={cn(
                      "pointer-events-none absolute inset-x-0 bottom-0 overflow-hidden bg-mr-surface-muted",
                      isActive ? "h-[2px]" : "h-[3px]",
                    )}
                  >
                    {isCompleted ? (
                      <span
                        style={{ backgroundColor: meta.glowColor }}
                        className="block h-full w-full"
                      />
                    ) : isRunning ? (
                      <span
                        data-motion-active="true"
                        style={{ backgroundColor: meta.glowColor }}
                        className="mr-progress-flow absolute inset-y-0 left-0 w-[44%]"
                      />
                    ) : isActive ? (
                      <span
                        style={{ backgroundColor: meta.glowColor }}
                        className="block h-full w-full"
                      />
                    ) : isBlocked ? (
                      <span className="block h-full w-full bg-[#9E2F2B]" />
                    ) : isSkipped ? (
                      <span className="block h-full w-full bg-mr-border-strong" />
                    ) : null}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>

        <div className="flex items-center justify-end gap-2 px-3 py-2 sm:py-0 sm:min-h-[46px] border-t sm:border-t-0 sm:border-l border-mr-divider shrink-0 bg-mr-surface font-mono text-[12px] leading-[1.35] mr-tabular">
          <span className="font-medium text-mr-ink-secondary" aria-label="阶段进度计数">
            {completedCount}/{STAGE_ORDER.length}
          </span>
          {elapsedSeconds !== undefined && elapsedSeconds !== null ? (
            <>
              <span aria-hidden="true" className="h-3.5 w-px bg-mr-divider shrink-0" />
              <span
                className="inline-flex items-center gap-1 font-medium text-mr-ink whitespace-nowrap"
                aria-label="当前已运行耗时"
              >
                <Clock aria-hidden="true" className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" />
                <span>{formatElapsedDuration(elapsedSeconds)}</span>
              </span>
            </>
          ) : null}
        </div>
      </div>
    );
  }

  // Default "spectrum" variant: Iconic Lumen 76px silk glowing curve + 4 airy stage cards
  const activeMeta = focusStage ? STAGE_META[focusStage] : null;
  const activeStatus = focusStage ? byKey.get(focusStage)?.status ?? "idle" : "idle";

  return (
    <section
      aria-label="研究光谱与四阶段导航"
      data-spectrum-variant="lumen-silk"
      className={cn(
        "@container min-w-0",
        !frameless &&
          "rounded-[18px] border border-mr-border bg-mr-surface/92 px-4 pt-4 pb-4 sm:px-5 sm:pt-4 sm:pb-5 shadow-mr-card",
        className,
      )}
    >
      {/* Top caption row: Cycle badge + active stage summary on left, count + tabular clock on right */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 mb-2.5 text-[12px] leading-[1.45]">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          {cycleLabel ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-mr-accent-soft px-2.5 py-0.5 font-semibold text-mr-accent-fg-soft mr-tabular">
              <MetaTrace
                variant="active"
                working={isAnyRunning}
                active={false}
                className="h-3.5 w-3.5 text-mr-accent-fg-soft"
              />
              <span>{cycleLabel}</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
              <MetaTrace
                variant="active"
                working={isAnyRunning}
                active={false}
                className="h-4 w-4 text-mr-accent-fg-soft"
              />
              <span>研究光谱</span>
            </span>
          )}

          {activeMeta ? (
            <span className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
              <span aria-hidden="true" className="h-1 w-1 rounded-full bg-mr-border-strong" />
              <span
                style={{
                  color: activeStatus === "blocked" ? "#9E2F2B" : activeMeta.color,
                }}
                className="font-semibold"
              >
                {activeMeta.englishName} · {activeMeta.label}
              </span>
              <span className="text-mr-ink-muted">（{stageStatusCopy(activeStatus)}）</span>
            </span>
          ) : null}
        </div>

        <div className="flex items-center gap-2.5 font-mono text-[12px] text-mr-ink-muted mr-tabular shrink-0">
          <span aria-label="阶段完成计数">
            已完成 <strong className="font-semibold text-mr-ink">{completedCount}</strong>/
            {STAGE_ORDER.length}
          </span>
          {elapsedSeconds !== undefined && elapsedSeconds !== null ? (
            <>
              <span aria-hidden="true" className="h-3.5 w-px bg-mr-divider" />
              <span
                className="inline-flex items-center gap-1 font-medium text-mr-ink"
                aria-label="当前已运行耗时"
              >
                <Clock className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                <span>{formatElapsedDuration(elapsedSeconds)}</span>
              </span>
            </>
          ) : null}
        </div>
      </div>

      {/* Signature 76px 4-color silk spectrum SVG (decorative, never a fake percentage) */}
      <svg
        viewBox="0 0 800 76"
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
        className="block h-[76px] w-full mt-1 mb-4 overflow-visible"
      >
        <defs>
          {STAGE_ORDER.map((stageKey) => {
            const meta = STAGE_META[stageKey];
            const isFocus = focusStage === stageKey;
            return (
              <linearGradient
                key={stageKey}
                id={`${gradientPrefix}-${stageKey}`}
                x1="0"
                y1="0"
                x2="0"
                y2="1"
              >
                <stop
                  offset="0%"
                  stopColor={meta.glowColor}
                  stopOpacity={isFocus ? "0.26" : "0.10"}
                />
                <stop offset="100%" stopColor={meta.glowColor} stopOpacity="0.015" />
              </linearGradient>
            );
          })}
        </defs>

        <line x1="0" y1="72" x2="800" y2="72" stroke="#DFE4EE" strokeWidth="1" />

        {STAGE_ORDER.map((stageKey, index) => {
          const meta = STAGE_META[stageKey];
          const item = byKey.get(stageKey);
          const isFocus = focusStage === stageKey;
          const isWaveRunning = item?.status === "running";
          const isWaveBlocked = item?.status === "blocked";
          const curve = SPECTRUM_CURVES[index];
          const strokeColor = isWaveBlocked ? "#9E2F2B" : meta.glowColor;

          return (
            <g key={stageKey} data-wave={stageKey}>
              <path d={`${curve}Z`} fill={`url(#${gradientPrefix}-${stageKey})`} />
              <path
                d={curve}
                stroke={strokeColor}
                strokeOpacity={isFocus ? "0.86" : "0.52"}
                strokeWidth={isFocus ? "2.1" : "1.25"}
                fill="none"
                vectorEffect="non-scaling-stroke"
              />
              {isFocus ? (
                <path
                  className="mr-spectrum-light"
                  data-motion-active={isWaveRunning ? "true" : "false"}
                  pathLength={100}
                  d={curve}
                  color={strokeColor}
                  strokeWidth="2.8"
                  fill="none"
                  strokeLinecap="round"
                  vectorEffect="non-scaling-stroke"
                />
              ) : null}
            </g>
          );
        })}
      </svg>

      {/* 4 Airy Rounded-14px Stage Cards with 3px Luminous Top Borders */}
      <nav
        aria-label="本轮四阶段切换"
        className="grid grid-cols-1 gap-2.5 @[440px]:grid-cols-2 @[620px]:grid-cols-4"
      >
        {STAGE_ORDER.map((stageKey) => {
          const meta = STAGE_META[stageKey];
          const item = byKey.get(stageKey) ?? { stage: stageKey, status: "idle" as const };
          const isSelected = selectedStage === stageKey;
          const isRunning = item.status === "running";
          const isActive = item.status === "active";
          const isCompleted = item.status === "completed";
          const isSkipped = item.status === "skipped";
          const isBlocked = item.status === "blocked";
          const highlighted = isRunning || isActive || isSelected;

          const topAccent = isBlocked ? "#9E2F2B" : meta.glowColor;
          const cardBg = isBlocked
            ? "#FDF1F0"
            : highlighted
              ? meta.softBg
              : "#FFFFFF";
          const cardBorder = isBlocked
            ? "#EBC0BD"
            : highlighted
              ? meta.border
              : "#DFE4EE";

          return (
            <button
              key={stageKey}
              type="button"
              onClick={() => onSelectStage?.(stageKey)}
              data-stage={stageKey}
              data-stage-status={item.status}
              aria-current={isRunning || isActive ? "step" : undefined}
              aria-pressed={onSelectStage ? isSelected : undefined}
              style={{
                backgroundColor: cardBg,
                borderColor: cardBorder,
                borderTopColor: topAccent,
              }}
              className={cn(
                "group relative flex min-w-0 flex-col items-stretch rounded-[14px] border border-t-[3px] px-3 @[760px]:px-3.5 pt-2.5 pb-3 text-left cursor-pointer",
                "transition-[background-color,border-color,box-shadow,transform] duration-150 ease-out",
                "hover:shadow-[0_6px_20px_rgba(52,65,95,0.06)]",
                "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
              )}
            >
              {/* Top row: 01-04 index + status dot/check */}
              <div className="flex items-center justify-between gap-2 text-[12px] leading-[1.35]">
                <span
                  style={{ color: isBlocked ? "#9E2F2B" : meta.color }}
                  className="font-mono font-semibold mr-tabular"
                >
                  {meta.index}
                </span>

                <span
                  style={{
                    color: isBlocked
                      ? "#9E2F2B"
                      : isRunning || isActive
                        ? meta.color
                        : undefined,
                  }}
                  className="inline-flex items-center gap-1.5 text-[12px] font-medium text-mr-ink-muted"
                >
                  {isRunning ? (
                    <>
                      <LivePulseBeacon color={meta.glowColor} active size="sm" />
                      <span>推进中</span>
                    </>
                  ) : isCompleted ? (
                    <>
                      <Check
                        aria-hidden="true"
                        className="h-3.5 w-3.5 text-mr-committed-fg"
                      />
                      <span className="text-mr-committed-fg">已完成</span>
                    </>
                  ) : isSkipped ? (
                    <>
                      <SkipForward aria-hidden="true" className="h-3.5 w-3.5" />
                      <span>已跳过</span>
                    </>
                  ) : isBlocked ? (
                    <>
                      <AlertTriangle aria-hidden="true" className="h-3.5 w-3.5" />
                      <span>受阻</span>
                    </>
                  ) : isActive ? (
                    <span>当前阶段</span>
                  ) : (
                    <span>待进入</span>
                  )}
                </span>
              </div>

              {/* English name + restrained MetaTrace */}
              <div className="mt-1.5 flex items-center justify-between gap-1.5">
                <span
                  style={{
                    color: isBlocked
                      ? "#9E2F2B"
                      : highlighted
                        ? meta.color
                        : undefined,
                  }}
                  className="text-[16px] leading-[1.35] font-semibold tracking-[-0.015em] text-mr-ink truncate"
                >
                  {meta.englishName}
                </span>
                {isRunning || isActive ? (
                  <span style={{ color: meta.color }} className="shrink-0">
                    <MetaTrace variant="entry" working={isRunning} className="h-4 w-4" />
                  </span>
                ) : null}
              </div>

              {/* Chinese stage label */}
              <div className="mt-0.5 text-[13px] leading-[1.45] font-medium text-mr-ink-secondary">
                {meta.label}
              </div>

              {/* Concise stage description or live caption (strictly 12px floor) */}
              <p className="mt-1.5 mb-0 text-[12px] leading-[1.55] text-mr-ink-muted line-clamp-2">
                {item.caption ?? meta.description}
              </p>
            </button>
          );
        })}
      </nav>
    </section>
  );
}
