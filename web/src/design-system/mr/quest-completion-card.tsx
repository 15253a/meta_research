import * as React from "react";
import { AlertCircle, CheckCircle2, Download, FileCheck2 } from "lucide-react";
import type { QuestCompletionView } from "@/api";
import { Badge } from "@/design-system/ui/badge";
import { Button } from "@/design-system/ui/button";
import { ProgressBar } from "@/design-system/ui/progress";
import { cn } from "@/design-system/lib/cn";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  QUEST_COMPLETION_PHASE_META,
  resolveQuestCompletionPhase,
} from "./semantic";

export type QuestCompletionCardProps = {
  view: QuestCompletionView;
  busyDecision?: "confirmed" | "rejected" | null;
  error?: string | null;
  onDecision?: (
    decision: "confirmed" | "rejected",
    acknowledgePendingGuidance: boolean,
  ) => void | Promise<void>;
  className?: string;
};

function extractCompletionCopy(view: QuestCompletionView) {
  const goalObj =
    typeof view.goal_revision.goal === "object" && view.goal_revision.goal !== null
      ? view.goal_revision.goal
      : null;
  const candidateTitle =
    typeof view.candidate_completion.title === "string" &&
    view.candidate_completion.title.trim()
      ? view.candidate_completion.title.trim()
      : null;
  const goalTitle =
    typeof view.goal_revision.goal === "string" && view.goal_revision.goal.trim()
      ? view.goal_revision.goal.trim()
      : typeof goalObj?.goal === "string" && goalObj.goal.trim()
        ? goalObj.goal.trim()
        : null;
  const completionCriteria =
    typeof view.goal_revision.completion_criteria === "string" &&
    view.goal_revision.completion_criteria.trim()
      ? view.goal_revision.completion_criteria.trim()
      : typeof goalObj?.completion_criteria === "string" &&
          goalObj.completion_criteria.trim()
        ? goalObj.completion_criteria.trim()
        : null;

  let background: string | null = null;
  for (const candidate of [
    view.goal_revision.background,
    goalObj?.background,
    goalObj?.background_and_initial_direction,
  ]) {
    if (typeof candidate === "string" && candidate.trim()) {
      background = candidate.trim();
      break;
    }
  }
  const rationale =
    typeof view.candidate_completion.rationale === "string" &&
    view.candidate_completion.rationale.trim()
      ? view.candidate_completion.rationale.trim()
      : null;

  return {
    title: candidateTitle ?? goalTitle ?? "研究成果已整理完成，请核对后决定是否结束项目",
    rationale,
    background,
    completionCriteria,
  };
}

/**
 * Upgraded Lumen `status-home-delivery-card`: rounded-20px elevated floating card
 * with 5 distinct phase anchors (awaiting warm amber never green, verifying jade-teal beam,
 * ended forest-emerald, rejected/stale slate), pending-guidance callout, and airy deliverable list.
 */
