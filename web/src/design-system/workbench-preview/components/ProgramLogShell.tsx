import * as React from "react";
import {
  ArrowUp,
  ChevronDown,
  ChevronUp,
  Columns2,
  Maximize2,
  Minimize2,
  Terminal,
  WrapText,
} from "lucide-react";
import { LivePulseBeacon, formatByteSize } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type {
  LogTokenSegment,
  ProgramLogLine,
  ProgramLogTargetStream,
} from "../scenarios";

export type ProgramLogShellProps = {
  logs: readonly ProgramLogTargetStream[];
  statusText: string;
  isLiveRunning: boolean;
  isPaused: boolean;
  stillMotion: boolean;
  scenarioKey: string;
};

type LogViewMode = "files" | "raw";

const TONE_CLASS: Record<NonNullable<LogTokenSegment["tone"]>, string> = {
  plain: "text-[#E6EDF7]",
  dim: "text-[#8FA0BA]",
  info: "text-[#67D4F5] font-medium",
  ok: "text-[#5BE3A8] font-medium",
  metric: "text-[#A5C8FF] font-medium",
  warn: "text-[#F8C15C] font-medium",
  bar: "text-[#4AD79A]",
};

function renderLogLine(line: ProgramLogLine, showRawControl: boolean) {
  return (
    <div key={line.id} className="leading-[1.62] mr-tabular">
      {line.segments.map((seg, idx) => {
        if (showRawControl) {
          return (
            <span key={idx} className="text-[#DCE6F5]">
              {seg.rawAnsiPrefix ? (
                <span className="text-[#9AA8BE]">{seg.rawAnsiPrefix}</span>
              ) : null}
              {seg.text}
              {seg.rawAnsiSuffix ? (
                <span className="text-[#9AA8BE]">{seg.rawAnsiSuffix}</span>
              ) : null}
            </span>
          );
        }
        return (
          <span key={idx} className={TONE_CLASS[seg.tone ?? "plain"]}>
            {seg.text}
          </span>
        );
      })}
    </div>
  );
}

