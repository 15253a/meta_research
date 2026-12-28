import * as React from "react";
import type { BundleTargetCounts } from "@/api";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import { Badge } from "@/design-system/ui/badge";
import { ProgressBar } from "@/design-system/ui/progress";
import { cn } from "@/design-system/lib/cn";
import { ExactMetricsTable } from "./exact-metrics-table";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  formatBundleCountParts,
  TARGET_STATUS_META,
  type CanonicalTargetStatus,
} from "./semantic";

export type BundleDistributionBarProps = {
  total: number;
  counts: BundleTargetCounts;
  /** Optional currently filtered status ("all" or specific canonical status). */
  activeStatus?: CanonicalTargetStatus | "all" | null;
  /** Optional interactive filter callback triggered when clicking a legend status item. */
  onSelectStatus?: (status: CanonicalTargetStatus | "all") => void;
  className?: string;
};

/**
 * Airy 8px rounded 4+2 canonical Target distribution bar + borderless inline legend.
 * Running segment carries a subtle emerald-teal sheen; optionally acts as an interactive filter.
 */
export function BundleDistributionBar({
  total,
  counts,
  activeStatus = null,
  onSelectStatus,
  className,
}: BundleDistributionBarProps) {
  const parts = formatBundleCountParts(counts);
  const denom = Math.max(
    total,
    parts.reduce((acc, part) => acc + part.count, 0),
    1,
  );
  const interactive = Boolean(onSelectStatus);

  return (
    <div className={cn("space-y-2.5 min-w-0", className)} data-testid="bundle-distribution-bar">
      <div
        role="img"
        aria-label={`共 ${total} 项工作：${parts.map((p) => `${p.meta.shortLabel} ${p.count}`).join("、")}`}
        className="flex h-2 w-full gap-[2px] overflow-hidden rounded-full bg-mr-surface-muted"
      >
        {parts.map((part) => (
          <div
            key={part.status}
            style={{
              width: `${(part.count / denom) * 100}%`,
              backgroundColor: part.meta.barColor,
            }}
            title={`${part.meta.shortLabel}：${part.count}`}
            className={cn(
              "relative h-full overflow-hidden transition-[width,opacity] duration-300 ease-out",
              activeStatus &&
                activeStatus !== "all" &&
                activeStatus !== part.status &&
                "opacity-35",
            )}
          >
            {part.status === "running" ? (
              <span
                aria-hidden="true"
                data-motion-active="true"
                className="mr-segment-sheen absolute inset-y-0 left-0 w-3/5 bg-gradient-to-r from-transparent via-white/45 to-transparent"
              />
            ) : null}
          </div>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] leading-[1.35] mr-tabular">
        {interactive ? (
          <button
            type="button"
            onClick={() => onSelectStatus?.("all")}
            aria-pressed={activeStatus === "all" || activeStatus === null}
            className={cn(
              "rounded-full px-2.5 py-0.5 font-semibold transition-colors cursor-pointer",
              activeStatus === "all" || activeStatus === null
                ? "bg-mr-accent-soft text-mr-accent-fg-soft"
                : "text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink",
            )}
          >
            共 {total} 项
          </button>
        ) : (
          <span className="font-semibold text-mr-ink">共 {total} 项</span>
        )}

        <span aria-hidden="true" className="h-3 w-px bg-mr-divider shrink-0" />

        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
          {parts.map((part, idx) => {
            const isSelected = activeStatus === part.status;
            const inner = (
              <>
                <span
                  aria-hidden="true"
                  style={{ backgroundColor: part.meta.barColor }}
                  className="inline-block h-2 w-2 rounded-full shrink-0"
                />
                <span>{part.meta.shortLabel}</span>
                <strong className="font-mono font-semibold text-mr-ink">{part.count}</strong>
              </>
            );

            return (
              <React.Fragment key={part.status}>
                {idx > 0 && !interactive ? (
                  <span aria-hidden="true" className="text-mr-ink-muted">
                    ·
                  </span>
                ) : null}
                {interactive ? (
                  <button
                    type="button"
                    onClick={() =>
                      onSelectStatus?.(isSelected ? "all" : part.status)
                    }
                    aria-pressed={isSelected}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 transition-colors cursor-pointer",
                      isSelected
                        ? "bg-mr-accent-soft text-mr-accent-fg-soft font-medium"
                        : "text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink",
                    )}
                  >
                    {inner}
                  </button>
                ) : (
                  <span className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                    {inner}
                  </span>
                )}
              </React.Fragment>
            );
          })}
        </div>
      </div>
    </div>
  );
}

