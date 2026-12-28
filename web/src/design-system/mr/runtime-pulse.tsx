import * as React from "react";
import { Clock } from "lucide-react";
import { cn } from "@/design-system/lib/cn";
import { ProgressBar, type ProgressTone } from "@/design-system/ui/progress";
import { MetaTrace } from "./meta-trace";
import { formatElapsedDuration, STAGE_META, type StageKey } from "./semantic";

export type LivePulseBeaconProps = {
  /** Color of the living pulse beacon (defaults to Lumen emerald-teal #159987). */
  color?: string;
  active?: boolean;
  size?: "sm" | "md";
  className?: string;
};

/** Dual-ring scientific radar beacon showing genuine active execution without visual clutter. */
export function LivePulseBeacon({
  color = "#159987",
  active = true,
  size = "sm",
  className,
}: LivePulseBeaconProps) {
  const boxClass = size === "md" ? "h-3 w-3" : "h-2.5 w-2.5";
  const coreClass = size === "md" ? "h-2 w-2" : "h-1.5 w-1.5";
  return (
    <span
      aria-hidden="true"
      className={cn("relative inline-flex shrink-0 items-center justify-center", boxClass, className)}
    >
      {active ? (
        <span
          data-motion-active="true"
          style={{ backgroundColor: color }}
          className="mr-beacon-ring absolute inset-0 rounded-full opacity-50"
        />
      ) : null}
      <span
        style={{ backgroundColor: color }}
        className={cn("relative inline-block rounded-full", coreClass)}
      />
    </span>
  );
}

export type RuntimeCadenceBarsProps = {
  color?: string;
  active?: boolean;
  className?: string;
};

/**
 * Miniature 4-bar instrument cadence indicator exported as standalone primitive.
 * Do not stack alongside a flowing ProgressBar on the same card (single-focus motion rule).
 */
export function RuntimeCadenceBars({
  color = "#159987",
  active = true,
  className,
}: RuntimeCadenceBarsProps) {
  const delays = ["0ms", "180ms", "360ms", "120ms"];
  const heights = ["h-2.5", "h-3.5", "h-3", "h-2"];
  return (
    <span
      aria-hidden="true"
      className={cn("inline-flex h-3.5 items-end gap-[2px] shrink-0", className)}
    >
      {delays.map((delay, idx) => (
        <span
          key={delay}
          data-motion-active={active ? "true" : "false"}
          style={{
            backgroundColor: color,
            animationDelay: active ? delay : undefined,
          }}
          className={cn(
            "mr-cadence-bar w-[2px] rounded-full",
            heights[idx],
            !active && "opacity-40",
          )}
        />
      ))}
    </span>
  );
}

export type LiveActivityStripProps = {
  /** Active stage key for mineral anchor tinting. */
  stage?: StageKey | null;
  /** Concise current active task/agent headline. */
  title: string;
  /** Concise real activity detail. */
  detail: string;
  /** Real elapsed seconds rendered in tabular-nums. */
  elapsedSeconds?: number | null;
  /** Whether execution is live right now (enables single-focus bottom flowing beam). */
  running?: boolean;
  /** Optional honest determinate fraction (0..100) when real step count is known; otherwise indeterminate sweep. */
  progressValue?: number | null;
  progressReadout?: string;
  className?: string;
};

/**
 * Lumen floating telemetry strip with soft rounded-16px surface, luminous 3px left anchor,
 * tabular elapsed readout, and a single-focus bottom progress beam.
 */
export function LiveActivityStrip({
  stage = "bundle",
  title,
  detail,
  elapsedSeconds = null,
  running = true,
  progressValue = null,
  progressReadout,
  className,
}: LiveActivityStripProps) {
  const stageMeta = stage ? STAGE_META[stage] : null;
  const tone: ProgressTone = stage ?? "running";
  const textColor = stageMeta?.color ?? "#0E6378";
  const borderAccent = stageMeta?.glowColor ?? "#159987";

  return (
    <section
      aria-label="当前实时运行态"
      style={{ borderLeftColor: borderAccent }}
      className={cn(
        "relative overflow-hidden rounded-[16px] border border-mr-border border-l-[3px] bg-mr-surface shadow-mr-card min-w-0",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3.5">
        <div className="flex items-start gap-2.5 min-w-0 flex-1">
          <span style={{ color: textColor }} className="mt-0.5 shrink-0">
            <MetaTrace variant="active" working={running} active={false} className="h-5 w-5" />
          </span>

          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span
                style={{ color: textColor }}
                className="text-[12px] leading-[1.35] font-semibold shrink-0"
              >
                {running ? "实时推进中" : "已暂停观察"}
                {stageMeta ? ` · ${stageMeta.index} ${stageMeta.label}` : ""}
              </span>
              <span className="text-[14px] leading-[1.45] font-semibold text-mr-ink break-words">
                {title}
              </span>
            </div>
            <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-secondary">{detail}</p>
          </div>
        </div>

        {progressReadout || elapsedSeconds !== null ? (
          <div className="flex items-center gap-3 shrink-0 font-mono text-[12px] leading-[1.35] mr-tabular">
            {progressReadout ? (
              <span className="font-medium text-mr-ink-secondary">{progressReadout}</span>
            ) : null}
            {progressReadout && elapsedSeconds !== null ? (
              <span aria-hidden="true" className="h-3.5 w-px bg-mr-divider shrink-0" />
            ) : null}
            {elapsedSeconds !== null ? (
              <span className="inline-flex items-center gap-1 font-medium text-mr-ink">
                <Clock className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                <span>{formatElapsedDuration(elapsedSeconds)}</span>
              </span>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* Single-focus 2.5px bottom progress beam */}
      <ProgressBar
        label={running ? `${title} 实时进度` : `${title} 当前进度`}
        value={progressValue}
        indeterminate={running && progressValue === null}
        tone={tone}
        size="xs"
        flush
      />
    </section>
  );
}
