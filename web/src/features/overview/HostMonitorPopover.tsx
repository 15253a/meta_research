import * as React from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  Cpu,
  GripHorizontal,
  RefreshCw,
  Server,
  X,
} from "lucide-react";
import type { HostResourceSample } from "@/hostResourcesTypes";
import { Badge, Button, ProgressBar } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";

export type HostMonitorPopoverProps = {
  open: boolean;
  onClose: () => void;
  sample: HostResourceSample | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
};

type PanelPos = { left: number; top: number };

function clampPos(pos: PanelPos, el: HTMLElement): PanelPos {
  const margin = 12;
  return {
    left: Math.max(
      margin,
      Math.min(pos.left, document.documentElement.clientWidth - el.offsetWidth - margin),
    ),
    top: Math.max(
      margin,
      Math.min(pos.top, window.innerHeight - el.offsetHeight - margin),
    ),
  };
}

function formatPercent(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "缺测";
  return `${Number(value.toFixed(1))}%`;
}

function formatGib(bytes: number): string {
  return Number((bytes / 1024 ** 3).toFixed(1)).toString();
}

function computeRatio(used: number | null | undefined, total: number | null | undefined): number | null {
  if (
    typeof used !== "number" ||
    typeof total !== "number" ||
    !Number.isFinite(used) ||
    !Number.isFinite(total) ||
    total <= 0
  ) {
    return null;
  }
  return (used / total) * 100;
}

function formatPreciseTime(seconds: number): string {
  if (!Number.isFinite(seconds)) return "—";
  return new Date(seconds * 1000).toLocaleTimeString("zh-CN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    fractionalSecondDigits: 3,
  });
}

function formatDateTime(seconds: number): string {
  if (!Number.isFinite(seconds)) return "—";
  return new Date(seconds * 1000).toLocaleString("zh-CN", { hour12: false });
}

/**
 * Draggable non-blocking floating Host Resource Monitor wired to real `/api/v1/runtime/resources`
 * (`HostResourceSample`). Preserves `data-testid="host-cpu"`, `data-testid="host-memory"`,
 * `data-gpu-uuid`, honest loading/unavailable states, and `"刷新资源"` control.
 */
