import * as React from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Code2,
  Copy,
  Download,
  FileCode2,
  FileText,
  HardDrive,
  MessageSquarePlus,
} from "lucide-react";
import { Badge, Button, MarkdownContent } from "@/design-system/ui";
import { formatByteSize, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  classifyFilePreviewState,
  INLINE_TEXT_PREVIEW_MAX_BYTES,
  type PreviewWorkspaceFile,
} from "../writingFixtures";

export type WritingFilePreviewPaneProps = {
  file: PreviewWorkspaceFile;
  workspacePath: string | null;
  onClose: () => void;
  onDownload: (file: PreviewWorkspaceFile) => void;
  onInsertForRevision: (file: PreviewWorkspaceFile) => void;
  onToast: (message: string) => void;
};

/**
 * Wide-screen safe file previewer inside P4 Writing Studio.
 * - Text/Markdown/TeX/JSON/CSV <= 512 KiB: lazy-loaded on explicit click, safe Markdown or plain text (zero raw HTML).
 * - Text > 512 KiB or unreadable > 64 MiB: honest size boundary card + download / workspace path hint.
 * - PDF/DOCX/PPTX/ZIP binaries: clean metadata card + one-click original download.
 */
export function WritingFilePreviewPane({
  file,
  workspacePath,
  onClose,
  onDownload,
  onInsertForRevision,
  onToast,
}: WritingFilePreviewPaneProps) {
  const [rawTextMode, setRawTextMode] = React.useState(false);
  const [loadingText, setLoadingText] = React.useState(false);
  const [loadedText, setLoadedText] = React.useState<string | null>(null);
  const [copiedPath, setCopiedPath] = React.useState(false);

  const previewState = React.useMemo(() => classifyFilePreviewState(file), [file]);
  const isMarkdown = /\.(md|markdown)$/i.test(file.path);
  const canDownload =
    file.readable && file.download_url.startsWith("/api/v1/companion/files/content?");

  // Simulate on-click lazy fetch for previewable text files (never pre-fetched in list)
  React.useEffect(() => {
    setRawTextMode(false);
    setLoadedText(null);
    if (previewState.kind !== "text_ready") {
      setLoadingText(false);
      return;
    }
    setLoadingText(true);
    const timer = window.setTimeout(() => {
      setLoadedText(file.previewText ?? "(该文件当前为空)");
      setLoadingText(false);
    }, 180);
    return () => window.clearTimeout(timer);
  }, [file.path, file.sha256, file.previewText, previewState.kind]);

  const copyRelativePath = async () => {
    try {
      await navigator.clipboard?.writeText(file.path);
      setCopiedPath(true);
      window.setTimeout(() => setCopiedPath(false), 1500);
      onToast(`已复制相对路径：${file.path}`);
    } catch {
      onToast(`文件路径：${file.path}`);
    }
  };

  const fileName = file.path.split("/").pop() ?? file.path;

  return (
    <section
      aria-label="写作文件安全预览器"
      data-testid="p4-file-preview-pane"
      className="flex flex-1 min-h-0 flex-col bg-white overflow-hidden min-w-0"
    >
      {/* Top Toolbar */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/70 px-4 py-2.5 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <Button
              variant="outline"
              size="sm"
              data-testid="p4-preview-back-btn"
              onClick={onClose}
              className="shrink-0"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>返回写作对话</span>
            </Button>
            <h3 className="m-0 text-[15px] leading-[1.35] font-semibold text-mr-ink truncate">
              {fileName}
            </h3>
            <Badge tone="neutral" className="font-mono shrink-0 mr-tabular">
              {typeof file.bytes === "number" ? formatByteSize(file.bytes) : "大小未知"}
            </Badge>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void copyRelativePath()}
            >
              {copiedPath ? (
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

            <Button
              variant="secondary"
              size="sm"
              data-testid="p4-preview-revise-btn"
              onClick={() => onInsertForRevision(file)}
            >
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>带入输入框继续改稿</span>
            </Button>

            <Button
              variant="primary"
              size="sm"
              disabled={!canDownload}
              data-testid="p4-preview-download-btn"
              onClick={() => onDownload(file)}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>下载原件</span>
            </Button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <code className="font-mono text-mr-ink-secondary break-all">{file.path}</code>
            <span aria-hidden="true">·</span>
            <span className="truncate">{file.description}</span>
          </div>

          {previewState.kind === "text_ready" && isMarkdown ? (
            <div
              role="group"
              aria-label="正文显示模式"
              className="inline-flex rounded-[8px] border border-mr-border bg-white p-0.5 text-[12px] shrink-0"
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
        </div>
      </header>

      {/* Scrollable Preview Body */}
      <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-4">
        {previewState.kind === "text_ready" ? (
          loadingText ? (
            <div className="rounded-[14px] border border-mr-divider bg-mr-surface-subtle/50 p-6 text-[13px] text-mr-ink-secondary">
              正在按需读取文件内容（点击时加载，安全只读渲染）…
            </div>
          ) : isMarkdown && !rawTextMode ? (
            <div className="mx-auto max-w-[860px] rounded-[16px] border border-mr-divider bg-white px-6 py-5 shadow-mr-card">
              <MarkdownContent content={loadedText ?? ""} />
            </div>
          ) : (
            <pre className="m-0 mx-auto max-w-[920px] overflow-x-auto rounded-[14px] border border-mr-divider bg-mr-surface-subtle/65 p-4 font-mono text-[12.5px] leading-[1.65] text-mr-ink whitespace-pre-wrap break-words">
              {loadedText ?? ""}
            </pre>
          )
        ) : null}

        {previewState.kind === "text_too_large" ? (
          <div className="mx-auto max-w-[680px] rounded-[16px] border border-mr-border bg-mr-surface-subtle/60 p-5 space-y-3">
            <div className="flex items-start gap-3">
              <AlertTriangle className="mt-0.5 h-5 w-5 text-mr-caution-fg shrink-0" aria-hidden="true" />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  文件体积超过在线预览上限（{formatByteSize(INLINE_TEXT_PREVIEW_MAX_BYTES)}）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  为避免大文本卡顿页面，超过 512 KB 的文本文件不在浏览器内直接展开，你可以一键下载原件查看。
                </p>
              </div>
            </div>
            <Button variant="primary" size="sm" disabled={!canDownload} onClick={() => onDownload(file)}>
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>下载原件（{typeof file.bytes === "number" ? formatByteSize(file.bytes) : "—"}）</span>
            </Button>
          </div>
        ) : null}

        {previewState.kind === "unreadable_too_large" ? (
          <div
            data-testid="p4-preview-over-64m"
            className="mx-auto max-w-[680px] rounded-[16px] border border-mr-caution-border/70 bg-mr-caution-bg/50 p-5 space-y-3"
          >
            <div className="flex items-start gap-3">
              <HardDrive className="mt-0.5 h-5 w-5 text-mr-caution-fg shrink-0" aria-hidden="true" />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  超过 64 MiB 单文件在线下载上限
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  {file.binaryHint ?? "该文件超过在线接口 64 MiB 传输上限，请直接在宿主机持久化工作空间目录中获取。"}
                </p>
              </div>
            </div>
            {workspacePath ? (
              <div className="rounded-[10px] border border-mr-divider bg-white px-3.5 py-2.5 text-[12px] space-y-0.5">
                <div className="text-mr-ink-muted">宿主机持久化目录位置</div>
                <code className="block font-mono text-mr-ink break-all">
                  {workspacePath}/{file.path}
                </code>
              </div>
            ) : null}
          </div>
        ) : null}

        {previewState.kind === "binary" ? (
          <div
            data-testid="p4-preview-binary-card"
            className="mx-auto max-w-[680px] rounded-[16px] border border-mr-border bg-mr-surface-subtle/60 p-5 space-y-3.5"
          >
            <div className="flex items-start gap-3">
              <div className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] bg-mr-accent-soft text-mr-accent-fg-soft">
                <FileCode2 className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className="space-y-1 min-w-0">
                <div className="text-[14px] font-semibold text-mr-ink">
                  成品二进制文件（{file.mediaType}）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  {file.binaryHint ?? "PDF / DOCX / PPTX / ZIP 等排版成品直接下载原件打开，不经浏览器二次转码失真。"}
                </p>
              </div>
            </div>

            <div className="rounded-[10px] border border-mr-divider bg-white px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3 text-[12px]">
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="text-mr-ink-muted">相对路径</div>
                <code className="block font-mono text-mr-ink break-words">{file.path}</code>
              </div>
              <div className="shrink-0 space-y-0.5 sm:text-right">
                <div className="text-mr-ink-muted">文件大小</div>
                <span className="font-mono text-mr-ink mr-tabular">
                  {typeof file.bytes === "number" ? formatByteSize(file.bytes) : "—"}
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <Button variant="primary" size="sm" disabled={!canDownload} onClick={() => onDownload(file)}>
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>下载原件</span>
              </Button>
              <Button variant="outline" size="sm" onClick={() => onInsertForRevision(file)}>
                <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>带入当前会话继续改稿</span>
              </Button>
            </div>
          </div>
        ) : null}

        <div className="mx-auto max-w-[860px]">
          <TechnicalDetailsFold
            label="技术详情 · 文件归属"
            fields={[
              { label: "workspace_ref", value: file.workspace_ref },
              { label: "path", value: file.path },
              { label: "media_type", value: file.mediaType },
              { label: "readable", value: file.readable ? "true" : "false" },
            ]}
          />
        </div>
      </div>
    </section>
  );
}
