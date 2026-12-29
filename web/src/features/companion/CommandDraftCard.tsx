import * as React from "react";
import { ShieldCheck, SlidersHorizontal, Wrench } from "lucide-react";
import {
  authorizeHumanCommand,
  confirmHumanCommand,
  createHumanCommand,
  executeHumanCommand,
  previewHumanCommand,
  reviseHumanCommand,
  type HumanCapabilityAuthorization,
  type HumanCapabilityCommandDraft,
  type HumanCommand,
  type QuestionTreeItem,
  type ResearchControlAction,
  type ResearchControlProjection,
} from "@/api";
import { Badge, Button, Input, Textarea } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";
import {
  humanizeCompanionError,
  isCommandResolved,
  isPlainRecord,
  questIdentity,
} from "./companionAdapters";

const RESEARCH_CONTROL_LABELS: Record<ResearchControlAction, string> = {
  pause: "暂停当前 Quest",
  resume: "恢复当前 Quest",
  normal_switch: "安全切换",
  forced_switch: "强制切换",
  cancel: "取消本轮研究",
  abandon: "放弃本轮研究",
  prune: "剪裁 Question",
  restore: "恢复 Question",
};

const CAPABILITY_DECISION_LABELS: Record<
  HumanCapabilityCommandDraft["payload"]["decision"],
  string
> = {
  granted: "授予权限",
  denied: "拒绝权限",
  revoked: "撤销权限",
};

const QUESTION_TARGET_ACTIONS = new Set<ResearchControlAction>([
  "normal_switch",
  "forced_switch",
  "prune",
  "restore",
]);

const SCOPED_CONTROL_ACTIONS = new Set<ResearchControlAction>([
  "pause",
  "resume",
  "cancel",
]);

type ResearchControlTargetScope = "cycle" | "stage" | "run";

export type CommandDraftCardProps = {
  command: HumanCommand;
  authorization?: HumanCapabilityAuthorization | null;
  onChanged: () => void;
  onResolved?: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
};

