import * as React from "react";
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  Check,
  Code2,
  Columns2,
  Copy,
  Download,
  FileCode2,
  FileText,
  Folder,
  FolderOpen,
  HardDrive,
  Info,
  Layers,
  Loader2,
  Maximize2,
  RefreshCw,
} from "lucide-react";
import {
  fetchResearchContent,
  readResearchRef,
  researchContentDownloadUrl,
  withReaderEntryPath,
  type ResearchContentPage,
  type ResearchContentReader as ResearchContentReaderRef,
} from "@/api";
import type { ToastHandler } from "@/app/types";
import {
  Badge,
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
  Button,
  MarkdownContent,
} from "@/design-system/ui";
import { ExactMetricsTable, GUIDANCE_STRENGTH_META } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  buildDirectoryBreadcrumbs,
  describeAccessPathOmittedReason,
  describeCustody,
  formatByteSize,
  humanDomainLabel,
  parseStructuredOriginal,
  readText,
  stripReaderEntryPath,
  type DirectoryBreadcrumbItem,
} from "./libraryAdapters";

export type ReaderSelection = {
  name: string;
  reader: ResearchContentReaderRef;
};

export type ResearchContentReaderProps = {
  questRef: string;
  selected: ReaderSelection | null;
  readerRoot: ReaderSelection | null;
  layoutMode: "overlay" | "split";
  canToggleSplit: boolean;
  onToggleLayoutMode: () => void;
  onNavigateReader: (reader: ResearchContentReaderRef, name: string) => void;
  onClose: () => void;
  onOpenTreatments?: (constraintRef: string, label: string) => void;
  onOpenCustodyVersion?: (versionRef: string) => void;
  onToast: ToastHandler;
};

type DirectoryEntry = {
  path: string;
  kind?: string;
  size?: number;
  reader?: ResearchContentReaderRef;
};

type SelectionScopeEntry = {
  selection_ref?: string;
  selection?: { path?: string | null };
  reader?: ResearchContentReaderRef;
};

function isLikelyMarkdown(
  mediaType: string | undefined,
  entryPath: string | null,
  name: string,
): boolean {
  if (typeof mediaType === "string" && /markdown/i.test(mediaType)) return true;
  const target = (entryPath || name).toLowerCase();
  return target.endsWith(".md") || target.endsWith(".markdown");
}

