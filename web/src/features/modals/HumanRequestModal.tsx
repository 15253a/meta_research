import * as React from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  FileCode2,
  FileText,
  FolderOpen,
  Globe,
  Hand,
  KeyRound,
  Loader2,
  MessageSquare,
  Paperclip,
  Printer,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  Upload,
  Wrench,
  X,
} from "lucide-react";
import {
  authorizeHumanCommand,
  confirmHumanCommand,
  createHumanCommand,
  deliverPendingHumanRequestResponse,
  downloadHumanRequestHandoff,
  hasLegacyHumanRequestMaterial,
  humanRequestRecoveryCollectionError,
  humanResponseDeliveryState,
  hydratePendingHumanRequestRecovery,
  pendingHumanRequestResponse,
  pendingHumanRequestResponsePreview,
  previewHumanCommand,
  ProductError,
  readHumanRequestHandoff,
  reconcileHumanRequestResponses,
  respondToHumanRequest,
  retryHumanRequest,
  sendCompanionMessage,
  startNewCompanionSession,
  subscribeHumanResponseDelivery,
  type CompanionMessage,
  type HumanCapabilityAuthorization,
  type HumanCollaborationProjection,
  type HumanCommand,
  type HumanReplyMaterial,
  type HumanRequestHandoff,
  type HumanRequestImpactPreview,
  type HumanRequestItem,
  type HumanRequestResponseBody,
} from "@/api";
import { useReplyStream } from "@/chatReplyStream";
import { usePageDraft } from "@/pageDraft";
import {
  encodeUploadedFiles,
  fetchWorkMaterialReference,
  workMaterialErrorMessage,
  WorkMaterialError,
  type ServerMaterialSelection,
  type WorkMaterialReference,
  type WorkMaterialUpload,
} from "@/workMaterialApi";
import type {
  HumanRequestKind,
  HumanRequestModalProps,
  ToastHandler,
} from "@/app/types";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Input,
  Textarea,
} from "@/design-system/ui";
import {
  describeHighRiskAuthorization,
  HUMAN_REQUEST_KIND_META,
  HUMAN_REQUEST_STATUS_META,
  MetaTrace,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import {
  buildSelfContainedHandoffHtml,
  buildSelfContainedHandoffMarkdown,
  triggerTextFileDownload,
  type HumanRequestHandoffRecord,
} from "@/shared/handoffExport";
import {
  formatResearchDurationHours,
  QuestResearchTimeCard,
} from "./QuestResearchTimeCard";

const ALL_KINDS: readonly HumanRequestKind[] = [
  "library_reconnect",
  "external_material_api_access",
  "offline_action",
  "capability_authorization",
  "system_operation_help",
  "research_time_extension",
];

const KIND_ICONS: Record<
  HumanRequestKind,
  React.ComponentType<{ className?: string }>
> = {
  library_reconnect: Globe,
  external_material_api_access: KeyRound,
  offline_action: Hand,
  capability_authorization: ShieldAlert,
  system_operation_help: Wrench,
  research_time_extension: Clock,
};

const REQUEST_DIALOGUE_COPY: Record<
  HumanRequestKind,
  { draftLabel: string; draftPlaceholder: string }
> = {
  library_reconnect: {
    draftLabel: "就图书馆恢复事项发消息",
    draftPlaceholder: "询问当前状态，或说明你希望怎样处理……",
  },
  external_material_api_access: {
    draftLabel: "就外部材料事项发消息",
    draftPlaceholder: "询问为什么需要材料，或讨论替代路线……",
  },
  offline_action: {
    draftLabel: "就线下操作事项发消息",
    draftPlaceholder: "询问步骤、安全边界，或说明现场限制……",
  },
  capability_authorization: {
    draftLabel: "就权限事项发消息",
    draftPlaceholder: "询问风险，或讨论更窄的授权范围……",
  },
  system_operation_help: {
    draftLabel: "就系统操作失败发消息",
    draftPlaceholder: "询问错误背景或确认将重试哪个操作……",
  },
  research_time_extension: {
    draftLabel: "就研究预算调整发消息",
    draftPlaceholder: "了解尚缺工作、预计耗时和不延长时可交付的内容……",
  },
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function reasonCode(error: unknown): string {
  return error instanceof Error ? error.message : "request_failed";
}

function humanRequestScopeStale(code: string, error?: unknown): boolean {
  return (
    code === "root_agent_human_request_scope_stale" ||
    code === "root_human_request_scope_stale" ||
    code === "quest_time_budget_revision_stale" ||
    code === "human_request_not_current" ||
    code === "human_request_response_conflict" ||
    code === "resource.conflict" ||
    code === "precondition.failed" ||
    code === "fence.stale" ||
    (error instanceof ProductError && error.httpStatus === 409)
  );
}

function stringifyCompact(value: unknown): string {
  if (value === undefined || value === null) return "未提供";
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function documentText(
  value: Record<string, unknown> | undefined,
  ...keys: string[]
): string | undefined {
  for (const key of keys) {
    const candidate = value?.[key];
    if (typeof candidate === "string" && candidate.trim()) return candidate;
  }
  return undefined;
}

function messageText(message: CompanionMessage): string {
  return (
    (message.role === "user" ? message.display_message : null) ??
    message.content ??
    message.message ??
    message.text ??
    ""
  );
}

function renderLinkedText(value: string): React.ReactNode {
  return value.split(/(https?:\/\/[^\s]+)/g).map((part, index) =>
    /^https?:\/\//.test(part) ? (
      <a
        key={`${index}:${part}`}
        href={part}
        target="_blank"
        rel="noopener noreferrer"
        className="text-mr-accent-fg-soft underline underline-offset-2 break-all"
      >
        {part}
      </a>
    ) : (
      part
    ),
  );
}

function scopeLabel(request: HumanRequestItem): string {
  return request.direct_waiters?.some((w) => w.wait_scope === "quest")
    ? "影响整个研究"
    : "只影响相关任务";
}

function explicitRequestDecisions(
  request?: Pick<HumanRequestItem, "evaluation" | "disposition">,
): string[] {
  const evalDec =
    typeof request?.evaluation?.decision === "string"
      ? request.evaluation.decision
      : null;
  const dispDec =
    typeof request?.disposition?.decision === "string"
      ? request.disposition.decision
      : null;
  return [evalDec, dispDec].filter((v): v is string => Boolean(v));
}

type ReceiptTone = "committed" | "caution" | "neutral";

function humanRequestReceiptPresentation(
  request: HumanRequestItem,
  options: { recorded: boolean; retryStatus: "processing" | "succeeded" | null },
): { tone: ReceiptTone; title: string; summary: string } {
  const explicitDecisions = explicitRequestDecisions(request);
  const hasContradictory = explicitDecisions.some((v) => v !== "satisfied");
  const onlyDeclinedContradiction =
    hasContradictory &&
    explicitDecisions.every((v) => v === "satisfied" || v === "declined");
  const statusLabel =
    HUMAN_REQUEST_STATUS_META[request.status]?.label ?? request.status;

  if (
    options.retryStatus === "succeeded" &&
    (request.status === "open" || request.status === "satisfied") &&
    !hasContradictory
  ) {
    return {
      tone: "committed",
      title: "原任务已收到重试请求",
      summary: "重试请求已交回研究流程，系统会继续推进原任务。",
    };
  }
  const prefix =
    options.recorded || request.responses?.length
      ? "回应已提交"
      : "请求状态已更新";
  const title = `${prefix} · ${statusLabel}`;
  switch (request.status) {
    case "satisfied":
      if (hasContradictory) {
        if (onlyDeclinedContradiction) {
          return {
            tone: "neutral",
            title,
            summary: "你的决定已收到并交回研究流程，系统会按此调整后续安排。",
          };
        }
        return {
          tone: "caution",
          title,
          summary:
            "已收到你的回应，但当前核验结果尚未完全确认满足，相关任务可能尚未恢复；请查看详情或留意后续提示。",
        };
      }
      return {
        tone: "committed",
        title,
        summary: "你的回应已收到并交回研究流程，系统会继续推进相关研究工作。",
      };
    case "unsatisfied":
      return {
        tone: "caution",
        title,
        summary:
          "已收到你的回应，但当前条件尚未完全满足，相关任务暂未恢复；请留意后续补充说明或新待办。",
      };
    case "expired":
      return {
        tone: "caution",
        title,
        summary: "这项请求已过期；如仍需协助，系统会在必要时发起新的事项。",
      };
    case "declined":
      return {
        tone: "neutral",
        title,
        summary: "你的决定已收到并交回研究流程，系统会按此调整后续安排。",
      };
    case "withdrawn":
      return {
        tone: "neutral",
        title,
        summary: "这项请求已撤回，无需继续处理。",
      };
    case "superseded":
      return {
        tone: "neutral",
        title,
        summary: "这项请求已有更新版本或后续事项替代，请查看最新待办。",
      };
    default:
      return {
        tone: hasContradictory && !onlyDeclinedContradiction ? "caution" : "neutral",
        title,
        summary: "你的回应已收到并交回研究流程。",
      };
  }
}

function buildFallbackHandoffRecord(
  request: HumanRequestItem,
  handoff: HumanRequestHandoff | null,
): HumanRequestHandoffRecord {
  const helpContextRaw =
    isRecord(request.target_assertion) &&
    isRecord(request.target_assertion.help_context)
      ? request.target_assertion.help_context
      : null;
  const sectionText = (key: string) =>
    handoff?.sections
      .find((s) => s.key === key)
      ?.paragraphs.join("\n\n") ?? "";

  const background =
    (helpContextRaw && typeof helpContextRaw.background === "string"
      ? helpContextRaw.background
      : "") ||
    sectionText("background") ||
    request.business_purpose ||
    request.obligation;

  const problem =
    (helpContextRaw && typeof helpContextRaw.problem === "string"
      ? helpContextRaw.problem
      : "") ||
    sectionText("problem") ||
    request.obligation;

  const impact =
    (helpContextRaw && typeof helpContextRaw.impact === "string"
      ? helpContextRaw.impact
      : undefined) ||
    sectionText("impact") ||
    undefined;

  const requestedDelivery =
    (helpContextRaw && typeof helpContextRaw.requested_delivery === "string"
      ? helpContextRaw.requested_delivery
      : undefined) ||
    sectionText("requested_delivery") ||
    undefined;

  return {
    item: request,
    helpContext: {
      background,
      problem,
      impact,
      requested_delivery: requestedDelivery,
    },
    authorization: request.required_authorization ?? null,
  };
}

export function HumanRequestModal({
  open,
  initialKind,
  data,
  onOpenChange,
  onToast,
}: HumanRequestModalProps) {
  const collaboration = data.snapshot?.human_collaboration;
  const items = React.useMemo(
    () => collaboration?.human_requests.items ?? [],
    [collaboration?.human_requests.items],
  );

  const [categoryFilter, setCategoryFilter] = React.useState<
    HumanRequestKind | "all"
  >(initialKind ?? "all");
  const [selectedRef, setSelectedRef] = React.useState<string | null>(null);
  const [recoveryDiagnostic, setRecoveryDiagnostic] = React.useState<
    string | null
  >(null);
  const [nestedDialogCount, setNestedDialogCount] = React.useState(0);

  const refreshAllRef = React.useRef(data.refreshAll);
  refreshAllRef.current = data.refreshAll;

  // Continuous IndexedDB sealed response reconciliation while human_requests is ready
  React.useEffect(() => {
    if (collaboration?.human_requests.status !== "ready") return;
    let active = true;
    let running = false;
    let failures = 0;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const schedule = (delay: number) => {
      if (!active || running) return;
      if (retryTimer !== null) clearTimeout(retryTimer);
      retryTimer = setTimeout(() => void reconcile(), delay);
    };

    const reconcile = async () => {
      if (!active || running) return;
      running = true;
      try {
        if (await reconcileHumanRequestResponses()) {
          void refreshAllRef.current();
        }
        failures = 0;
      } catch {
        failures += 1;
      } finally {
        if (active) {
          setRecoveryDiagnostic(humanRequestRecoveryCollectionError());
        }
        running = false;
        schedule(
          failures
            ? Math.min(1000 * 2 ** Math.min(failures - 1, 5), 30_000)
            : 30_000,
        );
      }
    };

    const wake = () => schedule(1000);
    const unsubscribe = subscribeHumanResponseDelivery(wake);
    const onVisible = () => {
      if (document.visibilityState === "visible") wake();
    };
    window.addEventListener("online", wake);
    document.addEventListener("visibilitychange", onVisible);
    void reconcile();
    return () => {
      active = false;
      if (retryTimer !== null) clearTimeout(retryTimer);
      unsubscribe();
      window.removeEventListener("online", wake);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [collaboration?.human_requests.status]);

  // Sync category filter and initial selection whenever modal opens or initialKind changes
  React.useEffect(() => {
    if (!open) return;
    const targetKind = initialKind ?? "all";
    setCategoryFilter(targetKind);
    const matching =
      targetKind === "all"
        ? items
        : items.filter((item) => item.kind === targetKind);
    const preferred =
      matching.find((item) => item.status === "open") ?? matching[0] ?? null;
    setSelectedRef((prev) => {
      if (prev && matching.some((item) => item.request_ref === prev)) {
        return prev;
      }
      return preferred?.request_ref ?? null;
    });
  }, [open, initialKind]); // eslint-disable-line react-hooks/exhaustive-deps

  // Ensure selectedRef falls back gracefully when items arrive asynchronously
  React.useEffect(() => {
    if (!open || items.length === 0) return;
    const matching =
      categoryFilter === "all"
        ? items
        : items.filter((item) => item.kind === categoryFilter);
    if (!selectedRef || !items.some((i) => i.request_ref === selectedRef)) {
      const preferred =
        matching.find((i) => i.status === "open") ??
        matching[0] ??
        items.find((i) => i.status === "open") ??
        items[0] ??
        null;
      setSelectedRef(preferred?.request_ref ?? null);
    }
  }, [open, items, categoryFilter, selectedRef]);

  const filteredItems = React.useMemo(() => {
    const base =
      categoryFilter === "all"
        ? items
        : items.filter((item) => item.kind === categoryFilter);
    const openOnes = base.filter((i) => i.status === "open");
    const closedOnes = base.filter((i) => i.status !== "open");
    return [...openOnes, ...closedOnes];
  }, [items, categoryFilter]);

  const openItems = React.useMemo(
    () => items.filter((item) => item.status === "open"),
    [items],
  );

  const selected =
    items.find((item) => item.request_ref === selectedRef) ??
    filteredItems[0] ??
    null;

  const queueSource =
    selected && selected.status === "open" ? openItems : filteredItems;
  const currentIdx = selected
    ? queueSource.findIndex((i) => i.request_ref === selected.request_ref)
    : -1;

  const handleSelectCategory = (kind: HumanRequestKind | "all") => {
    setCategoryFilter(kind);
    const nextMatching =
      kind === "all" ? items : items.filter((item) => item.kind === kind);
    const preferred =
      nextMatching.find((item) => item.status === "open") ??
      nextMatching[0] ??
      null;
    setSelectedRef(preferred?.request_ref ?? null);
  };

  const navigateQueue = (delta: number) => {
    if (queueSource.length <= 1 || currentIdx < 0) return;
    const nextIdx =
      (currentIdx + delta + queueSource.length) % queueSource.length;
    setSelectedRef(queueSource[nextIdx].request_ref);
  };

  const handleNestedDialogChange = React.useCallback((delta: number) => {
    setNestedDialogCount((c) => Math.max(0, c + delta));
  }, []);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        hideClose
        data-testid="human-request-modal"
        onEscapeKeyDown={(event) => {
          if (nestedDialogCount > 0) {
            event.preventDefault();
          }
        }}
        className="max-w-[min(1200px,calc(100vw-2rem))] h-[min(880px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
      >
        {/* Top Modal Header */}
        <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-3 min-w-0">
            <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-white border border-mr-accent-border shadow-xs">
              <MetaTrace
                variant="signature"
                className="h-5 w-5 text-mr-accent-fg-soft"
              />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <DialogTitle className="text-[16px]">
                  需要你处理的事项
                </DialogTitle>
                <Badge tone={openItems.length > 0 ? "caution" : "committed"}>
                  {openItems.length > 0
                    ? `待处理 ${openItems.length} 项`
                    : "暂无待处理"}
                </Badge>
                <Badge tone="neutral">共 {items.length} 条记录</Badge>
              </div>
              <DialogDescription className="mt-0.5 text-[12px]">
                这里列出需要你决定、提供材料或确认授权的事项；只有条件满足且无其他阻碍，相关任务才会继续推进。
              </DialogDescription>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {queueSource.length > 1 && currentIdx >= 0 ? (
              <div className="inline-flex items-center rounded-[9px] border border-mr-border bg-white p-0.5 text-[12px] mr-tabular">
                <button
                  type="button"
                  onClick={() => navigateQueue(-1)}
                  aria-label="上一条事项"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[6px] text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer"
                >
                  <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <span className="px-1.5 font-mono font-medium text-mr-ink">
                  {currentIdx + 1}/{queueSource.length}
                </span>
                <button
                  type="button"
                  onClick={() => navigateQueue(1)}
                  aria-label="下一条事项"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[6px] text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer"
                >
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : null}

            <button
              type="button"
              onClick={() => onOpenChange(false)}
              aria-label="关闭需要你处理的事项"
              className="inline-flex h-8 w-8 items-center justify-center rounded-[10px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {recoveryDiagnostic ? (
          <div
            role="status"
            className="shrink-0 border-b border-mr-caution-border bg-mr-caution-bg px-5 py-2 text-[12px] text-mr-caution-fg"
          >
            有本地回应恢复记录无法识别，原内容已保留（{recoveryDiagnostic}）。
          </div>
        ) : null}

        {/* Split Body: Left Category Nav + Queue List | Right Detail View */}
        <div className="flex-1 min-h-0 grid grid-cols-1 md:grid-cols-[270px_minmax(0,1fr)] overflow-hidden bg-[#F8FAFD]">
          {/* Left Navigation & Queue */}
          <aside className="min-h-0 flex flex-col border-b md:border-b-0 md:border-r border-mr-border bg-white overflow-hidden">
            <nav
              aria-label="求助类别"
              className="shrink-0 border-b border-mr-divider p-3 space-y-1"
            >
              <div className="px-2 pb-1 text-[12px] font-semibold text-mr-ink-muted">
                求助类别
              </div>
              <button
                type="button"
                aria-current={categoryFilter === "all" ? "page" : undefined}
                onClick={() => handleSelectCategory("all")}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-[9px] px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer",
                  categoryFilter === "all"
                    ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                    : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                )}
              >
                <span>全部事项</span>
                <span className="font-mono text-[12px] mr-tabular">
                  {items.length}
                </span>
              </button>

              {ALL_KINDS.map((kind) => {
                const Icon = KIND_ICONS[kind];
                const meta = HUMAN_REQUEST_KIND_META[kind];
                const sameKind = items.filter((i) => i.kind === kind);
                const openCount = sameKind.filter((i) => i.status === "open").length;
                const active = categoryFilter === kind;
                return (
                  <button
                    key={kind}
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => handleSelectCategory(kind)}
                    className={cn(
                      "flex w-full items-center justify-between gap-2 rounded-[9px] px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer",
                      active
                        ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                        : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                    )}
                  >
                    <span className="inline-flex items-center gap-2 min-w-0">
                      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">{meta.label}</span>
                    </span>
                    <span className="inline-flex items-center gap-1 shrink-0 font-mono text-[12px] mr-tabular">
                      {openCount > 0 ? (
                        <span className="rounded-full bg-mr-caution-bg px-1.5 py-0 text-mr-caution-fg font-semibold">
                          {openCount}
                        </span>
                      ) : null}
                      <span className="text-mr-ink-muted">{sameKind.length}</span>
                    </span>
                  </button>
                );
              })}
            </nav>

            {/* Queue List */}
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-2.5 space-y-1.5">
              {filteredItems.length === 0 ? (
                <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-3.5 text-[12px] text-mr-ink-muted space-y-1">
                  <div className="font-semibold text-mr-ink-secondary">
                    当前分类暂无事项
                  </div>
                  <p className="m-0 leading-[1.5]">
                    研究过程中的普通等待或系统重试不会自动变成你的待办。
                  </p>
                </div>
              ) : (
                filteredItems.map((item) => {
                  const kMeta = HUMAN_REQUEST_KIND_META[item.kind];
                  const sMeta = HUMAN_REQUEST_STATUS_META[item.status];
                  const isSelected = selected?.request_ref === item.request_ref;
                  return (
                    <button
                      key={item.request_ref}
                      type="button"
                      onClick={() => setSelectedRef(item.request_ref)}
                      aria-label={`${kMeta.label} · ${item.obligation}`}
                      className={cn(
                        "w-full rounded-[11px] border p-2.5 text-left transition-colors cursor-pointer space-y-1",
                        isSelected
                          ? "border-mr-accent bg-mr-accent-soft/45 shadow-xs"
                          : "border-mr-divider bg-white hover:bg-mr-surface-subtle",
                        item.status === "open" &&
                          !isSelected &&
                          "border-l-[3px] border-l-[#9A4E07]",
                      )}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-[12px] font-medium text-mr-ink-muted truncate">
                          {kMeta.shortLabel}
                        </span>
                        <Badge tone={sMeta.tone} className="py-0">
                          {sMeta.label}
                        </Badge>
                      </div>
                      <div className="text-[13px] font-semibold text-mr-ink line-clamp-2 leading-[1.4]">
                        {item.obligation}
                      </div>
                      <div className="text-[12px] text-mr-ink-muted">
                        {scopeLabel(item)}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          {/* Right Detail Panel — STRICTLY KEYED ON selected.request_ref (NEVER revision!) */}
          <div className="min-h-0 flex flex-col overflow-hidden">
            {selected ? (
              <HumanRequestDetailPane
                key={selected.request_ref}
                request={selected}
                questTitle={data.activeQuestTitle}
                collaboration={collaboration}
                onChanged={() => void data.refreshAll()}
                onToast={onToast}
                onNestedDialogChange={handleNestedDialogChange}
              />
            ) : (
              <div className="flex-1 flex flex-col items-center justify-center p-8 text-center space-y-2">
                <CheckCircle2
                  className="h-9 w-9 text-mr-committed-fg"
                  aria-hidden="true"
                />
                <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                  当前没有需要你处理的事项
                </h3>
                <p className="m-0 max-w-md text-[13px] text-mr-ink-secondary">
                  当研究流程确实需要你的判断、外部材料、图书馆重连或专项授权时，会第一时间出现在这里。
                </p>
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── Request Detail Pane (Keyed strictly on request.request_ref) ── */

function HumanRequestDetailPane({
  request,
  questTitle,
  collaboration,
  onChanged,
  onToast,
  onNestedDialogChange,
}: {
  request: HumanRequestItem;
  questTitle: string;
  collaboration?: HumanCollaborationProjection;
  onChanged: () => void;
  onToast: ToastHandler;
  onNestedDialogChange: (delta: number) => void;
}) {
  const [handoff, setHandoff] = React.useState<HumanRequestHandoff | null>(null);
  const [handoffError, setHandoffError] = React.useState<string | null>(null);
  const [handoffReloadTick, setHandoffReloadTick] = React.useState(0);
  const [downloading, setDownloading] = React.useState<"md" | "html" | "pdf" | null>(
    null,
  );
  const [dialogueOpen, setDialogueOpen] = React.useState(false);

  const [selectedReplyRefs, setSelectedReplyRefs] = usePageDraft<string[]>(
    `hr-replies:${request.request_ref}`,
    [],
  );

  const scopeRef = collaboration?.companion.scope_ref ?? null;
  const questRef =
    typeof request.quest_ref === "string" && request.quest_ref
      ? request.quest_ref
      : null;

  const requestMessages = React.useMemo(
    () =>
      (collaboration?.companion.messages ?? []).filter(
        (m) =>
          m.scope_ref === scopeRef &&
          m.view_context?.kind === "human_request" &&
          m.view_context.quest_ref === questRef &&
          m.view_context.request_ref === request.request_ref,
      ),
    [collaboration?.companion.messages, scopeRef, questRef, request.request_ref],
  );

  const selectedReplies = React.useMemo(
    () =>
      requestMessages.filter(
        (m) =>
          m.role === "assistant" &&
          m.status === "completed" &&
          Boolean(m.message_ref) &&
          selectedReplyRefs.includes(m.message_ref!),
      ),
    [requestMessages, selectedReplyRefs],
  );

  // Load real handoff sections from backend
  React.useEffect(() => {
    const controller = new AbortController();
    let running = false;
    let failures = 0;
    let retryAt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const read = async () => {
      if (controller.signal.aborted || running) return;
      clearTimeout(timer);
      if (Date.now() < retryAt) {
        timer = setTimeout(() => void read(), retryAt - Date.now());
        return;
      }
      running = true;
      const attempt = new AbortController();
      const cancel = () => attempt.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const deadline = setTimeout(cancel, 22_000);
      try {
        const value = await readHumanRequestHandoff(
          request.request_ref,
          request.revision,
          attempt.signal,
        );
        if (!controller.signal.aborted) {
          setHandoff(value);
          setHandoffError(null);
          failures = 0;
          retryAt = 0;
        }
      } catch (caught) {
        if (!controller.signal.aborted) {
          setHandoffError(reasonCode(caught));
          failures += 1;
          retryAt =
            Date.now() +
            Math.max(
              caught instanceof ProductError ? caught.retryAfterMs : 0,
              Math.min(2_000 * 2 ** Math.min(failures - 1, 4), 30_000),
            );
          timer = setTimeout(() => void read(), retryAt - Date.now());
        }
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener("abort", cancel);
        running = false;
      }
    };

    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [request.request_ref, request.revision, handoffReloadTick]);

  const handleDownloadHandoff = async (format: "md" | "html" | "pdf") => {
    if (downloading) return;
    setDownloading(format);
    const filename = `human-request-${request.request_id}-r${request.revision}.${format}`;
    try {
      const blob = await downloadHumanRequestHandoff(
        request.request_ref,
        request.revision,
        format,
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      onToast(`已下载求助交接单（${filename}）。`, "committed");
    } catch {
      // Fallback to client-side self-contained handoff generator
      const record = buildFallbackHandoffRecord(request, handoff);
      if (format === "md") {
        const md = buildSelfContainedHandoffMarkdown(record, questTitle);
        triggerTextFileDownload(filename, md, "text/markdown;charset=utf-8");
        onToast(`已使用本地自包含导出下载交接单（${filename}）。`, "committed");
      } else {
        const html = buildSelfContainedHandoffHtml(record, questTitle);
        if (format === "html") {
          triggerTextFileDownload(filename, html, "text/html;charset=utf-8");
          onToast(`已使用本地自包含导出下载交接单（${filename}）。`, "committed");
        } else {
          const blob = new Blob([html], { type: "text/html;charset=utf-8" });
          const url = URL.createObjectURL(blob);
          const popup = window.open(url, "_blank", "noopener,noreferrer");
          if (popup) {
            onToast("已打开打印版交接单，可在新窗口中选择「另存为 PDF」。", "committed");
          } else {
            triggerTextFileDownload(
              `human-request-${request.request_id}-print.html`,
              html,
              "text/html;charset=utf-8",
            );
            onToast("弹窗受限，已下载打印版 HTML 交接单，打开后可另存为 PDF。", "caution");
          }
          window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
        }
      }
    } finally {
      setDownloading(null);
    }
  };

  const kindMeta = HUMAN_REQUEST_KIND_META[request.kind];
  const statusMeta = HUMAN_REQUEST_STATUS_META[request.status];
  const affectsWholeQuest = Boolean(
    request.direct_waiters?.some((w) => w.wait_scope === "quest"),
  );

  return (
    <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
      {/* Detail Sub-header */}
      <div className="shrink-0 border-b border-mr-divider bg-white px-5 py-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
            <Badge tone={kindMeta.tone}>{kindMeta.label}</Badge>
            <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
            <span
              className={cn(
                "font-medium",
                affectsWholeQuest ? "text-mr-caution-fg" : "text-mr-ink-secondary",
              )}
            >
              {affectsWholeQuest ? "影响整个研究" : "仅影响相关任务"}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  data-testid="modal-export-handoff-btn"
                  disabled={downloading !== null}
                  className="h-7 px-2.5 text-[12px]"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{downloading ? "导出中…" : "导出交接单"}</span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-[280px]">
                <DropdownMenuLabel className="font-normal text-[12px] text-mr-ink-secondary">
                  <span className="block font-semibold text-mr-ink mb-0.5">
                    下载自包含求助交接材料
                  </span>
                  发给同事或外部 AI 即可零背景理解当前情境与卡点
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  data-testid="export-handoff-md"
                  onSelect={() => void handleDownloadHandoff("md")}
                >
                  <FileText className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                  <span>下载 Markdown（.md）</span>
                </DropdownMenuItem>
                <DropdownMenuItem
                  data-testid="export-handoff-html"
                  onSelect={() => void handleDownloadHandoff("html")}
                >
                  <FileCode2 className="h-4 w-4 text-mr-stage-plan shrink-0" aria-hidden="true" />
                  <span>下载独立网页（.html）</span>
                </DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={() => void handleDownloadHandoff("pdf")}
                >
                  <Printer className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
                  <span>下载 PDF / 打印版</span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>

            <Button
              variant={dialogueOpen ? "brand" : "outline"}
              size="sm"
              data-testid="modal-ask-assistant-btn"
              aria-expanded={dialogueOpen}
              onClick={() => setDialogueOpen((prev) => !prev)}
              className="h-7 px-2.5 text-[12px]"
            >
              <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {dialogueOpen
                  ? "收起助手对话"
                  : requestMessages.length > 0
                    ? `问助手 (${requestMessages.length})`
                    : "问助手"}
              </span>
            </Button>
          </div>
        </div>

        <h3 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
          {renderLinkedText(request.obligation)}
        </h3>
        {request.business_purpose ? (
          <p className="m-0 text-[13px] leading-[1.55] text-mr-ink-secondary">
            {renderLinkedText(request.business_purpose)}
          </p>
        ) : null}
      </div>

      {/* Body Split: Scrollable Core + Optional Request-Scoped Companion Dialogue */}
      <div className="flex flex-1 min-h-0 overflow-hidden divide-x divide-mr-divider">
        <div className="flex-1 min-w-0 overflow-y-auto mr-pane-scroll p-5 space-y-4">
          {/* Handoff Context Section */}
          <section
            aria-label="求助交接材料"
            className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
                <Sparkles
                  className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                  aria-hidden="true"
                />
                <span>现场背景与交接说明</span>
              </div>
              <span className="text-[12px] text-mr-ink-muted font-mono mr-tabular">
                修订 {request.revision}
              </span>
            </div>

            {handoffError ? (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
              >
                <span>
                  {handoffError === "request_failed:409"
                    ? "该请求修订已更新，请重新读取后核对。"
                    : "交接材料暂时无法更新，将自动重试。"}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-[12px]"
                  onClick={() => {
                    setHandoffReloadTick((t) => t + 1);
                    onChanged();
                  }}
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  <span>重新读取</span>
                </Button>
              </div>
            ) : null}

            {!handoff && !handoffError ? (
              <p role="status" className="m-0 text-[12px] text-mr-ink-muted">
                正在读取求助说明…
              </p>
            ) : null}

            {handoff?.is_current === false ? (
              <p className="m-0 rounded-[9px] bg-mr-caution-bg px-3 py-1.5 text-[12px] text-mr-caution-fg">
                这是历史请求修订；正式提交前，请先确认当前请求。
              </p>
            ) : null}

            {handoff?.sections.map((section) => (
              <div key={section.key} className="space-y-1">
                <h4 className="m-0 text-[13px] font-semibold text-mr-ink">
                  {section.title}
                </h4>
                {section.paragraphs.map((paragraph, idx) => (
                  <p
                    key={idx}
                    className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary"
                  >
                    {renderLinkedText(paragraph)}
                  </p>
                ))}
              </div>
            ))}

            {request.acceptance_conditions &&
            request.acceptance_conditions.length > 0 ? (
              <div className="border-t border-mr-divider pt-2.5 space-y-1.5">
                <div className="text-[12px] font-semibold text-mr-ink-secondary">
                  恢复推进所需条件
                </div>
                <ul className="m-0 pl-4 list-disc space-y-1 text-[13px] leading-[1.55] text-mr-ink-secondary">
                  {request.acceptance_conditions.map((cond, idx) => (
                    <li key={idx}>{cond}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </section>

          {/* Time Extension Live Research Time + Receipt */}
          {request.kind === "research_time_extension" ? (
            <>
              <QuestResearchTimeCard
                questRef={request.quest_ref ?? null}
                refreshKey={String(request.responses?.length ?? 0)}
              />
              <TimeExtensionReceipt request={request} />
            </>
          ) : null}

          {/* Formal Response Form — NEVER keyed on revision! */}
          <RequestResponseForm
            request={request}
            selectedReplies={selectedReplies}
            workspacePath={collaboration?.companion.workspace_path ?? undefined}
            commands={collaboration?.commands.items ?? []}
            authorizations={collaboration?.commands.authorizations ?? []}
            onChanged={onChanged}
            onToast={onToast}
            onNestedDialogChange={onNestedDialogChange}
          />

          {/* Collapsed Technical Identity & Receipts */}
          <RequestTechnicalDetails
            request={request}
            otherBlockers={collaboration?.human_requests.waiting.other_blockers ?? []}
          />
        </div>

        {/* Optional Request-Scoped Companion Dialogue */}
        {dialogueOpen ? (
          <RequestCompanionDialogue
            request={request}
            scopeRef={scopeRef}
            questRef={questRef}
            companion={collaboration?.companion}
            messages={requestMessages}
            selectedReplyRefs={selectedReplyRefs}
            onToggleSelectReply={(msgRef, checked) =>
              setSelectedReplyRefs((prev) =>
                checked
                  ? [...prev.filter((id) => id !== msgRef), msgRef]
                  : prev.filter((id) => id !== msgRef),
              )
            }
            onChanged={onChanged}
            onCollapse={() => setDialogueOpen(false)}
          />
        ) : null}
      </div>
    </div>
  );
}

/* ── Formal Response Form + Secondary Review Dialog ─────────────── */

type SubmitResponseFn = (
  facts?: Record<string, unknown>,
  decision?: "provided" | "declined" | "deferred",
  materials?: {
    selection: ServerMaterialSelection | null;
    uploads?: WorkMaterialUpload[];
  },
  alreadyReviewed?: boolean,
) => Promise<void>;

function buildReplyMaterials(input?: {
  selection: ServerMaterialSelection | null;
  uploads?: WorkMaterialUpload[];
}): HumanReplyMaterial[] {
  if (!input) return [];
  const out: HumanReplyMaterial[] = [];
  if (input.selection) {
    out.push({ kind: "server_reference", selection: input.selection });
  }
  if (input.uploads?.length) {
    for (const up of input.uploads) {
      out.push({
        kind: "upload",
        relative_path: up.relative_path,
        media_type: up.media_type,
        content_base64: up.content_base64,
      });
    }
  }
  return out;
}

function RequestResponseForm({
  request,
  selectedReplies,
  workspacePath,
  commands,
  authorizations,
  onChanged,
  onToast,
  onNestedDialogChange,
}: {
  request: HumanRequestItem;
  selectedReplies: CompanionMessage[];
  workspacePath?: string;
  commands: HumanCommand[];
  authorizations: HumanCapabilityAuthorization[];
  onChanged: () => void;
  onToast: ToastHandler;
  onNestedDialogChange: (delta: number) => void;
}) {
  const [note, setNote] = usePageDraft(`hr-note:${request.request_ref}`, "");
  const [sealedResponse, setSealedResponse] =
    React.useState<HumanRequestResponseBody | null>(null);
  const [recoveryReady, setRecoveryReady] = React.useState(false);
  const [pending, setPending] = React.useState(false);
  const [review, setReview] = React.useState<HumanRequestResponseBody | null>(
    null,
  );
  const reviewActionRef = React.useRef<(() => Promise<void>) | null>(null);
  const reviewTriggerRef = React.useRef<HTMLElement | null>(null);
  const deliveringRef = React.useRef(false);
  const mountedRef = React.useRef(true);
  const currentRequestRef = React.useRef(request.request_ref);
  currentRequestRef.current = request.request_ref;

  const [recorded, setRecorded] = React.useState(
    () => humanResponseDeliveryState(request.request_ref)?.status === "recorded",
  );
  const [retryStatus, setRetryStatus] = React.useState<
    "processing" | "succeeded" | null
  >(null);
  const [submittedRetry, setSubmittedRetry] = React.useState<
    Record<string, unknown> | undefined
  >();
  const [error, setError] = React.useState<string | null>(null);

  const evaluationDecision =
    typeof request.evaluation?.decision === "string"
      ? request.evaluation.decision
      : null;

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  React.useEffect(() => {
    if (!review) return;
    onNestedDialogChange(1);
    return () => onNestedDialogChange(-1);
  }, [review, onNestedDialogChange]);

  React.useEffect(() => {
    let active = true;
    let readSeq = 0;
    const sync = () => {
      const seq = ++readSeq;
      const delivery = humanResponseDeliveryState(request.request_ref);
      if (delivery?.status === "recorded") {
        setRecorded(true);
        setSealedResponse(null);
        setError(delivery.error ?? null);
        setRecoveryReady(true);
        onChanged();
        return;
      }
      if (delivery?.status === "pending") setRecorded(false);
      if (delivery?.status === "rejected") {
        setRecorded(false);
        setError(delivery.error ?? "request_rejected");
      }
      void pendingHumanRequestResponsePreview(request.request_ref)
        .then((val) => {
          if (active && seq === readSeq) {
            setSealedResponse(val);
            setRecoveryReady(true);
          }
        })
        .catch((caught) => {
          if (active && seq === readSeq) {
            setError(reasonCode(caught));
            setRecoveryReady(false);
          }
        });
    };
    sync();
    const unsub = subscribeHumanResponseDelivery(sync);
    return () => {
      active = false;
      unsub();
    };
  }, [request.request_ref]); // eslint-disable-line react-hooks/exhaustive-deps

  const markResponseRecorded = () => {
    if (!mountedRef.current || currentRequestRef.current !== request.request_ref) {
      return;
    }
    setRecorded(true);
    setNote((curr) => (curr === note ? "" : curr));
    onToast("正式回应已提交并交回研究流程。", "committed");
    onChanged();
  };

  const deliverResponse = async (response: HumanRequestResponseBody) => {
    if (
      deliveringRef.current ||
      (recorded && evaluationDecision !== "needs_input")
    ) {
      return;
    }
    deliveringRef.current = true;
    setPending(true);
    setError(null);
    try {
      await hydratePendingHumanRequestRecovery(request.request_ref);
      const pendingRec = pendingHumanRequestResponse(request.request_ref);
      if (pendingRec) {
        if (pendingRec.request_ref !== request.request_ref) {
          throw new ProductError("human_request_response_recovery_conflict");
        }
        await deliverPendingHumanRequestResponse(request.request_ref);
        if (mountedRef.current) setSealedResponse(null);
        markResponseRecorded();
        return;
      }
      if (
        response.decision === "provided" &&
        hasLegacyHumanRequestMaterial(request.request_ref) &&
        !response.materials?.length
      ) {
        throw new ProductError("human_response_material_reselection_required");
      }
      await respondToHumanRequest(request.request_ref, response);
      if (mountedRef.current) setSealedResponse(null);
      markResponseRecorded();
    } catch (caught) {
      if (!mountedRef.current) return;
      const code = reasonCode(caught);
      const stale = humanRequestScopeStale(code, caught);
      if (stale) {
        setSealedResponse(null);
      } else {
        void pendingHumanRequestResponsePreview(request.request_ref)
          .then((val) => {
            if (mountedRef.current) setSealedResponse(val);
          })
          .catch(() => undefined);
      }
      setError(
        stale
          ? "任务已更新，这次回应未提交。正在刷新当前待办，请在更新后重新选择。"
          : code,
      );
      if (stale) onChanged();
    } finally {
      deliveringRef.current = false;
      if (mountedRef.current) {
        setPending(false);
        setReview(null);
      }
    }
  };

  const openSecondaryReview = (
    body: HumanRequestResponseBody,
    customConfirmAction?: () => Promise<void>,
    explicitTrigger?: HTMLElement | null,
  ) => {
    reviewTriggerRef.current =
      explicitTrigger ??
      (document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null);
    reviewActionRef.current = customConfirmAction ?? null;
    setReview(body);
  };

  const submit: SubmitResponseFn = async (
    facts = {},
    decision = "provided",
    materials,
    alreadyReviewed = false,
  ) => {
    if (
      (pending && !alreadyReviewed) ||
      (recorded && evaluationDecision !== "needs_input")
    ) {
      return;
    }
    const response: HumanRequestResponseBody = {
      decision,
      facts: { ...facts },
      note: [note, ...selectedReplies.map((m) => messageText(m))]
        .filter((v) => v.trim())
        .join("\n\n"),
    };
    if (selectedReplies.length > 0) {
      response.facts = {
        ...response.facts,
        companion_selections: selectedReplies.map((m) => ({
          message_ref: m.message_ref,
          native_session_generation: m.native_session_generation,
          native_session_ref: m.native_session_ref,
        })),
      };
    }
    if (decision === "provided" && materials) {
      const built = buildReplyMaterials(materials);
      if (built.length > 0) response.materials = built;
    }
    if (
      !sealedResponse &&
      decision === "provided" &&
      hasLegacyHumanRequestMaterial(request.request_ref) &&
      !response.materials?.length
    ) {
      setError("human_response_material_reselection_required");
      return;
    }
    if (sealedResponse || alreadyReviewed) {
      await deliverResponse(sealedResponse ?? response);
      return;
    }
    openSecondaryReview(response);
  };

  const retryOperation = async () => {
    if (pending || recorded || retryStatus === "processing") return;
    setPending(true);
    setError(null);
    try {
      const result = await retryHumanRequest(request.request_ref, note);
      if (result.retry.status === "failed") {
        setRetryStatus(null);
        setError(result.retry.reason.code);
        onChanged();
        return;
      }
      setRetryStatus(result.retry.status);
      setSubmittedRetry(result.responses?.at(-1));
      onToast("已提交重试请求。", "committed");
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };

  const unresolvedResponse = !recorded && Boolean(sealedResponse);
  const latestResponse = request.responses?.at(-1);
  const retryReceipt =
    request.kind === "system_operation_help"
      ? submittedRetry ?? latestResponse
      : undefined;

  const retryDetails =
    retryReceipt &&
    isRecord(retryReceipt.facts) &&
    retryReceipt.facts.action === "retry" ? (
      <div className="space-y-1 text-[12px]">
        {typeof retryReceipt.note === "string" && retryReceipt.note ? (
          <p className="m-0 text-mr-ink">已提交的处理说明：{retryReceipt.note}</p>
        ) : null}
        <details>
          <summary className="cursor-pointer text-mr-ink-muted select-none">
            查看重试回执
          </summary>
          <code className="block mt-1 font-mono text-mr-ink">
            {String(retryReceipt.response_ref ?? "")}
          </code>
        </details>
      </div>
    ) : null;

  if (
    recoveryReady &&
    !unresolvedResponse &&
    (request.status !== "open" || retryStatus === "succeeded")
  ) {
    const receipt = humanRequestReceiptPresentation(request, {
      recorded,
      retryStatus,
    });
    return (
      <section
        role="status"
        data-receipt-tone={receipt.tone}
        className={cn(
          "rounded-[14px] border p-4 space-y-2 text-[13px]",
          receipt.tone === "committed"
            ? "border-mr-committed-border bg-mr-committed-bg/60 text-mr-committed-fg"
            : receipt.tone === "caution"
              ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg"
              : "border-mr-border bg-mr-surface-subtle text-mr-ink",
        )}
      >
        <div className="flex items-center gap-2 font-semibold">
          {receipt.tone === "committed" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : null}
          <span>{receipt.title}</span>
        </div>
        {retryDetails}
        <p className="m-0 leading-[1.6] text-mr-ink-secondary">
          {receipt.summary}
        </p>
        {error ? (
          <p role="alert" className="m-0 text-[12px] text-mr-blocker-fg">
            本地恢复记录暂未清理，系统会继续核对（{error}）。
          </p>
        ) : null}
        <SubmittedMaterialReferences responses={request.responses ?? []} />
      </section>
    );
  }

  const projectedRetryProcessing =
    request.kind === "system_operation_help" &&
    isRecord(latestResponse) &&
    latestResponse.decision === "provided" &&
    isRecord(latestResponse.facts) &&
    latestResponse.facts.action === "retry" &&
    request.evaluation === null &&
    request.disposition === null;
  const retryProcessing = retryStatus === "processing" || projectedRetryProcessing;

  const awaitingOwner =
    request.kind !== "system_operation_help" &&
    ((recorded && evaluationDecision !== "needs_input") ||
      ((request.responses?.length ?? 0) > 0 &&
        evaluationDecision !== "needs_input"));

  if (awaitingOwner) {
    return (
      <section
        role="status"
        className="rounded-[14px] border border-mr-committed-border bg-mr-committed-bg/65 p-4 space-y-2 text-[13px]"
      >
        <div className="flex items-center gap-2 font-semibold text-mr-committed-fg">
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>回应已提交</span>
        </div>
        {error ? (
          <p role="alert" className="m-0 text-[12px] text-mr-blocker-fg">
            本地恢复记录暂未清理，系统会继续核对（{error}）。
          </p>
        ) : null}
        <SubmittedMaterialReferences responses={request.responses ?? []} />
        <p className="m-0 text-mr-ink-secondary leading-[1.6]">
          你的回应已收到并交回研究流程；如有附带服务器路径材料，仍保留在原位置供按需读取。待系统核对完成且无其他阻碍后，相关任务会继续推进。
        </p>
      </section>
    );
  }

  const formDisabled = pending || Boolean(sealedResponse) || !recoveryReady;

  return (
    <div className="space-y-3.5">
      {!recoveryReady ? (
        <p role="status" className="m-0 text-[12px] text-mr-ink-muted">
          正在核对原提交记录…
        </p>
      ) : null}

      {/* Secondary Review Dialog ("审阅正式回应") */}
      {review ? (
        <HumanResponseReviewDialog
          request={request}
          response={review}
          pending={pending}
          triggerElement={reviewTriggerRef.current}
          onClose={() => {
            if (!pending) {
              reviewActionRef.current = null;
              setReview(null);
            }
          }}
          onConfirm={() => {
            const action = reviewActionRef.current;
            if (!action) {
              void deliverResponse(review);
              return;
            }
            reviewActionRef.current = null;
            setPending(true);
            void action().finally(() => {
              if (mountedRef.current) {
                setPending(false);
                setReview(null);
              }
            });
          }}
        />
      ) : null}

      {selectedReplies.length > 0 ? (
        <section
          aria-label="已选助手说明"
          className="rounded-[12px] border border-mr-accent-border bg-mr-accent-soft/35 p-3 space-y-1.5 text-[12px]"
        >
          <div className="font-semibold text-mr-accent-fg-soft">
            已选助手说明 · 尚未提交（{selectedReplies.length} 条）
          </div>
          {selectedReplies.map((m) => (
            <p
              key={m.message_ref}
              className="m-0 rounded-[8px] bg-white px-2.5 py-1.5 text-mr-ink leading-[1.55]"
            >
              {messageText(m)}
            </p>
          ))}
          <div className="text-mr-ink-muted">
            正式提交将附带以上说明；文件材料仍需在下方明确选择。
          </div>
        </section>
      ) : null}

      {sealedResponse ? (
        <section
          role="status"
          className="rounded-[12px] border border-mr-caution-border bg-mr-caution-bg p-3.5 space-y-2 text-[12px]"
        >
          <div className="font-semibold text-mr-caution-fg">
            提交结果待确认 · 本地封存记录已保护
          </div>
          {sealedResponse.note ? (
            <p className="m-0 text-mr-ink">{sealedResponse.note}</p>
          ) : null}
          {sealedResponse.materials
            ?.filter((item) => item.kind === "server_reference")
            .map((item, idx) =>
              item.kind === "server_reference" ? (
                <div
                  key={idx}
                  className="rounded-[8px] bg-white/80 p-2 font-mono text-mr-ink"
                >
                  <div>{item.selection.absolute_path}</div>
                  {item.selection.description ? (
                    <div className="font-sans text-mr-ink-secondary">
                      {item.selection.description}
                    </div>
                  ) : null}
                </div>
              ) : null,
            )}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              disabled={pending}
              onClick={() => void submit()}
            >
              核对原提交
            </Button>
            <span className="text-mr-ink-secondary">
              正在自动核对原提交；安全重投仅使用封存正文与原材料，不会被新草稿替换。
            </span>
          </div>
        </section>
      ) : null}

      {recoveryReady && hasLegacyHumanRequestMaterial(request.request_ref) ? (
        <p
          role="status"
          className="m-0 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
        >
          检测到旧版材料恢复记录。原入库回执保留；请重新选择文件或原路径后提交，旧记录不会自动重放。
        </p>
      ) : null}

      {request.kind === "library_reconnect" ? (
        <LibraryReconnectForm
          request={request}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={formDisabled}
          workspacePath={workspacePath}
          onNestedDialogChange={onNestedDialogChange}
        />
      ) : null}

      {request.kind === "research_time_extension" ? (
        <TimeExtensionForm
          request={request}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={formDisabled}
        />
      ) : null}

      {request.kind === "external_material_api_access" ||
      request.kind === "offline_action" ? (
        <NaturalLanguageMaterialForm
          request={request}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={formDisabled}
          workspacePath={workspacePath}
          onNestedDialogChange={onNestedDialogChange}
        />
      ) : null}

      {request.kind === "capability_authorization" ? (
        <PermissionAuthorizationForm
          request={request}
          commands={commands}
          authorizations={authorizations}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={formDisabled}
          onChanged={onChanged}
          onOpenAuthorizationReview={(confirmAction, triggerEl) =>
            openSecondaryReview(
              {
                decision: "provided",
                facts: { authorization: request.required_authorization },
                note: [note, ...selectedReplies.map((m) => messageText(m))]
                  .filter((v) => v.trim())
                  .join("\n\n"),
              },
              confirmAction,
              triggerEl,
            )
          }
        />
      ) : null}

      {request.kind === "system_operation_help" ? (
        retryProcessing ? (
          <section
            role="status"
            className="rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/40 p-4 space-y-2 text-[13px]"
          >
            <div className="font-semibold text-mr-accent-fg-soft">
              重试进行中
            </div>
            <p className="m-0 text-mr-ink-secondary">
              重试请求已提交，正在等待原任务接续。
            </p>
            {retryDetails}
          </section>
        ) : (
          <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
            <label className="block space-y-1.5 text-[12px]">
              <span className="font-semibold text-mr-ink">处理说明（可选）</span>
              <Textarea
                rows={3}
                value={note}
                maxLength={4000}
                disabled={formDisabled}
                placeholder="说明你实际做了什么、核验结果和仍未解决的问题。"
                onChange={(e) => setNote(e.target.value)}
              />
            </label>
            <Button
              variant="primary"
              disabled={formDisabled}
              loading={pending}
              loadingText="正在提交重试…"
              onClick={() => void retryOperation()}
            >
              重试当前操作
            </Button>
          </section>
        )
      ) : null}

      {error ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[11px] border border-mr-blocker-border bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg"
        >
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          <div>
            <div className="font-semibold">
              {request.kind === "system_operation_help"
                ? "重试未成功"
                : sealedResponse
                  ? "提交结果待确认"
                  : "回应未提交"}
            </div>
            <p className="m-0 mt-0.5">
              {sealedResponse
                ? "已保留本次回应，正在自动核对原提交。"
                : error}
            </p>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/* ── Secondary Review Dialog ("审阅正式回应") ───────────────────── */

function HumanResponseReviewDialog({
  request,
  response,
  pending,
  triggerElement,
  onClose,
  onConfirm,
}: {
  request: HumanRequestItem;
  response: HumanRequestResponseBody;
  pending: boolean;
  triggerElement: HTMLElement | null;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const authSummary = response.facts?.authorization
    ? describeHighRiskAuthorization(response.facts.authorization, request)
    : null;

  const timeBudgetDecision = isRecord(response.facts.time_budget_decision)
    ? response.facts.time_budget_decision
    : null;

  React.useEffect(() => {
    return () => {
      if (triggerElement && triggerElement.isConnected) {
        window.requestAnimationFrame(() => {
          if (triggerElement.isConnected) {
            triggerElement.focus({ preventScroll: true });
          }
        });
      }
    };
  }, [triggerElement]);

  return (
    <Dialog
      open
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !pending) onClose();
      }}
    >
      <DialogContent
        aria-label="审阅正式回应"
        onEscapeKeyDown={(event) => {
          event.stopPropagation();
          if (pending) {
            event.preventDefault();
          }
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (triggerElement && triggerElement.isConnected) {
            triggerElement.focus({ preventScroll: true });
          }
        }}
        className="max-w-[min(620px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          {authSummary ? (
            <div className="flex items-center gap-2 mb-1">
              <Badge tone="caution">{authSummary.tagLabel}</Badge>
              <span className="text-[12px] text-mr-ink-muted">二次审阅确认</span>
            </div>
          ) : null}
          <DialogTitle>审阅正式回应</DialogTitle>
          <DialogDescription>
            确认后将把你的决定交回当前研究流程，并由系统核对推进。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-3.5 text-[13px]">
          <p className="m-0 font-semibold text-mr-ink leading-[1.55]">
            {request.obligation}
          </p>

          <dl className="m-0 grid grid-cols-1 sm:grid-cols-2 gap-2.5 rounded-[12px] border border-mr-divider bg-mr-surface-subtle p-3 text-[12px]">
            <div>
              <dt className="text-mr-ink-muted">回应决定</dt>
              <dd className="m-0 mt-0.5 font-semibold text-mr-ink">
                {response.decision === "provided"
                  ? "同意并提交回应"
                  : response.decision === "declined"
                    ? "拒绝此请求"
                    : "暂缓处理"}
              </dd>
            </div>
            <div>
              <dt className="text-mr-ink-muted">附加说明</dt>
              <dd className="m-0 mt-0.5 text-mr-ink whitespace-pre-wrap">
                {response.note || "未填写补充说明"}
              </dd>
            </div>
          </dl>

          {authSummary ? (
            <section
              aria-label="本次授权范围与后果"
              className="rounded-[12px] border border-mr-caution-border bg-mr-caution-bg/55 p-3.5 space-y-2.5"
            >
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="caution">{authSummary.tagLabel}</Badge>
                <strong className="text-mr-ink">
                  {authSummary.capabilityLabel}
                </strong>
              </div>
              <ul className="m-0 pl-4 list-disc space-y-1 text-mr-ink leading-[1.55]">
                {authSummary.scopePoints.map((pt, idx) => (
                  <li key={idx}>{pt}</li>
                ))}
              </ul>
              <div className="space-y-1 border-t border-mr-caution-border/60 pt-2">
                <p className="m-0 text-mr-ink">
                  <strong className="text-mr-committed-fg">同意后：</strong>
                  {authSummary.ifApproved}
                </p>
                <p className="m-0 text-mr-ink-secondary">
                  <strong className="text-mr-ink">拒绝后：</strong>
                  {authSummary.ifDeclined}
                </p>
              </div>
              {/* Raw authorization JSON & protocol keys strictly inside collapsed <details> */}
              <details className="rounded-[9px] border border-mr-divider bg-white/80 px-3 py-2 text-[12px]">
                <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                  技术详情
                </summary>
                <p className="mt-2 mb-1.5 text-mr-ink-muted">
                  请求标识：<code className="font-mono">{request.request_ref}</code> · 修订{" "}
                  <span className="font-mono mr-tabular">{request.revision}</span>
                </p>
                <pre className="m-0 max-h-52 overflow-auto rounded-[8px] bg-mr-surface-subtle p-2.5 font-mono text-[12px] text-mr-ink">
                  {JSON.stringify(response.facts.authorization, null, 2)}
                </pre>
              </details>
            </section>
          ) : (
            <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2 text-[12px]">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                技术详情
              </summary>
              <p className="mt-2 mb-0 text-mr-ink-muted">
                请求标识：<code className="font-mono">{request.request_ref}</code> · 修订{" "}
                <span className="font-mono mr-tabular">{request.revision}</span>
              </p>
            </details>
          )}

          {timeBudgetDecision ? (
            <section className="rounded-[12px] border border-mr-accent-border bg-mr-accent-soft/35 p-3 space-y-1 text-[12px]">
              <div className="font-semibold text-mr-ink">本次明确批准</div>
              <p className="m-0 text-mr-ink-secondary">
                {typeof timeBudgetDecision.additional_seconds === "number"
                  ? `增加 ${formatResearchDurationHours(timeBudgetDecision.additional_seconds)}`
                  : timeBudgetDecision.total_seconds == null
                    ? "不设固定截止"
                    : `新的总时长 ${formatResearchDurationHours(Number(timeBudgetDecision.total_seconds))}`}
                。已用时间和申请等候消耗继续保留。
              </p>
              {typeof timeBudgetDecision.confirmed_remaining_seconds ===
              "number" ? (
                <div className="pt-1 border-t border-mr-divider">
                  <div className="font-semibold text-mr-ink">
                    确认当前剩余{" "}
                    {formatResearchDurationHours(
                      timeBudgetDecision.confirmed_remaining_seconds,
                    )}
                  </div>
                  <p className="m-0 text-mr-ink-secondary">
                    校正依据：{String(timeBudgetDecision.correction_reason ?? "")}
                  </p>
                </div>
              ) : null}
            </section>
          ) : null}

          {response.materials?.length ? (
            <div className="rounded-[12px] border border-mr-divider bg-white p-3 space-y-1.5 text-[12px]">
              <div className="font-semibold text-mr-ink">附带材料</div>
              {response.materials.map((mat, idx) =>
                mat.kind === "server_reference" ? (
                  <div key={idx} className="text-mr-ink-secondary">
                    <span className="font-mono text-mr-ink">
                      {mat.selection.server.hostname} · {mat.selection.absolute_path}
                    </span>
                    {mat.selection.description ? (
                      <div>{mat.selection.description}</div>
                    ) : null}
                  </div>
                ) : mat.kind === "upload" ? (
                  <div key={idx} className="font-mono text-mr-ink">
                    本地上传 · {mat.relative_path}
                  </div>
                ) : null,
              )}
            </div>
          ) : null}
        </div>

        <DialogFooter>
          <Button variant="outline" disabled={pending} onClick={onClose}>
            返回修改
          </Button>
          <Button
            variant={authSummary ? "caution" : "primary"}
            loading={pending}
            loadingText="正在提交…"
            onClick={onConfirm}
          >
            确认提交回应
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ── Shared OptionalNote (Always forwards disabled!) ───────────── */

function OptionalNote({
  value,
  onChange,
  placeholder,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  disabled?: boolean;
}) {
  return (
    <label className="block space-y-1.5 text-[12px]">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-mr-ink">
          有自己的处理想法？只填这里也可以
        </span>
        <span className="text-mr-ink-muted">备注 · 可选</span>
      </div>
      <p className="m-0 text-mr-ink-muted">
        不需要先完成其他字段；核对时会判断是否还需补充。
      </p>
      <Textarea
        rows={2}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
      />
    </label>
  );
}

/* ── 1. Capability / High-Risk Authorization Form ──────────────── */

function PermissionAuthorizationForm({
  request,
  commands,
  authorizations,
  note,
  setNote,
  submit,
  disabled,
  onChanged,
  onOpenAuthorizationReview,
}: {
  request: HumanRequestItem;
  commands: HumanCommand[];
  authorizations: HumanCapabilityAuthorization[];
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponseFn;
  disabled: boolean;
  onChanged: () => void;
  onOpenAuthorizationReview: (
    action: () => Promise<void>,
    triggerEl?: HTMLElement | null,
  ) => void;
}) {
  const [recordedCommand, setRecordedCommand] =
    React.useState<HumanCommand | null>(null);
  const [recordedAuthorization, setRecordedAuthorization] =
    React.useState<HumanCapabilityAuthorization | null>(null);
  const [authorizationPending, setAuthorizationPending] = React.useState(false);
  const [authorizationError, setAuthorizationError] = React.useState<
    string | null
  >(null);
  const acceptingRef = React.useRef(false);

  const authorization = request.required_authorization ?? {};
  const authorizationScope = isRecord(authorization.scope)
    ? authorization.scope
    : {};
  const scopeSignature = stringifyCompact(authorizationScope);
  const targetSpecHash =
    typeof authorizationScope.target_spec_hash === "string"
      ? authorizationScope.target_spec_hash
      : "";
  const capability =
    typeof authorization.capability === "string" ? authorization.capability : "";
  const commandScopeRef = `human_request:${request.request_ref}`;

  const projectedCommand =
    [...commands]
      .reverse()
      .find(
        (item) =>
          item.scope_ref === commandScopeRef &&
          item.draft.command_kind === "capability_authorization" &&
          item.draft.payload.capability === capability &&
          item.draft.payload.decision === "granted" &&
          stringifyCompact(item.draft.payload.scope) === scopeSignature,
      ) ?? null;

  const command = recordedCommand ?? projectedCommand;

  const projectedAuthorization =
    authorizations.find(
      (item) =>
        item.confirmation_receipt_ref ===
          command?.confirmation_receipt?.receipt_ref &&
        item.decision === "granted" &&
        item.is_current !== false &&
        stringifyCompact(item.requirement) === stringifyCompact(authorization),
    ) ?? null;

  const authorizationReceipt =
    projectedAuthorization ??
    (recordedAuthorization &&
    !authorizations.some(
      (item) =>
        item.receipt_ref === recordedAuthorization.receipt_ref &&
        item.is_current === false,
    )
      ? recordedAuthorization
      : null);

  React.useEffect(() => {
    setRecordedCommand(null);
    setRecordedAuthorization(null);
    setAuthorizationPending(false);
    setAuthorizationError(null);
    acceptingRef.current = false;
  }, [request.request_ref, scopeSignature, targetSpecHash]);

  const rememberCommand = (result: HumanCommand): HumanCommand => {
    if (
      result.scope_ref !== commandScopeRef ||
      result.draft.command_kind !== "capability_authorization" ||
      result.draft.payload.capability !== capability ||
      result.draft.payload.decision !== "granted" ||
      stringifyCompact(result.draft.payload.scope) !== scopeSignature
    ) {
      throw new ProductError("capability_authorization_command_invalid");
    }
    setRecordedCommand(result);
    return result;
  };

  const accept = async () => {
    if (acceptingRef.current || disabled || !capability) return;
    acceptingRef.current = true;
    setAuthorizationPending(true);
    setAuthorizationError(null);
    try {
      let current = command ? rememberCommand(command) : null;
      let receipt = authorizationReceipt;
      if (!receipt) {
        if (!current) {
          current = rememberCommand(
            await createHumanCommand(commandScopeRef, {
              command_kind: "capability_authorization",
              payload: {
                capability,
                decision: "granted",
                scope: authorizationScope,
              },
            }),
          );
        }
        if (!current.confirmation_receipt) {
          const basis = current.impact_preview;
          if (
            basis?.status !== "current" ||
            basis.draft_revision !== current.draft_revision ||
            basis.draft_hash !== current.draft_hash
          ) {
            current = rememberCommand(await previewHumanCommand(current));
          }
          current = rememberCommand(await confirmHumanCommand(current));
        }
        receipt = await authorizeHumanCommand(current);
      }
      if (
        receipt.decision !== "granted" ||
        receipt.is_current === false ||
        stringifyCompact(receipt.requirement) !== stringifyCompact(authorization) ||
        !current?.confirmation_receipt ||
        receipt.confirmation_receipt_ref !== current.confirmation_receipt.receipt_ref
      ) {
        throw new ProductError("capability_authorization_invalid");
      }
      setRecordedAuthorization(receipt);
      await submit(
        { authorization_receipt_ref: receipt.receipt_ref },
        "provided",
        undefined,
        true,
      );
    } catch (caught) {
      const code = reasonCode(caught);
      const stale =
        humanRequestScopeStale(code, caught) ||
        code.includes("target_spec_hash") ||
        code === "capability_authorization_command_invalid";
      if (stale) {
        setRecordedCommand(null);
        setRecordedAuthorization(null);
      }
      setAuthorizationError(
        stale
          ? "任务已更新，正在刷新当前待办，请在更新后重新选择。"
          : `接受未完成（${code}），可再次点击“接受”重试。`,
      );
      onChanged();
    } finally {
      acceptingRef.current = false;
      setAuthorizationPending(false);
    }
  };

  const authDesc = describeHighRiskAuthorization(authorization, request);
  const preview = command?.impact_preview;

  return (
    <section
      aria-label="授权范围与操作后果说明"
      data-auth-mode={
        authDesc.isSingleHighRiskTarget ? "single_target" : "general_capability"
      }
      className="rounded-[15px] border border-mr-border bg-white overflow-hidden space-y-0"
    >
      <div aria-hidden="true" className="h-[3px] w-full bg-[#9A4E07]" />
      <div className="p-4 space-y-3.5 text-[13px]">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="caution" className="gap-1">
            <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{authDesc.tagLabel}</span>
          </Badge>
          <strong className="text-[14px] text-mr-ink">
            {authDesc.capabilityLabel}
          </strong>
        </div>

        <div className="rounded-[11px] bg-mr-surface-subtle p-3 space-y-1.5">
          <div className="text-[12px] font-semibold text-mr-ink-secondary">
            本次授权范围要点
          </div>
          <ul className="m-0 pl-4 list-disc space-y-1 text-mr-ink leading-[1.55]">
            {authDesc.scopePoints.map((pt, idx) => (
              <li key={idx}>{pt}</li>
            ))}
          </ul>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x divide-mr-divider rounded-[11px] border border-mr-divider overflow-hidden">
          <div className="p-3 bg-mr-committed-bg/30 space-y-1">
            <div className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-committed-fg">
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>同意后</span>
            </div>
            <p className="m-0 text-mr-ink-secondary leading-[1.55]">
              {authDesc.ifApproved}
            </p>
          </div>
          <div className="p-3 bg-mr-surface-subtle/50 space-y-1">
            <div className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-secondary">
              <Ban className="h-3.5 w-3.5" aria-hidden="true" />
              <span>拒绝后</span>
            </div>
            <p className="m-0 text-mr-ink-secondary leading-[1.55]">
              {authDesc.ifDeclined}
            </p>
          </div>
        </div>

        <p className="m-0 text-[12px] text-mr-ink-muted">{authDesc.reviewLead}</p>

        <div
          className="flex flex-wrap items-center gap-2"
          aria-busy={authorizationPending || disabled}
        >
          <Button
            variant="caution"
            data-testid="modal-high-risk-accept-btn"
            disabled={disabled || authorizationPending || !capability}
            loading={authorizationPending}
            loadingText="正在提交…"
            onClick={(event) =>
              onOpenAuthorizationReview(accept, event.currentTarget)
            }
          >
            接受
          </Button>
          <Button
            variant="outline"
            disabled={disabled || authorizationPending}
            onClick={() => void submit({}, "declined")}
          >
            拒绝
          </Button>
          <Button
            variant="ghost"
            disabled={disabled || authorizationPending}
            onClick={() => void submit({}, "deferred")}
          >
            稍后处理
          </Button>
        </div>

        {authorizationError ? (
          <div
            role="alert"
            className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
          >
            {authorizationError}
          </div>
        ) : null}

        {!capability ? (
          <div className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg">
            授权范围尚未提供，暂时无法接受。
          </div>
        ) : null}

        <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2">
          <summary className="cursor-pointer text-[12px] font-medium text-mr-ink-secondary select-none">
            添加备注（可选）
          </summary>
          <div className="mt-2">
            <OptionalNote
              value={note}
              disabled={disabled || authorizationPending}
              onChange={setNote}
              placeholder="写下限制、疑问或建议的替代方案。"
            />
          </div>
        </details>

        {Object.keys(authorization).length > 0 ? (
          <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px]">
            <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
              技术详情
            </summary>
            <pre className="mt-2 mb-0 max-h-52 overflow-auto rounded-[8px] bg-white p-2.5 font-mono text-[12px] text-mr-ink">
              {JSON.stringify(authorization, null, 2)}
            </pre>
          </details>
        ) : null}

        {request.impact_preview ? (
          <ImpactPreviewFold preview={request.impact_preview} />
        ) : preview ? (
          <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px]">
            <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
              查看影响说明（可选）
            </summary>
            <div className="mt-2 space-y-2">
              {preview.owner_previews.map((owner) => (
                <div
                  key={owner.digest}
                  className="rounded-[8px] bg-white p-2.5 space-y-1"
                >
                  <div>
                    <strong>会发生：</strong>
                    {owner.will_happen.join("；") || "无"}
                  </div>
                  <div>
                    <strong>不会发生：</strong>
                    {owner.will_not_happen.join("；") || "无"}
                  </div>
                  <div>
                    <strong>风险与失效条件：</strong>
                    {[...owner.risks, ...owner.stale_conditions].join("；") || "无"}
                  </div>
                </div>
              ))}
            </div>
          </details>
        ) : null}
      </div>
    </section>
  );
}

/* ── 2. Time Extension Form & Receipt ──────────────────────────── */

function TimeExtensionReceipt({ request }: { request: HumanRequestItem }) {
  const latest = request.responses?.at(-1);
  if (!latest) {
    return (
      <p className="m-0 text-[12px] text-mr-ink-secondary">
        预算调整请求待处理，当前规划参考保持不变；预算本身不限制继续研究。
      </p>
    );
  }
  const approval = isRecord(latest.time_budget_approval)
    ? latest.time_budget_approval
    : null;
  const resumed = request.direct_waiters?.some(
    (w) => w.resume_validation?.consumption != null,
  );
  return (
    <section
      aria-label="延时处理结果"
      className="rounded-[12px] border border-mr-divider bg-white p-3.5 space-y-1.5 text-[12px]"
    >
      <div className="font-semibold text-mr-ink">
        {approval
          ? "预算已生效"
          : latest.decision === "declined"
            ? "已明确拒绝延时，预算保持不变"
            : latest.decision === "deferred"
              ? "已暂缓决定，预算保持不变"
              : "回应已记录，尚无预算生效回执"}
      </div>
      <p className="m-0 text-mr-ink-secondary">
        {resumed
          ? "研究流程已收到并处理该回应；后续进展请查看研究时间线。"
          : "尚未确认研究已恢复。"}
      </p>
      {approval ? (
        <details>
          <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
            查看预算变更回执
          </summary>
          <pre className="mt-1.5 mb-0 max-h-48 overflow-auto rounded-[8px] bg-mr-surface-subtle p-2.5 font-mono text-[12px] text-mr-ink">
            {JSON.stringify(approval, null, 2)}
          </pre>
        </details>
      ) : null}
    </section>
  );
}

function TimeExtensionForm({
  request,
  note,
  setNote,
  submit,
  disabled,
}: {
  request: HumanRequestItem;
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponseFn;
  disabled: boolean;
}) {
  const condition = request.target_assertion?.condition;
  const extension =
    isRecord(condition) && isRecord(condition.time_extension)
      ? condition.time_extension
      : {};
  const revision =
    typeof extension.budget_revision === "string"
      ? extension.budget_revision
      : null;
  const requested =
    typeof extension.requested_additional_seconds === "number"
      ? String(extension.requested_additional_seconds / 3600)
      : "";

  const [hours, setHours] = usePageDraft(
    `hr-time-hours:${request.request_ref}`,
    requested,
  );
  const [mode, setMode] = usePageDraft<"additional" | "total" | "unlimited">(
    `hr-time-mode:${request.request_ref}`,
    "additional",
  );
  const [correct, setCorrect] = usePageDraft(
    `hr-time-correct:${request.request_ref}`,
    false,
  );
  const [remaining, setRemaining] = usePageDraft(
    `hr-time-remaining:${request.request_ref}`,
    "",
  );
  const [reason, setReason] = usePageDraft(
    `hr-time-reason:${request.request_ref}`,
    "",
  );

  const seconds = Math.round(Number(hours) * 3600);
  const remainingSeconds = Math.round(Number(remaining) * 3600);
  const valid =
    (mode === "unlimited" ||
      (/^\d+(?:\.\d{1,2})?$/.test(hours) &&
        Number.isSafeInteger(seconds) &&
        (mode === "total" ? seconds >= 0 : seconds > 0))) &&
    (!correct ||
      (mode !== "unlimited" &&
        /^\d+(?:\.\d{1,2})?$/.test(remaining) &&
        Number.isSafeInteger(remainingSeconds) &&
        remainingSeconds >= 0 &&
        reason.trim().length > 0));

  return (
    <section
      aria-label="正式决定研究延时"
      className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5 text-[12px]"
    >
      <p className="m-0 text-mr-ink-secondary leading-[1.55]">
        选择新的规划参考并保留已用时间；达到、超出或暂不能准确核定预算本身不要求停止研究或申请延期。
      </p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <label className="block space-y-1">
          <span className="font-semibold text-mr-ink">调整预算方式</span>
          <select
            aria-label="调整预算方式"
            value={mode}
            disabled={disabled}
            onChange={(e) => setMode(e.currentTarget.value as typeof mode)}
            className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
          >
            <option value="additional">增加时长</option>
            <option value="total">设置新的总时长</option>
            <option value="unlimited">不设固定截止</option>
          </select>
        </label>

        {mode !== "unlimited" ? (
          <label className="block space-y-1">
            <span className="font-semibold text-mr-ink">
              {mode === "additional"
                ? "增加研究时间（小时）"
                : "新的总时长（小时）"}
            </span>
            <Input
              type="number"
              min={mode === "total" ? "0" : "0.01"}
              step="0.01"
              aria-label={
                mode === "additional"
                  ? "增加研究时间（小时）"
                  : "新的总时长（小时）"
              }
              value={hours}
              disabled={disabled}
              onChange={(e) => setHours(e.currentTarget.value)}
              className="font-mono text-[13px]"
            />
          </label>
        ) : null}
      </div>

      {mode !== "unlimited" ? (
        <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 space-y-2">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
            缺少历史计时依据时，明确校正余额
          </summary>
          <div className="mt-2 space-y-2.5">
            <label className="inline-flex items-center gap-2 cursor-pointer text-mr-ink">
              <input
                type="checkbox"
                checked={correct}
                disabled={disabled}
                onChange={(e) => setCorrect(e.currentTarget.checked)}
                className="h-4 w-4 accent-[#5349D6]"
              />
              <span>同时确认缺证后的当前剩余额度</span>
            </label>
            {correct ? (
              <div className="space-y-2">
                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">
                    确认当前剩余（小时）
                  </span>
                  <Input
                    type="number"
                    min="0"
                    step="0.01"
                    value={remaining}
                    disabled={disabled}
                    onChange={(e) => setRemaining(e.currentTarget.value)}
                    className="font-mono"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">
                    校正依据
                  </span>
                  <Textarea
                    rows={2}
                    value={reason}
                    maxLength={4000}
                    disabled={disabled}
                    onChange={(e) => setReason(e.currentTarget.value)}
                    placeholder="说明余额确认的依据。"
                  />
                </label>
              </div>
            ) : null}
          </div>
        </details>
      ) : null}

      <label className="block space-y-1">
        <span className="font-semibold text-mr-ink">延时处理说明（可选）</span>
        <Textarea
          rows={2}
          value={note}
          maxLength={4000}
          disabled={disabled}
          onChange={(e) => setNote(e.currentTarget.value)}
          placeholder="例如：同意延长，请优先补齐关键对照验证。"
        />
      </label>

      {!revision ? (
        <p role="alert" className="m-0 text-mr-blocker-fg font-medium">
          请求缺少预算修订依据，暂不能批准，请重新读取请求。
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          disabled={disabled || !valid || !revision}
          onClick={() =>
            void submit({
              time_budget_decision: {
                decision: "approve",
                expected_revision: revision,
                ...(mode === "additional"
                  ? { additional_seconds: seconds }
                  : { total_seconds: mode === "unlimited" ? null : seconds }),
                ...(correct && mode !== "unlimited"
                  ? {
                      confirmed_remaining_seconds: remainingSeconds,
                      correction_reason: reason,
                    }
                  : {}),
              },
            })
          }
        >
          {mode === "additional"
            ? "同意增加时间"
            : mode === "total"
              ? "同意新的总时长"
              : "同意不设固定截止"}
        </Button>
        <Button
          variant="outline"
          disabled={disabled}
          onClick={() => void submit({}, "declined")}
        >
          拒绝延时
        </Button>
        <Button
          variant="ghost"
          disabled={disabled}
          onClick={() => void submit({}, "deferred")}
        >
          稍后决定
        </Button>
      </div>
    </section>
  );
}

/* ── 3. Library Reconnect Form ─────────────────────────────────── */

function LibraryReconnectForm({
  request,
  note,
  setNote,
  submit,
  disabled,
  workspacePath,
  onNestedDialogChange,
}: {
  request: HumanRequestItem;
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponseFn;
  disabled: boolean;
  workspacePath?: string;
  onNestedDialogChange: (delta: number) => void;
}) {
  const [mode, setMode] = usePageDraft<"none" | "oa" | "material">(
    `hr-library-mode:${request.request_ref}`,
    "none",
  );
  const [selection, setSelection] = usePageDraft<ServerMaterialSelection | null>(
    `hr-material:${request.request_ref}`,
    null,
  );
  const [uploads, setUploads] = React.useState<WorkMaterialUpload[]>([]);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [uploadError, setUploadError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!pickerOpen) return;
    onNestedDialogChange(1);
    return () => onNestedDialogChange(-1);
  }, [pickerOpen, onNestedDialogChange]);

  const acquisitionPaperId =
    typeof request.target_assertion?.acquisition_paper_id === "string"
      ? request.target_assertion.acquisition_paper_id
      : null;

  return (
    <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5 text-[12px]">
      <div>
        <h4 className="m-0 text-[14px] font-semibold text-mr-ink">
          图书馆连接恢复选项
        </h4>
        <p className="m-0 mt-0.5 text-mr-ink-secondary">
          请恢复连接，或选择仅使用 OA、手动提供文献全文。登录仍在受控浏览器内完成。
        </p>
      </div>

      <div
        aria-label="图书馆访问恢复选项"
        className="grid grid-cols-1 sm:grid-cols-3 gap-2"
      >
        <button
          type="button"
          disabled={disabled}
          onClick={() =>
            void submit({ route: "institutional_browser_reconnected" })
          }
          className="rounded-[11px] border border-mr-accent bg-mr-accent-soft/45 p-3 text-left space-y-1 hover:bg-mr-accent-soft/75 transition-colors cursor-pointer disabled:opacity-50"
        >
          <span className="block text-[12px] font-semibold text-mr-accent-fg-soft">
            推荐 · 重新检查
          </span>
          <strong className="block text-[13px] text-mr-ink">我已重连</strong>
          <span className="block text-mr-ink-secondary">
            提交后会重新检查当前访问路线。
          </span>
        </button>

        <button
          type="button"
          disabled={disabled}
          onClick={() => setMode("oa")}
          className={cn(
            "rounded-[11px] border p-3 text-left space-y-1 transition-colors cursor-pointer disabled:opacity-50",
            mode === "oa"
              ? "border-mr-accent bg-mr-accent-soft/40"
              : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
          )}
        >
          <span className="block text-[12px] font-semibold text-mr-ink-muted">
            OA 替代
          </span>
          <strong className="block text-[13px] text-mr-ink">
            跳过，之后只用 OA
          </strong>
          <span className="block text-mr-ink-secondary">
            选择更窄的获取路线；无需申请额外权限。
          </span>
        </button>

        <button
          type="button"
          disabled={disabled}
          onClick={() => setMode("material")}
          className={cn(
            "rounded-[11px] border p-3 text-left space-y-1 transition-colors cursor-pointer disabled:opacity-50",
            mode === "material"
              ? "border-mr-accent bg-mr-accent-soft/40"
              : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
          )}
        >
          <span className="block text-[12px] font-semibold text-mr-ink-muted">
            提供全文
          </span>
          <strong className="block text-[13px] text-mr-ink">
            提供服务器文献或上传文件
          </strong>
          <span className="block text-mr-ink-secondary">
            保存服务器原路径或上传本地文件，交回研究流程核对。
          </span>
        </button>
      </div>

      {mode === "oa" ? (
        <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-3 space-y-2">
          <div className="font-semibold text-mr-ink">提交 OA-only 路线回应？</div>
          <p className="m-0 text-mr-ink-secondary">
            提交后系统会核对这条更窄的 OA 路线，不会建立新的授权。
          </p>
          {request.impact_preview ? (
            <ImpactPreviewFold preview={request.impact_preview} />
          ) : null}
          <Button
            variant="primary"
            size="sm"
            disabled={disabled}
            onClick={() => void submit({ route: "oa_only" })}
          >
            提交 OA 路线回应
          </Button>
        </div>
      ) : null}

      {mode === "material" ? (
        <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-3 space-y-2.5">
          <MaterialAttachmentControls
            selection={selection}
            uploads={uploads}
            disabled={disabled}
            onOpenServerPicker={() => setPickerOpen(true)}
            onClearSelection={() => setSelection(null)}
            onAddFiles={async (files) => {
              setUploadError(null);
              try {
                const encoded = await encodeUploadedFiles(files);
                setUploads((prev) => [...prev, ...encoded]);
              } catch (caught) {
                setUploadError(workMaterialErrorMessage(caught));
              }
            }}
            onRemoveUpload={(idx) =>
              setUploads((prev) => prev.filter((_, i) => i !== idx))
            }
          />
          {uploadError ? (
            <p role="alert" className="m-0 text-mr-blocker-fg">
              {uploadError}
            </p>
          ) : null}
          <p className="m-0 text-mr-ink-muted">
            服务器路径材料保留在原位置按需读取，不会额外复制。
          </p>
          <Button
            variant="primary"
            size="sm"
            disabled={disabled || (!selection && uploads.length === 0)}
            onClick={() =>
              void submit(
                {
                  route: "provided_material",
                  ...(acquisitionPaperId
                    ? { acquisition_paper_id: acquisitionPaperId }
                    : {}),
                },
                "provided",
                { selection, uploads },
              )
            }
          >
            提交全文来源回应
          </Button>
        </div>
      ) : null}

      <div className="border-t border-mr-divider pt-3 space-y-2">
        <OptionalNote
          value={note}
          disabled={disabled}
          onChange={setNote}
          placeholder="例如：先暂停这篇；或者改为向作者索取全文。"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-mr-ink-muted">
            这会提交暂缓说明，不会直接判定请求已满足。
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={disabled}
            onClick={() => void submit({}, "deferred")}
          >
            提交这条想法
          </Button>
        </div>
      </div>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        initialPath={workspacePath || "/"}
        title="选择服务器上的全文文献"
        onConfirmSelection={(sel) => setSelection(sel)}
      />
    </section>
  );
}

/* ── 4. External Material / Offline Action Form ────────────────── */

function NaturalLanguageMaterialForm({
  request,
  note,
  setNote,
  submit,
  disabled,
  workspacePath,
  onNestedDialogChange,
}: {
  request: HumanRequestItem;
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponseFn;
  disabled: boolean;
  workspacePath?: string;
  onNestedDialogChange: (delta: number) => void;
}) {
  const [selection, setSelection] = usePageDraft<ServerMaterialSelection | null>(
    `hr-material:${request.request_ref}`,
    null,
  );
  const [uploads, setUploads] = React.useState<WorkMaterialUpload[]>([]);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [uploadError, setUploadError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!pickerOpen) return;
    onNestedDialogChange(1);
    return () => onNestedDialogChange(-1);
  }, [pickerOpen, onNestedDialogChange]);

  const condition = isRecord(request.target_assertion?.condition)
    ? request.target_assertion.condition
    : {};
  const guidanceAssetRef = documentText(condition, "guidance_asset_ref");

  return (
    <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5 text-[12px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="m-0 text-[14px] font-semibold text-mr-ink">你的回应</h4>
          <p className="m-0 mt-0.5 text-mr-ink-muted">
            支持自然语言说明、服务器原路径文件/目录，或本地上传附件。
          </p>
        </div>
        {guidanceAssetRef ? (
          <a
            href={`/api/v1/research-assets/${encodeURIComponent(guidanceAssetRef)}/content`}
            download
            className="inline-flex items-center gap-1 rounded-[8px] border border-mr-border px-2.5 py-1 font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft/50"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            <span>下载参考材料</span>
          </a>
        ) : null}
      </div>

      <label className="block space-y-1">
        <span className="font-semibold text-mr-ink">自然语言回应 · 可选</span>
        <Textarea
          aria-label="自然语言回应"
          rows={3}
          value={note}
          disabled={disabled}
          onChange={(e) => setNote(e.target.value)}
          placeholder="写下结果、拒绝原因、限制或建议的替代路线。"
        />
      </label>

      <MaterialAttachmentControls
        selection={selection}
        uploads={uploads}
        disabled={disabled}
        onOpenServerPicker={() => setPickerOpen(true)}
        onClearSelection={() => setSelection(null)}
        onAddFiles={async (files) => {
          setUploadError(null);
          try {
            const encoded = await encodeUploadedFiles(files);
            setUploads((prev) => [...prev, ...encoded]);
          } catch (caught) {
            setUploadError(workMaterialErrorMessage(caught));
          }
        }}
        onRemoveUpload={(idx) =>
          setUploads((prev) => prev.filter((_, i) => i !== idx))
        }
      />

      {uploadError ? (
        <p role="alert" className="m-0 text-mr-blocker-fg">
          {uploadError}
        </p>
      ) : null}

      <p className="m-0 text-mr-ink-muted">
        提交后会将回应与原始文件位置交给研究流程按需读取，服务器原路径材料不会额外复制。
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          disabled={disabled}
          onClick={() => void submit({}, "provided", { selection, uploads })}
        >
          提交回应
        </Button>
        <Button
          variant="outline"
          disabled={disabled}
          onClick={() => void submit({}, "declined")}
        >
          无法提供 / 拒绝
        </Button>
        <Button
          variant="ghost"
          disabled={disabled}
          onClick={() => void submit({}, "deferred")}
        >
          稍后处理
        </Button>
      </div>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        initialPath={workspacePath || "/"}
        title="选择服务器上的原始材料"
        onConfirmSelection={(sel) => setSelection(sel)}
      />
    </section>
  );
}

/* ── Material Attachment Controls (Server Picker + Local Upload) ── */

function MaterialAttachmentControls({
  selection,
  uploads,
  disabled,
  onOpenServerPicker,
  onClearSelection,
  onAddFiles,
  onRemoveUpload,
}: {
  selection: ServerMaterialSelection | null;
  uploads: readonly WorkMaterialUpload[];
  disabled: boolean;
  onOpenServerPicker: () => void;
  onClearSelection: () => void;
  onAddFiles: (files: FileList) => Promise<void>;
  onRemoveUpload: (index: number) => void;
}) {
  const fileInputId = React.useId();
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={onOpenServerPicker}
        >
          <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{selection ? "更换服务器路径" : "选择服务器文件或目录"}</span>
        </Button>

        <label
          htmlFor={fileInputId}
          className={cn(
            "inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-mr-border bg-white px-3 text-[12px] font-medium text-mr-ink hover:bg-mr-accent-soft/50 transition-colors cursor-pointer",
            disabled && "opacity-50 pointer-events-none",
          )}
        >
          <Upload className="h-3.5 w-3.5" aria-hidden="true" />
          <span>上传本地文件</span>
          <input
            id={fileInputId}
            type="file"
            multiple
            disabled={disabled}
            className="sr-only"
            onChange={(e) => {
              if (e.currentTarget.files?.length) {
                void onAddFiles(e.currentTarget.files);
              }
              e.currentTarget.value = "";
            }}
          />
        </label>
      </div>

      {selection ? (
        <div className="flex items-start justify-between gap-2 rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/30 px-3 py-2">
          <div className="min-w-0 space-y-0.5">
            <div className="inline-flex items-center gap-1.5 font-mono font-semibold text-mr-ink break-all">
              <Paperclip className="h-3.5 w-3.5 shrink-0 text-mr-accent-fg-soft" aria-hidden="true" />
              <span>{selection.absolute_path}</span>
            </div>
            <div className="text-mr-ink-muted">
              {selection.server.hostname} ·{" "}
              {selection.kind === "directory" ? "目录" : "文件"}
              {selection.description ? ` · ${selection.description}` : ""}
            </div>
          </div>
          <Button
            variant="ghost"
            size="sm"
            disabled={disabled}
            aria-label="移除所选服务器路径"
            onClick={onClearSelection}
            className="h-7 px-2 text-mr-ink-muted hover:text-mr-blocker-fg"
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {uploads.length > 0 ? (
        <ul className="m-0 p-0 list-none space-y-1.5">
          {uploads.map((up, idx) => (
            <li
              key={`${up.relative_path}:${idx}`}
              className="flex items-center justify-between gap-2 rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-3 py-1.5"
            >
              <span className="font-mono text-mr-ink truncate">
                上传 · {up.relative_path}
              </span>
              <Button
                variant="ghost"
                size="sm"
                disabled={disabled}
                aria-label={`移除上传文件 ${up.relative_path}`}
                onClick={() => onRemoveUpload(idx)}
                className="h-6 px-1.5 text-mr-ink-muted hover:text-mr-blocker-fg"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/* ── Submitted Work Material References ────────────────────────── */

function SubmittedMaterialReferences({
  responses,
}: {
  responses: readonly Record<string, unknown>[];
}) {
  const [refs, setRefs] = React.useState<WorkMaterialReference[]>([]);
  const [error, setError] = React.useState<string | null>(null);

  const ids = React.useMemo(
    () =>
      responses.flatMap((res) => {
        const delivery = res.delivery as
          | { work_materials?: Array<{ reference_ref: string }> }
          | undefined;
        return delivery?.work_materials?.map((m) => m.reference_ref) ?? [];
      }),
    [responses],
  );
  const idKey = ids.join("|");

  React.useEffect(() => {
    if (!ids.length) {
      setRefs([]);
      return;
    }
    let active = true;
    setError(null);
    void Promise.all(ids.map(fetchWorkMaterialReference))
      .then((loaded) => {
        if (active) setRefs(loaded);
      })
      .catch((caught) => {
        if (active) setError(workMaterialErrorMessage(caught));
      });
    return () => {
      active = false;
    };
  }, [idKey]); // eslint-disable-line react-hooks/exhaustive-deps

  if (refs.length === 0 && !error) return null;

  return (
    <div className="space-y-1.5 text-[12px]">
      {refs.map((ref) => (
        <div
          key={ref.reference_ref}
          className="rounded-[9px] border border-mr-divider bg-white px-3 py-2 space-y-0.5"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono font-semibold text-mr-ink break-all">
              {ref.source.absolute_path}
            </span>
            <Badge tone={ref.read_state === "read" ? "committed" : "pending"}>
              {ref.read_state === "read" ? "已读取" : "已保存"}
            </Badge>
          </div>
          {ref.source.description ? (
            <p className="m-0 text-mr-ink-secondary">{ref.source.description}</p>
          ) : null}
          {ref.availability !== "available" ? (
            <p className="m-0 text-mr-caution-fg">
              {workMaterialErrorMessage(new WorkMaterialError(ref.availability))}
            </p>
          ) : null}
        </div>
      ))}
      {error ? (
        <p role="alert" className="m-0 text-mr-blocker-fg">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/* ── Impact Preview Fold ───────────────────────────────────────── */

function ImpactPreviewFold({
  preview,
}: {
  preview: HumanRequestImpactPreview;
}) {
  return (
    <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px]">
      <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
        查看影响说明
      </summary>
      <dl className="mt-2 mb-0 space-y-1.5 text-mr-ink-secondary">
        {preview.will_change?.length ? (
          <div>
            <dt className="font-semibold text-mr-ink">会改变</dt>
            <dd className="m-0">{preview.will_change.join("；")}</dd>
          </div>
        ) : null}
        {preview.will_not_change?.length ? (
          <div>
            <dt className="font-semibold text-mr-ink">不会改变</dt>
            <dd className="m-0">{preview.will_not_change.join("；")}</dd>
          </div>
        ) : null}
        {preview.risks?.length ? (
          <div>
            <dt className="font-semibold text-mr-ink">风险</dt>
            <dd className="m-0">{preview.risks.join("；")}</dd>
          </div>
        ) : null}
        {preview.stale_conditions?.length ? (
          <div>
            <dt className="font-semibold text-mr-ink">失效条件</dt>
            <dd className="m-0">{preview.stale_conditions.join("；")}</dd>
          </div>
        ) : null}
      </dl>
    </details>
  );
}

/* ── Request Technical Details Fold ────────────────────────────── */

function RequestTechnicalDetails({
  request,
  otherBlockers,
}: {
  request: HumanRequestItem;
  otherBlockers: string[];
}) {
  const evaluation =
    typeof request.evaluation?.decision === "string"
      ? request.evaluation.decision
      : "待核验";
  const disposition =
    typeof request.disposition?.decision === "string"
      ? request.disposition.decision
      : "待定";

  return (
    <details className="rounded-[12px] border border-mr-divider bg-white px-3.5 py-2.5 text-[12px]">
      <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
        查看请求身份、验收与恢复票据
      </summary>
      <dl className="mt-2.5 mb-0 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5 text-mr-ink-secondary">
        <div>
          <dt className="text-mr-ink-muted">请求标识</dt>
          <dd className="m-0 font-mono text-mr-ink break-all">
            {request.request_ref} · r{request.revision}
          </dd>
        </div>
        <div>
          <dt className="text-mr-ink-muted">发起主体</dt>
          <dd className="m-0 font-mono text-mr-ink">{request.issuer}</dd>
        </div>
        <div>
          <dt className="text-mr-ink-muted">核验结果 / 处置</dt>
          <dd className="m-0 font-mono text-mr-ink">
            {evaluation} / {disposition}
          </dd>
        </div>
        <div>
          <dt className="text-mr-ink-muted">已记录回应 / 其他阻塞</dt>
          <dd className="m-0 font-mono text-mr-ink">
            {request.responses?.length ?? 0} 条 ·{" "}
            {otherBlockers.length ? otherBlockers.join("；") : "无"}
          </dd>
        </div>
      </dl>
    </details>
  );
}

/* ── Request-Scoped Companion Dialogue (Real sendCompanionMessage) ─ */

function RequestCompanionDialogue({
  request,
  scopeRef,
  questRef,
  companion,
  messages,
  selectedReplyRefs,
  onToggleSelectReply,
  onChanged,
  onCollapse,
}: {
  request: HumanRequestItem;
  scopeRef: string | null;
  questRef: string | null;
  companion?: HumanCollaborationProjection["companion"];
  messages: CompanionMessage[];
  selectedReplyRefs: string[];
  onToggleSelectReply: (messageRef: string, selected: boolean) => void;
  onChanged: () => void;
  onCollapse: () => void;
}) {
  const [draft, setDraft] = usePageDraft(`hr-chat:${request.request_ref}`, "");
  const [sending, setSending] = React.useState(false);
  const [switching, setSwitching] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const transcriptRef = React.useRef<HTMLDivElement>(null);

  const canSend = Boolean(
    scopeRef && questRef && companion?.status === "ready",
  );
  const copy = REQUEST_DIALOGUE_COPY[request.kind];

  React.useEffect(() => {
    const el = transcriptRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const cleaned = draft.trim();
    if (!cleaned || sending || switching || !scopeRef || !questRef) return;
    if (cleaned === "/new") {
      setSwitching(true);
      setError(null);
      try {
        await startNewCompanionSession(scopeRef);
        setDraft("");
        onChanged();
      } catch (caught) {
        setError(reasonCode(caught));
      } finally {
        setSwitching(false);
      }
      return;
    }
    setSending(true);
    setError(null);
    setDraft("");
    try {
      await sendCompanionMessage(cleaned, scopeRef, {
        kind: "human_request",
        quest_ref: questRef,
        request_ref: request.request_ref,
        revision: request.revision,
      });
      onChanged();
    } catch (caught) {
      setDraft((curr) => curr || cleaned);
      setError(reasonCode(caught));
    } finally {
      setSending(false);
    }
  };

  return (
    <aside
      aria-label={`${HUMAN_REQUEST_KIND_META[request.kind].label}相关交流`}
      className="w-[330px] shrink-0 flex flex-col bg-white overflow-hidden"
    >
      <div className="shrink-0 flex items-center justify-between gap-2 border-b border-mr-divider px-3.5 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <MetaTrace
            variant="assistant"
            className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
          />
          <div className="min-w-0">
            <div className="text-[13px] font-semibold text-mr-ink truncate">
              助手对话
            </div>
            <div className="text-[12px] text-mr-ink-muted truncate">
              可协助核对，不会自动提交回应
            </div>
          </div>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-[12px]"
          onClick={onCollapse}
        >
          收起
        </Button>
      </div>

      <div
        ref={transcriptRef}
        aria-live="polite"
        className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3 space-y-2.5 text-[12px]"
      >
        {messages.length === 0 ? (
          <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-3 space-y-1 text-mr-ink-secondary">
            <div className="font-semibold text-mr-ink">围绕当前事项提问</div>
            <p className="m-0 leading-[1.55]">
              对背景、风险或替代方案有疑问时，可在这里与研究助手沟通；需要写入正式回应的回复可勾选“选入正式回应”。
            </p>
          </div>
        ) : (
          messages.map((msg, idx) => (
            <article
              key={msg.message_ref ?? `${msg.role}-${idx}`}
              className={cn(
                "rounded-[11px] border px-3 py-2 space-y-1.5",
                msg.role === "user"
                  ? "border-mr-accent-border bg-mr-accent-soft/40 ml-4"
                  : "border-mr-divider bg-mr-surface-subtle/60 mr-2",
              )}
            >
              <div className="text-[12px] font-semibold text-mr-ink-muted">
                {msg.role === "user" ? "你" : "研究助手"}
              </div>
              {msg.role === "assistant" ? (
                <RequestDialogueReply
                  message={msg}
                  scopeRef={scopeRef}
                  onChanged={onChanged}
                />
              ) : (
                <p className="m-0 whitespace-pre-wrap text-mr-ink leading-[1.55]">
                  {messageText(msg)}
                </p>
              )}
              {msg.role === "assistant" &&
              msg.status === "completed" &&
              msg.message_ref &&
              messageText(msg).trim() ? (
                <label className="flex items-center gap-1.5 pt-1 border-t border-mr-divider cursor-pointer text-mr-ink-secondary">
                  <input
                    type="checkbox"
                    checked={selectedReplyRefs.includes(msg.message_ref)}
                    disabled={request.status !== "open"}
                    onChange={(e) =>
                      onToggleSelectReply(
                        msg.message_ref!,
                        e.currentTarget.checked,
                      )
                    }
                    className="h-3.5 w-3.5 accent-[#5349D6]"
                  />
                  <span>
                    {selectedReplyRefs.includes(msg.message_ref)
                      ? "已选入正式回应"
                      : "选入正式回应"}
                  </span>
                </label>
              ) : null}
            </article>
          ))
        )}
      </div>

      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="shrink-0 border-t border-mr-divider p-3 space-y-2 bg-mr-surface-subtle/40"
      >
        <div className="flex items-end gap-1.5">
          <Textarea
            aria-label={copy.draftLabel}
            rows={2}
            value={draft}
            disabled={!canSend || sending || switching}
            placeholder={
              canSend ? copy.draftPlaceholder : "当前研究助手暂不可用"
            }
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing &&
                draft.trim()
              ) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
            className="flex-1 text-[12px]"
          />
          <Button
            type="submit"
            variant="primary"
            size="icon"
            aria-label="发送消息"
            disabled={!canSend || sending || switching || !draft.trim()}
          >
            {sending ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <Send className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>
        </div>
        <div className="text-[12px] text-mr-ink-muted">
          {error ? (
            <span role="alert" className="text-mr-blocker-fg">
              发送失败：{error}
            </span>
          ) : (
            "Enter 发送 · /new 开启新会话并保留工作空间"
          )}
        </div>
      </form>
    </aside>
  );
}

function RequestDialogueReply({
  message,
  scopeRef,
  onChanged,
}: {
  message: CompanionMessage;
  scopeRef: string | null;
  onChanged: () => void;
}) {
  const pending = ["queued", "processing", "running"].includes(
    message.status ?? "",
  );
  const interactionRef = message.message_ref?.endsWith(":assistant")
    ? message.message_ref.slice(0, -":assistant".length)
    : null;
  const preview = useReplyStream(
    pending && interactionRef && scopeRef
      ? `/api/v1/companion/messages/${encodeURIComponent(interactionRef)}/stream?scope_ref=${encodeURIComponent(scopeRef)}`
      : null,
    onChanged,
  );
  const text =
    pending && preview?.text ? preview.text : messageText(message);
  const replying =
    pending &&
    (!preview || ["queued", "processing", "running"].includes(preview.status));
  const failed =
    message.status === "failed" || (pending && preview?.status === "failed");

  return (
    <div className="space-y-1">
      <p className="m-0 whitespace-pre-wrap text-mr-ink leading-[1.55]">
        {text}
      </p>
      {replying ? (
        <span role="status" className="text-mr-ink-muted">
          {text ? "正在回复…" : "正在思考…"}
        </span>
      ) : null}
      {failed ? (
        <span role="alert" className="text-mr-blocker-fg">
          本次回复未完成{message.reason?.code ? `（${message.reason.code}）` : ""}
        </span>
      ) : null}
    </div>
  );
}
