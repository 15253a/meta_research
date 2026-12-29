import * as React from "react";
import { AlertCircle, CheckCircle2, Download, FileCheck2, RefreshCw } from "lucide-react";
import type { QuestCompletionState, ToastHandler } from "@/app/types";
import { describeQuestCompletionState } from "@/runtimeAlerts";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  ProgressBar,
} from "@/design-system/ui";
import { QUEST_COMPLETION_PHASE_META, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { extractCompletionCopy } from "./overviewHelpers";

export type QuestCompletionModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  completion: QuestCompletionState;
  onToast: ToastHandler;
};

/**
 * 5-state Quest Completion confirmation & archive modal wired to `useQuestCompletion`:
 * - Distinguishes `awaiting`, `verifying`, `ended`, `rejected`, `stale`
 * - Multi-paragraph Goal background (`whitespace-pre-line`)
 * - Deliverables direct download list
 * - `pending_guidance?.has_pending` guard: primary `"继续研究，重新评估"` vs secondary `"仍按当前结果确认结束"`
 * - Synchronous dual-button disable lock (`"正在确认…"`)
 */
export function QuestCompletionModal({
  open,
  onOpenChange,
  completion,
}: QuestCompletionModalProps) {
  const [pendingDecision, setPendingDecision] = React.useState<"confirmed" | "rejected" | null>(
    null,
  );
  const submittingRef = React.useRef(false);

  React.useEffect(() => {
    if (!open) {
      setPendingDecision(null);
      submittingRef.current = false;
    }
  }, [open]);

  const view = completion.completion;
  const phaseSummary = view ? describeQuestCompletionState(view) : null;
  const phase = phaseSummary?.phase ?? "awaiting";
  const phaseMeta = QUEST_COMPLETION_PHASE_META[phase];
  const copy = React.useMemo(() => (view ? extractCompletionCopy(view) : null), [view]);

  const deliverables = Array.isArray(view?.candidate_completion.deliverables)
    ? view.candidate_completion.deliverables
    : [];
  const hasPendingGuidance = Boolean(view?.pending_guidance?.has_pending);
  const canDecide =
    Boolean(view) &&
    phase === "awaiting" &&
    view?.human_confirmation.preview?.status === "current" &&
    !view?.human_confirmation.decision;

  const isLocked = completion.submitting || pendingDecision !== null;

  const handleDecision = async (
    decision: "confirmed" | "rejected",
    acknowledgePendingGuidance: boolean,
  ) => {
    if (submittingRef.current || isLocked) return;
    submittingRef.current = true;
    setPendingDecision(decision);
    try {
      await completion.submitDecision(decision, { acknowledgePendingGuidance });
    } finally {
      submittingRef.current = false;
      setPendingDecision(null);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="quest-completion-modal"
        className="max-w-[min(780px,calc(100vw-2rem))] p-0 overflow-hidden"
      >
        <DialogHeader className="m-0 rounded-none px-6 py-4">
          <DialogTitle>项目结题与交付审阅</DialogTitle>
          <DialogDescription>
            对照原始研究目标、研究背景、完成标准与交付文件清单，决定正式归档结束或继续评估。
          </DialogDescription>
        </DialogHeader>

        <div className="p-5 max-h-[76vh] overflow-y-auto mr-pane-scroll">
          {!view && completion.loading ? (
            <div className="rounded-[16px] border border-mr-border bg-mr-surface-subtle/60 p-6 text-center space-y-2">
              <ProgressBar
                label="正在准备结题确认卡"
                indeterminate
                tone="running"
                size="xs"
              />
              <p className="m-0 text-[13px] text-mr-ink-secondary">
                正在读取结题确认预览与交付物清单…
              </p>
            </div>
          ) : !view ? (
            <div className="rounded-[16px] border border-mr-border bg-mr-surface p-5 space-y-3">
              <p className="m-0 text-[14px] font-semibold text-mr-ink">
                {completion.error ? "暂时未能读取结题确认视图" : "当前没有待确认或已归档的结题记录"}
              </p>
              {completion.error ? (
                <p role="alert" className="m-0 text-[13px] text-mr-blocker-fg">
                  {completion.error}
                </p>
              ) : null}
              <Button
                variant="outline"
                size="sm"
                onClick={() => void completion.openConfirmation()}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重新读取</span>
              </Button>
            </div>
          ) : (
            <section
              aria-label="研究交付物与结题确认"
              data-completion-phase={phase}
              data-card-state={phaseSummary?.cardState ?? "awaiting_quest_completion"}
              className="relative overflow-hidden rounded-[20px] border border-mr-border bg-mr-surface shadow-mr-card min-w-0"
            >
              {/* Top 3px Phase Anchor */}
              {phase === "verifying" ? (
                <ProgressBar
                  label="结题最终核验与归档进行中"
                  indeterminate
                  tone="running"
                  size="xs"
                  flush
                  className="h-[3px] [&>[role=progressbar]]:h-[3px]"
                />
              ) : phase === "awaiting" ? (
                <div aria-hidden="true" className="h-[3px] w-full bg-[#9A4E07]" />
              ) : phase === "ended" ? (
                <div aria-hidden="true" className="h-[3px] w-full bg-[#156B54]" />
              ) : (
                <div aria-hidden="true" className="h-[3px] w-full bg-[#8D98AD]" />
              )}

              <div className="divide-y divide-mr-divider px-5 sm:px-6">
                {/* Summary Head */}
                <div className="py-4 sm:py-5 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="inline-flex items-center gap-2 text-[12px] font-semibold text-mr-ink-secondary">
                      {phase === "ended" ? (
                        <CheckCircle2
                          className="h-4 w-4 text-mr-committed-fg shrink-0"
                          aria-hidden="true"
                        />
                      ) : (
                        <FileCheck2
                          className="h-4 w-4 text-mr-ink-muted shrink-0"
                          aria-hidden="true"
                        />
                      )}
                      <span>{phaseSummary?.eyebrowText ?? phaseMeta.eyebrowText}</span>
                    </div>

                    <Badge tone={phaseMeta.tone} dot>
                      {phaseSummary?.badgeText ?? phaseMeta.badgeText}
                    </Badge>
                  </div>

                  <h3 className="m-0 text-[17px] leading-[1.42] font-semibold tracking-[-0.01em] text-mr-ink">
                    {copy?.title}
                  </h3>

                  {copy?.rationale ? (
                    <p className="m-0 text-[14px] leading-[1.68] text-mr-ink-secondary whitespace-pre-line">
                      {copy.rationale}
                    </p>
                  ) : null}

                  {phaseSummary?.transitionNote ? (
                    <p
                      role="status"
                      data-phase={phase}
                      className={cn(
                        "m-0 rounded-[12px] border-l-[3px] px-4 py-2.5 text-[13px] leading-[1.55]",
                        phase === "verifying"
                          ? "border-l-[#159987] bg-mr-running-bg text-mr-running-fg"
                          : "border-l-mr-border-strong bg-mr-surface-subtle text-mr-ink-secondary",
                      )}
                    >
                      {phaseSummary.transitionNote}
                    </p>
                  ) : null}

                  {hasPendingGuidance && phase === "awaiting" ? (
                    <div
                      role="alert"
                      data-testid="completion-pending-guidance-guard"
                      className="flex items-start gap-2.5 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-4 py-3 text-[13px] leading-[1.55] text-mr-caution-fg"
                    >
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      <div className="space-y-0.5">
                        <strong className="font-semibold">
                          待审批期间收到新的研究指导或材料（
                          {view.pending_guidance?.pending_count ?? 1} 项）
                        </strong>
                        <p className="m-0 text-mr-ink">
                          你可以优先让研究据此继续重新评估，也可以在知晓新指导的前提下仍按当前结果确认结束。
                        </p>
                      </div>
                    </div>
                  ) : null}
                </div>

                {/* Multi-Paragraph Goal Background & Completion Criteria */}
                {copy?.background || copy?.completionCriteria ? (
                  <dl className="m-0 grid grid-cols-1 gap-4 py-4 text-[13px] leading-[1.65] sm:grid-cols-2">
                    {copy.background ? (
                      <div data-testid="completion-goal-background">
                        <dt className="text-[12px] font-semibold text-mr-ink-muted">研究背景</dt>
                        <dd className="m-0 mt-1 text-mr-ink-secondary whitespace-pre-line">
                          {copy.background}
                        </dd>
                      </div>
                    ) : null}
                    {copy.completionCriteria ? (
                      <div>
                        <dt className="text-[12px] font-semibold text-mr-ink-muted">完成标准</dt>
                        <dd className="m-0 mt-1 text-mr-ink-secondary whitespace-pre-line">
                          {copy.completionCriteria}
                        </dd>
                      </div>
                    ) : null}
                  </dl>
                ) : null}

                {/* Deliverables Download List */}
                {deliverables.length > 0 ? (
                  <div className="py-4 space-y-2" data-testid="completion-deliverables-list">
                    <div className="text-[12px] font-semibold text-mr-ink-secondary mr-tabular">
                      {phase === "ended" ? "归档交付文件清单" : "拟交付文件清单"}（
                      {deliverables.length} 项）
                    </div>
                    <ul className="m-0 divide-y divide-mr-divider p-0 list-none">
                      {deliverables.map((item, idx) => {
                        const query = item.path ? `?path=${encodeURIComponent(item.path)}` : "";
                        const href = `/api/v1/research-assets/${encodeURIComponent(
                          item.version_ref,
                        )}/content${query}`;
                        return (
                          <li
                            key={`${item.version_ref}:${item.path ?? idx}`}
                            className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-1 last:pb-0 text-[13px]"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="font-medium text-mr-ink break-words">
                                {item.title || item.path || item.version_ref}
                              </div>
                              {item.path ? (
                                <div className="font-mono text-[12px] text-mr-ink-muted break-all">
                                  {item.path}
                                </div>
                              ) : null}
                            </div>
                            <a
                              href={href}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1.5 rounded-[9px] px-2.5 py-1 text-[12px] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft-hover transition-colors shrink-0"
                            >
                              <Download className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>下载原件</span>
                            </a>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : null}
              </div>

              {/* Decision Controls & Technical Details */}
              <footer className="border-t border-mr-divider bg-mr-surface-subtle/80 px-5 sm:px-6 py-3.5 space-y-2.5">
                {completion.error ? (
                  <p
                    role="alert"
                    className="m-0 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2 text-[13px] text-mr-blocker-fg"
                  >
                    {completion.error}
                  </p>
                ) : null}

                {canDecide ? (
                  <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
                    确认结束后，系统将封存本次研究结论与交付物；若认为证据尚不充分，可选择继续研究并退回重新评估。
                  </p>
                ) : null}

                <TechnicalDetailsFold
                  label="技术详情与里程碑依据"
                  leading={
                    canDecide ? (
                      <div
                        className="flex flex-wrap items-center gap-2"
                        aria-busy={isLocked}
                      >
                        {hasPendingGuidance ? (
                          <>
                            <Button
                              variant="primary"
                              loading={pendingDecision === "rejected"}
                              loadingText="正在退回研究…"
                              disabled={isLocked}
                              onClick={() => void handleDecision("rejected", false)}
                            >
                              继续研究，重新评估
                            </Button>
                            <Button
                              variant="caution"
                              loading={pendingDecision === "confirmed"}
                              loadingText="正在确认…"
                              disabled={isLocked}
                              onClick={() => void handleDecision("confirmed", true)}
                            >
                              仍按当前结果确认结束
                            </Button>
                          </>
                        ) : (
                          <>
                            <Button
                              variant="primary"
                              loading={pendingDecision === "confirmed"}
                              loadingText="正在确认…"
                              disabled={isLocked}
                              onClick={() => void handleDecision("confirmed", false)}
                            >
                              确认交付并结束研究
                            </Button>
                            <Button
                              variant="outline"
                              loading={pendingDecision === "rejected"}
                              loadingText="正在退回研究…"
                              disabled={isLocked}
                              onClick={() => void handleDecision("rejected", false)}
                            >
                              暂不结题，继续研究
                            </Button>
                          </>
                        )}
                      </div>
                    ) : (
                      <span className="text-[12px] text-mr-ink-muted">
                        {phaseSummary?.eyebrowText ?? phaseMeta.eyebrowText}
                      </span>
                    )
                  }
                  fields={[
                    { label: "结题上下文", value: view.context_ref },
                    { label: "候选交付", value: view.candidate_completion_ref },
                    { label: "项目状态", value: view.quest.status },
                    { label: "预览标识", value: view.human_confirmation.preview?.ref },
                    { label: "目标修订", value: view.goal_revision.goal_revision_ref },
                  ]}
                />
              </footer>
            </section>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
