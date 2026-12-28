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
  RefreshCw,
} from "lucide-react";
import type { CompanionFile } from "@/api";
import type { ToastHandler } from "@/app/types";
import { Badge, Button, MarkdownContent } from "@/design-system/ui";
import { formatByteSize, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  classifyFilePreviewState,
  guessFileMediaType,
  INLINE_TEXT_PREVIEW_MAX_BYTES,
  isSafeCompanionDownloadUrl,
} from "./writingAdapters";

export type WritingFilePreviewPaneProps = {
  file: CompanionFile;
  workspacePath: string | null;
  onClose: () => void;
  onInsertForRevision: (file: CompanionFile) => void;
  /** Called automatically on HTTP 409 workspace_content_changed so the caller refreshes file list. */
  onContentChanged: () => void;
  onToast: ToastHandler;
};

type FetchTextState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; text: string }
  | { status: "too_large_runtime"; observedBytes: number }
  | { status: "content_changed" }
  | { status: "unreadable_too_large" }
  | { status: "error"; message: string };

/**
 * Wide-screen safe file previewer inside P4 Writing Studio.
 * - Lazily fetches real `file.download_url` ONLY on click when `readable && bytes <= 512 KiB && text-like`.
 * - Renders Markdown with safe GFM `MarkdownContent` (raw HTML disabled),
 *   or plain `<pre>` text.
 * - Handles `file.readable === false` (`workspace_file_too_large`) and HTTP 409 `workspace_content_changed`
 *   (auto-refreshes file list and shows honest prompt).
 */
