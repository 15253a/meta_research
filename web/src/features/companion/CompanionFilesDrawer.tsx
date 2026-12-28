import * as React from "react";
import {
  ChevronDown,
  ChevronUp,
  Download,
  FileText,
  FolderOpen,
  RefreshCw,
} from "lucide-react";
import { fetchCompanionFiles, type CompanionFile } from "@/api";
import { Button } from "@/design-system/ui";
import { formatByteSize } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { humanizeCompanionError } from "./companionAdapters";

export type CompanionFilesDrawerProps = {
  scopeRef: string;
  refreshKey: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  stillMotion?: boolean;
};

export function CompanionFilesDrawer({
  scopeRef,
  refreshKey,
  open,
  onOpenChange,
  stillMotion = false,
}: CompanionFilesDrawerProps) {
  const [files, setFiles] = React.useState<CompanionFile[]>([]);
  const [nextOffset, setNextOffset] = React.useState<number | null>(null);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<{ summary: string; code: string } | null>(
    null,
  );
  const [refreshTick, setRefreshTick] = React.useState(0);
  const abortRef = React.useRef<AbortController | null>(null);

  React.useEffect(() => {
    setFiles([]);
    setNextOffset(null);
    setError(null);
  }, [scopeRef]);

  const loadPage = React.useCallback(
    async (offset: number) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const page = await fetchCompanionFiles(
          scopeRef,
          offset,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setFiles((current) =>
          offset === 0 ? page.files : [...current, ...page.files],
        );
        setNextOffset(page.next_offset);
      } catch (caught) {
        if (!controller.signal.aborted) {
          setError(
            humanizeCompanionError(caught, "文件列表暂时无法读取，可点击刷新重试。"),
          );
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [scopeRef],
  );

  React.useEffect(() => {
    if (!open) return;
    void loadPage(0);
    return () => {
      abortRef.current?.abort();
    };
  }, [open, scopeRef, refreshKey, refreshTick, loadPage]);

  return (
    <div className="shrink-0 border-b border-[#E5E6F4] bg-white/55 px-3.5 py-1.5">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => onOpenChange(!open)}
          aria-expanded={open}
          data-testid="companion-files-toggle"
          className="flex flex-1 min-w-0 items-center justify-between gap-2 py-0.5 text-left text-[12px] text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
        >
          <span className="inline-flex items-center gap-1.5 min-w-0 font-medium">
            <FolderOpen
              className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
              aria-hidden="true"
            />
            <span className="truncate">
              助手文件{files.length > 0 ? `（${files.length}${nextOffset !== null ? "+" : ""}）` : ""}
              <span className="text-mr-ink-muted font-normal"> · 工作空间持久保留</span>
            </span>
          </span>
          {open ? (
            <ChevronUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          )}
        </button>

        {open ? (
          <Button
            variant="ghost"
            size="sm"
            disabled={loading}
            onClick={() => setRefreshTick((v) => v + 1)}
            aria-label="刷新文件"
            className="h-7 px-2 text-[12px] shrink-0"
          >
            <RefreshCw
              className={cn(
                "h-3 w-3",
                loading && !stillMotion && "animate-spin mr-spin",
              )}
              aria-hidden="true"
            />
            <span>刷新</span>
          </Button>
        ) : null}
      </div>

      {open ? (
        <div
          data-testid="companion-files-panel"
          className="mt-2 pb-1 space-y-2 text-[12px]"
        >
          <p className="m-0 text-mr-ink-muted leading-[1.45]">
            这里保留本研究的材料、草稿与交付文件；开启新对话后仍可直接读取与下载。
          </p>

          {error ? (
            <div
              role="alert"
              className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-mr-blocker-fg space-y-1"
            >
              <div>{error.summary}</div>
              <details className="text-[12px]">
                <summary className="cursor-pointer font-medium">技术详情</summary>
                <code className="mt-1 block break-all font-mono text-[12px]">
                  {error.code}
                </code>
              </details>
            </div>
          ) : null}

          {loading && files.length === 0 ? (
            <p role="status" className="m-0 text-mr-ink-muted">
              正在读取文件列表…
            </p>
          ) : null}

          {!loading && !error && files.length === 0 ? (
            <p className="m-0 text-mr-ink-muted">
              工作空间目录中还没有可下载文件。
            </p>
          ) : null}

          {files.length > 0 ? (
            <ul className="m-0 p-0 list-none space-y-1.5 max-h-[210px] overflow-y-auto mr-pane-scroll">
              {files.map((file) => {
                const canDownload =
                  file.readable &&
                  file.download_url.startsWith("/api/v1/companion/files/content?");
                const sizeLabel =
                  typeof file.bytes === "number"
                    ? formatByteSize(file.bytes) || `${file.bytes} B`
                    : "大小暂不可读";

                return (
                  <li
                    key={`${file.workspace_ref}:${file.path}`}
                    className="flex items-center justify-between gap-2 rounded-[10px] border border-[#E5E6F4] bg-white/90 px-2.5 py-1.5"
                  >
                    <div className="flex items-center gap-2 min-w-0 flex-1">
                      <FileText
                        className="h-3.5 w-3.5 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                      <div className="min-w-0 flex-1">
                        {canDownload ? (
                          <a
                            href={file.download_url}
                            download
                            title={file.path}
                            className="block font-mono text-[12px] font-medium text-mr-ink hover:text-mr-accent-fg-soft truncate"
                          >
                            {file.path}
                          </a>
                        ) : (
                          <span
                            title={file.path}
                            className="block font-mono text-[12px] text-mr-ink-muted truncate"
                          >
                            {file.path} · 暂不可读
                          </span>
                        )}
                        <span className="block text-[12px] text-mr-ink-muted mr-tabular">
                          {sizeLabel}
                        </span>
                      </div>
                    </div>

                    {canDownload ? (
                      <a
                        href={file.download_url}
                        download
                        aria-label={`下载 ${file.path}`}
                        className="inline-flex items-center gap-1 rounded-[8px] px-2 py-1 text-[12px] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft shrink-0 transition-colors"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>下载</span>
                      </a>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}

          {nextOffset !== null ? (
            <div className="pt-0.5">
              <Button
                variant="outline"
                size="sm"
                disabled={loading}
                onClick={() => void loadPage(nextOffset)}
                className="h-7 px-2.5 text-[12px]"
              >
                {loading ? "加载中…" : "更多文件"}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
