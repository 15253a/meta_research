import * as React from "react";
import {
  AlertTriangle,
  ArrowLeftToLine,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  Eye,
  FileCode2,
  FilePenLine,
  FileText,
  FolderOpen,
  GitBranch,
  KeyRound,
  Layers,
  Loader2,
  MessageSquarePlus,
  MessagesSquare,
  Plus,
  Presentation,
  RefreshCw,
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type {
  CompanionWritingMaterial,
  CompanionWritingRequest,
  ResearchAssetsView,
} from "@/api";
import {
  appendWritingAssetsPage,
  mergeWritingAssetsInventory,
} from "@/writingAssetsPagination";
import { writingMaterialLabel } from "@/writingMaterialLabel";
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Input,
  MarkdownContent,
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Textarea,
} from "@/design-system/ui";
import { formatByteSize, MetaTrace } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  clearScopedWritingDraft,
  describeWritingModelShort,
  generateSafeCredentialRef,
  INITIAL_WRITING_LAUNCH_DRAFT,
  isSecondaryWorkspacePath,
  loadScopedWritingDraft,
  saveScopedWritingDraft,
  validateRelativeOutputDirectory,
  validateTaskEndpointUrl,
  WRITING_DOCUMENT_TYPE_META,
  WRITING_MATERIAL_ROLE_META,
  WRITING_PROTOCOL_LABELS,
  WRITING_TASK_SCOPE_META,
  type PreviewWritingMessage,
  type PreviewWritingSession,
  type PreviewWritingStudioData,
  type PreviewWorkspaceFile,
  type SavedWritingCredentialRef,
  type SelectedWritingMaterial,
  type WritingLaunchDraft,
  type WritingTaskApiModel,
} from "../writingFixtures";
import { WritingFilePreviewPane } from "./WritingFilePreviewPane";

export type WritingStudioViewProps = {
  data: PreviewWritingStudioData;
  stillMotion: boolean;
  onUpdateData: (
    updater: (prev: PreviewWritingStudioData) => PreviewWritingStudioData,
  ) => void;
  onJumpToHome: () => void;
  onLaunchDemoQuest?: () => void;
  onToast: (message: string) => void;
};

type SideChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAtLabel: string;
  adoptableSnippet?: string;
};

const QUICK_STARTER_PROMPTS: ReadonlyArray<{
  label: string;
  docType: CompanionWritingRequest["document_type"];
  includePpt: boolean;
  scope: CompanionWritingRequest["task_scope"];
  text: string;
}> = [
  {
    label: "学术论文初稿",
    docType: "paper",
    includePpt: false,
    scope: "full_document",
    text: "请基于本项目当前已接纳的研究证据起草学术论文完整初稿，突出核心机理与对照消融，严格保留所有精确指标尾零，并在讨论章节明确适用边界与负结果。",
  },
  {
    label: "进展报告 + 配套 PPT",
    docType: "report",
    includePpt: true,
    scope: "full_document",
    text: "请撰写面向课题组审阅的中文研究进展报告，并同时生成 12 页配套可编辑 PPT，重点呈现各轮次结论演进、关键精确读数与后续建议。",
  },
  {
    label: "先拟章节提纲",
    docType: "paper",
    includePpt: false,
    scope: "outline",
    text: "请先整理一份详细章节提纲，标注每节需要引用的核心证据、图表落位以及尚需补充核验的缺口。",
  },
];

const SIDE_CHAT_QUICK_ASKS: ReadonlyArray<{ label: string; prompt: string }> = [
  {
    label: "核对 5 折精确指标尾零",
    prompt: "帮我快速核对一下第 2 轮主方案、Z-score 基线与去 δ 频带消融的精确尾零读数。",
  },
  {
    label: "试写一版 140 词英文摘要",
    prompt: "不改主稿，帮我先试写一版更紧凑的 140 词以内 IEEE 英文 Abstract 看看手感。",
  },
  {
    label: "查电极脱落边界原数字",
    prompt: "电极脱落 >15% 那组人工抽检一共有多少段记录、多少段连续饱和超过 90 秒？",
  },
];

const DOC_TYPE_ICONS: Record<
  CompanionWritingRequest["document_type"],
  React.ComponentType<{ className?: string }>
> = {
  report: FileText,
  paper: BookOpen,
  presentation: Presentation,
};

function buildSimulatedSideReply(question: string, sessionTitle: string): {
  content: string;
  adoptableSnippet: string;
} {
  const lower = question.toLowerCase();
  if (lower.includes("abstract") || question.includes("摘要") || question.includes("英文")) {
    const draft =
      "Cross-hospital EEG sleep staging suffers severe generalization drops, especially in stage N1. Rather than deepening network capacity (+0.0020 Macro F1 at 2.8x latency), we identify a 3.4x cross-subject delta-band (0.5–4 Hz) drift as the primary mechanism. Applying zero-latency four-band robust quantile normalization without retraining raises 5-fold Macro F1 from 0.7420 to 0.7840 (+0.0420, seed std 0.0010) and N1 F1 from 0.4120 to 0.4890, while isolating >15% electrode-detachment segments as a hardware signal-loss boundary.";
    return {
      content: [
        "先在侧边给你试写一版精简英文 Abstract（约 **86 词**，零冗余客套，保留 4 位尾零）：",
        "",
        `> ${draft}`,
        "",
        "如果觉得顺手，直接点下方 **「带回主对话」** 让我按这版落进主稿，不会把刚才的试写过程带进主会话。",
      ].join("\n"),
      adoptableSnippet: `请把主稿 Abstract 替换为以下精简定稿（保持其余章节不变）：\n${draft}`,
    };
  }
  if (question.includes("电极") || question.includes("脱落") || question.includes("伪迹")) {
    return {
      content: [
        "已按当前 T0 快照只读核对 `eval_qual_02`（高伪迹子集人工抽检）：",
        "",
        "- **抽检样本量**：`n = 18` 段电极脱落 >15% 的异常记录；",
        "- **连续饱和**：其中 **14 / 18 段** 存在连续 `>90s` 电极脱落饱和，属物理信号缺失而非分类器泛化失败；",
        "- **临床协议对照（`eval_qual_01`）**：12 篇公开临床队列中 **9 篇** 未统一 0.5Hz 高通基线漂移处理。",
      ].join("\n"),
      adoptableSnippet:
        "请在讨论与局限章节精确引用高伪迹边界数字：在 n=18 段电极脱落 >15% 的记录中，14/18 段存在连续 >90s 物理信号饱和；同时 12 篇临床队列中有 9 篇未统一 0.5Hz 高通处理。",
    };
  }
  return {
    content: [
      `已结合主线会话「${sessionTitle}」当前 T0 快照快速核对：`,
      "",
      "| 方法 | Macro F1 | N1 F1 | Cohen κ | 种子标准差 |",
      "| :--- | ---: | ---: | ---: | ---: |",
      "| Z-score 基线 | `0.7420` | `0.4120` | `0.7010` | `0.0020` |",
      "| 四频段鲁棒分位归一化 | `0.7840` | `0.4890` | `0.7500` | `0.0010` |",
      "| 去 δ 频带消融 | `0.7610` | `0.4510` | `0.7240` | `0.0015` |",
      "",
      "本次查询仅留在侧边对话中，未改动主对话历史与磁盘稿件。",
    ].join("\n"),
    adoptableSnippet:
      "请核对主稿正文与表格中的 5 折精确读数，确保全部保留 4 位尾零（Z-score 0.7420 / 四频段 0.7840 [+0.0420, std 0.0010] / 去 δ 消融 0.7610，N1 0.4120 → 0.4890）。",
  };
}

