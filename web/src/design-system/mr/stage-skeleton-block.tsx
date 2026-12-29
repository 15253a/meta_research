import * as React from "react";
import { Compass, GitBranch, Info, ListChecks, Scale } from "lucide-react";
import type { BundleSummaryView } from "@/api";
import type {
  OverviewIdeaSkeleton,
  OverviewPlanSkeleton,
  OverviewReasoningSkeleton,
} from "@/researchOverviewApi";
import { Badge } from "@/design-system/ui/badge";
import { cn } from "@/design-system/lib/cn";
import { BundleDistributionBar } from "./target-outcome";
import { TechnicalDetailsFold } from "./technical-details-fold";
import {
  BUNDLE_ESCALATION_TONE,
  describeEscalationKind,
  STAGE_META,
} from "./semantic";

export type ReasoningFullDetail = OverviewReasoningSkeleton & {
  key_findings?: Array<{ statement: string; evidence_refs?: string[] }>;
  cruxes?: Array<{ problem: string; why_critical?: string }>;
  question_impacts?: Array<{ question_ref: string; statement: string }>;
};

export type StageSkeletonBlockProps =
  | { stage: "idea"; idea: OverviewIdeaSkeleton; className?: string }
  | { stage: "plan"; plan: OverviewPlanSkeleton; className?: string }
  | { stage: "bundle"; bundleSummary: BundleSummaryView; className?: string }
  | { stage: "reasoning"; reasoning: ReasoningFullDetail; className?: string };

/**
 * Lumen Workspace 2.0 structured stage skeleton cards for Idea, Plan, Bundle, and Reasoning.
 * Soft rounded-16px floating white panel with 3px luminous stage top anchor and clean hairlines inside.
 */
export function StageSkeletonBlock(props: StageSkeletonBlockProps) {
  const meta = STAGE_META[props.stage];

  return (
    <section
      aria-label={`${meta.label}核心骨架`}
      style={{ borderTopColor: meta.glowColor }}
      className={cn(
        "overflow-hidden rounded-[16px] border border-mr-border border-t-[3px] bg-mr-surface shadow-mr-card min-w-0 transition-[border-color,box-shadow] duration-150 hover:shadow-mr-card-hover",
        props.className,
      )}
    >
      {props.stage === "idea" ? <IdeaBody idea={props.idea} /> : null}
      {props.stage === "plan" ? <PlanBody plan={props.plan} /> : null}
      {props.stage === "bundle" ? <BundleBody bundleSummary={props.bundleSummary} /> : null}
      {props.stage === "reasoning" ? <ReasoningBody reasoning={props.reasoning} /> : null}
    </section>
  );
}

