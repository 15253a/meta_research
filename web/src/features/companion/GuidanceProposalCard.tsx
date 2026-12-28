import * as React from "react";
import {
  CheckCircle2,
  FolderPlus,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import {
  convertAgentProposalToCommandDraft,
  convertAgentProposalToSoftConstraint,
  ProductError,
  type CompanionAgentProposal,
  type GuidanceStrength,
  type HumanCapabilityCommandDraft,
  type HumanCommandDraft,
  type HumanRequestImpactPreview,
} from "@/api";
import {
  confirmGuidanceProposal,
  reviewedGuidance,
  reviseGuidanceProposal,
  validGuidanceScope,
  type GuidanceScope,
  type ReviewedGuidance,
} from "@/guidanceApi";
import {
  questMaterialReceiver,
  type ServerMaterialSelection,
} from "@/workMaterialApi";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import { Badge, Button, Textarea } from "@/design-system/ui";
import { GUIDANCE_STRENGTH_META } from "@/design-system/mr";
import {
  GUIDANCE_SCOPE_LONG_LABELS,
  humanizeCompanionError,
  isPlainRecord,
  readDocumentText,
} from "./companionAdapters";
import { MaterialReceivingIdentity } from "./WorkMaterialTreatmentView";

type ReviewDraft = {
  proposal: CompanionAgentProposal;
  guidance: ReviewedGuidance;
  scopeRefs: {
    quest_ref: string;
    question_ref?: string;
    cycle_ref?: string;
    target_ref?: string;
  };
  cancelled: boolean;
};

const reviewDraftStore = new Map<string, ReviewDraft>();

function splitLines(value: string): string[] {
  return value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function buildScopeFromRefs(
  kind: GuidanceScope["kind"],
  refs: ReviewDraft["scopeRefs"],
): GuidanceScope | null {
  if (!refs.quest_ref) return null;
  if (kind === "quest") return { kind: "quest", quest_ref: refs.quest_ref };
  if (kind === "question" && refs.question_ref) {
    return {
      kind: "question",
      quest_ref: refs.quest_ref,
      question_ref: refs.question_ref,
    };
  }
  if (kind === "cycle" && refs.question_ref && refs.cycle_ref) {
    return {
      kind: "cycle",
      quest_ref: refs.quest_ref,
      question_ref: refs.question_ref,
      cycle_ref: refs.cycle_ref,
    };
  }
  if (kind === "target" && refs.question_ref && refs.cycle_ref && refs.target_ref) {
    return {
      kind: "target",
      quest_ref: refs.quest_ref,
      question_ref: refs.question_ref,
      cycle_ref: refs.cycle_ref,
      target_ref: refs.target_ref,
    };
  }
  return null;
}

function commandDraftFromProposal(
  proposal?: Record<string, unknown>,
): HumanCommandDraft | null {
  const command = proposal?.command;
  if (!isPlainRecord(command) || command.command_kind !== "capability_authorization") {
    return null;
  }
  const payload = command.payload;
  if (
    !isPlainRecord(payload) ||
    typeof payload.capability !== "string" ||
    !["granted", "denied", "revoked"].includes(String(payload.decision)) ||
    !isPlainRecord(payload.scope)
  ) {
    return null;
  }
  return {
    command_kind: command.command_kind,
    payload: {
      capability: payload.capability,
      decision: payload.decision as HumanCapabilityCommandDraft["payload"]["decision"],
      scope: payload.scope,
    },
  };
}

function ProposalImpactPreview({
  preview,
}: {
  preview: HumanRequestImpactPreview;
}) {
  const rows: Array<{ label: string; values?: string[] }> = [
    { label: "将会变更", values: preview.will_change },
    { label: "不会变更", values: preview.will_not_change },
    { label: "风险提示", values: preview.risks },
    { label: "失效条件", values: preview.stale_conditions },
  ].filter((row) => row.values && row.values.length > 0);

  if (rows.length === 0) return null;

  return (
    <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5 text-[12px]">
      <summary className="cursor-pointer font-medium text-mr-ink-secondary">
        查看影响说明
      </summary>
      <dl className="mt-1.5 mb-0 space-y-1.5">
        {rows.map((row) => (
          <div key={row.label}>
            <dt className="font-medium text-mr-ink-muted">{row.label}</dt>
            <dd className="m-0 text-mr-ink">{row.values?.join("；")}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export type GuidanceProposalCardProps = {
  proposal: CompanionAgentProposal;
  workspacePath?: string | null;
  onChanged: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
};

function ReviewedGuidanceCard({
  proposal,
  workspacePath,
  onChanged,
  onToast,
}: GuidanceProposalCardProps) {
  const initial = reviewedGuidance(proposal.proposal);
  const identity = `${proposal.scope_ref}:${proposal.proposal_ref}:${proposal.proposal_hash}`;

  const [review, setReview] = React.useState<ReviewDraft | null>(
    () =>
      reviewDraftStore.get(identity) ??
      (initial
        ? {
            proposal,
            guidance: initial,
            scopeRefs: {
              quest_ref: initial.semantic_scope.quest_ref,
              question_ref: initial.semantic_scope.question_ref,
              cycle_ref: initial.semantic_scope.cycle_ref,
              target_ref: initial.semantic_scope.target_ref,
            },
            cancelled: false,
          }
        : null),
  );
  const [expanded, setExpanded] = React.useState(false);
  const [pendingAction, setPendingAction] = React.useState<
    "revise" | "confirm" | "legacy" | null
  >(null);
  const pendingRef = React.useRef(false);
  const [confirmed, setConfirmed] = React.useState(false);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [legacyStrength, setLegacyStrength] = React.useState<GuidanceStrength>(3);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);
  const activeRef = React.useRef(true);

  React.useEffect(() => {
    activeRef.current = true;
    return () => {
      activeRef.current = false;
    };
  }, []);

  React.useEffect(() => {
    if (review) reviewDraftStore.set(identity, review);
  }, [identity, review]);

  const currentServerGuidance = reviewedGuidance(review?.proposal.proposal);
  const scope =
    review && validGuidanceScope(review.guidance.semantic_scope)
      ? review.guidance.semantic_scope
      : null;
  const content: ReviewedGuidance | null =
    review && scope ? { ...review.guidance, semantic_scope: scope } : null;
  const dirty =
    !content ||
    JSON.stringify(content) !== JSON.stringify(currentServerGuidance);

  const materialScopeMatches =
    !content?.work_materials ||
    (content.work_materials.receiver.quest_ref === scope?.quest_ref &&
      (content.work_materials.receiver.kind !== "current" ||
        !scope?.question_ref ||
        content.work_materials.receiver.question_ref === scope.question_ref));

  const valid = Boolean(
    content?.text.trim() &&
      content.assistant_understanding.trim() &&
      content.applies_to.length > 0 &&
      materialScopeMatches,
  );

  const isProposed =
    review?.proposal.proposal_ref !== proposal.proposal_ref
      ? review?.proposal.status === "proposed"
      : proposal.status === "proposed";

  const patchGuidance = (patch: Partial<ReviewedGuidance>) => {
    setError(null);
    setReview((prev) =>
      prev ? { ...prev, guidance: { ...prev.guidance, ...patch } } : prev,
    );
  };

  const availableScopeKinds = review
    ? (["quest", "question", "cycle", "target"] as const).filter((kind) =>
        Boolean(buildScopeFromRefs(kind, review.scopeRefs)),
      )
    : [];

  const handleSaveRevision = async () => {
    if (pendingRef.current || !content || !valid || !review) return;
    pendingRef.current = true;
    setPendingAction("revise");
    setError(null);
    try {
      const revised = await reviseGuidanceProposal(review.proposal, content);
      const nextGuidance = reviewedGuidance(revised.proposal);
      if (!nextGuidance) {
        throw new ProductError("guidance_confirmation_required");
      }
      if (activeRef.current) {
        setReview({
          proposal: revised,
          guidance: nextGuidance,
          scopeRefs: {
            quest_ref: nextGuidance.semantic_scope.quest_ref,
            question_ref: nextGuidance.semantic_scope.question_ref,
            cycle_ref: nextGuidance.semantic_scope.cycle_ref,
            target_ref: nextGuidance.semantic_scope.target_ref,
          },
          cancelled: false,
        });
      }
      onToast?.("修改已保存为新审阅版本，核对无误后可点击确认交给研究。", "neutral");
      onChanged();
    } catch (caught) {
      if (activeRef.current) {
        setError(
          humanizeCompanionError(
            caught,
            "保存修改未能完成，当前内容已保留供核对；重试仍使用同一请求身份。",
          ),
        );
      }
    } finally {
      pendingRef.current = false;
      if (activeRef.current) setPendingAction(null);
    }
  };

  const handleConfirm = async () => {
    if (pendingRef.current || dirty || !valid || !review) return;
    pendingRef.current = true;
    setPendingAction("confirm");
    setError(null);
    try {
      await confirmGuidanceProposal(review.proposal, review.guidance.strength);
      if (activeRef.current) setConfirmed(true);
      reviewDraftStore.delete(identity);
      onToast?.("研究指导已确认并交给研究流程。", "committed");
      onChanged();
    } catch (caught) {
      if (activeRef.current) {
        setError(
          humanizeCompanionError(
            caught,
            "确认下发未能完成，当前内容已保留供核对；重试仍使用同一请求身份。",
          ),
        );
      }
    } finally {
      pendingRef.current = false;
      if (activeRef.current) setPendingAction(null);
    }
  };

  const handleConvertLegacy = async () => {
    if (
      pendingRef.current ||
      !proposal.proposal_ref ||
      !proposal.scope_ref ||
      !proposal.proposal_hash
    ) {
      return;
    }
    pendingRef.current = true;
    setPendingAction("legacy");
    setError(null);
    try {
      await convertAgentProposalToSoftConstraint(proposal, legacyStrength);
      if (activeRef.current) setConfirmed(true);
      onToast?.("建议已转为研究指导。", "committed");
      onChanged();
    } catch (caught) {
      if (activeRef.current) {
        setError(
          humanizeCompanionError(
            caught,
            "转为研究指导未能完成，可稍后重试或向助手补充说明。",
          ),
        );
      }
    } finally {
      pendingRef.current = false;
      if (activeRef.current) setPendingAction(null);
    }
  };

  const handleSelectMaterial = (selection: ServerMaterialSelection | null) => {
    if (!selection) {
      patchGuidance({ work_materials: null });
      return;
    }
    if (!scope) {
      setError({
        summary: "请先核对有效的作用范围，再选择材料。",
        code: "guidance_scope_invalid",
      });
      return;
    }
    patchGuidance({
      work_materials: {
        receiver: questMaterialReceiver(scope.quest_ref),
        selections: [selection],
        description: selection.description,
      },
    });
  };

  if (!review) {
    const legacyText = String(proposal.proposal?.text ?? proposal.content ?? "");
    const canConvertLegacy = Boolean(
      proposal.status === "proposed" &&
        proposal.proposal_ref &&
        proposal.scope_ref &&
        proposal.proposal_hash &&
        !confirmed,
    );

    return (
      <article className="lumen-proposal guidance-confirmation rounded-[14px] border border-[#D8D6F5] bg-white/95 shadow-[0_3px_12px_rgba(64,61,137,0.06)]">
        <details
          className="assistant-fold"
          open={expanded}
          onToggle={(event) => setExpanded(event.currentTarget.open)}
        >
          <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Sparkles
                  className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                  aria-hidden="true"
                />
                <span className="font-semibold text-mr-ink-secondary">
                  理解预览 · {confirmed ? "已转指导" : "待补充"}
                </span>
              </div>
              <div className="font-semibold text-[13px] text-mr-ink">
                {proposal.title ?? "指导需要补充理解与作用范围"}
              </div>
              {legacyText ? (
                <p className="m-0 line-clamp-2 text-[12px] text-mr-ink-muted">
                  {legacyText}
                </p>
              ) : null}
            </div>
          </summary>

          <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2.5 text-[12px]">
            {legacyText ? (
              <p className="m-0 text-[13px] leading-[1.55] text-mr-ink">
                {legacyText}
              </p>
            ) : null}
            <p className="m-0 text-mr-ink-muted leading-[1.5]">
              这份旧建议缺少完整确认依据。你可以继续向研究助手澄清生成新建议；若确认直接转为软约束指导，也可在下方选择力度转换。
            </p>

            {canConvertLegacy ? (
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5 text-[12px] text-mr-ink-secondary">
                  <span>指导力度</span>
                  <select
                    aria-label="转换指导力度"
                    value={legacyStrength}
                    disabled={pendingAction !== null}
                    onChange={(e) =>
                      setLegacyStrength(Number(e.target.value) as GuidanceStrength)
                    }
                    className="h-8 rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                  >
                    {([1, 2, 3, 4, 5] as const).map((level) => (
                      <option key={level} value={level}>
                        {level} · {GUIDANCE_STRENGTH_META[level].label}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  size="sm"
                  variant="primary"
                  loading={pendingAction === "legacy"}
                  loadingText="转换中…"
                  onClick={() => void handleConvertLegacy()}
                >
                  转为研究指导
                </Button>
              </div>
            ) : confirmed ? (
              <p role="status" className="m-0 text-mr-committed-fg font-medium">
                已转为研究指导，等待研究流程接续。
              </p>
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

  if (review.cancelled) {
    return (
      <article className="lumen-proposal guidance-confirmation rounded-[14px] border border-mr-border bg-mr-surface-subtle/90">
        <details
          className="assistant-fold"
          open={expanded}
          onToggle={(event) => setExpanded(event.currentTarget.open)}
        >
          <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
            <div className="min-w-0 flex-1 space-y-1">
              <div className="font-semibold text-mr-ink-secondary">
                理解预览 · 已取消审阅
              </div>
              <div className="font-semibold text-[13px] text-mr-ink">
                {proposal.title ?? "确认研究指导"}
              </div>
              <p className="m-0 text-mr-ink-muted">
                已取消本次审阅；没有交给研究。
              </p>
            </div>
          </summary>
          <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2 text-[12px]">
            <p className="m-0 text-mr-ink-secondary">
              已取消本次审阅；没有交给研究。
            </p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setExpanded(true);
                setReview({ ...review, cancelled: false });
              }}
            >
              继续审阅指导
            </Button>
          </div>
        </details>
      </article>
    );
  }

  const previewText =
    proposal.summary ||
    review.guidance.assistant_understanding ||
    review.guidance.text;
  const statusLabel = confirmed
    ? "已确认"
    : isProposed
      ? "尚未交给研究"
      : "已处理";
  const readonly = pendingAction !== null || confirmed || !isProposed;

  return (
    <article
      aria-label="确认研究指导"
      className="lumen-proposal guidance-confirmation rounded-[14px] border border-[#D4CEFA] bg-white/95 shadow-[0_4px_16px_rgba(64,61,137,0.08)]"
    >
      <details
        className="assistant-fold"
        open={expanded}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
      >
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="inline-flex items-center gap-1.5 font-semibold text-mr-accent-fg-soft">
                <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>理解预览 · {statusLabel}</span>
              </span>
              <Badge
                tone={
                  confirmed ? "committed" : isProposed ? "accent" : "neutral"
                }
              >
                {statusLabel}
              </Badge>
            </div>
            <div className="font-semibold text-[13px] text-mr-ink">
              {proposal.title ?? "确认研究指导"}
            </div>
            {previewText ? (
              <p className="m-0 line-clamp-2 text-[12px] text-mr-ink-muted">
                {previewText}
              </p>
            ) : null}
          </div>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-3 space-y-2.5 text-[12px]">
          {proposal.summary ? (
            <p className="m-0 text-mr-ink-secondary leading-[1.5]">
              {proposal.summary}
            </p>
          ) : null}

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">指导原文</span>
            <Textarea
              aria-label="指导原文"
              rows={2}
              value={review.guidance.text}
              disabled={readonly}
              onChange={(event) => patchGuidance({ text: event.target.value })}
              className="min-h-[60px] text-[13px]"
            />
          </label>

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">助手理解</span>
            <Textarea
              aria-label="助手理解"
              rows={2}
              value={review.guidance.assistant_understanding}
              disabled={readonly}
              onChange={(event) =>
                patchGuidance({ assistant_understanding: event.target.value })
              }
              className="min-h-[60px] text-[13px]"
            />
          </label>

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              拟作用范围（每行一项）
            </span>
            <Textarea
              aria-label="拟作用范围"
              rows={2}
              value={review.guidance.applies_to.join("\n")}
              disabled={readonly}
              onChange={(event) =>
                patchGuidance({ applies_to: splitLines(event.target.value) })
              }
              className="min-h-[54px] text-[12px]"
            />
          </label>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">
                作用范围层级
              </span>
              <select
                aria-label="作用范围层级"
                value={review.guidance.semantic_scope.kind}
                disabled={readonly}
                onChange={(event) => {
                  const nextScope = buildScopeFromRefs(
                    event.target.value as GuidanceScope["kind"],
                    review.scopeRefs,
                  );
                  if (nextScope) patchGuidance({ semantic_scope: nextScope });
                }}
                className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink disabled:bg-mr-surface-muted disabled:opacity-65"
              >
                {availableScopeKinds.map((kind) => (
                  <option key={kind} value={kind}>
                    {GUIDANCE_SCOPE_LONG_LABELS[kind]}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">
                确认指导力度
              </span>
              <select
                aria-label="确认指导力度"
                value={review.guidance.strength}
                disabled={readonly}
                onChange={(event) =>
                  patchGuidance({
                    strength: Number(event.target.value) as GuidanceStrength,
                  })
                }
                className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink disabled:bg-mr-surface-muted disabled:opacity-65"
              >
                {([1, 2, 3, 4, 5] as const).map((level) => (
                  <option key={level} value={level}>
                    {level} · {GUIDANCE_STRENGTH_META[level].label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {!scope ? (
            <p
              role="alert"
              className="m-0 rounded-[8px] bg-mr-blocker-bg px-2.5 py-1.5 text-mr-blocker-fg"
            >
              范围身份无效，请核对。
            </p>
          ) : (
            <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5 text-[12px]">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary">
                范围与版本详情
              </summary>
              <dl className="mt-1.5 mb-0 space-y-1 text-[12px]">
                <div>
                  <dt className="text-mr-ink-muted">接收研究范围</dt>
                  <dd className="m-0 break-all font-mono text-mr-ink">
                    {scope.kind} ·{" "}
                    {[
                      scope.quest_ref,
                      scope.question_ref,
                      scope.cycle_ref,
                      scope.target_ref,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </dd>
                </div>
                {review.proposal.proposal_ref ? (
                  <div>
                    <dt className="text-mr-ink-muted">建议标识</dt>
                    <dd className="m-0 break-all font-mono text-mr-ink">
                      {review.proposal.proposal_ref}
                    </dd>
                  </div>
                ) : null}
              </dl>
            </details>
          )}

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              保留限制（每行一项）
            </span>
            <Textarea
              aria-label="保留限制"
              rows={2}
              value={review.guidance.preserve_conditions.join("\n")}
              disabled={readonly}
              onChange={(event) =>
                patchGuidance({
                  preserve_conditions: splitLines(event.target.value),
                })
              }
              className="min-h-[54px] text-[12px]"
            />
          </label>

          {/* Optional Server Material Attachment */}
          <div className="space-y-1.5 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/75 p-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-mr-ink-secondary">
                {review.guidance.work_materials ? "已附材料" : "添加材料（可选）"}
              </span>
              {!readonly ? (
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-[12px]"
                  onClick={() => setPickerOpen(true)}
                >
                  <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>选择服务器文件或目录</span>
                </Button>
              ) : null}
            </div>

            {review.guidance.work_materials ? (
              <div className="space-y-1.5">
                {review.guidance.work_materials.selections.map((sel) => (
                  <div
                    key={`${sel.kind}:${sel.absolute_path}`}
                    className="flex items-center justify-between gap-2 rounded-[8px] border border-mr-border bg-white px-2 py-1"
                  >
                    <code className="font-mono text-[12px] text-mr-ink truncate">
                      {sel.absolute_path}
                    </code>
                    {!readonly ? (
                      <button
                        type="button"
                        aria-label={`移除材料 ${sel.absolute_path}`}
                        onClick={() => handleSelectMaterial(null)}
                        className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer shrink-0"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    ) : null}
                  </div>
                ))}
                {review.guidance.work_materials.uploads?.map((upload, idx) => (
                  <div
                    key={`upload:${upload.relative_path}:${idx}`}
                    className="flex items-center justify-between gap-2 rounded-[8px] border border-[#D4CEFA] bg-mr-accent-soft/45 px-2 py-1"
                  >
                    <span className="truncate font-mono text-[12px] text-mr-ink">
                      上传 · {upload.relative_path}
                    </span>
                  </div>
                ))}
                <MaterialReceivingIdentity
                  receiver={review.guidance.work_materials.receiver}
                />
              </div>
            ) : null}

            {!materialScopeMatches ? (
              <p role="alert" className="m-0 text-mr-blocker-fg">
                作用范围已变化，请重新选择材料以核对其精确接收位置。
              </p>
            ) : null}
          </div>

          <ServerMaterialPickerModal
            open={pickerOpen}
            onOpenChange={setPickerOpen}
            initialPath={workspacePath || "/"}
            onConfirmSelection={(sel) => handleSelectMaterial(sel)}
          />

          {/* Confirmation / Revision Action Bar */}
          {confirmed ? (
            <div
              role="status"
              className="flex items-start gap-2 rounded-[10px] border border-mr-committed-border bg-mr-committed-bg px-2.5 py-2 text-mr-committed-fg"
            >
              <CheckCircle2
                className="mt-0.5 h-4 w-4 shrink-0"
                aria-hidden="true"
              />
              <span>
                已确认保存。等待适用研究工作接续；送达、读取和实际影响以研究回执为准。
              </span>
            </div>
          ) : isProposed ? (
            <div className="space-y-2 pt-1">
              {dirty ? (
                <p
                  role="status"
                  className="m-0 rounded-[9px] bg-mr-caution-bg px-2.5 py-1.5 text-mr-caution-fg"
                >
                  内容已修改，旧确认依据已失效。请先保存修改后重新审阅。
                </p>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                {dirty ? (
                  <Button
                    size="sm"
                    variant="brand"
                    disabled={pendingAction !== null || !valid}
                    loading={pendingAction === "revise"}
                    loadingText="正在保存修改…"
                    onClick={() => void handleSaveRevision()}
                  >
                    保存修改并重新审阅
                  </Button>
                ) : null}

                <Button
                  size="sm"
                  variant="primary"
                  disabled={pendingAction !== null || dirty || !valid}
                  loading={pendingAction === "confirm"}
                  loadingText="正在确认下发…"
                  onClick={() => void handleConfirm()}
                >
                  明确确认并交给研究
                </Button>

                <Button
                  size="sm"
                  variant="ghost"
                  disabled={pendingAction !== null}
                  onClick={() => setReview({ ...review, cancelled: true })}
                >
                  取消审阅
                </Button>
              </div>
            </div>
          ) : (
            <p role="status" className="m-0 text-mr-ink-muted">
              这份建议已失效或已转换，请查看当前指导及回执。
            </p>
          )}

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

export function GuidanceProposalCard({
  proposal,
  workspacePath,
  onChanged,
  onToast,
}: GuidanceProposalCardProps) {
  const [pending, setPending] = React.useState(false);
  const [converted, setConverted] = React.useState(false);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);

  const proposalKind =
    proposal.kind ?? readDocumentText(proposal.proposal, "proposal_kind", "kind");
  const proposedCommand = commandDraftFromProposal(proposal.proposal);

  if (proposalKind !== "command_draft") {
    return (
      <ReviewedGuidanceCard
        proposal={proposal}
        workspacePath={workspacePath}
        onChanged={onChanged}
        onToast={onToast}
      />
    );
  }

  const title =
    proposal.title ?? readDocumentText(proposal.proposal, "title") ?? "操作建议";
  const summaryText =
    proposal.summary ??
    proposal.content ??
    readDocumentText(proposal.proposal, "summary", "description", "text") ??
    "";
  const isDrafted = converted || proposal.status !== "proposed";

  const handleCreateCommandDraft = async () => {
    if (
      pending ||
      !proposal.scope_ref ||
      !proposal.proposal_ref ||
      !proposal.proposal_hash ||
      !proposedCommand
    ) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      await convertAgentProposalToCommandDraft(proposal);
      setConverted(true);
      onToast?.("操作草案已建立，请查看操作影响后再确认。", "neutral");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "建立操作草案失败，现有记录未受影响。"),
      );
    } finally {
      setPending(false);
    }
  };

  return (
    <article className="lumen-proposal rounded-[14px] border border-[#D4CEFA] bg-white/95 shadow-[0_3px_12px_rgba(64,61,137,0.06)]">
      <details className="assistant-fold">
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
                <Wrench
                  className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                  aria-hidden="true"
                />
                <span>操作建议 · {isDrafted ? "已建草案" : "尚未执行"}</span>
              </span>
              <Badge tone={isDrafted ? "committed" : "caution"}>
                {isDrafted ? "已建草案" : "待审阅"}
              </Badge>
            </div>
            <div className="font-semibold text-[13px] text-mr-ink">{title}</div>
            {summaryText ? (
              <p className="m-0 line-clamp-2 text-[12px] text-mr-ink-muted">
                {summaryText}
              </p>
            ) : null}
          </div>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2.5 text-[12px]">
          {summaryText ? (
            <p className="m-0 text-[13px] leading-[1.55] text-mr-ink">
              {summaryText}
            </p>
          ) : null}

          {proposal.impact_preview ? (
            <ProposalImpactPreview preview={proposal.impact_preview} />
          ) : null}

          {converted ? (
            <p role="status" className="m-0 text-mr-committed-fg font-medium">
              操作草案已建立，请在下方查看并确认。
            </p>
          ) : null}

          {!converted &&
          proposal.status === "proposed" &&
          proposal.scope_ref &&
          proposal.proposal_ref &&
          proposal.proposal_hash &&
          proposedCommand ? (
            <Button
              size="sm"
              variant="primary"
              loading={pending}
              loadingText="正在生成草案…"
              onClick={() => void handleCreateCommandDraft()}
            >
              审阅操作草案
            </Button>
          ) : null}

          {proposal.status === "proposed" && !proposal.proposal_hash ? (
            <p role="status" className="m-0 text-mr-caution-fg">
              当前建议缺少版本校验依据，无法直接转换，请等待研究助手重新生成。
            </p>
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
