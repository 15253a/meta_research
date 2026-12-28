import * as React from "react";
import {
  Ban,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  FileCode2,
  FileText,
  FolderPlus,
  List,
  MessageSquare,
  Paperclip,
  Printer,
  Send,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import {
  Badge,
  Button,
  Checkbox,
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
  MarkdownContent,
  ProgressBar,
  Textarea,
} from "@/design-system/ui";
import {
  describeHighRiskAuthorization,
  HUMAN_REQUEST_KIND_META,
  HUMAN_REQUEST_STATUS_META,
  MetaTrace,
  TechnicalDetailsFold,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type { PreviewHumanRequestRecord } from "../scenarios";
import {
  buildSelfContainedHandoffHtml,
  buildSelfContainedHandoffMarkdown,
  triggerTextFileDownload,
} from "../handoffExport";

export type HumanRequestModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  questTitle: string;
  records: readonly PreviewHumanRequestRecord[];
  activeRequestRef: string | null;
  initialShowAllList?: boolean;
  onSelectRequestRef: (requestRef: string) => void;
  onResolveRequest: (
    requestRef: string,
    decision: "satisfied" | "declined" | "deferred",
    note: string,
    extraSummary?: string,
  ) => void;
  onExportFeedback: (message: string) => void;
};

type DraftState = {
  note: string;
  selectedDeltaMinutes: number;
  attachedPaths: string[];
  pathInput: string;
  checkedAssistantIds: string[];
};

function deduplicateText(candidate?: string, against?: string): string | null {
  const cleaned = candidate?.trim();
  if (!cleaned) return null;
  if (!against) return cleaned;
  const normA = cleaned.replace(/[。！!？?.,，\s]/g, "");
  const normB = against.replace(/[。！!？?.,，\s]/g, "");
  if (normA === normB || normB.includes(normA)) return null;
  return cleaned;
}

function formatMinutesZh(mins: number): string {
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h === 0) return `${m} 分钟`;
  if (m === 0) return `${h} 小时`;
  return `${h} 小时 ${m} 分`;
}