export function ProgramLogShell({
  logs,
  statusText,
  isLiveRunning,
  isPaused,
  stillMotion,
  scenarioKey,
}: ProgramLogShellProps) {
  const [expanded, setExpanded] = React.useState(false);
  const [maximized, setMaximized] = React.useState(false);
  const [panelHeight, setPanelHeight] = React.useState(268);
  const [selectedTargetRef, setSelectedTargetRef] = React.useState<string>(
    logs[0]?.targetRef ?? "",
  );
  const [sideBySide, setSideBySide] = React.useState(false);
  const [viewMode, setViewMode] = React.useState<LogViewMode>("files");
  const [wrapLines, setWrapLines] = React.useState(true);
  const [rawControlChars, setRawControlChars] = React.useState(false);
  const [followTail, setFollowTail] = React.useState(true);
  const [loadedEarlierMap, setLoadedEarlierMap] = React.useState<
    Record<string, boolean>
  >({});
  const [progressiveTick, setProgressiveTick] = React.useState(0);

  const primaryScrollRef = React.useRef<HTMLDivElement | null>(null);
  const secondaryScrollRef = React.useRef<HTMLDivElement | null>(null);
  const draggingRef = React.useRef<{ startY: number; startH: number } | null>(null);

  // Reset to collapsed default on scenario switch so preview always showcases default-collapsed ergonomics
  React.useEffect(() => {
    setExpanded(false);
    setMaximized(false);
    setSideBySide(false);
    setViewMode("files");
    setSelectedTargetRef(logs[0]?.targetRef ?? "");
    setLoadedEarlierMap({});
    setProgressiveTick(0);
  }, [scenarioKey]);

  const effectiveLive = isLiveRunning && !isPaused && !stillMotion && logs.length > 0;

  React.useEffect(() => {
    if (!effectiveLive) return;
    const maxExtra = Math.max(
      0,
      ...logs.map((l) => l.progressiveFileLines?.length ?? 0),
    );
    if (maxExtra === 0) return;
    const timer = window.setInterval(() => {
      setProgressiveTick((prev) => (prev >= maxExtra ? prev : prev + 1));
    }, 2600);
    return () => window.clearInterval(timer);
  }, [effectiveLive, logs]);

  React.useEffect(() => {
    if (!expanded || !followTail) return;
    if (primaryScrollRef.current) {
      primaryScrollRef.current.scrollTop = primaryScrollRef.current.scrollHeight;
    }
    if (secondaryScrollRef.current) {
      secondaryScrollRef.current.scrollTop = secondaryScrollRef.current.scrollHeight;
    }
  }, [expanded, followTail, progressiveTick, selectedTargetRef, viewMode, sideBySide]);

  const handleResizeStart = (event: React.MouseEvent) => {
    event.preventDefault();
    draggingRef.current = { startY: event.clientY, startH: panelHeight };
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current) return;
      const delta = draggingRef.current.startY - e.clientY;
      const next = Math.max(180, Math.min(500, draggingRef.current.startH + delta));
      setMaximized(false);
      setPanelHeight(next);
    };
    const onUp = () => {
      draggingRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const activeLog =
    logs.find((item) => item.targetRef === selectedTargetRef) ?? logs[0] ?? null;
  const secondaryLog =
    logs.find((item) => item.targetRef !== activeLog?.targetRef) ?? null;

  const getLinesForTarget = (stream: ProgramLogTargetStream): ProgramLogLine[] => {
    if (viewMode === "raw") {
      return stream.rawOutputLines;
    }
    const earlier = loadedEarlierMap[stream.targetRef] ? stream.earlierLines : [];
    const extras = (stream.progressiveFileLines ?? []).slice(0, progressiveTick);
    return [...earlier, ...stream.fileLines, ...extras];
  };

  const getLatestPreviewText = (): string => {
    if (!activeLog) return "";
    const lines = getLinesForTarget(activeLog);
    const last = lines[lines.length - 1];
    if (!last) return "";
    return last.segments.map((s) => s.text).join("").trim();
  };

  const hasAnyLiveTarget = isLiveRunning && !isPaused && logs.some((l) => l.status === "running");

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
              {hasAnyLiveTarget ? (
                <LivePulseBeacon
                  color="#22C55E"
                  active={!stillMotion}
                  size="sm"
                />
              ) : (
                <Terminal className="h-3.5 w-3.5 text-[#94A3B8]" aria-hidden="true" />
              )}
              <span>程序运行日志</span>
            </span>

            <span aria-hidden="true" className="h-3.5 w-px bg-[#2A3852] shrink-0" />

            <span className="text-[12px] text-[#CBD5E1] truncate">
              {statusText}
            </span>

            {logs.length > 0 ? (
              <code className="hidden lg:inline-block font-mono text-[12px] text-[#8FA8C8] truncate max-w-[380px] mr-tabular">
                {getLatestPreviewText()}
              </code>
            ) : null}
          </div>

          <button
            type="button"
            onClick={() => setExpanded(true)}
            disabled={logs.length === 0}
            data-testid="log-shell-expand-btn"
            className={cn(
              "inline-flex items-center gap-1.5 rounded-[8px] border border-[#334461] bg-[#1A2538] px-2.5 py-1 text-[12px] font-medium text-[#E6EDF7] transition-colors shrink-0",
              logs.length === 0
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

  const renderTerminalPane = (
    stream: ProgramLogTargetStream,
    scrollRef: React.RefObject<HTMLDivElement | null>,
    compactHeader: boolean,
  ) => {
    const lines = getLinesForTarget(stream);
    const loadedEarlier = Boolean(loadedEarlierMap[stream.targetRef]);
    const extraByteEstimate =
      viewMode === "files" ? progressiveTick * 128 : 0;
    const effectiveStart = loadedEarlier ? 0 : stream.byteStart;
    const effectiveEnd = stream.byteEnd + extraByteEstimate;

    return (
      <div className="flex flex-1 min-w-0 min-h-0 flex-col bg-[#0E1420]">
        {compactHeader ? (
          <div className="shrink-0 flex items-center justify-between gap-2 border-b border-[#1E293B] bg-[#131C2C] px-3 py-1.5 text-[12px]">
            <span className="inline-flex items-center gap-1.5 font-mono text-[#E2E8F0] truncate">
              {stream.status === "running" && !isPaused ? (
                <LivePulseBeacon color="#22C55E" active={!stillMotion} size="sm" />
              ) : null}
              <span>
                {stream.targetLabel} · {stream.fileName}
              </span>
            </span>
            <span className="font-mono text-[12px] text-[#94A3B8] mr-tabular shrink-0">
              {formatByteSize(effectiveEnd)}
            </span>
          </div>
        ) : null}

        <div
          ref={scrollRef}
          className={cn(
            "mr-log-shell-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-2.5 font-mono text-[12px]",
            wrapLines ? "whitespace-pre-wrap break-words" : "whitespace-pre overflow-x-auto",
          )}
        >
          {lines.map((line) => renderLogLine(line, rawControlChars))}
        </div>

        {/* Pane Footer: Read earlier + byte range */}
        <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-[#1E293B] bg-[#111927] px-3.5 py-1.5 text-[12px] text-[#94A3B8]">
          <div className="flex items-center gap-2.5">
            {viewMode === "files" ? (
              <button
                type="button"
                disabled={loadedEarlier || stream.earlierLines.length === 0}
                onClick={() =>
                  setLoadedEarlierMap((prev) => ({
                    ...prev,
                    [stream.targetRef]: true,
                  }))
                }
                className={cn(
                  "inline-flex items-center gap-1 rounded-[7px] border px-2 py-0.5 text-[12px] transition-colors",
                  loadedEarlier || stream.earlierLines.length === 0
                    ? "border-[#223047] text-[#7D8EA8] cursor-default"
                    : "border-[#334461] bg-[#1A2538] text-[#E2E8F0] hover:bg-[#24334C] cursor-pointer",
                )}
              >
                <ArrowUp className="h-3 w-3" aria-hidden="true" />
                <span>{loadedEarlier ? "已读取至日志开头" : "读取更早日志"}</span>
              </button>
            ) : (
              <span className="text-[#94A3B8]">任务原始输出（stdout / stderr）</span>
            )}

            <span className="font-mono text-[12px] text-[#CBD5E1] mr-tabular">
              {formatByteSize(effectiveStart)} – {formatByteSize(effectiveEnd)}
              {stream.status === "running" && !isPaused ? " · 实时追尾" : " · 已定格"}
            </span>
          </div>

          <span className="text-[12px] text-[#94A3B8] truncate">
            自动扫描 train/eval 命名日志文件 · 原样展示程序写入
          </span>
        </div>
      </div>
    );
  };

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
      {/* Top Drag Resize Handle */}
      <div
        role="separator"
        aria-orientation="horizontal"
        aria-label="拖动调节程序运行日志高度"
        onMouseDown={handleResizeStart}
        className="h-1.5 shrink-0 cursor-row-resize bg-[#162033] hover:bg-[#3B82F6]/60 transition-colors flex items-center justify-center"
      >
        <span className="h-0.5 w-10 rounded-full bg-[#475569]" />
      </div>

      {/* Terminal Header Toolbar */}
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[#1E293B] bg-[#131C2C] px-3 py-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-[#F8FAFC] shrink-0">
            <Terminal className="h-3.5 w-3.5 text-[#5BE3A8]" aria-hidden="true" />
            <span>后台程序运行日志</span>
          </span>

          {/* Target Tabs */}
          <div
            role="tablist"
            aria-label="并行任务日志文件切换"
            className="flex flex-wrap items-center gap-1"
          >
            {logs.map((stream) => {
              const selected = stream.targetRef === activeLog?.targetRef;
              return (
                <button
                  key={stream.targetRef}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setSelectedTargetRef(stream.targetRef)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[8px] border px-2.5 py-1 font-mono text-[12px] transition-colors cursor-pointer",
                    selected
                      ? "border-[#4A6491] bg-[#1E2D45] text-[#FFFFFF] font-semibold"
                      : "border-transparent bg-transparent text-[#A8B8CF] hover:bg-[#192438] hover:text-[#E2E8F0]",
                  )}
                >
                  {stream.status === "running" && !isPaused ? (
                    <LivePulseBeacon
                      color="#22C55E"
                      active={!stillMotion}
                      size="sm"
                    />
                  ) : null}
                  <span>
                    {stream.targetLabel} · {stream.fileName}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right Controls */}
        <div className="flex flex-wrap items-center gap-1.5 shrink-0 text-[12px]">
          {/* Mode Switch */}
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
                  : "text-[#94A3B8] hover:text-[#E2E8F0]",
              )}
            >
              日志文件追尾 (train/eval)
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
                  : "text-[#94A3B8] hover:text-[#E2E8F0]",
              )}
            >
              任务原始输出 (raw-output)
            </button>
          </div>

          {logs.length >= 2 ? (
            <button
              type="button"
              onClick={() => setSideBySide((prev) => !prev)}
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
            onClick={() => setWrapLines((prev) => !prev)}
            aria-pressed={wrapLines}
            className={cn(
              "inline-flex items-center gap-1 rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              wrapLines
                ? "border-[#3B5075] bg-[#1E2D45] text-white"
                : "border-[#2A3852] bg-[#162033] text-[#94A3B8] hover:text-[#E2E8F0]",
            )}
          >
            <WrapText className="h-3.5 w-3.5" aria-hidden="true" />
            <span>换行</span>
          </button>

          <button
            type="button"
            onClick={() => setRawControlChars((prev) => !prev)}
            aria-pressed={rawControlChars}
            className={cn(
              "rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              rawControlChars
                ? "border-[#3B5075] bg-[#1E2D45] text-white"
                : "border-[#2A3852] bg-[#162033] text-[#94A3B8] hover:text-[#E2E8F0]",
            )}
          >
            控制字符原样
          </button>

          <button
            type="button"
            onClick={() => setFollowTail((prev) => !prev)}
            aria-pressed={followTail}
            className={cn(
              "rounded-[8px] border px-2 py-1 text-[12px] transition-colors cursor-pointer",
              followTail
                ? "border-[#226B53] bg-[#12332A] text-[#6EE7B7]"
                : "border-[#2A3852] bg-[#162033] text-[#94A3B8] hover:text-[#E2E8F0]",
            )}
          >
            跟随最新
          </button>

          <button
            type="button"
            onClick={() => setMaximized((prev) => !prev)}
            aria-label={maximized ? "还原日志高度" : "展开更大日志视野"}
            title={maximized ? "还原日志高度" : "展开更大日志视野"}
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

      {/* Terminal Body: Single or Side-by-Side Split */}
      {activeLog ? (
        <div className="flex flex-1 min-h-0 divide-x divide-[#243045] overflow-hidden">
          {renderTerminalPane(activeLog, primaryScrollRef, sideBySide)}
          {sideBySide && secondaryLog
            ? renderTerminalPane(secondaryLog, secondaryScrollRef, true)
            : null}
        </div>
      ) : null}
    </section>
  );
}
