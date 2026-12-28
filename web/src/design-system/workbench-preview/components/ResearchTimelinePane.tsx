import * as React from "react";
import {
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Crosshair,
  FileText,
  History,
  Info,
  PanelLeftClose,
  Sparkles,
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
  BUNDLE_ESCALATION_TONE,
  BundleDistributionBar,
  describeEscalationKind,
  ExactMetricsTable,
  formatBundleCountParts,
  MetaTrace,
  STAGE_META,
  SUMMARY_KIND_META,
  TARGET_STATUS_META,
  type StageKey,
  type SummaryKind,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type {
  HistoricalQuestSummary,
  PreviewCycleNodeData,
  PreviewQuestionNodeData,
  PreviewStageNodeData,
  PreviewTimelineTarget,
  TargetSignalAnchor,
} from "../scenarios";

export type ResearchTimelinePaneProps = {
  scenarioKey: string;
  questRef: string;
  historicalQuests: readonly HistoricalQuestSummary[];
  questions: readonly PreviewQuestionNodeData[];
  selectedSessionRef: string;
  onSelectSession: (sessionRef: string, stage: StageKey) => void;
  onReturnToCurrent: () => void;
  onInspectStageResult: (stageData: PreviewStageNodeData) => void;
  onOpenAssetLink: (kind: "note" | "result", href: string) => void;
  onOpenHumanRequest?: (requestRef: string) => void;
  onHidePane: () => void;
};

function renderSummaryKindTag(
  summaryKind: SummaryKind | undefined,
  reassessmentPending?: boolean,
) {
  const kind: SummaryKind = summaryKind ?? "process";
  const meta = SUMMARY_KIND_META[kind];
  if (reassessmentPending) {
    return (
      <span className="inline-flex items-center rounded-full border border-mr-caution-border bg-mr-caution-bg/70 px-2 py-0 text-[12px] leading-[1.45] font-medium text-mr-caution-fg">
        {kind === "accepted_conclusion"
          ? "历史结论 · 重评中"
          : `${meta.label} · 重评中`}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full border border-mr-divider bg-mr-surface-subtle px-2 py-0 text-[12px] leading-[1.45] font-medium text-mr-ink-muted">
      {meta.label}
    </span>
  );
}

function stageStatusShortText(status: PreviewStageNodeData["status"]): string {
  switch (status) {
    case "running":
      return "推进中";
    case "active":
      return "当前";
    case "completed":
      return "已完成";
    case "skipped":
      return "已跳过";
    case "blocked":
      return "受阻";
    default:
      return "待进入";
  }
}

function anchorRowStyles(kind: TargetSignalAnchor["kind"]): {
  rowBg: string;
  labelColor: string;
} {
  // Unified quiet paper surface for all anchors; only the subtle leading label carries calm semantic tint (barrier & pending NEVER red).
  switch (kind) {
    case "discovery":
      return {
        rowBg: "bg-mr-surface-subtle/65 hover:bg-mr-surface-muted/75 border-mr-divider",
        labelColor: "text-mr-accent-fg-soft",
      };
    case "barrier":
      return {
        rowBg: "bg-mr-surface-subtle/65 hover:bg-mr-surface-muted/75 border-mr-divider",
        labelColor: "text-mr-barrier-fg",
      };
    case "pending":
      return {
        rowBg: "bg-mr-surface-subtle/65 hover:bg-mr-surface-muted/75 border-mr-divider",
        labelColor: "text-mr-pending-fg",
      };
    case "blocker":
      return {
        rowBg: "bg-mr-blocker-bg/45 hover:bg-mr-blocker-bg/75 border-mr-blocker-border/70",
        labelColor: "text-mr-blocker-fg",
      };
  }
}

/** Inline expanded evidence panel for a Target — decouples pure qualitative notes/links from metricsRows.length. */
function TargetInlineEvidence({
  target,
  selected,
  onSelectSession,
  onOpenAssetLink,
  onOpenHumanRequest,
}: {
  target: PreviewTimelineTarget;
  selected: boolean;
  onSelectSession: (sessionRef: string, stage: StageKey) => void;
  onOpenAssetLink: (kind: "note" | "result", href: string) => void;
  onOpenHumanRequest?: (requestRef: string) => void;
}) {
  const tMeta = TARGET_STATUS_META[target.canonicalStatus];
  const hasMetricsOrFiles =
    (target.metricsRows && target.metricsRows.length > 0) ||
    Boolean(target.researchNoteExcerpt) ||
    Boolean(target.researchNoteHref) ||
    Boolean(target.resultAssetHref);

  return (
    <div
      data-timeline-target-evidence={target.targetRef}
      style={{ borderLeftColor: tMeta.barColor }}
      className={cn(
        "mt-1.5 border-l-2 pl-2.5 py-1.5 space-y-2 rounded-r-[8px] min-w-0",
        selected ? "bg-mr-accent-soft/30" : "bg-mr-surface-subtle/70",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <button
          type="button"
          onClick={() => onSelectSession(target.sessionRef, "bundle")}
          title="点击在中栏查看该工作项完整执行过程"
          className="text-left text-[12px] font-semibold text-mr-ink hover:text-mr-accent-fg-soft cursor-pointer truncate min-w-0 flex-1"
        >
          {target.label}
        </button>
        <Badge tone={tMeta.tone} dot className="shrink-0">
          {target.statusLabel ?? tMeta.label}
        </Badge>
      </div>

      {target.summary ? (
        <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
          {target.summary}
        </p>
      ) : null}

      {target.barrierOrBlockerReason ? (
        <div
          className={cn(
            "rounded-r-[7px] border-l-2 px-2.5 py-1.5 text-[12px] leading-[1.5]",
            target.canonicalStatus === "semantic_barrier"
              ? "border-l-mr-barrier-fg bg-mr-barrier-bg/75 text-mr-barrier-fg"
              : target.canonicalStatus === "pending"
                ? "border-l-mr-pending-fg bg-mr-pending-bg/75 text-mr-pending-fg"
                : target.canonicalStatus === "technical_blocker"
                  ? "border-l-mr-blocker-fg bg-mr-blocker-bg/85 text-mr-blocker-fg"
                  : "border-l-mr-border-strong bg-mr-surface text-mr-ink-secondary",
          )}
        >
          <span className="inline-flex items-center gap-1 font-semibold mr-1">
            <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {target.canonicalStatus === "semantic_barrier"
              ? "科学障碍（非故障）："
              : target.canonicalStatus === "pending"
                ? "等待条件："
                : "受阻说明："}
          </span>
          <span>{target.barrierOrBlockerReason}</span>
        </div>
      ) : null}

      {target.signalAnchor?.opensHumanRequestRef && onOpenHumanRequest ? (
        <div>
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              onOpenHumanRequest(target.signalAnchor!.opensHumanRequestRef!)
            }
            className="h-7 px-2.5"
          >
            <span>打开授权审阅弹窗</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {/* Decoupled: renders metrics table when present AND ALWAYS renders qualitative notes & asset links */}
      {hasMetricsOrFiles ? (
        <ExactMetricsTable
          embedded
          rows={target.metricsRows ?? []}
          totalRows={target.metricsRowsTotal}
          truncated={target.metricsRowsTruncated}
          researchNoteExcerpt={target.researchNoteExcerpt}
          researchNoteHref={target.researchNoteHref}
          resultAssetHref={target.resultAssetHref}
          onOpenLink={onOpenAssetLink}
        />
      ) : null}
    </div>
  );
}

/**
 * Chronological Spine Research Timeline (C1 -> C2) designed for PI "30-second strategic story +
 * zero-friction orthogonal drill-down":
 * - Single 2px continuous vertical spine with clear Cycle & Stage nodes
 * - Historical cycles folded by default with 2-3 lines of strategic verdict & pivot rationale visible
 * - Current cycle expanded showing all 4 stages' 1-paragraph Recorder narratives up front
 * - Bundle highlights 1-line clickable signal anchors (discovery / barrier / pending) + 1-line task overview
 * - 3 strictly orthogonal interactions: triangle/anchor expands locally | 结果 opens formal dialog | title syncs live stream
 */
export function ResearchTimelinePane({
  scenarioKey,
  questRef,
  historicalQuests,
  questions,
  selectedSessionRef,
  onSelectSession,
  onReturnToCurrent,
  onInspectStageResult,
  onOpenAssetLink,
  onOpenHumanRequest,
  onHidePane,
}: ResearchTimelinePaneProps) {
  const [selectedQuestRef, setSelectedQuestRef] = React.useState(questRef);
  const [milestonesOnly, setMilestonesOnly] = React.useState(false);

  // Persistent local expansion states — initialized ONLY when scenarioKey or questRef genuinely changes
  const [openCycles, setOpenCycles] = React.useState<Record<string, boolean>>({});
  const [openStageDetails, setOpenStageDetails] = React.useState<Record<string, boolean>>({});
  const [openBundleTasks, setOpenBundleTasks] = React.useState<Record<string, boolean>>({});
  const [openAnchorTargets, setOpenAnchorTargets] = React.useState<Record<string, boolean>>({});
  const [openListTargets, setOpenListTargets] = React.useState<Record<string, boolean>>({});

  const initKeyRef = React.useRef<string>("");
  const currentCycleAnchorRef = React.useRef<HTMLDivElement | null>(null);

  React.useEffect(() => {
    const compositeKey = `${scenarioKey}::${questRef}`;
    if (initKeyRef.current === compositeKey) return;
    initKeyRef.current = compositeKey;

    setSelectedQuestRef(questRef);
    setMilestonesOnly(false);

    const nextCycles: Record<string, boolean> = {};
    for (const q of questions) {
      for (const c of q.cycles) {
        nextCycles[c.cycleRef] = c.defaultOpen;
      }
    }
    setOpenCycles(nextCycles);
    setOpenStageDetails({});
    setOpenBundleTasks({});
    setOpenAnchorTargets({});
    setOpenListTargets({});
  }, [scenarioKey, questRef, questions]);

  const viewingHistoricalQuest =
    Boolean(selectedQuestRef) && selectedQuestRef !== questRef;
  const activeHistoricalQuest = historicalQuests.find(
    (q) => q.questRef === selectedQuestRef,
  );

  const handleLocateCurrent = () => {
    setSelectedQuestRef(questRef);
    setMilestonesOnly(false);
    // Ensure current cycle is expanded without wiping other user expansions
    const q0 = questions[0];
    const currentCycle = q0?.cycles[q0.cycles.length - 1];
    if (currentCycle) {
      setOpenCycles((prev) => ({ ...prev, [currentCycle.cycleRef]: true }));
    }
    onReturnToCurrent();
    window.requestAnimationFrame(() => {
      currentCycleAnchorRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    });
  };

  const renderStageNode = (
    cycle: PreviewCycleNodeData,
    stageData: PreviewStageNodeData,
    isLastStageInCycle: boolean,
  ) => {
    const stageKey = `${cycle.cycleRef}:${stageData.stage}`;
    const meta = STAGE_META[stageData.stage];
    const sNode = stageData.recorderNode;
    const isSelected = selectedSessionRef === stageData.sessionRef;
    const detailOpen = Boolean(openStageDetails[stageKey]);
    const bundleTasksOpen = Boolean(openBundleTasks[stageKey]);
    const hasFormalResult =
      stageData.status === "completed" ||
      stageData.status === "active" ||
      stageData.status === "running" ||
      stageData.status === "blocked";

    // Filter mode: when "只看 ★ 重要发现" is active, only show stages with milestone or discovery anchor
    const discoveryTargets = (stageData.targets ?? []).filter(
      (t) => t.signalAnchor?.kind === "discovery",
    );
    const hasMilestoneContent =
      Boolean(sNode.milestone) || discoveryTargets.length > 0;
    if (milestonesOnly && !hasMilestoneContent) {
      return null;
    }

    const targets = stageData.targets ?? [];
    const signalTargets = milestonesOnly
      ? discoveryTargets
      : targets.filter((t) => Boolean(t.signalAnchor));

    const summaryCountParts = stageData.bundleSummary
      ? formatBundleCountParts(stageData.bundleSummary.counts)
      : [];

    const stageDotStyle = (): React.ReactNode => {
      if (stageData.status === "running") {
        return (
          <span
            aria-hidden="true"
            className="absolute -left-[22px] top-[7px] h-2.5 w-2.5 rounded-full bg-mr-accent ring-4 ring-mr-accent-soft"
          />
        );
      }
      if (stageData.status === "blocked") {
        return (
          <span
            aria-hidden="true"
            className="absolute -left-[22px] top-[7px] h-2.5 w-2.5 rounded-full bg-[#9E2F2B] ring-4 ring-mr-blocker-bg"
          />
        );
      }
      if (stageData.status === "completed" || stageData.status === "active") {
        return (
          <span
            aria-hidden="true"
            className="absolute -left-[21px] top-[8px] h-2 w-2 rounded-full bg-[#525E75] ring-3 ring-mr-surface"
          />
        );
      }
      if (stageData.status === "skipped") {
        return (
          <span
            aria-hidden="true"
            className="absolute -left-[21px] top-[8px] h-2 w-2 rounded-full bg-mr-border-strong ring-3 ring-mr-surface"
          />
        );
      }
      return (
        <span
          aria-hidden="true"
          className="absolute -left-[21px] top-[8px] h-2 w-2 rounded-full border-[1.5px] border-mr-border-strong bg-mr-surface"
        />
      );
    };

    return (
      <div
        key={stageKey}
        data-timeline-level="stage"
        data-timeline-stage={stageData.stage}
        className={cn(
          "relative space-y-1.5 min-w-0",
          !isLastStageInCycle && "pb-3.5",
        )}
      >
        {stageDotStyle()}

        {/* Stage Header Row: Understated metadata header so the narrative explanation below owns visual focus */}
        <div
          className={cn(
            "flex items-center justify-between gap-1.5 rounded-[7px] px-1.5 py-0.5 -ml-1.5 transition-colors min-w-0",
            isSelected ? "bg-mr-surface-muted/80" : "hover:bg-mr-surface-subtle",
          )}
        >
          <button
            type="button"
            onClick={() => onSelectSession(stageData.sessionRef, stageData.stage)}
            title={`点击在中栏查看 C${cycle.ordinal} ${meta.englishName} 会话过程`}
            className="flex flex-1 items-center gap-1.5 min-w-0 text-left cursor-pointer"
          >
            <span className="font-mono text-[12px] font-medium text-mr-ink-muted shrink-0">
              {meta.index}
            </span>
            <span
              className={cn(
                "text-[12px] font-semibold truncate",
                stageData.status === "idle"
                  ? "text-mr-ink-muted"
                  : isSelected || stageData.status === "running"
                    ? "text-mr-ink"
                    : "text-mr-ink-secondary",
              )}
            >
              {meta.englishName} · {meta.label}
            </span>
            <span
              className={cn(
                "text-[12px] shrink-0",
                stageData.status === "running"
                  ? "font-semibold text-mr-accent-fg-soft"
                  : stageData.status === "blocked"
                    ? "font-semibold text-mr-blocker-fg"
                    : "text-mr-ink-muted",
              )}
            >
              {stageStatusShortText(stageData.status)}
            </span>
            {sNode.milestone ? (
              <span
                title="阶段里程碑发现"
                className="text-[12px] font-semibold text-mr-accent-fg-soft shrink-0"
              >
                ★
              </span>
            ) : null}
          </button>

          {hasFormalResult ? (
            <button
              type="button"
              onClick={() => onInspectStageResult(stageData)}
              aria-label={`查看 C${cycle.ordinal} ${meta.label} 正式结果`}
              title={`查看正式接纳产物（${meta.label}）`}
              className="inline-flex items-center gap-1 rounded-[7px] px-1.5 py-0.5 text-[12px] font-medium text-mr-ink-muted hover:bg-mr-surface hover:text-mr-ink transition-colors cursor-pointer shrink-0"
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>结果</span>
            </button>
          ) : null}
        </div>

        {/* PRIMARY FOCUS: Clear, high-contrast 1-paragraph human narrative explaining what this stage did */}
        {sNode.summary ? (
          <p
            className={cn(
              "m-0 leading-[1.68]",
              stageData.status === "idle"
                ? "text-[13px] text-mr-ink-muted"
                : "text-[14px] text-mr-ink",
            )}
          >
            {sNode.summary}
          </p>
        ) : null}

        {/* Stage 01 Idea: Compact folded details toggle */}
        {stageData.stage === "idea" && stageData.idea ? (
          <div className="pt-0.5">
            <button
              type="button"
              onClick={() =>
                setOpenStageDetails((prev) => ({
                  ...prev,
                  [stageKey]: !detailOpen,
                }))
              }
              aria-expanded={detailOpen}
              className="inline-flex items-center gap-1 text-[12px] font-medium text-mr-ink-muted hover:text-mr-accent-fg-soft cursor-pointer"
            >
              {detailOpen ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>候选路线细节（{stageData.idea.candidates.length}）</span>
            </button>
            {detailOpen ? (
              <ul className="mt-1.5 mb-0 pl-4 list-disc space-y-1 text-[12px] leading-[1.55] text-mr-ink-secondary">
                {stageData.idea.candidates.map((c, idx) => (
                  <li key={c.key ?? idx}>
                    <strong className="font-medium text-mr-ink">{c.title}</strong>
                    {c.unknowns ? (
                      <span className="text-mr-ink-muted"> — 未知：{c.unknowns}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        {/* Stage 02 Plan: Compact folded details toggle */}
        {stageData.stage === "plan" && stageData.plan ? (
          <div className="pt-0.5">
            <button
              type="button"
              onClick={() =>
                setOpenStageDetails((prev) => ({
                  ...prev,
                  [stageKey]: !detailOpen,
                }))
              }
              aria-expanded={detailOpen}
              className="inline-flex items-center gap-1 text-[12px] font-medium text-mr-ink-muted hover:text-mr-accent-fg-soft cursor-pointer"
            >
              {detailOpen ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>
                验证义务与工作包细节（{stageData.plan.work_briefs.length}）
              </span>
            </button>
            {detailOpen ? (
              <div className="mt-1.5 space-y-1.5 text-[12px] leading-[1.55] text-mr-ink-secondary">
                {stageData.plan.obligations && stageData.plan.obligations.length > 0 ? (
                  <ul className="m-0 pl-4 list-disc space-y-0.5">
                    {stageData.plan.obligations.map((ob) => (
                      <li key={ob.key}>{ob.statement}</li>
                    ))}
                  </ul>
                ) : null}
                {stageData.plan.work_briefs.length > 0 ? (
                  <ul className="m-0 pl-4 list-disc space-y-0.5">
                    {stageData.plan.work_briefs.map((wb) => (
                      <li key={wb.key}>
                        <strong className="font-medium text-mr-ink">{wb.title}</strong>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* Stage 03 Bundle: Direct 1-Line Clickable Signal Anchors + 1-Line Task Overview Toggle */}
        {stageData.stage === "bundle" ? (
          <div className="space-y-1.5 pt-0.5 min-w-0">
            {/* Signal Anchors: Click any row to expand THAT specific Target inline! */}
            {signalTargets.length > 0 ? (
              <div className="space-y-1" data-testid="bundle-signal-anchors">
                {signalTargets.map((target) => {
                  const anchor = target.signalAnchor!;
                  const styles = anchorRowStyles(anchor.kind);
                  const anchorKey = `${stageKey}:anchor:${target.targetRef}`;
                  const isOpen = Boolean(openAnchorTargets[anchorKey]);
                  return (
                    <div key={anchorKey} className="min-w-0">
                      <button
                        type="button"
                        onClick={() =>
                          setOpenAnchorTargets((prev) => ({
                            ...prev,
                            [anchorKey]: !isOpen,
                          }))
                        }
                        aria-expanded={isOpen}
                        data-signal-anchor-kind={anchor.kind}
                        className={cn(
                          "flex w-full items-center justify-between gap-2 rounded-[8px] border px-2.5 py-1 text-left text-[12px] leading-[1.4] transition-colors cursor-pointer min-w-0",
                          styles.rowBg,
                        )}
                      >
                        <span className="flex items-center gap-1.5 min-w-0 flex-1">
                          <span className={cn("font-semibold shrink-0", styles.labelColor)}>
                            {anchor.label}
                          </span>
                          <span aria-hidden="true" className="text-mr-ink-muted shrink-0">
                            ·
                          </span>
                          <span className="text-mr-ink truncate font-mono mr-tabular">
                            {anchor.headline}
                          </span>
                        </span>
                        {isOpen ? (
                          <ChevronDown className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                        )}
                      </button>

                      {isOpen ? (
                        <TargetInlineEvidence
                          target={target}
                          selected={selectedSessionRef === target.sessionRef}
                          onSelectSession={onSelectSession}
                          onOpenAssetLink={onOpenAssetLink}
                          onOpenHumanRequest={onOpenHumanRequest}
                        />
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}

            {/* Compact 1-Line Task Overview Toggle */}
            {stageData.bundleSummary && !milestonesOnly ? (
              <div className="pt-0.5 min-w-0">
                <button
                  type="button"
                  onClick={() =>
                    setOpenBundleTasks((prev) => ({
                      ...prev,
                      [stageKey]: !bundleTasksOpen,
                    }))
                  }
                  aria-expanded={bundleTasksOpen}
                  data-testid={`bundle-tasks-toggle-c${cycle.ordinal}`}
                  className="flex w-full items-center gap-1.5 rounded-[7px] py-0.5 text-left text-[12px] leading-[1.45] text-mr-ink-secondary hover:text-mr-accent-fg-soft transition-colors cursor-pointer mr-tabular min-w-0"
                >
                  {bundleTasksOpen ? (
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
                  )}
                  <span className="truncate">
                    <strong className="font-semibold text-mr-ink">
                      {stageData.bundleSummary.total} 项任务
                    </strong>
                    {summaryCountParts.length > 0
                      ? ` · ${summaryCountParts
                          .map((p) => `${p.count} ${p.meta.shortLabel}`)
                          .join(" · ")}`
                      : ""}
                    {stageData.bundleSummary.escalation ? " · 需上层协调" : ""}
                  </span>
                </button>

                {/* Expanded Full Bundle Distribution + Neutral Escalation + Compact Target List */}
                {bundleTasksOpen ? (
                  <div
                    data-testid={`bundle-tasks-panel-c${cycle.ordinal}`}
                    className="mt-2 space-y-2.5 border-l-2 border-l-mr-divider pl-3 py-0.5 min-w-0"
                  >
                    <BundleDistributionBar
                      total={stageData.bundleSummary.total}
                      counts={stageData.bundleSummary.counts}
                    />

                    {stageData.bundleSummary.escalation ? (
                      <div
                        data-testid="timeline-bundle-escalation"
                        className="border-l-2 border-l-mr-escalation-fg bg-mr-escalation-bg/75 rounded-r-[8px] px-2.5 py-1.5 text-[12px] leading-[1.52] text-mr-escalation-fg space-y-1"
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={BUNDLE_ESCALATION_TONE}>
                            需要上层协调（非失败）
                          </Badge>
                          <span className="font-semibold">
                            {describeEscalationKind(
                              stageData.bundleSummary.escalation.kind,
                            )}
                          </span>
                        </div>
                        <p className="m-0 text-mr-ink">
                          {stageData.bundleSummary.escalation.reason}
                        </p>
                      </div>
                    ) : null}

                    {targets.length > 0 ? (
                      <ul className="m-0 p-0 list-none divide-y divide-mr-divider/80">
                        {targets.map((target) => {
                          const tMeta = TARGET_STATUS_META[target.canonicalStatus];
                          const listKey = `${stageKey}:list:${target.targetRef}`;
                          const rowOpen = Boolean(openListTargets[listKey]);
                          const isTargetSelected =
                            selectedSessionRef === target.sessionRef;

                          return (
                            <li key={target.targetRef} className="py-1.5 first:pt-0.5 last:pb-0">
                              <div
                                className={cn(
                                  "flex items-center gap-1.5 rounded-[7px] px-1 py-0.5 transition-colors",
                                  isTargetSelected
                                    ? "bg-mr-accent-soft/50"
                                    : "hover:bg-mr-surface-subtle",
                                )}
                              >
                                <button
                                  type="button"
                                  onClick={() =>
                                    setOpenListTargets((prev) => ({
                                      ...prev,
                                      [listKey]: !rowOpen,
                                    }))
                                  }
                                  aria-expanded={rowOpen}
                                  aria-label={`展开或折叠 ${target.label} 证据明细`}
                                  className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-[5px] text-mr-ink-muted hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer"
                                >
                                  {rowOpen ? (
                                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                  ) : (
                                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                                  )}
                                </button>

                                <button
                                  type="button"
                                  onClick={() =>
                                    onSelectSession(target.sessionRef, "bundle")
                                  }
                                  className="flex-1 text-left text-[12px] font-medium text-mr-ink hover:text-mr-accent-fg-soft truncate cursor-pointer min-w-0"
                                >
                                  {target.label}
                                </button>

                                <Badge tone={tMeta.tone} dot className="shrink-0">
                                  {target.statusLabel ?? tMeta.shortLabel}
                                </Badge>
                              </div>

                              {rowOpen ? (
                                <TargetInlineEvidence
                                  target={target}
                                  selected={isTargetSelected}
                                  onSelectSession={onSelectSession}
                                  onOpenAssetLink={onOpenAssetLink}
                                  onOpenHumanRequest={onOpenHumanRequest}
                                />
                              ) : null}
                            </li>
                          );
                        })}
                      </ul>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* Stage 04 Reasoning: When completed, show transition label + folded full basis */}
        {stageData.stage === "reasoning" && stageData.reasoning ? (
          <div className="pt-0.5 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {stageData.reasoning.transition_label ? (
                <Badge tone="reasoning">
                  {stageData.reasoning.transition_label}
                </Badge>
              ) : null}
              <button
                type="button"
                onClick={() =>
                  setOpenStageDetails((prev) => ({
                    ...prev,
                    [stageKey]: !detailOpen,
                  }))
                }
                aria-expanded={detailOpen}
                className="inline-flex items-center gap-1 text-[12px] font-medium text-mr-ink-muted hover:text-mr-accent-fg-soft cursor-pointer"
              >
                {detailOpen ? (
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>查看完整依据</span>
              </button>
            </div>

            {detailOpen ? (
              <div className="border-l-2 border-l-mr-stage-reasoning-glow pl-2.5 py-1 space-y-1.5 text-[12px] leading-[1.58] text-mr-ink-secondary">
                {stageData.reasoning.essence ? (
                  <p className="m-0 text-mr-ink">{stageData.reasoning.essence}</p>
                ) : null}
                {stageData.reasoning.reframing ? (
                  <p className="m-0">
                    <strong className="font-medium text-mr-stage-reasoning">
                      方向调整：
                    </strong>
                    {stageData.reasoning.reframing}
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <aside
      aria-label="研究时间线"
      data-testid="pane-timeline"
      className="flex h-full min-h-0 flex-col rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Header + Long-Run Friendly Controls */}
      <header className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <History className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
            <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
              研究时间线
            </h2>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => setMilestonesOnly((prev) => !prev)}
              aria-pressed={milestonesOnly}
              data-testid="timeline-milestones-filter"
              className={cn(
                "inline-flex h-7 items-center gap-1 rounded-[8px] border px-2 text-[12px] font-medium transition-colors cursor-pointer",
                milestonesOnly
                  ? "border-mr-accent-border bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                  : "border-transparent text-mr-ink-secondary hover:bg-mr-surface hover:text-mr-ink",
              )}
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              <span>只看 ★ 发现</span>
            </button>

            <button
              type="button"
              onClick={handleLocateCurrent}
              data-testid="timeline-locate-current"
              title="滚动定位到当前活跃轮次并回到当前执行"
              className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-mr-border bg-mr-surface px-2 text-[12px] font-medium text-mr-ink-secondary hover:border-mr-accent-border hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
            >
              <Crosshair className="h-3.5 w-3.5" aria-hidden="true" />
              <span>定位当前</span>
            </button>

            <Button
              variant="ghost"
              size="sm"
              onClick={onHidePane}
              aria-label="隐藏研究时间线"
              title="隐藏研究时间线"
              className="h-7 w-7 p-0"
            >
              <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        </div>

        {/* Historical Quest Switcher */}
        {historicalQuests.length > 0 ? (
          <Select value={selectedQuestRef} onValueChange={setSelectedQuestRef}>
            <SelectTrigger
              aria-label="切换研究项目时间线"
              className="h-8 text-[12px] bg-mr-surface"
            >
              <SelectValue placeholder="选择研究项目" />
            </SelectTrigger>
            <SelectContent>
              {historicalQuests.map((hq) => (
                <SelectItem key={hq.questRef} value={hq.questRef} className="text-[12px]">
                  {hq.title}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : null}
      </header>

      {/* Scrollable Body: Compact Sticky Question + Continuous 2px Chronological Time Spine */}
      <div className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3">
        {viewingHistoricalQuest && activeHistoricalQuest ? (
          <div className="border-l-2 border-l-mr-committed-fg pl-3.5 py-1 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <Badge tone="committed">{activeHistoricalQuest.statusLabel}</Badge>
              <span className="text-[12px] text-mr-ink-muted mr-tabular">
                {activeHistoricalQuest.updatedAt}
              </span>
            </div>
            <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
              {activeHistoricalQuest.title}
            </h3>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              {activeHistoricalQuest.summary}
            </p>
            <Button
              variant="primary"
              size="sm"
              onClick={() => setSelectedQuestRef(questRef)}
            >
              返回当前研究项目
            </Button>
          </div>
        ) : (
          questions.map((question) => {
            const qNode = question.recorderNode;

            return (
              <section
                key={question.questionRef}
                data-timeline-level="question"
                className="space-y-3 min-w-0"
              >
                {/* Compact Question Top Summary (Monochrome editorial clarity, focus on prose) */}
                <div className="border-b border-mr-divider pb-3 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="text-[12px] font-medium text-mr-ink-muted">
                      当前子课题
                    </span>
                    {renderSummaryKindTag(
                      qNode.summary_kind,
                      qNode.reassessment_pending,
                    )}
                  </div>
                  <h3 className="m-0 text-[13px] leading-[1.4] font-semibold text-mr-ink-secondary">
                    {question.title}
                  </h3>
                  {qNode.summary ? (
                    <p className="m-0 text-[14px] leading-[1.66] text-mr-ink">
                      {qNode.summary}
                    </p>
                  ) : null}
                </div>

                {/* Single Continuous 2px Vertical Time Spine (Strictly Chronological: C1 -> C2) */}
                <div
                  data-testid="timeline-spine"
                  className="relative pl-6 space-y-4 before:content-[''] before:absolute before:left-[6px] before:top-2 before:bottom-3 before:w-[2px] before:bg-mr-border"
                >
                  {question.cycles.map((cycle, cycleIdx) => {
                    const isCurrentCycle = cycleIdx === question.cycles.length - 1;
                    const cOpen = openCycles[cycle.cycleRef] ?? cycle.defaultOpen;
                    const cNode = cycle.recorderNode;

                    // When milestonesOnly is on, skip folded historical cycle if it has no milestones
                    const cycleHasMilestone =
                      Boolean(cNode.milestone) ||
                      cycle.stages.some(
                        (s) =>
                          Boolean(s.recorderNode.milestone) ||
                          (s.targets ?? []).some(
                            (t) => t.signalAnchor?.kind === "discovery",
                          ),
                      );
                    if (milestonesOnly && !cycleHasMilestone) {
                      return null;
                    }

                    return (
                      <div
                        key={cycle.cycleRef}
                        ref={isCurrentCycle ? currentCycleAnchorRef : undefined}
                        data-timeline-level="cycle"
                        data-cycle-ordinal={cycle.ordinal}
                        className="relative space-y-2 min-w-0"
                      >
                        {/* Large Cycle Spine Node: single accent only for current cycle; calm slate for completed */}
                        {isCurrentCycle ? (
                          <span
                            aria-hidden="true"
                            className="absolute -left-[24px] top-[3px] h-3.5 w-3.5 rounded-full bg-mr-accent ring-4 ring-mr-accent-soft"
                          />
                        ) : (
                          <span
                            aria-hidden="true"
                            className="absolute -left-[23px] top-[4px] h-3 w-3 rounded-full bg-[#3E4A61] ring-4 ring-mr-surface"
                          />
                        )}

                        {/* Cycle Header Row */}
                        <div className="space-y-1.5 min-w-0">
                          <button
                            type="button"
                            onClick={() =>
                              setOpenCycles((prev) => ({
                                ...prev,
                                [cycle.cycleRef]: !cOpen,
                              }))
                            }
                            aria-expanded={cOpen}
                            data-testid={`cycle-toggle-c${cycle.ordinal}`}
                            className="flex w-full items-center justify-between gap-2 rounded-[7px] py-0.5 text-left hover:bg-mr-surface-subtle transition-colors cursor-pointer min-w-0"
                          >
                            <span className="flex flex-wrap items-center gap-1.5 min-w-0">
                              <span
                                className={cn(
                                  "font-mono text-[12px] font-semibold mr-tabular shrink-0",
                                  isCurrentCycle
                                    ? "text-mr-accent-fg-soft"
                                    : "text-mr-ink-secondary",
                                )}
                              >
                                C{cycle.ordinal}
                              </span>
                              <span className="text-[12px] font-semibold text-mr-ink-secondary truncate">
                                {isCurrentCycle
                                  ? `当前第 ${cycle.ordinal} 轮`
                                  : `第 ${cycle.ordinal} 轮`}
                              </span>
                              {renderSummaryKindTag(
                                cNode.summary_kind,
                                cNode.reassessment_pending,
                              )}
                              {cNode.milestone ? (
                                <span
                                  title="重要发现"
                                  className="inline-flex items-center gap-1 text-[12px] font-semibold text-mr-accent-fg-soft"
                                >
                                  <MetaTrace variant="milestone" className="h-3 w-3" />
                                  <span>★ 重要发现</span>
                                </span>
                              ) : null}
                            </span>

                            <span className="inline-flex items-center gap-1 text-[12px] text-mr-ink-muted shrink-0">
                              <span>{cOpen ? "收起" : "展开 4 阶段"}</span>
                              {cOpen ? (
                                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                              )}
                            </span>
                          </button>

                          {/* Folded Historical Cycle: Prominent, unmistakable dark ink strategic verdict */}
                          {!cOpen && (cycle.strategicVerdict || cNode.summary) ? (
                            <p
                              data-testid={`cycle-verdict-c${cycle.ordinal}`}
                              className="m-0 text-[14px] leading-[1.68] text-mr-ink"
                            >
                              {cycle.strategicVerdict ?? cNode.summary}
                            </p>
                          ) : null}
                        </div>

                        {/* Cycle Stages Mounted Along the SAME 2px Vertical Spine */}
                        {cOpen ? (
                          <div className="pt-1 space-y-0.5 min-w-0">
                            {cycle.stages.map((stageData, sIdx) =>
                              renderStageNode(
                                cycle,
                                stageData,
                                sIdx === cycle.stages.length - 1,
                              ),
                            )}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              </section>
            );
          })
        )}
      </div>
    </aside>
  );
}
