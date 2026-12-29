import * as React from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  ArrowDown,
  ChevronDown,
  ChevronRight,
  Cpu,
  EyeOff,
  Radio,
  RefreshCw,
  RotateCcw,
  Terminal,
  Wrench,
} from "lucide-react";
import type { AuthoritativeBlockState } from "@/app/types";
import {
  fetchRootOutput,
  RootSessionError,
  type RootOperation,
  type RootOutput,
  type RootSession,
} from "@/rootSessionsApi";
import { rootSessionStatusUncertain } from "@/rootSessionObservation";
import {
  outputStatusLabel,
  parseOutputChunks,
  publicMessageContent,
  summarizeOperationLabel,
  type ReadableCommand,
  type ReadableEntry,
  type ReadableMessage,
  type ReadableTool,
} from "@/readableOutputModel";
import {
  findAuthoritativeBlocksForStage,
  findHardBlockAlerts,
  formatSubmissionRevisionBanner,
} from "@/runtimeAlerts";
import { extractExactMetricRows, type OverviewCycleTarget } from "@/targetResearchFacts";
import { useSmoothFollowScroll } from "@/useSmoothFollowScroll";
import { Badge, Button, MarkdownContent } from "@/design-system/ui";
import {
  formatByteSize,
  LivePulseBeacon,
  STAGE_META,
  type StageKey,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { WiredAuthoritativeBlockList } from "./AuthoritativeBlockList";
import {
  formatElapsedClock,
  formatUnixDateTime,
  REASONING_ROLE_LABELS,
  rootSessionStatusLabel,
  sessionScopeLabel,
  sessionStageOf,
  type OperationReadingCache,
  type RootConversationsModel,
  type SessionReadingCache,
} from "./overviewHelpers";

export type LiveStreamPaneProps = {
  model: RootConversationsModel;
  blockState: AuthoritativeBlockState;
  connected: boolean;
  stillMotion: boolean;
  overviewTargets?: readonly OverviewCycleTarget[];
  onSelectStage?: (stage: StageKey) => void;
  onReturnToCurrent?: () => void;
  onHidePane?: () => void;
};

type ClockSample = {
  sourceUpdatedAt: number;
  observedAt: number;
  receivedAt: number;
};

const CHILD_STATUS_LABELS: Record<NonNullable<RootSession["children"]>[number]["status"], string> = {
  starting: "正在启动",
  running: "正在运行",
  completed: "已完成",
  failed: "已失败",
  cancelled: "已取消",
  unknown: "未知 · 待核实",
};

function signedOutputIdentity(page: RootOutput | null): string | null {
  return page?.transport_invocation_hash &&
    /^[a-f0-9]{64}$/.test(page.transport_invocation_hash) &&
    typeof page.phase === "string" &&
    page.phase
    ? `${page.phase}:${page.transport_invocation_hash}`
    : null;
}

/**
 * Honest execution elapsed clock rendered inside `.root-session-live-time .research-execution-clock`.
 * Anchored to server `source_updated_at` & `observed_at` — never resets on status heartbeats.
 */
function ExecutionClock({
  sample,
  ended,
  state,
  startedAt,
  endedAt,
}: {
  sample: ClockSample | null;
  ended: boolean;
  state: "executing" | "waiting" | "paused" | "failed" | "pending" | "completed" | "unknown";
  startedAt: number | null;
  endedAt: number | null;
}) {
  const stopped = ended || state !== "executing";
  const [now, setNow] = React.useState(() => performance.now());

  React.useEffect(() => {
    if (stopped) return;
    const tick = () => setNow(performance.now());
    const timer = window.setInterval(tick, 1_000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [stopped]);

  const validStart =
    typeof startedAt === "number" && Number.isFinite(startedAt) && startedAt > 0
      ? startedAt
      : null;

  const stoppedLabel =
    ended || state === "completed"
      ? "输出已结束"
      : state === "paused"
        ? "已暂停"
        : state === "failed"
          ? "执行受阻"
          : state === "unknown"
            ? "状态待确认"
            : state === "pending"
              ? "等待启动"
              : "等待继续";

  if (stopped) {
    const validEnd =
      validStart !== null
        ? typeof endedAt === "number" && Number.isFinite(endedAt) && endedAt > validStart
          ? endedAt
          : sample && Number.isFinite(sample.sourceUpdatedAt) && sample.sourceUpdatedAt > validStart
            ? sample.sourceUpdatedAt
            : null
        : null;
    const durationSec = validStart !== null && validEnd !== null ? validEnd - validStart : null;
    const durationText =
      durationSec === null
        ? null
        : durationSec < 1
          ? "不足 1 秒"
          : formatElapsedClock(durationSec);
    return (
      <span
        className="research-execution-clock inline-flex flex-wrap items-center gap-1 font-mono text-[12px] text-mr-ink-muted mr-tabular"
        aria-live="off"
        data-state={ended ? "completed" : state}
      >
        <span aria-hidden="true">◷</span>
        <span>{stoppedLabel}</span>
        {durationText ? <span>· 上次运行 {durationText}</span> : null}
        <span>
          ·{" "}
          {sample ? (
            <>
              最后记录于{" "}
              <time dateTime={new Date(sample.sourceUpdatedAt * 1_000).toISOString()}>
                {formatUnixDateTime(sample.sourceUpdatedAt)}
              </time>
            </>
          ) : (
            "最后记录时间不可用"
          )}
        </span>
      </span>
    );
  }

  const secondsSinceRecord = sample
    ? Math.floor(
        Math.max(0, sample.observedAt - sample.sourceUpdatedAt + Math.max(0, now - sample.receivedAt) / 1_000),
      )
    : null;
  const elapsedRun =
    sample && validStart !== null && sample.observedAt >= validStart
      ? Math.floor(
          Math.max(0, sample.observedAt - validStart + Math.max(0, now - sample.receivedAt) / 1_000),
        )
      : null;

  return (
    <span
      className="research-execution-clock inline-flex flex-wrap items-center gap-1 font-mono text-[12px] text-mr-ink-secondary mr-tabular"
      aria-live="off"
      data-state={state}
      title={
        sample
          ? `最近执行记录：${formatUnixDateTime(sample.sourceUpdatedAt)}。仅表示输出间隔，不代表进程卡住。`
          : "取得真实执行记录的写入时间后开始计时。"
      }
    >
      <span aria-hidden="true">◷</span>
      <span>执行中</span>
      {elapsedRun !== null ? <span>· 已运行 {formatElapsedClock(elapsedRun)}</span> : null}
      <span>
        ·{" "}
        {secondsSinceRecord === null ? (
          "尚无执行时间记录"
        ) : (
          <>
            距上次执行记录 <strong className="text-mr-ink">{secondsSinceRecord}</strong> 秒
          </>
        )}
      </span>
    </span>
  );
}

function CommandRow({ entry }: { entry: ReadableCommand }) {
  const [expanded, setExpanded] = React.useState(false);
  const label = summarizeOperationLabel({ kind: "command", command: entry.command, status: entry.status });
  const statusText = outputStatusLabel(entry.status);
  const hasOutput = entry.output.trim().length > 0;

  return (
    <div
      data-stream-event-kind="command"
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
        <Terminal className="h-3.5 w-3.5 text-mr-stage-plan shrink-0" aria-hidden="true" />
        <code className="font-mono font-medium text-mr-ink truncate flex-1">{label}</code>
        <span className="text-mr-ink-muted shrink-0">
          {statusText}
          {entry.exitCode !== null ? ` (退出码 ${entry.exitCode})` : ""}
        </span>
      </button>

      {expanded ? (
        <div className="mt-1.5 pl-5 space-y-1.5">
          {entry.command ? (
            <pre className="m-0 overflow-x-auto rounded-[8px] bg-mr-surface-subtle px-2.5 py-1.5 font-mono text-[12px] text-mr-ink whitespace-pre-wrap break-all">
              {entry.command}
            </pre>
          ) : null}
          {hasOutput ? (
            <pre className="m-0 max-h-56 overflow-auto rounded-[8px] bg-[#0E1420] px-3 py-2 font-mono text-[12px] leading-[1.55] text-[#E6EDF7] whitespace-pre-wrap break-words">
              {entry.output}
            </pre>
          ) : (
            <p className="m-0 text-mr-ink-muted">无标准输出内容。</p>
          )}
        </div>
      ) : null}
    </div>
  );
}

function ToolRow({ entry }: { entry: ReadableTool }) {
  const label = summarizeOperationLabel({ kind: "tool", name: entry.name, status: entry.status });
  const statusText = outputStatusLabel(entry.status);

  return (
    <div
      data-stream-event-kind="tool"
      className="my-1.5 flex items-center gap-2 border-l-2 border-l-[#5A97F5]/80 pl-3 py-0.5 text-[12px] leading-[1.5] text-mr-ink-secondary min-w-0"
    >
      <Wrench className="h-3.5 w-3.5 text-mr-stage-plan shrink-0" aria-hidden="true" />
      <span className="font-medium text-mr-ink truncate">{label}</span>
      <span className="text-mr-ink-muted shrink-0">· {statusText}</span>
    </div>
  );
}

function MessageBlock({ entry }: { entry: ReadableMessage }) {
  const { body, action, structured } = React.useMemo(
    () => publicMessageContent(entry.text),
    [entry.text],
  );
  if (!body) return null;

  return (
    <div data-stream-event-kind="message" className="space-y-1 min-w-0">
      {structured && action ? (
        <div className="text-[12px] font-medium text-mr-ink-muted">动作：{action}</div>
      ) : null}
      <div className="text-[14px] leading-[1.68] text-mr-ink break-words">
        <MarkdownContent content={body} />
      </div>
    </div>
  );
}

function ReadableEntryRow({ entry }: { entry: ReadableEntry }) {
  if (entry.kind === "command") return <CommandRow entry={entry} />;
  if (entry.kind === "tool") return <ToolRow entry={entry} />;
  return <MessageBlock entry={entry} />;
}

function SelectedTargetMetricsCard({ target }: { target: OverviewCycleTarget }) {
  const [expanded, setExpanded] = React.useState(false);
  const rows = React.useMemo(() => extractExactMetricRows(target.metrics_rows), [target.metrics_rows]);
  if (rows.length === 0 && !target.research_note_excerpt) return null;
  const shown = expanded ? rows : rows.slice(0, 4);
  const totalCount =
    typeof target.metrics_rows_total === "number" ? target.metrics_rows_total : rows.length;

  return (
    <details
      open
      data-testid="right-target-metrics-card"
      className="mx-4 mt-2.5 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px]"
    >
      <summary className="flex cursor-pointer items-center justify-between gap-2 font-semibold text-mr-ink select-none">
        <span className="truncate">{target.target_key} · 指标与笔记</span>
        <span className="font-mono text-mr-ink-muted mr-tabular shrink-0">
          {rows.length > 0 ? `${totalCount} 组精确指标` : "研究笔记摘要"}
        </span>
      </summary>
      <div className="mt-2 space-y-2">
        {rows.length > 0 ? (
          <div className="overflow-x-auto rounded-[8px] border border-mr-divider bg-mr-surface">
            <table className="w-full border-collapse text-[12px] mr-tabular">
              <thead>
                <tr className="border-b border-mr-divider bg-mr-surface-subtle text-mr-ink-secondary">
                  <th className="px-2.5 py-1.5 text-left font-semibold">方法 / 对照</th>
                  <th className="px-2.5 py-1.5 text-left font-semibold">精确指标</th>
                  <th className="px-2.5 py-1.5 text-right font-semibold">判定</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-mr-divider">
                {shown.map((row, idx) => (
                  <tr key={`${row.run_key ?? ""}:${row.attempt_key ?? idx}`}>
                    <td className="px-2.5 py-1.5 font-medium text-mr-ink">{row.method_label}</td>
                    <td className="px-2.5 py-1.5">
                      <div className="flex flex-wrap gap-2 font-mono">
                        {row.metrics.map((m) => (
                          <span key={m.key} className="inline-flex items-baseline gap-1">
                            <span className="text-mr-ink-muted">{m.key}</span>
                            <code data-metric-value={m.value_text} className="font-semibold text-mr-ink">
                              {m.value_text}
                            </code>
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-2.5 py-1.5 text-right text-mr-ink-secondary">
                      {row.verdict ?? "已记录"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        {rows.length > 4 ? (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="text-[12px] font-medium text-mr-accent-fg-soft hover:underline cursor-pointer"
          >
            {expanded ? "收起指标明细" : `展开全部 ${rows.length} 条记录`}
          </button>
        ) : null}

        {totalCount > rows.length ? (
          <p className="m-0 text-[12px] text-mr-ink-muted mr-tabular">
            共 {totalCount} 条运行记录，已载入 {rows.length} 条，当前展示 {shown.length} 条。
          </p>
        ) : null}

        {target.research_note_excerpt ? (
          <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
            {target.research_note_excerpt}
          </p>
        ) : null}
      </div>
    </details>
  );
}

function RootOperationBlock({
  questRef,
  sessionRef,
  operation,
  sessionState,
  ordinal,
  active,
  followLive,
  resumeSeq,
  readingCache,
  onReadHistory,
  detailsHost,
  clockHost,
  repeatedSource,
  onOutputSource,
  onOutputCountChange,
}: {
  questRef: string;
  sessionRef: string;
  operation: RootOperation;
  sessionState: RootSession["status"] | "unknown";
  ordinal: number;
  active: boolean;
  followLive: boolean;
  resumeSeq: number;
  readingCache: Map<string, OperationReadingCache>;
  onReadHistory: () => void;
  detailsHost: HTMLDivElement | null;
  clockHost: HTMLDivElement | null;
  repeatedSource: boolean;
  onOutputSource: (ref: string, identity: string | null) => void;
  onOutputCountChange: (opRef: string, count: number, lastKey: string | null) => void;
}) {
  const [reading] = React.useState<OperationReadingCache>(() => {
    const state = readingCache.get(operation.operation_ref) ?? {
      page: null,
      chunks: [],
      browseOffset: null,
      tailOffset: 0,
      visibleCount: 80,
    };
    readingCache.set(operation.operation_ref, state);
    return state;
  });

  const [page, setPage] = React.useState<RootOutput | null>(reading.page);
  const [chunks, setChunks] = React.useState<{ offset: number; text: string }[]>(reading.chunks);
  const [error, setError] = React.useState<string | null>(null);
  const [clock, setClock] = React.useState<ClockSample | null>(null);
  const [retry, setRetry] = React.useState(0);
  const [browseOffset, setBrowseOffset] = React.useState<number | null>(reading.browseOffset);
  const [visibleCount, setVisibleCount] = React.useState(reading.visibleCount);

  const lastRef = React.useRef<RootOutput | null>(reading.page);
  const tailOffsetRef = React.useRef(reading.tailOffset);
  const chunksRef = React.useRef<{ offset: number; text: string }[]>(reading.chunks);
  const appliedResumeRef = React.useRef(resumeSeq);

  React.useEffect(() => {
    if (resumeSeq === appliedResumeRef.current) return;
    appliedResumeRef.current = resumeSeq;
    setVisibleCount(80);
    if (browseOffset !== null) {
      chunksRef.current = [];
      lastRef.current = null;
      setChunks([]);
      setPage(null);
      setBrowseOffset(null);
      reading.page = null;
      reading.chunks = [];
      reading.browseOffset = null;
    }
    setRetry((v) => v + 1);
  }, [resumeSeq, browseOffset, reading]);

  React.useEffect(() => {
    onOutputSource(operation.operation_ref, signedOutputIdentity(page));
  }, [onOutputSource, operation.operation_ref, page?.transport_invocation_hash, page?.phase]);

  React.useEffect(() => {
    reading.page = page;
    reading.chunks = chunks;
    reading.browseOffset = browseOffset;
    reading.tailOffset = tailOffsetRef.current;
    reading.visibleCount = visibleCount;
  }, [reading, page, chunks, browseOffset, visibleCount]);

  const browse = (offset: number | null) => {
    if (browseOffset === null) tailOffsetRef.current = lastRef.current?.offset ?? 0;
    if (offset === null || offset !== lastRef.current?.next_offset) {
      chunksRef.current = [];
      setChunks([]);
    }
    lastRef.current = null;
    setPage(null);
    setBrowseOffset(offset);
    setRetry((v) => v + 1);
    if (offset !== null) onReadHistory();
  };

  React.useEffect(() => {
    if (!active) return;
    if (!followLive && lastRef.current && browseOffset === null) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let failures = 0;
    let unchangedReads = 0;

    const readAt = async (offset: number) => {
      for (let adj = 0; ; adj += 1) {
        try {
          return await fetchRootOutput(
            questRef,
            sessionRef,
            operation.operation_ref,
            offset + adj,
            controller.signal,
          );
        } catch (caught) {
          if (
            !(caught instanceof RootSessionError) ||
            caught.code !== "root_session_output_cursor_invalid" ||
            offset === 0 ||
            adj >= 3
          ) {
            throw caught;
          }
        }
      }
    };

    const load = async () => {
      try {
        const previous = lastRef.current;
        const after = browseOffset ?? previous?.next_offset ?? tailOffsetRef.current;
        let next = await readAt(after);
        if (!previous && browseOffset === null && after === 0 && next.source_bytes > 512 * 1024) {
          next = await readAt(next.source_bytes - 256 * 1024);
        }
        if (controller.signal.aborted) return;
        if (previous && previous.stream_ref !== next.stream_ref && after !== 0) {
          lastRef.current = null;
          tailOffsetRef.current = 0;
          timer = window.setTimeout(() => void load(), 0);
          return;
        }
        const sameStream = !previous || previous.stream_ref === next.stream_ref;
        const collected = [
          ...(sameStream ? chunksRef.current.filter((c) => c.offset < next.offset) : []),
          ...(next.text ? [{ offset: next.offset, text: next.text }] : []),
        ];
        let bytes = collected.reduce(
          (sum, c) => sum + new TextEncoder().encode(c.text).length,
          0,
        );
        while (bytes > 512 * 1024 && collected.length > 1) {
          bytes -= new TextEncoder().encode(collected.shift()!.text).length;
        }
        chunksRef.current = collected;
        lastRef.current = next;
        setChunks(collected);
        setPage(next);
        setError(null);
        failures = 0;
        if (next.source_updated_at && Number.isFinite(next.observed_at)) {
          setClock((prev) =>
            prev?.sourceUpdatedAt === next.source_updated_at
              ? prev
              : {
                  sourceUpdatedAt: next.source_updated_at!,
                  observedAt: next.observed_at,
                  receivedAt: performance.now(),
                },
          );
        }
        unchangedReads = next.text ? 0 : unchangedReads + 1;
        if (browseOffset === null && (next.has_more || (followLive && next.status !== "terminal"))) {
          timer = window.setTimeout(
            () => void load(),
            next.has_more ? 30 : Math.min(8_000, 1_000 * 2 ** Math.min(unchangedReads, 3)),
          );
        }
      } catch (caught) {
        if (controller.signal.aborted) return;
        if (
          caught instanceof RootSessionError &&
          ["root_session_output_cursor_stale", "root_session_output_cursor_invalid"].includes(
            caught.code,
          )
        ) {
          lastRef.current = null;
          tailOffsetRef.current = 0;
          if (browseOffset !== null && browseOffset !== 0) {
            setBrowseOffset(0);
            return;
          }
          timer = window.setTimeout(() => void load(), 100);
          return;
        }
        failures += 1;
        setError(caught instanceof Error ? caught.message : "root_output_unavailable");
        timer = window.setTimeout(() => void load(), Math.min(10_000, 1_000 * 2 ** failures));
      }
    };

    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [questRef, sessionRef, operation.operation_ref, operation.status, active, followLive, retry, browseOffset]);

  const parsed = React.useMemo(() => {
    if (!page) return null;
    const sourceChunks = chunks.length
      ? chunks.map((c) => ({
          text: c.text,
          offset: c.offset,
          streamKey: page.stream_ref,
          isTerminal: page.status === "terminal",
        }))
      : [
          {
            text: page.text,
            offset: page.offset,
            streamKey: page.stream_ref,
            isTerminal: page.status === "terminal",
          },
        ];
    return parseOutputChunks(sourceChunks, {
      streamKey: page.stream_ref,
      isTerminal: page.status === "terminal",
      rootNativeSessionRef: page.native_session_ref,
    });
  }, [page, chunks]);

  const entries = parsed?.entries ?? [];
  const startIdx = Math.max(0, entries.length - visibleCount);
  const shownEntries = entries.slice(startIdx);
  const lastEntryId = shownEntries.at(-1)?.id ?? (page ? `page:${page.next_offset}` : null);

  React.useEffect(() => {
    onOutputCountChange(operation.operation_ref, shownEntries.length, lastEntryId);
  }, [operation.operation_ref, shownEntries.length, lastEntryId, onOutputCountChange]);

  return (
    <article data-operation-ref={operation.operation_ref} className="space-y-2.5 min-w-0">
      {repeatedSource ? (
        <div
          role="note"
          className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-3 py-2 text-[12px] text-mr-ink-secondary"
        >
          <strong className="text-mr-ink">恢复时读回的原调用记录：</strong>
          这是已有调用的记录，并非新发起的调用。
        </div>
      ) : null}

      {operation.reason === "provider_terminal_proof_missing" ? (
        <div
          role="status"
          className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg space-y-1"
        >
          <div>
            {operation.terminal_proof_diagnostic?.provider_operation_ref === operation.operation_ref &&
            operation.terminal_proof_diagnostic.reasons.includes(
              "provider_local_tree_closed_after_host_reboot",
            )
              ? "主机重启证据已确认本机进程树结束；原操作结果仍未知，系统不会重复投递。请沿原操作继续对账。"
              : "尚不能确认旧执行已结束，系统不会据此启动后续执行。原操作仍保留并等待对账。"}
          </div>
          <details className="text-mr-ink-secondary">
            <summary className="cursor-pointer font-medium">终态证据详情</summary>
            <code className="block font-mono mt-1">{operation.operation_ref}</code>
            {operation.terminal_proof_diagnostic?.provider_operation_ref === operation.operation_ref
              ? operation.terminal_proof_diagnostic.reasons.map((reason) => (
                  <p key={reason} className="m-0 font-mono">
                    {reason}
                  </p>
                ))
              : null}
          </details>
        </div>
      ) : null}

      {/* Honest Heartbeat & Staleness Strip */}
      {operation.heartbeat ? (
        <div
          role="status"
          data-testid="research-provider-heartbeat"
          data-stale={operation.heartbeat.stale ? "true" : "false"}
          className={cn(
            "flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-[10px] border px-3 py-1.5 text-[12px] mr-tabular",
            operation.heartbeat.stale
              ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg"
              : "border-mr-divider bg-mr-surface-subtle/80 text-mr-ink-secondary",
          )}
        >
          <Activity className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="font-medium">
            {operation.heartbeat.stale
              ? "运行心跳滞后，正在核对原操作"
              : operation.status === "waiting"
                ? "等待恢复对账"
                : operation.heartbeat.phase === "ready"
                  ? "已就绪，等待模型响应"
                  : "实时输出中"}
          </span>
          <span>最近更新 {Math.max(0, Math.round(operation.heartbeat.age_seconds))} 秒前</span>
          {typeof operation.heartbeat.stdout_bytes === "number" ? (
            <span className="font-mono">· {formatByteSize(operation.heartbeat.stdout_bytes)}</span>
          ) : null}
        </div>
      ) : null}

      {clockHost
        ? createPortal(
            <ExecutionClock
              sample={clock}
              ended={page?.status === "terminal"}
              state={
                error
                  ? "unknown"
                  : sessionState !== "executing"
                    ? sessionState
                    : page?.status === "waiting"
                      ? "waiting"
                      : "executing"
              }
              startedAt={operation.created_at}
              endedAt={operation.updated_at}
            />,
            clockHost,
          )
        : null}

      {error ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
        >
          <span>
            {page
              ? "记录暂时无法更新，已保留上次内容。"
              : "部分记录暂时无法读取，后续内容仍可继续查看。"}
          </span>
          <Button variant="outline" size="sm" className="h-7 px-2" onClick={() => setRetry((v) => v + 1)}>
            重试
          </Button>
        </div>
      ) : null}

      {page ? (
        <div className="space-y-3 min-w-0">
          {startIdx > 0 ? (
            <Button
              variant="outline"
              size="sm"
              className="h-7 text-[12px]"
              onClick={() => {
                onReadHistory();
                setVisibleCount((v) => v + 80);
              }}
            >
              展开更早 {Math.min(80, startIdx)} 条输出（还有 {startIdx} 条）
            </Button>
          ) : null}

          {shownEntries.length > 0 ? (
            shownEntries.map((entry) => <ReadableEntryRow key={entry.id} entry={entry} />)
          ) : page.text.trim() ? (
            <pre className="m-0 overflow-x-auto rounded-[10px] bg-mr-surface-subtle p-3 font-mono text-[12px] leading-[1.6] text-mr-ink-secondary whitespace-pre-wrap break-words">
              {page.text}
            </pre>
          ) : (
            <p className="m-0 text-[13px] text-mr-ink-muted">
              {page.status === "terminal" ? "本次调用未产生新的公开正文。" : "正在等待第一条公开工作记录…"}
            </p>
          )}

          {page.has_more && browseOffset === null ? (
            <p className="m-0 text-[12px] text-mr-ink-muted">正在读取后续记录…</p>
          ) : null}
        </div>
      ) : !error ? (
        <p role="status" className="m-0 text-[13px] text-mr-ink-muted">
          正在读取公开工作记录…
        </p>
      ) : null}

      {detailsHost
        ? createPortal(
            <section
              data-operation-details-ref={operation.operation_ref}
              className="space-y-2 border-t border-mr-divider pt-2 first:border-t-0 first:pt-0 text-[12px]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-mr-ink-secondary">
                <span className="font-medium">
                  执行 {ordinal}
                  {operation.label ? ` · ${operation.label}` : ""}
                </span>
                <span className="font-mono text-mr-ink-muted mr-tabular">
                  {page?.source_updated_at
                    ? `输出更新 · ${formatUnixDateTime(page.source_updated_at)}`
                    : "输出时间待确认"}
                </span>
              </div>
              {page ? (
                <nav aria-label={`执行 ${ordinal} 历史分页`} className="flex flex-wrap items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2"
                    disabled={page.offset === 0}
                    onClick={() => browse(0)}
                  >
                    最早记录
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2"
                    disabled={page.offset === 0}
                    onClick={() => browse(Math.max(0, page.offset - 65536))}
                  >
                    上一页
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2"
                    disabled={!page.has_more}
                    onClick={() => browse(page.next_offset)}
                  >
                    下一页
                  </Button>
                  {browseOffset !== null ? (
                    <Button variant="primary" size="sm" className="h-7 px-2" onClick={() => browse(null)}>
                      返回最新记录
                    </Button>
                  ) : null}
                </nav>
              ) : null}
            </section>,
            detailsHost,
          )
        : null}
    </article>
  );
}

/**
 * Keyed strictly on `${scope}:${session.session_ref}` (NEVER `manualSelection`!).
 * Preserves `.root-session-conversation[data-session-ref]` & `.root-session-live-time .research-execution-clock`.
 */
function RootSessionTimeline({
  questRef,
  session,
  scopeLabel,
  active,
  stale,
  stillMotion,
  readingCache,
  followCurrent,
  onReadHistory,
  overviewTarget,
}: {
  questRef: string;
  session: RootSession;
  scopeLabel: string;
  active: boolean;
  stale: boolean;
  stillMotion: boolean;
  readingCache: Map<string, SessionReadingCache>;
  followCurrent: boolean;
  onReadHistory: () => void;
  overviewTarget: OverviewCycleTarget | null;
}) {
  const [reading] = React.useState<SessionReadingCache>(() => {
    const state = readingCache.get(session.session_ref) ?? {
      historyEnd: null,
      follow: true,
      scrollTop: null,
      operations: new Map<string, OperationReadingCache>(),
      detailsOpen: false,
    };
    if (followCurrent) {
      state.historyEnd = null;
      state.follow = true;
      state.scrollTop = null;
      state.detailsOpen = false;
      for (const op of state.operations.values()) {
        op.browseOffset = null;
        op.visibleCount = 80;
      }
    }
    readingCache.set(session.session_ref, state);
    return state;
  });

  const [historyEnd, setHistoryEnd] = React.useState<number | null>(reading.historyEnd);
  const [follow, setFollow] = React.useState(reading.follow);
  const [detailsOpen, setDetailsOpen] = React.useState(reading.detailsOpen);
  const [resumeSeq, setResumeSeq] = React.useState(0);
  const [detailsHost, setDetailsHost] = React.useState<HTMLDivElement | null>(null);
  const [clockHost, setClockHost] = React.useState<HTMLDivElement | null>(null);
  const scrollRef = React.useRef<HTMLDivElement | null>(null);

  const [opMeta, setOpMeta] = React.useState<{ count: number; lastKey: string | null }>({
    count: 0,
    lastKey: null,
  });
  const opMetaMapRef = React.useRef<Map<string, { count: number; lastKey: string | null }>>(
    new Map(),
  );

  const handleOutputCountChange = React.useCallback(
    (opRef: string, count: number, lastKey: string | null) => {
      opMetaMapRef.current.set(opRef, { count, lastKey });
      let total = 0;
      let newest: string | null = null;
      for (const v of opMetaMapRef.current.values()) {
        total += v.count;
        if (v.lastKey) newest = v.lastKey;
      }
      setOpMeta((prev) =>
        prev.count === total && prev.lastKey === newest ? prev : { count: total, lastKey: newest },
      );
    },
    [],
  );

  const prevFollowCurrentRef = React.useRef(followCurrent);
  React.useEffect(() => {
    const wasFollowing = prevFollowCurrentRef.current;
    prevFollowCurrentRef.current = followCurrent;
    if (!wasFollowing && followCurrent) {
      reading.historyEnd = null;
      reading.follow = true;
      reading.scrollTop = null;
      reading.detailsOpen = false;
      for (const op of reading.operations.values()) {
        op.browseOffset = null;
        op.visibleCount = 80;
      }
      setHistoryEnd(null);
      setFollow(true);
      setDetailsOpen(false);
      setResumeSeq((v) => v + 1);
    }
  }, [followCurrent, reading]);

  const [outputSources, setOutputSources] = React.useState<Map<string, string>>(
    () =>
      new Map(
        [...reading.operations].flatMap(([ref, st]) => {
          const id = signedOutputIdentity(st.page);
          return id ? [[ref, id] as const] : [];
        }),
      ),
  );
  const recordOutputSource = React.useCallback((ref: string, identity: string | null) => {
    setOutputSources((prev) => {
      if ((prev.get(ref) ?? null) === identity) return prev;
      const next = new Map(prev);
      if (identity) next.set(ref, identity);
      else next.delete(ref);
      return next;
    });
  }, []);

  const operations = React.useMemo(
    () =>
      [...session.operations].sort(
        (a, b) => (a.created_at ?? 0) - (b.created_at ?? 0) || a.operation_ref.localeCompare(b.operation_ref),
      ),
    [session.operations],
  );
  const end = Math.min(historyEnd ?? operations.length, operations.length);
  const start = Math.max(0, end - 4);
  const visibleOps = operations.slice(start, end);

  const { handleScroll, hasUnseen, jumpToLatest } = useSmoothFollowScroll({
    logRef: scrollRef,
    streamKey: session.session_ref,
    itemCount: opMeta.count + visibleOps.length,
    lastKey: opMeta.lastKey ?? visibleOps.at(-1)?.operation_ref ?? null,
    enabled: follow && !stillMotion,
  });

  const pauseReading = React.useCallback(
    (readingEnd = end) => {
      reading.follow = false;
      reading.historyEnd = readingEnd;
      reading.scrollTop = scrollRef.current?.scrollTop ?? null;
      setFollow(false);
      setHistoryEnd(readingEnd);
      onReadHistory();
    },
    [end, onReadHistory, reading],
  );

  const children = (session.children ?? []).filter(
    (child) => child.parent_session_ref === session.session_ref,
  );
  const stageKey = sessionStageOf(session);
  const stageMeta = stageKey ? STAGE_META[stageKey] : null;
  const isExecutingNow = !stale && session.is_executing;

  return (
    <section
      aria-label={`${session.title} 会话`}
      data-session-ref={session.session_ref}
      className="root-session-conversation relative flex flex-1 min-h-0 flex-col overflow-hidden min-w-0"
    >
      {/* Session Sub-Header with `.root-session-live-time` */}
      <div className="shrink-0 border-b border-mr-divider bg-mr-surface px-4 py-2 space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[12px]">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            {stageMeta ? (
              <Badge tone={stageMeta.tone}>
                {stageMeta.index} {stageMeta.englishName}
              </Badge>
            ) : null}
            <strong className="font-semibold text-mr-ink truncate">{session.title}</strong>
            <span className="text-mr-ink-muted shrink-0">
              {scopeLabel}
              {session.kind === "acquisition" ? " · 共享全文获取" : ""}
            </span>
          </div>

          <Badge
            tone={isExecutingNow ? "running" : stale ? "caution" : "neutral"}
            dot
            pulse={isExecutingNow && !stillMotion}
            className="shrink-0"
          >
            {stale
              ? `状态待确认 · 上次${rootSessionStatusLabel(session)}`
              : rootSessionStatusLabel(session)}
          </Badge>
        </div>

        {/* Live Time Anchor (.root-session-live-time > .research-execution-clock) */}
        <div className="root-session-live-time min-h-[18px]" ref={setClockHost} />

        {/* Delegated Subagents */}
        {children.length > 0 ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
            <span className="inline-flex items-center gap-1 text-mr-ink-muted shrink-0">
              <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
              <span>委派子智能体（{children.length}）：</span>
            </span>
            {children.map((child, idx) => (
              <React.Fragment key={child.session_ref}>
                {idx > 0 ? (
                  <span aria-hidden="true" className="text-mr-divider">
                    ·
                  </span>
                ) : null}
                <span
                  data-child-session-ref={child.session_ref}
                  data-child-status={stale ? "unknown" : child.status}
                  className={cn(
                    "inline-flex items-center gap-1 font-medium",
                    child.status === "running"
                      ? "text-mr-running-fg"
                      : child.status === "completed"
                        ? "text-mr-committed-fg"
                        : "text-mr-ink-secondary",
                  )}
                >
                  {child.status === "running" && !stale ? (
                    <LivePulseBeacon color="#159987" active={!stillMotion} size="sm" />
                  ) : null}
                  <span>{child.label || "子智能体"}</span>
                  <span className="font-normal text-mr-ink-muted">
                    ({stale ? `待核实 · ${CHILD_STATUS_LABELS[child.status]}` : CHILD_STATUS_LABELS[child.status]})
                  </span>
                </span>
              </React.Fragment>
            ))}
          </div>
        ) : null}
      </div>

      {overviewTarget ? <SelectedTargetMetricsCard target={overviewTarget} /> : null}

      {/* Continuous White-Paper Readable Output Stream */}
      <div
        ref={scrollRef}
        role="log"
        tabIndex={0}
        aria-live="off"
        aria-label={`${session.title} 连续工作记录`}
        data-testid="continuous-stream-canvas"
        onScroll={handleScroll}
        className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto bg-mr-surface px-4 sm:px-5 py-4 space-y-4"
      >
        {start > 0 ? (
          <Button variant="outline" size="sm" onClick={() => pauseReading(start)}>
            读取更早工作 · 还有 {start} 次
          </Button>
        ) : null}

        {visibleOps.map((operation, index) => (
          <RootOperationBlock
            key={operation.operation_ref}
            questRef={questRef}
            sessionRef={session.session_ref}
            operation={operation}
            sessionState={stale ? "unknown" : session.status}
            ordinal={start + index + 1}
            active={active}
            followLive={follow}
            resumeSeq={resumeSeq}
            readingCache={reading.operations}
            onReadHistory={() => pauseReading()}
            detailsHost={detailsHost}
            clockHost={index === visibleOps.length - 1 ? clockHost : null}
            repeatedSource={
              outputSources.has(operation.operation_ref) &&
              operations
                .slice(0, start + index)
                .some(
                  (earlier) =>
                    outputSources.get(earlier.operation_ref) ===
                    outputSources.get(operation.operation_ref),
                )
            }
            onOutputSource={recordOutputSource}
            onOutputCountChange={handleOutputCountChange}
          />
        ))}

        {end < operations.length ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => setHistoryEnd(Math.min(operations.length, end + 4))}
          >
            读取后续工作 · 还有 {operations.length - end} 次
          </Button>
        ) : null}

        {operations.length === 0 ? (
          <p className="m-0 py-6 text-center text-[13px] text-mr-ink-muted">
            会话已建立，等待第一条公开工作记录。
          </p>
        ) : null}
      </div>

      {/* Collapsible Operation History Pagination Footer */}
      {operations.length > 0 ? (
        <details
          open={detailsOpen}
          onToggle={(e) => {
            const nextOpen = e.currentTarget.open;
            reading.detailsOpen = nextOpen;
            setDetailsOpen(nextOpen);
            if (nextOpen) pauseReading();
          }}
          className="shrink-0 border-t border-mr-divider bg-mr-surface-subtle/60 px-4 py-2 text-[12px]"
        >
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            执行详情与历史分页
          </summary>
          <div ref={setDetailsHost} className="mt-2 space-y-2" />
        </details>
      ) : null}

      {/* Floating Scroll-to-Latest Button */}
      {(!follow || hasUnseen) ? (
        <div className="pointer-events-none absolute inset-x-0 bottom-12 flex justify-center">
          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              reading.follow = true;
              setFollow(true);
              setHistoryEnd(null);
              jumpToLatest();
            }}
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

/**
 * Center Real-Time Agent Output Stream Pane:
 * - Wired to `useRootConversations` (`fetchRootSessions`, `fetchRootSession`, `fetchRootOutput`)
 * - Keyed strictly on `${model.scope}:${model.selected.session_ref}` (NEVER `manualSelection`)
 * - Renders stage authoritative blocks wired to `props.blockState`
 */
export function LiveStreamPane({
  model,
  blockState,
  connected,
  stillMotion,
  overviewTargets,
  onSelectStage,
  onReturnToCurrent,
  onHidePane,
}: LiveStreamPaneProps) {
  const foreground = model.context.foreground;
  const authBlocks = React.useMemo(
    () =>
      findAuthoritativeBlocksForStage(
        model.context.authoritativeBlocks,
        model.selectedStage ?? foreground?.stage,
      ),
    [model.context.authoritativeBlocks, model.selectedStage, foreground?.stage],
  );
  const hardBlock = React.useMemo(
    () =>
      findHardBlockAlerts(model.context.checks, foreground, model.context.healthAlerts)[0] ?? null,
    [model.context.checks, foreground, model.context.healthAlerts],
  );
  const revisionBanner = formatSubmissionRevisionBanner(model.context.submissionRevision);

  const choices = React.useMemo(
    () =>
      model.selected && !model.sessions.some((s) => s.session_ref === model.selected?.session_ref)
        ? [...model.sessions, model.selected]
        : model.sessions,
    [model.selected, model.sessions],
  );

  const sessionKnown = (session: RootSession | null | undefined) =>
    !model.context.stale && !model.error && !rootSessionStatusUncertain(model.data, session);

  const sessionDisplay = (session: RootSession) => {
    if (!sessionKnown(session)) return { executing: false, label: "状态待确认" };
    if (!session.is_executing) return { executing: false, label: rootSessionStatusLabel(session) };
    const executing =
      session.status === "executing" &&
      Boolean(model.data?.active_session_refs.includes(session.session_ref));
    return { executing, label: executing ? rootSessionStatusLabel(session) : "状态待确认" };
  };

  const activeExecutingSessions = choices.filter((s) => sessionDisplay(s).executing);
  const selectedExecuting = Boolean(
    model.selected && !model.selectedUnavailable && sessionDisplay(model.selected).executing,
  );

  const selectedOverviewTarget = React.useMemo(() => {
    const ref = model.selected?.target_ref ?? model.selectedTargetRef;
    if (!ref || !overviewTargets?.length) return null;
    return overviewTargets.find((item) => item.target_ref === ref) ?? null;
  }, [model.selected?.target_ref, model.selectedTargetRef, overviewTargets]);

  const handleSelectSession = (session: RootSession) => {
    const nextStage = sessionStageOf(session) ?? model.selectedStage ?? model.currentStage ?? "idea";
    model.selectStage(nextStage, session.session_ref);
    onSelectStage?.(nextStage);
  };

  return (
    <section
      id="research-activity"
      tabIndex={-1}
      aria-label="Agent 实时过程流"
      data-testid="pane-livestream"
      className="relative flex h-full min-h-0 flex-col rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Header */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <Radio
              className={cn(
                "h-4 w-4 shrink-0",
                selectedExecuting ? "text-mr-running-fg" : "text-mr-ink-muted",
              )}
              aria-hidden="true"
            />
            <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
              Agent 实时过程
            </h2>
            <Badge
              tone={
                model.context.stale
                  ? "caution"
                  : selectedExecuting
                    ? "running"
                    : connected
                      ? "neutral"
                      : "caution"
              }
              dot
              pulse={selectedExecuting && !stillMotion}
              className="shrink-0"
            >
              {model.context.stale
                ? "状态待确认"
                : connected
                  ? selectedExecuting
                    ? "实时连接"
                    : "已同步"
                  : "定时更新"}
            </Badge>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {model.manualSelection ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  model.returnCurrent();
                  onReturnToCurrent?.();
                }}
                className="h-7 px-2"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回当前执行</span>
              </Button>
            ) : null}
            {onHidePane ? (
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
            ) : null}
          </div>
        </div>

        {/* Active Executing Pills + Session Selector */}
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {activeExecutingSessions.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1 mr-1" aria-label="正在并行工作的会话">
              <span className="text-[12px] text-mr-ink-muted shrink-0">正在工作：</span>
              {activeExecutingSessions.map((ws) => {
                const selected = ws.session_ref === model.selected?.session_ref;
                const name = ws.short_title || ws.title;
                return (
                  <button
                    key={ws.session_ref}
                    type="button"
                    data-working-session-ref={ws.session_ref}
                    onClick={() => handleSelectSession(ws)}
                    aria-pressed={selected}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-medium transition-colors cursor-pointer",
                      selected
                        ? "border-mr-running-border bg-mr-running-bg text-mr-running-fg font-semibold"
                        : "border-mr-border bg-mr-surface text-mr-ink-secondary hover:border-mr-accent-border hover:text-mr-ink",
                    )}
                  >
                    <LivePulseBeacon color="#159987" active={!stillMotion} size="sm" />
                    <span className="truncate max-w-[140px]">{name}</span>
                  </button>
                );
              })}
            </div>
          ) : null}

          <select
            aria-label="选择查看的会话"
            value={model.selected?.session_ref ?? ""}
            onChange={(e) => {
              const found = choices.find((s) => s.session_ref === e.target.value);
              if (found) handleSelectSession(found);
            }}
            className="h-8 min-w-[180px] flex-1 rounded-[9px] border border-mr-border bg-mr-surface px-2.5 text-[12px] text-mr-ink truncate"
          >
            {!model.selected ? (
              <option value="">{model.data ? "暂无会话" : "正在读取会话…"}</option>
            ) : null}
            {choices.map((s) => {
              const name = s.short_title || s.title;
              return (
                <option key={s.session_ref} value={s.session_ref}>
                  {name} · {sessionScopeLabel(s, model.context)} · {sessionDisplay(s).label}
                </option>
              );
            })}
          </select>
        </div>

        {/* Stage Authoritative Blocks / Fallback Hard Block / Revision Notice */}
        {authBlocks.length > 0 ? (
          <WiredAuthoritativeBlockList
            items={authBlocks}
            blockState={blockState}
            testId="research-authoritative-blocks"
            compact
          />
        ) : hardBlock ? (
          <div
            role="status"
            data-testid="research-current-worker-blocker"
            className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg/85 px-3 py-2 text-[12px] text-mr-blocker-fg"
          >
            <strong>
              {hardBlock.reason_code === "codex_usage_limit"
                ? "模型额度已用尽"
                : `${hardBlock.component_label}受阻`}
              ：
            </strong>
            <span className="text-mr-ink">
              {hardBlock.reason_zh}。{hardBlock.action_zh}
            </span>
          </div>
        ) : revisionBanner ? (
          <div
            role="status"
            data-testid="research-submission-revision"
            className="rounded-[10px] border-l-[3px] border-l-mr-accent bg-mr-accent-soft/55 px-3 py-1.5 text-[12px] text-mr-ink"
          >
            <strong>{revisionBanner.text}</strong>
          </div>
        ) : null}

        {model.error || model.data?.limited ? (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-1.5 text-[12px] text-mr-caution-fg"
          >
            <span>
              {model.error ? "会话暂时无法更新，保留已读取记录。" : "部分会话记录未完整载入。"}
            </span>
            <Button variant="outline" size="sm" className="h-7 px-2" onClick={model.refresh}>
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
              <span>重新读取</span>
            </Button>
          </div>
        ) : null}

        {selectedExecuting && model.selected?.output_pending ? (
          <p role="status" className="m-0 text-[12px] text-mr-running-fg">
            当前输出仍在写入，已有记录可继续阅读；新内容会自动更新。
          </p>
        ) : null}
      </header>

      {/* Body: Keyed STRICTLY on `${model.scope}:${model.selected.session_ref}` (NEVER manualSelection!) */}
      {model.selected && model.questRef ? (
        <RootSessionTimeline
          key={`${model.scope}:${model.selected.session_ref}`}
          questRef={model.questRef}
          session={model.selected}
          scopeLabel={sessionScopeLabel(model.selected, model.context)}
          active={model.active}
          stale={!sessionKnown(model.selected) || model.selectedUnavailable}
          stillMotion={stillMotion}
          readingCache={model.readingCache}
          followCurrent={!model.manualSelection}
          onReadHistory={model.pinReading}
          overviewTarget={selectedOverviewTarget}
        />
      ) : (
        <div className="flex flex-1 items-center justify-center p-6 text-center">
          <div className="max-w-[380px] space-y-1.5">
            <p className="m-0 text-[14px] font-semibold text-mr-ink">
              {model.selectedTimelineKind
                ? model.selectedRef
                  ? "所选会话暂不可读取"
                  : !model.data
                    ? "正在读取所选工作会话…"
                    : model.selectedTimelineKind === "target"
                      ? "所选工作项尚无会话"
                      : "所选轮次的此阶段尚无会话"
                : model.selectedStage === "reasoning" && model.selectedRole && !model.selectedRef
                  ? `${REASONING_ROLE_LABELS[model.selectedRole]} 待启动`
                  : model.data
                    ? "当前阶段尚未建立根会话"
                    : "正在读取研究会话…"}
            </p>
            <p className="m-0 text-[12px] text-mr-ink-muted">
              产生公开执行记录后会自动流式呈现；也可点击左侧时间线或顶部四阶段切换查看。
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
