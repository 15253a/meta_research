import * as React from "react";
import {
  Activity,
  Cpu,
  GripHorizontal,
  RefreshCw,
  Server,
  X,
} from "lucide-react";
import { Badge, Button, ProgressBar } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";

export type HostMonitorSample = {
  hostname: string;
  observedAtLabel: string;
  cpuPercent: number;
  cpuWindowMs: number;
  cpuSource: string;
  memoryUsedGib: number;
  memoryTotalGib: number;
  memorySource: string;
  gpuSource: string;
  gpus: Array<{
    index: number;
    name: string;
    uuid: string;
    utilizationPercent: number;
    memoryUsedMib: number;
    memoryTotalMib: number;
  }>;
};

export const INITIAL_HOST_SAMPLE: HostMonitorSample = {
  hostname: "a100-research-node-02",
  observedAtLabel: "18:24:12",
  cpuPercent: 38.2,
  cpuWindowMs: 1000,
  cpuSource: "procfs (/proc/stat)",
  memoryUsedGib: 106.2,
  memoryTotalGib: 256.0,
  memorySource: "procfs (/proc/meminfo)",
  gpuSource: "pynvml (NVML)",
  gpus: [
    {
      index: 1,
      name: "NVIDIA A100-SXM4-80GB",
      uuid: "GPU-9b4a2e11-440c-a100-0001",
      utilizationPercent: 43.0,
      memoryUsedMib: 35020,
      memoryTotalMib: 81920,
    },
    {
      index: 2,
      name: "NVIDIA A100-SXM4-80GB",
      uuid: "GPU-9b4a2e11-440c-a100-0002",
      utilizationPercent: 12.0,
      memoryUsedMib: 4860,
      memoryTotalMib: 81920,
    },
  ],
};

type PanelPos = { left: number; top: number };

function clampPos(pos: PanelPos, el: HTMLElement): PanelPos {
  const margin = 12;
  return {
    left: Math.max(
      margin,
      Math.min(pos.left, window.innerWidth - el.offsetWidth - margin),
    ),
    top: Math.max(
      margin,
      Math.min(pos.top, window.innerHeight - el.offsetHeight - margin),
    ),
  };
}

/**
 * Non-blocking draggable floating Host Resource Monitor (aligned with `HostResources.tsx`
 * `/api/v1/runtime/resources` contract). Stays lightweight & floating so the PI can watch
 * CPU/RAM/per-GPU utilization right alongside live streams and program logs without modal dimming.
 */
