import * as React from "react";
import { ArrowUp, FileText, Folder, FolderOpen, HardDrive, Info } from "lucide-react";
import type { ResearchLibraryEntry } from "@/api";
import { Badge } from "@/design-system/ui/badge";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/design-system/ui/breadcrumb";
import { Button } from "@/design-system/ui/button";
import { cn } from "@/design-system/lib/cn";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  buildDirectoryBreadcrumbs,
  describeAccessPathOmittedReason,
  describeCustodyShort,
  describeSummarySource,
  formatByteSize,
} from "./semantic";

export type LibraryAssetCardProps = {
  entry: ResearchLibraryEntry;
  refId: string;
  name: string;
  summary?: string | null;
  /** Route B snapshot topology counts (datasets / environments). */
  sourceCount?: number | null;
  derivedCount?: number | null;
  referenceCount?: number | null;
  /** Question summary_source: "reasoning" | "objective". */
  summarySource?: string | null;
  /** Asset custody: "linked_local" | "managed". */
  custody?: "linked_local" | "managed" | string | null;
  /** Optional physical/source location note (especially for environments/datasets). */
  sourceLocation?: string | null;
  onOpenDrawer?: (section: "selections" | "references" | "derived") => void;
  onReadOriginal?: () => void;
  technicalPayload?: unknown;
  className?: string;
};

/**
 * Lumen Workspace 2.0 Research Library card adhering strictly to Route B snapshot topology:
 * rounded-16px floating white card, pure Chinese custody badges (本地外链 / 受管副本),
 * single-row tabular 3-count readout, and lightweight footer actions.
 */
export function LibraryAssetCard({
  entry,
  refId,
  name,
  summary,
  sourceCount = null,
  derivedCount = null,
  referenceCount = null,
  summarySource = null,
  custody = null,
  sourceLocation = null,
  onOpenDrawer,
  onReadOriginal,
  technicalPayload,
  className,
}: LibraryAssetCardProps) {
  const summarySourceLabel = describeSummarySource(summarySource);
  const custodyShort = describeCustodyShort(custody);
  const countItems = [
    sourceCount !== null ? { key: "source", label: "来源", value: sourceCount } : null,
    derivedCount !== null ? { key: "derived", label: "派生", value: derivedCount } : null,
    referenceCount !== null ? { key: "reference", label: "引用", value: referenceCount } : null,
  ].filter((item): item is { key: string; label: string; value: number } => item !== null);

  return (
    <article
      data-library-entry={entry}
      data-asset-ref={refId}
      className={cn(
        "rounded-[16px] border border-mr-border bg-mr-surface px-5 py-4 space-y-2.5 shadow-mr-card transition-[border-color,box-shadow] duration-150 hover:shadow-mr-card-hover min-w-0",
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">{name}</h4>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {summarySourceLabel ? (
            <Badge tone={summarySource === "reasoning" ? "committed" : "neutral"}>
              {summarySourceLabel}
            </Badge>
          ) : null}
          {custodyShort ? (
            <Badge tone={custody === "linked_local" ? "pending" : "neutral"} className="gap-1">
              <HardDrive className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>{custodyShort}</span>
            </Badge>
          ) : null}
        </div>
      </div>

      {summary ? (
        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{summary}</p>
      ) : null}

      {sourceLocation ? (
        <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-muted break-all">
          <span className="font-medium text-mr-ink-secondary">位置：</span>
          <span className="font-mono">{sourceLocation}</span>
        </p>
      ) : null}

      {countItems.length > 0 ? (
        <div
          data-testid="library-route-b-counts"
          className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] leading-[1.35] text-mr-ink-secondary mr-tabular"
        >
          {countItems.map((item, idx) => (
            <React.Fragment key={item.key}>
              {idx > 0 ? (
                <span aria-hidden="true" className="text-mr-ink-muted">
                  ·
                </span>
              ) : null}
              <span>
                {item.label}{" "}
                <strong className="font-mono font-semibold text-mr-ink">{item.value}</strong>
              </span>
            </React.Fragment>
          ))}
        </div>
      ) : null}

      <div className="border-t border-mr-divider pt-2.5">
        <TechnicalDetailsFold
          leading={
            <div className="flex flex-wrap items-center gap-1">
              {onReadOriginal ? (
                <Button size="sm" variant="primary" onClick={onReadOriginal} className="mr-1">
                  阅读原文
                </Button>
              ) : null}
              {onOpenDrawer ? (
                <>
                  <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("selections")}>
                    材料选区
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("references")}>
                    用途与关联{referenceCount !== null ? ` (${referenceCount})` : ""}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("derived")}>
                    派生快照{derivedCount !== null ? ` (${derivedCount})` : ""}
                  </Button>
                </>
              ) : null}
            </div>
          }
          fields={[
            { label: "入口分类", value: entry },
            { label: "记录标识", value: refId },
            { label: "托管模式", value: custody },
          ]}
          payload={technicalPayload}
        />
      </div>
    </article>
  );
}

export type DirectoryEntryRow = {
  path: string;
  kind: "directory" | "file";
  size?: number | null;
};

