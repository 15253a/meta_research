import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export type ProgressTone =
  | "accent"
  | "running"
  | "committed"
  | "caution"
  | "blocker"
  | "idea"
  | "plan"
  | "bundle"
  | "reasoning";

const TONE_COLOR: Record<ProgressTone, string> = {
  accent: "#5349D6",
  running: "#159987",
  committed: "#156B54",
  caution: "#9A4E07",
  blocker: "#9E2F2B",
  idea: "#3ECFB2",
  plan: "#5A97F5",
  bundle: "#9183F9",
  reasoning: "#F0A96C",
};

export type ProgressBarProps = {
  /** Determinate value between 0 and 100 (use ONLY when backed by real counts/duration — never fabricate fake percentages). */
  value?: number | null;
  /** Indeterminate flowing beam for live running / verifying / streaming states without known percentage. */
  indeterminate?: boolean;
  tone?: ProgressTone;
  size?: "xs" | "sm" | "md";
  /** Accessible label describing what is progressing. */
  label: string;
  /** Optional concise right-aligned readout (e.g., "3 / 5 项" or "流式推进中"). */
  readout?: string;
  /** Render edge-flush square ends when integrated along card top/bottom frame. */
  flush?: boolean;
  className?: string;
};

/**
 * Lumen Workspace 2.0 progress bar on mist-blue neutral track (#EEF1F8) supporting
 * honest determinate fills and calm single-focus indeterminate flow (freezes at 45% in still mode).
 */
export function ProgressBar({
  value = null,
  indeterminate = false,
  tone = "running",
  size = "sm",
  label,
  readout,
  flush = false,
  className,
}: ProgressBarProps) {
  const fill = TONE_COLOR[tone];
  const clamped =
    typeof value === "number" && Number.isFinite(value)
      ? Math.max(0, Math.min(100, value))
      : 0;
  const heightClass = size === "xs" ? "h-[2.5px]" : size === "md" ? "h-2" : "h-1.5";
  const radiusClass = flush ? "rounded-none" : "rounded-full";

  return (
    <div className={cn("w-full min-w-0", readout ? "space-y-1.5" : "", className)}>
      {readout ? (
        <div className="flex items-center justify-between gap-2 text-[12px] leading-[1.35]">
          <span className="font-medium text-mr-ink-secondary">{label}</span>
          <span className="font-mono font-medium text-mr-ink mr-tabular">{readout}</span>
        </div>
      ) : null}

      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={indeterminate ? undefined : 0}
        aria-valuemax={indeterminate ? undefined : 100}
        aria-valuenow={indeterminate ? undefined : Math.round(clamped)}
        className={cn(
          "relative w-full overflow-hidden bg-mr-surface-muted",
          heightClass,
          radiusClass,
        )}
      >
        {indeterminate ? (
          <div
            data-motion-active="true"
            style={{ backgroundColor: fill }}
            className={cn(
              "mr-progress-flow absolute inset-y-0 left-0 w-[38%]",
              radiusClass,
            )}
          />
        ) : (
          <div
            style={{
              width: `${clamped}%`,
              backgroundColor: fill,
            }}
            className={cn(
              "h-full transition-[width] duration-300 ease-out",
              radiusClass,
            )}
          />
        )}
      </div>
    </div>
  );
}
