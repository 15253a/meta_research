import * as React from "react";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import { Badge } from "@/design-system/ui/badge";
import { ProgressBar } from "@/design-system/ui/progress";
import { cn } from "@/design-system/lib/cn";
import { MetaTrace } from "./meta-trace";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  STAGE_META,
  SUMMARY_KIND_META,
  translateRecorderSourceLabel,
  type StageKey,
  type SummaryKind,
} from "./semantic";

const KIND_LEVEL_LABEL: Record<TimelineSummaryNode["kind"], string> = {
  question: "研究问题",
  cycle: "研究轮次",
  stage: "阶段叙事",
  target: "工作项",
};

export type RecorderSummaryNodeProps = {
  node: TimelineSummaryNode;
  title?: string;
  unavailable?: boolean;
  showTechnicalDetails?: boolean;
  /** "card" (default): airy Lumen rounded-16px card; "inline": frameless ResearchBrief left-accent style. */
  variant?: "card" | "inline";
  className?: string;
};

function resolveStageKey(stage: string | null | undefined): StageKey | null {
  const lowered = (stage ?? "").toLowerCase();
  if (lowered === "idea" || lowered === "plan" || lowered === "bundle" || lowered === "reasoning") {
    return lowered;
  }
  return null;
}

function formatUnixTimestamp(ts: number | null): string | null {
  if (ts === null || !Number.isFinite(ts)) return null;
  return new Date(ts * 1000).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/**
 * 4-level Research Recorder narrative node continuing Lumen ResearchBrief & ResearchTimeline
 * airy breathing space: soft left color anchor, crisp eyebrow, 15px headline + 14px/1.7 prose,
 * and single-row Chinese evidence sources + TechnicalDetailsFold.
 */
export function RecorderSummaryNode({
  node,
  title,
  unavailable = false,
  showTechnicalDetails = true,
  variant = "card",
  className,
}: RecorderSummaryNodeProps) {
  const stageKey = resolveStageKey(node.stage);
  const stageMeta = stageKey ? STAGE_META[stageKey] : null;
  const spineColor = stageMeta
    ? stageMeta.glowColor
    : node.kind === "question"
      ? "#9183F9"
      : node.kind === "cycle"
        ? "#5349D6"
        : "#5A97F5";

  const sentence = node.summary?.trim() || null;
  const stale = Boolean(node.source_hash && node.source_hash !== node.summarized_source_hash);
  const rawKind: SummaryKind = node.summary_kind ?? "process";
  const kindMeta = SUMMARY_KIND_META[rawKind];
  const isReassessingConclusion =
    rawKind === "accepted_conclusion" && Boolean(node.reassessment_pending);
  const isMilestone = Boolean(sentence && node.milestone);
  const isUpdating = node.status === "updating";

  const kindLabel = isReassessingConclusion
    ? "历史结论 · 重新评估中"
    : rawKind === "accepted_conclusion" && stale
      ? "历史结论 · 待更新"
      : node.reassessment_pending
        ? `${kindMeta.label} · 重新评估中`
        : kindMeta.label;
  const kindTone =
    isReassessingConclusion || node.reassessment_pending
      ? "caution"
      : rawKind === "accepted_conclusion" && stale
        ? "neutral"
        : kindMeta.tone;

  const statusText = unavailable && sentence
    ? "连接暂不可用，保留既有总结"
    : !sentence
      ? null
      : node.status === "failed"
        ? "刷新暂不可用，保留既有总结"
        : isUpdating
          ? "记录员正在整理…"
          : node.status === "pending" || stale
            ? "总结待更新"
            : null;

  const savedAt = formatUnixTimestamp(node.updated_at);
  const sourceLabels = node.sources.map((src) => translateRecorderSourceLabel(src.label));

  const footerSources = (
    <span className="text-[12px] leading-[1.45] text-mr-ink-muted">
      {sourceLabels.length > 0 ? `依据：${sourceLabels.join(" · ")}` : "尚无可见来源依据"}
    </span>
  );

  const isInline = variant === "inline";

  return (
    <article
      data-node-kind={node.kind}
      data-summary-kind={rawKind}
      data-summary-status={node.status}
      data-summary-stale={stale ? "true" : "false"}
      style={{ borderLeftColor: spineColor }}
      className={cn(
        "relative overflow-hidden border-l-[3px] min-w-0",
        isInline
          ? "bg-transparent pl-4 py-1"
          : "rounded-[16px] border border-mr-border bg-mr-surface shadow-mr-card transition-[border-color,box-shadow] duration-150 hover:border-mr-accent-border/80",
        className,
      )}
    >
      {isUpdating && !isInline ? (
        <ProgressBar
          label="记录员正在增量更新摘要"
          indeterminate
          tone={stageKey ?? "running"}
          size="xs"
          flush
          className="h-[2.5px] [&>[role=progressbar]]:h-[2.5px]"
        />
      ) : null}

      <div className={cn("min-w-0 space-y-2.5", isInline ? "px-0 py-0" : "px-5 py-4")}>
        {/* 1. Minimal eyebrow row */}
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 text-[12px] leading-[1.4]">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="font-semibold text-mr-ink-secondary">
              {KIND_LEVEL_LABEL[node.kind]}
              {stageMeta ? ` · ${stageMeta.label}` : ""}
            </span>
            {sentence ? <Badge tone={kindTone}>{kindLabel}</Badge> : null}
            {isMilestone ? (
              <Badge tone="accent" className="gap-1">
                <MetaTrace variant="milestone" className="h-3.5 w-3.5" />
                <span>重要发现</span>
              </Badge>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-mr-ink-muted mr-tabular">
            {statusText ? (
              <span
                className={cn(
                  "font-medium",
                  isUpdating ? "text-mr-running-fg" : "text-mr-ink-secondary",
                )}
              >
                {statusText}
              </span>
            ) : null}
            {statusText && savedAt ? <span aria-hidden="true">·</span> : null}
            {savedAt ? <span>更新于 {savedAt}</span> : null}
          </div>
        </div>

        {/* 2. Headline & Airy Narrative Body */}
        <div className="space-y-1.5 min-w-0">
          {title ? (
            <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
              {title}
            </h4>
          ) : null}
          <p
            className={cn(
              "m-0 text-[14px] leading-[1.7] break-words",
              sentence ? "text-mr-ink" : "text-mr-ink-muted italic",
            )}
          >
            {sentence ??
              (node.status === "failed"
                ? "记录员摘要暂不可用，可展开下方确定性事实或原始记录核对。"
                : "记录员正在整理本节点研究脉络…")}
          </p>
        </div>

        {/* 3. Single-row footer with Chinese sources + inline TechnicalDetailsFold */}
        <div className={cn("pt-2.5 min-w-0", !isInline && "border-t border-mr-divider")}>
          {showTechnicalDetails ? (
            <TechnicalDetailsFold
              leading={footerSources}
              fields={[
                { label: "节点键", value: node.node_key },
                { label: "问题标识", value: node.question_ref },
                { label: "轮次标识", value: node.cycle_ref },
                { label: "工作项标识", value: node.target_ref },
                { label: "摘要状态", value: node.status },
              ]}
              payload={node.sources.length > 0 ? { sources: node.sources } : undefined}
            />
          ) : (
            footerSources
          )}
        </div>
      </div>
    </article>
  );
}
