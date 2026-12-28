import * as React from "react";
import { ChevronDown, ChevronUp, ExternalLink, FileText } from "lucide-react";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import { cn } from "@/design-system/lib/cn";
import { normalizeMetricRows } from "./semantic";

export type ExactMetricsTableProps = {
  rows: readonly OverviewTargetMetricRow[];
  /** Total count reported by backend (may exceed rows.length when truncated). */
  totalRows?: number;
  /** True when backend explicitly truncated metrics_rows. */
  truncated?: boolean;
  /** Optional concise note excerpt from research_note_excerpt. */
  researchNoteExcerpt?: string | null;
  /** Direct link to full research note file. */
  researchNoteHref?: string | null;
  /** Direct link to original result asset file. */
  resultAssetHref?: string | null;
  /** Optional click callback when host app opens reader drawer instead of navigation. */
  onOpenLink?: (kind: "note" | "result", href: string) => void;
  /** When embedded inside TargetOutcomeCard, uses clean top/bottom hairlines without double box. */
  embedded?: boolean;
  className?: string;
};

const DEFAULT_VISIBLE_ROWS = 4;
const MAX_COLUMNAR_METRIC_KEYS = 5;

/**
 * Precision instrument-readout metrics table preserving verbatim `value_text` strings
 * (including trailing zeros like "0.7840" / "+0.0420" / "0.0010") without guessing
 * good/bad coloring from "+" or "-". Automatically aligns <=5 metric keys into
 * right-aligned monospace data columns on Lumen #F7F9FD headers and #E9EDF5 hairlines.
 */
