import * as React from "react";
import { Ban, CheckCircle2, Clock, Globe, Hand, KeyRound, ShieldAlert, Wrench } from "lucide-react";
import type { HumanRequestItem } from "@/api";
import { Badge } from "@/design-system/ui/badge";
import { Button } from "@/design-system/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/design-system/ui/dialog";
import { Textarea } from "@/design-system/ui/textarea";
import { cn } from "@/design-system/lib/cn";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  describeHighRiskAuthorization,
  HUMAN_REQUEST_KIND_META,
  HUMAN_REQUEST_STATUS_META,
} from "./semantic";

const KIND_ICONS: Record<HumanRequestItem["kind"], React.ComponentType<{ className?: string }>> = {
  library_reconnect: Globe,
  external_material_api_access: KeyRound,
  offline_action: Hand,
  capability_authorization: ShieldAlert,
  system_operation_help: Wrench,
  research_time_extension: Clock,
};

function requestScopeLabel(request: HumanRequestItem): string {
  return request.direct_waiters?.some((waiter) => waiter.wait_scope === "quest")
    ? "影响整个研究"
    : "只影响相关任务";
}

export type HumanRequestCardProps = {
  request: HumanRequestItem;
  onRespond?: (requestRef: string) => void;
  actionLabel?: string;
  className?: string;
};

/**
 * Covers all 6 real HumanRequestItem["kind"] categories and impact scope in Lumen rounded-16px
 * floating cards with crisp eyebrow metadata, hairline acceptance checklist, and TechnicalDetailsFold.
 */