export function HumanRequestModal({
  open,
  onOpenChange,
  questTitle,
  records,
  activeRequestRef,
  initialShowAllList = false,
  onSelectRequestRef,
  onResolveRequest,
  onExportFeedback,
}: HumanRequestModalProps) {
  const openRecords = React.useMemo(
    () => records.filter((r) => r.item.status === "open"),
    [records],
  );
  const historicalRecords = React.useMemo(
    () => records.filter((r) => r.item.status !== "open"),
    [records],
  );

  const currentRecord =
    records.find((r) => r.item.request_ref === activeRequestRef) ??
    openRecords[0] ??
    records[0] ??
    null;

  const queueSource =
    currentRecord && currentRecord.item.status === "open"
      ? openRecords
      : records;
  const currentIdx = currentRecord
    ? queueSource.findIndex(
        (r) => r.item.request_ref === currentRecord.item.request_ref,
      )
    : -1;

  const [showAllList, setShowAllList] = React.useState(initialShowAllList);
  const [assistantOpen, setAssistantOpen] = React.useState(false);
  const [secondaryReviewOpen, setSecondaryReviewOpen] = React.useState(false);
  const [draftsByRef, setDraftsByRef] = React.useState<Record<string, DraftState>>({});
  const [drawerMessagesByRef, setDrawerMessagesByRef] = React.useState<
    Record<
      string,
      Array<{
        id: string;
        role: "user" | "assistant";
        content: string;
        summaryForSubmission?: string;
      }>
    >
  >({});
  const [drawerInput, setDrawerInput] = React.useState("");

  React.useEffect(() => {
    if (open) {
      setShowAllList(initialShowAllList);
      setAssistantOpen(false);
      setSecondaryReviewOpen(false);
    }
  }, [open, initialShowAllList]);

  if (!currentRecord) return null;

  const refKey = currentRecord.item.request_ref;
  const draft: DraftState = draftsByRef[refKey] ?? {
    note: "",
    selectedDeltaMinutes: currentRecord.budgetContext?.requestedDeltaMinutes ?? 180,
    attachedPaths: [],
    pathInput: "",
    checkedAssistantIds: [],
  };

  const updateDraft = (patch: Partial<DraftState>) => {
    setDraftsByRef((prev) => ({
      ...prev,
      [refKey]: {
        ...(prev[refKey] ?? draft),
        ...patch,
      },
    }));
  };

  const drawerMessages =
    drawerMessagesByRef[refKey] ?? currentRecord.requestCompanionMessages;

  const toggleIncludeAssistantReply = (msgId: string, summaryText: string) => {
    const exists = draft.checkedAssistantIds.includes(msgId);
    const nextIds = exists
      ? draft.checkedAssistantIds.filter((id) => id !== msgId)
      : [...draft.checkedAssistantIds, msgId];
    let nextNote = draft.note;
    if (!exists && summaryText && !nextNote.includes(summaryText)) {
      nextNote = nextNote.trim() ? `${nextNote.trim()}\n${summaryText}` : summaryText;
    }
    updateDraft({ checkedAssistantIds: nextIds, note: nextNote });
  };

  const handleDrawerSend = (event: React.FormEvent) => {
    event.preventDefault();
    const cleaned = drawerInput.trim();
    if (!cleaned) return;
    const replyId = `rc_live_${Date.now()}`;
    const summaryText = `已与助手核对「${cleaned.slice(0, 24)}」，同意在当前限定范围内推进。`;
    const appended = [
      ...drawerMessages,
      { id: `rc_u_${Date.now()}`, role: "user" as const, content: cleaned },
      {
        id: replyId,
        role: "assistant" as const,
        content: [
          `针对你关心的「${cleaned}」，用大白话核对如下：`,
          "",
          `- **生效范围严格收口**：只针对当前这一条具体事项（\`${currentRecord.item.request_id}\`），绝不自动扩散到其他任务或后续轮次。`,
          "- **拒绝也有兜底方案**：如果你选择拒绝，系统会把你的说明带回去，团队立刻改走安全的本地替代路线。",
        ].join("\n"),
        summaryForSubmission: summaryText,
      },
    ];
    setDrawerMessagesByRef((prev) => ({ ...prev, [refKey]: appended }));
    setDrawerInput("");
  };

  const handleDownloadHandoff = (format: "md" | "html" | "pdf") => {
    const baseName = `meta-research-handoff-${currentRecord.item.request_id}`;
    if (format === "md") {
      const md = buildSelfContainedHandoffMarkdown(
        currentRecord,
        questTitle,
        draft.note,
      );
      triggerTextFileDownload(`${baseName}.md`, md, "text/markdown;charset=utf-8");
      onExportFeedback(
        `已下载自包含 Markdown 交接单（${baseName}.md），可直接发给同事或外部 AI 无缝接手。`,
      );
      return;
    }
    const html = buildSelfContainedHandoffHtml(
      currentRecord,
      questTitle,
      draft.note,
    );
    if (format === "html") {
      triggerTextFileDownload(`${baseName}.html`, html, "text/html;charset=utf-8");
      onExportFeedback(
        `已下载独立网页交接单（${baseName}.html），双击打开或转发即可一页看懂现场。`,
      );
      return;
    }
    // PDF print preview: open printable standalone handoff HTML or fallback to download
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const popup = window.open(url, "_blank", "noopener,noreferrer");
    if (popup) {
      onExportFeedback("已打开独立打印版交接单，可在新标签页选择「另存为 PDF」。");
    } else {
      triggerTextFileDownload(`${baseName}-print.html`, html, "text/html;charset=utf-8");
      onExportFeedback("浏览器拦截了弹窗，已改为下载打印版 HTML 交接单，打开后打印即可存为 PDF。");
    }
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  };

  const kindMeta = HUMAN_REQUEST_KIND_META[currentRecord.item.kind];
  const statusMeta = HUMAN_REQUEST_STATUS_META[currentRecord.item.status];
  const affectsWholeQuest = Boolean(
    currentRecord.item.direct_waiters?.some((w) => w.wait_scope === "quest"),
  );
  const isOpenRequest = currentRecord.item.status === "open";

  const highRiskDesc =
    currentRecord.item.kind === "capability_authorization" &&
    currentRecord.authorization
      ? describeHighRiskAuthorization(
          currentRecord.authorization,
          currentRecord.item,
        )
      : null;

  const requestedDeliveryText = deduplicateText(
    currentRecord.helpContext.requested_delivery,
    currentRecord.item.obligation,
  );
  const impactText = deduplicateText(
    currentRecord.helpContext.impact,
    currentRecord.helpContext.problem,
  );

  const navigateQueue = (delta: number) => {
    if (queueSource.length <= 1 || currentIdx < 0) return;
    const nextIdx = (currentIdx + delta + queueSource.length) % queueSource.length;
    onSelectRequestRef(queueSource[nextIdx].item.request_ref);
    setShowAllList(false);
  };

  const addAttachedPath = () => {
    const cleaned = draft.pathInput.trim();
    if (!cleaned) return;
    updateDraft({
      attachedPaths: [...draft.attachedPaths, cleaned],
      pathInput: "",
    });
  };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          hideClose
          data-testid="human-request-modal"
          className={cn(
            "p-0 overflow-hidden flex flex-col max-h-[min(90vh,860px)] transition-[max-width] duration-200",
            assistantOpen
              ? "max-w-[min(1160px,calc(100vw-2rem))]"
              : "max-w-[min(860px,calc(100vw-2rem))]",
          )}
        >
          {/* Top Modal Header Bar */}
          <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3 space-y-2">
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
                  {affectsWholeQuest ? "影响整个研究" : "仅影响本项"}
                </span>
                {draft.note.trim().length > 0 && isOpenRequest ? (
                  <span className="rounded-full bg-mr-accent-soft px-2 py-0.5 text-[12px] text-mr-accent-fg-soft">
                    草稿已保留
                  </span>
                ) : null}
              </div>

              <div className="flex flex-wrap items-center gap-1">
                {queueSource.length > 1 ? (
                  <div className="inline-flex items-center rounded-[9px] border border-mr-border bg-mr-surface p-0.5 text-[12px] mr-tabular">
                    <button
                      type="button"
                      onClick={() => navigateQueue(-1)}
                      aria-label="上一条事项"
                      className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                    <span className="px-1 font-mono font-medium text-mr-ink">
                      {currentIdx + 1}/{queueSource.length}
                    </span>
                    <button
                      type="button"
                      onClick={() => navigateQueue(1)}
                      aria-label="下一条事项"
                      className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-mr-ink-secondary hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer"
                    >
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                ) : null}

                <Button
                  variant={showAllList ? "secondary" : "outline"}
                  size="sm"
                  onClick={() => setShowAllList((prev) => !prev)}
                  className="h-7 px-2"
                >
                  <List className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>全部 ({records.length})</span>
                </Button>

                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="outline"
                      size="sm"
                      data-testid="modal-export-handoff-btn"
                      title="下载自包含交接单，发给同事或其他 AI 即可零背景无缝理解现场"
                      className="h-7 px-2"
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>导出交接单</span>
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-[290px]">
                    <DropdownMenuLabel className="leading-[1.45] text-mr-ink-secondary font-normal">
                      <span className="font-semibold text-mr-ink block mb-0.5">
                        自包含现场交接单（零黑话）
                      </span>
                      下载后发给同事或其他 AI，无需前情即可无缝理解当前进展、卡点与决策后果
                    </DropdownMenuLabel>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      data-testid="export-handoff-md"
                      onSelect={() => handleDownloadHandoff("md")}
                    >
                      <FileText className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                      <span>下载 Markdown 交接单（.md）</span>
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      data-testid="export-handoff-html"
                      onSelect={() => handleDownloadHandoff("html")}
                    >
                      <FileCode2 className="h-4 w-4 text-mr-stage-plan shrink-0" aria-hidden="true" />
                      <span>下载独立网页交接单（.html）</span>
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onSelect={() => handleDownloadHandoff("pdf")}
                    >
                      <Printer className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
                      <span>打开打印版 / 另存为 PDF</span>
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>

                <Button
                  variant={assistantOpen ? "brand" : "outline"}
                  size="sm"
                  data-testid="modal-ask-assistant-btn"
                  onClick={() => setAssistantOpen((prev) => !prev)}
                  className="h-7 px-2"
                >
                  <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>问助手</span>
                </Button>

                <button
                  type="button"
                  onClick={() => onOpenChange(false)}
                  aria-label="关闭审阅弹窗（保留草稿）"
                  title="关闭弹窗（草稿将自动保留）"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[9px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="space-y-0.5">
              <DialogTitle className="text-[17px] leading-[1.4]">
                {currentRecord.item.obligation}
              </DialogTitle>
              <DialogDescription className="text-[12px]">
                以下用大白话讲清当前这一步做到哪了、试过什么以及为什么停下；也可点右上角「导出交接单」直接发给同事或其他 AI 协助判断。
              </DialogDescription>
            </div>
          </div>

          {/* Modal Split Body: Main Review Content + Optional Slide-out Companion Drawer */}
          <div className="flex flex-1 min-h-0 overflow-hidden divide-x divide-mr-divider">
            <div className="mr-pane-scroll flex-1 min-w-0 overflow-y-auto p-5 space-y-4">
              {showAllList ? (
                <div className="space-y-3" data-testid="human-request-all-list">
                  <div className="space-y-1.5">
                    <div className="text-[12px] font-semibold text-mr-ink-secondary">
                      待你回应（{openRecords.length}）
                    </div>
                    {openRecords.length === 0 ? (
                      <p className="m-0 rounded-[12px] bg-mr-surface-subtle p-3 text-[13px] text-mr-ink-muted">
                        当前没有待你回应的事项。
                      </p>
                    ) : (
                      openRecords.map((rec) => {
                        const kMeta = HUMAN_REQUEST_KIND_META[rec.item.kind];
                        const isSelected = rec.item.request_ref === refKey;
                        return (
                          <button
                            key={rec.item.request_ref}
                            type="button"
                            onClick={() => {
                              onSelectRequestRef(rec.item.request_ref);
                              setShowAllList(false);
                            }}
                            className={cn(
                              "w-full rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                              isSelected
                                ? "border-mr-accent-border bg-mr-accent-soft/55"
                                : "border-mr-border bg-mr-surface hover:bg-mr-surface-subtle",
                            )}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <Badge tone={kMeta.tone}>{kMeta.label}</Badge>
                              <Badge tone="caution">待你回应</Badge>
                            </div>
                            <div className="text-[13px] font-semibold text-mr-ink">
                              {rec.item.obligation}
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>

                  {historicalRecords.length > 0 ? (
                    <div className="space-y-1.5 pt-2 border-t border-mr-divider">
                      <div className="text-[12px] font-semibold text-mr-ink-secondary">
                        历史已处理回溯（{historicalRecords.length}）
                      </div>
                      {historicalRecords.map((rec) => {
                        const kMeta = HUMAN_REQUEST_KIND_META[rec.item.kind];
                        const sMeta = HUMAN_REQUEST_STATUS_META[rec.item.status];
                        return (
                          <button
                            key={rec.item.request_ref}
                            type="button"
                            onClick={() => {
                              onSelectRequestRef(rec.item.request_ref);
                              setShowAllList(false);
                            }}
                            className="w-full rounded-[12px] border border-mr-divider bg-mr-surface-subtle/70 p-3 text-left hover:bg-mr-surface-subtle transition-colors cursor-pointer space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <Badge tone={kMeta.tone}>{kMeta.label}</Badge>
                              <Badge tone={sMeta.tone}>{sMeta.label}</Badge>
                            </div>
                            <div className="text-[13px] font-medium text-mr-ink">
                              {rec.item.obligation}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ) : (
                <>
                  {/* PRIMARY HERO READING BLOCK: Concrete current situation & what's being done right now */}
                  <div data-testid="request-context-card" className="space-y-3.5">
                    <section
                      aria-label="当前具体情境与正在做什么"
                      className="rounded-[15px] border border-mr-accent-border/80 border-l-[4px] border-l-mr-accent bg-[#FAFBFD] p-4 space-y-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="m-0 inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink">
                          <Sparkles className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                          <span>1. 当前具体情境与正在做什么</span>
                        </h3>
                        <span className="text-[12px] text-mr-accent-fg-soft font-medium">
                          聚焦当前这一步 · 一页看懂前因后果
                        </span>
                      </div>

                      <p className="m-0 text-[14px] leading-[1.7] text-mr-ink">
                        {currentRecord.helpContext.background}
                      </p>

                      {currentRecord.helpContext.attempted_work &&
                      currentRecord.helpContext.attempted_work.length > 0 ? (
                        <div className="space-y-1.5 pt-1">
                          <div className="text-[12px] font-semibold text-mr-ink-secondary">
                            在找你之前，我们已经自己试过的办法与结果：
                          </div>
                          <ul className="m-0 space-y-1.5 pl-0 list-none">
                            {currentRecord.helpContext.attempted_work.map((row, idx) => (
                              <li
                                key={idx}
                                className="rounded-[10px] border border-mr-divider bg-mr-surface px-3.5 py-2 text-[13px] leading-[1.55]"
                              >
                                <span className="font-semibold text-mr-ink">
                                  {row.action}
                                </span>
                                <span className="mx-1.5 text-mr-accent-fg-soft font-semibold">
                                  →
                                </span>
                                <span className="text-mr-ink-secondary">{row.outcome}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </section>

                    {/* Section 2 + Section 3 clean structured blocks */}
                    <section className="rounded-[14px] border border-mr-border bg-mr-surface divide-y divide-mr-divider overflow-hidden">
                      {/* Section 2: 卡在什么问题 */}
                      <div className="p-4 space-y-2">
                        <div className="text-[13px] font-semibold text-mr-ink">
                          2. 卡在什么问题（为什么系统无法自行解决）
                        </div>
                        <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
                          {currentRecord.helpContext.problem}
                        </p>
                        {highRiskDesc ? (
                          <div className="rounded-[11px] border border-mr-caution-border/80 bg-mr-caution-bg/55 px-3.5 py-2.5 space-y-1">
                            <div className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-caution-fg">
                              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>本次单次放行的精确边界（{highRiskDesc.tagLabel}）</span>
                            </div>
                            <ul className="m-0 pl-4 list-disc space-y-0.5 text-[12px] leading-[1.55] text-mr-ink">
                              {highRiskDesc.scopePoints.map((pt, i) => (
                                <li key={i}>{pt}</li>
                              ))}
                            </ul>
                          </div>
                        ) : null}
                      </div>

                      {/* Section 3: 需要你做什么 & 拍板后的走向 */}
                      <div className="p-4 space-y-2">
                        <div className="text-[13px] font-semibold text-mr-ink">
                          3. 需要你做什么 &amp; 拍板后分别会怎样
                        </div>
                        {requestedDeliveryText ? (
                          <p className="m-0 text-[13px] leading-[1.65] text-mr-ink">
                            {requestedDeliveryText}
                          </p>
                        ) : null}
                        {impactText ? (
                          <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
                            <strong className="font-medium text-mr-ink">拍板走向：</strong>
                            {impactText}
                          </p>
                        ) : null}
                        {currentRecord.item.acceptance_conditions &&
                        currentRecord.item.acceptance_conditions.length > 0 ? (
                          <ul className="m-0 pl-4 list-disc space-y-0.5 text-[12px] leading-[1.55] text-mr-ink-secondary">
                            {currentRecord.item.acceptance_conditions.map((cond, idx) => (
                              <li key={idx}>{cond}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    </section>
                  </div>

                  {/* Historical Read-only View vs Open Action Area */}
                  {!isOpenRequest ? (
                    <section
                      aria-label="历史处理记录回溯"
                      className="rounded-[14px] border border-mr-committed-border bg-mr-committed-bg/55 p-4 space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
                        <span className="inline-flex items-center gap-1.5 font-semibold text-mr-committed-fg">
                          <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                          <span>
                            {currentRecord.historicalReply?.decisionLabel ??
                              statusMeta.label}
                          </span>
                        </span>
                        {currentRecord.historicalReply?.decidedAt ? (
                          <span className="font-mono text-mr-ink-muted mr-tabular">
                            处理于 {currentRecord.historicalReply.decidedAt}
                          </span>
                        ) : null}
                      </div>
                      {currentRecord.historicalReply?.humanNote ? (
                        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink">
                          <strong className="font-medium">你的当时答复：</strong>
                          {currentRecord.historicalReply.humanNote}
                        </p>
                      ) : null}
                      {currentRecord.historicalReply?.evaluationSummary ? (
                        <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
                          <strong className="font-medium text-mr-ink">系统落地结果：</strong>
                          {currentRecord.historicalReply.evaluationSummary}
                        </p>
                      ) : null}
                    </section>
                  ) : highRiskDesc ? (
                    <section
                      aria-label="高风险单次授权操作区"
                      className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-3.5"
                    >
                      <div className="grid grid-cols-1 divide-y divide-mr-divider border border-mr-divider rounded-[12px] sm:grid-cols-2 sm:divide-x sm:divide-y-0 overflow-hidden">
                        <div className="p-3 text-[13px] leading-[1.55] bg-mr-committed-bg/25">
                          <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-mr-committed-fg">
                            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>同意后会怎样</span>
                          </div>
                          <p className="m-0 text-mr-ink-secondary">
                            {highRiskDesc.ifApproved}
                          </p>
                        </div>
                        <div className="p-3 text-[13px] leading-[1.55] bg-mr-surface-subtle/60">
                          <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-secondary">
                            <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>拒绝后会怎样</span>
                          </div>
                          <p className="m-0 text-mr-ink-secondary">
                            {highRiskDesc.ifDeclined}
                          </p>
                        </div>
                      </div>

                      <label className="block space-y-1.5">
                        <span className="text-[12px] font-medium text-mr-ink-secondary">
                          给研究团队的备注或边界提醒（可选）
                        </span>
                        <Textarea
                          rows={2}
                          value={draft.note}
                          onChange={(e) => updateDraft({ note: e.target.value })}
                          placeholder="例如：仅允许只读下载公开轮子，如遇下载失败直接切回本地离线脚本。"
                        />
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="caution"
                          data-testid="modal-high-risk-accept-btn"
                          onClick={() => setSecondaryReviewOpen(true)}
                        >
                          接受（进入二次审阅）
                        </Button>
                        <Button
                          variant="outline"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "declined",
                              draft.note.trim() || "暂不放行外网下载，请直接改用本地离线口径核对。",
                            )
                          }
                        >
                          拒绝
                        </Button>
                        <Button
                          variant="ghost"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "deferred",
                              draft.note.trim() || "稍后处理。",
                            )
                          }
                        >
                          稍后处理
                        </Button>
                      </div>
                    </section>
                  ) : currentRecord.item.kind === "research_time_extension" &&
                    currentRecord.budgetContext ? (
                    <section
                      aria-label="研究时长软预算调整操作区"
                      className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-3.5"
                    >
                      <div className="rounded-[12px] bg-mr-surface-subtle p-3 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] mr-tabular">
                          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                            <Clock className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
                            <span>当前参考投入进度（软预算，绝不强杀任务）</span>
                          </span>
                          <span className="font-mono font-medium text-mr-ink-secondary">
                            已投入 {formatMinutesZh(currentRecord.budgetContext.elapsedMinutes)} / 初始{" "}
                            {formatMinutesZh(currentRecord.budgetContext.initialBudgetMinutes)}
                          </span>
                        </div>
                        <ProgressBar
                          label="当前参考研究时长消耗"
                          value={Math.min(
                            100,
                            (currentRecord.budgetContext.elapsedMinutes /
                              Math.max(1, currentRecord.budgetContext.initialBudgetMinutes)) *
                              100,
                          )}
                          tone="accent"
                          size="sm"
                        />
                        <p className="m-0 text-[12px] text-mr-ink-secondary">
                          计划补齐的具体工作：{currentRecord.budgetContext.remainingWorkSummary}
                        </p>
                      </div>

                      <div className="space-y-1.5">
                        <div className="text-[12px] font-medium text-mr-ink-secondary">
                          选择增加参考时长
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {[120, 180, 360].map((mins) => (
                            <button
                              key={mins}
                              type="button"
                              onClick={() => updateDraft({ selectedDeltaMinutes: mins })}
                              className={cn(
                                "rounded-[9px] border px-3 py-1.5 text-[12px] font-medium cursor-pointer transition-colors mr-tabular",
                                draft.selectedDeltaMinutes === mins
                                  ? "border-mr-accent-border bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                                  : "border-mr-border bg-mr-surface text-mr-ink-secondary hover:bg-mr-surface-subtle",
                              )}
                            >
                              + {formatMinutesZh(mins)}
                            </button>
                          ))}
                        </div>
                      </div>

                      <label className="block space-y-1.5">
                        <span className="text-[12px] font-medium text-mr-ink-secondary">
                          补充说明（可选）
                        </span>
                        <Textarea
                          rows={2}
                          value={draft.note}
                          onChange={(e) => updateDraft({ note: e.target.value })}
                          placeholder="例如：同意多批 3 小时，请把剩余 3 折跑完并核对浅睡 N1 稳定性。"
                        />
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="primary"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "satisfied",
                              draft.note.trim() ||
                                `同意参考时长增加 ${formatMinutesZh(draft.selectedDeltaMinutes)}。`,
                              `已批准参考时长 +${formatMinutesZh(draft.selectedDeltaMinutes)}`,
                            )
                          }
                        >
                          同意增加 {formatMinutesZh(draft.selectedDeltaMinutes)}
                        </Button>
                        <Button
                          variant="outline"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "declined",
                              draft.note.trim() || "暂不延长时间，请基于现有达标证据准备进入研究判断。",
                            )
                          }
                        >
                          暂不延长，按现状收口
                        </Button>
                        <Button
                          variant="ghost"
                          onClick={() =>
                            onResolveRequest(refKey, "deferred", draft.note.trim())
                          }
                        >
                          稍后处理
                        </Button>
                      </div>
                    </section>
                  ) : (
                    <section
                      aria-label="材料提供与回应操作区"
                      className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-3"
                    >
                      <div className="space-y-1.5">
                        <span className="text-[12px] font-medium text-mr-ink-secondary">
                          提供本地只读路径（系统不复制大文件、不改动原目录）
                        </span>
                        <div className="flex items-center gap-2">
                          <Input
                            value={draft.pathInput}
                            onChange={(e) => updateDraft({ pathInput: e.target.value })}
                            placeholder="/data/clinical/shhs_anon_subset"
                            className="font-mono text-[12px]"
                          />
                          <Button variant="secondary" size="sm" onClick={addAttachedPath}>
                            <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>添加路径</span>
                          </Button>
                        </div>
                        {draft.attachedPaths.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {draft.attachedPaths.map((p, idx) => (
                              <span
                                key={`${p}:${idx}`}
                                className="inline-flex items-center gap-1.5 rounded-full border border-mr-border bg-mr-surface-subtle px-2.5 py-0.5 font-mono text-[12px] text-mr-ink"
                              >
                                <Paperclip className="h-3 w-3 text-mr-ink-muted" aria-hidden="true" />
                                <span>{p}</span>
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </div>

                      <label className="block space-y-1.5">
                        <span className="text-[12px] font-medium text-mr-ink-secondary">
                          回应说明
                        </span>
                        <Textarea
                          rows={2}
                          value={draft.note}
                          onChange={(e) => updateDraft({ note: e.target.value })}
                          placeholder="说明提供的只读路径范围，或告知暂不引入第二家医院数据。"
                        />
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="primary"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "satisfied",
                              draft.note.trim() ||
                                (draft.attachedPaths.length > 0
                                  ? `已提供本地只读路径：${draft.attachedPaths.join(", ")}`
                                  : "已补充材料说明并允许继续。"),
                            )
                          }
                        >
                          提交并恢复推进
                        </Button>
                        <Button
                          variant="outline"
                          onClick={() =>
                            onResolveRequest(
                              refKey,
                              "declined",
                              draft.note.trim() || "暂不引入外部医院数据，请在报告中如实注明设备边界。",
                            )
                          }
                        >
                          暂不提供
                        </Button>
                        <Button
                          variant="ghost"
                          onClick={() =>
                            onResolveRequest(refKey, "deferred", draft.note.trim())
                          }
                        >
                          稍后处理
                        </Button>
                      </div>
                    </section>
                  )}

                  <div className="pt-1">
                    <TechnicalDetailsFold
                      label={
                        currentRecord.authorization
                          ? "技术详情（原始授权记录）"
                          : "技术详情"
                      }
                      fields={[
                        { label: "请求标识", value: currentRecord.item.request_ref },
                        { label: "业务编号", value: currentRecord.item.request_id },
                        { label: "请求类型", value: currentRecord.item.kind },
                        { label: "修订版本", value: currentRecord.item.revision },
                        { label: "发起主体", value: currentRecord.item.issuer },
                      ]}
                      payload={currentRecord.authorization}
                    />
                  </div>
                </>
              )}
            </div>

            {/* Slide-out Single-Request Companion Discussion Drawer (Collapsed by default!) */}
            {assistantOpen ? (
              <aside
                aria-label="单请求问助手讨论抽屉"
                data-testid="modal-assistant-drawer"
                className="mr-lumen-companion-surface flex w-[340px] shrink-0 flex-col min-h-0 overflow-hidden"
              >
                <div className="shrink-0 flex items-center justify-between gap-2 border-b border-[#E5E6F4] bg-white/65 px-3.5 py-2.5">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="mr-lumen-orb inline-flex h-7 w-7 items-center justify-center rounded-full shrink-0">
                      <MetaTrace variant="assistant" className="h-4 w-4" />
                    </span>
                    <div className="min-w-0">
                      <div className="text-[13px] font-semibold text-mr-ink truncate">
                        就当前事项问助手
                      </div>
                      <div className="text-[12px] text-mr-ink-muted truncate">
                        勾选答复可直接带入提交备注
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setAssistantOpen(false)}
                    aria-label="收起问助手抽屉"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-muted hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>

                <div className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto p-3.5 space-y-3">
                  {drawerMessages.length === 0 ? (
                    <p className="m-0 text-[12px] text-mr-ink-muted">
                      可就这条事项的风险边界、替代方案或影响范围直接提问。
                    </p>
                  ) : (
                    drawerMessages.map((msg) => (
                      <div key={msg.id} className="space-y-1.5">
                        {msg.role === "user" ? (
                          <div className="ml-4 rounded-[12px] bg-[#4B44C4] px-3 py-2 text-[12px] leading-[1.55] text-white">
                            {msg.content}
                          </div>
                        ) : (
                          <div className="rounded-[12px] border border-[#E5E6F4] bg-white/90 p-3 space-y-2">
                            <MarkdownContent content={msg.content} />
                            {msg.summaryForSubmission && isOpenRequest ? (
                              <label className="flex items-start gap-2 border-t border-mr-divider pt-2 text-[12px] text-mr-accent-fg-soft cursor-pointer">
                                <Checkbox
                                  checked={draft.checkedAssistantIds.includes(msg.id)}
                                  onCheckedChange={() =>
                                    toggleIncludeAssistantReply(
                                      msg.id,
                                      msg.summaryForSubmission!,
                                    )
                                  }
                                />
                                <span>勾选带入本次提交备注</span>
                              </label>
                            ) : null}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>

                <form
                  onSubmit={handleDrawerSend}
                  className="shrink-0 border-t border-[#E5E6F4] bg-white/90 p-2.5 flex items-end gap-1.5"
                >
                  <Textarea
                    rows={1}
                    value={drawerInput}
                    onChange={(e) => setDrawerInput(e.target.value)}
                    placeholder="询问风险或更窄的放行范围…"
                    className="min-h-[34px] max-h-[72px] py-1.5 text-[12px]"
                  />
                  <Button
                    type="submit"
                    variant="brand"
                    size="sm"
                    disabled={!drawerInput.trim()}
                    aria-label="发送给单请求助手"
                    className="h-8 px-2.5 shrink-0"
                  >
                    <Send className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </form>
              </aside>
            ) : null}
          </div>
        </DialogContent>
      </Dialog>

      {/* Mandatory Secondary Confirmation Dialog (HumanResponseReview) for High-Risk Authorization */}
      {highRiskDesc ? (
        <Dialog open={secondaryReviewOpen} onOpenChange={setSecondaryReviewOpen}>
          <DialogContent
            data-testid="human-response-review-dialog"
            className="max-w-[min(560px,calc(100vw-2rem))]"
          >
            <DialogHeader>
              <div className="flex items-center gap-2 mb-1">
                <Badge tone="caution">{highRiskDesc.tagLabel}</Badge>
                <span className="text-[12px] font-medium text-mr-ink-muted">
                  二次审阅确认
                </span>
              </div>
              <DialogTitle>确认签发：{highRiskDesc.capabilityLabel}</DialogTitle>
              <DialogDescription>
                请最后核对本次单次放行边界与你的附加备注；只有点击「确认签发授权」后才会正式放行。
              </DialogDescription>
            </DialogHeader>

            <div className="mt-4 space-y-3">
              <div className="rounded-[12px] bg-mr-surface-subtle p-3.5 space-y-1.5">
                <div className="text-[12px] font-semibold text-mr-ink-secondary">
                  本次精确生效范围
                </div>
                <ul className="m-0 pl-4 list-disc space-y-1 text-[13px] leading-[1.55] text-mr-ink">
                  {highRiskDesc.scopePoints.map((pt, idx) => (
                    <li key={idx}>{pt}</li>
                  ))}
                </ul>
              </div>

              <div className="rounded-[12px] border-l-[3px] border-l-[#9A4E07] bg-mr-caution-bg p-3 text-[13px] leading-[1.55] text-mr-ink">
                <strong className="text-mr-caution-fg">同意后生效：</strong>
                {highRiskDesc.ifApproved}
              </div>

              {draft.note.trim() ? (
                <div className="rounded-[10px] border border-mr-divider bg-mr-surface px-3 py-2 text-[12px] text-mr-ink-secondary">
                  <strong className="text-mr-ink">附带备注：</strong>
                  {draft.note.trim()}
                </div>
              ) : null}

              <TechnicalDetailsFold
                label="技术详情（原始授权 JSON）"
                fields={[
                  { label: "请求标识", value: currentRecord.item.request_ref },
                  { label: "修订版本", value: currentRecord.item.revision },
                ]}
                payload={currentRecord.authorization}
              />
            </div>

            <DialogFooter>
              <Button
                variant="outline"
                onClick={() => setSecondaryReviewOpen(false)}
              >
                返回修改
              </Button>
              <Button
                variant="caution"
                data-testid="confirm-high-risk-issue-btn"
                onClick={() => {
                  setSecondaryReviewOpen(false);
                  onResolveRequest(
                    refKey,
                    "satisfied",
                    draft.note.trim() || "经二次审阅，同意本次单次联网核验授权。",
                    "已签发单次高风险执行授权",
                  );
                }}
              >
                确认签发授权
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </>
  );
}
