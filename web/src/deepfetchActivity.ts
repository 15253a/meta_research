import type { DeepFetchActivityEvent } from "./api";

export const MAX_DEEPFETCH_DISPLAY_EVENTS = 60;

export type DeepFetchLedger = {
  streamKey: string;
  items: DeepFetchActivityEvent[];
  entering: number[];
  observedAtMsBySequence?: Record<number, number>;
};

export function normalizeDeepFetchEvents(
  events: DeepFetchActivityEvent[],
): DeepFetchActivityEvent[] {
  if (!events.length) return [];
  const bySeq = new Map<number, DeepFetchActivityEvent>();
  for (const event of events) bySeq.set(event.sequence, event);
  return [...bySeq.values()]
    .sort((a, b) => a.sequence - b.sequence)
    .slice(-MAX_DEEPFETCH_DISPLAY_EVENTS);
}

export function mergeDeepFetchLedger(
  previous: DeepFetchLedger,
  streamKey: string,
  incoming: DeepFetchActivityEvent[],
  nowMs = Date.now(),
): DeepFetchLedger {
  if (previous.streamKey !== streamKey) {
    return {
      streamKey,
      items: normalizeDeepFetchEvents(incoming),
      entering: [],
      observedAtMsBySequence: {},
    };
  }
  const normalizedIncoming = normalizeDeepFetchEvents(incoming);
  if (!normalizedIncoming.length) return previous;
  const bySeq = new Map<number, DeepFetchActivityEvent>();
  for (const event of previous.items) bySeq.set(event.sequence, event);
  const added: number[] = [];
  for (const event of normalizedIncoming) {
    const existing = bySeq.get(event.sequence);
    if (!existing) {
      bySeq.set(event.sequence, event);
      added.push(event.sequence);
    } else if (
      existing.label !== event.label ||
      existing.status !== event.status ||
      existing.category !== event.category
    ) {
      bySeq.set(event.sequence, event);
    }
  }
  const merged = [...bySeq.values()]
    .sort((a, b) => a.sequence - b.sequence)
    .slice(-MAX_DEEPFETCH_DISPLAY_EVENTS);
  const unchanged =
    merged.length === previous.items.length &&
    merged.every((event, index) => {
      const prior = previous.items[index];
      return (
        prior.sequence === event.sequence &&
        prior.label === event.label &&
        prior.status === event.status &&
        prior.category === event.category
      );
    });
  if (unchanged) return previous;
  const kept = new Set(merged.map((event) => event.sequence));
  const entering = [
    ...previous.entering.filter((sequence) => kept.has(sequence)),
    ...added.filter((sequence) => kept.has(sequence)),
  ];
  const prevObserved = previous.observedAtMsBySequence ?? {};
  const observedAtMsBySequence: Record<number, number> = {};
  for (const event of merged) {
    const existingTime = prevObserved[event.sequence];
    if (typeof existingTime === "number" && Number.isFinite(existingTime)) {
      observedAtMsBySequence[event.sequence] = existingTime;
    } else if (added.includes(event.sequence)) {
      observedAtMsBySequence[event.sequence] = nowMs;
    }
  }
  return { streamKey, items: merged, entering, observedAtMsBySequence };
}

export function formatClock(ms: number): string {
  if (!Number.isFinite(ms)) return "";
  const date = new Date(ms);
  return [date.getHours(), date.getMinutes(), date.getSeconds()]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}

function toTimestampMs(value?: number | null): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return value < 1e12 ? value * 1000 : value;
}

export function formatDeepFetchFreshness({
  active,
  lastActivityAt,
  lastStdoutAt,
  heartbeatAt,
  clientLastActivityMs,
  nowMs = Date.now(),
}: {
  active: boolean;
  lastActivityAt?: number | null;
  lastStdoutAt?: number | null;
  heartbeatAt?: number | null;
  clientLastActivityMs?: number | null;
  nowMs?: number;
}): string {
  if (!active) return "";
  const candidates = [
    toTimestampMs(lastActivityAt),
    toTimestampMs(lastStdoutAt),
    toTimestampMs(heartbeatAt),
    typeof clientLastActivityMs === "number" && Number.isFinite(clientLastActivityMs)
      ? clientLastActivityMs
      : null,
  ].filter((value): value is number => value !== null);
  if (!candidates.length) return "";
  const latestMs = Math.max(...candidates);
  const ageSec = Math.max(0, Math.floor((nowMs - latestMs) / 1000));
  const base =
    ageSec < 5
      ? "刚刚更新"
      : ageSec < 60
        ? `${ageSec} 秒前更新`
        : `${Math.floor(ageSec / 60)} 分 ${ageSec % 60} 秒前更新`;
  const heartbeatMs = toTimestampMs(heartbeatAt);
  if (heartbeatMs !== null && Math.max(0, (nowMs - heartbeatMs) / 1000) < 45) {
    return `${base} · 后台运行中`;
  }
  return base;
}

export function deriveCurrentWorkSummary(
  events: DeepFetchActivityEvent[],
  status: string,
  active: boolean,
): string {
  if (status === "accepting") {
    return "正在整理并接纳检索到的文献与全文";
  }
  if (!active) {
    if (status === "succeeded") return "补充检索已完成";
    if (status === "failed") return "补充检索未完成";
    if (status === "cancelled") return "补充检索已取消";
    return events.at(-1)?.label ?? "补充检索已结束";
  }
  const latest = events.at(-1);
  if (!latest) {
    return status === "queued"
      ? "已加入队列，等待启动检索容器"
      : "正在启动检索会话并准备工具";
  }
  if (latest.status === "running") {
    return latest.label;
  }
  if (latest.status === "failed") {
    return `${latest.label}，正在调整策略`;
  }
  return `${latest.label}，正在推进下一步`;
}
