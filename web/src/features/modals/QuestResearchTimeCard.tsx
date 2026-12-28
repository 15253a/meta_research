import * as React from "react";
import { Clock, RefreshCw } from "lucide-react";
import {
  fetchQuestResearchTime,
  type QuestResearchTime as QuestResearchTimeSnapshot,
} from "@/api";
import { Badge, Button, ProgressBar } from "@/design-system/ui";
import { TechnicalDetailsFold } from "@/design-system/mr";

export function formatResearchDurationHours(seconds: number): string {
  return `${Number((seconds / 3600).toFixed(2))} 小时`;
}

export type QuestResearchTimeCardProps = {
  questRef: string | null;
  refreshKey?: string;
  onObserved?: (snapshot: QuestResearchTimeSnapshot) => void;
  className?: string;
};

export function QuestResearchTimeCard({
  questRef,
  refreshKey = "",
  onObserved,
  className,
}: QuestResearchTimeCardProps) {
  const [snapshot, setSnapshot] = React.useState<QuestResearchTimeSnapshot | null>(null);
  const [error, setError] = React.useState(false);
  const [refreshTick, setRefreshTick] = React.useState(0);
  const onObservedRef = React.useRef(onObserved);
  onObservedRef.current = onObserved;

  React.useEffect(() => {
    if (!questRef || questRef.startsWith("initialization:")) {
      setSnapshot(null);
      return;
    }
    let alive = true;
    let reading = false;
    const controller = new AbortController();
    setSnapshot(null);

    const read = async () => {
      if (reading) return;
      reading = true;
      try {
        const next = await fetchQuestResearchTime(questRef, controller.signal);
        if (next.quest_ref !== questRef || !Number.isFinite(next.observed_at)) {
          throw new Error("research_time_invalid");
        }
        if (alive) {
          setSnapshot(next);
          setError(false);
          onObservedRef.current?.(next);
        }
      } catch {
        if (alive && !controller.signal.aborted) {
          setError(true);
        }
      } finally {
        reading = false;
      }
    };

    void read();
    const timer = window.setInterval(() => {
      void read();
    }, 15_000);
    return () => {
      alive = false;
      controller.abort();
      window.clearInterval(timer);
    };
  }, [questRef, refreshKey, refreshTick]);

  if (!questRef || questRef.startsWith("initialization:")) return null;

  const statusNote = !snapshot
    ? ""
    : snapshot.status === "paused"
      ? "人工暂停中，暂停期间不计时。"
      : snapshot.status === "stopped"
        ? "服务已停止，停机期间不计时。"
        : snapshot.status === "not_started"
          ? "正式研究尚未开始。"
          : snapshot.status === "completed"
            ? "本项研究已结束计时。"
            : "等待回应期间继续计时；人工暂停和服务停机不计时。";

  const usedPct =
    snapshot &&
    snapshot.approved_seconds &&
    snapshot.approved_seconds > 0 &&
    snapshot.accuracy === "exact" &&
    snapshot.used_seconds !== null
      ? Math.min(100, (snapshot.used_seconds / snapshot.approved_seconds) * 100)
      : null;

  return (
    <section
      aria-label="研究时间"
      className={
        className ??
        "rounded-[14px] border border-mr-border bg-mr-surface-subtle/65 p-4 space-y-2.5 text-[12px]"
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-[13px] text-mr-ink">
          <Clock className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
          <span>研究时间（软预算参考）</span>
        </div>
        {snapshot ? (
          <Badge
            tone={
              snapshot.overrun_seconds && snapshot.overrun_seconds > 0
                ? "caution"
                : snapshot.budget_kind === "unlimited"
                  ? "neutral"
                  : "accent"
            }
          >
            {snapshot.budget_kind === "unlimited"
              ? "未设建议总时长"
              : snapshot.accuracy === "unknown"
                ? "余量待核定"
                : `余量 ${formatResearchDurationHours(snapshot.remaining_seconds ?? 0)}`}
          </Badge>
        ) : null}
      </div>

      {snapshot ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-baseline justify-between gap-2 text-[13px] text-mr-ink mr-tabular">
            <span className="font-semibold">
              {snapshot.approved_seconds == null
                ? "规划预算：未设建议总时长"
                : `建议总时长 ${formatResearchDurationHours(snapshot.approved_seconds)}`}
            </span>
            <span className="font-mono text-[12px] text-mr-ink-secondary">
              {snapshot.accuracy === "exact"
                ? `已用 ${formatResearchDurationHours(snapshot.used_seconds ?? 0)}`
                : `已确认用量 ${formatResearchDurationHours(snapshot.confirmed_used_seconds)}`}
              {snapshot.overrun_seconds != null && snapshot.overrun_seconds > 0
                ? ` · 超出建议 ${formatResearchDurationHours(snapshot.overrun_seconds)}`
                : ""}
            </span>
          </div>

          {usedPct !== null ? (
            <ProgressBar
              label="建议时长参考进度"
              value={usedPct}
              tone={
                snapshot.overrun_seconds && snapshot.overrun_seconds > 0
                  ? "caution"
                  : "accent"
              }
              size="sm"
            />
          ) : null}

          <p className="m-0 leading-[1.55] text-mr-ink-secondary">
            时间预算仅用于规划。超出或暂不能准确核定时，按研究价值调整安排，绝不自动停止或强杀任务。{statusNote}
          </p>

          {snapshot.accuracy === "unknown" ? (
            <p className="m-0 rounded-[9px] border border-mr-caution-border bg-mr-caution-bg px-3 py-1.5 text-mr-caution-fg">
              有缺少计时依据的区间，已确认用量仍保留；需明确校正依据后才能给出准确余额。
            </p>
          ) : null}

          {snapshot.measurement_basis === "human_confirmation" ? (
            <p className="m-0 text-mr-ink-secondary">
              当前余额包含人类明确确认的校正；原已确认用量和缺证记录保留在计时依据中。
            </p>
          ) : null}

          <TechnicalDetailsFold
            label="计时依据与观察时间"
            fields={[
              {
                label: "观察时间",
                value: new Date(snapshot.observed_at * 1000).toLocaleString("zh-CN"),
              },
              { label: "预算修订", value: snapshot.budget_revision },
              {
                label: "计时说明",
                value: "同一 Quest 共用一条时间轴，并行工作只计一次，开始下一轮不会重置。",
              },
            ]}
            payload={
              snapshot.unknown_intervals.length > 0 ||
              (snapshot.accounting_corrections?.length ?? 0) > 0
                ? {
                    unknown_intervals: snapshot.unknown_intervals,
                    accounting_corrections: snapshot.accounting_corrections ?? [],
                  }
                : undefined
            }
          />
        </div>
      ) : !error ? (
        <p className="m-0 text-mr-ink-muted" role="status">
          正在读取当前研究时间…
        </p>
      ) : null}

      {error ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-mr-caution-fg"
        >
          <span>
            当前时间读取失败{snapshot ? "，以上为上次观测" : ""}。
          </span>
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2.5 text-[12px]"
            onClick={() => setRefreshTick((v) => v + 1)}
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>重新读取时间</span>
          </Button>
        </div>
      ) : null}
    </section>
  );
}
