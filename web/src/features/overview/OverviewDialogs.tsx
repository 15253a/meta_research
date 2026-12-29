import * as React from "react";
import { GitFork, History, RefreshCw } from "lucide-react";
import {
  fetchQuestGoalHistory,
  type PublicSnapshot,
  type QuestGoalRevisionDetail,
} from "@/api";
import type {
  OverviewCycle,
  OverviewStage,
  OverviewStageArtifact,
  ResearchOverviewData,
} from "@/researchOverviewApi";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/design-system/ui";
import {
  MetaTrace,
  RecorderSummaryNode,
  STAGE_META,
  StageSkeletonBlock,
  TechnicalDetailsFold,
} from "@/design-system/mr";
import { cycleOrdinalLabel, STAGE_LABELS_ZH } from "./overviewHelpers";

/* ── 1. Goal History Dialog (wired to real fetchQuestGoalHistory) ─── */

export function GoalHistoryDialog({
  open,
  onOpenChange,
  questRef,
  currentQuest,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  questRef: string | null;
  currentQuest: PublicSnapshot["research_space"]["current_quest"] | null;
}) {
  const [items, setItems] = React.useState<QuestGoalRevisionDetail[]>([]);
  const [nextOffset, setNextOffset] = React.useState<number | null>(null);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const loadPage = React.useCallback(
    async (offset: number, append: boolean) => {
      if (!questRef) return;
      setLoading(true);
      setError(null);
      try {
        const res = await fetchQuestGoalHistory(questRef, offset);
        setItems((prev) => (append ? [...prev, ...res.items] : res.items));
        setNextOffset(res.next_offset);
      } catch {
        setError("暂时无法读取目标修订历史，请稍后重试。");
      } finally {
        setLoading(false);
      }
    },
    [questRef],
  );

  React.useEffect(() => {
    if (!open || !questRef) return;
    if (currentQuest?.history?.items?.length) {
      setItems(currentQuest.history.items);
      setNextOffset(currentQuest.history.next_offset);
    }
    void loadPage(0, false);
  }, [open, questRef, currentQuest?.history, loadPage]);

  const activeGoal = currentQuest?.goal?.trim() || items[0]?.goal.goal || "";
  const activeBackground =
    currentQuest?.background?.trim() ||
    items[0]?.background?.trim() ||
    items[0]?.goal.background?.trim() ||
    items[0]?.goal.background_and_initial_direction?.trim() ||
    "";
  const activeCriteria =
    currentQuest?.completion_criteria?.trim() || items[0]?.goal.completion_criteria || "";
  const versionLabel =
    typeof currentQuest?.sequence === "number" && currentQuest.sequence > 0
      ? `v${currentQuest.sequence}`
      : items[0]?.sequence
        ? `v${items[0].sequence}`
        : "v1";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="goal-history-dialog"
        className="max-w-[min(700px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2 mb-0.5">
            <Badge tone="accent">当前生效 {versionLabel}</Badge>
            {activeBackground ? <Badge tone="committed">含背景</Badge> : null}
            {currentQuest?.goal_revision_ref ? (
              <span className="font-mono text-[12px] text-mr-ink-muted">
                {currentQuest.goal_revision_ref}
              </span>
            ) : null}
          </div>
          <DialogTitle>当前研究目标与版本演进</DialogTitle>
          <DialogDescription>
            研究目标允许随跨轮证据合理演进；所有历史修订均完整留痕，不会覆盖既有科学事实。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          <div className="rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/30 p-4 space-y-2.5">
            <div className="text-[14px] font-semibold text-mr-ink leading-[1.55] whitespace-pre-line">
              {activeGoal || "尚无目标正文"}
            </div>
            <dl className="m-0 grid grid-cols-1 gap-2.5 text-[13px] leading-[1.6]">
              {activeBackground ? (
                <div>
                  <dt className="text-[12px] font-semibold text-mr-ink-muted">研究背景与初始方向</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink-secondary whitespace-pre-line">
                    {activeBackground}
                  </dd>
                </div>
              ) : null}
              {activeCriteria ? (
                <div>
                  <dt className="text-[12px] font-semibold text-mr-ink-muted">完成标准</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink-secondary whitespace-pre-line">
                    {activeCriteria}
                  </dd>
                </div>
              ) : null}
              {currentQuest?.judgment ? (
                <div>
                  <dt className="text-[12px] font-semibold text-mr-ink-muted">本版调整判断</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink whitespace-pre-line">
                    {currentQuest.judgment}
                  </dd>
                </div>
              ) : null}
              {currentQuest?.criteria_review ? (
                <div>
                  <dt className="text-[12px] font-semibold text-mr-ink-muted">标准复核说明</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink-secondary whitespace-pre-line">
                    {currentQuest.criteria_review}
                  </dd>
                </div>
              ) : null}
            </dl>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-secondary">
                <History className="h-3.5 w-3.5" aria-hidden="true" />
                <span>目标修订历史（共载入 {items.length} 条）</span>
              </span>
              <Button
                variant="ghost"
                size="sm"
                disabled={loading}
                onClick={() => void loadPage(0, false)}
                className="h-7 px-2 text-[12px]"
              >
                <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} aria-hidden="true" />
                <span>刷新</span>
              </Button>
            </div>

            {error ? (
              <p role="alert" className="m-0 text-[12px] text-mr-blocker-fg">
                {error}
              </p>
            ) : null}

            {loading && items.length === 0 ? (
              <p className="m-0 text-[13px] text-mr-ink-muted">正在读取目标演进历史…</p>
            ) : items.length === 0 ? (
              <p className="m-0 text-[13px] text-mr-ink-muted">当前为初始立项目标，尚无额外演进修订。</p>
            ) : (
              <ol className="m-0 p-0 list-none space-y-2">
                {items.map((entry, idx) => {
                  const bg =
                    entry.background?.trim() ||
                    entry.goal.background?.trim() ||
                    entry.goal.background_and_initial_direction?.trim() ||
                    "";
                  return (
                    <li
                      key={entry.goal_revision_ref}
                      className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/70 p-3 space-y-1.5 text-[12px]"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                          <Badge tone={idx === 0 ? "committed" : "neutral"}>
                            {entry.sequence ? `v${entry.sequence}` : `#${items.length - idx}`}
                          </Badge>
                          <span className="font-mono text-mr-ink-muted">
                            {entry.goal_revision_ref}
                          </span>
                        </span>
                      </div>
                      <p className="m-0 text-[13px] font-medium text-mr-ink whitespace-pre-line">
                        {entry.goal.goal}
                      </p>
                      {bg ? (
                        <p className="m-0 text-mr-ink-secondary whitespace-pre-line">
                          背景：{bg}
                        </p>
                      ) : null}
                      {entry.goal.completion_criteria ? (
                        <p className="m-0 text-mr-ink-secondary">
                          完成标准：{entry.goal.completion_criteria}
                        </p>
                      ) : null}
                      {entry.judgment ? (
                        <p className="m-0 text-mr-ink-secondary">调整依据：{entry.judgment}</p>
                      ) : null}
                    </li>
                  );
                })}
              </ol>
            )}

            {nextOffset !== null ? (
              <Button
                variant="outline"
                size="sm"
                disabled={loading}
                onClick={() => void loadPage(nextOffset, true)}
              >
                {loading ? "正在加载…" : "加载更早修订"}
              </Button>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── 2. Question Overview Dialog ──────────────────────────────────── */

export function QuestionOverviewDialog({
  open,
  onOpenChange,
  questionRef,
  questionTitle,
  questionNode,
  cycles,
  summaryNodes,
  onOpenQuestionTree,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  questionRef: string | null;
  questionTitle: string;
  questionNode?: TimelineSummaryNode;
  cycles: readonly OverviewCycle[];
  summaryNodes: Record<string, TimelineSummaryNode>;
  onOpenQuestionTree: (questionRef?: string) => void;
}) {
  if (!questionRef) return null;
  const fallbackNode: TimelineSummaryNode = questionNode ?? {
    node_key: `question:${questionRef}`,
    kind: "question",
    question_ref: questionRef,
    cycle_ref: null,
    stage: null,
    target_ref: null,
    summary: null,
    status: "pending",
    source_hash: null,
    summarized_source_hash: null,
    updated_at: null,
    sources: [],
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="question-overview-dialog"
        className="max-w-[min(660px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2 mb-0.5">
            <Badge tone="bundle">当前子课题概览</Badge>
            {fallbackNode.milestone ? (
              <Badge tone="accent" className="gap-1">
                <MetaTrace variant="milestone" className="h-3.5 w-3.5" />
                <span>★ 重要发现</span>
              </Badge>
            ) : null}
          </div>
          <DialogTitle>{questionTitle}</DialogTitle>
          <DialogDescription>
            汇总本子课题跨轮核心脉络与已开展轮次（共 {cycles.length} 轮）。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          <RecorderSummaryNode node={fallbackNode} />

          {cycles.length > 0 ? (
            <div className="space-y-2">
              <div className="text-[12px] font-semibold text-mr-ink-secondary">已开展研究轮次</div>
              <ul className="m-0 p-0 list-none divide-y divide-mr-divider border-t border-mr-divider">
                {cycles.map((c) => {
                  const cNode = summaryNodes[`cycle:${c.cycle_ref}`];
                  return (
                    <li key={c.cycle_ref} className="py-2.5 space-y-1 text-[13px]">
                      <div className="flex items-center gap-2 font-semibold text-mr-ink">
                        <span className="font-mono text-[12px] text-mr-accent-fg-soft">
                          {cycleOrdinalLabel(c.ordinal)}
                        </span>
                        {c.reasoning?.transition_label ? (
                          <Badge tone="reasoning">{c.reasoning.transition_label}</Badge>
                        ) : null}
                      </div>
                      {cNode?.summary || c.reasoning?.essence ? (
                        <p className="m-0 text-[12px] leading-[1.58] text-mr-ink-secondary">
                          {cNode?.summary || c.reasoning?.essence}
                        </p>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : null}

          <div className="flex justify-end pt-1">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                onOpenChange(false);
                onOpenQuestionTree(questionRef);
              }}
            >
              <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
              <span>在问题树中查看完整谱系</span>
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── 3. Stage Formal Result Dialog ────────────────────────────────── */

const ACCEPTED_STATUS_ZH: Record<OverviewStageArtifact["status"], string> = {
  accepted: "结果已接纳",
  report_accepted: "报告已接纳",
  skipped: "本轮已跳过",
  unavailable: "结果暂不可用",
};

export type StageResultSelection = {
  cycleRef: string | null;
  stage: OverviewStage;
  epoch: number | null;
};

export function StageResultDialog({
  overview,
  selection,
  summaryNodes,
  onSelect,
  onClose,
  error,
  loading,
  onRetry,
}: {
  overview: ResearchOverviewData | null;
  selection: StageResultSelection | null;
  summaryNodes: Record<string, TimelineSummaryNode>;
  onSelect: (next: StageResultSelection) => void;
  onClose: () => void;
  error?: string | null;
  loading?: boolean;
  onRetry?: () => void;
}) {
  const open = Boolean(selection);
  const currentCycle =
    overview?.cycles.find((c) => c.cycle_ref === overview.cycle_ref) ??
    overview?.cycles.at(-1) ??
    null;
  const cycle = selection?.cycleRef
    ? overview?.cycles.find((c) => c.cycle_ref === selection.cycleRef) ?? currentCycle
    : currentCycle;
  const artifacts = selection
    ? [...(cycle?.stages[selection.stage] ?? [])].sort((a, b) => a.epoch - b.epoch)
    : [];
  const artifact =
    (selection?.epoch != null
      ? artifacts.find((a) => a.epoch === selection.epoch)
      : undefined) ??
    artifacts.at(-1) ??
    null;
  const meta = selection ? STAGE_META[selection.stage] : null;
  const stageSummaryNode =
    selection && cycle ? summaryNodes[`stage:${cycle.cycle_ref}:${selection.stage}`] : undefined;

  return (
    <Dialog open={open} onOpenChange={(isOpen) => !isOpen && onClose()}>
      <DialogContent
        data-testid="stage-result-dialog"
        className="max-w-[min(760px,calc(100vw-2rem))]"
      >
        {selection && meta ? (
          <>
            <DialogHeader>
              <div className="flex flex-wrap items-center gap-2 mb-0.5">
                <Badge tone={meta.tone}>
                  {meta.index} {meta.englishName}
                </Badge>
                <span className="text-[12px] text-mr-ink-muted">
                  {cycleOrdinalLabel(cycle?.ordinal)} · {STAGE_LABELS_ZH[selection.stage]}
                  {artifact ? ` · 记录版本 ${artifact.epoch}` : ""}
                </span>
              </div>
              <DialogTitle>{meta.label} · 正式接纳产物与历史</DialogTitle>
              <DialogDescription>{meta.description}</DialogDescription>
            </DialogHeader>

            <div className="mt-4 space-y-4">
              {/* Cycle & Epoch Switchers */}
              {overview && overview.cycles.length > 0 ? (
                <div className="flex flex-wrap items-center gap-3 text-[12px]">
                  <label className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                    <span>研究轮次</span>
                    <select
                      value={cycle?.cycle_ref ?? ""}
                      onChange={(e) =>
                        onSelect({ ...selection, cycleRef: e.target.value, epoch: null })
                      }
                      className="rounded-[8px] border border-mr-border bg-mr-surface px-2.5 py-1 text-[12px] text-mr-ink"
                    >
                      {overview.cycles.map((c) => (
                        <option key={c.cycle_ref} value={c.cycle_ref}>
                          {cycleOrdinalLabel(c.ordinal)}
                          {c.cycle_ref === overview.cycle_ref ? " · 当前" : ""}
                        </option>
                      ))}
                    </select>
                  </label>

                  {artifacts.length > 1 ? (
                    <label className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                      <span>阶段记录</span>
                      <select
                        value={artifact?.epoch ?? ""}
                        onChange={(e) =>
                          onSelect({ ...selection, epoch: Number(e.target.value) })
                        }
                        className="rounded-[8px] border border-mr-border bg-mr-surface px-2.5 py-1 text-[12px] text-mr-ink"
                      >
                        {artifacts.map((a) => (
                          <option key={a.epoch} value={a.epoch}>
                            版本 {a.epoch} · {ACCEPTED_STATUS_ZH[a.status]}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null}
                </div>
              ) : null}

              {stageSummaryNode ? <RecorderSummaryNode node={stageSummaryNode} /> : null}

              {selection.stage === "idea" && cycle?.idea ? (
                <StageSkeletonBlock stage="idea" idea={cycle.idea} />
              ) : null}
              {selection.stage === "plan" && cycle?.plan ? (
                <StageSkeletonBlock stage="plan" plan={cycle.plan} />
              ) : null}
              {selection.stage === "bundle" && cycle?.bundle_summary ? (
                <StageSkeletonBlock stage="bundle" bundleSummary={cycle.bundle_summary} />
              ) : null}
              {selection.stage === "reasoning" && cycle?.reasoning ? (
                <StageSkeletonBlock stage="reasoning" reasoning={cycle.reasoning} />
              ) : null}

              {artifact ? (
                <div className="space-y-3">
                  <div className="flex items-center gap-2 text-[12px]">
                    <Badge
                      tone={
                        artifact.status === "accepted" || artifact.status === "report_accepted"
                          ? "committed"
                          : artifact.status === "skipped"
                            ? "neutral"
                            : "caution"
                      }
                    >
                      {ACCEPTED_STATUS_ZH[artifact.status]}
                    </Badge>
                    {artifact.reason?.code ? (
                      <span className="font-mono text-mr-ink-muted">{artifact.reason.code}</span>
                    ) : null}
                  </div>

                  <TechnicalDetailsFold
                    label="查看来源依据与完整结构化产物"
                    fields={[
                      { label: "轮次标识", value: cycle?.cycle_ref },
                      { label: "问题标识", value: cycle?.question_ref },
                      { label: "记录版本", value: artifact.epoch },
                      { label: "成果标识", value: artifact.source.outcome_ref },
                      { label: "提交标识", value: artifact.source.commit_ref },
                      { label: "运行标识", value: artifact.source.run_ref },
                    ]}
                    payload={artifact.content ?? undefined}
                  />
                </div>
              ) : loading || (!overview && !error) ? (
                <p role="status" className="m-0 text-[13px] text-mr-ink-muted">
                  正在读取阶段正式结果与历史记录…
                </p>
              ) : (
                <p className="m-0 text-[13px] text-mr-ink-secondary">
                  {error || overview?.status === "limited"
                    ? "阶段结果暂不可用，可稍后重试或查看实时会话过程。"
                    : "该轮次尚无此阶段的正式接纳结果，仍可在右侧查看实时过程流。"}
                </p>
              )}

              {error && onRetry ? (
                <Button variant="outline" size="sm" onClick={onRetry}>
                  重新读取阶段结果
                </Button>
              ) : null}
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
