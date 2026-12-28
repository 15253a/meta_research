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
  FolderArchive,
  HardDrive,
  Info,
  Layers,
  Maximize2,
  MessageSquarePlus,
  RefreshCw,
} from "lucide-react";
import { Badge, Button, MarkdownContent } from "@/design-system/ui";
import {
  DirectoryBreadcrumbBar,
  ExactMetricsTable,
  TechnicalDetailsFold,
  describeCustodyShort,
  formatByteSize,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type { PreviewReaderContent } from "../libraryFixtures";

export type ResearchContentReaderProps = {
  content: PreviewReaderContent;
  allContents: Record<string, PreviewReaderContent>;
  layoutMode: "overlay" | "split";
  canToggleSplit: boolean;
  onToggleLayoutMode: () => void;
  onNavigateContent: (contentId: string) => void;
  onClose: () => void;
  onDiscussInCompanion: (citationLabel: string, title: string) => void;
  onOpenCustodyVersion?: (versionRef: string) => void;
  onOpenGuidanceTreatments?: (constraintRef: string) => void;
  onDownload: (label: string, isDirectoryZip: boolean) => void;
  onToast: (message: string) => void;
};

export function ResearchContentReader({
  content,
  allContents,
  layoutMode,
  canToggleSplit,
  onToggleLayoutMode,
  onNavigateContent,
  onClose,
  onDiscussInCompanion,
  onOpenCustodyVersion,
  onOpenGuidanceTreatments,
  onDownload,
  onToast,
}: ResearchContentReaderProps) {
  const [loadedChunkCount, setLoadedChunkCount] = React.useState(1);
  const [rawTextMode, setRawTextMode] = React.useState(false);
  const [copiedKey, setCopiedKey] = React.useState<"citation" | "path" | null>(null);
  const [simulatedError, setSimulatedError] = React.useState(false);
  const headingRef = React.useRef<HTMLHeadingElement | null>(null);

  React.useEffect(() => {
    setLoadedChunkCount(1);
    setRawTextMode(false);
    setSimulatedError(false);
    requestAnimationFrame(() => {
      headingRef.current?.focus({ preventScroll: true });
    });
  }, [content.id]);

  const copyText = async (value: string, key: "citation" | "path", label: string) => {
    try {
      await navigator.clipboard?.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1600);
      onToast(`已复制${label}：${value}`);
    } catch {
      onToast(`${label}：${value}`);
    }
  };

  const custodyShort =
    "custody" in content && content.custody
      ? describeCustodyShort(content.custody)
      : "";
  const versionRef = "versionRef" in content ? content.versionRef : undefined;
  const accessPath = "accessPath" in content ? content.accessPath : null;
  const isDirectoryZip = content.kind === "directory";
  const canDownload =
    content.kind === "binary" ||
    (content.kind === "directory" && content.downloadable !== false) ||
    (content.kind === "text" && content.downloadable === true);

  // Text pagination calculations (honest UTF-8 byte offsets, never synthetic line numbers)
  const visibleChunks =
    content.kind === "text" ? content.chunks.slice(0, loadedChunkCount) : [];
  const loadedBytes = visibleChunks.reduce((sum, ch) => sum + ch.bytes, 0);
  const combinedText = visibleChunks.map((ch) => ch.text).join("\n");
  const hasMoreChunks =
    content.kind === "text" && loadedChunkCount < content.chunks.length;
  const remainingBytes =
    content.kind === "text" ? Math.max(0, content.totalBytes - loadedBytes) : 0;

  return (
    <section
      aria-label="精确原文阅读器"
      data-testid="p3-content-reader"
      className="flex h-full min-h-0 flex-col rounded-[16px] border border-mr-border bg-white shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Top Reader Toolbar */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/75 px-4 py-2.5 space-y-2">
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
              ref={headingRef}
              tabIndex={-1}
              className="m-0 text-[15px] leading-[1.35] font-semibold text-mr-ink truncate focus:outline-none"
            >
              {content.title}
            </h3>

            {custodyShort ? (
              <Badge
                tone={
                  "custody" in content && content.custody === "linked_local"
                    ? "pending"
                    : "neutral"
                }
                className="shrink-0 gap-1"
              >
                <HardDrive className="h-3 w-3" aria-hidden="true" />
                <span>{custodyShort}</span>
              </Badge>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            {canToggleSplit ? (
              <Button
                variant="ghost"
                size="sm"
                data-testid="p3-reader-layout-toggle"
                onClick={onToggleLayoutMode}
                title={
                  layoutMode === "overlay"
                    ? "宽屏下切换为左列表 + 右阅读器并排对照"
                    : "切换为宽幅专注阅读"
                }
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

            <Button
              variant="outline"
              size="sm"
              data-testid="p3-reader-copy-btn"
              onClick={() =>
                void copyText(
                  accessPath || content.citationLabel,
                  "citation",
                  accessPath ? "只读路径" : "引用标识",
                )
              }
            >
              {copiedKey === "citation" ? (
                <>
                  <Check className="h-3.5 w-3.5 text-mr-committed-fg" aria-hidden="true" />
                  <span>已复制</span>
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{accessPath ? "复制路径" : "复制引用"}</span>
                </>
              )}
            </Button>

            <Button
              variant="secondary"
              size="sm"
              data-testid="p3-reader-discuss-btn"
              onClick={() => onDiscussInCompanion(content.citationLabel, content.title)}
            >
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>带到研究助手讨论</span>
            </Button>

            {canDownload ? (
              <Button
                variant="primary"
                size="sm"
                data-testid="p3-reader-download-btn"
                onClick={() => onDownload(content.title, isDirectoryZip)}
              >
                {isDirectoryZip ? (
                  <>
                    <FolderArchive className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>打包下载 ZIP</span>
                  </>
                ) : (
                  <>
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>下载原件</span>
                  </>
                )}
              </Button>
            ) : null}
          </div>
        </div>

        {/* Sub-strip: honest byte progress / mode switcher / single-click jump to RM version custody */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 mr-tabular">
            <span className="font-mono text-mr-ink-secondary">{content.sourceRef}</span>
            {content.kind === "text" ? (
              <>
                <span aria-hidden="true">·</span>
                <span>
                  UTF-8 字节读取：已加载{" "}
                  <strong className="font-mono text-mr-ink">
                    {formatByteSize(loadedBytes)}
                  </strong>{" "}
                  / 共{" "}
                  <strong className="font-mono text-mr-ink">
                    {formatByteSize(content.totalBytes)}
                  </strong>
                </span>
              </>
            ) : null}
            {content.kind === "binary" ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="font-mono">{content.mediaType}</span>
                <span aria-hidden="true">·</span>
                <span className="font-mono text-mr-ink">
                  {formatByteSize(content.totalBytes)}
                </span>
              </>
            ) : null}
            {content.kind === "structured_json" ? (
              <>
                <span aria-hidden="true">·</span>
                <span>{content.recordKindLabel}</span>
              </>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {content.kind === "text" && content.mediaType === "text/markdown" ? (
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

            {versionRef && onOpenCustodyVersion ? (
              <button
                type="button"
                data-testid="p3-reader-open-custody-btn"
                onClick={() => onOpenCustodyVersion(versionRef)}
                className="inline-flex items-center gap-1 rounded-[8px] px-2 py-0.5 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
              >
                <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                <span>查看此版本保管与生命周期 →</span>
              </button>
            ) : null}
          </div>
        </div>
      </header>

      {/* Scrollable Body */}
      <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-4 space-y-4">
        {/* 1. Directory Envelope */}
        {content.kind === "directory" ? (
          <div className="space-y-3">
            <DirectoryBreadcrumbBar
              rootLabel={content.rootLabel}
              currentEntryPath={content.entryPath}
              custody={content.custody}
              subtreeBytes={content.subtreeBytes}
              totalItems={content.totalItems}
              accessPath={content.accessPath}
              accessPathOmittedReason={content.accessPathOmittedReason}
              items={content.items.map((item) => ({
                path: item.path,
                kind: item.kind,
                size: item.size,
              }))}
              onNavigate={(targetEntryPath) => {
                if (targetEntryPath === null) {
                  // Walk up to root
                  let cur = content;
                  while (cur.parentContentId && allContents[cur.parentContentId]?.kind === "directory") {
                    cur = allContents[cur.parentContentId] as typeof content;
                  }
                  onNavigateContent(cur.id);
                  return;
                }
                const directChild = content.items.find((i) => i.path === targetEntryPath);
                if (directChild) {
                  onNavigateContent(directChild.targetContentId);
                  return;
                }
                if (content.parentContentId) {
                  onNavigateContent(content.parentContentId);
                }
              }}
              onSelectFile={(filePath) => {
                const match = content.items.find((i) => i.path === filePath);
                if (match) onNavigateContent(match.targetContentId);
              }}
            />

            <p className="m-0 flex items-center gap-2 text-[12px] text-mr-ink-muted">
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                {content.custody === "linked_local"
                  ? "本地外链目录：按单层实时浏览、不复制大文件；可直接在宿主机目录中补充文件。打包下载将生成无压缩 ZIP64 归档。"
                  : "受管只读快照目录：按单层逐级浏览（每页最多 25 项）；打包下载生成无压缩 ZIP64 归档。"}
              </span>
            </p>
          </div>
        ) : null}

        {/* 2. Multi-Selection Scope Picker Envelope */}
        {content.kind === "selections" ? (
          <div className="space-y-3" data-testid="p3-reader-selections">
            <p className="m-0 text-[13px] text-mr-ink-secondary">
              此资源版本绑定了多个精确材料范围，选择一个范围进入目录或原文阅读：
            </p>
            <div className="space-y-2">
              {content.items.map((sel) => (
                <button
                  key={sel.selectionRef}
                  type="button"
                  onClick={() => onNavigateContent(sel.targetContentId)}
                  className="flex w-full items-center justify-between gap-3 rounded-[14px] border border-mr-border bg-mr-surface-subtle/55 px-4 py-3 text-left hover:border-mr-accent hover:bg-mr-accent-soft/35 transition-colors cursor-pointer"
                >
                  <div className="space-y-0.5 min-w-0">
                    <div className="flex items-center gap-2">
                      <Layers className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                      <span className="font-mono text-[13px] font-semibold text-mr-ink">
                        {sel.scopePath ?? "整个资产根目录"}
                      </span>
                    </div>
                    <p className="m-0 text-[12px] text-mr-ink-secondary">{sel.summary}</p>
                  </div>
                  <span className="text-[12px] font-medium text-mr-accent-fg-soft shrink-0">
                    打开 →
                  </span>
                </button>
              ))}
            </div>
          </div>
        ) : null}

        {/* 3. Binary File Envelope (text === null) */}
        {content.kind === "binary" ? (
          <div
            data-testid="p3-reader-binary"
            className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/60 p-5 space-y-3.5"
          >
            <div className="flex items-start gap-3">
              <div className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] bg-mr-accent-soft text-mr-accent-fg-soft">
                <FileCode2 className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className="space-y-1 min-w-0">
                <div className="text-[14px] font-semibold text-mr-ink">
                  二进制原件（不支持按文本展开）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  {content.hint}
                </p>
              </div>
            </div>

            {content.accessPath ? (
              <div className="rounded-[10px] border border-mr-divider bg-white px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 space-y-0.5">
                  <div className="text-[12px] text-mr-ink-muted">本地只读路径</div>
                  <code className="block font-mono text-[12px] text-mr-ink break-all">
                    {content.accessPath}
                  </code>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void copyText(content.accessPath!, "path", "本地只读路径")}
                >
                  {copiedKey === "path" ? "已复制" : "复制路径"}
                </Button>
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <Button
                variant="primary"
                size="sm"
                onClick={() => onDownload(content.title, false)}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>下载原件（{formatByteSize(content.totalBytes)}）</span>
              </Button>
            </div>
          </div>
        ) : null}

        {/* 4. Text / Markdown Envelope (with UTF-8 byte pagination) */}
        {content.kind === "text" ? (
          <div className="space-y-3.5">
            {content.accessPath ? (
              <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[12px]">
                <div className="flex flex-wrap items-baseline gap-2 min-w-0">
                  <span className="text-mr-ink-muted shrink-0">本地只读路径</span>
                  <code className="font-mono text-mr-ink break-all">{content.accessPath}</code>
                </div>
                <button
                  type="button"
                  onClick={() => void copyText(content.accessPath!, "path", "本地只读路径")}
                  className="text-mr-accent-fg-soft font-medium hover:underline cursor-pointer shrink-0"
                >
                  复制路径
                </button>
              </div>
            ) : null}

            {content.mediaType === "text/markdown" && !rawTextMode ? (
              <div className="rounded-[14px] border border-mr-divider bg-white px-5 py-4">
                <MarkdownContent content={combinedText} />
              </div>
            ) : (
              <pre className="m-0 overflow-x-auto rounded-[14px] border border-mr-divider bg-mr-surface-subtle/65 p-4 font-mono text-[12.5px] leading-[1.65] text-mr-ink whitespace-pre-wrap break-words">
                {combinedText}
              </pre>
            )}

            {simulatedError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg"
              >
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>续读下一段时网络波动，已读取的 {formatByteSize(loadedBytes)} 正文已完整保留。</span>
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setSimulatedError(false);
                    setLoadedChunkCount((c) => Math.min(content.chunks.length, c + 1));
                  }}
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>原地重试续读</span>
                </Button>
              </div>
            ) : null}

            {hasMoreChunks ? (
              <div
                data-testid="p3-reader-byte-pagination"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/70 px-4 py-2.5 text-[12px]"
              >
                <span className="text-mr-ink-secondary mr-tabular">
                  当前按 UTF-8 字节偏移分页读取 · 还有{" "}
                  <strong className="font-mono text-mr-ink">
                    {formatByteSize(remainingBytes)}
                  </strong>{" "}
                  未展开
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    data-testid="p3-reader-load-more-16k"
                    onClick={() =>
                      setLoadedChunkCount((c) => Math.min(content.chunks.length, c + 1))
                    }
                  >
                    继续读取（+16 KB）
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    data-testid="p3-reader-load-more-64k"
                    onClick={() => setLoadedChunkCount(content.chunks.length)}
                  >
                    读取大段（最多 +64 KB）
                  </Button>
                </div>
              </div>
            ) : (
              <div className="text-[12px] text-mr-ink-muted mr-tabular">
                已完整读取全部 {formatByteSize(content.totalBytes)} 原文。
              </div>
            )}
          </div>
        ) : null}

        {/* 5. Structured Research Record JSON Envelope */}
        {content.kind === "structured_json" ? (
          <div className="space-y-3.5" data-testid="p3-reader-structured">
            {content.badges && content.badges.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5">
                {content.badges.map((b) => (
                  <Badge key={b.label} tone={b.tone ?? "neutral"}>
                    {b.label}
                  </Badge>
                ))}
              </div>
            ) : null}

            {content.goalImpactDisclaimer ? (
              <div
                role="note"
                className="flex items-start gap-2 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-3.5 py-2.5 text-[12px] leading-[1.55] text-mr-caution-fg"
              >
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{content.goalImpactDisclaimer}</span>
              </div>
            ) : null}

            {content.hiddenMaterialNote ? (
              <div
                role="note"
                className="flex items-start gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/75 px-3.5 py-2 text-[12px] leading-[1.55] text-mr-ink-secondary"
              >
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
                <span>{content.hiddenMaterialNote}</span>
              </div>
            ) : null}

            <div className="space-y-3">
              {content.sections.map((sec) => (
                <section
                  key={sec.heading}
                  className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 px-4 py-3 space-y-1"
                >
                  <h4 className="m-0 text-[12px] font-semibold text-mr-ink-muted">
                    {sec.heading}
                  </h4>
                  <p className="m-0 text-[13.5px] leading-[1.65] text-mr-ink whitespace-pre-wrap">
                    {sec.body}
                  </p>
                </section>
              ))}
            </div>

            {content.metricsRows && content.metricsRows.length > 0 ? (
              <ExactMetricsTable
                rows={content.metricsRows}
                truncated={content.metricsTruncated}
                totalRows={content.metricsTotal}
              />
            ) : null}

            {content.constraintRefForTreatments && onOpenGuidanceTreatments ? (
              <div>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => onOpenGuidanceTreatments(content.constraintRefForTreatments!)}
                >
                  查看 Agent 处理记录（{content.treatmentCount ?? 0}）
                </Button>
              </div>
            ) : null}

            <TechnicalDetailsFold
              label="查看完整原件 JSON 与技术标识"
              fields={[
                { label: "来源标识", value: content.sourceRef },
                { label: "记录类型", value: content.recordKindLabel },
              ]}
              payload={content.rawJson}
            />
          </div>
        ) : null}

        {/* Unified Reference Fold for Non-JSON Content */}
        {content.kind !== "structured_json" ? (
          <TechnicalDetailsFold
            label="技术详情 · 精确引用"
            fields={[
              { label: "source_ref", value: content.sourceRef },
              { label: "version_ref", value: versionRef ?? "—" },
              {
                label: "entry_path",
                value: "entryPath" in content ? (content.entryPath ?? "根目录") : "—",
              },
            ]}
          />
        ) : null}
      </div>
    </section>
  );
}
