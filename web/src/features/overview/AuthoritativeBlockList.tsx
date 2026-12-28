import * as React from "react";
import { OctagonAlert } from "lucide-react";
import type { AuthoritativeBlockState } from "@/app/types";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import { Badge, Button, ProgressBar } from "@/design-system/ui";
import {
  formatBlockActionLabel,
  formatBlockScopeLabel,
  TechnicalDetailsFold,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";

export type WiredAuthoritativeBlockListProps = {
  items: readonly AuthoritativeBlock[];
  blockState: AuthoritativeBlockState;
  testId?: string;
  compact?: boolean;
  className?: string;
};

/**
 * Production authoritative block cards wired directly to `useAuthoritativeBlocks` (`props.blocks`):
 * - Whole-card synchronous lock (`data-submitting`, `data-block-locked`, `aria-busy`)
 * - Preserves `submittedBlockGens` lock until authority clears the block or increments generation
 * - Surfaces 409 conflict & error feedback from `blockState.notice`
 */
export function WiredAuthoritativeBlockList({
  items,
  blockState,
  testId,
  compact = false,
  className,
}: WiredAuthoritativeBlockListProps) {
  if (items.length === 0) return null;

  return (
    <div
      role="region"
      aria-label="需要你确认恢复的阻塞项"
      data-testid={testId}
      className={cn("space-y-2.5 min-w-0", className)}
    >
      {blockState.notice ? (
        <div
          role="status"
          data-testid="authoritative-block-notice"
          data-feedback-tone={blockState.notice.tone}
          className={cn(
            "flex items-center justify-between gap-2 rounded-[12px] border-l-[3px] px-3.5 py-2 text-[13px] leading-[1.5]",
            blockState.notice.tone === "caution"
              ? "border-l-[#9A4E07] bg-mr-caution-bg text-mr-caution-fg"
              : blockState.notice.tone === "blocker"
                ? "border-l-[#9E2F2B] bg-mr-blocker-bg text-mr-blocker-fg"
                : "border-l-[#156B54] bg-mr-committed-bg text-mr-committed-fg",
          )}
        >
          <span>{blockState.notice.message}</span>
          <button
            type="button"
            onClick={blockState.clearNotice}
            aria-label="关闭阻塞反馈提示"
            className="rounded-[6px] px-1.5 py-0.5 text-[12px] font-medium hover:bg-black/5 cursor-pointer shrink-0"
          >
            关闭
          </button>
        </div>
      ) : null}

      {items.map((block) => {
        const genKey = `${block.block_id}:${block.generation}`;
        const pendingAction = blockState.pendingByBlockId[block.block_id] ?? null;
        const submittedAction = blockState.submittedBlockGens[genKey] ?? null;
        const cardLocked =
          blockState.isCardLocked(block.block_id, block.generation) ||
          pendingAction !== null ||
          submittedAction !== null;

        return (
          <section
            key={genKey}
            role="alert"
            aria-busy={cardLocked}
            data-block-id={block.block_id}
            data-submitting={cardLocked ? "true" : "false"}
            data-block-locked={cardLocked ? "true" : "false"}
            className="relative overflow-hidden rounded-[16px] border border-mr-blocker-border bg-mr-surface shadow-mr-card min-w-0"
          >
            <div aria-hidden="true" className="h-[3px] w-full bg-[#9E2F2B]" />

            <div
              className={cn(
                "flex flex-wrap items-center justify-between gap-2 border-b border-mr-blocker-border/55 bg-[#FDF5F4]",
                compact ? "px-4 py-2" : "px-5 py-2.5",
              )}
            >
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

              {cardLocked ? (
                <Badge tone="blocker">
                  {pendingAction !== null
                    ? "整卡已锁定 · 正在提交解锁"
                    : "已提交恢复 · 等待权威状态确认"}
                </Badge>
              ) : null}
            </div>

            <div className={cn("bg-mr-surface space-y-2.5", compact ? "px-4 py-3" : "px-5 py-4")}>
              <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
                {block.summary_zh}
              </h4>

              <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                {block.action_hint_zh}
              </p>

              {submittedAction ? (
                <p
                  role="status"
                  className="m-0 rounded-[10px] border-l-[3px] border-l-[#156B54] bg-mr-committed-bg px-3 py-2 text-[12px] leading-[1.5] text-mr-committed-fg"
                >
                  已提交「{formatBlockActionLabel(submittedAction)}」，正在等待系统核验并同步最新状态…
                </p>
              ) : null}

              <div className="pt-0.5">
                <TechnicalDetailsFold
                  leading={
                    <div className="flex flex-wrap items-center gap-2">
                      {block.allowed_actions.map((action, index) => {
                        const isThisPending =
                          blockState.isActionPending(block.block_id, action) ||
                          pendingAction === action;
                        return (
                          <Button
                            key={action}
                            variant={index === 0 ? "danger" : "outline"}
                            size={compact ? "sm" : "md"}
                            disabled={cardLocked}
                            loading={isThisPending}
                            loadingText="正在提交…"
                            onClick={() => void blockState.handleAction(block, action)}
                          >
                            {formatBlockActionLabel(action)}
                          </Button>
                        );
                      })}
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

            {cardLocked ? (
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
      })}
    </div>
  );
}
