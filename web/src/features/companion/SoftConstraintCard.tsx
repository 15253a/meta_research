import * as React from "react";
import { Compass, RotateCcw } from "lucide-react";
import {
  withdrawSoftConstraint,
  type CompanionSoftConstraint,
  type GoalGuidanceAlignment,
  type GuidanceDelivery,
} from "@/api";
import { setWorkMaterialVisibility } from "@/workMaterialApi";
import { Badge, Button } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";
import {
  formatStrengthSummary,
  humanizeCompanionError,
  isPlainRecord,
  readDocumentText,
} from "./companionAdapters";
import { WorkMaterialReferencesList } from "./WorkMaterialTreatmentView";

export type SoftConstraintCardProps = {
  constraint: CompanionSoftConstraint;
  alignment: GoalGuidanceAlignment | null;
  onChanged: () => void;
  onToast?: (message: string, tone?: "neutral" | "committed" | "caution" | "blocker") => void;
};

function GuidanceDeliveryItem({ delivery }: { delivery: GuidanceDelivery }) {
  const treatment = delivery.treatment;
  const scopeFeedback = delivery as GuidanceDelivery & {
    background_only?: boolean;
    scope_confirmation?: string;
  };
  const stateLabel = treatment
    ? "已处理"
    : delivery.read_at
      ? "已读"
      : "已保存 / 推送中";
  const badgeTone = treatment
    ? "committed"
    : delivery.read_at
      ? "accent"
      : "pending";

  return (
    <li className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle p-2.5 space-y-1.5 text-[12px]">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <span className="font-semibold text-mr-ink">
          {delivery.root_kind.toUpperCase()} · {stateLabel}
        </span>
        <Badge tone={badgeTone}>{stateLabel}</Badge>
      </div>

      {delivery.received_at && !delivery.read_at && !treatment ? (
        <p className="m-0 text-mr-ink-muted">已送达接收工作，等待读取。</p>
      ) : null}
      {scopeFeedback.background_only ? (
        <p className="m-0 text-mr-ink-secondary">
          这项工作仅将指导作为背景阅读，未在确认范围内应用。
        </p>
      ) : null}
      {scopeFeedback.scope_confirmation === "legacy_unconfirmed" ? (
        <p className="m-0 text-mr-ink-muted">历史指导缺少范围确认记录。</p>
      ) : null}
      {!delivery.needs_treatment ? (
        <p className="m-0 text-mr-ink-secondary">本工作继续履行既有指导。</p>
      ) : null}

      {treatment ? (
        <dl className="m-0 space-y-1 leading-[1.5]">
          <div>
            <dt className="font-medium text-mr-ink-muted">理解</dt>
            <dd className="m-0 text-mr-ink">{treatment.understanding}</dd>
          </div>
          <div>
            <dt className="font-medium text-mr-ink-muted">调整</dt>
            <dd className="m-0 text-mr-ink">{treatment.changes}</dd>
          </div>
          <div>
            <dt className="font-medium text-mr-ink-muted">继续工作</dt>
            <dd className="m-0 text-mr-ink">{treatment.continuing_work}</dd>
          </div>
          <div>
            <dt className="font-medium text-mr-ink-muted">理由</dt>
            <dd className="m-0 text-mr-ink">{treatment.reasons}</dd>
          </div>
        </dl>
      ) : null}

      {treatment?.goal_update_pending ? (
        <p className="m-0 text-mr-caution-fg">反馈当时：目标更新待对齐</p>
      ) : null}

      <details className="text-[12px] text-mr-ink-muted">
        <summary className="cursor-pointer font-medium hover:text-mr-accent-fg-soft">
          技术详情
        </summary>
        <dl className="mt-1.5 mb-0 space-y-1 font-mono text-[12px] text-mr-ink">
          <div>
            <dt className="inline text-mr-ink-muted">工作：</dt>
            <dd className="inline m-0 break-all">{delivery.run_ref}</dd>
          </div>
          <div>
            <dt className="inline text-mr-ink-muted">操作：</dt>
            <dd className="inline m-0 break-all">{delivery.operation_ref}</dd>
          </div>
          {treatment ? (
            <div>
              <dt className="inline text-mr-ink-muted">回执：</dt>
              <dd className="inline m-0 break-all">
                {treatment.receipt.receipt_ref}
              </dd>
            </div>
          ) : null}
        </dl>
      </details>
    </li>
  );
}