export type TargetOutcomeCardProps = {
  targetRef: string;
  label: string;
  canonicalStatus: CanonicalTargetStatus;
  /** Optional refined display label (e.g., "等待高风险授权", "等待研究协调", "结果已接纳"). */
  statusLabel?: string;
  summary?: string | null;
  /** Semantic barrier reason or technical blocker summary. */
  barrierOrBlockerReason?: string | null;
  /** Real barrier origin: "agent" (scientific barrier) vs "system" (technical execution stop). */
  barrierOrigin?: "agent" | "system" | null;
  metricsRows?: readonly OverviewTargetMetricRow[];
  metricsRowsTotal?: number;
  metricsRowsTruncated?: boolean;
  researchNoteExcerpt?: string | null;
  researchNoteHref?: string | null;
  resultAssetHref?: string | null;
  runRef?: string | null;
  onSelect?: () => void;
  selected?: boolean;
  className?: string;
};

/**
 * 4+2 canonical Target outcome card in Lumen Workspace 2.0 floating rounded-16px white card.
 * Running cards show a single emerald-teal top beam; semantic_barrier (lavender-plum) and
 * pending (cool mist-slate) are strictly non-red.
 */
export function TargetOutcomeCard({
  targetRef,
  label,
  canonicalStatus,
  statusLabel,
  summary,
  barrierOrBlockerReason,
  barrierOrigin = null,
  metricsRows = [],
  metricsRowsTotal,
  metricsRowsTruncated = false,
  researchNoteExcerpt,
  researchNoteHref,
  resultAssetHref,
  runRef,
  onSelect,
  selected = false,
  className,
}: TargetOutcomeCardProps) {
  const meta = TARGET_STATUS_META[canonicalStatus];
  const resolvedLabel = statusLabel || meta.label;
  const isRunning = canonicalStatus === "running";

  return (
    <article
      data-target-ref={targetRef}
      data-canonical-status={canonicalStatus}
      style={{ borderLeftColor: meta.barColor }}
      className={cn(
        "relative overflow-hidden rounded-[16px] border border-mr-border border-l-[3px] bg-mr-surface shadow-mr-card transition-[border-color,box-shadow] duration-150 hover:shadow-mr-card-hover min-w-0",
        selected && "ring-2 ring-mr-accent/25 border-mr-accent-border",
        className,
      )}
    >
      {isRunning ? (
        <ProgressBar
          label={`${label} 实时执行中`}
          indeterminate
          tone="running"
          size="xs"
          flush
        />
      ) : null}

      <div className="px-5 py-4 space-y-2.5 min-w-0">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            {onSelect ? (
              <button
                type="button"
                onClick={onSelect}
                className="text-left text-[14px] leading-[1.45] font-semibold text-mr-ink hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
              >
                {label}
              </button>
            ) : (
              <h4 className="m-0 text-[14px] leading-[1.45] font-semibold text-mr-ink">{label}</h4>
            )}
          </div>

          <Badge tone={meta.tone} dot pulse={false} className="shrink-0">
            {resolvedLabel}
          </Badge>
        </div>

        {summary ? (
          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{summary}</p>
        ) : null}

        {barrierOrBlockerReason ? (
          <div
            className={cn(
              "rounded-[12px] border-l-[3px] px-3.5 py-2.5 text-[13px] leading-[1.55]",
              canonicalStatus === "semantic_barrier"
                ? "border-l-mr-barrier-fg bg-mr-barrier-bg text-mr-barrier-fg"
                : canonicalStatus === "pending"
                  ? "border-l-mr-pending-fg bg-mr-pending-bg text-mr-pending-fg"
                  : canonicalStatus === "technical_blocker"
                    ? "border-l-mr-blocker-fg bg-mr-blocker-bg text-mr-blocker-fg"
                    : "border-l-mr-border-strong bg-mr-surface-subtle text-mr-ink-secondary",
            )}
          >
            <strong className="font-semibold">
              {canonicalStatus === "semantic_barrier"
                ? "科学障碍说明（非故障）："
                : canonicalStatus === "pending"
                  ? "当前等待条件："
                  : canonicalStatus === "technical_blocker"
                    ? "执行受阻原因："
                    : "状态说明："}
            </strong>
            <span>{barrierOrBlockerReason}</span>
          </div>
        ) : null}

        <ExactMetricsTable
          embedded
          rows={metricsRows}
          totalRows={metricsRowsTotal}
          truncated={metricsRowsTruncated}
          researchNoteExcerpt={researchNoteExcerpt}
          researchNoteHref={researchNoteHref}
          resultAssetHref={resultAssetHref}
        />

        <div className="pt-0.5">
          <TechnicalDetailsFold
            fields={[
              { label: "工作项标识", value: targetRef },
              { label: "执行记录", value: runRef },
              { label: "标准状态", value: canonicalStatus },
              { label: "障碍来源", value: barrierOrigin },
            ]}
          />
        </div>
      </div>
    </article>
  );
}