function IdeaBody({ idea }: { idea: OverviewIdeaSkeleton }) {
  const candidates = idea.candidates ?? [];
  const noViable = idea.no_viable;

  return (
    <div>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider px-5 py-3">
        <div className="inline-flex items-center gap-2 text-[14px] font-semibold text-mr-ink">
          <Compass aria-hidden="true" className="h-4 w-4 text-mr-stage-idea shrink-0" />
          <span>Idea · 候选路线构思</span>
        </div>
        {noViable ? (
          <Badge tone="caution">当前前提下暂无可行路线</Badge>
        ) : (
          <Badge tone="idea" className="mr-tabular">
            {candidates.length} 条候选路线
          </Badge>
        )}
      </header>

      <div className="px-5 py-4 space-y-3.5">
        {noViable ? (
          <div className="rounded-[12px] border-l-[3px] border-l-mr-caution-fg bg-mr-caution-bg px-4 py-3 space-y-2">
            {noViable.summary ? (
              <p className="m-0 text-[13px] leading-[1.6] text-mr-caution-fg font-medium">
                {noViable.summary}
              </p>
            ) : null}
            {noViable.considered && noViable.considered.length > 0 ? (
              <ul className="m-0 space-y-1.5 pl-4 list-disc text-[13px] leading-[1.55] text-mr-ink">
                {noViable.considered.map((item, idx) => (
                  <li key={idx}>
                    {item.approach ? <strong className="font-medium">{item.approach}：</strong> : null}
                    <span className="text-mr-ink-secondary">{item.why_unviable}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : (
          <>
            {candidates.length > 0 ? (
              <ul className="m-0 divide-y divide-mr-divider p-0 list-none">
                {candidates.map((item, idx) => (
                  <li
                    key={item.key ?? idx}
                    className="py-3 first:pt-0 last:pb-0 text-[13px] leading-[1.55]"
                  >
                    <div className="flex flex-wrap items-baseline gap-2">
                      {item.key ? (
                        <span className="font-mono text-[12px] font-medium text-mr-stage-idea mr-tabular">
                          {item.key}
                        </span>
                      ) : null}
                      <strong className="font-semibold text-mr-ink">{item.title}</strong>
                    </div>
                    {item.summary ? (
                      <p className="mt-1 mb-0 text-mr-ink-secondary">{item.summary}</p>
                    ) : null}
                    {item.unknowns ? (
                      <p className="mt-1 mb-0 text-[12px] text-mr-ink-muted">
                        核心未知 / 风险：{item.unknowns}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}

            {idea.recommendation ? (
              <p className="m-0 rounded-[12px] border-l-[3px] border-l-mr-stage-idea-glow bg-mr-stage-idea-soft px-3.5 py-2.5 text-[13px] leading-[1.55] text-mr-ink">
                <strong className="font-semibold text-mr-stage-idea">优先建议：</strong>
                {idea.recommendation}
              </p>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}

function PlanBody({ plan }: { plan: OverviewPlanSkeleton }) {
  const obligations = plan.obligations ?? [];
  const briefs = plan.work_briefs ?? [];
  const noNewWork = plan.bundle_disposition === "no_new_work_required";

  return (
    <div>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider px-5 py-3">
        <div className="inline-flex items-center gap-2 text-[14px] font-semibold text-mr-ink">
          <ListChecks aria-hidden="true" className="h-4 w-4 text-mr-stage-plan shrink-0" />
          <span>Plan · 本轮取舍与工作包</span>
        </div>
        {noNewWork ? (
          <Badge tone="neutral">本轮无需新增工作</Badge>
        ) : (
          <Badge tone="plan" className="mr-tabular">
            {obligations.length} 项义务 · {briefs.length} 个工作包
          </Badge>
        )}
      </header>

      <div className="px-5 py-4 space-y-3.5">
        {noNewWork ? (
          <div className="flex items-start gap-2 rounded-[12px] border-l-[3px] border-l-mr-stage-plan-glow bg-mr-stage-plan-soft px-3.5 py-2.5 text-[13px] leading-[1.55] text-mr-ink-secondary">
            <Info aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-mr-stage-plan" />
            <span>本轮计划判定无需新派工作，直接进入研究判断；这不表示研究问题已完成。</span>
          </div>
        ) : null}

        {plan.rationale ? (
          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{plan.rationale}</p>
        ) : null}

        {obligations.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[12px] font-semibold text-mr-ink-muted">本轮需回答的义务</div>
            <ul className="m-0 divide-y divide-mr-divider border-t border-mr-divider p-0 list-none">
              {obligations.map((ob) => (
                <li
                  key={ob.key}
                  className="flex flex-wrap items-baseline justify-between gap-2 py-2.5 text-[13px] leading-[1.5]"
                >
                  <div className="min-w-0 flex-1">
                    <span className="mr-1.5 font-mono text-[12px] font-medium text-mr-stage-plan">
                      {ob.key}
                    </span>
                    <span className="text-mr-ink">{ob.statement}</span>
                  </div>
                  {ob.status ? (
                    <Badge tone={ob.status === "covered" ? "committed" : "pending"}>
                      {ob.status === "covered" ? "已有证据支持" : "待本轮补证"}
                    </Badge>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {briefs.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[12px] font-semibold text-mr-ink-muted">批复工作包</div>
            <ul className="m-0 divide-y divide-mr-divider border-t border-mr-divider p-0 list-none">
              {briefs.map((brief) => (
                <li key={brief.key} className="py-2.5 last:pb-0 text-[13px] leading-[1.55]">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <div className="flex flex-wrap items-baseline gap-1.5">
                      <span className="font-mono text-[12px] font-medium text-mr-stage-plan">
                        {brief.key}
                      </span>
                      <strong className="font-semibold text-mr-ink">{brief.title}</strong>
                    </div>
                    {brief.metric_keys && brief.metric_keys.length > 0 ? (
                      <span className="font-mono text-[12px] text-mr-ink-muted">
                        指标：{brief.metric_keys.join(" / ")}
                      </span>
                    ) : null}
                  </div>
                  {brief.goal ? (
                    <p className="mt-1 mb-0 text-mr-ink-secondary">{brief.goal}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function BundleBody({ bundleSummary }: { bundleSummary: BundleSummaryView }) {
  const escalationSubtitle = describeEscalationKind(bundleSummary.escalation?.kind);

  return (
    <div>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider px-5 py-3">
        <div className="inline-flex items-center gap-2 text-[14px] font-semibold text-mr-ink">
          <GitBranch aria-hidden="true" className="h-4 w-4 text-mr-stage-bundle shrink-0" />
          <span>Bundle · 执行分布与收口汇总</span>
        </div>
        {bundleSummary.skipped ? (
          <Badge tone="neutral">本轮已跳过执行</Badge>
        ) : (
          <Badge tone={bundleSummary.report_accepted ? "committed" : "bundle"}>
            {bundleSummary.report_accepted ? "汇总报告已接纳" : "执行推进中"}
          </Badge>
        )}
      </header>

      <div className="px-5 py-4 space-y-3.5">
        {!bundleSummary.skipped && bundleSummary.total > 0 ? (
          <BundleDistributionBar
            total={bundleSummary.total}
            counts={bundleSummary.counts}
          />
        ) : null}

        {bundleSummary.escalation ? (
          <div
            data-testid="bundle-escalation-card"
            data-tone="neutral"
            className="rounded-[12px] border-l-[3px] border-l-mr-escalation-fg bg-mr-escalation-bg px-4 py-3 text-[13px] leading-[1.55] text-mr-escalation-fg space-y-1.5"
          >
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={BUNDLE_ESCALATION_TONE}>需要上层协调（非失败）</Badge>
              {escalationSubtitle ? (
                <span className="text-[12px] font-semibold text-mr-escalation-fg">
                  {escalationSubtitle}
                </span>
              ) : null}
            </div>
            {bundleSummary.escalation.reason ? (
              <p className="m-0 font-medium text-mr-ink">{bundleSummary.escalation.reason}</p>
            ) : null}
            {bundleSummary.escalation.details ? (
              <p className="m-0 text-mr-ink-secondary">{bundleSummary.escalation.details}</p>
            ) : null}
            {bundleSummary.escalation.suggested_changes ? (
              <p className="m-0 text-[12px] text-mr-escalation-fg">
                建议调整：{bundleSummary.escalation.suggested_changes}
              </p>
            ) : null}
          </div>
        ) : null}

        {bundleSummary.notes ? (
          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
            <strong className="font-medium text-mr-ink">收口说明：</strong>
            {bundleSummary.notes}
          </p>
        ) : null}

        {bundleSummary.escalation?.kind ? (
          <div className="border-t border-mr-divider pt-2.5">
            <TechnicalDetailsFold
              fields={[{ label: "协调类型代码", value: bundleSummary.escalation.kind }]}
            />
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ReasoningBody({ reasoning }: { reasoning: ReasoningFullDetail }) {
  const findingsCount =
    reasoning.key_findings_count ?? reasoning.key_findings?.length ?? null;
  const cruxesCount = reasoning.cruxes_count ?? reasoning.cruxes?.length ?? null;

  return (
    <div>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider px-5 py-3">
        <div className="inline-flex items-center gap-2 text-[14px] font-semibold text-mr-ink">
          <Scale aria-hidden="true" className="h-4 w-4 text-mr-stage-reasoning shrink-0" />
          <span>Reasoning · 跨轮全局科学定性</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {reasoning.transition_label ? (
            <Badge tone="reasoning">{reasoning.transition_label}</Badge>
          ) : null}
          {findingsCount !== null || cruxesCount !== null ? (
            <span className="text-[12px] text-mr-ink-muted mr-tabular">
              {[
                findingsCount !== null ? `${findingsCount} 项发现` : null,
                cruxesCount !== null ? `${cruxesCount} 项症结` : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          ) : null}
        </div>
      </header>

      <div className="px-5 py-4 space-y-3.5">
        {reasoning.essence ? (
          <div className="rounded-[12px] border-l-[3px] border-l-mr-stage-reasoning-glow bg-mr-stage-reasoning-soft px-4 py-3">
            <div className="text-[12px] font-semibold text-mr-stage-reasoning mb-1">核心判断</div>
            <p className="m-0 text-[14px] leading-[1.68] text-mr-ink">{reasoning.essence}</p>
          </div>
        ) : null}

        <div className="divide-y divide-mr-divider">
          {reasoning.big_picture ? (
            <div className="py-2.5 first:pt-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              <strong className="font-medium text-mr-ink">全局理解：</strong>
              {reasoning.big_picture}
            </div>
          ) : null}

          {reasoning.key_findings && reasoning.key_findings.length > 0 ? (
            <div className="py-2.5 space-y-1.5">
              <div className="text-[12px] font-semibold text-mr-ink-muted">关键发现</div>
              <ul className="m-0 space-y-1.5 pl-4 list-disc text-[13px] leading-[1.55] text-mr-ink">
                {reasoning.key_findings.map((finding, idx) => (
                  <li key={idx}>
                    <span>{finding.statement}</span>
                    {finding.evidence_refs && finding.evidence_refs.length > 0 ? (
                      <span className="ml-1.5 font-mono text-[12px] text-mr-ink-muted">
                        [{finding.evidence_refs.join(", ")}]
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {reasoning.cruxes && reasoning.cruxes.length > 0 ? (
            <div className="py-2.5 space-y-1.5">
              <div className="text-[12px] font-semibold text-mr-ink-muted">核心症结</div>
              <ul className="m-0 space-y-1.5 pl-4 list-disc text-[13px] leading-[1.55] text-mr-ink">
                {reasoning.cruxes.map((crux, idx) => (
                  <li key={idx}>
                    <strong className="font-medium">{crux.problem}</strong>
                    {crux.why_critical ? (
                      <span className="text-mr-ink-secondary"> — {crux.why_critical}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {reasoning.reframing ? (
            <div className="py-2.5 text-[13px] leading-[1.6] text-mr-ink">
              <strong className="font-semibold text-mr-stage-reasoning">认知重构：</strong>
              {reasoning.reframing}
            </div>
          ) : null}

          {reasoning.question_impacts && reasoning.question_impacts.length > 0 ? (
            <div className="py-2.5 last:pb-0 space-y-1.5">
              <div className="text-[12px] font-semibold text-mr-ink-muted">对相关研究问题的影响</div>
              <ul className="m-0 divide-y divide-mr-divider p-0 list-none">
                {reasoning.question_impacts.map((impact, idx) => (
                  <li key={idx} className="py-1.5 first:pt-0 last:pb-0 text-[13px] leading-[1.5]">
                    <span className="mr-1.5 font-mono text-[12px] text-mr-ink-muted">
                      {impact.question_ref}
                    </span>
                    <span className="text-mr-ink">{impact.statement}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