export function SoftConstraintCard({
  constraint,
  alignment,
  onChanged,
  onToast,
}: SoftConstraintCardProps) {
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<{ summary: string; code: string } | null>(
    null,
  );

  const text =
    constraint.text ??
    constraint.content ??
    readDocumentText(constraint.guidance, "text") ??
    "";
  const understanding = readDocumentText(
    constraint.guidance,
    "assistant_understanding",
  );
  const semanticScope = isPlainRecord(constraint.guidance?.semantic_scope)
    ? constraint.guidance.semantic_scope
    : null;
  const strength = constraint.strength ?? 3;
  const deliveryCount = constraint.deliveries?.length ?? 0;
  const materialCount =
    constraint.work_materials?.reduce(
      (sum, receipt) => sum + receipt.references.length,
      0,
    ) ?? 0;
  const isActive = constraint.status === "active";
  const [expanded, setExpanded] = React.useState(
    () => materialCount > 0 && isActive,
  );

  const handleWithdraw = async () => {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await withdrawSoftConstraint(constraint);
      onToast?.("已撤回该条研究指导。", "neutral");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "撤回指导失败，当前状态保持不变，可稍后重试。"),
      );
    } finally {
      setPending(false);
    }
  };

  return (
    <article
      className={cn(
        "lumen-constraint rounded-[14px] border bg-white/95 shadow-[0_3px_12px_rgba(64,61,137,0.06)] transition-colors",
        isActive ? "border-[#D8D6F5]" : "border-mr-border bg-mr-surface-subtle/80",
      )}
    >
      <details
        className="assistant-fold group"
        open={expanded}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
      >
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Compass
                className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                aria-hidden="true"
              />
              <span className="font-semibold text-mr-ink-secondary">
                人类指导 · {isActive ? "生效中" : "已撤回"}
                {deliveryCount > 0 ? ` · ${deliveryCount} 条回执` : ""}
              </span>
              <Badge tone={isActive ? "accent" : "cancelled"}>
                力度 {formatStrengthSummary(strength)}
              </Badge>
            </div>
            {text ? (
              <p className="m-0 line-clamp-2 text-[13px] leading-[1.5] text-mr-ink">
                {text}
              </p>
            ) : null}
          </div>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2.5 text-[12px]">
          {text ? (
            <p className="m-0 whitespace-pre-wrap break-words text-[13px] leading-[1.6] text-mr-ink">
              {text}
            </p>
          ) : null}

          {understanding ? (
            <div className="rounded-[9px] bg-mr-surface-subtle px-2.5 py-2 text-mr-ink-secondary">
              <span className="font-medium text-mr-ink-muted">确认时的理解：</span>
              <span>{understanding}</span>
            </div>
          ) : null}

          <div className="text-mr-ink-secondary">
            {semanticScope ? (
              <span>
                确认范围 ·{" "}
                <span className="font-medium text-mr-ink">
                  {Object.values(semanticScope)
                    .filter((v) => typeof v === "string" && v.trim())
                    .join(" · ")}
                </span>
              </span>
            ) : (
              <span className="text-mr-ink-muted">历史指导 · 未记录范围确认</span>
            )}
          </div>

          {constraint.work_materials && constraint.work_materials.length > 0 ? (
            <WorkMaterialReferencesList
              receipts={constraint.work_materials}
              onToggleVisibility={async (referenceRef, visible) => {
                await setWorkMaterialVisibility(referenceRef, visible);
                onToast?.(
                  visible ? "已恢复材料对研究可见。" : "已将材料设为对研究隐藏。",
                  "neutral",
                );
                onChanged();
              }}
            />
          ) : null}

          {alignment ? (
            <div
              className={cn(
                "rounded-[9px] px-2.5 py-1.5 text-[12px]",
                alignment.status === "aligned"
                  ? "bg-mr-committed-bg text-mr-committed-fg"
                  : "bg-mr-caution-bg text-mr-caution-fg",
              )}
            >
              {alignment.status === "aligned"
                ? `Quest 已在 ${alignment.aligned_revision ?? "当前版本"} 对齐；当前版本 ${alignment.current_revision}。`
                : "Quest 全局目标更新待对齐。"}
            </div>
          ) : null}

          {constraint.deliveries && constraint.deliveries.length > 0 ? (
            <ul className="m-0 p-0 list-none space-y-2">
              {constraint.deliveries.map((delivery) => (
                <GuidanceDeliveryItem
                  key={delivery.delivery_ref}
                  delivery={delivery}
                />
              ))}
            </ul>
          ) : (
            <p className="m-0 text-mr-ink-muted">
              已保存，待适用研究工作接续；尚无读取或处理回执。
            </p>
          )}

          {constraint.source_proposal_ref || constraint.constraint_ref ? (
            <details className="text-[12px] text-mr-ink-muted">
              <summary className="cursor-pointer font-medium hover:text-mr-accent-fg-soft">
                技术详情
              </summary>
              <dl className="mt-1.5 mb-0 space-y-1 font-mono text-[12px] text-mr-ink">
                {constraint.constraint_ref ? (
                  <div>
                    <dt className="inline text-mr-ink-muted">指导编号：</dt>
                    <dd className="inline m-0 break-all">
                      {constraint.constraint_ref} (r{constraint.revision ?? 1})
                    </dd>
                  </div>
                ) : null}
                {constraint.source_proposal_ref ? (
                  <div>
                    <dt className="inline text-mr-ink-muted">来源建议：</dt>
                    <dd className="inline m-0 break-all">
                      source · {constraint.source_proposal_ref}
                    </dd>
                  </div>
                ) : null}
                {constraint.receipt_ref ? (
                  <div>
                    <dt className="inline text-mr-ink-muted">回执：</dt>
                    <dd className="inline m-0 break-all">{constraint.receipt_ref}</dd>
                  </div>
                ) : null}
              </dl>
            </details>
          ) : null}

          {isActive &&
          constraint.constraint_ref &&
          constraint.revision !== undefined ? (
            <div className="flex items-center justify-end pt-1">
              <Button
                variant="outline"
                size="sm"
                loading={pending}
                loadingText="撤回中…"
                onClick={() => void handleWithdraw()}
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>撤回指导</span>
              </Button>
            </div>
          ) : null}

          {error ? (
            <div
              role="alert"
              className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-mr-blocker-fg space-y-1"
            >
              <div>{error.summary}</div>
              <details>
                <summary className="cursor-pointer font-medium">技术详情</summary>
                <code className="mt-1 block break-all font-mono text-[12px]">
                  {error.code}
                </code>
              </details>
            </div>
          ) : null}
        </div>
      </details>
    </article>
  );
}
