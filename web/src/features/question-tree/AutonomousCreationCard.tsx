import { GitBranchPlus } from "lucide-react";
import type { AutonomousCreationView } from "@/api";
import { Badge } from "@/design-system/ui";
import { autonomousStatusCopy, objectValue, recordText } from "./helpers";

export type AutonomousCreationCardProps = {
  current: AutonomousCreationView;
  stillMotion: boolean;
};

/**
 * Displays an active autonomous follow-up question creation separately from
 * the accepted Question topology so unaccepted drafts never masquerade as tree nodes.
 * All hashes and owner receipts are strictly folded inside collapsed <details><summary>技术详情</summary>.
 */
export function AutonomousCreationCard({
  current,
  stillMotion,
}: AutonomousCreationCardProps) {
  const proposedQuestion = objectValue(current.proposal?.question);
  const blueprint = objectValue(current.scope?.question_blueprint);
  const anchor = objectValue(current.question_anchor);
  const titleText =
    recordText(proposedQuestion, "title", "objective") ??
    recordText(blueprint, "title", "objective") ??
    "正在形成下一研究问题";
  const isDirect =
    current.acquisition_mode === "direct" ||
    Boolean(current.deepfetch && !current.deepfetch.required);
  const isRunning =
    current.status !== "ready_for_reasoning_resume" &&
    !current.human_request &&
    !anchor;
  const contentReceipt = objectValue(current.content_acceptance?.receipt);
  const literatureRevision = objectValue(current.literature_revision);

  return (
    <article
      data-testid="autonomous-creation-card"
      data-autonomous-creation-state={current.status}
      aria-label="自动形成后续研究问题"
      className="rounded-[14px] border border-mr-accent-border/80 bg-gradient-to-r from-[#F4F3FF] via-white to-white px-4 py-3 shadow-xs space-y-2 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <GitBranchPlus
            className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
            aria-hidden="true"
          />
          <Badge tone={current.human_request ? "caution" : "accent"} dot pulse={isRunning && !stillMotion}>
            {current.human_request
              ? "需人工协助"
              : anchor
                ? "已接纳"
                : "自动形成中"}
          </Badge>
          <span className="text-[13px] font-semibold text-mr-ink truncate">
            {titleText}
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <Badge tone="neutral">
            {isDirect ? "直达路线（免检索）" : "含文献深检索"}
          </Badge>
          {!anchor ? (
            <span className="text-[12px] text-mr-ink-muted whitespace-nowrap">
              正式接纳前不入问题树
            </span>
          ) : null}
        </div>
      </div>

      <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
        {autonomousStatusCopy(current)}
      </p>

      <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/75 px-3 py-2 text-[12px]">
        <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
          技术详情
        </summary>
        <dl className="mt-2 mb-0 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5 text-[12px]">
          <div>
            <dt className="text-mr-ink-muted">上下文标识</dt>
            <dd className="m-0 font-mono text-mr-ink break-all">
              {current.context_ref} (gen {current.generation})
            </dd>
          </div>
          <div>
            <dt className="text-mr-ink-muted">创建状态</dt>
            <dd className="m-0 font-mono text-mr-ink break-all">
              {current.status} · {current.acquisition_mode ?? (isDirect ? "direct" : "deepfetch")}
            </dd>
          </div>
          <div>
            <dt className="text-mr-ink-muted">检查点标识</dt>
            <dd className="m-0 font-mono text-mr-ink break-all">
              {current.checkpoint.ref}
            </dd>
          </div>
          <div>
            <dt className="text-mr-ink-muted">检查点校验值</dt>
            <dd className="m-0 font-mono text-mr-ink break-all">
              {current.checkpoint.hash}
            </dd>
          </div>
          {recordText(current.source, "scientific_outcome_ref") ? (
            <div>
              <dt className="text-mr-ink-muted">来源判断结果</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {recordText(current.source, "scientific_outcome_ref")}
              </dd>
            </div>
          ) : null}
          {current.deepfetch?.request_ref ? (
            <div>
              <dt className="text-mr-ink-muted">DeepFetch 请求</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {current.deepfetch.request_ref}
                {current.deepfetch.run_ref ? ` · ${current.deepfetch.run_ref}` : ""}
              </dd>
            </div>
          ) : null}
          {current.deepfetch?.literature_snapshot_ref ? (
            <div>
              <dt className="text-mr-ink-muted">文献快照</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {current.deepfetch.literature_snapshot_ref}
              </dd>
            </div>
          ) : null}
          {recordText(contentReceipt, "receipt_ref") ? (
            <div>
              <dt className="text-mr-ink-muted">内容接纳回执</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {recordText(contentReceipt, "receipt_ref")}
              </dd>
            </div>
          ) : null}
          {recordText(anchor, "question_ref", "ref") ? (
            <div>
              <dt className="text-mr-ink-muted">已锚定问题编号</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {recordText(anchor, "question_ref", "ref")}
              </dd>
            </div>
          ) : null}
          {recordText(literatureRevision, "revision_ref") ? (
            <div>
              <dt className="text-mr-ink-muted">文献修订版本</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {recordText(literatureRevision, "revision_ref")}
              </dd>
            </div>
          ) : null}
        </dl>
      </details>
    </article>
  );
}
