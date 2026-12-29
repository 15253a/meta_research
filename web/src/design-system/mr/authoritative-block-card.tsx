import * as React from "react";
import { OctagonAlert } from "lucide-react";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import { Badge } from "@/design-system/ui/badge";
import { Button } from "@/design-system/ui/button";
import { ProgressBar } from "@/design-system/ui/progress";
import { cn } from "@/design-system/lib/cn";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  createBlockCardLockController,
  formatBlockActionLabel,
  formatBlockScopeLabel,
  type BlockCardLockController,
} from "./semantic";

export type AuthoritativeBlockCardProps = {
  block: AuthoritativeBlock;
  lockController?: BlockCardLockController;
  onAction: (block: AuthoritativeBlock, action: string) => Promise<void> | void;
  className?: string;
};

/**
 * Lumen Workspace 2.0 authoritative runtime block card:
 * rounded-16px floating white card + top 3px coral-brick anchor (#9E2F2B) + faint blush eyebrow
 * + solid coral-brick primary action + whole-card synchronous lock & 409 conflict feedback.
 */
export function AuthoritativeBlockCard({
  block,
  lockController,
  onAction,
  className,
}: AuthoritativeBlockCardProps) {
  const internalLockRef = React.useRef<BlockCardLockController | null>(null);
  if (!internalLockRef.current) {
    internalLockRef.current = createBlockCardLockController();
  }
  const controller = lockController ?? internalLockRef.current;

  const [pendingAction, setPendingAction] = React.useState<string | null>(null);
  const [feedback, setFeedback] = React.useState<{
    tone: "conflict" | "error" | "resolved";
    text: string;
  } | null>(null);

  const locked = pendingAction !== null || controller.isCardLocked(block.block_id);

  const handleClick = async (action: string) => {
    if (!controller.tryAcquire(block.block_id, action)) {
      return;
    }
    setPendingAction(action);
    setFeedback(null);
    try {
      await onAction(block, action);
      setFeedback({
        tone: "resolved",
        text: `已提交「${formatBlockActionLabel(action)}」，正在刷新最新运行状态…`,
      });
    } catch (error) {
      const status =
        error && typeof error === "object" && "httpStatus" in error
          ? (error as { httpStatus?: unknown }).httpStatus
          : null;
      if (status === 409) {
        setFeedback({
          tone: "conflict",
          text: "该阻塞状态已发生变更（409 版本代次冲突），系统已自动刷新最新状态，请核对后再操作。",
        });
      } else {
        setFeedback({
          tone: "error",
          text:
            error instanceof Error && error.message
              ? `未能完成操作（${error.message}），请确认后台状态后重试。`
              : "操作未能完成，请重试。",
        });
      }
    } finally {
      controller.release(block.block_id);
      setPendingAction(null);
    }
  };

  return (
    <section
      role="alert"
      aria-busy={locked || undefined}
      data-block-id={block.block_id}
      data-block-locked={locked ? "true" : "false"}
      className={cn(
        "relative overflow-hidden rounded-[16px] border border-mr-blocker-border bg-mr-surface shadow-mr-card min-w-0",
        className,
      )}
    >
      {/* Solid 3px coral-brick top anchor */}
      <div aria-hidden="true" className="h-[3px] w-full bg-[#9E2F2B]" />

      {/* Subtle blush eyebrow strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-blocker-border/55 bg-[#FDF5F4] px-5 py-2.5">
        <div className="flex flex-wrap items-center gap-2 text-[12px] leading-[1.35]">
          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-blocker-fg">
            <OctagonAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{formatBlockScopeLabel(block.scope_kind)}</span>
          </span>
          <span aria-hidden="true" className="text-mr-ink-muted">
            ·
          </span>
          <span className="font-mono text-mr-ink-secondary mr-tabular">
            代次 #{block.generation}
          </span>
        </div>

        {locked ? (
          <Badge tone="blocker">整卡已锁定 · 正在提交解锁</Badge>
        ) : null}
      </div>

      <div className="px-5 py-4 space-y-3 bg-mr-surface">
        <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
          {block.summary_zh}
        </h4>

        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
          {block.action_hint_zh}
        </p>

        {feedback ? (
          <div
            role="status"
            data-feedback-tone={feedback.tone}
            className={cn(
              "rounded-[12px] border-l-[3px] px-3.5 py-2.5 text-[13px] leading-[1.55]",
              feedback.tone === "conflict"
                ? "border-l-[#9A4E07] bg-mr-caution-bg text-mr-caution-fg"
                : feedback.tone === "error"
                  ? "border-l-[#9E2F2B] bg-mr-blocker-bg text-mr-blocker-fg"
                  : "border-l-mr-committed-fg bg-mr-committed-bg text-mr-committed-fg",
            )}
          >
            {feedback.text}
          </div>
        ) : null}

        <div className="pt-1">
          <TechnicalDetailsFold
            leading={
              <div className="flex flex-wrap items-center gap-2">
                {block.allowed_actions.map((action, index) => (
                  <Button
                    key={action}
                    variant={index === 0 ? "danger" : "outline"}
                    size="md"
                    disabled={locked}
                    loading={pendingAction === action}
                    loadingText="处理中…"
                    onClick={() => void handleClick(action)}
                  >
                    {formatBlockActionLabel(action)}
                  </Button>
                ))}
              </div>
            }
            fields={[
              { label: "阻塞标识", value: block.block_id },
              { label: "作用范围", value: `${block.scope_kind}:${block.scope_ref}` },
              { label: "原因代码", value: block.block_reason },
              { label: "预期代次", value: block.generation },
              { label: "关联运行", value: block.run_ref },
              { label: "关联资源", value: block.resource_key },
            ]}
          />
        </div>
      </div>

      {locked ? (
        <ProgressBar
          label="正在核验代次并解除权威阻塞"
          indeterminate
          tone="blocker"
          size="xs"
          flush
        />
      ) : null}
    </section>
  );
}