export function ResearchContentReader({
  questRef,
  selected,
  readerRoot,
  layoutMode,
  canToggleSplit,
  onToggleLayoutMode,
  onNavigateReader,
  onClose,
  onOpenTreatments,
  onOpenCustodyVersion,
  onToast,
}: ResearchContentReaderProps) {
  const [body, setBody] = React.useState("");
  const [bodyMeta, setBodyMeta] = React.useState<ResearchContentPage | null>(null);
  const [bodyNext, setBodyNext] = React.useState<number | null>(null);
  const [bodyBusy, setBodyBusy] = React.useState(false);
  const [bodyError, setBodyError] = React.useState<string | null>(null);
  const [rawTextMode, setRawTextMode] = React.useState(false);
  const [copiedKey, setCopiedKey] = React.useState<"path" | "ref" | null>(null);

  const requestRef = React.useRef<AbortController | null>(null);
  const originalHeadingRef = React.useRef<HTMLHeadingElement | null>(null);
  const pendingFocusHeadingRef = React.useRef(false);

  const focusOriginalHeading = React.useCallback(() => {
    window.requestAnimationFrame(() => {
      originalHeadingRef.current?.focus({ preventScroll: true });
    });
  }, []);

  const loadContent = React.useCallback(
    async (
      targetQuestRef: string,
      reader: ResearchContentReaderRef,
      offset: number,
    ) => {
      requestRef.current?.abort();
      const controller = new AbortController();
      requestRef.current = controller;
      setBodyBusy(true);
      setBodyError(null);
      if (offset === 0) {
        setBody("");
        setBodyNext(null);
        setBodyMeta(null);
      }
      try {
        const value = await fetchResearchContent(
          targetQuestRef,
          reader,
          offset,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        const part = readText(value.text) || readText(value.content);
        setBody((prior) => (offset === 0 ? part : prior + part));
        setBodyNext(value.complete === true ? null : (value.next_offset ?? null));
        setBodyMeta((prior) =>
          (value.kind === "directory" || value.kind === "selections") && offset > 0
            ? {
                ...value,
                items: [
                  ...(Array.isArray(prior?.items) ? prior.items : []),
                  ...(Array.isArray(value.items) ? value.items : []),
                ],
              }
            : value,
        );
        if (
          !part &&
          value.text !== null &&
          value.kind !== "directory" &&
          value.kind !== "selections" &&
          value.complete !== true
        ) {
          setBodyError(readText(value.status) || "content_unavailable");
        }
      } catch (caught) {
        if (!controller.signal.aborted) {
          setBodyError(String(caught instanceof Error ? caught.message : caught));
        }
      } finally {
        if (requestRef.current === controller) {
          setBodyBusy(false);
        }
      }
    },
    [],
  );

  // Trigger initial load when selected reader or questRef changes.
  React.useEffect(() => {
    if (!selected || !questRef) {
      requestRef.current?.abort();
      setBody("");
      setBodyMeta(null);
      setBodyNext(null);
      setBodyBusy(false);
      setBodyError(null);
      return;
    }
    setRawTextMode(false);
    void loadContent(questRef, selected.reader, 0);
    if (pendingFocusHeadingRef.current) {
      pendingFocusHeadingRef.current = false;
      focusOriginalHeading();
    }
    return () => {
      requestRef.current?.abort();
    };
  }, [questRef, selected, loadContent, focusOriginalHeading]);

  const copyValue = async (value: string, key: "path" | "ref", label: string) => {
    try {
      await navigator.clipboard?.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1600);
      onToast(`已复制${label}`, "committed");
    } catch {
      onToast(`${label}：${value}`, "neutral");
    }
  };

  const structured = React.useMemo(
    () => (body ? parseStructuredOriginal(body) : null),
    [body],
  );

  const loadedBytes = React.useMemo(
    () => (body ? new TextEncoder().encode(body).length : 0),
    [body],
  );

  if (!selected) {
    return (
      <section
        aria-label="精确原文"
        data-testid="p3-content-reader-empty"
        className="flex h-full min-h-[260px] flex-col rounded-[16px] border border-mr-border bg-white shadow-mr-card overflow-hidden"
      >
        <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/75 px-4 py-3">
          <h3
            ref={originalHeadingRef}
            tabIndex={-1}
            className="m-0 text-[15px] font-semibold text-mr-ink focus:outline-none"
          >
            精确原文
          </h3>
        </header>
        <div className="flex flex-1 items-center justify-center p-6 text-center">
          <div className="max-w-[340px] space-y-2">
            <FileText className="mx-auto h-7 w-7 text-mr-ink-muted" aria-hidden="true" />
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              选择左侧列表中的任意条目，在此阅读保留的原始内容、浏览单层目录或下载只读原件。
            </p>
          </div>
        </div>
      </section>
    );
  }

  const readerFields = readResearchRef(selected.reader);
  const activeEntryPath =
    typeof bodyMeta?.entry_path === "string" && bodyMeta.entry_path
      ? bodyMeta.entry_path
      : (readerFields.entry_path ?? null);

  const rootInfo: ReaderSelection = readerRoot ?? {
    name: selected.name,
    reader: stripReaderEntryPath(selected.reader),
  };

  const dirCrumbs = buildDirectoryBreadcrumbs(rootInfo.name, activeEntryPath);
  const parentCrumb = dirCrumbs.length > 1 ? dirCrumbs[dirCrumbs.length - 2] : null;

  const navigateToCrumb = (crumb: DirectoryBreadcrumbItem) => {
    const targetReader = crumb.entryPath
      ? withReaderEntryPath(rootInfo.reader, crumb.entryPath)
      : rootInfo.reader;
    pendingFocusHeadingRef.current = true;
    onNavigateReader(targetReader, crumb.entryPath ?? rootInfo.name);
    focusOriginalHeading();
  };

  const navigateDirectoryEntry = (item: DirectoryEntry) => {
    const targetReader = item.reader ?? withReaderEntryPath(selected.reader, item.path);
    pendingFocusHeadingRef.current = true;
    onNavigateReader(targetReader, item.path);
    focusOriginalHeading();
  };

  const custodyRaw = typeof bodyMeta?.custody === "string" ? bodyMeta.custody : null;
  const custodyLabel = describeCustody(custodyRaw);
  const subtreeSizeLabel =
    typeof bodyMeta?.subtree_bytes === "number"
      ? formatByteSize(bodyMeta.subtree_bytes)
      : "";
  const totalBytesLabel =
    typeof bodyMeta?.total_bytes === "number"
      ? formatByteSize(bodyMeta.total_bytes)
      : "";
  const accessPath =
    typeof bodyMeta?.access_path === "string" && bodyMeta.access_path
      ? bodyMeta.access_path
      : null;
  const omittedReasonLabel = describeAccessPathOmittedReason(
    typeof bodyMeta?.access_path_omitted_reason === "string"
      ? bodyMeta.access_path_omitted_reason
      : null,
  );
  const sourceRef = readerFields.source_ref ?? "";
  const versionRef = readerFields.version_ref ?? null;
  const effectiveEntryPath = activeEntryPath;
  const isDownloadable =
    Boolean(sourceRef) &&
    bodyMeta?.kind !== "selections" &&
    (sourceRef.startsWith("asset_version_") ||
      (Boolean(versionRef) &&
        (sourceRef.startsWith("target_commit_") ||
          (sourceRef.startsWith("dataset_") &&
            !sourceRef.startsWith("dataset_reference_")) ||
          (sourceRef.startsWith("environment_") &&
            !sourceRef.startsWith("environment_reference_")) ||
          (sourceRef.startsWith("literature_") &&
            !sourceRef.startsWith("literature_snapshot_") &&
            !sourceRef.startsWith("literature_reference_")))) ||
      Boolean(effectiveEntryPath) ||
      (bodyMeta?.text === null && Boolean(versionRef)));
  const downloadHref = isDownloadable
    ? researchContentDownloadUrl(
        questRef,
        selected.reader,
        effectiveEntryPath ?? undefined,
      )
    : null;

  const markdownEligible =
    Boolean(body) &&
    !structured &&
    isLikelyMarkdown(
      typeof bodyMeta?.media_type === "string" ? bodyMeta.media_type : undefined,
      activeEntryPath,
      selected.name,
    );

  const directoryItems: DirectoryEntry[] =
    bodyMeta?.kind === "directory" && Array.isArray(bodyMeta.items)
      ? (bodyMeta.items as DirectoryEntry[])
      : [];

  const selectionItems: SelectionScopeEntry[] =
    bodyMeta?.kind === "selections" && Array.isArray(bodyMeta.items)
      ? (bodyMeta.items as SelectionScopeEntry[])
      : [];

  const hasMetaStrip = Boolean(
    custodyLabel ||
      subtreeSizeLabel ||
      totalBytesLabel ||
      typeof bodyMeta?.total === "number" ||
      accessPath ||
      omittedReasonLabel,
  );

  return (
    <section
      aria-label="精确原文阅读器"
      aria-live="polite"
      data-testid="p3-content-reader"
      className="library-original flex h-full min-h-0 flex-col rounded-[16px] border border-mr-border bg-white shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Top Reader Toolbar */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/80 px-4 py-2.5 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <Button
              variant="outline"
              size="sm"
              data-testid="p3-reader-close-btn"
              onClick={onClose}
              className="shrink-0"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{layoutMode === "overlay" ? "返回资料列表" : "关闭阅读器"}</span>
            </Button>

            <h3
              ref={originalHeadingRef}
              tabIndex={-1}
              className="m-0 text-[15px] leading-[1.35] font-semibold text-mr-ink truncate focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent rounded-[6px]"
              title={selected.name}
            >
              {selected.name}
            </h3>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            {canToggleSplit ? (
              <Button
                variant="ghost"
                size="sm"
                data-testid="p3-reader-layout-toggle"
                onClick={onToggleLayoutMode}
              >
                {layoutMode === "overlay" ? (
                  <>
                    <Columns2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>并排对照</span>
                  </>
                ) : (
                  <>
                    <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>专注阅读</span>
                  </>
                )}
              </Button>
            ) : null}

            {accessPath ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => void copyValue(accessPath, "path", "本地只读路径")}
              >
                {copiedKey === "path" ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-mr-committed-fg" aria-hidden="true" />
                    <span>已复制路径</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>复制路径</span>
                  </>
                )}
              </Button>
            ) : null}

            {downloadHref ? (
              <a
                href={downloadHref}
                data-testid="p3-reader-download-link"
                className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-mr-border bg-white px-3 text-[12px] font-medium text-mr-ink hover:bg-mr-accent-soft/55 hover:border-mr-accent-border hover:text-mr-accent-fg-soft transition-colors"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>只读下载</span>
              </a>
            ) : null}
          </div>
        </div>

        {/* Sub-strip: source info, markdown switch, custody jump */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mr-tabular min-w-0">
            {readerFields.source_ref ? (
              <span className="font-mono text-mr-ink-secondary truncate max-w-[260px]">
                {readerFields.source_ref}
              </span>
            ) : null}
            {typeof bodyMeta?.media_type === "string" && bodyMeta.media_type ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="font-mono">{bodyMeta.media_type}</span>
              </>
            ) : null}
            {body && totalBytesLabel ? (
              <>
                <span aria-hidden="true">·</span>
                <span>
                  已读取{" "}
                  <strong className="font-mono text-mr-ink">
                    {formatByteSize(loadedBytes)}
                  </strong>{" "}
                  / 共 <strong className="font-mono text-mr-ink">{totalBytesLabel}</strong>
                </span>
              </>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {markdownEligible ? (
              <div
                role="group"
                aria-label="正文渲染模式"
                className="inline-flex rounded-[8px] border border-mr-border bg-white p-0.5 text-[12px]"
              >
                <button
                  type="button"
                  aria-pressed={!rawTextMode}
                  onClick={() => setRawTextMode(false)}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-[6px] px-2 py-0.5 cursor-pointer transition-colors",
                    !rawTextMode
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                      : "text-mr-ink-muted hover:text-mr-ink",
                  )}
                >
                  <FileText className="h-3 w-3" aria-hidden="true" />
                  <span>安全排版</span>
                </button>
                <button
                  type="button"
                  aria-pressed={rawTextMode}
                  onClick={() => setRawTextMode(true)}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-[6px] px-2 py-0.5 cursor-pointer transition-colors",
                    rawTextMode
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                      : "text-mr-ink-muted hover:text-mr-ink",
                  )}
                >
                  <Code2 className="h-3 w-3" aria-hidden="true" />
                  <span>原始纯文本</span>
                </button>
              </div>
            ) : null}

            {readerFields.version_ref && onOpenCustodyVersion ? (
              <button
                type="button"
                data-testid="p3-reader-open-custody-btn"
                onClick={() => onOpenCustodyVersion(readerFields.version_ref!)}
                className="inline-flex items-center gap-1 rounded-[8px] px-2 py-0.5 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
              >
                <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                <span>查看资产保管 →</span>
              </button>
            ) : null}
          </div>
        </div>
      </header>

      {/* Scrollable Body */}
      <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-4 space-y-3.5">
        {/* Single-Level Directory Breadcrumb Bar (shown whenever inside subdirectory OR directory view) */}
        {dirCrumbs.length > 1 || bodyMeta?.kind === "directory" ? (
          <nav
            aria-label="目录层级"
            data-testid="library-dir-breadcrumb"
            className="flex flex-wrap items-center gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/75 px-3 py-2 text-[12px]"
          >
            {parentCrumb ? (
              <Button
                size="sm"
                variant="outline"
                disabled={bodyBusy}
                onClick={() => navigateToCrumb(parentCrumb)}
                className="h-7 px-2.5 text-[12px]"
              >
                ← 返回上一级目录
              </Button>
            ) : null}

            <Breadcrumb aria-label="目录路径导航">
              <BreadcrumbList>
                {dirCrumbs.map((crumb, idx) => (
                  <BreadcrumbItem key={crumb.entryPath ?? "__root__"}>
                    {idx > 0 ? <BreadcrumbSeparator /> : null}
                    {crumb.isCurrent ? (
                      <BreadcrumbPage>{crumb.label}</BreadcrumbPage>
                    ) : (
                      <BreadcrumbLink
                        disabled={bodyBusy}
                        onClick={() => navigateToCrumb(crumb)}
                      >
                        {crumb.label}
                      </BreadcrumbLink>
                    )}
                  </BreadcrumbItem>
                ))}
              </BreadcrumbList>
            </Breadcrumb>
          </nav>
        ) : null}

        {/* Honest Metadata Strip (custody, subtree_bytes / total_bytes, total, access_path, omitted reason) */}
        {hasMetaStrip ? (
          <div
            data-testid="library-content-meta"
            className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/55 p-3 space-y-2 text-[12px]"
          >
            <div className="flex flex-wrap items-center gap-2 mr-tabular">
              {custodyLabel ? (
                <Badge
                  tone={custodyRaw === "linked_local" ? "pending" : "neutral"}
                  data-custody={custodyRaw ?? ""}
                  className="gap-1"
                >
                  <HardDrive className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>{custodyLabel}</span>
                </Badge>
              ) : null}
              {subtreeSizeLabel ? (
                <span className="text-mr-ink-secondary">
                  目录体量 <strong className="font-mono text-mr-ink">{subtreeSizeLabel}</strong>
                </span>
              ) : null}
              {!subtreeSizeLabel && totalBytesLabel ? (
                <span className="text-mr-ink-secondary">
                  文件大小 <strong className="font-mono text-mr-ink">{totalBytesLabel}</strong>
                </span>
              ) : null}
              {typeof bodyMeta?.total === "number" ? (
                <span className="text-mr-ink-secondary">
                  当前层条目 <strong className="font-mono text-mr-ink">{bodyMeta.total}</strong>
                </span>
              ) : null}
            </div>

            {accessPath ? (
              <div className="flex flex-wrap items-baseline gap-2 rounded-[9px] border border-mr-divider bg-white px-3 py-1.5">
                <span className="text-mr-ink-muted shrink-0">本地只读路径</span>
                <code className="font-mono text-[12px] text-mr-ink break-all">
                  {accessPath}
                </code>
              </div>
            ) : null}

            {omittedReasonLabel ? (
              <p
                role="note"
                data-testid="library-access-path-omitted"
                className="m-0 flex items-start gap-2 rounded-[9px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-3 py-2 text-[12px] leading-[1.5] text-mr-caution-fg"
              >
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{omittedReasonLabel}</span>
              </p>
            ) : null}
          </div>
        ) : null}

        {/* 1. Directory Listing (Single-Level Drill-Down) */}
        {bodyMeta?.kind === "directory" ? (
          <div
            data-testid="library-directory-view"
            className="rounded-[14px] border border-mr-border bg-white overflow-hidden"
          >
            <div className="border-b border-mr-divider bg-mr-surface-subtle px-3.5 py-2 text-[12px] text-mr-ink-secondary">
              这是一个资料目录，选择文件或子目录继续读取（单层按需浏览）。
            </div>
            {directoryItems.length === 0 ? (
              <p className="m-0 px-4 py-5 text-[13px] text-mr-ink-muted">
                当前目录层没有条目。
              </p>
            ) : (
              <ul className="m-0 p-0 list-none divide-y divide-mr-divider">
                {directoryItems.map((item) => {
                  const isDir = item.kind === "directory";
                  return (
                    <li
                      key={item.path}
                      className="flex min-h-[40px] items-center justify-between gap-2 px-3.5 py-1.5 hover:bg-mr-surface-subtle transition-colors"
                    >
                      <button
                        type="button"
                        disabled={bodyBusy}
                        onClick={() => navigateDirectoryEntry(item)}
                        className="inline-flex items-center gap-2 min-w-0 text-left text-[13px] text-mr-ink hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
                      >
                        {isDir ? (
                          <Folder
                            className="h-4 w-4 shrink-0 text-mr-stage-plan"
                            aria-hidden="true"
                          />
                        ) : (
                          <FileText
                            className="h-4 w-4 shrink-0 text-mr-ink-muted"
                            aria-hidden="true"
                          />
                        )}
                        <span className="font-mono text-[13px] truncate">
                          {isDir ? `${item.path}/` : item.path}
                        </span>
                      </button>

                      {typeof item.size === "number" ? (
                        <span className="shrink-0 font-mono text-[12px] text-mr-ink-muted mr-tabular">
                          {formatByteSize(item.size)}
                        </span>
                      ) : isDir ? (
                        <span className="shrink-0 inline-flex items-center gap-1 text-[12px] text-mr-ink-muted">
                          <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>目录</span>
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        ) : null}

        {/* 2. Multi-Selection Scope Picker */}
        {bodyMeta?.kind === "selections" ? (
          <div data-testid="p3-reader-selections" className="space-y-2.5">
            <p className="m-0 text-[13px] text-mr-ink-secondary">
              此版本包含多个材料范围，选择一个范围读取原文：
            </p>
            <div className="space-y-2">
              {selectionItems.map((entry, idx) => {
                const scopeLabel = entry.selection?.path || "整个资产";
                if (!readResearchRef(entry.reader).source_ref) return null;
                return (
                  <button
                    key={entry.selection_ref || `${scopeLabel}-${idx}`}
                    type="button"
                    disabled={bodyBusy}
                    onClick={() => {
                      pendingFocusHeadingRef.current = true;
                      onNavigateReader(entry.reader!, `${selected.name} · ${scopeLabel}`);
                      focusOriginalHeading();
                    }}
                    className="flex w-full items-center justify-between gap-3 rounded-[12px] border border-mr-border bg-mr-surface-subtle/55 px-3.5 py-2.5 text-left text-[13px] hover:border-mr-accent hover:bg-mr-accent-soft/35 transition-colors cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-2 min-w-0">
                      <Layers
                        className="h-4 w-4 shrink-0 text-mr-accent-fg-soft"
                        aria-hidden="true"
                      />
                      <span className="font-mono font-medium text-mr-ink truncate">
                        {scopeLabel}
                      </span>
                    </span>
                    <span className="text-[12px] font-medium text-mr-accent-fg-soft shrink-0">
                      读取 →
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        {/* 3. Binary Content View (text === null) */}
        {bodyMeta?.text === null ? (
          <div
            data-testid="p3-reader-binary"
            className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/60 p-4 space-y-3"
          >
            <div className="flex items-start gap-3">
              <div className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-mr-accent-soft text-mr-accent-fg-soft">
                <FileCode2 className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="space-y-1 min-w-0">
                <div className="text-[14px] font-semibold text-mr-ink">
                  二进制材料（不支持按文本展开）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  这是二进制材料，不支持按文本展开，可原位读取只读路径或直接下载原件。
                </p>
                {typeof bodyMeta.hint === "string" && bodyMeta.hint ? (
                  <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-muted">
                    {bodyMeta.hint}
                  </p>
                ) : null}
              </div>
            </div>
            {downloadHref ? (
              <div>
                <a
                  href={downloadHref}
                  className="inline-flex h-8 items-center gap-1.5 rounded-[10px] bg-mr-navy px-3 text-[12px] font-medium text-white hover:bg-mr-navy-hover transition-colors"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    只读下载{totalBytesLabel ? `（${totalBytesLabel}）` : ""}
                  </span>
                </a>
              </div>
            ) : null}
          </div>
        ) : null}

        {/* 4. Text / Markdown / Structured JSON Content */}
        {bodyMeta?.text !== null && body ? (
          structured ? (
            <StructuredOriginalBody
              rawBody={body}
              parsed={structured}
              selectedName={selected.name}
              onOpenTreatments={onOpenTreatments}
            />
          ) : markdownEligible && !rawTextMode ? (
            <div className="rounded-[14px] border border-mr-divider bg-white px-4 py-3.5">
              <MarkdownContent content={body} />
            </div>
          ) : (
            <pre className="m-0 overflow-x-auto rounded-[14px] border border-mr-divider bg-mr-surface-subtle/65 p-4 font-mono text-[12.5px] leading-[1.65] text-mr-ink whitespace-pre-wrap break-words">
              {body}
            </pre>
          )
        ) : null}

        {/* Empty confirmed original */}
        {!body &&
        !bodyBusy &&
        !bodyError &&
        bodyMeta?.text !== null &&
        bodyMeta?.complete === true &&
        bodyMeta?.kind !== "directory" &&
        bodyMeta?.kind !== "selections" ? (
          <p className="m-0 text-[13px] text-mr-ink-muted">此原文为空。</p>
        ) : null}

        {/* Loading indicator */}
        {bodyBusy ? (
          <p
            role="status"
            className="m-0 inline-flex items-center gap-2 text-[13px] text-mr-ink-secondary"
          >
            <Loader2 className="h-4 w-4 animate-spin mr-spin" aria-hidden="true" />
            <span>正在读取…</span>
          </p>
        ) : null}

        {/* Error banner (retains already-read body & offers in-place retry) */}
        {bodyError ? (
          <div
            role="alert"
            className="rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg space-y-2"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>原文暂时不可读。已读内容保留，可重试。</span>
              </span>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void loadContent(questRef, selected.reader, bodyNext ?? 0)}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重试读取</span>
              </Button>
            </div>
            <details className="text-[12px]">
              <summary className="cursor-pointer font-medium select-none">技术详情</summary>
              <code className="mt-1 block break-all font-mono">{bodyError}</code>
            </details>
          </div>
        ) : null}

        {/* Progressive Byte-Offset / Page Continuation */}
        {bodyNext != null ? (
          <div
            data-testid="p3-reader-byte-pagination"
            className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/75 px-3.5 py-2.5 text-[12px]"
          >
            <span className="text-mr-ink-secondary mr-tabular">
              {bodyMeta?.kind === "directory"
                ? "当前目录层还有更多条目未展开"
                : bodyMeta?.kind === "selections"
                  ? "还有更多材料范围未展开"
                  : "按 UTF-8 字节偏移分页读取，点击继续加载下一段（+16 KB）"}
            </span>
            <Button
              size="sm"
              variant="primary"
              disabled={bodyBusy}
              data-testid="p3-reader-load-more"
              onClick={() => void loadContent(questRef, selected.reader, bodyNext)}
            >
              {bodyBusy
                ? "正在读取…"
                : bodyMeta?.kind === "directory" || bodyMeta?.kind === "selections"
                  ? "继续读取"
                  : "继续读取（+16 KB）"}
            </Button>
          </div>
        ) : null}

        {/* Exact Reader Reference Fold (Strictly collapsed by default) */}
        <details className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2 text-[12px] text-mr-ink-secondary">
          <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
            技术详情 · 精确引用
          </summary>
          <pre className="mt-2 mb-0 max-h-56 overflow-auto rounded-[8px] bg-white border border-mr-divider p-2.5 font-mono text-[12px] leading-[1.55] text-mr-ink">
            {JSON.stringify(selected.reader, null, 2)}
          </pre>
        </details>
      </div>
    </section>
  );
}

function StructuredOriginalBody({
  rawBody,
  parsed,
  selectedName,
  onOpenTreatments,
}: {
  rawBody: string;
  parsed: NonNullable<ReturnType<typeof parseStructuredOriginal>>;
  selectedName: string;
  onOpenTreatments?: (constraintRef: string, label: string) => void;
}) {
  const strengthInfo =
    parsed.guidanceStrength &&
    parsed.guidanceStrength >= 1 &&
    parsed.guidanceStrength <= 5
      ? GUIDANCE_STRENGTH_META[parsed.guidanceStrength as 1 | 2 | 3 | 4 | 5]
      : null;

  const hasVisibleContent =
    parsed.isGuidance ||
    parsed.isTreatment ||
    parsed.visibleFields.length > 0 ||
    parsed.keyFindings.length > 0 ||
    parsed.cruxes.length > 0 ||
    parsed.questionImpacts.length > 0 ||
    parsed.metricsRows.length > 0;

  return (
    <div className="space-y-3" data-testid="p3-reader-structured">
      {parsed.incomplete ? (
        <p
          role="alert"
          className="m-0 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-3.5 py-2.5 text-[12px] leading-[1.55] text-mr-caution-fg"
        >
          记录缺少必要内容，无法确认完整的处理与影响。请重新读取或查看完整原文。
        </p>
      ) : null}

      {parsed.isGuidance ? (
        <section className="rounded-[12px] border border-mr-accent-border/75 bg-mr-accent-soft/25 p-3.5 space-y-2">
          <h4 className="m-0 text-[12px] font-semibold text-mr-accent-fg-soft">
            正式指导原文
          </h4>
          <pre className="m-0 whitespace-pre-wrap break-words font-sans text-[13.5px] leading-[1.65] text-mr-ink">
            {parsed.guidanceText}
          </pre>
          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            <Badge tone={parsed.guidanceStatus === "active" ? "committed" : "neutral"}>
              状态：{parsed.guidanceStatus ? humanDomainLabel(parsed.guidanceStatus) : "未记录"}
            </Badge>
            <Badge tone="neutral">
              约束力度：
              {strengthInfo
                ? `${strengthInfo.level} · ${strengthInfo.label}`
                : "未记录"}
            </Badge>
            <Badge tone="neutral">
              作用范围：
              {parsed.guidanceScopeKind
                ? humanDomainLabel(parsed.guidanceScopeKind)
                : "未单独指定"}
            </Badge>
          </div>
          {parsed.treatmentCount === 0 ? (
            <p className="m-0 text-[12px] text-mr-ink-muted">尚无处理记录。</p>
          ) : parsed.treatmentCount !== null && parsed.constraintRef && onOpenTreatments ? (
            <div className="pt-1">
              <Button
                size="sm"
                variant="outline"
                onClick={() => onOpenTreatments(parsed.constraintRef, selectedName)}
              >
                查看处理记录 ({parsed.treatmentCount})
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      {parsed.isTreatment ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 p-3.5 space-y-2 text-[13px]">
          <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">
            处理结果与目标影响
          </h4>
          <div className="flex flex-wrap items-center gap-1.5">
            {parsed.treatmentDisposition ? (
              <Badge tone="accent">{humanDomainLabel(parsed.treatmentDisposition)}</Badge>
            ) : null}
            {parsed.treatmentGoalImpact ? (
              <Badge
                tone={
                  parsed.treatmentGoalImpact === "requires_evolution" ? "caution" : "neutral"
                }
              >
                {humanDomainLabel(parsed.treatmentGoalImpact)}
              </Badge>
            ) : null}
            {parsed.treatmentRootKind ? (
              <Badge tone="neutral">
                处理来源：{humanDomainLabel(parsed.treatmentRootKind)}
              </Badge>
            ) : null}
          </div>
          {parsed.treatmentGoalImpact === "requires_evolution" ? (
            <p
              role="note"
              className="m-0 rounded-[9px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
            >
              这是处理者提出的目标影响判断，不等于目标已修改。
            </p>
          ) : null}
        </section>
      ) : null}

      {parsed.visibleFields.map((field) => (
        <section
          key={field.key}
          className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 px-3.5 py-2.5 space-y-1"
        >
          <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">{field.label}</h4>
          <pre className="m-0 whitespace-pre-wrap break-words font-sans text-[13.5px] leading-[1.65] text-mr-ink">
            {field.value}
          </pre>
        </section>
      ))}

      {parsed.keyFindings.length > 0 ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 px-3.5 py-2.5 space-y-2">
          <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">关键发现</h4>
          <ul className="m-0 pl-4 space-y-1.5 text-[13px] leading-[1.6] text-mr-ink">
            {parsed.keyFindings.map((finding, idx) => (
              <li key={idx} className="space-y-0.5">
                <p className="m-0 whitespace-pre-wrap">{finding.statement}</p>
                {finding.evidenceRefs.length > 0 ? (
                  <div className="font-mono text-[12px] text-mr-ink-muted">
                    依据：{finding.evidenceRefs.join(" · ")}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {parsed.cruxes.length > 0 ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 px-3.5 py-2.5 space-y-2">
          <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">核心症结</h4>
          <ul className="m-0 pl-4 space-y-1.5 text-[13px] leading-[1.6] text-mr-ink">
            {parsed.cruxes.map((crux, idx) => (
              <li key={idx} className="space-y-0.5">
                {crux.problem ? <div className="font-semibold">{crux.problem}</div> : null}
                {crux.whyCritical ? (
                  <p className="m-0 whitespace-pre-wrap text-mr-ink-secondary">
                    {crux.whyCritical}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {parsed.questionImpacts.length > 0 ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 px-3.5 py-2.5 space-y-2">
          <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">问题影响</h4>
          <ul className="m-0 pl-4 space-y-1.5 text-[13px] leading-[1.6] text-mr-ink">
            {parsed.questionImpacts.map((impact, idx) => (
              <li key={idx} className="space-y-0.5">
                {impact.questionRef ? (
                  <span className="font-mono font-semibold mr-1.5">{impact.questionRef}</span>
                ) : null}
                {impact.statement ? (
                  <span className="whitespace-pre-wrap">{impact.statement}</span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {parsed.metricsRows.length > 0 ? (
        <ExactMetricsTable rows={parsed.metricsRows} />
      ) : null}

      {!hasVisibleContent ? (
        <p className="m-0 text-[13px] text-mr-ink-secondary">
          此来源保留了结构化研究记录，展开下方「完整原文与技术字段」查看。
        </p>
      ) : null}

      {/* Preserve verbatim rawBody without re-serializing to keep exact 64-bit integers and trailing zeros */}
      <details className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2 text-[12px] text-mr-ink-secondary">
        <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
          完整原文与技术字段
        </summary>
        <pre className="mt-2 mb-0 max-h-72 overflow-auto rounded-[8px] bg-white border border-mr-divider p-2.5 font-mono text-[12px] leading-[1.55] text-mr-ink">
          {rawBody}
        </pre>
      </details>
    </div>
  );
}
