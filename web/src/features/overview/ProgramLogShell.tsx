import * as React from "react";
import {
  ArrowUp,
  ChevronDown,
  ChevronUp,
  Columns2,
  Maximize2,
  Minimize2,
  RefreshCw,
  Terminal,
  WrapText,
} from "lucide-react";
import { fetchTargetRawOutput, type BundleTargetProjection } from "@/api";
import {
  formatExperimentLogText,
  LOG_PAGE_BYTES,
  mergeExperimentLogPage,
  validateExperimentLogList,
  validateExperimentLogPage,
  type ExperimentLogList,
  type ExperimentLogPage,
  type ExperimentLogWindow,
} from "@/experimentLogModel";
import { formatByteSize, LivePulseBeacon } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";

export type ProgramLogShellProps = {
  targets: readonly BundleTargetProjection[];
  preferredTargetRef?: string | null;
  paused: boolean;
  stillMotion: boolean;
  defaultExpanded?: boolean;
  expandRequestSeq?: number;
};

type LogViewMode = "files" | "raw";

const POLL_MS = 2_000;
const REQUEST_TIMEOUT_MS = 8_000;

async function readLogJson<T>(url: string, signal: AbortSignal): Promise<T> {
  const req = new AbortController();
  const cancel = () => req.abort(signal.reason);
  let timedOut = false;
  signal.addEventListener("abort", cancel, { once: true });
  if (signal.aborted) cancel();
  const timer = window.setTimeout(() => {
    timedOut = true;
    req.abort();
  }, REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: req.signal,
    });
    if (!response.ok) {
      let code = `request_failed:${response.status}`;
      try {
        const body = (await response.json()) as {
          detail?: { code?: string };
          error?: { code?: string };
        };
        code = body.detail?.code ?? body.error?.code ?? code;
      } catch {
        /* preserve HTTP status */
      }
      throw new Error(code);
    }
    return (await response.json()) as T;
  } catch (err) {
    if (timedOut && !signal.aborted) throw new Error("experiment_log_timeout");
    throw err;
  } finally {
    window.clearTimeout(timer);
    signal.removeEventListener("abort", cancel);
  }
}

function friendlyLogError(code: string): string {
  if (code === "experiment_log_timeout") return "读取运行日志超时，正在自动重试。";
  if (code === "experiment_log_identity_invalid") return "日志所属工作项已变化，正在同步最新状态。";
  if (code === "experiment_log_not_found") return "该运行日志文件暂时不可读，正在重新扫描。";
  return "暂时无法读取运行日志，保留已载入内容并稍后自动重试。";
}

