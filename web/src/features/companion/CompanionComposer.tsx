import * as React from "react";
import {
  Compass,
  EyeOff,
  FolderPlus,
  MessageSquare,
  Paperclip,
  Send,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import {
  sendCompanionMessage,
  type CompanionQuestionViewContext,
  type GuidanceStrength,
} from "@/api";
import {
  sendGuidanceConversation,
  submitDirectGuidance,
  type GuidanceScope,
} from "@/guidanceApi";
import {
  encodeUploadedFiles,
  questMaterialReceiver,
  workMaterialErrorMessage,
  WorkMaterialError,
  type ServerMaterialSelection,
  type WorkMaterialSubmission,
} from "@/workMaterialApi";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import { Button, Switch, Textarea } from "@/design-system/ui";
import { GUIDANCE_STRENGTH_META } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  buildSemanticScope,
  describeSemanticScopeSummary,
  GUIDANCE_SCOPE_LABELS,
  humanizeCompanionError,
  questIdentity,
  readComposerDraft,
  writeComposerDraft,
  type CompanionComposerDraftState,
  type CompanionScopeRefs,
} from "./companionAdapters";

export type ComposerMode = "chat" | "steering";

export type CompanionComposerProps = {
  canSend: boolean;
  ready: boolean;
  scopeRef: string | null;
  sessionRef?: string | null;
  draftKey: string;
  workspacePath?: string | null;
  scopeRefs: CompanionScopeRefs;
  questionViewContext: CompanionQuestionViewContext | null;
  sessionSwitching: boolean;
  sessionBusy: boolean;
  onStartNewSession: () => Promise<void>;
  onOptimisticSend: (
    content: string,
    executor: () => Promise<Record<string, unknown>>,
  ) => Promise<void>;
  onChanged: () => void;
  onToast?: (
    message: string,
    tone?: "neutral" | "committed" | "caution" | "blocker",
  ) => void;
};