export function HostMonitorPopover({
  open,
  onClose,
  sample,
  refreshing,
  onRefresh,
}: {
  open: boolean;
  onClose: () => void;
  sample: HostMonitorSample;
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const panelRef = React.useRef<HTMLElement | null>(null);
  const dragRef = React.useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    origLeft: number;
    origTop: number;
  } | null>(null);
  const [position, setPosition] = React.useState<PanelPos | null>(null);
  const [dragging, setDragging] = React.useState(false);

  React.useLayoutEffect(() => {
    if (!open || !panelRef.current) return;
    if (position === null) {
      const width = panelRef.current.offsetWidth || 384;
      setPosition(clampPos({ left: window.innerWidth - width - 20, top: 64 }, panelRef.current));
    } else {
      setPosition((prev) => (prev && panelRef.current ? clampPos(prev, panelRef.current) : prev));
    }
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    const onResize = () => {
      if (panelRef.current) {
        setPosition((prev) =>
          prev && panelRef.current ? clampPos(prev, panelRef.current) : prev,
        );
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open, onClose]);

  if (!open) return null;

  const memPct = Number(
    ((sample.memoryUsedGib / Math.max(sample.memoryTotalGib, 1)) * 100).toFixed(1),
  );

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
    const next = clampPos(
      {
        left: state.origLeft + (event.clientX - state.startX),
        top: state.origTop + (event.clientY - state.startY),
      },
      panelRef.current,
    );
    setPosition(next);
  };

  const handleHeaderPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current || dragRef.current.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* noop */
    }
  };

  return (
    <aside
      ref={panelRef}
      role="dialog"
      aria-modal="false"
      aria-label="宿主机运行监控浮窗"
      data-testid="host-monitor-floating-panel"
      style={
        position
          ? { left: `${position.left}px`, top: `${position.top}px` }
          : { right: "20px", top: "64px" }
      }
      className={cn(
        "fixed z-40 w-[384px] max-w-[calc(100vw-24px)] rounded-[18px] border border-mr-border bg-white/95 shadow-[0_20px_50px_rgba(23,32,51,0.16),0_2px_10px_rgba(23,32,51,0.06)] backdrop-blur-[12px] overflow-hidden",
        dragging && "ring-2 ring-mr-accent/40 select-none",
      )}
    >
      {/* Draggable Title Bar */}
      <div
        onPointerDown={handleHeaderPointerDown}
        onPointerMove={handleHeaderPointerMove}
        onPointerUp={handleHeaderPointerUp}
        className="flex items-center justify-between gap-2 border-b border-mr-divider bg-gradient-to-r from-[#F6F6FD] to-[#FAFBFD] px-3.5 py-2.5 cursor-grab active:cursor-grabbing"
      >
        <div className="flex items-center gap-2 min-w-0">
          <GripHorizontal
            className="h-4 w-4 text-mr-ink-muted shrink-0"
            aria-hidden="true"
          />
          <Activity
            className="h-4 w-4 text-mr-running-fg shrink-0"
            aria-hidden="true"
          />
          <span className="text-[13px] font-semibold text-mr-ink truncate">
            宿主机运行监控
          </span>
          <Badge tone="committed" dot className="py-0">
            {refreshing ? "采样中" : "已更新"}
          </Badge>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <Button
            variant="ghost"
            size="sm"
            onClick={onRefresh}
            disabled={refreshing}
            aria-label="刷新资源采样"
            title="立即刷新资源采样"
            className="h-7 w-7 p-0"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", refreshing && "animate-spin")}
              aria-hidden="true"
            />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onClose}
            aria-label="关闭运行监控浮窗"
            className="h-7 w-7 p-0"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
      </div>

      {/* Compact Non-Blocking Readout Body */}
      <div className="max-h-[calc(100vh-112px)] overflow-y-auto mr-pane-scroll p-3.5 space-y-3">
        <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
          <span>整机口径 · 包含这台机器上的全部工作</span>
          <span className="font-mono mr-tabular shrink-0">
            {sample.observedAtLabel}
          </span>
        </div>

        {/* CPU + RAM 2-Column Summary */}
        <div className="grid grid-cols-2 gap-2.5">
          <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/80 p-2.5 space-y-1.5">
            <div className="flex items-baseline justify-between gap-1">
              <span className="text-[12px] font-medium text-mr-ink-secondary">
                CPU 处理器
              </span>
              <strong className="font-mono text-[14px] font-semibold text-mr-ink mr-tabular">
                {sample.cpuPercent.toFixed(1)}%
              </strong>
            </div>
            <div
              role="progressbar"
              aria-label="CPU 整机利用率"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(sample.cpuPercent)}
              className="h-1.5 w-full overflow-hidden rounded-full bg-mr-surface-muted"
            >
              <span
                style={{ width: `${Math.max(0, Math.min(100, sample.cpuPercent))}%` }}
                className="block h-full rounded-full bg-[#5A97F5] transition-[width] duration-300"
              />
            </div>
            <div className="text-[12px] text-mr-ink-muted">整机利用率</div>
          </div>

          <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/80 p-2.5 space-y-1.5">
            <div className="flex items-baseline justify-between gap-1">
              <span className="text-[12px] font-medium text-mr-ink-secondary">
                内存 RAM
              </span>
              <strong className="font-mono text-[14px] font-semibold text-mr-ink mr-tabular">
                {memPct}%
              </strong>
            </div>
            <div
              role="progressbar"
              aria-label="内存占用"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(memPct)}
              className="h-1.5 w-full overflow-hidden rounded-full bg-mr-surface-muted"
            >
              <span
                style={{ width: `${Math.max(0, Math.min(100, memPct))}%` }}
                className="block h-full rounded-full bg-[#5349D6] transition-[width] duration-300"
              />
            </div>
            <div className="font-mono text-[12px] text-mr-ink-muted mr-tabular truncate">
              {sample.memoryUsedGib.toFixed(1)} / {sample.memoryTotalGib.toFixed(1)} GiB
            </div>
          </div>
        </div>

        {/* Per-GPU Cards */}
        <div className="space-y-2">
          <div className="flex items-center justify-between text-[12px]">
            <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
              <Cpu className="h-3.5 w-3.5 text-mr-running-fg" aria-hidden="true" />
              <span>GPU（{sample.gpus.length} 块）</span>
            </span>
            <span className="text-mr-ink-muted">逐卡显示 · 可拖拽本浮窗</span>
          </div>

          <div className="space-y-2">
            {sample.gpus.map((gpu) => {
              const vramPct = Number(
                ((gpu.memoryUsedMib / Math.max(gpu.memoryTotalMib, 1)) * 100).toFixed(1),
              );
              return (
                <div
                  key={gpu.uuid}
                  className="rounded-[12px] border border-mr-divider bg-mr-surface p-2.5 space-y-2"
                >
                  <div className="flex items-center justify-between gap-2 text-[12px]">
                    <span className="font-semibold text-mr-ink truncate">
                      GPU {gpu.index} · {gpu.name}
                    </span>
                  </div>

                  <div className="space-y-1.5 mr-tabular">
                    <ProgressBar
                      label="算力利用率"
                      value={gpu.utilizationPercent}
                      readout={`${gpu.utilizationPercent.toFixed(1)}%`}
                      tone="running"
                      size="xs"
                    />
                    <ProgressBar
                      label="显存占用"
                      value={vramPct}
                      readout={`${gpu.memoryUsedMib.toLocaleString()} / ${gpu.memoryTotalMib.toLocaleString()} MiB`}
                      tone="accent"
                      size="xs"
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Collapsed Sampling Details */}
        <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/65 px-2.5 py-2 text-[12px] text-mr-ink-secondary">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            采样详情（主机与数据来源）
          </summary>
          <dl className="m-0 mt-2 space-y-1 border-t border-mr-divider pt-2 font-mono text-[12px] text-mr-ink-muted">
            <div className="flex justify-between gap-2">
              <dt className="inline-flex items-center gap-1 text-mr-ink-secondary">
                <Server className="h-3 w-3" aria-hidden="true" />
                主机
              </dt>
              <dd className="m-0 truncate">{sample.hostname}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-mr-ink-secondary">CPU 采样</dt>
              <dd className="m-0">
                {sample.cpuSource} · {sample.cpuWindowMs} ms
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-mr-ink-secondary">内存来源</dt>
              <dd className="m-0">{sample.memorySource}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-mr-ink-secondary">GPU 来源</dt>
              <dd className="m-0">{sample.gpuSource}</dd>
            </div>
            {sample.gpus.map((g) => (
              <div key={g.uuid} className="flex justify-between gap-2">
                <dt className="text-mr-ink-secondary shrink-0">GPU {g.index} UUID</dt>
                <dd className="m-0 truncate">{g.uuid}</dd>
              </div>
            ))}
          </dl>
        </details>
      </div>
    </aside>
  );
}