function SingleTargetLogPane({
  target,
  viewMode,
  wrapLines,
  rawControlChars,
  followTail,
  onFollowChange,
  paused,
  stillMotion,
  compactHeader,
  onPreviewLine,
}: {
  target: BundleTargetProjection;
  viewMode: LogViewMode;
  wrapLines: boolean;
  rawControlChars: boolean;
  followTail: boolean;
  onFollowChange: (follow: boolean) => void;
  paused: boolean;
  stillMotion: boolean;
  compactHeader: boolean;
  onPreviewLine?: (line: string) => void;
}) {
  const scope = `${target.target_ref}:${target.target_run_ref ?? ""}`;
  const [catalog, setCatalog] = React.useState<ExperimentLogList | null>(null);
  const [selectedLogRef, setSelectedLogRef] = React.useState<string | null>(null);
  const [fileWindow, setFileWindow] = React.useState<ExperimentLogWindow | null>(null);
  const [rawState, setRawState] = React.useState<{
    text: string;
    offset: number;
    nextOffset: number;
    sourceBytes: number;
    hasMore: boolean;
  } | null>(null);
  const [readingEarlier, setReadingEarlier] = React.useState(false);
  const [connection, setConnection] = React.useState<"connecting" | "connected" | "error">("connecting");
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [refreshSeq, setRefreshSeq] = React.useState(0);

  const selectedRef = React.useRef<string | null>(null);
  const contentRef = React.useRef<ExperimentLogWindow | null>(null);
  const rawNextOffsetRef = React.useRef(0);
  const followingRef = React.useRef(followTail);
  followingRef.current = followTail;
  const forceTailRef = React.useRef(false);
  const earlierRef = React.useRef<{ before: number; streamRef: string } | null>(null);
  const scrollRef = React.useRef<HTMLPreElement | null>(null);

  React.useEffect(() => {
    selectedRef.current = null;
    contentRef.current = null;
    rawNextOffsetRef.current = 0;
    forceTailRef.current = false;
    earlierRef.current = null;
    setCatalog(null);
    setSelectedLogRef(null);
    setFileWindow(null);
    setRawState(null);
    setReadingEarlier(false);
    setConnection("connecting");
    setError(null);
    setNotice(null);
  }, [scope]);

  // Poll real `/api/v1/bundle/targets/{ref}/experiment-logs` in "files" mode
  React.useEffect(() => {
    if (viewMode !== "files" || paused || !target.target_run_ref) return;
    let disposed = false;
    let timer: number | undefined;
    const controller = new AbortController();
    const base = `/api/v1/bundle/targets/${encodeURIComponent(target.target_ref)}/experiment-logs`;
    const scopeParams = new URLSearchParams({ target_run_ref: target.target_run_ref });

    const poll = async () => {
      let delay = POLL_MS;
      try {
        const listed = validateExperimentLogList(
          await readLogJson<ExperimentLogList>(`${base}?${scopeParams}`, controller.signal),
          target.target_ref,
          target.target_run_ref,
        );
        if (disposed) return;
        if (listed.status === "unavailable") {
          setCatalog((prev) =>
            prev?.target_ref === target.target_ref && prev.target_run_ref === target.target_run_ref
              ? prev
              : listed,
          );
          setConnection("error");
          setError(listed.reason?.code ?? "experiment_log_unavailable");
          setReadingEarlier(false);
          delay = 4_000;
          return;
        }
        setCatalog(listed);
        setConnection("connected");
        setError(null);

        const activeFile =
          listed.logs.find((l) => l.log_ref === selectedRef.current) ??
          listed.logs.find((l) => l.log_ref === listed.default_log_ref) ??
          listed.logs[0];

        if (!activeFile) {
          selectedRef.current = null;
          contentRef.current = null;
          earlierRef.current = null;
          setSelectedLogRef(null);
          setFileWindow(null);
          setReadingEarlier(false);
        } else {
          if (selectedRef.current !== activeFile.log_ref) {
            selectedRef.current = activeFile.log_ref;
            contentRef.current = null;
            earlierRef.current = null;
            setSelectedLogRef(activeFile.log_ref);
            setFileWindow(null);
            setReadingEarlier(false);
          }

          const existing = contentRef.current;
          const earlier = earlierRef.current;
          if (!followingRef.current && existing && !earlier) {
            if (activeFile.stream_ref && activeFile.stream_ref !== existing.streamRef) {
              setNotice("运行日志文件已轮换，已保留当前片段；点击「跟随最新」读取新文件末尾。");
              forceTailRef.current = true;
            } else if (activeFile.source_bytes < existing.nextOffset) {
              setNotice("运行日志文件已截断，已保留当前片段；点击「跟随最新」读取当前末尾。");
              forceTailRef.current = true;
            }
          } else {
            const requestedTail = forceTailRef.current;
            const baseWin = requestedTail || earlier ? null : existing;
            const params = new URLSearchParams({
              limit: String(LOG_PAGE_BYTES),
              target_run_ref: target.target_run_ref!,
            });
            if (earlier) {
              params.set("before", String(earlier.before));
              params.set("stream_ref", earlier.streamRef);
            } else if (baseWin) {
              params.set("after", String(baseWin.nextOffset));
              params.set("stream_ref", baseWin.streamRef);
            }
            const page = validateExperimentLogPage(
              await readLogJson<ExperimentLogPage>(
                `${base}/${encodeURIComponent(activeFile.log_ref)}?${params}`,
                controller.signal,
              ),
              target.target_ref,
              target.target_run_ref,
              activeFile.log_ref,
            );
            if (disposed || selectedRef.current !== activeFile.log_ref) return;
            if (!followingRef.current && existing && !earlier) return;
            if (earlier && (page.stream_ref !== earlier.streamRef || page.next_offset !== earlier.before)) {
              throw new Error("experiment_log_reset_required");
            }
            const nextWin = mergeExperimentLogPage(baseWin, page);
            contentRef.current = nextWin;
            forceTailRef.current = false;
            earlierRef.current = null;
            setReadingEarlier(false);
            setFileWindow(nextWin);
            setConnection("connected");
            if (followingRef.current && page.has_more && page.next_offset > (baseWin?.nextOffset ?? page.offset)) {
              delay = 200;
            }
          }
        }
      } catch (caught) {
        if (disposed || controller.signal.aborted) return;
        const code = caught instanceof Error ? caught.message : "experiment_log_unavailable";
        if (code === "experiment_log_reset_required" || code === "experiment_log_not_found") {
          contentRef.current = null;
          earlierRef.current = null;
          forceTailRef.current = true;
          setReadingEarlier(false);
          setFileWindow(null);
          setNotice("运行日志文件已变化，正在重新定位最新写入。");
          delay = 500;
        } else {
          setError(code);
          setReadingEarlier(false);
          setConnection("error");
          delay = 4_000;
        }
      } finally {
        if (!disposed) timer = window.setTimeout(() => void poll(), delay);
      }
    };

    void poll();
    return () => {
      disposed = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [viewMode, paused, scope, refreshSeq, target.target_ref, target.target_run_ref]);

  // Poll real `/api/v1/bundle/targets/{ref}/raw-output` in "raw" mode
  React.useEffect(() => {
    if (viewMode !== "raw" || paused) return;
    let disposed = false;
    let timer: number | undefined;
    const controller = new AbortController();

    const loadRaw = async () => {
      try {
        const page = await fetchTargetRawOutput(target.target_ref, {
          after: rawNextOffsetRef.current,
          limit: LOG_PAGE_BYTES,
          signal: controller.signal,
        });
        if (disposed) return;
        setConnection("connected");
        setError(null);
        setRawState((prev) => {
          const appended = prev && prev.nextOffset === page.offset ? prev.text + page.text : page.text;
          const trimmed = appended.length > 256 * 1024 ? appended.slice(-256 * 1024) : appended;
          return {
            text: trimmed,
            offset: prev && prev.nextOffset === page.offset ? prev.offset : page.offset,
            nextOffset: page.next_offset,
            sourceBytes: page.source_bytes,
            hasMore: page.has_more,
          };
        });
        rawNextOffsetRef.current = page.next_offset;
        if (followingRef.current && (page.has_more || page.status === "live")) {
          timer = window.setTimeout(() => void loadRaw(), page.has_more ? 200 : POLL_MS);
        }
      } catch (caught) {
        if (disposed || controller.signal.aborted) return;
        setError(caught instanceof Error ? caught.message : "raw_output_unavailable");
        setConnection("error");
        timer = window.setTimeout(() => void loadRaw(), 4_000);
      }
    };

    void loadRaw();
    return () => {
      disposed = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [viewMode, paused, scope, refreshSeq, target.target_ref]);

  const rawText = viewMode === "files" ? fileWindow?.text ?? "" : rawState?.text ?? "";
  const displayText = React.useMemo(
    () => (rawControlChars ? rawText : formatExperimentLogText(rawText)),
    [rawText, rawControlChars],
  );

  React.useEffect(() => {
    if (!onPreviewLine) return;
    const lines = displayText.split(/\r?\n/).filter((l) => l.trim().length > 0);
    onPreviewLine(lines.at(-1)?.trim() ?? "");
  }, [displayText, onPreviewLine]);

  React.useEffect(() => {
    if (followTail && !paused && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [displayText, followTail, paused]);

  const activeFile = catalog?.logs.find((l) => l.log_ref === selectedLogRef) ?? null;
  const isRunning = (target.canonical_status ?? target.status).toLowerCase() === "running";

  return (
    <div className="flex flex-1 min-w-0 min-h-0 flex-col bg-[#0E1420]">
      {compactHeader || (viewMode === "files" && (catalog?.logs.length ?? 0) > 1) ? (
        <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[#1E293B] bg-[#131C2C] px-3 py-1.5 text-[12px]">
          <div className="flex items-center gap-2 min-w-0">
            {isRunning && !paused ? (
              <LivePulseBeacon color="#22C55E" active={!stillMotion} size="sm" />
            ) : null}
            <span className="font-mono text-[#E2E8F0] truncate">
              {target.target_key}
              {activeFile ? ` · ${activeFile.relative_path}` : ""}
            </span>
          </div>

          {viewMode === "files" && catalog && catalog.logs.length > 1 ? (
            <select
              aria-label="选择运行日志文件"
              value={selectedLogRef ?? ""}
              onChange={(e) => {
                selectedRef.current = e.target.value;
                setSelectedLogRef(e.target.value);
                contentRef.current = null;
                earlierRef.current = null;
                setFileWindow(null);
                setRefreshSeq((v) => v + 1);
              }}
              className="rounded-[6px] border border-[#334461] bg-[#0E1420] px-2 py-0.5 font-mono text-[12px] text-[#E6EDF7]"
            >
              {catalog.logs.map((file) => (
                <option key={file.log_ref} value={file.log_ref}>
                  {file.relative_path}
                </option>
              ))}
            </select>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <div
          role="status"
          className="shrink-0 flex items-center justify-between gap-2 border-b border-[#3D2528] bg-[#24161A] px-3 py-1.5 text-[12px] text-[#FCA5A5]"
        >
          <span>{friendlyLogError(error)}</span>
          <button
            type="button"
            onClick={() => setRefreshSeq((v) => v + 1)}
            className="inline-flex items-center gap-1 rounded-[6px] border border-[#5B353A] px-2 py-0.5 text-[12px] text-[#FEE2E2] hover:bg-[#3A2025] cursor-pointer"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            <span>重试</span>
          </button>
        </div>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="shrink-0 flex items-center justify-between gap-2 border-b border-[#243045] bg-[#162236] px-3 py-1.5 text-[12px] text-[#CBD5E1]"
        >
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label="关闭日志提示"
            className="text-[#CBD5E1] hover:text-white cursor-pointer"
          >
            ×
          </button>
        </div>
      ) : null}

      {displayText ? (
        <pre
          ref={scrollRef}
          role="log"
          tabIndex={0}
          aria-live="off"
          aria-label={`${target.target_key} 程序运行日志内容`}
          onScroll={(e) => {
            const node = e.currentTarget;
            if (followTail && node.scrollHeight - node.clientHeight - node.scrollTop > 32) {
              onFollowChange(false);
            }
          }}
          className={cn(
            "mr-log-shell-scroll m-0 flex-1 min-h-0 overflow-y-auto px-3.5 py-2.5 font-mono text-[12px] leading-[1.62] text-[#E6EDF7]",
            wrapLines ? "whitespace-pre-wrap break-words" : "whitespace-pre overflow-x-auto",
          )}
        >
          {displayText}
        </pre>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center p-4 text-center text-[12px] text-[#CBD5E1] space-y-1">
          <strong className="font-semibold text-[#F1F5FB]">
            {connection === "connecting"
              ? "正在查找运行日志文件…"
              : viewMode === "files" && catalog?.status === "empty"
                ? "工作目录中尚未发现运行日志文件"
                : "暂无可显示的程序输出"}
          </strong>
          <p className="m-0 text-[#A8B8CF]">
            {viewMode === "files"
              ? "每 2 秒自动扫描工作目录中的运行日志；也可切换至「任务原始输出」查看完整标准输出流。"
              : "等待任务产生标准输出或命令记录。"}
          </p>
        </div>
      )}

      {/* Pane Footer */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-[#1E293B] bg-[#111927] px-3.5 py-1.5 text-[12px] text-[#A8B8CF]">
        <div className="flex flex-wrap items-center gap-2.5">
          {viewMode === "files" ? (
            <button
              type="button"
              disabled={
                paused ||
                !fileWindow ||
                fileWindow.startOffset === 0 ||
                !fileWindow.startOffsetExact ||
                readingEarlier
              }
              onClick={() => {
                if (!fileWindow || fileWindow.startOffset <= 0) return;
                onFollowChange(false);
                earlierRef.current = {
                  before: fileWindow.startOffset,
                  streamRef: fileWindow.streamRef,
                };
                setReadingEarlier(true);
                setRefreshSeq((v) => v + 1);
              }}
              className={cn(
                "inline-flex items-center gap-1 rounded-[7px] border px-2 py-0.5 text-[12px] transition-colors",
                !fileWindow || fileWindow.startOffset === 0 || readingEarlier
                  ? "border-[#223047] text-[#94A3B8] opacity-70 cursor-default"
                  : "border-[#334461] bg-[#1A2538] text-[#E6EDF7] hover:bg-[#24334C] cursor-pointer",
              )}
            >
              <ArrowUp className="h-3 w-3" aria-hidden="true" />
              <span>
                {readingEarlier
                  ? "正在读取…"
                  : fileWindow && fileWindow.startOffset === 0
                    ? "已读取至日志开头"
                    : "读取更早日志"}
              </span>
            </button>
          ) : (
            <span className="text-[#CBD5E1]">任务原始输出（stdout / stderr）</span>
          )}

          <span className="font-mono text-[#CBD5E1] mr-tabular">
            {viewMode === "files" && fileWindow
              ? `${formatByteSize(fileWindow.startOffset)} – ${formatByteSize(fileWindow.nextOffset)}`
              : viewMode === "raw" && rawState
                ? `${formatByteSize(rawState.offset)} – ${formatByteSize(rawState.nextOffset)}`
                : "每次最多读取 64 KB"}
            {isRunning && !paused && followTail ? " · 实时追尾" : " · 已定格"}
          </span>
        </div>

        <span className="text-[#A8B8CF] truncate">
          自动扫描工作目录中的运行日志文件 · 原样展示程序写入
        </span>
      </div>
    </div>
  );
}

/**
 * Bottom collapsible dark terminal dock wired to real `/api/v1/bundle/targets/{ref}/experiment-logs`
 * and `/api/v1/bundle/targets/{ref}/raw-output` fallback for universal research logs.
 */
export function ProgramLogShell({
  targets,
  preferredTargetRef,
  paused,
  stillMotion,
  defaultExpanded = false,
  expandRequestSeq = 0,
}: ProgramLogShellProps) {
  const runnableTargets = React.useMemo(
    () => targets.filter((t) => Boolean(t.target_run_ref)),
    [targets],
  );

  const [expanded, setExpanded] = React.useState(defaultExpanded);
  const [maximized, setMaximized] = React.useState(false);
  const [panelHeight, setPanelHeight] = React.useState(268);
  const [selectedTargetRef, setSelectedTargetRef] = React.useState<string>(
    preferredTargetRef ?? runnableTargets[0]?.target_ref ?? "",
  );
  const [sideBySide, setSideBySide] = React.useState(false);
  const [viewMode, setViewMode] = React.useState<LogViewMode>("files");
  const [wrapLines, setWrapLines] = React.useState(true);
  const [rawControlChars, setRawControlChars] = React.useState(false);
  const [followTail, setFollowTail] = React.useState(true);
  const [latestPreview, setLatestPreview] = React.useState("");

  const draggingRef = React.useRef<{ startY: number; startH: number } | null>(null);

  React.useEffect(() => {
    if (preferredTargetRef && runnableTargets.some((t) => t.target_ref === preferredTargetRef)) {
      setSelectedTargetRef(preferredTargetRef);
    } else if (
      !runnableTargets.some((t) => t.target_ref === selectedTargetRef) &&
      runnableTargets[0]
    ) {
      setSelectedTargetRef(runnableTargets[0].target_ref);
    }
  }, [preferredTargetRef, runnableTargets, selectedTargetRef]);

  React.useEffect(() => {
    if (expandRequestSeq > 0 && runnableTargets.length > 0) {
      setExpanded(true);
    }
  }, [expandRequestSeq, runnableTargets.length]);

  const handleResizeStart = (event: React.MouseEvent) => {
    event.preventDefault();
    draggingRef.current = { startY: event.clientY, startH: panelHeight };
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current) return;
      const delta = draggingRef.current.startY - e.clientY;
      setMaximized(false);
      setPanelHeight(Math.max(180, Math.min(520, draggingRef.current.startH + delta)));
    };
    const onUp = () => {
      draggingRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const activeTarget =
    runnableTargets.find((t) => t.target_ref === selectedTargetRef) ?? runnableTargets[0] ?? null;
  const secondaryTarget =
    runnableTargets.find((t) => t.target_ref !== activeTarget?.target_ref) ?? null;

  const runningCount = runnableTargets.filter(
    (t) => (t.canonical_status ?? t.status).toLowerCase() === "running",
  ).length;
  const statusText =
    runnableTargets.length === 0
      ? "当前轮次尚无已启动的工作项日志"
      : runningCount > 0
        ? `${runningCount} 项工作运行中 · 共 ${runnableTargets.length} 项日志可查看`
        : `共 ${runnableTargets.length} 项工作日志可回看`;

  if (!expanded) {
    return (
      <section
        aria-label="底部程序运行日志停靠条"
        data-testid="program-log-shell"
        data-log-expanded="false"
        className="shrink-0 mt-2"
      >
        <div className="flex items-center justify-between gap-3 rounded-[12px] border border-[#243045] bg-[#111927] px-3.5 h-[38px] text-[#E6EDF7] shadow-[0_6px_18px_rgba(14,20,32,0.18)] min-w-0">
          <div className="flex items-center gap-2.5 min-w-0 flex-1">
            <span className="inline-flex items-center gap-2 shrink-0 text-[12px] font-semibold text-[#F1F5FB]">
              {runningCount > 0 && !paused ? (
                <LivePulseBeacon color="#22C55E" active={!stillMotion} size="sm" />
              ) : (
                <Terminal className="h-3.5 w-3.5 text-[#A8B8CF]" aria-hidden="true" />
              )}
              <span>程序运行日志</span>
            </span>

            <span aria-hidden="true" className="h-3.5 w-px bg-[#2A3852] shrink-0" />

            <span className="text-[12px] text-[#CBD5E1] truncate">{statusText}</span>

            {latestPreview ? (
              <code className="hidden lg:inline-block font-mono text-[12px] text-[#A8B8CF] truncate max-w-[360px]">
                {latestPreview}
              </code>
            ) : null}
          </div>

          <button
            type="button"
            onClick={() => setExpanded(true)}
            disabled={runnableTargets.length === 0}
            data-testid="log-shell-expand-btn"
            className={cn(
              "inline-flex items-center gap-1.5 rounded-[8px] border border-[#334461] bg-[#1A2538] px-2.5 py-1 text-[12px] font-medium text-[#E6EDF7] transition-colors shrink-0",
              runnableTargets.length === 0
                ? "opacity-50 cursor-not-allowed"
                : "hover:bg-[#24334C] hover:border-[#496088] cursor-pointer",
            )}
          >
            <span>展开终端</span>
            <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </section>
    );
  }

  return (
    <section
      aria-label="后台程序运行日志黑窗口"
      data-testid="program-log-shell"
      data-log-expanded="true"
      data-log-side-by-side={sideBySide ? "true" : "false"}
      data-log-mode={viewMode}
      style={{ height: maximized ? "52vh" : `${panelHeight}px` }}
      className="shrink-0 mt-2 flex flex-col overflow-hidden rounded-[14px] border border-[#243045] bg-[#0E1420] text-[#E6EDF7] shadow-[0_14px_40px_rgba(10,16,28,0.28)]"
    >
      {/* Top Resize Handle */}
      <div
        role="separator"
        aria-orientation="horizontal"
        aria-label="拖动调节程序运行日志高度"
        onMouseDown={handleResizeStart}
        className="h-1.5 shrink-0 cursor-row-resize bg-[#162033] hover:bg-[#3B82F6]/60 transition-colors flex items-center justify-center"
      >
        <span className="h-0.5 w-10 rounded-full bg-[#475569]" />
      </div>

      {/* Toolbar */}
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[#1E293B] bg-[#131C2C] px-3 py-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-[#F8FAFC] shrink-0">
            <Terminal className="h-3.5 w-3.5 text-[#5BE3A8]" aria-hidden="true" />
            <span>后台程序运行日志</span>
          </span>

          <div role="tablist" aria-label="工作项运行日志切换" className="flex flex-wrap items-center gap-1">
            {runnableTargets.map((t) => {
              const selected = t.target_ref === activeTarget?.target_ref;
              const running = (t.canonical_status ?? t.status).toLowerCase() === "running";
              return (
                <button
                  key={t.target_ref}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setSelectedTargetRef(t.target_ref)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[8px] border px-2.5 py-1 font-mono text-[12px] transition-colors cursor-pointer",
                    selected
                      ? "border-[#4A6491] bg-[#1E2D45] text-[#FFFFFF] font-semibold"
                      : "border-transparent bg-transparent text-[#CBD5E1] hover:bg-[#192438] hover:text-white",
                  )}
                >
                  {running && !paused ? (
                    <LivePulseBeacon color="#22C55E" active={!stillMotion} size="sm" />
                  ) : null}
                  <span>{t.target_key}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right Controls */}
        <div className="flex flex-wrap items-center gap-1.5 shrink-0 text-[12px]">
          <div
            role="radiogroup"
            aria-label="日志查看模式"
            className="inline-flex rounded-[8px] border border-[#2A3852] bg-[#0E1420] p-0.5"
          >
            <button
              type="button"
              role="radio"
              aria-checked={viewMode === "files"}
              onClick={() => setViewMode("files")}
              data-testid="log-mode-files"
              className={cn(
                "rounded-[6px] px-2 py-0.5 text-[12px] transition-colors cursor-pointer",
                viewMode === "files"
                  ? "bg-[#243450] text-white font-medium"
                  : "text-[#CBD5E1] hover:text-white",
              )}
            >
              工作目录日志文件
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={viewMode === "raw"}
              onClick={() => setViewMode("raw")}
              data-testid="log-mode-raw"
              className={cn(
                "rounded-[6px] px-2 py-0.5 text-[12px] transition-colors cursor-pointer",
                viewMode === "raw"
                  ? "bg-[#243450] text-white font-medium"
                  : "text-[#CBD5E1] hover:text-white",
              )}
            >
              任务原始输出
            </button>
          </div>

          {runnableTargets.length >= 2 ? (
            <button
              type="button"
              onClick={() => setSideBySide((v) => !v)}
              aria-pressed={sideBySide}
              data-testid="log-side-by-side-btn"
              className={cn(
                "inline-flex items-center gap-1 rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
                sideBySide
                  ? "border-[#5349D6] bg-[#2D2A6E] text-white font-medium"
                  : "border-[#2A3852] bg-[#162033] text-[#CBD5E1] hover:bg-[#1E2C44]",
              )}
            >
              <Columns2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>并排对比</span>
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setWrapLines((v) => !v)}
            aria-pressed={wrapLines}
            className={cn(
              "inline-flex items-center gap-1 rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              wrapLines
                ? "border-[#3B5075] bg-[#1E2D45] text-white"
                : "border-[#2A3852] bg-[#162033] text-[#CBD5E1] hover:text-white",
            )}
          >
            <WrapText className="h-3.5 w-3.5" aria-hidden="true" />
            <span>换行</span>
          </button>

          <button
            type="button"
            onClick={() => setRawControlChars((v) => !v)}
            aria-pressed={rawControlChars}
            className={cn(
              "rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              rawControlChars
                ? "border-[#3B5075] bg-[#1E2D45] text-white"
                : "border-[#2A3852] bg-[#162033] text-[#CBD5E1] hover:text-white",
            )}
          >
            控制字符原样
          </button>

          <button
            type="button"
            onClick={() => setFollowTail((v) => !v)}
            aria-pressed={followTail}
            className={cn(
              "rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              followTail
                ? "border-[#226B53] bg-[#12332A] text-[#6EE7B7]"
                : "border-[#2A3852] bg-[#162033] text-[#CBD5E1] hover:text-white",
            )}
          >
            跟随最新
          </button>

          <button
            type="button"
            onClick={() => setMaximized((v) => !v)}
            aria-label={maximized ? "还原日志高度" : "展开更大日志视野"}
            className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] border border-[#2A3852] bg-[#162033] text-[#CBD5E1] hover:bg-[#1E2C44] cursor-pointer"
          >
            {maximized ? (
              <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>

          <button
            type="button"
            onClick={() => setExpanded(false)}
            data-testid="log-shell-collapse-btn"
            className="inline-flex items-center gap-1 rounded-[8px] border border-[#334461] bg-[#1A2538] px-2.5 py-1 text-[12px] font-medium text-[#E6EDF7] hover:bg-[#24334C] cursor-pointer"
          >
            <span>收起</span>
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      {/* Body */}
      {activeTarget ? (
        <div className="flex flex-1 min-h-0 divide-x divide-[#243045] overflow-hidden">
          <SingleTargetLogPane
            key={`${activeTarget.target_ref}:${activeTarget.target_run_ref}`}
            target={activeTarget}
            viewMode={viewMode}
            wrapLines={wrapLines}
            rawControlChars={rawControlChars}
            followTail={followTail}
            onFollowChange={setFollowTail}
            paused={paused}
            stillMotion={stillMotion}
            compactHeader={sideBySide}
            onPreviewLine={setLatestPreview}
          />
          {sideBySide && secondaryTarget ? (
            <SingleTargetLogPane
              key={`${secondaryTarget.target_ref}:${secondaryTarget.target_run_ref}`}
              target={secondaryTarget}
              viewMode={viewMode}
              wrapLines={wrapLines}
              rawControlChars={rawControlChars}
              followTail={followTail}
              onFollowChange={setFollowTail}
              paused={paused}
              stillMotion={stillMotion}
              compactHeader
            />
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