export function HumanRequestCard({
  request,
  onRespond,
  actionLabel = "查看并回应",
  className,
}: HumanRequestCardProps) {
  const kindMeta = HUMAN_REQUEST_KIND_META[request.kind];
  const statusMeta = HUMAN_REQUEST_STATUS_META[request.status];
  const KindIcon = KIND_ICONS[request.kind];
  const impactScope = requestScopeLabel(request);
  const affectsWholeQuest = impactScope === "影响整个研究";

  return (
    <article
      data-request-ref={request.request_ref}
      data-request-kind={request.kind}
      data-request-status={request.status}
      className={cn(
        "rounded-[16px] border border-mr-border bg-mr-surface px-5 py-4 space-y-2.5 shadow-mr-card transition-[border-color,box-shadow] duration-150 hover:shadow-mr-card-hover min-w-0",
        request.status === "open" && "border-l-[3px] border-l-[#9A4E07]",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] leading-[1.35]">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          <KindIcon className="h-3.5 w-3.5 shrink-0 text-mr-ink-secondary" aria-hidden="true" />
          <span className="font-semibold text-mr-ink-secondary">{kindMeta.label}</span>
          <span aria-hidden="true" className="text-mr-ink-muted">
            ·
          </span>
          <span
            className={cn(
              "font-medium",
              affectsWholeQuest ? "text-mr-caution-fg" : "text-mr-ink-muted",
            )}
          >
            {impactScope}
          </span>
        </div>

        <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
      </div>

      <h4 className="m-0 text-[14px] leading-[1.55] font-semibold text-mr-ink">
        {request.obligation}
      </h4>

      {request.business_purpose ? (
        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
          <strong className="font-medium text-mr-ink">研究背景：</strong>
          {request.business_purpose}
        </p>
      ) : null}

      {request.acceptance_conditions && request.acceptance_conditions.length > 0 ? (
        <div className="border-t border-mr-divider pt-2.5 space-y-1.5">
          <div className="text-[12px] font-medium text-mr-ink-muted">恢复推进所需条件</div>
          <ul className="m-0 divide-y divide-mr-divider p-0 list-none text-[13px] leading-[1.5] text-mr-ink-secondary">
            {request.acceptance_conditions.map((cond, idx) => (
              <li key={idx} className="flex items-start gap-2 py-1.5 first:pt-0 last:pb-0">
                <span
                  aria-hidden="true"
                  className="mt-2 h-1.5 w-1.5 rounded-full bg-mr-border-strong shrink-0"
                />
                <span>{cond}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="border-t border-mr-divider pt-2.5">
        <TechnicalDetailsFold
          leading={
            onRespond && request.status === "open" ? (
              <Button variant="primary" size="sm" onClick={() => onRespond(request.request_ref)}>
                {actionLabel}
              </Button>
            ) : (
              <span className="text-[12px] text-mr-ink-muted">
                {request.status === "open" ? "等待人类回应" : "记录已归档"}
              </span>
            )
          }
          fields={[
            { label: "请求标识", value: request.request_ref },
            { label: "请求类型", value: request.kind },
            { label: "修订版本", value: request.revision },
            { label: "发起主体", value: request.issuer },
          ]}
        />
      </div>
    </article>
  );
}

export type HighRiskAuthDecision = "approved" | "declined" | "deferred";

export type HighRiskAuthCardProps = {
  request: HumanRequestItem;
  authorization: Record<string, unknown>;
  disabled?: boolean;
  onDecision?: (decision: HighRiskAuthDecision, note: string) => void | Promise<void>;
  className?: string;
};

/**
 * Lumen Workspace 2.0 natural-language high-risk / capability authorization card:
 * rounded-16px floating surface + top 3px warm amber anchor + 2-column hairline consequence comparison
 * + solid warm amber CTA launching the Lumen lavender-header secondary Radix confirmation Dialog.
 */
export function HighRiskAuthCard({
  request,
  authorization,
  disabled = false,
  onDecision,
  className,
}: HighRiskAuthCardProps) {
  const description = React.useMemo(
    () => describeHighRiskAuthorization(authorization, request),
    [authorization, request],
  );
  const [reviewOpen, setReviewOpen] = React.useState(false);
  const [note, setNote] = React.useState("");
  const [submitting, setSubmitting] = React.useState<HighRiskAuthDecision | null>(null);
  const [lastDecision, setLastDecision] = React.useState<HighRiskAuthDecision | null>(null);

  const runDecision = async (decision: HighRiskAuthDecision) => {
    if (submitting || disabled) return;
    setSubmitting(decision);
    try {
      await onDecision?.(decision, note.trim());
      setLastDecision(decision);
      setReviewOpen(false);
    } finally {
      setSubmitting(null);
    }
  };

  return (
    <section
      aria-label="高风险与专项能力授权审阅"
      data-auth-mode={description.isSingleHighRiskTarget ? "single_target" : "general_capability"}
      className={cn(
        "relative overflow-hidden rounded-[16px] border border-mr-border bg-mr-surface shadow-mr-card min-w-0",
        className,
      )}
    >
      {/* Solid 3px warm amber-gold top anchor */}
      <div aria-hidden="true" className="h-[3px] w-full bg-[#9A4E07]" />

      <div className="px-5 py-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Badge tone="caution" className="gap-1">
              <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{description.tagLabel}</span>
            </Badge>
            <h4 className="m-0 text-[15px] leading-[1.4] font-semibold text-mr-ink">
              {description.capabilityLabel}
            </h4>
          </div>

          <span className="text-[12px] font-medium text-mr-ink-secondary">
            {requestScopeLabel(request)}
          </span>
        </div>

        <p className="m-0 text-[14px] leading-[1.6] text-mr-ink">{request.obligation}</p>

        {/* Subtle Tier-2 scope summary */}
        <div className="rounded-[12px] bg-mr-surface-subtle px-4 py-3 space-y-1.5">
          <div className="text-[12px] font-semibold text-mr-ink-secondary">本次授权范围要点</div>
          <ul className="m-0 space-y-1 pl-4 list-disc text-[13px] leading-[1.55] text-mr-ink">
            {description.scopePoints.map((point, idx) => (
              <li key={idx}>{point}</li>
            ))}
          </ul>
        </div>

        {/* 2-column hairline consequence comparison */}
        <div className="grid grid-cols-1 divide-y divide-mr-divider border-y border-mr-divider sm:grid-cols-2 sm:divide-x sm:divide-y-0">
          <div className="py-3 sm:pr-4 text-[13px] leading-[1.55]">
            <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-mr-committed-fg">
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>同意后果</span>
            </div>
            <p className="m-0 text-mr-ink-secondary">{description.ifApproved}</p>
          </div>
          <div className="py-3 sm:pl-4 text-[13px] leading-[1.55]">
            <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-secondary">
              <Ban className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>拒绝后果</span>
            </div>
            <p className="m-0 text-mr-ink-secondary">{description.ifDeclined}</p>
          </div>
        </div>

        <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-muted">{description.reviewLead}</p>

        {lastDecision ? (
          <div
            role="status"
            className="flex items-center gap-2 rounded-[12px] border-l-[3px] border-l-mr-committed-fg bg-mr-committed-bg px-3.5 py-2.5 text-[13px] text-mr-committed-fg"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {lastDecision === "approved"
                ? "已确认签发本次授权，并交回研究流程继续推进。"
                : lastDecision === "declined"
                  ? "已拒绝本次授权；该工作不会启动，研究团队将依据你的说明寻找安全替代方案。"
                  : "已标记稍后处理，本次未签发授权。"}
            </span>
          </div>
        ) : null}

        <div className="pt-0.5">
          <TechnicalDetailsFold
            label="技术详情（原始授权）"
            leading={
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="caution"
                  size="md"
                  disabled={disabled || submitting !== null}
                  onClick={() => setReviewOpen(true)}
                >
                  审阅并同意
                </Button>
                <Button
                  variant="outline"
                  size="md"
                  disabled={disabled || submitting !== null}
                  loading={submitting === "declined"}
                  loadingText="正在提交…"
                  onClick={() => void runDecision("declined")}
                >
                  拒绝
                </Button>
                <Button
                  variant="ghost"
                  size="md"
                  disabled={disabled || submitting !== null}
                  loading={submitting === "deferred"}
                  loadingText="正在记录…"
                  onClick={() => void runDecision("deferred")}
                >
                  稍后处理
                </Button>
              </div>
            }
            fields={[
              { label: "请求标识", value: request.request_ref },
              { label: "修订版本", value: request.revision },
            ]}
            payload={authorization}
          />
        </div>
      </div>

      {/* Mandatory secondary confirmation Dialog with Lumen lavender-gradient header */}
      <Dialog open={reviewOpen} onOpenChange={setReviewOpen}>
        <DialogContent aria-describedby="high-risk-review-desc">
          <DialogHeader>
            <div className="flex items-center gap-2 mb-1">
              <Badge tone="caution">{description.tagLabel}</Badge>
              <span className="text-[12px] font-medium text-mr-ink-muted">二次确认</span>
            </div>
            <DialogTitle>确认签发：{description.capabilityLabel}</DialogTitle>
            <DialogDescription id="high-risk-review-desc">
              请最后核对本次授权边界与生效后果；只有在点击下方“确认签发授权”后才会正式生效。
            </DialogDescription>
          </DialogHeader>

          <div className="mt-4 space-y-3.5">
            <div className="rounded-[12px] bg-mr-surface-subtle p-3.5 space-y-1.5">
              <div className="text-[12px] font-semibold text-mr-ink-secondary">生效范围</div>
              <ul className="m-0 space-y-1 pl-4 list-disc text-[13px] leading-[1.55] text-mr-ink">
                {description.scopePoints.map((point, idx) => (
                  <li key={idx}>{point}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg p-3.5 text-[13px] leading-[1.55] text-mr-ink space-y-1">
              <p className="m-0">
                <strong className="text-mr-caution-fg">确认同意后：</strong>
                {description.ifApproved}
              </p>
              <p className="m-0 text-mr-ink-secondary">
                <strong className="text-mr-ink">若返回改选拒绝：</strong>
                {description.ifDeclined}
              </p>
            </div>

            <label className="block space-y-1.5">
              <span className="text-[12px] font-medium text-mr-ink-secondary">
                附加说明或边界提醒（可选）
              </span>
              <Textarea
                rows={2}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="例如：仅允许拉取公开只读包，禁止写入额外目录。"
                disabled={submitting !== null}
              />
            </label>

            <TechnicalDetailsFold
              fields={[
                { label: "请求标识", value: request.request_ref },
                { label: "修订版本", value: request.revision },
              ]}
              payload={authorization}
            />
          </div>

          <DialogFooter>
            <Button
              variant="outline"
              disabled={submitting !== null}
              onClick={() => setReviewOpen(false)}
            >
              返回修改
            </Button>
            <Button
              variant="caution"
              loading={submitting === "approved"}
              loadingText="正在签发…"
              onClick={() => void runDecision("approved")}
            >
              确认签发授权
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