export function HostMonitorPopover({
  open,
  onClose,
  sample,
  loading,
  error,
  onRefresh,
}: HostMonitorPopoverProps) {
  const panelRef = React.useRef<HTMLElement | null>(null);
  const onRefreshRef = React.useRef(onRefresh);
  onRefreshRef.current = onRefresh;
  const loadingRef = React.useRef(loading);
  loadingRef.current = loading;

  const dragRef = React.useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    origLeft: number;
    origTop: number;
  } | null>(null);
  const [position, setPosition] = React.useState<PanelPos | null>(null);
  const [dragging, setDragging] = React.useState(false);

  // Periodic background refresh while open and page is visible.
  React.useEffect(() => {
    if (!open) return;
    const intervalMs = Math.max(
      3_000,
      ((sample?.refresh_interval_seconds ?? 5) || 5) * 1_000,
    );
    const timer = window.setInterval(() => {
      if (!document.hidden && !loadingRef.current) {
        onRefreshRef.current();
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [open, sample?.refresh_interval_seconds]);

  React.useLayoutEffect(() => {
    if (!open || !panelRef.current) return;
    const el = panelRef.current;
    const adjust = () => {
      setPosition((prev) => {
        const next = clampPos(
          prev ?? { left: document.documentElement.clientWidth - (el.offsetWidth || 384) - 20, top: 64 },
          el,
        );
        return prev?.left === next.left && prev?.top === next.top ? prev : next;
      });
    };
    adjust();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(adjust) : null;
    ro?.observe(el);
    window.addEventListener("resize", adjust);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", adjust);
    };
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const cpuUsage = sample?.cpu.status === "ready" ? sample.cpu.utilization_percent : null;
  const memoryUsage =
    sample?.memory.status === "ready"
      ? computeRatio(sample.memory.used_bytes, sample.memory.total_bytes)
      : null;
  const memoryDetail =
    sample?.memory.status === "ready" &&
    sample.memory.used_bytes !== null &&
    sample.memory.total_bytes !== null
      ? `${formatGib(sample.memory.used_bytes)} / ${formatGib(sample.memory.total_bytes)} GiB · 已用 / 总量`
      : "内存采样缺测";

  const handleHeaderPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (
      event.button !== 0 ||
      (event.target as HTMLElement).closest("button") ||
      !panelRef.current
    ) {
      return;
    }
    const rect = panelRef.current.getBoundingClientRect();
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      origLeft: rect.left,
      origTop: rect.top,
    };
    setDragging(true);
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handleHeaderPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const state = dragRef.current;
    if (!state || state.pointerId !== event.pointerId || !panelRef.current) return;
    setPosition(
      clampPos(
        {
          left: state.origLeft + (event.clientX - state.startX),
          top: state.origTop + (event.clientY - state.startY),
        },
        panelRef.current,
      ),
    );
  };

  const handleHeaderPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current || dragRef.current.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    try {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
    } catch {
      /* noop */
    }
  };

  const handleHeaderKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!panelRef.current || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home"].includes(event.key)) {
      return;
    }
    event.preventDefault();
    const rect = panelRef.current.getBoundingClientRect();
    const step = event.shiftKey ? 40 : 16;
    const next =
      event.key === "Home"
        ? { left: document.documentElement.clientWidth - rect.width - 20, top: 64 }
        : {
            left: rect.left + (event.key === "ArrowRight" ? step : event.key === "ArrowLeft" ? -step : 0),
            top: rect.top + (event.key === "ArrowDown" ? step : event.key === "ArrowUp" ? -step : 0),
          };
    setPosition(clampPos(next, panelRef.current));
  };

  const cpuWindowMs =
    sample && Number.isFinite(sample.cpu.sampled_to) && Number.isFinite(sample.cpu.sampled_from)
      ? Math.max(0, Math.round((sample.cpu.sampled_to - sample.cpu.sampled_from) * 1000))
      : null;

  const statusTone = error ? "blocker" : loading ? "running" : sample ? "committed" : "neutral";
  const statusText = error
    ? "资源读取失败"
    : loading
      ? "读取采样…"
      : sample
        ? "采样已更新"
        : "尚未取得采样";

  const panel = (
    <aside
      ref={panelRef}
      id="host-resource-panel"
      role="dialog"
      aria-modal="false"
      aria-label="资源监控"
      data-testid="host-monitor-floating-panel"
      style={
        position
          ? { left: `${position.left}px`, top: `${position.top}px` }
          : { right: "20px", top: "64px" }
      }
      className={cn(
        "fixed z-40 w-[392px] max-w-[calc(100vw-24px)] rounded-[18px] border border-mr-border bg-white/95 shadow-[0_20px_50px_rgba(23,32,51,0.16),0_2px_10px_rgba(23,32,51,0.06)] backdrop-blur-[12px] overflow-hidden",
        dragging && "ring-2 ring-mr-accent/40 select-none",
      )}
    >
      {/* Draggable Title Bar */}
      <div
        role="button"
        tabIndex={0}
        aria-label="移动资源监控面板"
        onPointerDown={handleHeaderPointerDown}
        onPointerMove={handleHeaderPointerMove}
        onPointerUp={handleHeaderPointerUp}
        onPointerCancel={handleHeaderPointerUp}
        onKeyDown={handleHeaderKeyDown}
        className="flex items-center justify-between gap-2 border-b border-mr-divider bg-gradient-to-r from-[#F6F6FD] to-[#FAFBFD] px-3.5 py-2.5 cursor-grab active:cursor-grabbing"
      >
        <div className="flex items-center gap-2 min-w-0">
          <GripHorizontal className="h-4 w-4 text-mr-ink-muted shrink-0" aria-hidden="true" />
          <Activity className="h-4 w-4 text-mr-running-fg shrink-0" aria-hidden="true" />
          <span className="text-[13px] font-semibold text-mr-ink truncate">
            宿主机运行监控
          </span>
          <Badge tone={statusTone} dot className="py-0 shrink-0" role="status">
            {statusText}
          </Badge>
        </div>

        <Button
          variant="ghost"
          size="sm"
          onClick={onClose}
          aria-label="关闭资源监控浮窗"
          className="h-7 w-7 p-0 shrink-0"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>

      {/* Body */}
      <div className="max-h-[calc(100vh-112px)] overflow-y-auto mr-pane-scroll p-3.5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <span className="min-w-0">整机口径 · 包含这台机器上的全部工作</span>
          <Button
            variant="outline"
            size="sm"
            onClick={onRefresh}
            disabled={loading}
            className="h-7 px-2.5 text-[12px] shrink-0"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", loading && "animate-spin")}
              aria-hidden="true"
            />
            <span>刷新资源</span>
          </Button>
        </div>

        {error ? (
          <div
            role="status"
            className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] leading-[1.5] text-mr-caution-fg"
          >
            <div className="font-semibold">{error}</div>
            <div>
              {sample ? "保留上次成功采样，当前状态未知。" : "尚未取得采样，当前状态未知。"}
            </div>
          </div>
        ) : null}

        {sample ? (
          <>
            {/* CPU + RAM 2-Column Summary */}
            <div className="grid grid-cols-2 gap-2.5">
              <article
                data-testid="host-cpu"
                className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/80 p-2.5 space-y-1.5 min-w-0"
              >
                <div className="flex items-baseline justify-between gap-1">
                  <span className="text-[12px] font-medium text-mr-ink-secondary">
                    CPU 处理器
                  </span>
                  <strong className="font-mono text-[14px] font-semibold text-mr-ink mr-tabular">
                    {formatPercent(cpuUsage)}
                  </strong>
                </div>
                <div
                  role="progressbar"
                  aria-label="CPU 整机利用率"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={cpuUsage !== null ? Math.round(cpuUsage) : undefined}
                  className="h-1.5 w-full overflow-hidden rounded-full bg-mr-surface-muted"
                >
                  <span
                    style={{
                      width:
                        cpuUsage !== null
                          ? `${Math.max(0, Math.min(100, cpuUsage))}%`
                          : "0%",
                    }}
                    className="block h-full rounded-full bg-[#5A97F5] transition-[width] duration-300"
                  />
                </div>
                <div className="text-[12px] text-mr-ink-muted">
                  {sample.cpu.status === "ready" ? "整机利用率" : "CPU 采样缺测"}
                </div>
              </article>

              <article
                data-testid="host-memory"
                className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/80 p-2.5 space-y-1.5 min-w-0"
              >
                <div className="flex items-baseline justify-between gap-1">
                  <span className="text-[12px] font-medium text-mr-ink-secondary">
                    内存 RAM
                  </span>
                  <strong className="font-mono text-[14px] font-semibold text-mr-ink mr-tabular">
                    {formatPercent(memoryUsage)}
                  </strong>
                </div>
                <div
                  role="progressbar"
                  aria-label="内存占用"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={memoryUsage !== null ? Math.round(memoryUsage) : undefined}
                  className="h-1.5 w-full overflow-hidden rounded-full bg-mr-surface-muted"
                >
                  <span
                    style={{
                      width:
                        memoryUsage !== null
                          ? `${Math.max(0, Math.min(100, memoryUsage))}%`
                          : "0%",
                    }}
                    className="block h-full rounded-full bg-[#5349D6] transition-[width] duration-300"
                  />
                </div>
                <div className="font-mono text-[12px] text-mr-ink-muted mr-tabular truncate" title={memoryDetail}>
                  {memoryDetail}
                </div>
              </article>
            </div>

            {/* Per-GPU Cards */}
            <div className="space-y-2">
              <div className="flex items-center justify-between text-[12px]">
                <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                  <Cpu className="h-3.5 w-3.5 text-mr-running-fg" aria-hidden="true" />
                  <span>
                    GPU{sample.gpu.status === "ready" ? `（${sample.gpu.devices.length} 块）` : ""}
                  </span>
                </span>
                <span className="text-mr-ink-muted">逐卡显示 · 可拖拽本浮窗</span>
              </div>

              {sample.gpu.status === "no_devices" ? (
                <p className="m-0 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2 text-[12px] text-mr-ink-muted">
                  未检测到 GPU 设备
                </p>
              ) : sample.gpu.status === "unavailable" ? (
                <p className="m-0 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg">
                  GPU 采集不可用 · 缺测
                </p>
              ) : (
                <ul className="m-0 p-0 list-none space-y-2">
                  {sample.gpu.devices.map((gpu, index) => {
                    const vramPct = computeRatio(gpu.memory_used_mib, gpu.memory_total_mib);
                    const vramText =
                      gpu.memory_used_mib === null || gpu.memory_total_mib === null
                        ? "缺测"
                        : `${gpu.memory_used_mib.toLocaleString()} / ${gpu.memory_total_mib.toLocaleString()} MiB`;
                    return (
                      <li
                        key={gpu.uuid}
                        data-gpu-uuid={gpu.uuid}
                        className="rounded-[12px] border border-mr-divider bg-mr-surface p-2.5 space-y-2"
                      >
                        <div className="flex items-center justify-between gap-2 text-[12px]">
                          <span className="font-semibold text-mr-ink truncate">
                            GPU {index + 1} · {gpu.name}
                          </span>
                        </div>

                        <div className="space-y-1.5 mr-tabular">
                          <ProgressBar
                            label="算力利用率"
                            value={gpu.utilization_percent ?? 0}
                            readout={formatPercent(gpu.utilization_percent)}
                            tone="running"
                            size="xs"
                          />
                          <ProgressBar
                            label="显存占用"
                            value={vramPct ?? 0}
                            readout={vramText}
                            tone="accent"
                            size="xs"
                          />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            {/* Collapsed Sampling Details */}
            <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/65 px-2.5 py-2 text-[12px] text-mr-ink-secondary">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                采样详情（主机与数据来源）
              </summary>
              <dl className="m-0 mt-2 space-y-1 border-t border-mr-divider pt-2 font-mono text-[12px] text-mr-ink-muted">
                <div className="flex justify-between gap-2">
                  <dt className="inline-flex items-center gap-1 text-mr-ink-secondary shrink-0">
                    <Server className="h-3 w-3" aria-hidden="true" />
                    主机
                  </dt>
                  <dd className="m-0 truncate">
                    {sample.host.hostname}
                    {error ? " · 上次采样" : ""}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-mr-ink-secondary shrink-0">采样时间</dt>
                  <dd className="m-0 truncate">{formatDateTime(sample.observed_at)}</dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-mr-ink-secondary shrink-0">CPU 采样</dt>
                  <dd className="m-0 text-right">
                    {sample.cpu.source}
                    {cpuWindowMs !== null ? ` · ${cpuWindowMs} ms` : ""}
                    {sample.cpu.reason_code ? ` · ${sample.cpu.reason_code}` : ""}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-mr-ink-secondary shrink-0">CPU 区间</dt>
                  <dd className="m-0 text-right">
                    {formatPreciseTime(sample.cpu.sampled_from)} – {formatPreciseTime(sample.cpu.sampled_to)}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-mr-ink-secondary shrink-0">内存来源</dt>
                  <dd className="m-0 text-right">
                    {sample.memory.source}
                    {sample.memory.reason_code ? ` · ${sample.memory.reason_code}` : ""}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-mr-ink-secondary shrink-0">GPU 来源</dt>
                  <dd className="m-0 text-right">
                    {sample.gpu.source}
                    {sample.gpu.reason_code ? ` · ${sample.gpu.reason_code}` : ""}
                  </dd>
                </div>
                {sample.gpu.devices.map((g, idx) => (
                  <div key={g.uuid} className="flex justify-between gap-2">
                    <dt className="text-mr-ink-secondary shrink-0">GPU {idx + 1} 标识</dt>
                    <dd className="m-0 truncate">
                      {g.uuid}
                      {g.reason_code ? ` · ${g.reason_code}` : ""}
                    </dd>
                  </div>
                ))}
              </dl>
            </details>
          </>
        ) : !error ? (
          <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/70 p-4 text-center text-[13px] text-mr-ink-muted">
            {loading ? "正在读取宿主机资源采样…" : "尚未取得采样"}
          </div>
        ) : null}
      </div>
    </aside>
  );

  return typeof document !== "undefined" ? createPortal(panel, document.body) : panel;
}