export function CommandDraftCard({
  command,
  authorization: projectedAuthorization,
  onChanged,
  onResolved,
  onToast,
}: CommandDraftCardProps) {
  const capabilityCommand =
    command.draft.command_kind === "capability_authorization"
      ? command.draft
      : null;
  const controlCommand =
    command.draft.command_kind === "research_control" ? command.draft : null;

  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);
  const [reviewedPreviewRef, setReviewedPreviewRef] = React.useState<
    string | null
  >(null);
  const previewDetailsRef = React.useRef<HTMLDetailsElement | null>(null);
  const [recordedAuthorization, setRecordedAuthorization] =
    React.useState<HumanCapabilityAuthorization | null>(null);

  const [capabilityDraft, setCapabilityDraft] = React.useState(
    capabilityCommand?.payload.capability ?? "",
  );
  const [decisionDraft, setDecisionDraft] = React.useState<
    HumanCapabilityCommandDraft["payload"]["decision"]
  >(capabilityCommand?.payload.decision ?? "denied");
  const [scopeDraft, setScopeDraft] = React.useState(() =>
    JSON.stringify(capabilityCommand?.payload.scope ?? {}, null, 2),
  );

  React.useEffect(() => {
    if (command.draft.command_kind === "capability_authorization") {
      setCapabilityDraft(command.draft.payload.capability);
      setDecisionDraft(command.draft.payload.decision);
      setScopeDraft(JSON.stringify(command.draft.payload.scope, null, 2));
    }
    setReviewedPreviewRef(null);
  }, [command.draft, command.draft_hash, command.draft_revision]);

  const preview = command.impact_preview;
  const currentPreview =
    preview?.status === "current" &&
    preview.draft_revision === command.draft_revision &&
    preview.draft_hash === command.draft_hash;

  React.useEffect(() => {
    if (currentPreview && preview && previewDetailsRef.current?.open) {
      setReviewedPreviewRef(preview.preview_ref);
    }
  }, [currentPreview, preview]);

  const authorization = capabilityCommand
    ? (projectedAuthorization ?? recordedAuthorization)
    : null;
  const resolved = isCommandResolved(command, authorization);

  const runCommandStep = async (
    operation: () => Promise<HumanCommand>,
    successMessage?: string,
  ) => {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      const updated = await operation();
      if (updated.executed || updated.control_execution) {
        onResolved?.();
      }
      if (successMessage) onToast?.(successMessage, "committed");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "控制操作未能完成，现有状态保持不变。"),
      );
    } finally {
      setPending(false);
    }
  };

  const handleAuthorize = async () => {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      const recorded = await authorizeHumanCommand(command);
      setRecordedAuthorization(recorded);
      onResolved?.();
      onToast?.("权限操作已执行并记录回执。", "committed");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "执行权限操作未能完成，请稍后重试。"),
      );
    } finally {
      setPending(false);
    }
  };

  const handleRevise = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!capabilityCommand) {
      setError({
        summary: "当前草案不是权限操作，无法按权限表单修订。",
        code: "capability_authorization_command_required",
      });
      return;
    }
    let parsedScope: unknown;
    try {
      parsedScope = JSON.parse(scopeDraft);
    } catch {
      setError({
        summary: "作用范围需为合法的 JSON 对象。",
        code: "command_scope_json_object_required",
      });
      return;
    }
    if (!isPlainRecord(parsedScope) || !capabilityDraft.trim()) {
      setError({
        summary: "请填写能力名称及合法的作用范围 JSON 对象。",
        code: "command_scope_json_object_required",
      });
      return;
    }
    await runCommandStep(
      () =>
        reviseHumanCommand(command, {
          command_kind: "capability_authorization",
          payload: {
            capability: capabilityDraft.trim(),
            decision: decisionDraft,
            scope: parsedScope,
          },
        }),
      "草案修订已保存，旧的影响预览已失效，请重新生成预览。",
    );
  };

  const statusText = authorization
    ? "权限操作已记录"
    : command.executed
      ? "已执行"
      : command.status === "cancelled"
        ? "已取消"
        : command.confirmation_receipt
          ? "已确认 · 待执行"
          : "待确认 · 尚未执行";

  const statusTone = resolved
    ? command.status === "cancelled"
      ? "cancelled"
      : "committed"
    : command.confirmation_receipt
      ? "accent"
      : "caution";

  const titleText = controlCommand
    ? RESEARCH_CONTROL_LABELS[controlCommand.payload.action]
    : capabilityCommand
      ? `${CAPABILITY_DECISION_LABELS[capabilityCommand.payload.decision]} · ${capabilityCommand.payload.capability}`
      : "操作草案";

  const scopeSummary = controlCommand
    ? `作用范围 · ${
        controlCommand.payload.target.target_question_ref
          ? "所选问题"
          : controlCommand.payload.target.target_scope === "run"
            ? "所选执行"
            : controlCommand.payload.target.target_scope === "stage"
              ? "所选阶段"
              : "所选轮次"
      }`
    : null;

  return (
    <article
      className={cn(
        "lumen-command rounded-[14px] border bg-white/95 shadow-[0_3px_12px_rgba(64,61,137,0.06)]",
        resolved ? "border-mr-border bg-mr-surface-subtle/80" : "border-[#D4CEFA]",
      )}
      data-command-status={command.status}
      data-command-resolved={resolved}
      data-command-ref={command.intent_id}
    >
      <details className="assistant-fold">
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
                <Wrench
                  className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                  aria-hidden="true"
                />
                <span>{statusText}</span>
              </span>
              <Badge tone={statusTone}>{statusText}</Badge>
            </div>
            <div className="font-semibold text-[13px] text-mr-ink">
              {titleText}
            </div>
            {scopeSummary ? (
              <p className="m-0 text-[12px] text-mr-ink-muted">{scopeSummary}</p>
            ) : null}
          </div>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2.5 text-[12px]">
          {scopeSummary ? (
            <p className="m-0 text-mr-ink-secondary">{scopeSummary}</p>
          ) : null}

          <details
            ref={previewDetailsRef}
            className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-2"
            onToggle={(event) => {
              if (event.currentTarget.open && currentPreview && preview) {
                setReviewedPreviewRef(preview.preview_ref);
              }
            }}
          >
            <summary className="cursor-pointer font-medium text-mr-ink-secondary">
              查看操作与影响
            </summary>

            <div className="mt-2 space-y-2">
              {controlCommand?.payload.reason ? (
                <p className="m-0 text-mr-ink leading-[1.5]">
                  {controlCommand.payload.reason}
                </p>
              ) : null}

              {preview ? (
                <div className="space-y-2">
                  {preview.owner_previews.map((owner) => (
                    <section
                      key={owner.digest}
                      className="rounded-[9px] border border-mr-divider bg-white p-2.5 space-y-1.5"
                    >
                      <details className="text-[12px] text-mr-ink-muted">
                        <summary className="cursor-pointer font-medium">
                          接收方与范围
                        </summary>
                        <div className="mt-1 space-y-1">
                          <div>{owner.source_owner}</div>
                          <pre className="m-0 max-h-32 overflow-auto rounded-[6px] bg-mr-surface-muted/70 p-2 font-mono text-[12px] text-mr-ink">
                            {JSON.stringify(owner.target_assertion, null, 2)}
                          </pre>
                        </div>
                      </details>
                      <div>
                        <strong className="font-semibold text-mr-ink">
                          会发生：
                        </strong>
                        <span className="text-mr-ink-secondary">
                          {owner.will_happen.join("；") || "无"}
                        </span>
                      </div>
                      <div>
                        <strong className="font-semibold text-mr-ink">
                          不会发生：
                        </strong>
                        <span className="text-mr-ink-secondary">
                          {owner.will_not_happen.join("；") || "无"}
                        </span>
                      </div>
                      <div>
                        <strong className="font-semibold text-mr-ink">
                          风险 / 陈旧条件：
                        </strong>
                        <span className="text-mr-ink-secondary">
                          {[...owner.risks, ...owner.stale_conditions].join("；") ||
                            "无"}
                        </span>
                      </div>
                    </section>
                  ))}
                </div>
              ) : (
                <p className="m-0 text-mr-ink-muted">
                  尚未生成影响预览；请先点击「查看操作影响」。
                </p>
              )}

              <details className="lumen-command-identity text-[12px] text-mr-ink-muted">
                <summary className="cursor-pointer font-medium hover:text-mr-accent-fg-soft">
                  技术详情
                </summary>
                <div className="mt-1.5 space-y-1.5">
                  {command.source_proposal_ref ? (
                    <div className="font-mono text-mr-ink">
                      来源 · {command.source_proposal_ref}
                    </div>
                  ) : null}
                  <dl className="m-0 space-y-1 font-mono text-mr-ink">
                    <div>
                      <dt className="inline text-mr-ink-muted">Intent：</dt>
                      <dd className="inline m-0 break-all">{command.intent_id}</dd>
                    </div>
                    <div>
                      <dt className="inline text-mr-ink-muted">修订：</dt>
                      <dd className="inline m-0 break-all">
                        r{command.draft_revision} · {command.draft_hash}
                      </dd>
                    </div>
                    <div>
                      <dt className="inline text-mr-ink-muted">已执行：</dt>
                      <dd className="inline m-0">{String(command.executed)}</dd>
                    </div>
                  </dl>
                  <pre className="m-0 max-h-40 overflow-auto rounded-[8px] bg-mr-surface-muted/75 p-2 font-mono text-[12px] text-mr-ink">
                    {JSON.stringify(command.draft, null, 2)}
                  </pre>
                </div>
              </details>
            </div>
          </details>

          {!resolved && !command.confirmation_receipt && capabilityCommand ? (
            <details className="lumen-command-revision rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-2">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary">
                修改操作草案
              </summary>
              <form
                onSubmit={(event) => void handleRevise(event)}
                className="mt-2 space-y-2"
              >
                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">
                    Capability
                  </span>
                  <Input
                    aria-label={`Command ${command.intent_id} capability`}
                    value={capabilityDraft}
                    onChange={(e) => setCapabilityDraft(e.target.value)}
                    className="h-8 text-[12px] font-mono"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">
                    Decision
                  </span>
                  <select
                    aria-label={`Command ${command.intent_id} decision`}
                    value={decisionDraft}
                    onChange={(e) =>
                      setDecisionDraft(
                        e.target
                          .value as HumanCapabilityCommandDraft["payload"]["decision"],
                      )
                    }
                    className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                  >
                    <option value="granted">granted</option>
                    <option value="denied">denied</option>
                    <option value="revoked">revoked</option>
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">
                    Exact scope (JSON)
                  </span>
                  <Textarea
                    aria-label={`Command ${command.intent_id} exact scope`}
                    rows={3}
                    value={scopeDraft}
                    onChange={(e) => setScopeDraft(e.target.value)}
                    className="min-h-[68px] font-mono text-[12px]"
                  />
                </label>

                <Button
                  type="submit"
                  size="sm"
                  variant="outline"
                  disabled={pending || !capabilityDraft.trim()}
                >
                  保存修订并使旧 Preview 失效
                </Button>
              </form>
            </details>
          ) : null}

          {/* Explicit Step Actions: Preview -> Confirm -> Execute / Authorize */}
          {!resolved ? (
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              {!command.confirmation_receipt && !currentPreview ? (
                <Button
                  size="sm"
                  variant="outline"
                  loading={pending}
                  loadingText="正在生成预览…"
                  onClick={() =>
                    void runCommandStep(() => previewHumanCommand(command))
                  }
                >
                  查看操作影响
                </Button>
              ) : null}

              {!command.confirmation_receipt && currentPreview ? (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={
                    pending || reviewedPreviewRef !== preview?.preview_ref
                  }
                  loading={pending}
                  loadingText="正在确认…"
                  onClick={() =>
                    void runCommandStep(
                      () => confirmHumanCommand(command),
                      "操作草案与影响预览已确认，可继续执行。",
                    )
                  }
                >
                  {reviewedPreviewRef === preview?.preview_ref
                    ? "确认当前草案与预览"
                    : "请先查看操作与影响"}
                </Button>
              ) : null}

              {command.confirmation_receipt && controlCommand ? (
                <Button
                  size="sm"
                  variant="primary"
                  loading={pending}
                  loadingText="正在执行…"
                  onClick={() =>
                    void runCommandStep(
                      () => executeHumanCommand(command),
                      "研究控制操作已执行。",
                    )
                  }
                >
                  执行已确认控制
                </Button>
              ) : null}

              {command.confirmation_receipt && capabilityCommand ? (
                <Button
                  size="sm"
                  variant="primary"
                  loading={pending}
                  loadingText="正在执行…"
                  onClick={() => void handleAuthorize()}
                >
                  执行已确认的权限操作
                </Button>
              ) : null}
            </div>
          ) : null}

          {command.confirmation_receipt ||
          command.control_execution ||
          authorization ? (
            <details className="lumen-command-receipts rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-2">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary">
                操作回执
              </summary>
              <div className="mt-2 space-y-2">
                {command.confirmation_receipt ? (
                  <div className="space-y-1">
                    <div className="font-semibold text-mr-ink">已记录你的确认</div>
                    <p className="m-0 text-mr-ink-secondary">
                      {controlCommand
                        ? command.executed
                          ? "操作已执行，回执已保存。"
                          : "确认已记录，控制尚未执行。"
                        : authorization
                          ? "权限操作已记录，回执已保存。"
                          : "尚未签发权限，请核对后执行。"}
                    </p>
                    <details className="text-mr-ink-muted">
                      <summary className="cursor-pointer">确认回执</summary>
                      <code className="block break-all font-mono text-[12px] text-mr-ink">
                        {command.confirmation_receipt.receipt_ref}
                      </code>
                    </details>
                  </div>
                ) : null}

                {command.control_execution ? (
                  <div className="space-y-1 border-t border-mr-divider pt-1.5">
                    <div className="font-semibold text-mr-committed-fg">
                      执行结果 ·{" "}
                      {command.control_execution.status === "completed"
                        ? "已完成"
                        : command.control_execution.status}
                    </div>
                    <details className="text-mr-ink-muted">
                      <summary className="cursor-pointer">执行回执</summary>
                      <code className="block break-all font-mono text-[12px] text-mr-ink">
                        {command.control_execution.receipt_ref}
                      </code>
                    </details>
                  </div>
                ) : null}

                {authorization ? (
                  <div className="space-y-1 border-t border-mr-divider pt-1.5">
                    <div className="font-semibold text-mr-committed-fg">
                      权限状态 ·{" "}
                      {
                        {
                          granted: "已授予",
                          denied: "已拒绝",
                          revoked: "已撤销",
                        }[authorization.decision]
                      }
                    </div>
                    <details className="text-mr-ink-muted">
                      <summary className="cursor-pointer">权限回执</summary>
                      <code className="block break-all font-mono text-[12px] text-mr-ink">
                        {authorization.receipt_ref}
                      </code>
                    </details>
                  </div>
                ) : null}
              </div>
            </details>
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

export function BroadResearchAuthorizationCard({
  authorization,
  onChanged,
  onToast,
}: {
  authorization: HumanCapabilityAuthorization;
  onChanged: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
}) {
  const [pending, setPending] = React.useState(false);
  const [created, setCreated] = React.useState(false);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);

  const questRef = authorization.quest_ref ?? questIdentity(authorization.scope_ref);

  const handleRevokeDraft = async () => {
    if (pending || created) return;
    setPending(true);
    setError(null);
    try {
      await createHumanCommand(authorization.scope_ref, {
        command_kind: "capability_authorization",
        payload: {
          capability: "broad_research",
          decision: "revoked",
          scope: { quest_ref: questRef },
        },
      });
      setCreated(true);
      onToast?.("撤销授权草案已建立，请在操作卡片中预览并确认。", "neutral");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "创建撤销草案失败，当前授权保持不变。"),
      );
    } finally {
      setPending(false);
    }
  };

  return (
    <article className="lumen-command lumen-broad-authorization rounded-[14px] border border-mr-border bg-white/90">
      <details className="assistant-fold">
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2 px-3 py-2.5 text-[12px]">
          <div className="min-w-0 flex-1 space-y-0.5">
            <div className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
              <ShieldCheck
                className="h-3.5 w-3.5 text-mr-committed-fg shrink-0"
                aria-hidden="true"
              />
              <span>当前研究授权</span>
            </div>
            <div className="font-semibold text-[13px] text-mr-ink">
              常规、可撤销的本地研究已授权
            </div>
          </div>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2 text-[12px]">
          <p className="m-0 text-mr-ink-secondary">
            如需撤销，先生成草案并查看影响，确认后才会生效。
          </p>

          <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5">
            <summary className="cursor-pointer font-medium text-mr-ink-muted">
              技术详情
            </summary>
            <dl className="mt-1.5 mb-0 space-y-1 font-mono text-[12px] text-mr-ink">
              <div>
                <dt className="inline text-mr-ink-muted">研究任务：</dt>
                <dd className="inline m-0 break-all">{questRef}</dd>
              </div>
              <div>
                <dt className="inline text-mr-ink-muted">授权凭证：</dt>
                <dd className="inline m-0 break-all">
                  {authorization.receipt_ref}
                </dd>
              </div>
            </dl>
          </details>

          <Button
            size="sm"
            variant="outline"
            disabled={pending || created}
            loading={pending}
            loadingText="正在准备撤销草案…"
            onClick={() => void handleRevokeDraft()}
          >
            {created ? "撤销草案已建立，请审阅" : "申请撤销授权"}
          </Button>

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

export function ResearchControlDraftComposer({
  control,
  questions,
  scopeRef,
  onChanged,
  onToast,
}: {
  control: ResearchControlProjection;
  questions: readonly QuestionTreeItem[];
  scopeRef: string | null;
  onChanged: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
}) {
  if (!control.foreground) return null;
  return (
    <ResearchControlDraftComposerInner
      control={control}
      foreground={control.foreground}
      questions={questions}
      scopeRef={scopeRef}
      onChanged={onChanged}
      onToast={onToast}
    />
  );
}

function ResearchControlDraftComposerInner({
  control,
  foreground,
  questions,
  scopeRef,
  onChanged,
  onToast,
}: {
  control: ResearchControlProjection;
  foreground: NonNullable<ResearchControlProjection["foreground"]>;
  questions: readonly QuestionTreeItem[];
  scopeRef: string | null;
  onChanged: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
}) {
  const initialAction: ResearchControlAction =
    foreground.status === "suspended" ? "resume" : "pause";
  const [action, setAction] = React.useState<ResearchControlAction>(initialAction);
  const [targetScope, setTargetScope] =
    React.useState<ResearchControlTargetScope>("cycle");
  const [targetQuestionRef, setTargetQuestionRef] = React.useState(
    questions.find(
      (item) =>
        item.question_ref !== foreground.question_ref &&
        item.lifecycle_status === "active",
    )?.question_ref ?? foreground.question_ref,
  );
  const [runRef, setRunRef] = React.useState(
    control.managed_runs.find(
      (item) => !["completed", "terminated"].includes(item.status),
    )?.run_ref ?? "",
  );
  const [pruneRecordRef, setPruneRecordRef] = React.useState(
    control.recovery_records[0]?.prune_record_ref ?? "",
  );
  const [reason, setReason] = React.useState("operator_requested");
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);

  const availableActions = control.actions.length
    ? control.actions
    : (Object.keys(RESEARCH_CONTROL_LABELS) as ResearchControlAction[]);
  const activeQuestions = questions.filter(
    (item) => item.lifecycle_status === "active",
  );
  const selectableQuestions =
    action === "normal_switch" || action === "forced_switch"
      ? activeQuestions.filter(
          (item) => item.question_ref !== foreground.question_ref,
        )
      : activeQuestions;
  const managedRuns = control.managed_runs.filter(
    (item) => !["completed", "terminated"].includes(item.status),
  );
  const selectedPruneRecord =
    control.recovery_records.find(
      (item) => item.prune_record_ref === pruneRecordRef,
    ) ?? null;
  const effectiveScope = SCOPED_CONTROL_ACTIONS.has(action)
    ? targetScope
    : "cycle";
  const missingTarget =
    (effectiveScope === "run" && !runRef) ||
    (action === "restore" && !selectedPruneRecord) ||
    (QUESTION_TARGET_ACTIONS.has(action) &&
      action !== "restore" &&
      !selectableQuestions.some(
        (item) => item.question_ref === targetQuestionRef,
      ));

  React.useEffect(() => {
    if (!SCOPED_CONTROL_ACTIONS.has(action)) setTargetScope("cycle");
    if (action === "restore" && !selectedPruneRecord) {
      setPruneRecordRef(control.recovery_records[0]?.prune_record_ref ?? "");
    }
    if (
      QUESTION_TARGET_ACTIONS.has(action) &&
      action !== "restore" &&
      !selectableQuestions.some(
        (item) => item.question_ref === targetQuestionRef,
      )
    ) {
      setTargetQuestionRef(selectableQuestions[0]?.question_ref ?? "");
    }
    if (
      effectiveScope === "run" &&
      !managedRuns.some((item) => item.run_ref === runRef)
    ) {
      setRunRef(managedRuns[0]?.run_ref ?? "");
    }
  }, [
    action,
    control.recovery_records,
    effectiveScope,
    managedRuns,
    runRef,
    selectableQuestions,
    selectedPruneRecord,
    targetQuestionRef,
  ]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (pending || !scopeRef || !reason.trim() || missingTarget) return;
    setPending(true);
    setError(null);
    try {
      const target = {
        quest_ref: foreground.quest_ref,
        cycle_ref: foreground.cycle_ref,
        question_ref: foreground.question_ref,
        epoch: foreground.epoch,
        target_scope: effectiveScope,
        ...(effectiveScope === "run" ? { run_ref: runRef } : {}),
        ...(action === "restore" && selectedPruneRecord
          ? {
              target_question_ref: selectedPruneRecord.root_question_ref,
              prune_record_ref: selectedPruneRecord.prune_record_ref,
            }
          : QUESTION_TARGET_ACTIONS.has(action)
            ? { target_question_ref: targetQuestionRef }
            : {}),
      };
      await createHumanCommand(`quest:${foreground.quest_ref}`, {
        command_kind: "research_control",
        payload: { action, target, reason: reason.trim() },
      });
      onToast?.("控制草案已生成，请在上方查看操作影响并确认。", "neutral");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(caught, "生成控制草案失败，当前运行状态未受影响。"),
      );
    } finally {
      setPending(false);
    }
  };

  return (
    <section
      aria-label="研究控制"
      className="rounded-[14px] border border-mr-border bg-white/90 text-[12px]"
    >
      <details className="assistant-fold">
        <summary className="assistant-fold-summary flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2.5 font-semibold text-mr-ink-secondary">
          <span className="inline-flex items-center gap-1.5">
            <SlidersHorizontal
              className="h-3.5 w-3.5 text-mr-accent-fg-soft"
              aria-hidden="true"
            />
            <span>研究控制草案</span>
          </span>
          <span className="text-mr-ink-muted font-normal">
            {foreground.stage} · {foreground.status}
          </span>
        </summary>

        <div className="assistant-fold-body border-t border-mr-divider px-3 py-2.5 space-y-2.5">
          <p className="m-0 text-mr-ink-muted">
            不会直接写入状态；先生成精确草案，查看影响预览并确认后才会执行。
          </p>

          <form
            onSubmit={(event) => void handleSubmit(event)}
            className="space-y-2"
          >
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">控制动作</span>
              <select
                aria-label="控制动作"
                value={action}
                onChange={(e) =>
                  setAction(e.target.value as ResearchControlAction)
                }
                className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
              >
                {availableActions.map((item) => (
                  <option key={item} value={item}>
                    {RESEARCH_CONTROL_LABELS[item]}
                  </option>
                ))}
              </select>
            </label>

            {SCOPED_CONTROL_ACTIONS.has(action) ? (
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  控制范围
                </span>
                <select
                  aria-label="控制范围"
                  value={targetScope}
                  onChange={(e) =>
                    setTargetScope(e.target.value as ResearchControlTargetScope)
                  }
                  className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                >
                  <option value="cycle">本轮研究</option>
                  <option value="stage">当前阶段</option>
                  <option value="run">单次运行（Run）</option>
                </select>
              </label>
            ) : null}

            {effectiveScope === "run" ? (
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  目标运行
                </span>
                <select
                  aria-label="目标运行"
                  value={runRef}
                  onChange={(e) => setRunRef(e.target.value)}
                  className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                >
                  {managedRuns.map((item) => (
                    <option key={item.run_ref} value={item.run_ref}>
                      {item.run_kind} · {item.status} · {item.run_ref}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {QUESTION_TARGET_ACTIONS.has(action) && action !== "restore" ? (
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  目标子课题
                </span>
                <select
                  aria-label="目标子课题"
                  value={targetQuestionRef}
                  onChange={(e) => setTargetQuestionRef(e.target.value)}
                  className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                >
                  {selectableQuestions.map((item) => (
                    <option key={item.question_ref} value={item.question_ref}>
                      {item.title ?? item.question_ref}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {action === "restore" ? (
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  恢复记录
                </span>
                <select
                  aria-label="恢复记录"
                  value={pruneRecordRef}
                  onChange={(e) => setPruneRecordRef(e.target.value)}
                  className="h-8 w-full rounded-[8px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                >
                  {control.recovery_records.map((item) => (
                    <option
                      key={item.prune_record_ref}
                      value={item.prune_record_ref}
                    >
                      {item.root_question_ref} · {item.affected_question_count} 个子课题
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">操作理由</span>
              <Input
                aria-label="操作理由"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="h-8 text-[12px]"
              />
            </label>

            <Button
              type="submit"
              size="sm"
              variant="outline"
              disabled={pending || !reason.trim() || missingTarget}
              loading={pending}
              loadingText="正在生成草案…"
            >
              查看操作草案
            </Button>
          </form>

          {action === "restore" && !selectedPruneRecord ? (
            <p role="status" className="m-0 text-mr-ink-muted">
              当前没有可恢复的剪裁记录。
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
    </section>
  );
}