export type DirectoryBreadcrumbBarProps = {
  rootLabel: string;
  currentEntryPath: string | null;
  custody?: "linked_local" | "managed" | string | null;
  subtreeBytes?: number | null;
  totalItems?: number | null;
  accessPath?: string | null;
  accessPathOmittedReason?: string | null;
  items?: readonly DirectoryEntryRow[];
  busy?: boolean;
  onNavigate: (entryPath: string | null) => void;
  onSelectFile?: (filePath: string) => void;
  className?: string;
};

/**
 * Single-level directory navigation bar & honest metadata for ResearchLibrary content.read
 * in Lumen rounded-16px floating surface.
 */
export function DirectoryBreadcrumbBar({
  rootLabel,
  currentEntryPath,
  custody = null,
  subtreeBytes = null,
  totalItems = null,
  accessPath = null,
  accessPathOmittedReason = null,
  items = [],
  busy = false,
  onNavigate,
  onSelectFile,
  className,
}: DirectoryBreadcrumbBarProps) {
  const crumbs = React.useMemo(
    () => buildDirectoryBreadcrumbs(rootLabel, currentEntryPath),
    [rootLabel, currentEntryPath],
  );
  const parentCrumb = crumbs.length > 1 ? crumbs[crumbs.length - 2] : null;
  const custodyShort = describeCustodyShort(custody);
  const sizeLabel = formatByteSize(subtreeBytes);
  const omittedNotice = describeAccessPathOmittedReason(accessPathOmittedReason);

  const metaParts = [
    custodyShort || null,
    sizeLabel || null,
    typeof totalItems === "number" ? `${totalItems} 项` : null,
  ].filter((p): p is string => Boolean(p));

  return (
    <section
      aria-label="目录浏览与单层路径导航"
      className={cn(
        "rounded-[16px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider bg-mr-surface-subtle px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <Button
            size="sm"
            variant="outline"
            disabled={busy || !parentCrumb}
            onClick={() => {
              if (parentCrumb) onNavigate(parentCrumb.entryPath);
            }}
          >
            <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>返回上一级目录</span>
          </Button>

          <Breadcrumb aria-label="目录层级路径">
            <BreadcrumbList>
              {crumbs.map((crumb, idx) => (
                <BreadcrumbItem key={crumb.entryPath ?? "__root__"}>
                  {idx > 0 ? <BreadcrumbSeparator /> : null}
                  {crumb.isCurrent ? (
                    <BreadcrumbPage>{crumb.label}</BreadcrumbPage>
                  ) : (
                    <BreadcrumbLink
                      disabled={busy}
                      onClick={() => onNavigate(crumb.entryPath)}
                    >
                      {crumb.label}
                    </BreadcrumbLink>
                  )}
                </BreadcrumbItem>
              ))}
            </BreadcrumbList>
          </Breadcrumb>
        </div>

        {metaParts.length > 0 ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[12px] leading-[1.35] text-mr-ink-muted mr-tabular shrink-0">
            {metaParts.map((part, idx) => (
              <React.Fragment key={part}>
                {idx > 0 ? <span aria-hidden="true">·</span> : null}
                <span
                  className={
                    idx === 0 && custody === "linked_local"
                      ? "text-mr-pending-fg font-sans font-medium"
                      : undefined
                  }
                >
                  {part}
                </span>
              </React.Fragment>
            ))}
          </div>
        ) : null}
      </div>

      {accessPath ? (
        <div className="flex flex-wrap items-baseline gap-2 border-b border-mr-divider bg-mr-surface px-4 py-2.5 text-[12px] leading-[1.4]">
          <span className="text-mr-ink-muted shrink-0">本地只读路径</span>
          <code className="font-mono text-[12px] text-mr-ink break-all">{accessPath}</code>
        </div>
      ) : null}

      {omittedNotice ? (
        <p
          role="note"
          data-testid="access-path-omitted-notice"
          className="m-0 flex items-start gap-2 border-b border-mr-divider border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-4 py-2.5 text-[12px] leading-[1.5] text-mr-caution-fg"
        >
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{omittedNotice}</span>
        </p>
      ) : null}

      {items.length > 0 ? (
        <ul className="m-0 divide-y divide-mr-divider p-0 list-none">
          {items.map((item) => {
            const isDir = item.kind === "directory";
            const displayName = item.path.split("/").filter(Boolean).pop() ?? item.path;
            return (
              <li
                key={item.path}
                className="flex min-h-[38px] items-center justify-between gap-2 px-4 py-1.5 text-[13px] hover:bg-mr-surface-subtle transition-colors"
              >
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    if (isDir) {
                      onNavigate(item.path);
                    } else {
                      onSelectFile?.(item.path);
                    }
                  }}
                  className="inline-flex items-center gap-2 min-w-0 text-left text-mr-ink hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
                >
                  {isDir ? (
                    <Folder className="h-4 w-4 shrink-0 text-mr-stage-plan" aria-hidden="true" />
                  ) : (
                    <FileText className="h-4 w-4 shrink-0 text-mr-ink-muted" aria-hidden="true" />
                  )}
                  <span className="truncate font-mono text-[13px]">
                    {isDir ? `${displayName}/` : displayName}
                  </span>
                </button>
                {typeof item.size === "number" ? (
                  <span className="shrink-0 font-mono text-[12px] text-mr-ink-muted mr-tabular">
                    {formatByteSize(item.size)}
                  </span>
                ) : (
                  <span className="shrink-0 inline-flex items-center gap-1 text-[12px] text-mr-ink-muted">
                    <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>目录</span>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
