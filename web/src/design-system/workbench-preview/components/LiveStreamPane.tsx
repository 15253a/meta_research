import * as React from "react";
import {
  Activity,
  ArrowDown,
  ChevronDown,
  ChevronRight,
  Clock,
  Cpu,
  EyeOff,
  Radio,
  RotateCcw,
  Wrench,
} from "lucide-react";
import {
  Badge,
  Button,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/design-system/ui";
import {
  formatByteSize,
  formatElapsedDuration,
  LivePulseBeacon,
  STAGE_META,
  type StageKey,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type { PreviewRootSession, StreamEventItem } from "../scenarios";

export type LiveStreamPaneProps = {
  sessions: readonly PreviewRootSession[];
  selectedSessionRef: string;
  defaultSessionRef: string;
  isLiveRunning: boolean;
  isPaused: boolean;
  stillMotion: boolean;
  onSelectSession: (sessionRef: string, stage: StageKey) => void;
  onReturnToCurrent: () => void;
  onHidePane: () => void;
};

function InlineToolCallRow({ ev }: { ev: StreamEventItem }) {
  const [expanded, setExpanded] = React.useState(false);

  return (
    <div
      data-stream-event-kind="tool"
      className="my-2 border-l-2 border-l-[#5A97F5] pl-3 py-0.5 text-[12px] leading-[1.55] min-w-0"
    >
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="flex w-full items-center gap-2 rounded-[6px] py-0.5 text-left hover:bg-mr-surface-subtle transition-colors cursor-pointer min-w-0"
      >
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
        )}
        <Wrench className="h-3.5 w-3.5 text-mr-stage-plan shrink-0" aria-hidden="true" />
        <code className="font-mono font-medium text-mr-ink shrink-0">
          {ev.toolName ?? "tool_call"}
        </code>
        {ev.toolDuration ? (
          <span className="font-mono text-mr-ink-muted mr-tabular shrink-0">
            {ev.toolDuration}
          </span>
        ) : null}
        <span className="text-mr-ink-secondary truncate flex-1">
          — {ev.title}
        </span>
        <time className="font-mono text-mr-ink-muted mr-tabular shrink-0">
          {ev.timestamp}
        </time>
      </button>

      {expanded ? (
        <div className="mt-1 pl-5 space-y-1.5 text-mr-ink-secondary">
          <p className="m-0 leading-[1.6]">{ev.body}</p>
          {ev.metricsSnippet && ev.metricsSnippet.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2 font-mono mr-tabular">
              {ev.metricsSnippet.map((m) => (
                <span
                  key={m.key}
                  className="inline-flex items-baseline gap-1 rounded-[6px] bg-mr-surface-subtle px-2 py-0.5 text-mr-ink"
                >
                  <span className="text-mr-ink-muted">{m.key}</span>
                  <code className="font-semibold">{m.value_text}</code>
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : ev.metricsSnippet && ev.metricsSnippet.length > 0 ? (
        <div className="mt-1 pl-5 flex flex-wrap items-center gap-2 font-mono text-[12px] mr-tabular">
          {ev.metricsSnippet.map((m) => (
            <span
              key={m.key}
              className="inline-flex items-baseline gap-1 text-mr-ink-secondary"
            >
              <span className="text-mr-ink-muted">{m.key}=</span>
              <code className="font-semibold text-mr-ink">{m.value_text}</code>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Continuous streaming white-paper view for Agent live thinking & process output.
 * Eliminates boxed per-message cards: narrative flows cleanly at 14px/1.68 while tool calls
 * appear as compact collapsible 2px-cobalt inline rows woven seamlessly into the prose.
 */
export function LiveStreamPane({
  sessions,
  selectedSessionRef,
  defaultSessionRef,
  isLiveRunning,
  isPaused,
  stillMotion,
  onSelectSession,
  onReturnToCurrent,
  onHidePane,
}: LiveStreamPaneProps) {
  const activeSession =
    sessions.find((s) => s.sessionRef === selectedSessionRef) ??
    sessions[0] ??
    null;

  const workingSessions = React.useMemo(
    () => sessions.filter((s) => s.status === "executing"),
    [sessions],
  );

  const [progressiveCounts, setProgressiveCounts] = React.useState<
    Record<string, number>
  >({});
  const [secondsSinceUpdate, setSecondsSinceUpdate] = React.useState(2);
  const [autoFollow, setAutoFollow] = React.useState(true);
  const autoFollowRef = React.useRef(true);
  const scrollContainerRef = React.useRef<HTMLDivElement | null>(null);

  React.useEffect(() => {
    setProgressiveCounts({});
    setSecondsSinceUpdate(activeSession?.lastUpdatedSecondsAgo ?? 2);
    setAutoFollow(true);
    autoFollowRef.current = true;
  }, [defaultSessionRef]);

  React.useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (autoFollowRef.current) {
        el.scrollTop = el.scrollHeight;
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const effectiveLive =
    isLiveRunning &&
    !isPaused &&
    !stillMotion &&
    activeSession?.status === "executing";

  React.useEffect(() => {
    if (!effectiveLive || !activeSession) return;
    const queueLen = activeSession.progressiveQueue?.length ?? 0;
    const interval = window.setInterval(() => {
      setSecondsSinceUpdate((prev) => (prev >= 6 ? 1 : prev + 1));
      if (queueLen > 0) {
        setProgressiveCounts((prev) => {
          const current = prev[activeSession.sessionRef] ?? 0;
          if (current >= queueLen) return prev;
          return { ...prev, [activeSession.sessionRef]: current + 1 };
        });
      }
    }, 3400);
    return () => window.clearInterval(interval);
  }, [effectiveLive, activeSession]);

  const visibleEvents = React.useMemo(() => {
    if (!activeSession) return [];
    const extraCount = progressiveCounts[activeSession.sessionRef] ?? 0;
    const extras = (activeSession.progressiveQueue ?? []).slice(0, extraCount);
    return [...activeSession.events, ...extras];
  }, [activeSession, progressiveCounts]);

  React.useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || !autoFollow) return;
    el.scrollTop = el.scrollHeight;
  }, [visibleEvents.length, activeSession?.sessionRef, autoFollow]);

  const handleScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const next = distanceFromBottom < 36;
    autoFollowRef.current = next;
    setAutoFollow(next);
  };

  const scrollToLatest = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: stillMotion ? "auto" : "smooth",
    });
    autoFollowRef.current = true;
    setAutoFollow(true);
  };

  const isViewingCurrent = activeSession?.sessionRef === defaultSessionRef;
  const stageMeta = activeSession ? STAGE_META[activeSession.stage] : null;
  const extraBytes =
    (activeSession ? (progressiveCounts[activeSession.sessionRef] ?? 0) : 0) *
    640;

  return (
    <section
      aria-label="Agent 实时过程流"
      data-testid="pane-livestream"
      className="relative flex h-full min-h-0 flex-col rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Compact Control Header */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <Radio
              className={cn(
                "h-4 w-4 shrink-0",
                effectiveLive ? "text-mr-running-fg" : "text-mr-ink-muted",
              )}
              aria-hidden="true"
            />
            <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
              Agent 实时过程
            </h2>
            <Badge
              tone={
                effectiveLive ? "running" : isPaused ? "caution" : "neutral"
              }
              dot
              pulse={effectiveLive}
              className="shrink-0"
            >
              {effectiveLive
                ? "实时连接"
                : isPaused
                  ? "已暂停"
                  : isViewingCurrent
                    ? "已同步"
                    : "历史回看"}
            </Badge>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {!isViewingCurrent ? (
              <Button
                variant="outline"
                size="sm"
                onClick={onReturnToCurrent}
                className="h-7 px-2"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回当前执行</span>
              </Button>
            ) : null}
            <Button
              variant="ghost"
              size="sm"
              onClick={onHidePane}
              aria-label="隐藏实时过程流"
              title="隐藏实时过程流"
              className="h-7 w-7 p-0"
            >
              <EyeOff className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        </div>

        {/* Parallel working pills + full session selector */}
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {workingSessions.length > 0 ? (
            <div
              className="flex flex-wrap items-center gap-1 mr-1"
              aria-label="正在并行工作的会话"
            >
              <span className="text-[12px] text-mr-ink-muted shrink-0">正在工作：</span>
              {workingSessions.map((ws) => {
                const selected = ws.sessionRef === activeSession?.sessionRef;
                return (
                  <button
                    key={ws.sessionRef}
                    type="button"
                    onClick={() => onSelectSession(ws.sessionRef, ws.stage)}
                    aria-pressed={selected}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-medium transition-colors cursor-pointer",
                      selected
                        ? "border-mr-running-border bg-mr-running-bg text-mr-running-fg font-semibold"
                        : "border-mr-border bg-mr-surface text-mr-ink-secondary hover:border-mr-accent-border hover:text-mr-ink",
                    )}
                  >
                    <LivePulseBeacon
                      color="#159987"
                      active={!isPaused && !stillMotion}
                      size="sm"
                    />
                    <span>{ws.shortTitle}</span>
                  </button>
                );
              })}
            </div>
          ) : null}

          {sessions.length > 0 && activeSession ? (
            <div className="min-w-[170px] flex-1">
              <Select
                value={activeSession.sessionRef}
                onValueChange={(val) => {
                  const found = sessions.find((s) => s.sessionRef === val);
                  if (found) onSelectSession(found.sessionRef, found.stage);
                }}
              >
                <SelectTrigger
                  aria-label="选择阶段或工作项会话"
                  className="h-8 text-[12px] bg-mr-surface"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {sessions.map((s) => (
                    <SelectItem
                      key={s.sessionRef}
                      value={s.sessionRef}
                      className="text-[12px]"
                    >
                      {s.title}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ) : null}
        </div>
      </header>

      {/* Single-row Heartbeat + Delegated Subagents Telemetry */}
      {activeSession ? (
        <div className="shrink-0 border-b border-mr-divider bg-mr-surface px-4 py-2 space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[12px] leading-[1.4]">
            <div className="flex items-center gap-2 min-w-0">
              {stageMeta ? (
                <Badge tone={stageMeta.tone}>
                  {stageMeta.index} {stageMeta.englishName}
                </Badge>
              ) : null}
              <span className="font-semibold text-mr-ink truncate">
                {activeSession.title}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 font-mono text-[12px] text-mr-ink-muted mr-tabular shrink-0">
              <span className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                <Activity
                  className={cn(
                    "h-3.5 w-3.5 shrink-0",
                    effectiveLive ? "text-mr-running-fg" : "text-mr-ink-muted",
                  )}
                  aria-hidden="true"
                />
                <span>
                  {effectiveLive
                    ? `流式输出中 · ${secondsSinceUpdate} 秒前`
                    : "记录已定格"}
                </span>
              </span>
              <span>{formatByteSize(activeSession.outputBytes + extraBytes)}</span>
              <span className="inline-flex items-center gap-1 text-mr-ink">
                <Clock className="h-3.5 w-3.5 text-mr-ink-muted" aria-hidden="true" />
                <span>{formatElapsedDuration(activeSession.elapsedSeconds)}</span>
              </span>
            </div>
          </div>

          {activeSession.subagents.length > 0 ? (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
              <span className="inline-flex items-center gap-1 text-mr-ink-muted shrink-0">
                <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                <span>委派：</span>
              </span>
              {activeSession.subagents.map((sub, idx) => (
                <React.Fragment key={sub.name}>
                  {idx > 0 ? (
                    <span aria-hidden="true" className="text-mr-divider">
                      ·
                    </span>
                  ) : null}
                  <span
                    className={cn(
                      "inline-flex items-center gap-1 font-medium",
                      sub.status === "running"
                        ? "text-mr-running-fg"
                        : sub.status === "completed"
                          ? "text-mr-committed-fg"
                          : "text-mr-pending-fg",
                    )}
                  >
                    {sub.status === "running" ? (
                      <LivePulseBeacon
                        color="#159987"
                        active={!isPaused && !stillMotion}
                        size="sm"
                      />
                    ) : null}
                    <span>{sub.name}</span>
                    <span className="font-normal text-mr-ink-muted">
                      ({sub.status === "running"
                        ? "运行中"
                        : sub.status === "completed"
                          ? "已完成"
                          : "待授权"})
                    </span>
                  </span>
                </React.Fragment>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Continuous Smooth Streaming White-Paper Canvas (Zero Card-Per-Message Boxes) */}
      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        data-testid="continuous-stream-canvas"
        className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto bg-mr-surface px-5 py-4 space-y-3.5"
      >
        {visibleEvents.map((ev) => {
          if (ev.kind === "tool") {
            return <InlineToolCallRow key={ev.id} ev={ev} />;
          }

          return (
            <div
              key={ev.id}
              data-stream-event-kind={ev.kind}
              className="space-y-1 min-w-0"
            >
              <div className="flex items-baseline gap-2 text-[12px] leading-[1.4]">
                <time className="font-mono text-mr-ink-muted mr-tabular shrink-0">
                  {ev.timestamp}
                </time>
                <span className="font-semibold text-mr-ink-secondary">
                  {ev.title}
                </span>
              </div>

              <p className="m-0 text-[14px] leading-[1.68] text-mr-ink break-words">
                {ev.body}
              </p>

              {ev.metricsSnippet && ev.metricsSnippet.length > 0 ? (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-0.5 font-mono text-[12px] mr-tabular">
                  {ev.metricsSnippet.map((m) => (
                    <span
                      key={m.key}
                      className="inline-flex items-baseline gap-1 text-mr-ink-secondary"
                    >
                      <span className="text-mr-ink-muted">{m.key}</span>
                      <code className="rounded-[5px] bg-mr-surface-subtle px-1.5 py-0.5 font-semibold text-mr-ink">
                        {m.value_text}
                      </code>
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          );
        })}

        {effectiveLive ? (
          <div className="flex items-center gap-2 pt-1 text-[12px] text-mr-running-fg">
            <LivePulseBeacon color="#159987" active size="sm" />
            <span>
              正在持续流式输出（查看后台训练程序 Epoch 原始日志请展开底部「程序运行日志」）
            </span>
          </div>
        ) : null}
      </div>

      {/* Floating Scroll-to-Latest Button when user scrolls up */}
      {!autoFollow ? (
        <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
          <Button
            variant="primary"
            size="sm"
            onClick={scrollToLatest}
            className="pointer-events-auto rounded-full shadow-mr-popover"
          >
            <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
            <span>回到最新输出</span>
          </Button>
        </div>
      ) : null}
    </section>
  );
}