export function ExactMetricsTable({
  rows,
  totalRows,
  truncated = false,
  researchNoteExcerpt,
  researchNoteHref,
  resultAssetHref,
  onOpenLink,
  embedded = false,
  className,
}: ExactMetricsTableProps) {
  const [expanded, setExpanded] = React.useState(false);
  const normalized = React.useMemo(() => normalizeMetricRows(rows), [rows]);

  const metricKeys = React.useMemo(() => {
    const keys: string[] = [];
    const seen = new Set<string>();
    for (const row of normalized) {
      for (const pair of row.metrics) {
        if (!seen.has(pair.key)) {
          seen.add(pair.key);
          keys.push(pair.key);
        }
      }
    }
    return keys;
  }, [normalized]);

  const useColumnarMode =
    metricKeys.length > 0 && metricKeys.length <= MAX_COLUMNAR_METRIC_KEYS;

  const effectiveTotal =
    typeof totalRows === "number" && totalRows >= normalized.length
      ? totalRows
      : normalized.length;
  const isBackendTruncated = truncated || effectiveTotal > normalized.length;
  const visibleRows = expanded ? normalized : normalized.slice(0, DEFAULT_VISIBLE_ROWS);
  const hiddenCount = Math.max(0, normalized.length - visibleRows.length);

  if (
    normalized.length === 0 &&
    !researchNoteExcerpt &&
    !researchNoteHref &&
    !resultAssetHref
  ) {
    return null;
  }

  const handleLinkClick = (
    event: React.MouseEvent<HTMLAnchorElement>,
    kind: "note" | "result",
    href: string,
  ) => {
    if (onOpenLink) {
      event.preventDefault();
      onOpenLink(kind, href);
    }
  };

  return (
    <div className={cn("space-y-2.5 min-w-0", className)} data-testid="exact-metrics-table">
      {normalized.length > 0 ? (
        <div
          className={cn(
            "overflow-x-auto bg-mr-surface min-w-0",
            embedded
              ? "rounded-[10px] border border-mr-divider"
              : "rounded-[12px] border border-mr-border",
          )}
        >
          <table className="w-full border-collapse text-[13px] leading-[1.45] mr-tabular">
            <thead>
              <tr className="border-b border-mr-divider bg-mr-surface-subtle text-[12px] font-semibold text-mr-ink-secondary">
                <th scope="col" className="px-3.5 py-2.5 text-left whitespace-nowrap">
                  方法 / 对照
                </th>
                {useColumnarMode ? (
                  metricKeys.map((key) => (
                    <th
                      key={key}
                      scope="col"
                      className="px-3.5 py-2.5 text-right font-mono font-medium whitespace-nowrap"
                    >
                      {key}
                    </th>
                  ))
                ) : (
                  <th scope="col" className="px-3.5 py-2.5 text-left whitespace-nowrap">
                    {metricKeys.length > 0 ? "精确指标读数" : "评估方式"}
                  </th>
                )}
                <th scope="col" className="px-3.5 py-2.5 text-right whitespace-nowrap">
                  评估判定
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-mr-divider">
              {visibleRows.map((row, idx) => {
                const pairByKey = new Map(row.metrics.map((m) => [m.key, m.value_text]));
                const verdictText =
                  row.verdict ??
                  (row.evaluation_status === "measurement_accepted" ? "已验证" : "已记录");

                return (
                  <tr
                    key={`${row.run_key ?? ""}:${row.attempt_key ?? idx}`}
                    className="min-h-[38px] hover:bg-mr-surface-subtle/80 transition-colors"
                  >
                    <td className="px-3.5 py-2.5 align-middle font-medium text-mr-ink">
                      <div className="whitespace-nowrap">{row.method_label}</div>
                      {row.summary ? (
                        <div className="mt-0.5 max-w-[280px] whitespace-normal text-[12px] leading-[1.45] font-normal text-mr-ink-muted">
                          {row.summary}
                        </div>
                      ) : null}
                    </td>

                    {useColumnarMode ? (
                      row.metrics.length === 0 ? (
                        <td
                          colSpan={metricKeys.length}
                          className="px-3.5 py-2.5 align-middle text-center text-[12px] text-mr-ink-muted"
                        >
                          定性核查 · 无数值指标
                        </td>
                      ) : (
                        metricKeys.map((key) => {
                          const val = pairByKey.get(key);
                          return (
                            <td
                              key={key}
                              className="px-3.5 py-2.5 align-middle text-right font-mono text-[13px] whitespace-nowrap mr-tabular"
                            >
                              {val !== undefined ? (
                                <code
                                  data-metric-value={val}
                                  className="font-mono font-medium text-mr-ink"
                                >
                                  {val}
                                </code>
                              ) : (
                                <span className="text-mr-ink-muted">—</span>
                              )}
                            </td>
                          );
                        })
                      )
                    ) : (
                      <td className="px-3.5 py-2.5 align-middle">
                        {row.metrics.length > 0 ? (
                          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px] font-mono mr-tabular">
                            {row.metrics.map((pair) => (
                              <span key={pair.key} className="inline-flex items-baseline gap-1">
                                <span className="text-mr-ink-muted">{pair.key}</span>
                                <code
                                  data-metric-value={pair.value_text}
                                  className="font-mono font-medium text-mr-ink"
                                >
                                  {pair.value_text}
                                </code>
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-[12px] text-mr-ink-muted">
                            定性核查 · 无数值指标
                          </span>
                        )}
                      </td>
                    )}

                    <td className="px-3.5 py-2.5 align-middle text-right whitespace-nowrap text-[12px] text-mr-ink-secondary">
                      {verdictText}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          {normalized.length > DEFAULT_VISIBLE_ROWS ? (
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              aria-expanded={expanded}
              className="flex w-full items-center justify-center gap-1.5 border-t border-mr-divider bg-mr-surface-subtle px-3 py-2 text-[12px] leading-[1.35] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft-hover transition-colors cursor-pointer"
            >
              {expanded ? (
                <>
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>收起指标明细</span>
                </>
              ) : (
                <>
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    展开全部 {normalized.length} 组指标（还有 {hiddenCount} 组）
                  </span>
                </>
              )}
            </button>
          ) : null}
        </div>
      ) : null}

      {isBackendTruncated ? (
        <p
          role="note"
          className="m-0 border-l-2 border-mr-border-strong pl-3 text-[12px] leading-[1.5] text-mr-ink-muted mr-tabular"
        >
          已展示前 {normalized.length} / 共 {effectiveTotal} 组评估记录（后端已截断）；完整结果请查阅下方研究笔记或原始结果文件。
        </p>
      ) : null}

      {researchNoteExcerpt ? (
        <p className="m-0 border-l-2 border-mr-accent-border pl-3 text-[13px] leading-[1.6] text-mr-ink-secondary">
          <strong className="font-medium text-mr-ink">研究笔记摘录：</strong>
          {researchNoteExcerpt}
        </p>
      ) : null}

      {researchNoteHref || resultAssetHref ? (
        <div className="flex flex-wrap items-center gap-4 text-[12px] leading-[1.4]">
          {researchNoteHref ? (
            <a
              href={researchNoteHref}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => handleLinkClick(e, "note", researchNoteHref)}
              className="inline-flex items-center gap-1 font-medium text-mr-accent-fg-soft hover:text-mr-accent-fg-soft-hover underline underline-offset-3"
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看完整研究笔记</span>
            </a>
          ) : null}
          {resultAssetHref ? (
            <a
              href={resultAssetHref}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => handleLinkClick(e, "result", resultAssetHref)}
              className="inline-flex items-center gap-1 font-medium text-mr-accent-fg-soft hover:text-mr-accent-fg-soft-hover underline underline-offset-3"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看原始结果文件</span>
            </a>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