export function WritingStudioView({
  data,
  stillMotion,
  onUpdateData,
  onJumpToHome,
  onLaunchDemoQuest,
  onToast,
}: WritingStudioViewProps) {
  const [activeSessionId, setActiveSessionId] = React.useState<string>(
    () => data.sessions[0]?.sessionId ?? "",
  );
  const [previewFilePath, setPreviewFilePath] = React.useState<string | null>(null);

  // On-demand Shared Folder Deliverables Drawer (replaces fixed left sidebar!)
  const [filesDrawerOpen, setFilesDrawerOpen] = React.useState(false);
  const [fileSearch, setFileSearch] = React.useState("");
  const [secondaryFilesOpen, setSecondaryFilesOpen] = React.useState(false);

  // On-demand Codex-style Side Conversation (/side) right panel (default closed -> 100% full-width main canvas!)
  const [sideChatOpen, setSideChatOpen] = React.useState(false);
  const [sideMessagesBySession, setSideMessagesBySession] = React.useState<
    Record<string, SideChatMessage[]>
  >({});
  const [sideInputBySession, setSideInputBySession] = React.useState<
    Record<string, string>
  >({});
  const [sideReplyingBySession, setSideReplyingBySession] = React.useState<
    Record<string, boolean>
  >({});
  const sideScrollRef = React.useRef<HTMLDivElement | null>(null);
  const sideTextareaRef = React.useRef<HTMLTextAreaElement | null>(null);

  // Top bar popovers (T0 snapshot & in-place model/re-key)
  const [snapshotPopoverOpen, setSnapshotPopoverOpen] = React.useState(false);
  const [rekeyPopoverOpen, setRekeyPopoverOpen] = React.useState(false);
  // Plaintext API key NEVER enters sessionStorage, logs, or chat prompts.
  const [rekeyPlaintext, setRekeyPlaintext] = React.useState("");
  const [rekeySaving, setRekeySaving] = React.useState(false);

  // New-session Launch Card state (persisted per scopeRef in sessionStorage without plaintext key)
  const [launchDraft, setLaunchDraft] = React.useState<WritingLaunchDraft>(() =>
    loadScopedWritingDraft(data.scopeRef),
  );
  const [materialsSectionOpen, setMaterialsSectionOpen] = React.useState(false);
  const [modelSectionOpen, setModelSectionOpen] = React.useState(false);
  const [addingNewApi, setAddingNewApi] = React.useState(false);
  // Plaintext API key for new external API creation — kept strictly in component memory.
  const [newApiKeyPlaintext, setNewApiKeyPlaintext] = React.useState("");
  const [newApiLabel, setNewApiLabel] = React.useState("");
  const [savingApiKey, setSavingApiKey] = React.useState(false);
  const [launchError, setLaunchError] = React.useState<string | null>(null);
  const [launchNotice, setLaunchNotice] = React.useState<string | null>(null);

  // Paginated RM asset inventory exercising real mergeWritingAssetsInventory & appendWritingAssetsPage
  const [inventory, setInventory] = React.useState<ResearchAssetsView>(
    () =>
      data.assetPages[0] ?? {
        loaded: true,
        status: "ready",
        revision: 0,
        inventory_revision: 0,
        items: [],
        custodies: [],
        roles: [],
        holds: [],
        release_assessments: [],
        reference_revision: 0,
        offset: 0,
        limit: 6,
        total_count: 0,
        has_more: false,
      },
  );
  const [assetSearch, setAssetSearch] = React.useState("");
  const [materialRole, setMaterialRole] =
    React.useState<CompanionWritingMaterial["role"]>("document_template");
  const [loadingMoreAssets, setLoadingMoreAssets] = React.useState(false);
  const [assetRevisionNotice, setAssetRevisionNotice] = React.useState<string | null>(
    null,
  );
  const prevScopeRef = React.useRef<string | null>(data.scopeRef);
  const assetPageIndexRef = React.useRef(0);

  // Active multi-turn chat composer (strictly isolated per writing sessionId)
  const [chatInputBySession, setChatInputBySession] = React.useState<
    Record<string, string>
  >({});
  const [chatAttachedPathsBySession, setChatAttachedPathsBySession] = React.useState<
    Record<string, string[]>
  >({});
  const chatScrollRef = React.useRef<HTMLDivElement | null>(null);
  const chatTextareaRef = React.useRef<HTMLTextAreaElement | null>(null);
  const launchReqTextareaRef = React.useRef<HTMLTextAreaElement | null>(null);
  const runningTimersRef = React.useRef<Map<string, number>>(new Map());

  React.useEffect(() => {
    return () => {
      for (const timerId of runningTimersRef.current.values()) {
        window.clearTimeout(timerId);
      }
      runningTimersRef.current.clear();
    };
  }, []);

  React.useEffect(() => {
    const scopeChanged = prevScopeRef.current !== data.scopeRef;
    if (scopeChanged) {
      prevScopeRef.current = data.scopeRef;
      assetPageIndexRef.current = 0;
      setNewApiKeyPlaintext("");
      setRekeyPlaintext("");
      setLaunchDraft(loadScopedWritingDraft(data.scopeRef));
      setLaunchError(null);
      setLaunchNotice(null);
      setAssetRevisionNotice(null);
      setPreviewFilePath(null);
      setFilesDrawerOpen(false);
      setSideChatOpen(false);
      setSideMessagesBySession({});
      setSideInputBySession({});
      setSideReplyingBySession({});
      setSnapshotPopoverOpen(false);
      setRekeyPopoverOpen(false);
      setChatInputBySession({});
      setChatAttachedPathsBySession({});
    }
    const incomingFirstPage = data.assetPages[0];
    if (incomingFirstPage) {
      setInventory((current) =>
        mergeWritingAssetsInventory(current, incomingFirstPage, scopeChanged),
      );
    }
  }, [data.scopeRef, data.assetPages]);

  React.useEffect(() => {
    if (data.sessions.length === 0) {
      setActiveSessionId("");
      return;
    }
    if (!data.sessions.some((s) => s.sessionId === activeSessionId)) {
      setActiveSessionId(data.sessions[0].sessionId);
    }
  }, [data.sessions, activeSessionId]);

  React.useEffect(() => {
    if (!data.scopeRef) return;
    saveScopedWritingDraft(data.scopeRef, launchDraft);
  }, [data.scopeRef, launchDraft]);

  const activeSession = React.useMemo(
    () =>
      data.sessions.find((s) => s.sessionId === activeSessionId) ??
      data.sessions[0] ??
      null,
    [data.sessions, activeSessionId],
  );
  const activeSid = activeSession?.sessionId ?? "";
  const chatInput = chatInputBySession[activeSid] ?? "";
  const chatAttachedPaths = chatAttachedPathsBySession[activeSid] ?? [];
  const sideMessages = sideMessagesBySession[activeSid] ?? [];
  const sideInput = sideInputBySession[activeSid] ?? "";
  const sideReplying = Boolean(sideReplyingBySession[activeSid]);

  const setChatInputForActive = (updater: string | ((prev: string) => string)) => {
    if (!activeSid) return;
    setChatInputBySession((prev) => {
      const cur = prev[activeSid] ?? "";
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { ...prev, [activeSid]: next };
    });
  };
  const setChatAttachedForActive = (
    updater: string[] | ((prev: string[]) => string[]),
  ) => {
    if (!activeSid) return;
    setChatAttachedPathsBySession((prev) => {
      const cur = prev[activeSid] ?? [];
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { ...prev, [activeSid]: next };
    });
  };
  const setSideInputForActive = (updater: string | ((prev: string) => string)) => {
    if (!activeSid) return;
    setSideInputBySession((prev) => {
      const cur = prev[activeSid] ?? "";
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { ...prev, [activeSid]: next };
    });
  };

  const activeMessageCount = activeSession?.messages.length ?? 0;
  React.useEffect(() => {
    const el = chatScrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [activeSid, activeMessageCount]);

  React.useEffect(() => {
    const el = sideScrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [activeSid, sideMessages.length, sideChatOpen]);

  const previewFile = React.useMemo(
    () =>
      previewFilePath
        ? data.files.find((f) => f.path === previewFilePath) ?? null
        : null,
    [data.files, previewFilePath],
  );

  const { primaryFiles, secondaryFiles } = React.useMemo(() => {
    const q = fileSearch.trim().toLowerCase();
    const matched = q
      ? data.files.filter(
          (f) =>
            f.path.toLowerCase().includes(q) ||
            f.description.toLowerCase().includes(q),
        )
      : data.files;
    const primary: PreviewWorkspaceFile[] = [];
    const secondary: PreviewWorkspaceFile[] = [];
    for (const file of matched) {
      if (isSecondaryWorkspacePath(file.path)) {
        secondary.push(file);
      } else {
        primary.push(file);
      }
    }
    return { primaryFiles: primary, secondaryFiles: secondary };
  }, [data.files, fileSearch]);

  const totalDeliverablesCount = React.useMemo(
    () => data.files.filter((f) => !isSecondaryWorkspacePath(f.path)).length,
    [data.files],
  );

  const filteredAssets = React.useMemo(() => {
    const q = assetSearch.trim().toLowerCase();
    if (!q) return inventory.items;
    return inventory.items.filter((item) => {
      const label = writingMaterialLabel(item).toLowerCase();
      return label.includes(q) || item.display_name.toLowerCase().includes(q);
    });
  }, [inventory.items, assetSearch]);

  const patchDraft = (patch: Partial<WritingLaunchDraft>) => {
    setLaunchDraft((prev) => ({ ...prev, ...patch }));
    setLaunchError(null);
  };

  const patchTaskApi = (patch: Partial<WritingTaskApiModel>) => {
    setLaunchDraft((prev) =>
      prev.model.kind === "task_api"
        ? { ...prev, model: { ...prev.model, ...patch } }
        : prev,
    );
    setLaunchError(null);
  };

  /* ── Session Management (Multi-Session Parallel Seam for Ticket 1) ── */
  const handleCreateNewSession = (preset?: {
    seedDeliverablePath?: string | null;
    taskScope?: CompanionWritingRequest["task_scope"];
    title?: string;
    initialMessages?: PreviewWritingMessage[];
  }) => {
    if (!data.questRef) return;
    const existingDraft = data.sessions.find((s) => s.status === "draft");
    if (existingDraft && !preset) {
      setActiveSessionId(existingDraft.sessionId);
      setPreviewFilePath(null);
      setSnapshotPopoverOpen(false);
      setRekeyPopoverOpen(false);
      return;
    }

    const newId = `wsess_new_${Date.now().toString(36)}`;
    const hasSeededMessages = Boolean(preset?.initialMessages?.length);
    const draftSession: PreviewWritingSession = {
      sessionId: newId,
      title:
        preset?.title ??
        (preset?.seedDeliverablePath
          ? `改稿 · ${preset.seedDeliverablePath.split("/").pop()}`
          : `新建写作会话 ${data.sessions.length + 1}`),
      status: hasSeededMessages ? "idle" : "draft",
      documentType: launchDraft.document_type,
      includePresentation: launchDraft.include_presentation,
      taskScope: preset?.taskScope ?? launchDraft.task_scope,
      outputDirectory: launchDraft.output_directory?.trim() || "deliverables",
      model: launchDraft.model,
      modelLabel: describeWritingModelShort(launchDraft.model, data.savedCredentials),
      snapshot: {
        snapshotRef: `wsnap_t0_${Date.now().toString(36).slice(-4)}`,
        observedAtLabel: data.latestResearchLabel,
        cycleSummary: data.latestCycleSummary,
        questionCount: data.latestQuestionCount,
        pointerCount: data.latestPointerCount,
        isLatest: true,
        refreshCount: 0,
      },
      selectedMaterials: [],
      messages: preset?.initialMessages ?? [],
      updatedAtLabel: "刚刚",
    };

    if (preset?.seedDeliverablePath) {
      patchDraft({
        task_scope: preset.taskScope ?? "revision",
        seedDeliverablePath: preset.seedDeliverablePath,
      });
    }

    onUpdateData((prev) => ({
      ...prev,
      sessions: [draftSession, ...prev.sessions],
    }));
    setActiveSessionId(newId);
    setPreviewFilePath(null);
    setSnapshotPopoverOpen(false);
    setRekeyPopoverOpen(false);
    if (!hasSeededMessages) {
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 60);
    }
  };

  /* ── Side Conversation (/side) Send / Adopt / Promote ── */
  const sendSideQuestion = (rawPrompt: string) => {
    const cleaned = rawPrompt.trim();
    if (!cleaned || !activeSession || sideReplying) return;
    const targetSid = activeSession.sessionId;
    const sessionTitle = activeSession.title;
    const nowTime = new Date().toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    const uMsg: SideChatMessage = {
      id: `side_u_${Date.now()}`,
      role: "user",
      content: cleaned,
      createdAtLabel: `今天 ${nowTime}`,
    };
    setSideMessagesBySession((prev) => ({
      ...prev,
      [targetSid]: [...(prev[targetSid] ?? []), uMsg],
    }));
    setSideInputBySession((prev) => ({ ...prev, [targetSid]: "" }));
    setSideReplyingBySession((prev) => ({ ...prev, [targetSid]: true }));

    const timerKey = `side:${targetSid}`;
    const timerId = window.setTimeout(() => {
      runningTimersRef.current.delete(timerKey);
      const replyTime = new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      const built = buildSimulatedSideReply(cleaned, sessionTitle);
      const aMsg: SideChatMessage = {
        id: `side_a_${Date.now()}`,
        role: "assistant",
        content: built.content,
        createdAtLabel: `今天 ${replyTime}`,
        adoptableSnippet: built.adoptableSnippet,
      };
      setSideMessagesBySession((prev) => ({
        ...prev,
        [targetSid]: [...(prev[targetSid] ?? []), aMsg],
      }));
      setSideReplyingBySession((prev) => ({ ...prev, [targetSid]: false }));
    }, stillMotion ? 220 : 420);
    runningTimersRef.current.set(timerKey, timerId);
  };

  const handleAdoptSideSnippet = (snippet: string) => {
    if (!activeSession) return;
    if (activeSession.status === "draft") {
      patchDraft({
        requirements: launchDraft.requirements.trim()
          ? `${launchDraft.requirements.trim()}\n\n${snippet}`
          : snippet,
      });
      onToast("已将侧边对话结论带入主区写作要求（主对话历史未被旁支污染）。");
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 50);
      return;
    }
    setPreviewFilePath(null);
    setChatInputForActive((prev) => (prev.trim() ? `${prev.trim()}\n\n${snippet}` : snippet));
    onToast("已将侧边对话结论带入主对话输入框，确认后即可发出改稿。");
    window.setTimeout(() => chatTextareaRef.current?.focus(), 50);
  };

  const handlePromoteSideToSession = () => {
    if (!activeSession || sideMessages.length === 0) return;
    const firstUser = sideMessages.find((m) => m.role === "user")?.content ?? "旁支写作探索";
    const promotedTitle = `分支 · ${firstUser.slice(0, 14)}${firstUser.length > 14 ? "…" : ""}`;
    const converted: PreviewWritingMessage[] = sideMessages.map((m, idx) => ({
      id: `promoted_${Date.now()}_${idx}`,
      role: m.role,
      content: m.content,
      createdAtLabel: m.createdAtLabel,
    }));
    handleCreateNewSession({
      title: promotedTitle,
      initialMessages: converted,
    });
    setSideChatOpen(false);
    onToast(`已将侧边对话转为独立写作会话「${promotedTitle}」，原主会话未受影响。`);
  };

  /* ── Bring File Path into Active Input for Smooth Revision ── */
  const handleInsertFileForRevision = (file: PreviewWorkspaceFile) => {
    setFilesDrawerOpen(false);
    setPreviewFilePath(null);
    if (!activeSession) return;

    if (activeSession.status === "draft") {
      patchDraft({
        task_scope: "revision",
        seedDeliverablePath: file.path,
        requirements: launchDraft.requirements.trim()
          ? launchDraft.requirements
          : `请基于已有成稿 ${file.path} 进行定向修订，重点优化结构连贯性与精确读数核对，修改范围外内容保持不变。`,
      });
      onToast(`已将 ${file.path} 设为本次改稿前稿并切至「局部修改」。`);
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 60);
      return;
    }

    setChatAttachedForActive((prev) =>
      prev.includes(file.path) ? prev : [...prev, file.path],
    );
    setChatInputForActive((prev) => {
      if (prev.includes(file.path)) return prev;
      return prev.trim()
        ? `${prev}\n请结合 ${file.path} 继续修订：`
        : `请基于 ${file.path} 继续修改：`;
    });
    onToast(`已将 ${file.path} 带入当前写作会话输入框。`);
    window.setTimeout(() => chatTextareaRef.current?.focus(), 60);
  };

  const handleDownloadFile = (file: PreviewWorkspaceFile) => {
    if (!file.readable || !file.download_url.startsWith("/api/v1/companion/files/content?")) {
      onToast(`该文件暂不可在线下载（超过 64 MiB 上限），请直接从宿主机目录获取：${file.path}`);
      return;
    }
    onToast(`已触发原件下载：${file.path}（/api/v1/companion/files/content）`);
  };

  /* ── Paginated RM Assets Loading (Real appendWritingAssetsPage + mergeWritingAssetsInventory) ── */
  const handleLoadMoreAssets = () => {
    if (loadingMoreAssets || !inventory.has_more) return;
    const requestInventoryRevision = inventory.inventory_revision;
    const nextIdx = assetPageIndexRef.current + 1;
    const nextPage = data.assetPages[nextIdx];
    if (!nextPage) return;

    setLoadingMoreAssets(true);
    setAssetRevisionNotice(null);
    window.setTimeout(() => {
      if (nextPage.inventory_revision !== requestInventoryRevision) {
        setInventory((current) =>
          mergeWritingAssetsInventory(current, data.assetPages[0], false),
        );
        setAssetRevisionNotice(
          "后台资产库已有新版本，列表已重新对齐首页；你已选入的材料版本保持不变。",
        );
      } else {
        assetPageIndexRef.current = nextIdx;
        setInventory((current) =>
          appendWritingAssetsPage(current, nextPage, requestInventoryRevision),
        );
      }
      setLoadingMoreAssets(false);
    }, 200);
  };

  const handleSimulateAssetRevisionBump = () => {
    if (!data.bumpedAssetPage) return;
    assetPageIndexRef.current = 0;
    setInventory((current) =>
      mergeWritingAssetsInventory(current, data.bumpedAssetPage!, false),
    );
    setAssetRevisionNotice(
      `资产库已更新至 revision ${data.bumpedAssetPage.inventory_revision}（防跨版串拼已重置分页，已选 ${launchDraft.materials.length} 项材料版本原样保留）。`,
    );
  };

  const handleAddMaterial = (item: ResearchAssetsView["items"][number]) => {
    if (
      launchDraft.materials.some(
        (m) => m.version_ref === item.version_ref && m.role === materialRole,
      )
    ) {
      return;
    }
    if (launchDraft.materials.length >= 100) {
      setLaunchError("单次最多手动绑定 100 项材料版本。");
      return;
    }
    const next: SelectedWritingMaterial = {
      version_ref: item.version_ref,
      content_hash: item.content_hash,
      role: materialRole,
      name: writingMaterialLabel(item),
      version_number: item.version_number,
    };
    patchDraft({ materials: [...launchDraft.materials, next] });
  };

  /* ── Save External API Key to Safe Reusable Reference (Plaintext Key Never Persisted) ── */
  const provisionAndStoreCredential = async (
    taskModel: WritingTaskApiModel,
    rawKey: string,
    customLabel?: string,
  ): Promise<WritingTaskApiModel> => {
    const urlError = validateTaskEndpointUrl(taskModel.endpoint);
    if (urlError) throw new Error(urlError);
    if (!taskModel.model.trim()) throw new Error("请填写准确的外部模型名称。");
    if (!rawKey.trim()) throw new Error("请输入 API 密钥。");

    await new Promise((resolve) => window.setTimeout(resolve, 260));
    const isReplacing = /^writing-[a-f0-9]{32}$/.test(taskModel.api_key_ref);
    const ref = isReplacing ? taskModel.api_key_ref : generateSafeCredentialRef();
    const label =
      customLabel?.trim() ||
      data.savedCredentials.find((c) => c.api_key_ref === ref)?.label ||
      `${taskModel.model.trim()} · 已保存`;

    const savedRecord: SavedWritingCredentialRef = {
      api_key_ref: ref,
      label,
      endpoint: taskModel.endpoint.trim(),
      model: taskModel.model.trim(),
      protocol: taskModel.protocol,
      savedAtLabel: "刚刚",
      status: "active",
    };

    onUpdateData((prev) => {
      const exists = prev.savedCredentials.some((c) => c.api_key_ref === ref);
      return {
        ...prev,
        savedCredentials: exists
          ? prev.savedCredentials.map((c) => (c.api_key_ref === ref ? savedRecord : c))
          : [savedRecord, ...prev.savedCredentials],
      };
    });

    return {
      ...taskModel,
      endpoint: taskModel.endpoint.trim(),
      model: taskModel.model.trim(),
      api_key_ref: ref,
    };
  };

  const handleSaveNewApiCredentialOnly = async () => {
    if (savingApiKey || launchDraft.model.kind !== "task_api") return;
    setSavingApiKey(true);
    setLaunchError(null);
    setLaunchNotice(null);
    try {
      const bound = await provisionAndStoreCredential(
        launchDraft.model,
        newApiKeyPlaintext,
        newApiLabel,
      );
      patchDraft({ model: bound });
      setAddingNewApi(false);
      setNewApiLabel("");
      setLaunchNotice(
        `已通过独立凭据接口保存为可复用引用 ${bound.api_key_ref.slice(0, 14)}…；明文密钥已清除，后续新建写作会话可直接点选复用。`,
      );
      onToast("外部写作模型密钥已安全保存为可复用引用。");
    } catch (err) {
      setLaunchError(err instanceof Error ? err.message : "密钥保存未完成，请核对后重试。");
    } finally {
      setNewApiKeyPlaintext("");
      setSavingApiKey(false);
    }
  };

  /* ── Launch Writing Session (Startup Card -> Multi-Turn Codex Conversation) ── */
  const handleLaunchWriting = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!activeSession || activeSession.status !== "draft") return;

    const reqText = launchDraft.requirements.trim();
    if (!reqText) {
      setLaunchError("请先填写本次写作要求（例如读者、篇幅、重点结论与格式要求）。");
      return;
    }
    if (reqText.length > 12000) {
      setLaunchError("单次写作要求不能超过 12,000 字。");
      return;
    }
    const dirError = validateRelativeOutputDirectory(launchDraft.output_directory);
    if (dirError) {
      setLaunchError(dirError);
      setModelSectionOpen(true);
      return;
    }

    let resolvedModel = launchDraft.model;
    if (resolvedModel.kind === "configured_api") {
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(resolvedModel.config_ref.trim())) {
        setLaunchError("请填写合法的服务端预配置模型名称（仅限字母、数字、下划线或短横线）。");
        setModelSectionOpen(true);
        return;
      }
    } else if (resolvedModel.kind === "task_api") {
      if (addingNewApi || !resolvedModel.api_key_ref) {
        setSavingApiKey(true);
        try {
          resolvedModel = await provisionAndStoreCredential(
            resolvedModel,
            newApiKeyPlaintext,
            newApiLabel,
          );
          setAddingNewApi(false);
          setNewApiLabel("");
        } catch (err) {
          setLaunchError(
            err instanceof Error
              ? err.message
              : "凭据未确认保存，写作要求与已选材料已完整保留，请核对后重试。",
          );
          setModelSectionOpen(true);
          return;
        } finally {
          setNewApiKeyPlaintext("");
          setSavingApiKey(false);
        }
      }
    }

    const outDir = launchDraft.output_directory?.trim() || "deliverables";
    const modelLabel = describeWritingModelShort(resolvedModel, data.savedCredentials);
    const savedCred =
      resolvedModel.kind === "task_api"
        ? data.savedCredentials.find((c) => c.api_key_ref === resolvedModel.api_key_ref)
        : undefined;
    const willHitAuthError = savedCred?.status === "auth_failed";

    const docShort = WRITING_DOCUMENT_TYPE_META[launchDraft.document_type].shortLabel;
    const derivedTitle = `${docShort} · ${reqText.replace(/\s+/g, " ").slice(0, 18)}${
      reqText.length > 18 ? "…" : ""
    }`;

    const fullUserPrompt = launchDraft.seedDeliverablePath
      ? `基于已有前稿 ${launchDraft.seedDeliverablePath}：\n${reqText}`
      : reqText;

    const nowTime = new Date().toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });

    const userMsg: PreviewWritingMessage = {
      id: `wmsg_u_${Date.now()}`,
      role: "user",
      createdAtLabel: `今天 ${nowTime}`,
      content: fullUserPrompt,
      launchSummary: {
        documentType: launchDraft.document_type,
        includePresentation:
          launchDraft.document_type !== "presentation" && launchDraft.include_presentation,
        taskScope: launchDraft.task_scope,
        outputDirectory: outDir,
        modelLabel,
        snapshotLabel: `${data.latestResearchLabel}（${data.latestPointerCount} 项只读版本指针）`,
        materials: launchDraft.materials.map((m) => ({
          role: m.role,
          name: m.name,
          versionNumber: m.version_number,
        })),
        seedDeliverablePath: launchDraft.seedDeliverablePath,
      },
    };

    const targetSessionId = activeSession.sessionId;
    const chosenDocType = launchDraft.document_type;
    const chosenIncludePpt =
      launchDraft.document_type !== "presentation" && launchDraft.include_presentation;
    const chosenScope = launchDraft.task_scope;
    const chosenMaterials = [...launchDraft.materials];

    onUpdateData((prev) => ({
      ...prev,
      sessions: prev.sessions.map((s) =>
        s.sessionId !== targetSessionId
          ? s
          : {
              ...s,
              title: derivedTitle,
              status: "running",
              documentType: chosenDocType,
              includePresentation: chosenIncludePpt,
              taskScope: chosenScope,
              outputDirectory: outDir,
              model: resolvedModel,
              modelLabel,
              snapshot: {
                snapshotRef: `wsnap_t0_${Date.now().toString(36).slice(-4)}`,
                observedAtLabel: prev.latestResearchLabel,
                cycleSummary: prev.latestCycleSummary,
                questionCount: prev.latestQuestionCount,
                pointerCount: prev.latestPointerCount,
                isLatest: true,
                refreshCount: 0,
              },
              selectedMaterials: chosenMaterials,
              messages: [userMsg],
              updatedAtLabel: "刚刚",
            },
      ),
    }));

    const nextDraft: WritingLaunchDraft = {
      ...INITIAL_WRITING_LAUNCH_DRAFT,
      model: resolvedModel,
    };
    setLaunchDraft(nextDraft);
    clearScopedWritingDraft(data.scopeRef);
    setLaunchError(null);
    setLaunchNotice(null);

    const timerId = window.setTimeout(() => {
      runningTimersRef.current.delete(targetSessionId);
      const doneTime = new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });

      if (willHitAuthError && resolvedModel.kind === "task_api") {
        const failMsg: PreviewWritingMessage = {
          id: `wmsg_err_${Date.now()}`,
          role: "assistant",
          createdAtLabel: `今天 ${doneTime}`,
          content: `调用外部写作模型 \`${resolvedModel.model}\` 时返回 **HTTP 401 鉴权失败**（\`authentication_failed\`）。我未改用默认模型代写，已完整保留你的写作要求与前稿设置；请在顶栏或下方卡片原地更新密钥后直接继续。`,
          authError: {
            httpStatus: 401,
            apiKeyRef: resolvedModel.api_key_ref,
            endpoint: resolvedModel.endpoint,
            model: resolvedModel.model,
            protocol: resolvedModel.protocol,
            detail: "所选已保存引用当前处于失效状态，原地更新密钥后即可立即续写。",
          },
        };
        onUpdateData((prev) => ({
          ...prev,
          sessions: prev.sessions.map((s) =>
            s.sessionId !== targetSessionId
              ? s
              : {
                  ...s,
                  status: "auth_error",
                  messages: [...s.messages, failMsg],
                  updatedAtLabel: "刚刚",
                },
          ),
        }));
        onToast("外部写作模型返回 401 鉴权失败，已保留现场并支持原地更新密钥。");
        return;
      }

      const ext = chosenDocType === "paper" ? "tex" : "md";
      const fileSlug = `${chosenDocType}-${Date.now().toString(36).slice(-4)}.${ext}`;
      const generatedPath = `${outDir.replace(/\/+$/, "")}/${fileSlug}`;
      const newSha = `${Date.now().toString(16)}${"a1b2c3d4e5f6".repeat(6)}`.slice(0, 64);
      const generatedText = [
        `# ${derivedTitle}`,
        "",
        `> 生成模型：${modelLabel} · 输出位置：\`${generatedPath}\``,
        "",
        "## 本轮写作摘要",
        "",
        `已按你的要求完成 **${WRITING_DOCUMENT_TYPE_META[chosenDocType].label}（${WRITING_TASK_SCOPE_META[chosenScope].label}）**，核心定量读数与已接纳交卷原件保持一致（Macro F1 \`0.7420 → 0.7840\`，\`+0.0420\`，跨种子标准差 \`0.0010\`）。`,
        "",
        "## 原始需求回溯",
        "",
        reqText,
      ].join("\n");

      const newFile: PreviewWorkspaceFile = {
        workspace_ref: "init_ws_01j9k0",
        path: generatedPath,
        sha256: newSha,
        bytes: new TextEncoder().encode(generatedText).length,
        readable: true,
        download_url: `/api/v1/companion/files/content?scope_ref=${encodeURIComponent(
          data.scopeRef ?? "",
        )}&workspace_ref=init_ws_01j9k0&path=${encodeURIComponent(
          generatedPath,
        )}&sha256=${newSha}`,
        mediaType: ext === "tex" ? "application/x-tex" : "text/markdown",
        description: `刚由「${derivedTitle}」生成的初稿`,
        previewText: generatedText,
      };

      const replyMsg: PreviewWritingMessage = {
        id: `wmsg_a_${Date.now()}`,
        role: "assistant",
        createdAtLabel: `今天 ${doneTime}`,
        content: [
          `已按 T0 轻快照按需读取研究记录，并将初稿保存至共享写作文件夹：`,
          "",
          `- **主交付文件**：\`${generatedPath}\`${
            chosenIncludePpt
              ? `\n- **配套演示文稿**：已同步排布 12 页配套讲稿结构（沿用当前精确指标表）`
              : ""
          }`,
          "",
          "接下来无需重新填表，直接点击成稿预览或就在下方对话框里逐段打磨即可；如需临时查资料或试写某段，可点右上角 **侧边对话（`/side`）**，不污染主线历史。",
        ].join("\n"),
        referencedPaths: [generatedPath],
      };

      onUpdateData((prev) => ({
        ...prev,
        files: [newFile, ...prev.files.filter((f) => f.path !== generatedPath)],
        sessions: prev.sessions.map((s) =>
          s.sessionId !== targetSessionId
            ? s
            : {
                ...s,
                status: "idle",
                messages: [...s.messages, replyMsg],
                updatedAtLabel: "刚刚",
              },
        ),
      }));
      onToast(`写作会话「${derivedTitle}」已完成首轮成稿并写入 ${generatedPath}。`);
    }, stillMotion ? 450 : 950);

    runningTimersRef.current.set(targetSessionId, timerId);
  };

  /* ── Multi-Turn Continuous Revision Send (also supports native `/side ...` or `/btw ...` shortcut!) ── */
  const handleSendRevisionTurn = (event: React.FormEvent, overridePrompt?: string) => {
    event.preventDefault();
    if (!activeSession || activeSession.status === "draft") return;

    const text = (overridePrompt ?? chatInput).trim();
    if (!text) return;

    // Native Codex-style `/side` or `/btw` command shortcut redirects seamlessly to Side Chat without polluting main thread!
    const sideMatch = /^\/(side|btw)(?:\s+([\s\S]*))?$/i.exec(text);
    if (sideMatch && !overridePrompt) {
      const sideQuery = (sideMatch[2] ?? "").trim();
      setChatInputForActive("");
      setSideChatOpen(true);
      if (sideQuery) {
        sendSideQuestion(sideQuery);
      } else {
        window.setTimeout(() => sideTextareaRef.current?.focus(), 60);
      }
      return;
    }

    if (activeSession.status === "running") return;

    const targetSessionId = activeSession.sessionId;
    const attachedSnapshot = [...chatAttachedPaths];
    const displayContent =
      attachedSnapshot.length > 0 && !overridePrompt
        ? `${text}\n\n[关联成稿：${attachedSnapshot.join("、")}]`
        : text;

    const nowTime = new Date().toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });

    const userMsg: PreviewWritingMessage = {
      id: `wmsg_u_${Date.now()}`,
      role: "user",
      createdAtLabel: `今天 ${nowTime}`,
      content: displayContent,
    };

    if (!overridePrompt) {
      setChatInputForActive("");
      setChatAttachedForActive([]);
    }

    const activeModel = activeSession.model;
    const credStatus =
      activeModel.kind === "task_api"
        ? data.savedCredentials.find((c) => c.api_key_ref === activeModel.api_key_ref)?.status
        : "active";

    onUpdateData((prev) => ({
      ...prev,
      sessions: prev.sessions.map((s) =>
        s.sessionId !== targetSessionId
          ? s
          : {
              ...s,
              status: "running",
              messages: [...s.messages, userMsg],
              updatedAtLabel: "刚刚",
            },
      ),
    }));

    const timerId = window.setTimeout(() => {
      runningTimersRef.current.delete(targetSessionId);
      const doneTime = new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });

      if (credStatus === "auth_failed" && activeModel.kind === "task_api") {
        const failMsg: PreviewWritingMessage = {
          id: `wmsg_err_${Date.now()}`,
          role: "assistant",
          createdAtLabel: `今天 ${doneTime}`,
          content: `外部模型 \`${activeModel.model}\` 仍返回 **HTTP 401 鉴权失败**，请先原地更新绑定密钥后再继续发送。`,
          authError: {
            httpStatus: 401,
            apiKeyRef: activeModel.api_key_ref,
            endpoint: activeModel.endpoint,
            model: activeModel.model,
            protocol: activeModel.protocol,
            detail: "原地更新密钥后将保持同一会话与前稿上下文继续完成修改。",
          },
        };
        onUpdateData((prev) => ({
          ...prev,
          sessions: prev.sessions.map((s) =>
            s.sessionId !== targetSessionId
              ? s
              : {
                  ...s,
                  status: "auth_error",
                  messages: [...s.messages, failMsg],
                  updatedAtLabel: "刚刚",
                },
          ),
        }));
        return;
      }

      const targetPath =
        attachedSnapshot[0] ??
        (activeSession.documentType === "paper"
          ? "deliverables/paper-ieee-tnsre/main.tex"
          : "deliverables/sleep-eeg-report-v2.md");

      const replyMsg: PreviewWritingMessage = {
        id: `wmsg_a_${Date.now()}`,
        role: "assistant",
        createdAtLabel: `今天 ${doneTime}`,
        content: [
          `已按你的修改意见原地更新 \`${targetPath}\`（保持未改动章节不动，全部精确数值尾零已复核）：`,
          "",
          `- **改动落点**：针对「${text.slice(0, 48)}${text.length > 48 ? "…" : ""}」完成定向修订与措辞收紧；`,
          `- **引用一致性**：沿用当前基准快照（\`${activeSession.snapshot.snapshotRef}\`）中的研究证据，未引入未经核实的新数字。`,
        ].join("\n"),
        referencedPaths: [targetPath],
      };

      onUpdateData((prev) => ({
        ...prev,
        sessions: prev.sessions.map((s) =>
          s.sessionId !== targetSessionId
            ? s
            : {
                ...s,
                status: "idle",
                messages: [...s.messages, replyMsg],
                updatedAtLabel: "刚刚",
              },
        ),
      }));
    }, stillMotion ? 350 : 750);

    runningTimersRef.current.set(targetSessionId, timerId);
  };

  /* ── Top Bar Action: Refresh Lightweight T0 Snapshot (Ticket 2 Seam) ── */
  const handleRefreshSnapshot = () => {
    if (!activeSession) return;
    const nowTime = new Date().toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    const nextRef = `wsnap_t${activeSession.snapshot.refreshCount + 1}_${Date.now()
      .toString(36)
      .slice(-4)}`;

    const noticeMsg: PreviewWritingMessage = {
      id: `wmsg_snap_${Date.now()}`,
      role: "system_notice",
      createdAtLabel: `今天 ${nowTime}`,
      content: `已手动将本会话的写作基准快照刷新至最新研究进度（${data.latestResearchLabel} · ${data.latestPointerCount} 项只读版本指针，按需取用、不复制全量文件）。`,
    };

    onUpdateData((prev) => ({
      ...prev,
      sessions: prev.sessions.map((s) =>
        s.sessionId !== activeSession.sessionId
          ? s
          : {
              ...s,
              snapshot: {
                snapshotRef: nextRef,
                observedAtLabel: prev.latestResearchLabel,
                cycleSummary: prev.latestCycleSummary,
                questionCount: prev.latestQuestionCount,
                pointerCount: prev.latestPointerCount,
                isLatest: true,
                refreshCount: s.snapshot.refreshCount + 1,
              },
              messages:
                s.status === "draft" ? s.messages : [...s.messages, noticeMsg],
            },
      ),
    }));
    setSnapshotPopoverOpen(false);
    onToast("已将当前写作会话的基准快照刷新到最新研究进度。");
  };

  /* ── Top Bar / Inline Card Action: In-Place Re-Key Recovery ── */
  const handleInPlaceRekey = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!activeSession || activeSession.model.kind !== "task_api" || !rekeyPlaintext.trim()) {
      return;
    }
    setRekeySaving(true);
    try {
      const updated = await provisionAndStoreCredential(
        activeSession.model,
        rekeyPlaintext,
      );
      const nowTime = new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      const resolvedNotice: PreviewWritingMessage = {
        id: `wmsg_rekey_${Date.now()}`,
        role: "system_notice",
        createdAtLabel: `今天 ${nowTime}`,
        content: `已原地更新绑定引用 ${updated.api_key_ref.slice(0, 14)}… 的 API 密钥（明文已清除，未进入对话记录）；现在可以直接继续本次写作。`,
      };
      onUpdateData((prev) => ({
        ...prev,
        sessions: prev.sessions.map((s) =>
          s.sessionId !== activeSession.sessionId
            ? s
            : {
                ...s,
                status: s.status === "auth_error" ? "idle" : s.status,
                model: updated,
                messages: [
                  ...s.messages.map((m) =>
                    m.authError ? { ...m, authError: { ...m.authError, resolved: true } } : m,
                  ),
                  resolvedNotice,
                ],
                updatedAtLabel: "刚刚",
              },
        ),
      }));
      setRekeyPopoverOpen(false);
      onToast("密钥已原地更新，原会话与上下文保持不变，可立即继续写作。");
    } finally {
      setRekeyPlaintext("");
      setRekeySaving(false);
    }
  };

  /* ── Empty State: No Active Quest Selected ── */
  if (!data.questRef) {
    return (
      <section
        aria-label="P4 写作工作台（未选定研究项目）"
        data-testid="p4-writing-no-quest"
        className="flex flex-1 min-h-0 flex-col gap-2.5 overflow-hidden"
      >
        <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-2.5 shadow-mr-card">
          <div className="flex items-center gap-2">
            <FilePenLine className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <h2 className="m-0 text-[15px] font-semibold text-mr-ink">写作工作台</h2>
            <Badge tone="neutral">未选定研究项目</Badge>
          </div>
          <span className="text-[12px] text-mr-ink-muted">
            与「研究助手」共用同一项目持久化文件夹 · 多 Codex 会话并行
          </span>
        </header>

        <div className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-white/85 p-8 text-center">
          <div className="max-w-[480px] space-y-3.5">
            <span className="mx-auto inline-flex h-12 w-12 items-center justify-center rounded-full bg-mr-accent-soft text-mr-accent-fg-soft">
              <FilePenLine className="h-6 w-6" aria-hidden="true" />
            </span>
            <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
              先选择或创建一个研究项目，再开启全幅宽屏写作
            </h3>
            <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
              写作会话需要绑定具体研究项目，才能按轻快照读取该项目的文献、指标与研究笔记，并将论文、报告与 PPT 成稿隔离保存在项目持久化文件夹中。
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
              <Button variant="primary" size="sm" onClick={onJumpToHome}>
                <span>前往主页选择或新建项目</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
              {onLaunchDemoQuest ? (
                <Button variant="outline" size="sm" onClick={onLaunchDemoQuest}>
                  <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>载入示例研究体验写作</span>
                </Button>
              ) : null}
            </div>
          </div>
        </div>
      </section>
    );
  }

  const runningCount = data.sessions.filter((s) => s.status === "running").length;
  const ActiveDocIcon = activeSession ? DOC_TYPE_ICONS[activeSession.documentType] : FilePenLine;

  return (
    <section
      aria-label="P4 写作工作台"
      data-testid="p4-writing-studio"
      className="flex flex-1 min-h-0 flex-col overflow-hidden rounded-[18px] border border-mr-border bg-white shadow-mr-card"
    >
      {/* ── Unified Ultra-Light Top Strip: [Session Dropdown + New + Files Drawer] | [T0 Snapshot + Model/Re-key + /side Toggle] ── */}
      <header
        data-testid="p4-top-status-strip"
        className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2"
      >
        {/* Left Cluster: Session Switcher Dropdown + New Session + Shared Folder Deliverables Drawer */}
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {activeSession ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  data-testid="p4-session-switcher"
                  className="inline-flex h-8 max-w-[320px] items-center gap-2 rounded-[10px] border border-mr-border bg-white px-2.5 text-[13px] font-semibold text-mr-ink hover:border-mr-accent-border hover:bg-mr-accent-soft/30 transition-colors cursor-pointer"
                >
                  <ActiveDocIcon
                    className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                    aria-hidden="true"
                  />
                  <span className="truncate">{activeSession.title}</span>
                  <SessionStatusDot status={activeSession.status} stillMotion={stillMotion} />
                  <ChevronDown className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-[340px]">
                <DropdownMenuLabel className="flex items-center justify-between gap-2">
                  <span>写作会话切换（共 {data.sessions.length} 个）</span>
                  {runningCount > 0 ? (
                    <Badge tone="running" className="mr-tabular">
                      {runningCount} 并行中
                    </Badge>
                  ) : null}
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                {data.sessions.map((session) => {
                  const isCurrent = session.sessionId === activeSession.sessionId;
                  const DocIcon = DOC_TYPE_ICONS[session.documentType];
                  return (
                    <DropdownMenuItem
                      key={session.sessionId}
                      data-testid={`p4-session-item-${session.sessionId}`}
                      onSelect={() => {
                        setActiveSessionId(session.sessionId);
                        setPreviewFilePath(null);
                        setSnapshotPopoverOpen(false);
                        setRekeyPopoverOpen(false);
                      }}
                      className={cn(
                        "flex items-start justify-between gap-2 py-2",
                        isCurrent && "bg-mr-accent-soft/75",
                      )}
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-1.5">
                          <DocIcon
                            className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                            aria-hidden="true"
                          />
                          <span className="text-[13px] font-semibold text-mr-ink truncate">
                            {session.title}
                          </span>
                          <SessionStatusDot status={session.status} stillMotion={stillMotion} />
                        </div>
                        <div className="text-[12px] text-mr-ink-muted truncate">
                          {WRITING_DOCUMENT_TYPE_META[session.documentType].shortLabel}
                          {session.includePresentation ? "+PPT" : ""} · {session.modelLabel} ·{" "}
                          {session.updatedAtLabel}
                        </div>
                      </div>
                      {isCurrent ? (
                        <Check
                          className="mt-0.5 h-4 w-4 text-mr-accent-fg-soft shrink-0"
                          aria-hidden="true"
                        />
                      ) : null}
                    </DropdownMenuItem>
                  );
                })}
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  data-testid="p4-dropdown-new-session-btn"
                  onSelect={() => handleCreateNewSession()}
                  className="gap-2 font-semibold text-mr-accent-fg-soft"
                >
                  <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>新建写作会话</span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}

          <Button
            size="sm"
            variant="outline"
            data-testid="p4-new-session-btn"
            onClick={() => handleCreateNewSession()}
            className="h-8 px-2.5 text-[12px] shrink-0"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>新建</span>
          </Button>

          <Button
            size="sm"
            variant={filesDrawerOpen ? "secondary" : "outline"}
            data-testid="p4-files-drawer-btn"
            onClick={() => setFilesDrawerOpen(true)}
            className="h-8 px-2.5 text-[12px] gap-1.5 shrink-0"
          >
            <FolderOpen className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
            <span>成稿文件</span>
            <span className="rounded-full bg-mr-accent-soft px-1.5 py-0 font-mono text-[12px] font-semibold text-mr-accent-fg-soft mr-tabular">
              {totalDeliverablesCount}
            </span>
          </Button>

          {activeSession?.status === "running" ? (
            <Badge tone="running" className="shrink-0 gap-1">
              <Loader2
                className={cn("h-3 w-3", !stillMotion && "animate-spin")}
                aria-hidden="true"
              />
              <span>执笔中</span>
            </Badge>
          ) : null}
        </div>

        {/* Right Cluster: T0 Snapshot + Current Model / In-Place Re-key + On-Demand /side Toggle */}
        {activeSession ? (
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <button
              type="button"
              data-testid="p4-snapshot-chip"
              aria-expanded={snapshotPopoverOpen}
              onClick={() => {
                setSnapshotPopoverOpen((prev) => !prev);
                setRekeyPopoverOpen(false);
              }}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer",
                activeSession.snapshot.isLatest
                  ? "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle"
                  : "border-mr-caution-border bg-mr-caution-bg/70 text-mr-caution-fg hover:bg-mr-caution-bg",
              )}
            >
              <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[180px]">
                快照：{activeSession.snapshot.isLatest ? "已同步最新" : "有新研究进展"}
              </span>
              <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            </button>

            <button
              type="button"
              data-testid="p4-model-rekey-btn"
              aria-expanded={rekeyPopoverOpen}
              onClick={() => {
                setRekeyPopoverOpen((prev) => !prev);
                setSnapshotPopoverOpen(false);
              }}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer",
                activeSession.status === "auth_error"
                  ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg font-semibold"
                  : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
              )}
            >
              <KeyRound className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[175px]">
                {activeSession.status === "auth_error"
                  ? "密钥失效 · 原地更新"
                  : activeSession.modelLabel}
              </span>
            </button>

            <button
              type="button"
              data-testid="p4-side-chat-toggle"
              aria-pressed={sideChatOpen}
              onClick={() => {
                setSideChatOpen((prev) => {
                  const next = !prev;
                  if (next) {
                    window.setTimeout(() => sideTextareaRef.current?.focus(), 60);
                  }
                  return next;
                });
              }}
              title="按需拉出轻量侧边对话（/side）：主线写稿不被打断，旁支随口查证/试写不污染主上下文"
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-semibold transition-colors cursor-pointer",
                sideChatOpen
                  ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft shadow-[0_1px_4px_rgba(75,68,196,0.12)]"
                  : "border-mr-border bg-white text-mr-ink hover:border-mr-accent-border hover:bg-mr-accent-soft/45 hover:text-mr-accent-fg-soft",
              )}
            >
              <MessagesSquare className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>侧边对话</span>
              <code className="font-mono text-[12px] opacity-80">/side</code>
              {sideMessages.length > 0 ? (
                <span className="rounded-full bg-[#4B44C4] px-1.5 font-mono text-[12px] text-white mr-tabular">
                  {sideMessages.length}
                </span>
              ) : null}
            </button>
          </div>
        ) : null}
      </header>

      {/* Collapsible Top Popover 1: Lightweight T0 Research Snapshot Manifest + Refresh */}
      {activeSession && snapshotPopoverOpen ? (
        <div
          data-testid="p4-snapshot-panel"
          className="shrink-0 border-b border-mr-divider bg-mr-accent-soft/25 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-[12px]"
        >
          <div className="space-y-1 min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-mr-ink">
                写作基准快照（轻量指针清单 · 不预拷贝全量文件）
              </span>
              <Badge tone={activeSession.snapshot.isLatest ? "committed" : "caution"}>
                {activeSession.snapshot.isLatest ? "已是最新进度" : "落后于当前研究进展"}
              </Badge>
            </div>
            <div className="text-mr-ink-secondary">
              基准时刻：<strong>{activeSession.snapshot.observedAtLabel}</strong> ·{" "}
              {activeSession.snapshot.cycleSummary} · 锁定{" "}
              <strong className="font-mono mr-tabular">
                {activeSession.snapshot.pointerCount}
              </strong>{" "}
              项只读版本指针与防 GC 引用（由助手写作时按需只读取用）。
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <Button
              size="sm"
              variant={activeSession.snapshot.isLatest ? "outline" : "primary"}
              data-testid="p4-refresh-snapshot-btn"
              onClick={handleRefreshSnapshot}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {activeSession.snapshot.isLatest
                  ? "重新核对最新进度"
                  : "刷新快照到最新研究进度"}
              </span>
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setSnapshotPopoverOpen(false)}
              aria-label="收起快照详情"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        </div>
      ) : null}

      {/* Collapsible Top Popover 2: Active Model Info & In-Place API Key Update */}
      {activeSession && rekeyPopoverOpen ? (
        <div
          data-testid="p4-rekey-panel"
          className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/80 px-4 py-3 text-[12px] space-y-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="space-y-0.5">
              <div className="font-semibold text-mr-ink">
                当前会话写作模型：{activeSession.modelLabel}
              </div>
              <div className="text-mr-ink-muted">
                输出子目录：
                <code className="font-mono text-mr-ink">
                  {activeSession.outputDirectory}/
                </code>
                {data.workspacePath ? (
                  <>
                    {" "}· 共享目录：<code className="font-mono">{data.workspacePath}</code>
                  </>
                ) : null}
              </div>
            </div>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setRekeyPlaintext("");
                setRekeyPopoverOpen(false);
              }}
              aria-label="关闭模型面板"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>

          {activeSession.model.kind === "task_api" ? (
            <form
              onSubmit={(e) => void handleInPlaceRekey(e)}
              className="flex flex-wrap items-end gap-2 rounded-[12px] border border-mr-border bg-white p-3"
            >
              <div className="flex-1 min-w-[240px] space-y-1">
                <label className="block text-[12px] font-medium text-mr-ink">
                  原地更新绑定引用的 API 密钥（引用保持{" "}
                  <code className="font-mono text-mr-accent-fg-soft">
                    {activeSession.model.api_key_ref.slice(0, 16)}…
                  </code>{" "}
                  不变，不中断当前对话）
                </label>
                <Input
                  type="password"
                  autoComplete="new-password"
                  value={rekeyPlaintext}
                  onChange={(e) => setRekeyPlaintext(e.target.value)}
                  placeholder="粘贴新的 API Key（独立保存换引用，绝不进入聊天 Prompt 或草稿）"
                  data-testid="p4-rekey-input"
                />
              </div>
              <Button
                type="submit"
                size="sm"
                variant="primary"
                disabled={!rekeyPlaintext.trim() || rekeySaving}
                data-testid="p4-rekey-submit-btn"
              >
                {rekeySaving ? "正在保存…" : "更新密钥并恢复"}
              </Button>
            </form>
          ) : (
            <p className="m-0 text-mr-ink-secondary">
              {activeSession.model.kind === "current"
                ? "当前会话使用默认 Codex 助手模型，无需额外外部 API 密钥。如需使用外部写作 API，可点击顶栏「+ 新建」切换外部模型。"
                : `当前会话使用服务端预配置模型引用 ${activeSession.model.config_ref}（凭据由服务端环境变量托管）。`}
            </p>
          )}
        </div>
      ) : null}

      {/* ── Main Full-Width Body + Optional On-Demand Right `/side` Panel ── */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Primary Full-Width Canvas */}
        <div
          data-testid="p4-main-canvas"
          className="flex flex-1 min-w-0 min-h-0 flex-col bg-white overflow-hidden"
        >
          {previewFile ? (
            <WritingFilePreviewPane
              file={previewFile}
              workspacePath={data.workspacePath}
              onClose={() => setPreviewFilePath(null)}
              onDownload={handleDownloadFile}
              onInsertForRevision={handleInsertFileForRevision}
              onToast={onToast}
            />
          ) : activeSession?.status === "draft" ? (
            /* ── View A: Lightweight Launch Card for a Brand-New Blank Writing Session ── */
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll px-6 py-5">
              <form
                onSubmit={(e) => void handleLaunchWriting(e)}
                data-testid="p4-launch-card"
                className="mx-auto max-w-[880px] space-y-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-mr-accent-soft text-mr-accent-fg-soft">
                      <MetaTrace variant="assistant" className="h-5 w-5" />
                    </span>
                    <div>
                      <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
                        开写启动卡 · 开启一段新的写作会话
                      </h3>
                      <p className="m-0 text-[12.5px] text-mr-ink-secondary">
                        提交后启动卡自动收起，全程进入全幅宽屏多轮改稿对话；写作途中随时可点右上角「侧边对话（`/side`）」查证细节不污染主线。
                      </p>
                    </div>
                  </div>
                  <Badge tone="neutral" className="shrink-0">
                    草稿按项目自动暂存（不含密钥）
                  </Badge>
                </div>

                {/* Block 1: Document Type, Presentation Add-on, Task Scope */}
                <section className="rounded-[16px] border border-mr-border bg-mr-surface-subtle/40 p-4 space-y-3.5">
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                    {(["report", "paper", "presentation"] as const).map((docType) => {
                      const meta = WRITING_DOCUMENT_TYPE_META[docType];
                      const Icon = DOC_TYPE_ICONS[docType];
                      const selected = launchDraft.document_type === docType;
                      return (
                        <button
                          key={docType}
                          type="button"
                          data-testid={`p4-doctype-${docType}`}
                          aria-pressed={selected}
                          onClick={() =>
                            patchDraft({
                              document_type: docType,
                              ...(docType === "presentation"
                                ? { include_presentation: false }
                                : {}),
                            })
                          }
                          className={cn(
                            "rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                            selected
                              ? "border-mr-accent bg-mr-accent-soft/65 shadow-[0_2px_10px_rgba(75,68,196,0.08)]"
                              : "border-mr-border bg-white hover:bg-mr-surface-subtle",
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-mr-ink">
                              <Icon
                                className={cn(
                                  "h-4 w-4",
                                  selected ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                                )}
                                aria-hidden="true"
                              />
                              <span>{meta.label}</span>
                            </span>
                            {selected ? (
                              <Check
                                className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                                aria-hidden="true"
                              />
                            ) : null}
                          </div>
                          <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-secondary">
                            {meta.hint}
                          </p>
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-mr-divider/80">
                    <div
                      className="flex flex-wrap items-center gap-1.5"
                      role="group"
                      aria-label="工作范围"
                    >
                      <span className="text-[12px] font-medium text-mr-ink-secondary mr-1">
                        工作范围：
                      </span>
                      {(["full_document", "outline", "revision"] as const).map((scope) => {
                        const selected = launchDraft.task_scope === scope;
                        return (
                          <button
                            key={scope}
                            type="button"
                            data-testid={`p4-scope-${scope}`}
                            aria-pressed={selected}
                            onClick={() => patchDraft({ task_scope: scope })}
                            className={cn(
                              "rounded-[9px] border px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors",
                              selected
                                ? "border-mr-navy bg-mr-navy text-white"
                                : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                            )}
                          >
                            {WRITING_TASK_SCOPE_META[scope].label}
                          </button>
                        );
                      })}
                    </div>

                    {launchDraft.document_type !== "presentation" ? (
                      <label className="inline-flex items-center gap-2 text-[13px] font-medium text-mr-ink cursor-pointer select-none">
                        <input
                          type="checkbox"
                          data-testid="p4-include-ppt-checkbox"
                          checked={launchDraft.include_presentation}
                          onChange={(e) =>
                            patchDraft({ include_presentation: e.target.checked })
                          }
                          className="h-4 w-4 rounded border-mr-border accent-[#4B44C4]"
                        />
                        <span>同时制作配套 PPT</span>
                      </label>
                    ) : null}
                  </div>

                  {launchDraft.seedDeliverablePath ? (
                    <div
                      data-testid="p4-seed-deliverable-pill"
                      className="flex items-center justify-between gap-2 rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/50 px-3 py-1.5 text-[12px]"
                    >
                      <span className="truncate text-mr-ink">
                        已指定共享目录前稿：
                        <code className="font-mono font-semibold text-mr-accent-fg-soft ml-1">
                          {launchDraft.seedDeliverablePath}
                        </code>
                      </span>
                      <button
                        type="button"
                        onClick={() => patchDraft({ seedDeliverablePath: null })}
                        aria-label="移除指定前稿"
                        className="rounded-full p-0.5 text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer shrink-0"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  ) : null}
                </section>

                {/* Block 2: Writing Requirements */}
                <section className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label
                      htmlFor="p4-writing-requirements"
                      className="text-[13.5px] font-semibold text-mr-ink"
                    >
                      写作要求
                    </label>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {QUICK_STARTER_PROMPTS.map((tpl) => (
                        <button
                          key={tpl.label}
                          type="button"
                          onClick={() =>
                            patchDraft({
                              document_type: tpl.docType,
                              include_presentation: tpl.includePpt,
                              task_scope: tpl.scope,
                              requirements: tpl.text,
                            })
                          }
                          className="rounded-full border border-mr-border bg-white px-2.5 py-0.5 text-[12px] text-mr-ink-secondary hover:border-mr-accent-border hover:bg-mr-accent-soft/45 hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
                        >
                          {tpl.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <Textarea
                    ref={launchReqTextareaRef}
                    id="p4-writing-requirements"
                    data-testid="p4-requirements-textarea"
                    rows={5}
                    maxLength={12000}
                    value={launchDraft.requirements}
                    onChange={(e) => patchDraft({ requirements: e.target.value })}
                    placeholder="说明要交付什么内容、给谁阅读、语言与篇幅、希望突出的科学发现，以及需要保留哪些适用边界或负结果……"
                    className="text-[13.5px] leading-[1.65]"
                  />
                  <div className="flex items-center justify-between text-[12px] text-mr-ink-muted mr-tabular">
                    <span>提交后将作为本写作会话的首轮指令发出，随后可直接多轮对话连续改稿。</span>
                    <span>{launchDraft.requirements.length.toLocaleString()} / 12,000 字</span>
                  </div>
                </section>

                {/* Block 3: Collapsible Optional Materials & Templates Picker */}
                <section className="rounded-[14px] border border-mr-border bg-white overflow-hidden">
                  <button
                    type="button"
                    data-testid="p4-materials-fold-toggle"
                    aria-expanded={materialsSectionOpen}
                    onClick={() => setMaterialsSectionOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left hover:bg-mr-surface-subtle/60 cursor-pointer transition-colors"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <Layers
                        className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="text-[13px] font-semibold text-mr-ink">
                        挂载模板或指定资产版本（可选）
                      </span>
                      {launchDraft.materials.length > 0 ? (
                        <Badge tone="accent" className="mr-tabular">
                          已选 {launchDraft.materials.length} 项
                        </Badge>
                      ) : (
                        <span className="text-[12px] text-mr-ink-muted truncate">
                          不选也能写 · 助手按 T0 轻快照自动按需取材
                        </span>
                      )}
                    </div>
                    {materialsSectionOpen ? (
                      <ChevronDown
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronRight
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    )}
                  </button>

                  {materialsSectionOpen ? (
                    <div className="border-t border-mr-divider p-4 space-y-3 bg-mr-surface-subtle/30">
                      <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
                        需要指定期刊模板、PPT 母版、前稿、审稿意见或模板依赖（字体/书目/图表）时，从当前项目已接纳资产库勾选精确版本。
                      </p>

                      {inventory.total_count === 0 ? (
                        <div
                          data-testid="p4-zero-assets-notice"
                          className="rounded-[12px] border border-dashed border-mr-border bg-white p-3.5 text-[12.5px] text-mr-ink-secondary"
                        >
                          当前项目资产库暂无已接纳版本（0 资产空态）。无需手选材料，直接点击下方「开始写作」即可——助手会自动读取本项目目标、问题定义与已有笔记。
                        </div>
                      ) : (
                        <>
                          <div className="flex flex-wrap items-end gap-2">
                            <label className="space-y-1 min-w-[180px]">
                              <span className="block text-[12px] font-medium text-mr-ink-secondary">
                                材料用途（6 类）
                              </span>
                              <select
                                value={materialRole}
                                data-testid="p4-material-role-select"
                                onChange={(e) =>
                                  setMaterialRole(
                                    e.target.value as CompanionWritingMaterial["role"],
                                  )
                                }
                                className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[12.5px] text-mr-ink"
                              >
                                {(
                                  Object.entries(WRITING_MATERIAL_ROLE_META) as Array<
                                    [
                                      CompanionWritingMaterial["role"],
                                      { label: string; group: "content" | "template" },
                                    ]
                                  >
                                ).map(([role, meta]) => (
                                  <option key={role} value={role}>
                                    {meta.label}
                                  </option>
                                ))}
                              </select>
                            </label>

                            <label className="space-y-1 flex-1 min-w-[200px]">
                              <span className="block text-[12px] font-medium text-mr-ink-secondary">
                                筛选已加载资产
                              </span>
                              <Input
                                value={assetSearch}
                                onChange={(e) => setAssetSearch(e.target.value)}
                                placeholder="按文件名或路径过滤…"
                                className="h-9 bg-white text-[12.5px]"
                              />
                            </label>

                            {data.bumpedAssetPage ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                data-testid="p4-sim-asset-bump-btn"
                                onClick={handleSimulateAssetRevisionBump}
                                title="验证后台资产库变版时分页重置且已选版本不丢"
                                className="h-9 text-[12px]"
                              >
                                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>刷新资产版次</span>
                              </Button>
                            ) : null}
                          </div>

                          {assetRevisionNotice ? (
                            <div
                              role="status"
                              className="rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/40 px-3 py-2 text-[12px] text-mr-ink"
                            >
                              {assetRevisionNotice}
                            </div>
                          ) : null}

                          <div className="max-h-[210px] overflow-y-auto mr-pane-scroll rounded-[12px] border border-mr-divider bg-white divide-y divide-mr-divider/70">
                            {filteredAssets.map((item) => {
                              const readableName = writingMaterialLabel(item);
                              const alreadyAdded = launchDraft.materials.some(
                                (m) =>
                                  m.version_ref === item.version_ref &&
                                  m.role === materialRole,
                              );
                              return (
                                <div
                                  key={item.version_ref}
                                  className="flex items-center justify-between gap-2 px-3 py-2 text-[12.5px]"
                                >
                                  <div className="min-w-0 flex-1">
                                    <div className="font-medium text-mr-ink truncate">
                                      {readableName}
                                    </div>
                                    <div className="text-[12px] text-mr-ink-muted mr-tabular">
                                      版本 v{item.version_number} ·{" "}
                                      {formatByteSize(item.byte_count)} ·{" "}
                                      <span className="font-mono">{item.source_kind}</span>
                                    </div>
                                  </div>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant={alreadyAdded ? "ghost" : "outline"}
                                    disabled={alreadyAdded}
                                    data-testid={`p4-add-asset-${item.version_ref}`}
                                    onClick={() => handleAddMaterial(item)}
                                    className="h-7 px-2.5 text-[12px] shrink-0"
                                  >
                                    {alreadyAdded ? "已加入" : "+ 加入"}
                                  </Button>
                                </div>
                              );
                            })}
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted mr-tabular">
                            <span>
                              已加载 {inventory.items.length} / 共 {inventory.total_count}{" "}
                              项（资产库版次 r{inventory.inventory_revision}）
                            </span>
                            {inventory.has_more ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={loadingMoreAssets}
                                data-testid="p4-load-more-assets-btn"
                                onClick={handleLoadMoreAssets}
                              >
                                {loadingMoreAssets ? "正在加载下一页…" : "加载更多资产"}
                              </Button>
                            ) : null}
                          </div>
                        </>
                      )}

                      {launchDraft.materials.length > 0 ? (
                        <div className="space-y-1.5 pt-2 border-t border-mr-divider">
                          <div className="text-[12px] font-semibold text-mr-ink">
                            本次已指定材料（{launchDraft.materials.length}）
                          </div>
                          <ul className="m-0 p-0 list-none flex flex-wrap gap-1.5">
                            {launchDraft.materials.map((item) => (
                              <li
                                key={`${item.role}:${item.version_ref}`}
                                className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-white px-2.5 py-1 text-[12px] text-mr-ink"
                              >
                                <Badge tone="accent" className="py-0">
                                  {WRITING_MATERIAL_ROLE_META[item.role].label}
                                </Badge>
                                <span className="font-medium truncate max-w-[220px]">
                                  {item.name}
                                </span>
                                <span className="text-mr-ink-muted mr-tabular">
                                  v{item.version_number}
                                </span>
                                <button
                                  type="button"
                                  aria-label={`移除 ${item.name}`}
                                  onClick={() =>
                                    patchDraft({
                                      materials: launchDraft.materials.filter(
                                        (candidate) => candidate !== item,
                                      ),
                                    })
                                  }
                                  className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                                >
                                  <X className="h-3 w-3" aria-hidden="true" />
                                </button>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </section>

                {/* Block 4: Collapsible Model & Output Directory */}
                <section className="rounded-[14px] border border-mr-border bg-white overflow-hidden">
                  <button
                    type="button"
                    data-testid="p4-model-fold-toggle"
                    aria-expanded={modelSectionOpen}
                    onClick={() => setModelSectionOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left hover:bg-mr-surface-subtle/60 cursor-pointer transition-colors"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <SlidersHorizontal
                        className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="text-[13px] font-semibold text-mr-ink">
                        写作模型与输出目录（可选）
                      </span>
                      <span className="text-[12px] text-mr-ink-muted truncate">
                        {describeWritingModelShort(launchDraft.model, data.savedCredentials)} ·{" "}
                        {launchDraft.output_directory?.trim() || "deliverables"}/
                      </span>
                    </div>
                    {modelSectionOpen ? (
                      <ChevronDown
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronRight
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    )}
                  </button>

                  {modelSectionOpen ? (
                    <div className="border-t border-mr-divider p-4 space-y-3.5 bg-mr-surface-subtle/30">
                      <div
                        className="flex flex-wrap items-center gap-1.5"
                        role="group"
                        aria-label="内容模型来源"
                      >
                        {(
                          [
                            { kind: "current", label: "当前 Codex 模型（推荐）" },
                            { kind: "task_api", label: "外部 API 模型" },
                            { kind: "configured_api", label: "服务端预配置引用" },
                          ] as const
                        ).map((opt) => {
                          const selected = launchDraft.model.kind === opt.kind;
                          return (
                            <button
                              key={opt.kind}
                              type="button"
                              data-testid={`p4-model-kind-${opt.kind}`}
                              aria-pressed={selected}
                              onClick={() => {
                                setNewApiKeyPlaintext("");
                                setLaunchNotice(null);
                                if (opt.kind === "current") {
                                  setAddingNewApi(false);
                                  patchDraft({ model: { kind: "current" } });
                                } else if (opt.kind === "configured_api") {
                                  setAddingNewApi(false);
                                  patchDraft({
                                    model: { kind: "configured_api", config_ref: "" },
                                  });
                                } else {
                                  const firstSaved = data.savedCredentials[0];
                                  if (firstSaved) {
                                    setAddingNewApi(false);
                                    patchDraft({
                                      model: {
                                        kind: "task_api",
                                        endpoint: firstSaved.endpoint,
                                        model: firstSaved.model,
                                        protocol: firstSaved.protocol,
                                        api_key_ref: firstSaved.api_key_ref,
                                      },
                                    });
                                  } else {
                                    setAddingNewApi(true);
                                    patchDraft({
                                      model: {
                                        kind: "task_api",
                                        endpoint: "",
                                        model: "",
                                        protocol: "openai_chat_completions",
                                        api_key_ref: "",
                                      },
                                    });
                                  }
                                }
                              }}
                              className={cn(
                                "rounded-[9px] border px-3 py-1.5 text-[12.5px] font-medium cursor-pointer transition-colors",
                                selected
                                  ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                                  : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                              )}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>

                      {launchDraft.model.kind === "task_api" ? (
                        <div className="space-y-3">
                          {data.savedCredentials.length > 0 ? (
                            <div className="space-y-1.5">
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-[12px] font-semibold text-mr-ink">
                                  已保存可复用模型（点选即用，无需重复输入密钥）
                                </span>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  data-testid="p4-add-new-api-btn"
                                  onClick={() => {
                                    setNewApiKeyPlaintext("");
                                    setAddingNewApi((prev) => !prev);
                                    if (!addingNewApi) {
                                      patchDraft({
                                        model: {
                                          kind: "task_api",
                                          endpoint: "",
                                          model: "",
                                          protocol: "openai_chat_completions",
                                          api_key_ref: "",
                                        },
                                      });
                                    }
                                  }}
                                  className="h-7 text-[12px]"
                                >
                                  {addingNewApi ? "取消新增" : "+ 添加新的外部 API"}
                                </Button>
                              </div>

                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                                {data.savedCredentials.map((cred) => {
                                  const isChosen =
                                    !addingNewApi &&
                                    launchDraft.model.kind === "task_api" &&
                                    launchDraft.model.api_key_ref === cred.api_key_ref;
                                  return (
                                    <button
                                      key={cred.api_key_ref}
                                      type="button"
                                      data-testid={`p4-saved-cred-${cred.model}`}
                                      onClick={() => {
                                        setAddingNewApi(false);
                                        setNewApiKeyPlaintext("");
                                        patchDraft({
                                          model: {
                                            kind: "task_api",
                                            endpoint: cred.endpoint,
                                            model: cred.model,
                                            protocol: cred.protocol,
                                            api_key_ref: cred.api_key_ref,
                                          },
                                        });
                                      }}
                                      className={cn(
                                        "rounded-[11px] border p-2.5 text-left transition-colors cursor-pointer space-y-1",
                                        isChosen
                                          ? "border-mr-accent bg-white shadow-[0_2px_8px_rgba(75,68,196,0.08)]"
                                          : "border-mr-divider bg-white/85 hover:border-mr-border",
                                      )}
                                    >
                                      <div className="flex items-center justify-between gap-2">
                                        <span className="text-[12.5px] font-semibold text-mr-ink truncate">
                                          {cred.label}
                                        </span>
                                        <Badge
                                          tone={cred.status === "active" ? "committed" : "caution"}
                                        >
                                          {cred.status === "active" ? "直接复用" : "需更新密钥"}
                                        </Badge>
                                      </div>
                                      <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                                        {cred.model} · {cred.api_key_ref.slice(0, 14)}…
                                      </div>
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          ) : null}

                          {addingNewApi || data.savedCredentials.length === 0 ? (
                            <div className="rounded-[12px] border border-mr-border bg-white p-3.5 space-y-3">
                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    备注名称（方便下次点选）
                                  </span>
                                  <Input
                                    value={newApiLabel}
                                    onChange={(e) => setNewApiLabel(e.target.value)}
                                    placeholder="例如：论文英文润色 · Claude"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    接口协议
                                  </span>
                                  <select
                                    value={launchDraft.model.protocol}
                                    onChange={(e) =>
                                      patchTaskApi({
                                        protocol: e.target
                                          .value as WritingTaskApiModel["protocol"],
                                      })
                                    }
                                    className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[12.5px] text-mr-ink"
                                  >
                                    {(
                                      Object.entries(WRITING_PROTOCOL_LABELS) as Array<
                                        [WritingTaskApiModel["protocol"], string]
                                      >
                                    ).map(([proto, label]) => (
                                      <option key={proto} value={proto}>
                                        {label}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                              </div>

                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    API 接口地址
                                  </span>
                                  <Input
                                    type="url"
                                    autoComplete="off"
                                    value={launchDraft.model.endpoint}
                                    onChange={(e) =>
                                      patchTaskApi({ endpoint: e.target.value })
                                    }
                                    placeholder="https://api.example.com/v1/chat/completions"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    模型名称
                                  </span>
                                  <Input
                                    autoComplete="off"
                                    value={launchDraft.model.model}
                                    onChange={(e) => patchTaskApi({ model: e.target.value })}
                                    placeholder="例如 claude-sonnet-4-5 / gpt-5.2"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                              </div>

                              <div className="flex flex-wrap items-end gap-2.5">
                                <label className="space-y-1 flex-1 min-w-[240px]">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    API 密钥（保存一次即可长期复用）
                                  </span>
                                  <Input
                                    type="password"
                                    autoComplete="new-password"
                                    data-testid="p4-new-api-key-input"
                                    value={newApiKeyPlaintext}
                                    onChange={(e) => setNewApiKeyPlaintext(e.target.value)}
                                    placeholder="粘贴 API Key（走独立保存接口换引用，绝不进入草稿与聊天记录）"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="secondary"
                                  data-testid="p4-save-api-key-btn"
                                  disabled={
                                    savingApiKey ||
                                    !newApiKeyPlaintext.trim() ||
                                    !launchDraft.model.endpoint.trim() ||
                                    !launchDraft.model.model.trim()
                                  }
                                  onClick={() => void handleSaveNewApiCredentialOnly()}
                                  className="h-9"
                                >
                                  {savingApiKey ? "正在保存…" : "保存为可复用引用"}
                                </Button>
                              </div>
                            </div>
                          ) : null}

                          <label className="block space-y-1">
                            <span className="text-[12px] font-medium text-mr-ink-secondary">
                              模型调用说明（可选 · 纯文风/语言要求，勿填密钥）
                            </span>
                            <Textarea
                              rows={2}
                              maxLength={12000}
                              value={launchDraft.model.instructions ?? ""}
                              onChange={(e) =>
                                patchTaskApi({ instructions: e.target.value })
                              }
                              placeholder="例如：保持 IEEE 学术英文精炼表达，禁用营销修辞……"
                              className="bg-white text-[12.5px]"
                            />
                          </label>

                          <p className="m-0 text-[12px] text-mr-ink-muted">
                            安全底线：密钥仅走独立保存接口换取安全引用，不拼入聊天 Prompt、本地草稿或日志；外部模型调用失败时如实报告，不悄悄切换模型代写。
                          </p>
                        </div>
                      ) : null}

                      {launchDraft.model.kind === "configured_api" ? (
                        <label className="block space-y-1">
                          <span className="text-[12px] font-medium text-mr-ink">
                            服务端预配置模型引用名（config_ref，不填写密钥）
                          </span>
                          <Input
                            autoComplete="off"
                            value={launchDraft.model.config_ref}
                            onChange={(e) =>
                              patchDraft({
                                model: {
                                  kind: "configured_api",
                                  config_ref: e.target.value,
                                },
                              })
                            }
                            placeholder="例如 lab-academic-writer"
                            className="h-9 bg-white text-[12.5px]"
                          />
                        </label>
                      ) : null}

                      {launchNotice ? (
                        <div
                          role="status"
                          className="rounded-[10px] border border-mr-committed-border/60 bg-mr-committed-bg/60 px-3 py-2 text-[12px] text-mr-committed-fg"
                        >
                          {launchNotice}
                        </div>
                      ) : null}

                      <div className="pt-2 border-t border-mr-divider space-y-1">
                        <label className="block space-y-1">
                          <span className="text-[12px] font-medium text-mr-ink">
                            输出子目录（相对路径，留空默认{" "}
                            <code className="font-mono">deliverables/</code>）
                          </span>
                          <Input
                            value={launchDraft.output_directory ?? ""}
                            onChange={(e) =>
                              patchDraft({ output_directory: e.target.value })
                            }
                            placeholder="deliverables"
                            className="h-9 bg-white font-mono text-[12.5px]"
                          />
                        </label>
                        {data.workspacePath ? (
                          <div className="text-[12px] text-mr-ink-muted break-all">
                            持久化共享目录：<code className="font-mono">{data.workspacePath}</code>
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ) : null}
                </section>

                {launchError ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12.5px] text-mr-blocker-fg"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{launchError}</span>
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setLaunchDraft(INITIAL_WRITING_LAUNCH_DRAFT);
                      clearScopedWritingDraft(data.scopeRef);
                      setNewApiKeyPlaintext("");
                      setLaunchError(null);
                      setLaunchNotice(null);
                      onToast("已清空当前项目的未提交写作草稿。");
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>清空草稿</span>
                  </Button>

                  <Button
                    type="submit"
                    variant="brand"
                    size="md"
                    data-testid="p4-launch-submit-btn"
                    disabled={!launchDraft.requirements.trim() || savingApiKey}
                  >
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    <span>{savingApiKey ? "正在安全保存凭据…" : "开始写作"}</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              </form>
            </div>
          ) : activeSession ? (
            /* ── View B: Pure Full-Width Codex Multi-Turn Conversation & Revision Studio ── */
            <>
              <div
                ref={chatScrollRef}
                aria-live="polite"
                data-testid="p4-chat-stream"
                className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll px-6 py-5"
              >
                <div className="mx-auto max-w-[920px] space-y-4">
                  {activeSession.messages.map((msg) => {
                    if (msg.role === "system_notice") {
                      return (
                        <div
                          key={msg.id}
                          className="flex items-center justify-center gap-2 rounded-full border border-mr-divider bg-mr-surface-subtle/80 px-3.5 py-1.5 text-[12px] text-mr-ink-secondary"
                        >
                          <CheckCircle2
                            className="h-3.5 w-3.5 text-mr-committed-fg shrink-0"
                            aria-hidden="true"
                          />
                          <span>{msg.content}</span>
                          <span className="text-mr-ink-muted shrink-0">
                            {msg.createdAtLabel}
                          </span>
                        </div>
                      );
                    }

                    if (msg.role === "user") {
                      return (
                        <article
                          key={msg.id}
                          className="ml-auto max-w-[85%] rounded-[16px] rounded-tr-[6px] bg-[#4B44C4] px-4 py-3 text-white shadow-[0_6px_18px_rgba(75,68,196,0.15)] space-y-2"
                        >
                          <div className="flex items-center justify-between gap-3 text-[12px] text-[#E5E3FF]">
                            <span className="font-medium">研究者</span>
                            <span>{msg.createdAtLabel}</span>
                          </div>
                          <p className="m-0 whitespace-pre-wrap break-words text-[13.5px] leading-[1.65] text-white">
                            {msg.content}
                          </p>

                          {msg.launchSummary ? (
                            <details className="rounded-[10px] bg-white/12 px-3 py-1.5 text-[12px] text-[#EEF0FF]">
                              <summary className="cursor-pointer font-medium select-none">
                                本次开写配置与 T0 轻快照（非密钥摘要）
                              </summary>
                              <div className="mt-2 space-y-1 text-[#EEF0FF]/95">
                                <div>
                                  文体与范围：
                                  {
                                    WRITING_DOCUMENT_TYPE_META[
                                      msg.launchSummary.documentType
                                    ].label
                                  }
                                  {msg.launchSummary.includePresentation
                                    ? " + 配套 PPT"
                                    : ""}{" "}
                                  ·{" "}
                                  {
                                    WRITING_TASK_SCOPE_META[
                                      msg.launchSummary.taskScope
                                    ].label
                                  }
                                </div>
                                <div>写作模型：{msg.launchSummary.modelLabel}</div>
                                <div>
                                  输出目录：{msg.launchSummary.outputDirectory}/
                                </div>
                                <div>基准快照：{msg.launchSummary.snapshotLabel}</div>
                                {msg.launchSummary.seedDeliverablePath ? (
                                  <div>
                                    指定工作空间前稿：
                                    {msg.launchSummary.seedDeliverablePath}
                                  </div>
                                ) : null}
                                {msg.launchSummary.materials.length > 0 ? (
                                  <div>
                                    锁定材料：
                                    {msg.launchSummary.materials
                                      .map(
                                        (m) =>
                                          `${WRITING_MATERIAL_ROLE_META[m.role].label}:${m.name} (v${m.versionNumber})`,
                                      )
                                      .join("；")}
                                  </div>
                                ) : null}
                              </div>
                            </details>
                          ) : null}
                        </article>
                      );
                    }

                    return (
                      <article
                        key={msg.id}
                        className="rounded-[16px] border border-mr-divider bg-mr-surface-subtle/35 px-4 py-3.5 space-y-3"
                      >
                        <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
                            <MetaTrace variant="assistant" className="h-4 w-4" />
                            <span>写作助手（{activeSession.modelLabel}）</span>
                          </span>
                          <span>{msg.createdAtLabel}</span>
                        </div>

                        <MarkdownContent content={msg.content} />

                        {msg.referencedPaths && msg.referencedPaths.length > 0 ? (
                          <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-mr-divider/70">
                            {msg.referencedPaths.map((path) => {
                              const matchedFile = data.files.find((f) => f.path === path);
                              const name = path.split("/").pop() ?? path;
                              return (
                                <div
                                  key={path}
                                  className="inline-flex items-center rounded-[9px] border border-mr-accent-border/70 bg-white overflow-hidden text-[12px]"
                                >
                                  <button
                                    type="button"
                                    onClick={() => {
                                      if (matchedFile) {
                                        setPreviewFilePath(matchedFile.path);
                                      } else {
                                        onToast(`成稿路径：${path}`);
                                      }
                                    }}
                                    className="inline-flex items-center gap-1.5 px-2.5 py-1 font-mono text-mr-accent-fg-soft hover:bg-mr-accent-soft/50 cursor-pointer transition-colors"
                                  >
                                    <FileCode2
                                      className="h-3.5 w-3.5 shrink-0"
                                      aria-hidden="true"
                                    />
                                    <span>{name}</span>
                                  </button>
                                  {matchedFile && matchedFile.readable ? (
                                    <button
                                      type="button"
                                      aria-label={`下载 ${name}`}
                                      onClick={() => handleDownloadFile(matchedFile)}
                                      className="border-l border-mr-divider px-2 py-1 text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                                    >
                                      <Download
                                        className="h-3.5 w-3.5"
                                        aria-hidden="true"
                                      />
                                    </button>
                                  ) : null}
                                </div>
                              );
                            })}
                          </div>
                        ) : null}

                        {msg.authError && !msg.authError.resolved ? (
                          <div
                            data-testid="p4-auth-error-recovery-card"
                            className="rounded-[12px] border border-mr-caution-border bg-mr-caution-bg/75 p-3.5 flex flex-wrap items-center justify-between gap-3"
                          >
                            <div className="space-y-0.5 min-w-0 flex-1">
                              <div className="text-[13px] font-semibold text-mr-caution-fg">
                                外部模型返回 HTTP {msg.authError.httpStatus} ·
                                现场与要求已完整保留
                              </div>
                              <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-secondary">
                                {msg.authError.detail}
                              </p>
                            </div>
                            <Button
                              size="sm"
                              variant="caution"
                              data-testid="p4-open-rekey-from-error-btn"
                              onClick={() => {
                                setRekeyPopoverOpen(true);
                                setSnapshotPopoverOpen(false);
                              }}
                            >
                              <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>原地更新密钥并继续</span>
                            </Button>
                          </div>
                        ) : null}
                      </article>
                    );
                  })}

                  {activeSession.status === "running" ? (
                    <div
                      data-testid="p4-session-running-banner"
                      className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/40 px-4 py-3 text-[13px] text-mr-accent-fg-soft"
                    >
                      <span className="inline-flex items-center gap-2 font-medium">
                        <Loader2
                          className={cn("h-4 w-4 shrink-0", !stillMotion && "animate-spin")}
                          aria-hidden="true"
                        />
                        <span>
                          正在按当前 T0 快照核对研究记录并更新成稿…（可随时切去顶部其他会话或拉出右侧 `/side` 并发提问）
                        </span>
                      </span>
                    </div>
                  ) : null}
                </div>
              </div>

              {/* Bottom Full-Width Revision Composer */}
              <form
                onSubmit={(e) => handleSendRevisionTurn(e)}
                data-testid="p4-chat-composer"
                className="shrink-0 border-t border-mr-divider bg-mr-surface-subtle/50 px-6 py-3"
              >
                <div className="mx-auto max-w-[920px] space-y-2">
                  {chatAttachedPaths.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {chatAttachedPaths.map((path) => (
                        <span
                          key={path}
                          className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-white px-2.5 py-0.5 text-[12px] text-mr-ink"
                        >
                          <FileText
                            className="h-3 w-3 text-mr-accent-fg-soft shrink-0"
                            aria-hidden="true"
                          />
                          <code className="font-mono text-[12px]">{path}</code>
                          <button
                            type="button"
                            aria-label={`移除关联成稿 ${path}`}
                            onClick={() =>
                              setChatAttachedForActive((prev) =>
                                prev.filter((p) => p !== path),
                              )
                            }
                            className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                          >
                            <X className="h-3 w-3" aria-hidden="true" />
                          </button>
                        </span>
                      ))}
                    </div>
                  ) : null}

                  <div className="flex items-end gap-2">
                    <label className="flex-1 min-w-0">
                      <span className="sr-only">继续向写作助手提出改稿要求</span>
                      <Textarea
                        ref={chatTextareaRef}
                        rows={2}
                        data-testid="p4-chat-input"
                        value={chatInput}
                        onChange={(e) => setChatInputForActive(e.target.value)}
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
                        placeholder="围绕当前稿件继续改稿、调整章节或核对图表；输入 /side 问题 可直接拉出侧边对话而不污染主线…"
                        className="min-h-[56px] max-h-[160px] bg-white text-[13.5px] leading-[1.6]"
                      />
                    </label>

                    <Button
                      type="submit"
                      variant="brand"
                      size="md"
                      data-testid="p4-chat-send-btn"
                      disabled={
                        !chatInput.trim() ||
                        (activeSession.status === "running" &&
                          !/^\/(side|btw)\b/i.test(chatInput.trim()))
                      }
                      className="h-[56px] px-4 shrink-0"
                    >
                      <Send className="h-4 w-4" aria-hidden="true" />
                      <span>发送</span>
                    </Button>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                    <span>
                      Enter 发送 · Shift+Enter 换行 · 输入 <code className="font-mono">/side</code>{" "}
                      直达侧边查证 · 输出目录{" "}
                      <code className="font-mono">{activeSession.outputDirectory}/</code>
                    </span>
                    {activeSession.messages.some((m) => m.authError?.resolved) &&
                    activeSession.status === "idle" ? (
                      <button
                        type="button"
                        data-testid="p4-retry-after-rekey-btn"
                        onClick={(e) =>
                          handleSendRevisionTurn(
                            e as unknown as React.FormEvent,
                            "密钥已更新，请继续按上一轮要求完成刚才的修改与成稿。",
                          )
                        }
                        className="font-medium text-mr-accent-fg-soft hover:underline cursor-pointer"
                      >
                        密钥已恢复 · 一键继续刚才的写作 →
                      </button>
                    ) : null}
                  </div>
                </div>
              </form>
            </>
          ) : null}
        </div>

        {/* ── On-Demand Right Side Conversation Panel (`/side`) ── */}
        {sideChatOpen && activeSession ? (
          <aside
            aria-label="侧边对话（/side）"
            data-testid="p4-side-chat-panel"
            className="flex w-[360px] xl:w-[400px] shrink-0 flex-col border-l border-[#DFDFF4] bg-[#F8F8FE] min-h-0 overflow-hidden"
          >
            {/* Side Header */}
            <header className="shrink-0 border-b border-[#E4E4F5] bg-white/85 px-3.5 py-2.5 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <MessagesSquare
                    className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                    aria-hidden="true"
                  />
                  <h3 className="m-0 text-[14px] font-semibold text-mr-ink truncate">
                    侧边对话
                  </h3>
                  <code className="rounded-full border border-mr-accent-border bg-mr-accent-soft px-2 py-0 font-mono text-[12px] font-semibold text-mr-accent-fg-soft shrink-0">
                    /side
                  </code>
                </div>

                <div className="flex items-center gap-1 shrink-0">
                  {sideMessages.length > 0 ? (
                    <>
                      <button
                        type="button"
                        data-testid="p4-side-promote-btn"
                        onClick={handlePromoteSideToSession}
                        title="把这段侧边探索转为顶栏中的独立写作会话（/fork）"
                        className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
                      >
                        <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>转独立会话</span>
                      </button>
                      <button
                        type="button"
                        data-testid="p4-side-clear-btn"
                        onClick={() => {
                          setSideMessagesBySession((prev) => ({
                            ...prev,
                            [activeSid]: [],
                          }));
                          onToast("已清空当前会话的临时侧边对话记录。");
                        }}
                        title="清空临时侧边记录"
                        className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </>
                  ) : null}
                  <button
                    type="button"
                    data-testid="p4-side-chat-close-btn"
                    onClick={() => setSideChatOpen(false)}
                    aria-label="收起侧边对话"
                    title="收起侧边对话（临时记录暂留，主画布恢复全幅宽屏）"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-mr-ink-muted">
                <span className="truncate">
                  继承主线「<strong className="font-medium text-mr-ink-secondary">{activeSession.title}</strong>」上下文与快照 · 不污染主历史
                </span>
                {activeSession.status === "running" ? (
                  <Badge tone="running" className="shrink-0">
                    主线执笔中 · 侧边并发
                  </Badge>
                ) : null}
              </div>
            </header>

            {/* Side Stream */}
            <div
              ref={sideScrollRef}
              aria-live="polite"
              data-testid="p4-side-chat-stream"
              className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3.5 space-y-3"
            >
              {sideMessages.length === 0 ? (
                <div className="rounded-[14px] border border-dashed border-[#D6D6F0] bg-white/80 p-3.5 space-y-2.5">
                  <div className="text-[13px] font-semibold text-mr-ink">
                    临时旁支问一句，不打断主线写稿
                  </div>
                  <p className="m-0 text-[12px] leading-[1.6] text-mr-ink-secondary">
                    适合随手核对实验数字、查某篇文献口径、试写两版句式。问完满意的结论可以一键「带回主对话」，过程留在侧边、用完即收。
                  </p>
                  <div className="flex flex-col gap-1.5 pt-1">
                    {SIDE_CHAT_QUICK_ASKS.map((item) => (
                      <button
                        key={item.label}
                        type="button"
                        data-testid={`p4-side-quick-${item.label}`}
                        onClick={() => sendSideQuestion(item.prompt)}
                        className="rounded-[10px] border border-[#DFDFF4] bg-white px-2.5 py-1.5 text-left text-[12px] font-medium text-mr-accent-fg-soft hover:border-mr-accent hover:bg-mr-accent-soft/50 cursor-pointer transition-colors"
                      >
                        ✦ {item.label}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                sideMessages.map((msg) => {
                  if (msg.role === "user") {
                    return (
                      <article
                        key={msg.id}
                        className="ml-5 rounded-[14px] rounded-tr-[5px] bg-[#4B44C4] px-3 py-2 text-white text-[13px] leading-[1.55] space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2 text-[12px] text-[#E5E3FF]">
                          <span>旁支提问</span>
                          <span>{msg.createdAtLabel}</span>
                        </div>
                        <p className="m-0 whitespace-pre-wrap break-words text-white">
                          {msg.content}
                        </p>
                      </article>
                    );
                  }
                  return (
                    <article
                      key={msg.id}
                      className="rounded-[14px] border border-[#E2E2F4] bg-white p-3 space-y-2.5 shadow-[0_2px_10px_rgba(75,68,196,0.05)]"
                    >
                      <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                        <span className="font-semibold text-mr-accent-fg-soft">
                          侧边回复（只读旁支）
                        </span>
                        <span>{msg.createdAtLabel}</span>
                      </div>
                      <MarkdownContent content={msg.content} />
                      {msg.adoptableSnippet ? (
                        <div className="flex items-center justify-end pt-1 border-t border-mr-divider/70">
                          <Button
                            size="sm"
                            variant="secondary"
                            data-testid="p4-side-adopt-btn"
                            onClick={() => handleAdoptSideSnippet(msg.adoptableSnippet!)}
                            className="h-7 px-2.5 text-[12px]"
                          >
                            <ArrowLeftToLine className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>带回主对话</span>
                          </Button>
                        </div>
                      ) : null}
                    </article>
                  );
                })
              )}

              {sideReplying ? (
                <div className="inline-flex items-center gap-1.5 rounded-full bg-mr-accent-soft px-3 py-1 text-[12px] font-medium text-mr-accent-fg-soft">
                  <Loader2
                    className={cn("h-3.5 w-3.5", !stillMotion && "animate-spin")}
                    aria-hidden="true"
                  />
                  <span>正在侧边快速核对…</span>
                </div>
              ) : null}
            </div>

            {/* Side Composer */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                sendSideQuestion(sideInput);
              }}
              data-testid="p4-side-chat-composer"
              className="shrink-0 border-t border-[#E4E4F5] bg-white/95 p-3 space-y-1.5"
            >
              <div className="flex items-end gap-1.5">
                <label className="flex-1 min-w-0">
                  <span className="sr-only">在侧边对话中随口提问</span>
                  <Textarea
                    ref={sideTextareaRef}
                    rows={2}
                    data-testid="p4-side-chat-input"
                    value={sideInput}
                    onChange={(e) => setSideInputForActive(e.target.value)}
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
                    placeholder="随口查证数字、试写句式（不污染主对话）…"
                    className="min-h-[44px] max-h-[112px] bg-white text-[13px]"
                  />
                </label>
                <Button
                  type="submit"
                  variant="brand"
                  size="sm"
                  data-testid="p4-side-chat-send-btn"
                  disabled={!sideInput.trim() || sideReplying}
                  aria-label="发送侧边提问"
                  className="h-[44px] px-3 shrink-0"
                >
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
              <div className="text-[12px] text-mr-ink-muted">
                不改动磁盘成稿与主对话历史 · 满意后点「带回主对话」
              </div>
            </form>
          </aside>
        ) : null}
      </div>

      {/* ── On-Demand Shared Folder Deliverables Drawer (Sheet side="left") ── */}
      <Sheet open={filesDrawerOpen} onOpenChange={setFilesDrawerOpen}>
        <SheetContent side="left" data-testid="p4-files-drawer">
          <SheetHeader>
            <SheetTitle className="flex items-center gap-2">
              <FolderOpen className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <span>共享文件夹成稿</span>
              <Badge tone="accent" className="mr-tabular">
                {totalDeliverablesCount}
              </Badge>
            </SheetTitle>
            <SheetDescription>
              本项目所有写作会话与「研究助手」共用同一持久化文件夹；点击即可宽幅安全预览、下载原件或一键带入当前会话改稿。
            </SheetDescription>
          </SheetHeader>

          <div className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/50 px-5 py-2.5 flex items-center gap-2">
            <div className="relative flex-1 min-w-0">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                aria-hidden="true"
              />
              <Input
                value={fileSearch}
                onChange={(e) => setFileSearch(e.target.value)}
                placeholder="筛选文件名、子目录或说明…"
                aria-label="筛选共享文件夹成稿"
                className="h-8 pl-8 text-[12px] bg-white"
              />
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => onToast("已刷新共享项目写作文件夹文件清单。")}
              className="h-8 px-2.5 text-[12px] shrink-0"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新</span>
            </Button>
          </div>

          <SheetBody className="mr-pane-scroll space-y-2.5">
            {primaryFiles.length === 0 ? (
              <div className="rounded-[12px] border border-dashed border-mr-border bg-mr-surface-subtle/50 p-4 text-[12.5px] text-mr-ink-muted text-center">
                {fileSearch.trim()
                  ? "未匹配到符合筛选条件的成稿文件。"
                  : "共享目录中尚无交付成稿，发起首次写作后将自动显示在这里。"}
              </div>
            ) : (
              primaryFiles.map((file) => {
                const segments = file.path.split("/");
                const fileName = segments.pop() ?? file.path;
                const dirPrefix = segments.join("/");
                const canDownload =
                  file.readable &&
                  file.download_url.startsWith("/api/v1/companion/files/content?");
                return (
                  <div
                    key={`${file.workspace_ref}:${file.path}`}
                    data-testid={`p4-file-row-${fileName}`}
                    className="rounded-[12px] border border-mr-border bg-white p-3 space-y-2 shadow-[0_1px_4px_rgba(31,42,68,0.04)]"
                  >
                    <div className="flex items-start justify-between gap-2 min-w-0">
                      <button
                        type="button"
                        onClick={() => {
                          setPreviewFilePath(file.path);
                          setFilesDrawerOpen(false);
                        }}
                        className="min-w-0 flex-1 text-left cursor-pointer group space-y-0.5"
                      >
                        <div className="text-[13px] font-semibold text-mr-ink group-hover:text-mr-accent-fg-soft truncate">
                          {fileName}
                        </div>
                        <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                          {dirPrefix ? `${dirPrefix}/` : "根目录"} ·{" "}
                          <span className="mr-tabular">
                            {typeof file.bytes === "number" ? formatByteSize(file.bytes) : "—"}
                          </span>
                        </div>
                        <div className="text-[12px] text-mr-ink-secondary truncate">
                          {file.description}
                        </div>
                      </button>
                      {!file.readable ? (
                        <Badge tone="caution" className="shrink-0">
                          超 64 MiB
                        </Badge>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`p4-file-preview-${fileName}`}
                        onClick={() => {
                          setPreviewFilePath(file.path);
                          setFilesDrawerOpen(false);
                        }}
                        className="h-7 px-2.5 text-[12px]"
                      >
                        <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>预览</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={!canDownload}
                        onClick={() => handleDownloadFile(file)}
                        className="h-7 px-2.5 text-[12px]"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>下载</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        data-testid={`p4-file-revise-${fileName}`}
                        onClick={() => handleInsertFileForRevision(file)}
                        className="h-7 px-2.5 text-[12px]"
                      >
                        <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>带入改稿</span>
                      </Button>
                    </div>
                  </div>
                );
              })
            )}

            {secondaryFiles.length > 0 ? (
              <div className="pt-2 border-t border-mr-divider">
                <button
                  type="button"
                  data-testid="p4-secondary-files-toggle"
                  aria-expanded={secondaryFilesOpen}
                  onClick={() => setSecondaryFilesOpen((prev) => !prev)}
                  className="flex w-full items-center justify-between gap-2 rounded-[10px] px-2.5 py-2 text-[12.5px] font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle cursor-pointer"
                >
                  <span className="inline-flex items-center gap-1.5 truncate">
                    {secondaryFilesOpen ? (
                      <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-4 w-4 shrink-0" aria-hidden="true" />
                    )}
                    <span>输入副本与历史记录（{secondaryFiles.length}）</span>
                  </span>
                </button>

                {secondaryFilesOpen ? (
                  <div className="mt-1.5 space-y-1.5">
                    {secondaryFiles.map((file) => {
                      const fileName = file.path.split("/").pop() ?? file.path;
                      const prefix = file.path.startsWith("writing-inputs/")
                        ? "输入副本"
                        : "历史会话";
                      return (
                        <div
                          key={`${file.workspace_ref}:${file.path}`}
                          className="flex items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 px-3 py-2 text-[12px]"
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setPreviewFilePath(file.path);
                              setFilesDrawerOpen(false);
                            }}
                            className="min-w-0 flex-1 text-left cursor-pointer hover:text-mr-accent-fg-soft"
                          >
                            <div className="font-mono font-medium text-mr-ink truncate">
                              {fileName}
                            </div>
                            <div className="text-mr-ink-muted truncate">
                              {prefix} ·{" "}
                              {typeof file.bytes === "number"
                                ? formatByteSize(file.bytes)
                                : "—"}
                            </div>
                          </button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => handleDownloadFile(file)}
                            aria-label={`下载 ${fileName}`}
                            className="h-7 w-7 p-0 shrink-0"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                          </Button>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            ) : null}
          </SheetBody>
        </SheetContent>
      </Sheet>
    </section>
  );
}

function SessionStatusDot({
  status,
  stillMotion,
}: {
  status: PreviewWritingSession["status"];
  stillMotion: boolean;
}) {
  if (status === "running") {
    return (
      <span
        title="并行执笔中"
        className={cn(
          "inline-block h-2 w-2 rounded-full bg-[#159987] shrink-0",
          !stillMotion && "animate-pulse",
        )}
      />
    );
  }
  if (status === "auth_error") {
    return (
      <span
        title="外部模型密钥待更新"
        className="inline-block h-2 w-2 rounded-full bg-[#B45309] shrink-0"
      />
    );
  }
  if (status === "draft") {
    return (
      <span
        title="空白待启动"
        className="inline-block h-2 w-2 rounded-full border border-mr-ink-muted shrink-0"
      />
    );
  }
  return (
    <span
      title="空闲 · 可继续改稿"
      className="inline-block h-2 w-2 rounded-full bg-[#4B44C4]/75 shrink-0"
    />
  );
}
