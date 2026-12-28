import * as React from "react";
import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  Download,
  FilePenLine,
  FileText,
  PanelRightClose,
  Paperclip,
  Plus,
  Send,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import type { CompanionMessage, GuidanceStrength } from "@/api";
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  MarkdownContent,
  Textarea,
} from "@/design-system/ui";
import {
  GUIDANCE_STRENGTH_META,
  MetaTrace,
  SteeringComposer,
  type AttachedMaterialPill,
  type SteeringScopeKind,
  type SteeringSubmission,
  type SteeringTargetOption,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type { CompanionFileEntry } from "../scenarios";
import type { PreviewCompanionSessionRecord } from "../writingFixtures";

type CompanionProposalDraft = {
  id: string;
  understanding: string;
  originalText: string;
  scope: SteeringScopeKind;
  targetRef?: string;
  strength: GuidanceStrength;
  materials: AttachedMaterialPill[];
  confirmed: boolean;
};

export type CompanionPaneProps = {
  questionTitle: string;
  cycleLabel?: string | null;
  targets?: readonly SteeringTargetOption[];
  initialMessages: readonly CompanionMessage[];
  initialSessions?: readonly PreviewCompanionSessionRecord[];
  files: readonly CompanionFileEntry[];
  openSteeringNonce?: number;
  injectedReference?: { id: string; citation: string; title: string } | null;
  onSendGuidance: (submission: SteeringSubmission) => void;
  onDownloadFile: (fileName: string) => void;
  onOpenWritingStudio?: () => void;
  onHidePane: () => void;
};

function formatFileSize(bytes: number): string | undefined {
  if (!Number.isFinite(bytes) || bytes <= 0) return undefined;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function buildDefaultSessions(
  initialMessages: readonly CompanionMessage[],
  initialSessions?: readonly PreviewCompanionSessionRecord[],
): PreviewCompanionSessionRecord[] {
  if (initialSessions && initialSessions.length > 0) {
    return initialSessions.map((s) => ({ ...s, messages: [...s.messages] }));
  }
  return [
    {
      sessionId: "csess_default_2",
      generation: 2,
      title: "当前研究会话",
      updatedAtLabel: "刚刚",
      status: "idle",
      messages: [...initialMessages],
    },
  ];
}

export function CompanionPane({
  questionTitle,
  cycleLabel = null,
  targets = [],
  initialMessages,
  initialSessions,
  files,
  openSteeringNonce = 0,
  injectedReference = null,
  onSendGuidance,
  onDownloadFile,
  onOpenWritingStudio,
  onHidePane,
}: CompanionPaneProps) {
  const [sessions, setSessions] = React.useState<PreviewCompanionSessionRecord[]>(() =>
    buildDefaultSessions(initialMessages, initialSessions),
  );
  const [activeSessionId, setActiveSessionId] = React.useState<string>(
    () => buildDefaultSessions(initialMessages, initialSessions)[0]?.sessionId ?? "csess_default_2",
  );
  const [proposalsBySession, setProposalsBySession] = React.useState<
    Record<string, CompanionProposalDraft[]>
  >({});
  const [filesOpen, setFilesOpen] = React.useState(false);
  const [steeringOpen, setSteeringOpen] = React.useState(false);
  const [chatDraft, setChatDraft] = React.useState("");
  const [chatFiles, setChatFiles] = React.useState<AttachedMaterialPill[]>([]);
  const [chatDragging, setChatDragging] = React.useState(false);
  const [replyingSessionId, setReplyingSessionId] = React.useState<string | null>(null);

  const scrollRef = React.useRef<HTMLDivElement | null>(null);
  const chatFileInputRef = React.useRef<HTMLInputElement | null>(null);
  const chatDragDepthRef = React.useRef(0);

  const activeSession = React.useMemo(
    () => sessions.find((s) => s.sessionId === activeSessionId) ?? sessions[0],
    [sessions, activeSessionId],
  );
  const messages = activeSession?.messages ?? [];
  const proposals = proposalsBySession[activeSession?.sessionId ?? ""] ?? [];
  const replying = replyingSessionId === activeSession?.sessionId;
  const prevStreamCountRef = React.useRef<number>(messages.length);

  React.useEffect(() => {
    const nextSessions = buildDefaultSessions(initialMessages, initialSessions);
    setSessions(nextSessions);
    setActiveSessionId(nextSessions[0]?.sessionId ?? "csess_default_2");
    setProposalsBySession({});
    setChatFiles([]);
    setReplyingSessionId(null);
    prevStreamCountRef.current = nextSessions[0]?.messages.length ?? 0;
    if (scrollRef.current) {
      scrollRef.current.scrollTop = 0;
    }
  }, [initialMessages, initialSessions]);

  React.useEffect(() => {
    const el = scrollRef.current;
    const totalCount = messages.length + proposals.length;
    if (el && totalCount > prevStreamCountRef.current) {
      el.scrollTop = el.scrollHeight;
    }
    prevStreamCountRef.current = totalCount;
  }, [activeSession?.sessionId, messages.length, proposals.length]);

  const handleCreateCompanionSession = () => {
    const nextGen =
      sessions.reduce((max, s) => Math.max(max, s.generation), 0) + 1;
    const newId = `csess_new_${Date.now().toString(36)}`;
    const welcome: CompanionMessage = {
      message_ref: `csess_welcome_${Date.now()}`,
      role: "assistant",
      status: "completed",
      content: `已开启全新的独立研究助手会话（**会话 ${nextGen}**）。同一项目持久化文件夹与所有已有成稿保持共享，随时可在顶部下拉切换回旧会话。`,
    };
    const nextRecord: PreviewCompanionSessionRecord = {
      sessionId: newId,
      generation: nextGen,
      title: `新研究对话 ${nextGen}`,
      updatedAtLabel: "刚刚",
      status: "idle",
      messages: [welcome],
    };
    setSessions((prev) => [nextRecord, ...prev]);
    setActiveSessionId(newId);
    setSteeringOpen(false);
  };

  React.useEffect(() => {
    if (openSteeringNonce > 0) {
      setSteeringOpen(true);
    }
  }, [openSteeringNonce]);

  React.useEffect(() => {
    if (!injectedReference) return;
    setSteeringOpen(false);
    const prefix = `请结合资料「${injectedReference.title}」（${injectedReference.citation}）：`;
    setChatDraft((prev) =>
      prev.trim() ? `${prefix}\n${prev}` : prefix,
    );
  }, [injectedReference]);

  const appendChatFiles = React.useCallback((fileList: File[]) => {
    if (fileList.length === 0) return;
    setChatFiles((prev) => [
      ...prev,
      ...fileList.map((file, idx) => ({
        id: `chat-upload:${Date.now()}:${idx}:${file.name}`,
        label: file.name,
        kind: "upload" as const,
        sizeLabel: formatFileSize(file.size),
      })),
    ]);
  }, []);

  const handleChatFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    appendChatFiles(Array.from(event.target.files ?? []));
    event.target.value = "";
  };

  const handleChatDragEnter = (event: React.DragEvent) => {
    if (replying) return;
    event.preventDefault();
    event.stopPropagation();
    chatDragDepthRef.current += 1;
    setChatDragging(true);
  };

  const handleChatDragOver = (event: React.DragEvent) => {
    if (replying) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "copy";
  };

  const handleChatDragLeave = (event: React.DragEvent) => {
    event.preventDefault();
    event.stopPropagation();
    chatDragDepthRef.current = Math.max(0, chatDragDepthRef.current - 1);
    if (chatDragDepthRef.current === 0) {
      setChatDragging(false);
    }
  };

  const handleChatDrop = (event: React.DragEvent) => {
    event.preventDefault();
    event.stopPropagation();
    chatDragDepthRef.current = 0;
    setChatDragging(false);
    if (replying) return;
    const droppedFiles = Array.from(event.dataTransfer.files ?? []);
    if (droppedFiles.length > 0) {
      appendChatFiles(droppedFiles);
    }
  };

  const inferScopeForProposal = (
    cleaned: string,
    hasFiles: boolean,
  ): { scope: SteeringScopeKind; targetRef?: string } => {
    const lower = cleaned.toLowerCase();
    const matchedTarget = lower
      ? targets.find((item) => {
          const refKey = (item.ref ?? "").toLowerCase();
          const prefix = (item.label ?? "").slice(0, 2).toLowerCase();
          return (
            (refKey.length > 0 && lower.includes(refKey)) ||
            (prefix.length > 0 && lower.includes(prefix))
          );
        })
      : undefined;
    if (matchedTarget) {
      return { scope: "target", targetRef: matchedTarget.ref };
    }
    if (
      targets.length > 0 &&
      (cleaned.includes("校准") || cleaned.includes("训练") || cleaned.includes("折"))
    ) {
      const running = targets.find((t) => t.statusLabel === "运行中") ?? targets[0];
      return { scope: "target", targetRef: running.ref };
    }
    if (cycleLabel && (cleaned.includes("本轮") || cleaned.includes("这轮") || hasFiles)) {
      return { scope: "cycle" };
    }
    if (questionTitle && cleaned.includes("子课题")) {
      return { scope: "question" };
    }
    return { scope: "quest" };
  };

  const describeScopeLabel = (
    scope: SteeringScopeKind,
    targetRef?: string,
  ): string => {
    if (scope === "target") {
      const target = targets.find((t) => t.ref === targetRef) ?? targets[0];
      return target ? `指定任务 · ${target.label}` : "指定任务";
    }
    if (scope === "cycle" && cycleLabel) {
      return `当前轮次 · ${cycleLabel}`;
    }
    if (scope === "question" && questionTitle) {
      return `当前子课题 · ${questionTitle}`;
    }
    return "整个研究项目";
  };

  const handleSendChat = (event: React.FormEvent) => {
    event.preventDefault();
    const cleaned = chatDraft.trim();
    const attachedSnapshot = [...chatFiles];
    if ((!cleaned && attachedSnapshot.length === 0) || replying || !activeSession) return;

    const targetSessionId = activeSession.sessionId;
    const displayLines = [
      cleaned || "请结合我拖入的附件帮我判断应该怎么交给当前研究。",
      ...(attachedSnapshot.length > 0
        ? [
            `[已附 ${attachedSnapshot.length} 个文件：${attachedSnapshot
              .map((f) => f.label)
              .join("、")}]`,
          ]
        : []),
    ];

    const userMsg: CompanionMessage = {
      message_ref: `chat_u_${Date.now()}`,
      role: "user",
      status: "completed",
      content: displayLines.join("\n"),
    };
    setSessions((prev) =>
      prev.map((s) =>
        s.sessionId !== targetSessionId
          ? s
          : {
              ...s,
              title:
                s.title.startsWith("新研究对话") && cleaned
                  ? cleaned.slice(0, 14) + (cleaned.length > 14 ? "…" : "")
                  : s.title,
              updatedAtLabel: "刚刚",
              status: "running",
              messages: [...s.messages, userMsg],
            },
      ),
    );
    setChatDraft("");
    setChatFiles([]);
    setReplyingSessionId(targetSessionId);

    const shouldDraftProposal =
      attachedSnapshot.length > 0 ||
      /加上|改用|先跑|跳过|注意|优先|参考|别再|不要|换成|增加|限制|指导/.test(cleaned);

    window.setTimeout(() => {
      if (shouldDraftProposal) {
        const inferred = inferScopeForProposal(cleaned, attachedSnapshot.length > 0);
        const scopeLabel = describeScopeLabel(inferred.scope, inferred.targetRef);
        const assistantMsg: CompanionMessage = {
          message_ref: `chat_a_${Date.now()}`,
          role: "assistant",
          status: "completed",
          content: [
            `已读懂你的要求${attachedSnapshot.length > 0 ? `及附带的 ${attachedSnapshot.length} 份文件` : ""}。我先按当前进展为你自动判定生效范围为 **${scopeLabel}**，并整理了下方「指导建议卡」：`,
            "",
            "- 你确认后才会正式写入研究指令；如果想跳开我直接发给研究 Agent，也可以点开底部的 **「指导与材料 · 直接发给研究」** 手动选范围。",
          ].join("\n"),
        };
        setSessions((prev) =>
          prev.map((s) =>
            s.sessionId !== targetSessionId
              ? s
              : { ...s, status: "idle", updatedAtLabel: "刚刚", messages: [...s.messages, assistantMsg] },
          ),
        );
        setProposalsBySession((prev) => ({
          ...prev,
          [targetSessionId]: [
            ...(prev[targetSessionId] ?? []),
            {
              id: `prop_${Date.now()}`,
              understanding:
                cleaned ||
                `将附带的 ${attachedSnapshot.map((f) => f.label).join("、")} 作为补充材料纳入对应研究范围。`,
              originalText:
                cleaned ||
                `附带补充材料：${attachedSnapshot.map((f) => f.label).join("、")}`,
              scope: inferred.scope,
              targetRef: inferred.targetRef,
              strength: 3,
              materials: attachedSnapshot,
              confirmed: false,
            },
          ],
        }));
      } else {
        const assistantMsg: CompanionMessage = {
          message_ref: `chat_a_${Date.now()}`,
          role: "assistant",
          status: "completed",
          content: [
            `已结合当前研究上下文核对你的问题「${cleaned.slice(0, 36)}${cleaned.length > 36 ? "…" : ""}」：`,
            "",
            "- **精确指标核对**：主方案 `macro_f1 = 0.7840`（`+0.0420`），随机种子标准差 `0.0010`，尾零读数与已接纳交卷原件一致。",
            "- **如需直接干预研究**：既可以直接告诉我（由我自动判定影响范围并出建议卡），也可以展开下方 **「指导与材料 · 直接发给研究」** 手动选范围直发给研究 Agent。",
          ].join("\n"),
        };
        setSessions((prev) =>
          prev.map((s) =>
            s.sessionId !== targetSessionId
              ? s
              : { ...s, status: "idle", updatedAtLabel: "刚刚", messages: [...s.messages, assistantMsg] },
          ),
        );
      }
      setReplyingSessionId((cur) => (cur === targetSessionId ? null : cur));
    }, 450);
  };

  const confirmProposal = (proposal: CompanionProposalDraft) => {
    const sid = activeSession?.sessionId;
    if (!sid) return;
    setProposalsBySession((prev) => ({
      ...prev,
      [sid]: (prev[sid] ?? []).map((item) =>
        item.id === proposal.id ? { ...item, confirmed: true } : item,
      ),
    }));
    onSendGuidance({
      text: proposal.originalText,
      scope: proposal.scope,
      scopeLabel: describeScopeLabel(proposal.scope, proposal.targetRef),
      ...(proposal.scope === "target" && proposal.targetRef
        ? { targetRef: proposal.targetRef }
        : {}),
      strength: proposal.strength,
      materials: proposal.materials,
      hideFromAgents: false,
    });
  };

  return (
    <aside
      aria-label="常驻研究助手"
      data-testid="pane-companion"
      className="mr-lumen-companion-surface flex h-full min-h-0 flex-col rounded-[18px] overflow-hidden min-w-0"
    >
      {/* Lumen Companion Header */}
      <header className="shrink-0 flex items-center justify-between gap-2 border-b border-[#E5E6F4] bg-white/60 px-3.5 py-2.5 backdrop-blur-[6px]">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="mr-lumen-orb inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
            <MetaTrace variant="assistant" className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
                研究助手
              </h2>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    data-testid="companion-session-switcher"
                    title="切换研究助手会话或新建独立会话（与写作共用项目文件夹）"
                    className="inline-flex items-center gap-1 rounded-full bg-white/90 border border-[#D8D9EE] px-2 py-0.5 font-mono text-[12px] text-mr-ink-secondary hover:border-mr-accent-border hover:text-mr-accent-fg-soft mr-tabular shrink-0 cursor-pointer transition-colors"
                  >
                    <span>会话 {activeSession?.generation ?? 1}</span>
                    <ChevronDown className="h-3 w-3 shrink-0" aria-hidden="true" />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="w-[272px]">
                  <DropdownMenuLabel className="space-y-0.5">
                    <div>切换研究助手会话（共 {sessions.length} 个）</div>
                    <div className="font-normal text-[12px] text-mr-ink-muted">
                      所有会话与「写作」共用同一项目文件夹
                    </div>
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  {sessions.map((session) => {
                    const isCurrent = session.sessionId === activeSession?.sessionId;
                    return (
                      <DropdownMenuItem
                        key={session.sessionId}
                        data-testid={`companion-session-option-${session.generation}`}
                        onSelect={() => setActiveSessionId(session.sessionId)}
                        className={cn(
                          "flex items-start justify-between gap-2 py-2",
                          isCurrent && "bg-mr-accent-soft/75",
                        )}
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono text-[12px] font-semibold text-mr-accent-fg-soft shrink-0 mr-tabular">
                              会话 {session.generation}
                            </span>
                            <span className="text-[12.5px] font-medium text-mr-ink truncate">
                              {session.title}
                            </span>
                          </div>
                          <div className="text-[12px] text-mr-ink-muted">
                            {session.messages.length} 条消息 · {session.updatedAtLabel}
                          </div>
                        </div>
                        {isCurrent ? (
                          <Check className="mt-0.5 h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                        ) : null}
                      </DropdownMenuItem>
                    );
                  })}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    data-testid="companion-new-session-btn"
                    onSelect={handleCreateCompanionSession}
                    className="gap-2 font-semibold text-mr-accent-fg-soft"
                  >
                    <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>新建研究助手会话</span>
                  </DropdownMenuItem>
                  {onOpenWritingStudio ? (
                    <DropdownMenuItem
                      data-testid="companion-open-writing-btn"
                      onSelect={onOpenWritingStudio}
                      className="gap-2 text-mr-ink-secondary"
                    >
                      <FilePenLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>前往宽屏「写作」工作台 →</span>
                    </DropdownMenuItem>
                  ) : null}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
            {questionTitle ? (
              <div className="truncate text-[12px] leading-[1.35] text-mr-ink-muted">
                {questionTitle}
              </div>
            ) : null}
          </div>
        </div>

        <Button
          variant="ghost"
          size="sm"
          onClick={onHidePane}
          aria-label="隐藏研究助手"
          title="隐藏研究助手"
          className="h-7 w-7 p-0 shrink-0"
        >
          <PanelRightClose className="h-4 w-4" aria-hidden="true" />
        </Button>
      </header>

      {/* Collapsible Assistant Files + Session State */}
      <div className="shrink-0 border-b border-[#E5E6F4] bg-white/45 px-3.5 py-1.5">
        <button
          type="button"
          onClick={() => setFilesOpen((prev) => !prev)}
          aria-expanded={filesOpen}
          className="flex w-full items-center justify-between gap-2 py-0.5 text-[12px] text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer"
        >
          <span className="inline-flex items-center gap-1.5 font-medium">
            <FileText
              className="h-3.5 w-3.5 text-mr-accent-fg-soft"
              aria-hidden="true"
            />
            <span>助手文件（{files.length}）· 同一工作空间持续保留</span>
          </span>
          {filesOpen ? (
            <ChevronUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          )}
        </button>

        {filesOpen ? (
          <div className="mt-2 pb-1 space-y-1.5">
            {files.length === 0 ? (
              <p className="m-0 text-[12px] text-mr-ink-muted">
                当前会话暂无可下载助手文件。
              </p>
            ) : (
              files.map((file) => (
                <div
                  key={file.id}
                  className="flex items-center justify-between gap-2 rounded-[10px] border border-[#E5E6F4] bg-white/85 px-2.5 py-1.5 text-[12px]"
                >
                  <div className="min-w-0">
                    <div className="font-mono font-medium text-mr-ink truncate">
                      {file.name}
                    </div>
                    <div className="text-mr-ink-muted truncate">
                      {file.sizeLabel} · {file.description}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => onDownloadFile(file.name)}
                    className="inline-flex items-center gap-1 rounded-[8px] px-2 py-1 text-[12px] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft shrink-0 cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>下载</span>
                  </button>
                </div>
              ))
            )}
          </div>
        ) : null}
      </div>

      {/* Scrollable Safe GFM Markdown Stream */}
      <div
        ref={scrollRef}
        aria-live="polite"
        className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3.5 space-y-3.5"
      >
        {messages.map((msg, idx) => {
          const content =
            (msg.role === "user" ? msg.display_message : null) ??
            msg.content ??
            msg.message ??
            msg.text ??
            "";
          if (msg.role === "user") {
            return (
              <article
                key={msg.message_ref ?? idx}
                className="ml-6 rounded-[15px] rounded-tr-[5px] bg-[#4B44C4] px-3.5 py-2.5 text-white shadow-[0_6px_18px_rgba(75,68,196,0.16)] space-y-1 min-w-0"
              >
                <div className="text-[12px] font-medium text-[#E5E3FF]">
                  研究者
                </div>
                <p className="m-0 whitespace-pre-wrap break-words text-[13px] leading-[1.6] text-white">
                  {content}
                </p>
              </article>
            );
          }

          return (
            <article key={msg.message_ref ?? idx} className="space-y-1.5 min-w-0">
              <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                <span className="font-semibold text-mr-ink-secondary">
                  研究助手
                </span>
              </div>
              <MarkdownContent content={content} />
            </article>
          );
        })}

        {/* Auto-inferred Guidance Proposal Cards from Companion */}
        {proposals.map((prop) => {
          const strengthMeta = GUIDANCE_STRENGTH_META[prop.strength];
          return (
            <article
              key={prop.id}
              data-testid="companion-guidance-proposal-card"
              className="rounded-[14px] border border-[#D8D6F5] bg-white/95 p-3 shadow-[0_4px_14px_rgba(64,61,137,0.08)] space-y-2"
            >
              <div className="flex items-center justify-between gap-2 text-[12px]">
                <span className="inline-flex items-center gap-1.5 font-semibold text-mr-accent-fg-soft">
                  <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>指导建议卡 · 助手已自动判定范围</span>
                </span>
                {prop.confirmed ? (
                  <Badge tone="committed">已确认下发</Badge>
                ) : (
                  <Badge tone="accent">待你确认</Badge>
                )}
              </div>

              <p className="m-0 text-[13px] leading-[1.55] text-mr-ink">
                {prop.understanding}
              </p>

              <div className="rounded-[10px] bg-mr-surface-subtle px-2.5 py-1.5 text-[12px] space-y-1 text-mr-ink-secondary">
                <div>
                  <span className="text-mr-ink-muted">自动判定范围：</span>
                  <strong className="font-semibold text-mr-ink">
                    {describeScopeLabel(prop.scope, prop.targetRef)}
                  </strong>
                </div>
                <div>
                  <span className="text-mr-ink-muted">建议力度：</span>
                  <strong className="font-semibold text-mr-ink">
                    {prop.strength} · {strengthMeta.label}
                  </strong>
                </div>
                {prop.materials.length > 0 ? (
                  <div>
                    <span className="text-mr-ink-muted">随附文件：</span>
                    <span className="font-mono text-mr-ink">
                      {prop.materials.map((m) => m.label).join("、")}
                    </span>
                  </div>
                ) : null}
              </div>

              {prop.confirmed ? (
                <div className="inline-flex items-center gap-1.5 text-[12px] font-medium text-mr-committed-fg">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>已按该范围正式下发给研究 Agent。</span>
                </div>
              ) : (
                <div className="flex items-center justify-end gap-2 pt-0.5">
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => confirmProposal(prop)}
                  >
                    确认并下发
                  </Button>
                </div>
              )}
            </article>
          );
        })}

        {replying ? (
          <div className="flex items-center gap-2 text-[12px] text-mr-accent-fg-soft">
            <Badge tone="accent">正在核对研究记录并回复…</Badge>
          </div>
        ) : null}
      </div>

      {/* Mode Switcher Bar: Collapsed = Research Assistant (default) | Expanded = Direct to Research Agent */}
      <div className="shrink-0 border-t border-[#E5E6F4] bg-white/95">
        <button
          type="button"
          onClick={() => setSteeringOpen((prev) => !prev)}
          aria-expanded={steeringOpen}
          data-testid="toggle-steering-composer"
          className={cn(
            "flex w-full items-center justify-between gap-2 px-3.5 py-2 text-[12px] font-semibold transition-colors cursor-pointer",
            steeringOpen
              ? "bg-mr-accent-soft/65 text-mr-accent-fg-soft"
              : "text-mr-ink-secondary hover:bg-mr-accent-soft/45 hover:text-mr-accent-fg-soft",
          )}
        >
          <span className="inline-flex items-center gap-1.5 min-w-0">
            <Compass className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">
              {steeringOpen
                ? "指导与材料（直接发给研究 Agent · 点击切回助手对话）"
                : "指导与材料（直接发给研究 · 手动选范围/力度）"}
            </span>
          </span>
          {steeringOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <ChevronUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          )}
        </button>

        {steeringOpen ? (
          <div className="max-h-[480px] overflow-y-auto mr-pane-scroll">
            <SteeringComposer
              seamless
              questionTitle={questionTitle || null}
              cycleLabel={cycleLabel}
              targets={targets}
              onSubmit={(submission) => {
                onSendGuidance(submission);
              }}
            />
          </div>
        ) : (
          /* Default Compact Research Assistant Chat Box (supports Drag-and-Drop files) */
          <form
            onSubmit={handleSendChat}
            onDragEnter={handleChatDragEnter}
            onDragOver={handleChatDragOver}
            onDragLeave={handleChatDragLeave}
            onDrop={handleChatDrop}
            data-testid="companion-chat-composer"
            data-dragging={chatDragging ? "true" : "false"}
            className={cn(
              "relative border-t border-[#E5E6F4] bg-white/90 px-3 py-2.5 space-y-2 transition-colors",
              chatDragging && "bg-mr-accent-soft/40",
            )}
          >
            {chatDragging ? (
              <div
                aria-live="polite"
                className="pointer-events-none absolute inset-1.5 z-20 flex items-center justify-center gap-2 rounded-[12px] border-2 border-dashed border-mr-accent bg-white/95 px-3 text-[12px] font-semibold text-mr-accent-fg-soft backdrop-blur-[2px]"
              >
                <Upload className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>松开鼠标，将文件发给研究助手</span>
              </div>
            ) : null}

            {chatFiles.length > 0 ? (
              <div
                className="flex flex-wrap gap-1.5"
                aria-label="待发送给研究助手的附件"
              >
                {chatFiles.map((file) => (
                  <span
                    key={file.id}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[#D8D6F5] bg-mr-accent-soft/55 px-2.5 py-0.5 text-[12px] text-mr-ink max-w-full"
                  >
                    <Paperclip
                      className="h-3 w-3 text-mr-accent-fg-soft shrink-0"
                      aria-hidden="true"
                    />
                    <code className="font-mono text-[12px] truncate">
                      {file.label}
                    </code>
                    {file.sizeLabel ? (
                      <span className="text-mr-ink-muted shrink-0 mr-tabular">
                        {file.sizeLabel}
                      </span>
                    ) : null}
                    <button
                      type="button"
                      aria-label={`移除附件 ${file.label}`}
                      onClick={() =>
                        setChatFiles((prev) =>
                          prev.filter((item) => item.id !== file.id),
                        )
                      }
                      className="rounded-full p-0.5 text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer shrink-0"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                ))}
              </div>
            ) : null}

            <div className="flex items-end gap-1.5">
              <input
                ref={chatFileInputRef}
                type="file"
                multiple
                className="sr-only"
                aria-label="添加文件发给研究助手"
                onChange={handleChatFileChange}
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={replying}
                onClick={() => chatFileInputRef.current?.click()}
                aria-label="添加文件发给研究助手"
                title="添加文件，或直接将文件拖入下方输入框"
                className="h-9 w-8 p-0 shrink-0 text-mr-ink-secondary hover:text-mr-accent-fg-soft"
              >
                <Paperclip className="h-4 w-4" aria-hidden="true" />
              </Button>

              <label className="flex-1 min-w-0">
                <span className="sr-only">发给研究助手（默认自动判定范围，支持拖拽文件）</span>
                <Textarea
                  rows={1}
                  value={chatDraft}
                  onChange={(e) => setChatDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (
                      e.key === "Enter" &&
                      !e.shiftKey &&
                      !e.nativeEvent.isComposing
                    ) {
                      e.preventDefault();
                      e.currentTarget.form?.requestSubmit();
                    }
                  }}
                  placeholder="发给研究助手（可拖入文件 · 自动判范围）"
                  className="min-h-[36px] max-h-[84px] py-1.5 text-[13px]"
                />
              </label>

              <Button
                type="submit"
                variant="brand"
                size="sm"
                disabled={(!chatDraft.trim() && chatFiles.length === 0) || replying}
                aria-label="发送消息给研究助手"
                className="h-9 px-3 shrink-0"
              >
                <Send className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </div>
          </form>
        )}
      </div>
    </aside>
  );
}