export function WritingFilePreviewPane({
  file,
  workspacePath,
  onClose,
  onInsertForRevision,
  onContentChanged,
  onToast,
}: WritingFilePreviewPaneProps) {
  const [rawTextMode, setRawTextMode] = React.useState(false);
  const [fetchState, setFetchState] = React.useState<FetchTextState>({ status: "idle" });
  const [reloadNonce, setReloadNonce] = React.useState(0);
  const [copiedPath, setCopiedPath] = React.useState(false);

  const onContentChangedRef = React.useRef(onContentChanged);
  onContentChangedRef.current = onContentChanged;
  const onToastRef = React.useRef(onToast);
  onToastRef.current = onToast;
  const autoRefreshedKeyRef = React.useRef<string | null>(null);

  const previewState = React.useMemo(() => classifyFilePreviewState(file), [file]);
  const mediaType = React.useMemo(() => guessFileMediaType(file.path), [file.path]);
  const isMarkdown = /\.(md|markdown)$/i.test(file.path);
  const canDownload = isSafeCompanionDownloadUrl(file);

  React.useEffect(() => {
    setRawTextMode(false);
    if (previewState.kind !== "text_ready" || !canDownload) {
      setFetchState({ status: "idle" });
      return;
    }

    const controller = new AbortController();
    setFetchState({ status: "loading" });

    void (async () => {
      try {
        const response = await fetch(file.download_url, {
          credentials: "same-origin",
          cache: "no-store",
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;

        if (!response.ok) {
          let code: string | null = null;
          try {
            const payload = (await response.json()) as {
              detail?: { code?: string } | string;
            };
            if (typeof payload.detail === "string") {
              code = payload.detail;
            } else if (payload.detail && typeof payload.detail.code === "string") {
              code = payload.detail.code;
            }
          } catch {
            // Non-JSON error body; fall through to status handling.
          }

          if (response.status === 409 && code === "workspace_content_changed") {
            setFetchState({ status: "content_changed" });
            const key = `${file.path}:${file.sha256}`;
            if (autoRefreshedKeyRef.current !== key) {
              autoRefreshedKeyRef.current = key;
              onToastRef.current(
                "文件在磁盘上已更新（HTTP 409），已自动刷新共享文件夹清单。",
                "caution",
              );
              onContentChangedRef.current();
            }
            return;
          }
          if (code === "workspace_file_too_large") {
            setFetchState({ status: "unreadable_too_large" });
            return;
          }
          setFetchState({
            status: "error",
            message:
              code
                ? `文件内容暂时无法读取（${code}，HTTP ${response.status}）。`
                : `文件内容暂时无法读取（HTTP ${response.status}），可重试或直接下载原件。`,
          });
          return;
        }

        const buffer = await response.arrayBuffer();
        if (controller.signal.aborted) return;

        if (buffer.byteLength > INLINE_TEXT_PREVIEW_MAX_BYTES) {
          setFetchState({
            status: "too_large_runtime",
            observedBytes: buffer.byteLength,
          });
          return;
        }

        const decoded = new TextDecoder("utf-8", { fatal: false }).decode(buffer);
        setFetchState({ status: "ready", text: decoded });
      } catch {
        if (!controller.signal.aborted) {
          setFetchState({
            status: "error",
            message: "读取文件内容时网络中断，可点击重试或直接下载原件。",
          });
        }
      }
    })();

    return () => controller.abort();
  }, [file.download_url, file.path, file.sha256, previewState.kind, canDownload, reloadNonce]);

  const copyRelativePath = async () => {
    try {
      await navigator.clipboard?.writeText(file.path);
      setCopiedPath(true);
      window.setTimeout(() => setCopiedPath(false), 1500);
      onToast(`已复制相对路径：${file.path}`, "committed");
    } catch {
      onToast(`文件路径：${file.path}`, "neutral");
    }
  };

  const fileName = file.path.split("/").pop() ?? file.path;
  const effectiveTooLargeText =
    previewState.kind === "text_too_large" || fetchState.status === "too_large_runtime";
  const effectiveUnreadable =
    previewState.kind === "unreadable_too_large" ||
    fetchState.status === "unreadable_too_large";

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

            {canDownload ? (
              <Button variant="primary" size="sm" asChild data-testid="p4-preview-download-btn">
                <a href={file.download_url} download={fileName}>
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>下载原件</span>
                </a>
              </Button>
            ) : (
              <Button
                variant="primary"
                size="sm"
                disabled
                data-testid="p4-preview-download-btn"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span>暂不可在线下载</span>
              </Button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <code className="font-mono text-mr-ink-secondary break-all">{file.path}</code>
            <span aria-hidden="true">·</span>
            <span className="truncate">{mediaType}</span>
          </div>

          {previewState.kind === "text_ready" &&
          fetchState.status === "ready" &&
          isMarkdown ? (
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
        {fetchState.status === "content_changed" ? (
          <div
            role="status"
            data-testid="p4-preview-content-changed"
            className="mx-auto max-w-[680px] rounded-[16px] border border-mr-caution-border bg-mr-caution-bg/65 p-5 space-y-3"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle
                className="mt-0.5 h-5 w-5 text-mr-caution-fg shrink-0"
                aria-hidden="true"
              />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  文件内容刚刚发生了更新（已自动刷新文件清单）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  磁盘上的该文件版本已不同于当前打开的快照（HTTP 409）。系统已自动刷新共享文件夹清单，避免展示过期内容；请等待清单同步或返回重新点选最新版本查看。
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="primary"
                size="sm"
                onClick={() => {
                  onContentChanged();
                  setReloadNonce((n) => n + 1);
                }}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重新刷新并读取</span>
              </Button>
              <Button variant="outline" size="sm" onClick={onClose}>
                <span>返回写作对话</span>
              </Button>
            </div>
          </div>
        ) : fetchState.status === "error" ? (
          <div
            role="alert"
            className="mx-auto max-w-[680px] rounded-[16px] border border-mr-blocker-border bg-mr-blocker-bg/65 p-5 space-y-3"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle
                className="mt-0.5 h-5 w-5 text-mr-blocker-fg shrink-0"
                aria-hidden="true"
              />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-blocker-fg">
                  预览读取未完成
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  {fetchState.message}
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setReloadNonce((n) => n + 1)}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重试读取</span>
              </Button>
              {canDownload ? (
                <Button variant="primary" size="sm" asChild>
                  <a href={file.download_url} download={fileName}>
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>直接下载原件</span>
                  </a>
                </Button>
              ) : null}
            </div>
          </div>
        ) : effectiveUnreadable ? (
          <div
            data-testid="p4-preview-over-64m"
            className="mx-auto max-w-[680px] rounded-[16px] border border-mr-caution-border/70 bg-mr-caution-bg/50 p-5 space-y-3"
          >
            <div className="flex items-start gap-3">
              <HardDrive
                className="mt-0.5 h-5 w-5 text-mr-caution-fg shrink-0"
                aria-hidden="true"
              />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  文件超过在线读取上限（workspace_file_too_large）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  该文件当前标记为暂不可在线读取（通常超过 64 MiB 单文件在线下载上限），请直接在宿主机持久化工作空间目录中获取原件。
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
        ) : effectiveTooLargeText ? (
          <div className="mx-auto max-w-[680px] rounded-[16px] border border-mr-border bg-mr-surface-subtle/60 p-5 space-y-3">
            <div className="flex items-start gap-3">
              <AlertTriangle
                className="mt-0.5 h-5 w-5 text-mr-caution-fg shrink-0"
                aria-hidden="true"
              />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  文件体积超过在线文本预览上限（{formatByteSize(INLINE_TEXT_PREVIEW_MAX_BYTES)}）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  为避免大文本卡顿页面，超过 512 KB 的文本文件不在浏览器内直接展开，你可以直接下载原件查看。
                </p>
              </div>
            </div>
            {canDownload ? (
              <Button variant="primary" size="sm" asChild>
                <a href={file.download_url} download={fileName}>
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    下载原件（
                    {fetchState.status === "too_large_runtime"
                      ? formatByteSize(fetchState.observedBytes)
                      : typeof file.bytes === "number"
                        ? formatByteSize(file.bytes)
                        : "—"}
                    ）
                  </span>
                </a>
              </Button>
            ) : null}
          </div>
        ) : previewState.kind === "text_ready" ? (
          fetchState.status === "loading" || fetchState.status === "idle" ? (
            <div className="mx-auto max-w-[860px] rounded-[14px] border border-mr-divider bg-mr-surface-subtle/50 p-6 text-[13px] text-mr-ink-secondary">
              正在按需读取文件内容（点击时加载，安全只读渲染）…
            </div>
          ) : fetchState.status === "ready" ? (
            isMarkdown && !rawTextMode ? (
              <div className="mx-auto max-w-[860px] rounded-[16px] border border-mr-divider bg-white px-6 py-5 shadow-mr-card">
                <MarkdownContent content={fetchState.text || "（该文件当前为空）"} />
              </div>
            ) : (
              <pre className="m-0 mx-auto max-w-[920px] overflow-x-auto rounded-[14px] border border-mr-divider bg-mr-surface-subtle/65 p-4 font-mono text-[12.5px] leading-[1.65] text-mr-ink whitespace-pre-wrap break-words">
                {fetchState.text || "（该文件当前为空）"}
              </pre>
            )
          ) : null
        ) : (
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
                  成品二进制文件（{mediaType}）
                </div>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                  PDF / DOCX / PPTX / ZIP 等排版成品直接下载原件打开，不经浏览器二次转码失真。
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
              {canDownload ? (
                <Button variant="primary" size="sm" asChild>
                  <a href={file.download_url} download={fileName}>
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>下载原件</span>
                  </a>
                </Button>
              ) : null}
              <Button variant="outline" size="sm" onClick={() => onInsertForRevision(file)}>
                <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>带入当前会话继续改稿</span>
              </Button>
            </div>
          </div>
        )}

        <div className="mx-auto max-w-[860px]">
          <TechnicalDetailsFold
            label="技术详情 · 文件归属"
            fields={[
              { label: "workspace_ref", value: file.workspace_ref },
              { label: "path", value: file.path },
              { label: "media_type", value: mediaType },
              { label: "readable", value: file.readable ? "true" : "false" },
              { label: "sha256", value: file.sha256 },
            ]}
          />
        </div>
      </div>
    </section>
  );
}