export function CompanionComposer({
  canSend,
  ready,
  scopeRef,
  sessionRef,
  draftKey,
  workspacePath,
  scopeRefs,
  questionViewContext,
  sessionSwitching,
  sessionBusy,
  onStartNewSession,
  onOptimisticSend,
  onChanged,
  onToast,
}: CompanionComposerProps) {
  const [mode, setMode] = React.useState<ComposerMode>("chat");
  const hasQuestionContext = Boolean(scopeRefs.questionRef);
  const [draft, setDraftState] = React.useState<CompanionComposerDraftState>(
    () => readComposerDraft(draftKey, hasQuestionContext),
  );
  const [sending, setSending] = React.useState(false);
  const [directSaving, setDirectSaving] = React.useState(false);
  const [encodingUpload, setEncodingUpload] = React.useState(false);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [draggingFiles, setDraggingFiles] = React.useState(false);
  const [error, setError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);
  const [savedNotice, setSavedNotice] = React.useState<string | null>(null);

  const sendingRef = React.useRef(false);
  const dragDepthRef = React.useRef(0);
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);
  const hideSwitchId = React.useId();

  // Rehydrate isolated per-scope draft when Quest / question focus switches
  React.useEffect(() => {
    setDraftState(readComposerDraft(draftKey, hasQuestionContext));
    setError(null);
    setSavedNotice(null);
  }, [draftKey, hasQuestionContext]);

  const updateDraft = React.useCallback(
    (
      updater:
        | Partial<CompanionComposerDraftState>
        | ((prev: CompanionComposerDraftState) => CompanionComposerDraftState),
    ) => {
      setDraftState((prev) => {
        const next =
          typeof updater === "function" ? updater(prev) : { ...prev, ...updater };
        writeComposerDraft(draftKey, next);
        return next;
      });
    },
    [draftKey],
  );

  const availableScopeKinds = React.useMemo<GuidanceScope["kind"][]>(() => {
    const list: GuidanceScope["kind"][] = ["quest"];
    if (scopeRefs.questionRef) list.push("question");
    if (scopeRefs.questionRef && scopeRefs.cycleRef) list.push("cycle");
    if (
      scopeRefs.questionRef &&
      scopeRefs.cycleRef &&
      scopeRefs.targets.length > 0
    ) {
      list.push("target");
    }
    return list;
  }, [scopeRefs.questionRef, scopeRefs.cycleRef, scopeRefs.targets.length]);

  const effectiveScopeKind: GuidanceScope["kind"] = availableScopeKinds.includes(
    draft.scopeKind,
  )
    ? draft.scopeKind
    : "quest";

  const effectiveTargetRef =
    draft.targetRef && scopeRefs.targets.some((t) => t.ref === draft.targetRef)
      ? draft.targetRef
      : (scopeRefs.targets[0]?.ref ?? "");

  const resolvedSemanticScope = React.useMemo(
    () => buildSemanticScope(effectiveScopeKind, scopeRefs, effectiveTargetRef),
    [effectiveScopeKind, scopeRefs, effectiveTargetRef],
  );

  const scopeSummaryText = React.useMemo(
    () => describeSemanticScopeSummary(resolvedSemanticScope, scopeRefs),
    [resolvedSemanticScope, scopeRefs],
  );

  const strengthInfo = GUIDANCE_STRENGTH_META[draft.strength];
  const materialCount = draft.selections.length + draft.uploads.length;
  const hasHiddenMaterials = !draft.visibleToAgents && materialCount > 0;

  const buildWorkMaterials = (): WorkMaterialSubmission | null => {
    if (draft.selections.length === 0 && draft.uploads.length === 0) return null;
    const questRef = scopeRefs.questRef || questIdentity(scopeRef);
    if (!questRef) {
      throw new WorkMaterialError("material_receiver_unavailable");
    }
    const description =
      draft.selections[0]?.description ||
      draft.uploads.map((item) => item.relative_path).join(", ") ||
      draft.text.trim() ||
      "补充研究材料";
    return {
      receiver: questMaterialReceiver(questRef),
      selections: draft.selections,
      ...(draft.uploads.length > 0 ? { uploads: draft.uploads } : {}),
      ...(draft.visibleToAgents === false ? { visible_to_agents: false } : {}),
      description,
    };
  };

  const handleAddServerSelection = (selection: ServerMaterialSelection) => {
    setError(null);
    setSavedNotice(null);
    updateDraft((prev) => {
      const exists = prev.selections.some(
        (item) =>
          item.kind === selection.kind &&
          item.absolute_path === selection.absolute_path,
      );
      if (exists) return prev;
      return { ...prev, selections: [...prev.selections, selection] };
    });
  };

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const items = Array.from(fileList);
    if (items.length === 0) return;
    setEncodingUpload(true);
    setError(null);
    setSavedNotice(null);
    try {
      const encoded = await encodeUploadedFiles(items);
      updateDraft((prev) => ({
        ...prev,
        uploads: [...prev.uploads, ...encoded],
      }));
    } catch (caught) {
      setError({
        summary: workMaterialErrorMessage(caught),
        code:
          caught instanceof WorkMaterialError
            ? caught.code
            : "material_upload_read_failed",
      });
    } finally {
      setEncodingUpload(false);
    }
  };

  // Mode 1: Ordinary plain chat via sendCompanionMessage (NEVER fakes file uploads)
  const handleSubmitChat = async (event: React.FormEvent) => {
    event.preventDefault();
    const message = draft.text;
    if (
      !canSend ||
      !scopeRef ||
      !message.trim() ||
      sendingRef.current ||
      sessionSwitching
    ) {
      return;
    }

    if (message.trim() === "/new") {
      sendingRef.current = true;
      setSending(true);
      setError(null);
      try {
        await onStartNewSession();
        updateDraft({ text: "" });
      } catch (caught) {
        // Keep `/new` text intact when companion_session_busy (409)
        setError(humanizeCompanionError(caught));
      } finally {
        sendingRef.current = false;
        setSending(false);
      }
      return;
    }

    sendingRef.current = true;
    setSending(true);
    setError(null);
    setSavedNotice(null);
    updateDraft({ text: "" });
    try {
      await onOptimisticSend(message, () =>
        sendCompanionMessage(message, scopeRef, questionViewContext, undefined, sessionRef ?? null),
      );
    } catch (caught) {
      // Restore draft faithfully on any failure (including 409 companion_session_busy)
      updateDraft((prev) => ({ ...prev, text: prev.text || message }));
      setError(
        humanizeCompanionError(
          caught,
          "消息发送未能完成，你的输入内容已完整保留，可稍后重试。",
        ),
      );
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  // Mode 2a: Reviewed guidance conversation -> Companion drafts article["确认研究指导"]
  const handleSendReviewedGuidance = async () => {
    if (
      !canSend ||
      !scopeRef ||
      sendingRef.current ||
      directSaving ||
      encodingUpload ||
      sessionSwitching
    ) {
      return;
    }
    if (hasHiddenMaterials) {
      setError({
        summary: "暂对研究隐藏的材料不会发给助手审阅，请直接保存指导",
        code: "hidden_materials_review_blocked",
      });
      return;
    }
    let workMaterials: WorkMaterialSubmission | null;
    try {
      workMaterials = buildWorkMaterials();
    } catch (caught) {
      setError({
        summary: workMaterialErrorMessage(caught),
        code:
          caught instanceof WorkMaterialError
            ? caught.code
            : "material_receiver_unavailable",
      });
      return;
    }
    const rawText = draft.text;
    const messageToSend = rawText.trim()
      ? rawText
      : workMaterials
        ? `请结合我附带的材料（${workMaterials.description}）整理一份研究指导确认卡。`
        : "";
    if (!messageToSend) return;

    const snapshotDraft = { ...draft };
    sendingRef.current = true;
    setSending(true);
    setError(null);
    setSavedNotice(null);
    updateDraft({
      text: "",
      selections: [],
      uploads: [],
      visibleToAgents: true,
    });
    try {
      await onOptimisticSend(messageToSend, () =>
        sendGuidanceConversation(
          messageToSend,
          scopeRef,
          questionViewContext,
          snapshotDraft.strength,
          workMaterials,
          sessionRef ?? null,
        ),
      );
      onToast?.("已发送给研究助手起草确认卡，生成后请在上方核对并确认。", "neutral");
      setMode("chat");
    } catch (caught) {
      // Preserve draft & materials on 409 companion_session_busy or any failure
      updateDraft((prev) => ({
        ...prev,
        text: prev.text || snapshotDraft.text,
        selections:
          prev.selections.length > 0 ? prev.selections : snapshotDraft.selections,
        uploads: prev.uploads.length > 0 ? prev.uploads : snapshotDraft.uploads,
        visibleToAgents: snapshotDraft.visibleToAgents,
      }));
      setError(
        humanizeCompanionError(
          caught,
          "发送审阅请求未能完成，指导正文与所选材料已完整保留。",
        ),
      );
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  // Mode 2b: Direct guidance submission -> submitDirectGuidance
  const handleDirectSaveGuidance = async (event: React.FormEvent) => {
    event.preventDefault();
    if (
      !canSend ||
      !scopeRef ||
      sendingRef.current ||
      directSaving ||
      encodingUpload ||
      !resolvedSemanticScope
    ) {
      return;
    }
    let workMaterials: WorkMaterialSubmission | null;
    try {
      workMaterials = buildWorkMaterials();
    } catch (caught) {
      setError({
        summary: workMaterialErrorMessage(caught),
        code:
          caught instanceof WorkMaterialError
            ? caught.code
            : "material_receiver_unavailable",
      });
      return;
    }
    const cleanedText = draft.text.trim();
    if (!cleanedText && !workMaterials) return;
    const guidanceText = cleanedText
      ? cleanedText
      : !draft.visibleToAgents
        ? "人类留存材料（暂对研究隐藏）"
        : workMaterials?.description || "补充研究材料";

    setDirectSaving(true);
    setError(null);
    setSavedNotice(null);
    try {
      await submitDirectGuidance({
        scope_ref: scopeRef,
        text: guidanceText,
        strength: draft.strength,
        semantic_scope: resolvedSemanticScope,
        work_materials: workMaterials,
      });
      const summaryMsg = `已保存研究指导 · 力度 ${draft.strength}（${strengthInfo.label}）· ${scopeSummaryText}${materialCount > 0 ? ` · 附 ${materialCount} 项材料` : ""}`;
      setSavedNotice(summaryMsg);
      updateDraft({
        text: "",
        selections: [],
        uploads: [],
        visibleToAgents: true,
      });
      onToast?.("研究指导与材料已保存，等待对应研究工作接续。", "committed");
      onChanged();
    } catch (caught) {
      setError(
        humanizeCompanionError(
          caught,
          "直接保存指导未能完成，正文与所选材料已完整保留。",
        ),
      );
    } finally {
      setDirectSaving(false);
    }
  };

  const disabledAll = !canSend || sending || directSaving || sessionSwitching;
  const hasSteeringContent = draft.text.trim().length > 0 || materialCount > 0;

  return (
    <div className="shrink-0 border-t border-[#E5E6F4] bg-white/95">
      {/* Dual-Mode Tab Strip */}
      <div
        role="tablist"
        aria-label="研究助手输入模式"
        className="grid grid-cols-2 gap-1 border-b border-[#E9EBF6] bg-[#F7F7FE] p-1.5"
      >
        <button
          type="button"
          role="tab"
          aria-selected={mode === "chat"}
          data-testid="companion-mode-chat"
          onClick={() => {
            setMode("chat");
            setError(null);
          }}
          className={cn(
            "inline-flex items-center justify-center gap-1.5 rounded-[9px] px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer",
            mode === "chat"
              ? "bg-white text-mr-accent-fg-soft font-semibold shadow-[0_1px_5px_rgba(64,61,137,0.1)]"
              : "text-mr-ink-secondary hover:text-mr-ink",
          )}
        >
          <MessageSquare className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>普通对话</span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={mode === "steering"}
          data-testid="companion-mode-steering"
          onClick={() => {
            setMode("steering");
            setError(null);
          }}
          className={cn(
            "inline-flex items-center justify-center gap-1.5 rounded-[9px] px-2.5 py-1.5 text-[12px] font-medium transition-colors cursor-pointer",
            mode === "steering"
              ? "bg-white text-mr-accent-fg-soft font-semibold shadow-[0_1px_5px_rgba(64,61,137,0.1)]"
              : "text-mr-ink-secondary hover:text-mr-ink",
          )}
        >
          <Compass className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            指导与材料{materialCount > 0 ? ` (${materialCount})` : ""}
          </span>
        </button>
      </div>

      {/* Mode 1: Ordinary Chat (Honest Route A: plain text, guides to Steering tab for files) */}
      {mode === "chat" ? (
        <form
          onSubmit={(event) => void handleSubmitChat(event)}
          data-testid="companion-chat-composer"
          className="px-3 py-2.5 space-y-2"
        >
          <div className="flex items-end gap-1.5">
            <label className="flex-1 min-w-0">
              <span className="sr-only">给研究助手发消息</span>
              <Textarea
                aria-label="给研究助手发消息"
                rows={2}
                disabled={disabledAll}
                value={draft.text}
                onChange={(e) => {
                  updateDraft({ text: e.target.value });
                  if (error) setError(null);
                }}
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
                placeholder={
                  canSend
                    ? "询问进展、核对结论，或输入 /new 开启新对话…"
                    : ready
                      ? "创建 Quest 后即可开始对话"
                      : "研究助手暂不可用"
                }
                className="min-h-[48px] max-h-[112px] py-2 text-[13px] leading-[1.45]"
              />
            </label>

            <Button
              type="submit"
              variant="brand"
              size="sm"
              disabled={disabledAll || !draft.text.trim()}
              loading={sending}
              aria-label="发送消息"
              className="h-9 px-3 shrink-0"
            >
              <Send className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>

          <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
            <span className="truncate">
              {sessionBusy
                ? "当前有回复在队列中，请稍候…"
                : "普通对话仅发文本"}
            </span>
            <button
              type="button"
              onClick={() => setMode("steering")}
              className="shrink-0 font-medium text-mr-accent-fg-soft hover:underline cursor-pointer"
            >
              附材料 / 发指导 →
            </button>
          </div>

          {error ? (
            <div
              role="alert"
              className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-[12px] text-mr-blocker-fg space-y-1"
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
        </form>
      ) : (
        /* Mode 2: Unified SteeringComposer (Reviewed guidance conversation + Direct guidance + Materials) */
        <form
          onSubmit={(event) => void handleDirectSaveGuidance(event)}
          onDragEnter={(e) => {
            if (disabledAll) return;
            e.preventDefault();
            e.stopPropagation();
            dragDepthRef.current += 1;
            setDraggingFiles(true);
          }}
          onDragOver={(e) => {
            if (disabledAll) return;
            e.preventDefault();
            e.stopPropagation();
            e.dataTransfer.dropEffect = "copy";
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            e.stopPropagation();
            dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
            if (dragDepthRef.current === 0) setDraggingFiles(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            e.stopPropagation();
            dragDepthRef.current = 0;
            setDraggingFiles(false);
            if (disabledAll) return;
            if (e.dataTransfer.files?.length) {
              void handleUploadFiles(e.dataTransfer.files);
            }
          }}
          aria-label="发送研究指导与材料"
          data-testid="companion-steering-composer"
          data-dragging={draggingFiles ? "true" : "false"}
          className={cn(
            "relative max-h-[450px] overflow-y-auto mr-pane-scroll px-3 py-2.5 space-y-2.5 text-[12px] transition-colors",
            draggingFiles && "bg-mr-accent-soft/35",
          )}
        >
          {draggingFiles ? (
            <div
              aria-live="polite"
              className="pointer-events-none absolute inset-2 z-20 flex flex-col items-center justify-center gap-1 rounded-[12px] border-2 border-dashed border-mr-accent bg-white/95 px-4 text-center"
            >
              <Upload
                className="h-5 w-5 text-mr-accent-fg-soft"
                aria-hidden="true"
              />
              <div className="text-[13px] font-semibold text-mr-accent-fg-soft">
                松开鼠标，附入本次研究材料
              </div>
              <div className="text-[12px] text-mr-ink-muted">
                将随研究指导一并编码并提交给所选作用范围
              </div>
            </div>
          ) : null}

          {/* 4-Level Semantic Scope Selector */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-mr-ink-secondary">作用范围</span>
              <span className="text-mr-ink-muted truncate">
                {scopeSummaryText}
              </span>
            </div>

            <div
              role="radiogroup"
              aria-label="指导作用范围"
              className={cn(
                "grid gap-0.5 rounded-[10px] bg-mr-surface-muted p-0.5",
                availableScopeKinds.length >= 4
                  ? "grid-cols-4"
                  : availableScopeKinds.length === 3
                    ? "grid-cols-3"
                    : availableScopeKinds.length === 2
                      ? "grid-cols-2"
                      : "grid-cols-1",
              )}
            >
              {availableScopeKinds.map((kind) => {
                const active = effectiveScopeKind === kind;
                return (
                  <button
                    key={kind}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    disabled={disabledAll}
                    onClick={() => updateDraft({ scopeKind: kind })}
                    className={cn(
                      "rounded-[8px] px-1.5 py-1 text-[12px] font-medium whitespace-nowrap transition-colors cursor-pointer",
                      active
                        ? "bg-white text-mr-accent-fg-soft font-semibold shadow-[0_1px_4px_rgba(64,61,137,0.1)]"
                        : "text-mr-ink-secondary hover:text-mr-ink",
                    )}
                  >
                    {GUIDANCE_SCOPE_LABELS[kind]}
                  </button>
                );
              })}
            </div>

            {effectiveScopeKind === "target" && scopeRefs.targets.length > 0 ? (
              <label className="flex items-center gap-2 rounded-[9px] border border-[#E5E6F4] bg-mr-surface-subtle px-2.5 py-1.5">
                <span className="shrink-0 font-medium text-mr-ink-secondary">
                  目标任务
                </span>
                <select
                  aria-label="选择生效的目标任务"
                  value={effectiveTargetRef}
                  disabled={disabledAll}
                  onChange={(e) => updateDraft({ targetRef: e.target.value })}
                  className="h-7 flex-1 min-w-0 rounded-[7px] border border-mr-border bg-white px-2 text-[12px] text-mr-ink"
                >
                  {scopeRefs.targets.map((target) => (
                    <option key={target.ref} value={target.ref}>
                      {target.label}
                      {target.statusLabel ? `（${target.statusLabel}）` : ""}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>

          {/* Guidance Textarea */}
          <label className="block space-y-1">
            <span className="sr-only">研究指导或材料说明</span>
            <Textarea
              aria-label="研究指导或材料说明"
              rows={2}
              disabled={disabledAll}
              value={draft.text}
              onChange={(e) => {
                updateDraft({ text: e.target.value });
                if (error) setError(null);
                if (savedNotice) setSavedNotice(null);
              }}
              placeholder="写下研究指导、约束条件或材料用途说明（支持拖入本地文件）…"
              className="min-h-[58px] text-[13px]"
            />
          </label>

          {/* Attached Materials List (Server selections + Local uploads) */}
          {materialCount > 0 ? (
            <div className="space-y-1.5">
              <div className="flex flex-wrap gap-1.5" aria-label="已附研究材料">
                {draft.selections.map((item, idx) => (
                  <span
                    key={`sel:${item.kind}:${item.absolute_path}`}
                    className="inline-flex items-center gap-1.5 rounded-full border border-mr-border bg-mr-surface-subtle px-2.5 py-0.5 text-[12px] text-mr-ink max-w-full"
                  >
                    <span className="text-mr-ink-muted shrink-0">
                      {item.kind === "directory" ? "目录" : "路径"}
                    </span>
                    <code className="font-mono text-[12px] truncate">
                      {item.absolute_path}
                    </code>
                    <button
                      type="button"
                      aria-label={`移除材料 ${item.absolute_path}`}
                      disabled={disabledAll}
                      onClick={() =>
                        updateDraft((prev) => ({
                          ...prev,
                          selections: prev.selections.filter((_, i) => i !== idx),
                        }))
                      }
                      className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer shrink-0"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                ))}

                {draft.uploads.map((item, idx) => (
                  <span
                    key={`up:${item.relative_path}:${idx}`}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[#D4CEFA] bg-mr-accent-soft/55 px-2.5 py-0.5 text-[12px] text-mr-ink max-w-full"
                  >
                    <span className="text-mr-accent-fg-soft shrink-0">上传</span>
                    <code className="font-mono text-[12px] truncate">
                      {item.relative_path}
                    </code>
                    <button
                      type="button"
                      aria-label={`移除上传文件 ${item.relative_path}`}
                      disabled={disabledAll}
                      onClick={() =>
                        updateDraft((prev) => ({
                          ...prev,
                          uploads: prev.uploads.filter((_, i) => i !== idx),
                        }))
                      }
                      className="rounded-full p-0.5 text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer shrink-0"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                ))}
              </div>

              <label
                htmlFor={hideSwitchId}
                className="flex items-center justify-between gap-2 rounded-[9px] bg-mr-surface-subtle px-2.5 py-1.5 text-[12px] text-mr-ink-secondary cursor-pointer"
              >
                <span className="inline-flex items-center gap-1.5 min-w-0">
                  <EyeOff
                    className="h-3.5 w-3.5 text-mr-ink-muted shrink-0"
                    aria-hidden="true"
                  />
                  <span className="truncate">暂对研究隐藏（仅人类留存）</span>
                </span>
                <Switch
                  id={hideSwitchId}
                  checked={!draft.visibleToAgents}
                  onCheckedChange={(hidden) => {
                    updateDraft({ visibleToAgents: !hidden });
                    if (error) setError(null);
                  }}
                  disabled={disabledAll}
                />
              </label>

              {hasHiddenMaterials ? (
                <p
                  role="status"
                  className="m-0 rounded-[9px] border border-mr-caution-border bg-mr-caution-bg px-2.5 py-1.5 text-[12px] text-mr-caution-fg"
                >
                  暂对研究隐藏的材料不会发给助手审阅，请直接保存指导
                </p>
              ) : null}
            </div>
          ) : null}

          {/* 1..5 Strength Segmented Control */}
          <div className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-mr-ink-secondary">指导力度</span>
              <span className="font-semibold text-mr-accent-fg-soft mr-tabular">
                {draft.strength} · {strengthInfo.label}
              </span>
            </div>
            <div
              role="radiogroup"
              aria-label="指导力度"
              className="grid h-8 grid-cols-5 gap-0.5 rounded-[10px] bg-mr-surface-muted p-0.5"
            >
              {([1, 2, 3, 4, 5] as const).map((level) => {
                const item = GUIDANCE_STRENGTH_META[level];
                const active = draft.strength === level;
                return (
                  <button
                    key={level}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    title={`${level} · ${item.label}：${item.hint}`}
                    disabled={disabledAll}
                    onClick={() => updateDraft({ strength: level })}
                    className={cn(
                      "flex items-center justify-center rounded-[8px] font-mono text-[13px] leading-none transition-colors cursor-pointer mr-tabular",
                      active
                        ? "bg-white text-mr-accent-fg-soft font-semibold shadow-[0_1px_4px_rgba(64,61,137,0.12)]"
                        : "text-mr-ink-secondary hover:text-mr-ink",
                    )}
                  >
                    {level}
                  </button>
                );
              })}
            </div>
            <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-muted">
              {strengthInfo.hint}
            </p>
          </div>

          {/* Attachment Triggers + Dual Submit Buttons */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2">
            <div className="flex items-center gap-1">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="sr-only"
                aria-label="上传本地文件"
                onChange={(e) => {
                  if (e.target.files?.length) {
                    void handleUploadFiles(e.target.files);
                  }
                  e.target.value = "";
                }}
              />
              <Button
                variant="ghost"
                size="sm"
                disabled={disabledAll || encodingUpload}
                loading={encodingUpload}
                loadingText="读取中…"
                onClick={() => fileInputRef.current?.click()}
                className="h-8 px-2 text-[12px]"
              >
                <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                <span>上传本地</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={disabledAll}
                onClick={() => setPickerOpen(true)}
                className="h-8 px-2 text-[12px]"
              >
                <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>服务器路径</span>
              </Button>
            </div>

            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="brand"
                size="sm"
                disabled={
                  disabledAll ||
                  encodingUpload ||
                  !hasSteeringContent ||
                  hasHiddenMaterials
                }
                loading={sending}
                loadingText="发送中…"
                onClick={() => void handleSendReviewedGuidance()}
                title={
                  hasHiddenMaterials
                    ? "暂对研究隐藏的材料不会发给助手审阅，请直接保存指导"
                    : "交由研究助手理解并生成「确认研究指导」卡片后再确认"
                }
                className="h-8 px-2.5 text-[12px]"
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                <span>请助手先审阅</span>
              </Button>

              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={
                  disabledAll ||
                  encodingUpload ||
                  !hasSteeringContent ||
                  !resolvedSemanticScope
                }
                loading={directSaving}
                loadingText="保存中…"
                title="跳过助手对话，按所选作用范围与力度直接保存指导"
                className="h-8 px-2.5 text-[12px]"
              >
                <Send className="h-3.5 w-3.5" aria-hidden="true" />
                <span>保存指导</span>
              </Button>
            </div>
          </div>

          {savedNotice ? (
            <p
              role="status"
              className="m-0 rounded-[9px] border-l-[3px] border-l-mr-committed-fg bg-mr-committed-bg px-2.5 py-1.5 text-[12px] text-mr-committed-fg"
            >
              {savedNotice}
            </p>
          ) : null}

          {error ? (
            <div
              role="alert"
              className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-[12px] text-mr-blocker-fg space-y-1"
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

          <ServerMaterialPickerModal
            open={pickerOpen}
            onOpenChange={setPickerOpen}
            initialPath={workspacePath || "/"}
            onConfirmSelection={handleAddServerSelection}
          />
        </form>
      )}
    </div>
  );
}