export function QuestCompletionCard({
  view,
  busyDecision = null,
  error = null,
  onDecision,
  className,
}: QuestCompletionCardProps) {
  const phase = resolveQuestCompletionPhase(view);
  const phaseMeta = QUEST_COMPLETION_PHASE_META[phase];
  const copy = React.useMemo(() => extractCompletionCopy(view), [view]);
  const deliverables = Array.isArray(view.candidate_completion.deliverables)
    ? view.candidate_completion.deliverables
    : [];
  const hasPendingGuidance = Boolean(view.pending_guidance?.has_pending);
  const canDecide =
    phase === "awaiting" &&
    view.human_confirmation.preview?.status === "current" &&
    !view.human_confirmation.decision;

  return (
    <section
      aria-label="研究交付物与结题确认"
      data-completion-phase={phase}
      className={cn(
        "relative overflow-hidden rounded-[20px] border border-mr-border bg-mr-surface shadow-mr-elevated min-w-0",
        className,
      )}
    >
      {/* Top 3px phase anchor */}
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

      {/* Document body sections separated by hairlines */}
      <div className="divide-y divide-mr-divider px-5 sm:px-6">
        <div className="py-4 sm:py-5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex items-center gap-2 text-[12px] font-semibold text-mr-ink-secondary">
              {phase === "ended" ? (
                <CheckCircle2 className="h-4 w-4 text-mr-committed-fg shrink-0" aria-hidden="true" />
              ) : (
                <FileCheck2 className="h-4 w-4 text-mr-ink-muted shrink-0" aria-hidden="true" />
              )}
              <span>{phaseMeta.eyebrowText}</span>
            </div>

            <Badge tone={phaseMeta.tone} dot pulse={false}>
              {phaseMeta.badgeText}
            </Badge>
          </div>

          <h4 className="m-0 text-[17px] leading-[1.42] font-semibold tracking-[-0.01em] text-mr-ink">
            {copy.title}
          </h4>

          {copy.rationale ? (
            <p className="m-0 text-[14px] leading-[1.68] text-mr-ink-secondary">{copy.rationale}</p>
          ) : null}

          {phaseMeta.transitionNote ? (
            <p
              role="status"
              className={cn(
                "m-0 rounded-[12px] border-l-[3px] px-4 py-2.5 text-[13px] leading-[1.55]",
                phase === "verifying"
                  ? "border-l-mr-running-pulse bg-mr-running-bg text-mr-running-fg"
                  : "border-l-mr-border-strong bg-mr-surface-subtle text-mr-ink-secondary",
              )}
            >
              {phaseMeta.transitionNote}
            </p>
          ) : null}

          {hasPendingGuidance && phase === "awaiting" ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg px-4 py-3 text-[13px] leading-[1.55] text-mr-caution-fg"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <div className="space-y-0.5">
                <strong className="font-semibold">
                  待审批期间收到新的研究指导或材料（{view.pending_guidance?.pending_count ?? 1} 项）
                </strong>
                <p className="m-0 text-mr-ink">
                  你可以选择让研究据此继续重新评估，也可以在知晓新指导的前提下仍按当前候选结果直接确认结束。
                </p>
              </div>
            </div>
          ) : null}
        </div>

        {copy.background || copy.completionCriteria ? (
          <dl className="m-0 grid grid-cols-1 gap-4 py-4 text-[13px] leading-[1.6] sm:grid-cols-2">
            {copy.background ? (
              <div>
                <dt className="text-[12px] font-medium text-mr-ink-muted">研究背景</dt>
                <dd className="m-0 mt-1 text-mr-ink-secondary">{copy.background}</dd>
              </div>
            ) : null}
            {copy.completionCriteria ? (
              <div>
                <dt className="text-[12px] font-medium text-mr-ink-muted">完成标准</dt>
                <dd className="m-0 mt-1 text-mr-ink-secondary">{copy.completionCriteria}</dd>
              </div>
            ) : null}
          </dl>
        ) : null}

        {deliverables.length > 0 ? (
          <div className="py-4 space-y-2">
            <div className="text-[12px] font-semibold text-mr-ink-secondary mr-tabular">
              {phase === "ended" ? "归档交付文件清单" : "拟交付文件清单"}（{deliverables.length} 项）
            </div>
            <ul className="m-0 divide-y divide-mr-divider p-0 list-none">
              {deliverables.map((item, idx) => {
                const query = item.path ? `?path=${encodeURIComponent(item.path)}` : "";
                const href = `/api/v1/research-assets/${encodeURIComponent(item.version_ref)}/content${query}`;
                return (
                  <li
                    key={`${item.version_ref}:${item.path ?? idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-1 last:pb-0 text-[13px]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="font-medium text-mr-ink">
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

      {/* Bottom decision & technical details slot */}
      <footer className="border-t border-mr-divider bg-mr-surface-subtle/80 px-5 sm:px-6 py-3.5 space-y-2.5">
        {error ? (
          <p
            role="alert"
            className="m-0 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2 text-[13px] text-mr-blocker-fg"
          >
            {error}
          </p>
        ) : null}

        <TechnicalDetailsFold
          label="技术详情与里程碑依据"
          leading={
            canDecide && onDecision ? (
              <div className="flex flex-wrap items-center gap-2">
                {hasPendingGuidance ? (
                  <>
                    <Button
                      variant="primary"
                      loading={busyDecision === "rejected"}
                      loadingText="正在退回研究…"
                      disabled={busyDecision !== null}
                      onClick={() => void onDecision("rejected", false)}
                    >
                      继续研究，重新评估
                    </Button>
                    <Button
                      variant="caution"
                      loading={busyDecision === "confirmed"}
                      loadingText="正在确认…"
                      disabled={busyDecision !== null}
                      onClick={() => void onDecision("confirmed", true)}
                    >
                      仍按当前候选确认结束
                    </Button>
                  </>
                ) : (
                  <>
                    <Button
                      variant="primary"
                      loading={busyDecision === "confirmed"}
                      loadingText="正在确认…"
                      disabled={busyDecision !== null}
                      onClick={() => void onDecision("confirmed", false)}
                    >
                      确认交付并结束研究
                    </Button>
                    <Button
                      variant="outline"
                      loading={busyDecision === "rejected"}
                      loadingText="正在退回研究…"
                      disabled={busyDecision !== null}
                      onClick={() => void onDecision("rejected", false)}
                    >
                      暂不结题，继续研究
                    </Button>
                  </>
                )}
              </div>
            ) : (
              <span className="text-[12px] text-mr-ink-muted">{phaseMeta.eyebrowText}</span>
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
  );
}
