import * as React from "react";
import { FilePlus2, FolderOpen, History, Radio } from "lucide-react";
import type { OverviewWorkspaceProps } from "@/app/types";
import { overviewQuestRef, type OverviewStage } from "@/researchOverviewApi";
import { findHardBlockAlerts } from "@/runtimeAlerts";
import { conversationContext } from "@/workspaceStatus";
import { Badge, Button } from "@/design-system/ui";
import {
  MetaTrace,
  STAGE_META,
  STAGE_ORDER,
  type SpectrumStageItem,
  type StageKey,
  type StageStepStatus,
} from "@/design-system/mr";
import { TopCommandBand } from "./TopCommandBand";
import { ResearchTimelinePane } from "./ResearchTimelinePane";
import { LiveStreamPane } from "./LiveStreamPane";
import { ProgramLogShell } from "./ProgramLogShell";
import {
  GoalHistoryDialog,
  QuestionOverviewDialog,
  StageResultDialog,
  type StageResultSelection,
} from "./OverviewDialogs";
import {
  currentStageStatus,
  cycleOrdinalLabel,
  normalizeStageKey,
  scopedLiveOverview,
  useLiveElapsedSeconds,
  useRootConversations,
} from "./overviewHelpers";

export function OverviewWorkspace({
  data,
  blocks,
  completion,
  stillMotion,
  selectedStage,
  selectedQuestRef,
  onSelectQuestRef,
  onSelectStage,
  onOpenHumanRequests,
  onOpenCompletionModal,
  onOpenQuestionTree,
  onOpenCreation,
}: OverviewWorkspaceProps) {
  const [showTimeline, setShowTimeline] = React.useState(true);
  const [showStream, setShowStream] = React.useState(true);
  const [timelineSharePct, setTimelineSharePct] = React.useState(47);
  const splitRef = React.useRef<HTMLDivElement | null>(null);

  const [goalHistoryOpen, setGoalHistoryOpen] = React.useState(false);
  const [questionDialogTarget, setQuestionDialogTarget] = React.useState<{
    ref: string;
    title: string;
  } | null>(null);
  const [stageResultSelection, setStageResultSelection] =
    React.useState<StageResultSelection | null>(null);
  const [preferredLogTargetRef, setPreferredLogTargetRef] = React.useState<string | null>(null);
  const [logExpandSeq, setLogExpandSeq] = React.useState(0);

  const liveQuestRef =
    data.status?.foreground?.quest_ref ?? overviewQuestRef(data.snapshot);
  const activeQuestRef = selectedQuestRef ?? liveQuestRef;
  const isHistoricalQuest = Boolean(
    activeQuestRef && liveQuestRef && activeQuestRef !== liveQuestRef,
  );

  // Build RootConversationContext: live quest uses conversationContext(), historical uses questRef scope.
  const liveRootContext = React.useMemo(
    () => conversationContext(data.snapshot, data.status, data.statusError),
    [data.snapshot, data.status, data.statusError],
  );
  const activeRootContext = React.useMemo(
    () =>
      isHistoricalQuest
        ? {
            questRef: activeQuestRef,
            revisionDomain: data.snapshot?.revision_domain,
            foreground: null,
            checks: [],
            healthAlerts: [],
            authoritativeBlocks: [],
            submissionRevision: null,
            stale: false,
          }
        : liveRootContext,
    [isHistoricalQuest, activeQuestRef, data.snapshot?.revision_domain, liveRootContext],
  );

  const roots = useRootConversations(activeRootContext, Boolean(activeQuestRef));

  // Sync URL `selectedStage` prop into root conversations only for external route changes
  // (initial deep link `?stage=...` or browser Back/Forward), never overwriting local precise selections.
  const prevPropStageRef = React.useRef<StageKey | null>(null);
  const syncStageUrlLocally = React.useCallback(
    (nextStage: StageKey | null) => {
      prevPropStageRef.current = nextStage;
      onSelectStage(nextStage);
    },
    [onSelectStage],
  );
  React.useEffect(() => {
    if (!data.activeQuestRef || !roots.questRef) return;
    if (selectedStage === prevPropStageRef.current) return;
    prevPropStageRef.current = selectedStage;
    if (selectedStage) {
      roots.selectStage(selectedStage);
    } else {
      roots.returnCurrent();
    }
  }, [
    selectedStage,
    data.activeQuestRef,
    roots.questRef,
    roots.selectStage,
    roots.returnCurrent,
  ]);

  const questMatchedOverview =
    data.overview && (!activeQuestRef || data.overview.quest_ref === activeQuestRef)
      ? data.overview
      : null;
  const effectiveOverview = isHistoricalQuest
    ? questMatchedOverview
    : scopedLiveOverview(data.snapshot, questMatchedOverview, liveQuestRef) ?? questMatchedOverview;

  const foreground = isHistoricalQuest
    ? null
    : data.status?.foreground ?? data.snapshot?.research_control.foreground ?? null;
  const activeCycleRef =
    foreground?.cycle_ref ??
    effectiveOverview?.cycle_ref ??
    effectiveOverview?.cycles.at(-1)?.cycle_ref ??
    null;
  const activeQuestionRef =
    foreground?.question_ref ??
    effectiveOverview?.question_ref ??
    effectiveOverview?.cycles.at(-1)?.question_ref ??
    null;

  const currentCycle = React.useMemo(
    () =>
      effectiveOverview?.cycles.find((c) => c.cycle_ref === activeCycleRef) ??
      effectiveOverview?.cycles.at(-1) ??
      null,
    [effectiveOverview, activeCycleRef],
  );

  const allOverviewTargets = React.useMemo(
    () => (effectiveOverview?.cycles ?? []).flatMap((c) => c.targets ?? []),
    [effectiveOverview],
  );

  // Elapsed duration from real status.current_task.started_at
  const isExecuting =
    !isHistoricalQuest &&
    !data.statusError &&
    (data.status?.state === "running" || data.status?.state === "advancing");
  const isPaused =
    !isHistoricalQuest &&
    (data.status?.state === "paused" ||
      foreground?.status === "paused" ||
      foreground?.status === "suspended");
  const elapsedSeconds = useLiveElapsedSeconds(
    data.status?.current_task?.started_at,
    data.status?.observed_at,
    isExecuting && !isPaused,
  );

  // Goal text & background presence
  const currentQuestRecord = data.snapshot?.research_space.current_quest ?? null;
  const historicalQuestEntry = isHistoricalQuest
    ? data.timelineHistory.quests.find((q) => q.quest_ref === activeQuestRef)
    : null;
  const goalText = isHistoricalQuest
    ? historicalQuestEntry?.goal || activeQuestRef || ""
    : currentQuestRecord?.goal?.trim() || data.activeQuestTitle;
  const goalVersionLabel =
    !isHistoricalQuest &&
    typeof currentQuestRecord?.sequence === "number" &&
    currentQuestRecord.sequence > 0
      ? `v${currentQuestRecord.sequence}`
      : "v1";
  const hasGoalBackground = Boolean(
    !isHistoricalQuest && currentQuestRecord?.background?.trim(),
  );

  // Current Question title
  const currentQuestionTitle = React.useMemo(() => {
    if (
      activeQuestionRef &&
      data.snapshot?.research_space.current_question?.question_ref === activeQuestionRef &&
      data.snapshot.research_space.current_question.title?.trim()
    ) {
      return data.snapshot.research_space.current_question.title.trim();
    }
    const found = data.timelineHistory.questions.find(
      (q) => String(q.question_ref || q.ref) === activeQuestionRef,
    );
    if (found && (found.name || found.label)) {
      return String(found.name || found.label);
    }
    return activeQuestionRef ? `当前子课题（${activeQuestionRef}）` : "当前研究轮次";
  }, [
    activeQuestionRef,
    data.snapshot?.research_space.current_question,
    data.timelineHistory.questions,
  ]);

  // Authoritative blocks & hard block alerts for TopCommandBand
  const authBlocks = React.useMemo(
    () =>
      isHistoricalQuest
        ? []
        : data.status?.authoritative_blocks ?? data.snapshot?.authoritative_blocks ?? [],
    [isHistoricalQuest, data.status?.authoritative_blocks, data.snapshot?.authoritative_blocks],
  );
  const fallbackHardBlock = React.useMemo(
    () =>
      isHistoricalQuest
        ? null
        : findHardBlockAlerts(
            data.status?.health.checks ?? data.snapshot?.readiness.checks,
            foreground,
            data.status?.health_alerts ?? data.snapshot?.health_alerts,
          )[0] ?? null,
    [isHistoricalQuest, data.status, data.snapshot, foreground],
  );

  // Open human requests scoped to active quest
  const openHumanRequests = React.useMemo(() => {
    if (isHistoricalQuest) return [];
    const reqs = data.snapshot?.human_collaboration?.human_requests;
    if (!reqs || reqs.status !== "ready") return [];
    const normalizedQuest = activeQuestRef?.replace(/^quest:/, "") ?? null;
    return reqs.items.filter(
      (item) =>
        (item.status === "open" || item.status === "unsatisfied") &&
        (!normalizedQuest ||
          !item.quest_ref ||
          item.quest_ref.replace(/^quest:/, "") === normalizedQuest),
    );
  }, [isHistoricalQuest, data.snapshot?.human_collaboration?.human_requests, activeQuestRef]);

  // 4-stage cards status derived from real cycle + runtime status + roots + completion (rejected/stale fall through!)
  const fgStageKey = normalizeStageKey(foreground?.stage);
  const stageItems = React.useMemo<SpectrumStageItem[]>(() => {
    return STAGE_ORDER.map((stage) => {
      const artifacts = [...(currentCycle?.stages[stage] ?? [])].sort((a, b) => a.epoch - b.epoch);
      const latest = artifacts.at(-1) ?? null;
      const isForegroundStage = !isHistoricalQuest && fgStageKey === stage;
      const liveSt = isForegroundStage
        ? currentStageStatus(stage, data.snapshot, data.status, roots, completion.completion)
        : null;

      let stepStatus: StageStepStatus = "idle";
      if (isForegroundStage && liveSt) {
        if (liveSt.state === "blocked") stepStatus = "blocked";
        else if (liveSt.state === "running") stepStatus = "running";
        else if (liveSt.state === "completed") stepStatus = "completed";
        else if (
          liveSt.state === "paused" ||
          liveSt.state === "waiting" ||
          liveSt.state === "awaiting_quest_completion" ||
          liveSt.state === "advancing" ||
          liveSt.state === "unknown"
        ) {
          stepStatus = "active";
        } else {
          stepStatus = "active";
        }
      } else if (latest) {
        if (latest.status === "skipped") stepStatus = "skipped";
        else if (latest.status === "accepted" || latest.status === "report_accepted") {
          stepStatus = "completed";
        }
      }

      const stageSummaryNode = currentCycle
        ? data.timelineSummaries.nodes[`stage:${currentCycle.cycle_ref}:${stage}`]
        : undefined;
      const caption =
        stageSummaryNode?.summary?.trim() ||
        (isForegroundStage && liveSt ? liveSt.label : undefined) ||
        STAGE_META[stage].description;

      return { stage, status: stepStatus, caption };
    });
  }, [
    currentCycle,
    isHistoricalQuest,
    fgStageKey,
    data.snapshot,
    data.status,
    roots,
    completion.completion,
    data.timelineSummaries.nodes,
  ]);

  const anyStageRunning = stageItems.some((s) => s.status === "running");

  // Bundle summary & live targets for ProgramLogShell
  const bundleSummary =
    currentCycle?.bundle_summary ?? (!isHistoricalQuest ? data.status?.bundle_summary ?? null : null);
  const logTargets = React.useMemo(() => {
    if (isHistoricalQuest) return [];
    return data.snapshot?.bundle_stage?.target_graph?.targets ?? [];
  }, [isHistoricalQuest, data.snapshot?.bundle_stage?.target_graph?.targets]);

  // Drag splitter between Timeline and LiveStream
  const handleStartSplitDrag = (event: React.MouseEvent) => {
    event.preventDefault();
    const container = splitRef.current;
    if (!container) return;
    const width = container.getBoundingClientRect().width;
    if (width <= 0) return;
    const startX = event.clientX;
    const startPct = timelineSharePct;

    const onMove = (e: MouseEvent) => {
      const deltaPct = ((e.clientX - startX) / width) * 100;
      setTimelineSharePct(Math.max(28, Math.min(68, startPct + deltaPct)));
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  // Empty Onboarding if no active quest and no historical quest selected
  if (!activeQuestRef && data.status?.state === "idle") {
    const hasDraft = Boolean(
      data.snapshot?.quest_creation?.current &&
        data.snapshot.quest_creation.current.status !== "completed" &&
        data.snapshot.quest_creation.current.status !== "cancelled",
    );
    return (
      <div
        data-testid="workspace-live-overview"
        data-cycle-ref=""
        data-question-ref=""
        className="flex h-full min-h-0 flex-1 items-start justify-center px-4 py-8"
      >
        <div className="w-full max-w-[720px] rounded-[22px] border border-mr-border bg-mr-surface shadow-mr-elevated overflow-hidden">
          <div className="mr-lumen-dialog-header border-b border-mr-border px-6 py-5 space-y-2">
            <div className="inline-flex items-center gap-2">
              <MetaTrace variant="signature" className="h-7 w-7" />
              <Badge tone="accent">研究空间已就绪</Badge>
            </div>
            <h1 className="m-0 text-[20px] leading-[1.35] font-semibold text-mr-ink">
              尚未启动研究项目，开始一项新研究
            </h1>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              打开「创建 Quest」表单填写研究目标、背景、完成标准与首问草案，启动后即可在此实时观察四阶段脉络与执行流。
            </p>
          </div>
          <div className="p-6 flex flex-wrap items-center gap-3">
            <Button variant="primary" size="lg" onClick={() => onOpenCreation("new")}>
              <FilePlus2 className="h-4 w-4" aria-hidden="true" />
              <span>创建 Quest</span>
            </Button>
            {hasDraft ? (
              <Button variant="outline" size="lg" onClick={() => onOpenCreation("current")}>
                <FolderOpen className="h-4 w-4" aria-hidden="true" />
                <span>继续未完成草稿</span>
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const questionDialogCycles = questionDialogTarget
    ? (effectiveOverview?.cycles ?? []).filter(
        (c) => c.question_ref === questionDialogTarget.ref,
      )
    : [];

  return (
    <div
      data-testid="workspace-live-overview"
      data-cycle-ref={activeCycleRef ?? ""}
      data-question-ref={activeQuestionRef ?? ""}
      className="flex h-full min-h-0 flex-col px-3 py-2.5 sm:px-4 sm:py-3 min-w-0"
    >
      {/* Top Command Band: Goal + 4-Stage Optical Arch Canopy + Blocks / Urgent Human Request / Completion Banner */}
      <TopCommandBand
        questRef={activeQuestRef}
        goalText={goalText}
        goalVersionLabel={goalVersionLabel}
        hasGoalBackground={hasGoalBackground}
        onOpenGoalHistory={() => setGoalHistoryOpen(true)}
        questionTitle={currentQuestionTitle}
        cycleLabel={cycleOrdinalLabel(currentCycle?.ordinal ?? effectiveOverview?.cycle_ordinal)}
        stages={stageItems}
        selectedStage={roots.selectedStage ?? selectedStage ?? fgStageKey}
        isLiveRunning={anyStageRunning || isExecuting}
        isPaused={isPaused}
        stillMotion={stillMotion}
        elapsedSeconds={elapsedSeconds}
        bundleSummary={bundleSummary}
        authoritativeBlocks={authBlocks}
        blockState={blocks}
        fallbackHardBlock={fallbackHardBlock}
        submissionRevision={
          isHistoricalQuest
            ? null
            : data.status?.submission_revision ?? data.snapshot?.submission_revision ?? null
        }
        openHumanRequests={openHumanRequests}
        completion={completion}
        isHistoricalQuest={isHistoricalQuest}
        onReturnToLiveQuest={() => onSelectQuestRef(null)}
        onInspectQuestionOverview={() => {
          if (activeQuestionRef) {
            setQuestionDialogTarget({ ref: activeQuestionRef, title: currentQuestionTitle });
          }
        }}
        onSelectStage={(stage) => {
          syncStageUrlLocally(stage);
          roots.selectStage(stage);
          if (!showStream) setShowStream(true);
        }}
        onInspectStageResult={(stage) => {
          const artifacts = [...(currentCycle?.stages[stage] ?? [])].sort(
            (a, b) => a.epoch - b.epoch,
          );
          setStageResultSelection({
            cycleRef: currentCycle?.cycle_ref ?? activeCycleRef,
            stage,
            epoch: artifacts.at(-1)?.epoch ?? null,
          });
        }}
        onOpenHumanRequests={onOpenHumanRequests}
        onOpenCompletionModal={onOpenCompletionModal}
      />

      {/* Quick Pane Restore Strip (only when user collapsed Timeline or LiveStream) */}
      {!showTimeline || !showStream ? (
        <div className="mb-2 flex flex-wrap items-center gap-2 shrink-0">
          {!showTimeline ? (
            <Button variant="outline" size="sm" onClick={() => setShowTimeline(true)}>
              <History className="h-3.5 w-3.5" aria-hidden="true" />
              <span>展开研究时间线</span>
            </Button>
          ) : null}
          {!showStream ? (
            <Button variant="outline" size="sm" onClick={() => setShowStream(true)}>
              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              <span>展开 Agent 实时过程</span>
            </Button>
          ) : null}
        </div>
      ) : null}

      {/* Main Split Workspace: Left C-Position Research Timeline + Right Live Stream */}
      <div
        ref={splitRef}
        className="flex flex-1 min-h-[380px] flex-col xl:flex-row gap-2.5 xl:gap-0 min-w-0"
      >
        {showTimeline ? (
          <div
            style={showStream ? { flexBasis: `${timelineSharePct}%` } : undefined}
            className="flex min-h-[360px] xl:min-h-0 flex-1 xl:flex-none flex-col min-w-0"
          >
            <ResearchTimelinePane
              questRef={activeQuestRef}
              liveQuestRef={liveQuestRef}
              snapshot={data.snapshot}
              status={data.status}
              overview={effectiveOverview}
              overviewLoading={data.overviewLoading}
              overviewError={data.overviewError}
              summaryNodes={data.timelineSummaries.nodes}
              summaryError={data.timelineSummaries.error}
              summaryObservedAt={data.timelineSummaries.observedAt}
              historicalQuests={data.timelineHistory.quests}
              historicalQuestsLoading={data.timelineHistory.loading}
              historicalQuestsError={data.timelineHistory.error}
              historyQuestions={data.timelineHistory.questions}
              historyQuestionsLoading={data.timelineHistory.questionsLoading}
              historyQuestionsError={data.timelineHistory.questionsError}
              roots={roots}
              onSelectQuestRef={(nextQuest) => {
                onSelectQuestRef(nextQuest);
                roots.returnCurrent();
              }}
              onReturnToCurrent={() => {
                onSelectQuestRef(null);
                roots.returnCurrent();
              }}
              onSelectTimelineStage={(stage, cycleRef, questionRef, sessionRef) => {
                syncStageUrlLocally(stage);
                roots.selectTimelineStage(stage, cycleRef, questionRef, sessionRef);
                if (!showStream) setShowStream(true);
              }}
              onSelectTimelineTarget={(targetRef, cycleRef, questionRef, sessionRef, runRef) => {
                syncStageUrlLocally("bundle");
                roots.selectTimelineTarget(targetRef, cycleRef, questionRef, sessionRef, runRef);
                setPreferredLogTargetRef(targetRef);
                if (!showStream) setShowStream(true);
              }}
              onOpenTargetLogs={(targetRef) => {
                setPreferredLogTargetRef(targetRef);
                setLogExpandSeq((v) => v + 1);
              }}
              onInspectStageResult={(cycleRef: string, stage: OverviewStage, epoch: number | null) =>
                setStageResultSelection({ cycleRef, stage, epoch })
              }
              onInspectQuestionOverview={(ref, title) =>
                setQuestionDialogTarget({ ref, title })
              }
              onRetry={() => {
                data.refreshOverview();
                data.timelineHistory.refresh();
              }}
              onHidePane={showStream ? () => setShowTimeline(false) : undefined}
            />
          </div>
        ) : null}

        {showTimeline && showStream ? (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="拖动调整研究时间线与实时过程流比例"
            onMouseDown={handleStartSplitDrag}
            className="hidden xl:flex w-2.5 shrink-0 cursor-col-resize items-center justify-center group"
          >
            <span className="h-10 w-1 rounded-full bg-mr-border group-hover:bg-mr-accent/60 transition-colors" />
          </div>
        ) : null}

        {showStream ? (
          <div className="flex min-h-[360px] xl:min-h-0 flex-1 flex-col min-w-0">
            <LiveStreamPane
              model={roots}
              blockState={blocks}
              connected={data.sseConnected}
              stillMotion={stillMotion}
              overviewTargets={allOverviewTargets}
              onSelectStage={syncStageUrlLocally}
              onReturnToCurrent={() => syncStageUrlLocally(fgStageKey)}
              onHidePane={showTimeline ? () => setShowStream(false) : undefined}
            />
          </div>
        ) : null}
      </div>

      {/* Bottom Collapsible Dark Program Log Dock */}
      {!isHistoricalQuest ? (
        <ProgramLogShell
          targets={logTargets}
          preferredTargetRef={preferredLogTargetRef ?? roots.selectedTargetRef}
          paused={isPaused}
          stillMotion={stillMotion}
          expandRequestSeq={logExpandSeq}
        />
      ) : null}

      {/* Real Overview Dialogs */}
      <GoalHistoryDialog
        open={goalHistoryOpen}
        onOpenChange={setGoalHistoryOpen}
        questRef={activeQuestRef}
        currentQuest={isHistoricalQuest ? null : currentQuestRecord}
      />

      <QuestionOverviewDialog
        open={Boolean(questionDialogTarget)}
        onOpenChange={(open) => {
          if (!open) setQuestionDialogTarget(null);
        }}
        questionRef={questionDialogTarget?.ref ?? null}
        questionTitle={questionDialogTarget?.title ?? currentQuestionTitle}
        questionNode={
          questionDialogTarget
            ? data.timelineSummaries.nodes[`question:${questionDialogTarget.ref}`]
            : undefined
        }
        cycles={questionDialogCycles}
        summaryNodes={data.timelineSummaries.nodes}
        onOpenQuestionTree={onOpenQuestionTree}
      />

      <StageResultDialog
        overview={effectiveOverview}
        selection={stageResultSelection}
        summaryNodes={data.timelineSummaries.nodes}
        onSelect={setStageResultSelection}
        onClose={() => setStageResultSelection(null)}
        error={data.overviewError}
        loading={data.overviewLoading}
        onRetry={data.refreshOverview}
      />
    </div>
  );
}
