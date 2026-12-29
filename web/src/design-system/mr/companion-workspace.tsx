import * as React from "react";
import {
  AlertTriangle,
  EyeOff,
  FolderPlus,
  Paperclip,
  Send,
  Upload,
  X,
} from "lucide-react";
import type { CompanionMessage, GuidanceStrength } from "@/api";
import { Badge } from "@/design-system/ui/badge";
import { Button } from "@/design-system/ui/button";
import { MarkdownContent } from "@/design-system/ui/markdown-content";
import { ProgressBar } from "@/design-system/ui/progress";
import { Switch } from "@/design-system/ui/switch";
import { Textarea } from "@/design-system/ui/textarea";
import { cn } from "@/design-system/lib/cn";
import { MetaTrace } from "./meta-trace";
import { TechnicalDetailsFold } from "./technical-details-fold";
import { GUIDANCE_STRENGTH_META } from "./semantic";

export type CompanionThreadProps = {
  messages: readonly CompanionMessage[];
  /** Optional title for active question context line. */
  questionContextTitle?: string | null;
  /** Optional session generation indicator (e.g., 2). */
  sessionGeneration?: number | null;
  /** Strip outer floating lavender card chrome when mounted inside a unified LumenCompanion shell. */
  seamless?: boolean;
  className?: string;
};

function messageBody(message: CompanionMessage): string {
  return (
    (message.role === "user" ? message.display_message : null) ??
    message.content ??
    message.message ??
    message.text ??
    ""
  );
}

/**
 * Lumen Workspace 2.0 right-sidebar (360-420px) Research Companion conversation stream.
 * Restores and elevates the iconic lavender-gradient floating companion panel, soft circular
 * `#EEEDFF` lumen-orb framing `MetaTrace(assistant)`, refined deep-ultraviolet user bubbles,
 * and full-width borderless safe GFM Markdown assistant prose.
 */
export function CompanionThread({
  messages,
  questionContextTitle,
  sessionGeneration,
  seamless = false,
  className,
}: CompanionThreadProps) {
  const anyStreaming = messages.some((m) =>
    ["queued", "processing", "running"].includes(m.status ?? ""),
  );

  return (
    <section
      aria-label="研究助手对话流"
      className={cn(
        "flex flex-col overflow-hidden min-w-0",
        !seamless && "mr-lumen-companion-surface rounded-[22px]",
        className,
      )}
    >
      {/* Signature Lumen Companion header with circular #EEEDFF orb */}
      <header className="flex items-center justify-between gap-2.5 border-b border-[#E5E6F4] bg-white/55 px-4 py-3.5 min-w-0 backdrop-blur-[6px]">
        <div className="flex items-center gap-3 min-w-0">
          <span className="mr-lumen-orb inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full">
            <MetaTrace variant="assistant" className="h-6 w-6" />
          </span>
          <div className="min-w-0">
            <div className="text-[15px] leading-[1.35] font-semibold text-mr-ink truncate">
              研究助手
            </div>
            {questionContextTitle ? (
              <div className="truncate text-[12px] leading-[1.35] text-mr-ink-muted">
                {questionContextTitle}
              </div>
            ) : null}
          </div>
        </div>

        {sessionGeneration != null ? (
          <span className="shrink-0 rounded-full bg-white/80 border border-[#E1E2F2] px-2.5 py-0.5 font-mono text-[12px] text-mr-ink-secondary mr-tabular">
            会话 {sessionGeneration}
          </span>
        ) : null}
      </header>

      {/* Single-focus 2.5px ultraviolet streaming beam under header */}
      {anyStreaming ? (
        <ProgressBar
          label="研究助手正在生成回复"
          indeterminate
          tone="accent"
          size="xs"
          flush
        />
      ) : null}

      <div className="px-4 py-4 space-y-4 min-w-0" aria-live="polite">
        {messages.map((msg, idx) => {
          const text = messageBody(msg);
          const isUser = msg.role === "user";
          const isStreaming = ["queued", "processing", "running"].includes(msg.status ?? "");
          const isFailed = msg.status === "failed";

          if (isUser) {
            return (
              <article
                key={msg.message_ref ?? `${msg.role}:${idx}`}
                data-message-role={msg.role}
                data-message-status={msg.status ?? "completed"}
                className="ml-6 rounded-[16px] rounded-tr-[5px] bg-[#4B44C4] px-3.5 py-3 text-white shadow-[0_6px_20px_rgba(75,68,196,0.16)] space-y-1 min-w-0"
              >
                <div className="text-[12px] leading-[1.35] font-medium text-[#E5E3FF]">
                  研究者
                </div>
                <p className="m-0 whitespace-pre-wrap break-words text-[14px] leading-[1.65] text-white">
                  {text}
                </p>
              </article>
            );
          }

          return (
            <article
              key={msg.message_ref ?? `${msg.role}:${idx}`}
              data-message-role={msg.role}
              data-message-status={msg.status ?? "completed"}
              className="space-y-2 min-w-0"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] leading-[1.35] text-mr-ink-muted">
                <span className="font-semibold text-mr-ink-secondary">研究助手</span>
                {isStreaming ? (
                  <Badge tone="accent">
                    {text ? "正在流式回复…" : "正在核对研究记录…"}
                  </Badge>
                ) : isFailed ? (
                  <Badge tone="blocker">回复未完成</Badge>
                ) : null}
              </div>

              {text ? (
                <MarkdownContent content={text} />
              ) : isStreaming ? (
                <p className="m-0 text-[13px] text-mr-ink-muted">正在汇总当前研究进展与证据…</p>
              ) : null}

              {isFailed ? (
                <div
                  role="alert"
                  className="space-y-1.5 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[13px] text-mr-blocker-fg"
                >
                  <div className="flex items-center gap-1.5 font-medium">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>本次回复未完成，已有消息与研究记录完整保留。</span>
                  </div>
                  {msg.reason?.code ? (
                    <TechnicalDetailsFold
                      fields={[{ label: "原因代码", value: msg.reason.code }]}
                    />
                  ) : null}
                </div>
              ) : null}
            </article>
          );
        })}
      </div>
    </section>
  );
}

export type AttachedMaterialPill = {
  id: string;
  label: string;
  kind: "upload" | "linked_local";
  sizeLabel?: string;
};

export type SteeringScopeKind = "quest" | "question" | "cycle" | "target";

export type SteeringTargetOption = {
  ref: string;
  label: string;
  statusLabel?: string;
};

export type SteeringSubmission = {
  text: string;
  scope: SteeringScopeKind;
  scopeLabel: string;
  targetRef?: string;
  strength: GuidanceStrength;
  materials: AttachedMaterialPill[];
  hideFromAgents: boolean;
};

export type SteeringComposerProps = {
  /** Current question title when question-level scoping is available. */
  questionTitle?: string | null;
  /** Current cycle display label (e.g. "第 2 轮（C2）") when cycle-level scoping is available. */
  cycleLabel?: string | null;
  /** Available targets in the active cycle when target-level scoping is available. */
  targets?: readonly SteeringTargetOption[];
  initialScope?: SteeringScopeKind;
  initialTargetRef?: string | null;
  initialStrength?: GuidanceStrength;
  initialMaterials?: AttachedMaterialPill[];
  disabled?: boolean;
  onSubmit?: (submission: SteeringSubmission) => void | Promise<void>;
  /** Dock seamlessly at the bottom of a unified LumenCompanion shell when true. */
  seamless?: boolean;
  className?: string;
};

function formatFileSize(bytes: number): string | undefined {
  if (!Number.isFinite(bytes) || bytes <= 0) return undefined;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Right-sidebar ergonomic (360-420px) direct-to-agent "指导与材料" composer in Lumen Workspace 2.0:
 * explicit 4-level scope selector (quest / question / cycle / target) matching backend `semantic_scope`,
 * drag-and-drop file upload + server path attachment, 1-5 strength bar, conditional visibility switch,
 * and Lumen Navy direct submit CTA.
 */
export function SteeringComposer({
  questionTitle = null,
  cycleLabel = null,
  targets = [],
  initialScope = "quest",
  initialTargetRef = null,
  initialStrength = 3,
  initialMaterials = [],
  disabled = false,
  onSubmit,
  seamless = false,
  className,
}: SteeringComposerProps) {
  const availableScopes = React.useMemo<SteeringScopeKind[]>(() => {
    const list: SteeringScopeKind[] = ["quest"];
    if (questionTitle) list.push("question");
    if (questionTitle && cycleLabel) list.push("cycle");
    if (questionTitle && cycleLabel && targets.length > 0) list.push("target");
    return list;
  }, [questionTitle, cycleLabel, targets.length]);

  const [text, setText] = React.useState("");
  const [scope, setScope] = React.useState<SteeringScopeKind>(
    availableScopes.includes(initialScope) ? initialScope : "quest",
  );
  const [targetRef, setTargetRef] = React.useState<string>(
    initialTargetRef && targets.some((t) => t.ref === initialTargetRef)
      ? initialTargetRef
      : (targets[0]?.ref ?? ""),
  );
  const [strength, setStrength] = React.useState<GuidanceStrength>(initialStrength);
  const [materials, setMaterials] = React.useState<AttachedMaterialPill[]>(initialMaterials);
  const [hideFromAgents, setHideFromAgents] = React.useState(false);
  const [pathDraft, setPathDraft] = React.useState("");
  const [showPathInput, setShowPathInput] = React.useState(false);
  const [isDraggingFile, setIsDraggingFile] = React.useState(false);
  const [submitting, setSubmitting] = React.useState(false);
  const [savedNotice, setSavedNotice] = React.useState<string | null>(null);
  const fileInputRef = React.useRef<HTMLInputElement>(null);
  const dragDepthRef = React.useRef(0);
  const hideSwitchId = React.useId();

  React.useEffect(() => {
    if (!availableScopes.includes(scope)) {
      setScope("quest");
    }
  }, [availableScopes, scope]);

  React.useEffect(() => {
    if (targets.length === 0) {
      setTargetRef("");
    } else if (!targets.some((t) => t.ref === targetRef)) {
      setTargetRef(targets[0].ref);
    }
  }, [targets, targetRef]);

  const strengthInfo = GUIDANCE_STRENGTH_META[strength];
  const selectedTarget = targets.find((t) => t.ref === targetRef) ?? targets[0] ?? null;
  const canSubmit =
    !disabled &&
    !submitting &&
    (text.trim().length > 0 || materials.length > 0) &&
    (scope !== "target" || Boolean(selectedTarget));

  const scopeButtonLabels: Record<SteeringScopeKind, string> = {
    quest: "整个项目",
    question: "当前子课题",
    cycle: "当前轮次",
    target: "指定任务",
  };

  const resolvedScopeSummary = React.useMemo(() => {
    if (scope === "question" && questionTitle) {
      return `当前子课题 · ${questionTitle}`;
    }
    if (scope === "cycle" && cycleLabel) {
      return `${cycleLabel}（仅本轮，不延伸至下一轮）`;
    }
    if (scope === "target" && selectedTarget) {
      return `指定任务 · ${selectedTarget.label}`;
    }
    return "整个研究项目（所有子课题与后续轮次）";
  }, [scope, questionTitle, cycleLabel, selectedTarget]);

  const appendFiles = React.useCallback((fileList: File[]) => {
    if (fileList.length === 0) return;
    setMaterials((prev) => [
      ...prev,
      ...fileList.map((file, idx) => ({
        id: `upload:${Date.now()}:${idx}:${file.name}`,
        label: file.name,
        kind: "upload" as const,
        sizeLabel: formatFileSize(file.size),
      })),
    ]);
    setSavedNotice(null);
  }, []);

  const addServerPath = () => {
    const cleaned = pathDraft.trim();
    if (!cleaned) return;
    setMaterials((prev) => [
      ...prev,
      { id: `path:${Date.now()}:${prev.length}`, label: cleaned, kind: "linked_local" },
    ]);
    setPathDraft("");
    setShowPathInput(false);
    setSavedNotice(null);
  };

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    appendFiles(Array.from(event.target.files ?? []));
    event.target.value = "";
  };

  const handleDragEnter = (event: React.DragEvent) => {
    if (disabled || submitting) return;
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current += 1;
    setIsDraggingFile(true);
  };

  const handleDragOver = (event: React.DragEvent) => {
    if (disabled || submitting) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "copy";
  };

  const handleDragLeave = (event: React.DragEvent) => {
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setIsDraggingFile(false);
    }
  };

  const handleDrop = (event: React.DragEvent) => {
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current = 0;
    setIsDraggingFile(false);
    if (disabled || submitting) return;
    const droppedFiles = Array.from(event.dataTransfer.files ?? []);
    if (droppedFiles.length > 0) {
      appendFiles(droppedFiles);
    }
  };

  const handleFormSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    setSubmitting(true);
    setSavedNotice(null);
    try {
      const submission: SteeringSubmission = {
        text: text.trim(),
        scope,
        scopeLabel: resolvedScopeSummary,
        ...(scope === "target" && selectedTarget ? { targetRef: selectedTarget.ref } : {}),
        strength,
        materials,
        hideFromAgents,
      };
      await onSubmit?.(submission);
      setSavedNotice(
        `已直接发给研究 Agent · 力度 ${strength}（${strengthInfo.label}）· ${resolvedScopeSummary}${materials.length > 0 ? ` · 附 ${materials.length} 项材料` : ""}`,
      );
      setText("");
      setMaterials([]);
      setHideFromAgents(false);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form
      onSubmit={(e) => void handleFormSubmit(e)}
      onDragEnter={handleDragEnter}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      aria-label="直接发送研究指导与材料给研究 Agent"
      data-dragging={isDraggingFile ? "true" : "false"}
      className={cn(
        "relative p-3 space-y-2 min-w-0 transition-colors",
        seamless
          ? "border-t border-[#E5E6F4] bg-white/95"
          : "rounded-[18px] border border-mr-border bg-mr-surface shadow-mr-card",
        isDraggingFile && "bg-mr-accent-soft/35",
        className,
      )}
    >
      {isDraggingFile ? (
        <div
          aria-live="polite"
          className="pointer-events-none absolute inset-2 z-20 flex flex-col items-center justify-center gap-1.5 rounded-[14px] border-2 border-dashed border-mr-accent bg-white/92 px-4 text-center backdrop-blur-[2px]"
        >
          <Upload className="h-5 w-5 text-mr-accent-fg-soft" aria-hidden="true" />
          <div className="text-[13px] font-semibold text-mr-accent-fg-soft">
            松开鼠标，将文件附入本次直发材料
          </div>
          <div className="text-[12px] text-mr-ink-muted">
            支持多文件拖入，将随指导一起下发给对应范围的研究 Agent
          </div>
        </div>
      ) : null}

      {/* Row 1: Direct-to-Agent framing + 4-level scope selector */}
      <div className="space-y-1.5 min-w-0">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <span className="text-[13px] leading-[1.35] font-semibold text-mr-ink shrink-0">
            直接发给研究 Agent
          </span>
          <span className="text-[12px] text-mr-ink-muted truncate">
            跳过助手 · 手动选生效范围
          </span>
        </div>

        <div
          role="radiogroup"
          aria-label="指导作用范围"
          className={cn(
            "grid gap-0.5 rounded-[10px] bg-mr-surface-muted p-0.5 text-[12px]",
            availableScopes.length >= 4
              ? "grid-cols-4"
              : availableScopes.length === 3
                ? "grid-cols-3"
                : availableScopes.length === 2
                  ? "grid-cols-2"
                  : "grid-cols-1",
          )}
        >
          {availableScopes.map((kind) => {
            const active = scope === kind;
            return (
              <button
                key={kind}
                type="button"
                role="radio"
                aria-checked={active}
                disabled={disabled || submitting}
                onClick={() => setScope(kind)}
                className={cn(
                  "rounded-[8px] px-1.5 py-1 font-medium whitespace-nowrap transition-colors cursor-pointer",
                  active
                    ? "bg-mr-surface text-mr-accent-fg-soft font-semibold shadow-[0_1px_4px_rgba(64,61,137,0.1)]"
                    : "text-mr-ink-secondary hover:text-mr-ink",
                )}
              >
                {scopeButtonLabels[kind]}
              </button>
            );
          })}
        </div>

        {/* Explicit bound scope preview or target picker */}
        {scope === "target" && targets.length > 0 ? (
          <div className="space-y-1 rounded-[10px] border border-[#E5E6F4] bg-mr-surface-subtle/80 px-2.5 py-1.5">
            <label className="flex items-center gap-2 text-[12px] text-mr-ink-secondary">
              <span className="shrink-0 font-medium">目标任务</span>
              <select
                aria-label="选择生效的目标任务"
                value={selectedTarget?.ref ?? ""}
                disabled={disabled || submitting}
                onChange={(e) => setTargetRef(e.target.value)}
                className="h-7 flex-1 min-w-0 rounded-[7px] border border-mr-border bg-mr-surface px-2 text-[12px] font-medium text-mr-ink"
              >
                {targets.map((item) => (
                  <option key={item.ref} value={item.ref}>
                    {item.label}
                    {item.statusLabel ? `（${item.statusLabel}）` : ""}
                  </option>
                ))}
              </select>
            </label>
            <div className="text-[12px] leading-[1.4] text-mr-ink-muted">
              仅该任务需按此执行，其余工作项仅作背景参考。
            </div>
          </div>
        ) : (
          <div
            data-testid="steering-bound-scope"
            className="rounded-[9px] bg-mr-surface-subtle/80 px-2.5 py-1 text-[12px] leading-[1.45] text-mr-ink-secondary truncate"
            title={resolvedScopeSummary}
          >
            <span className="text-mr-ink-muted">将作用于：</span>
            <span className="font-medium text-mr-ink">{resolvedScopeSummary}</span>
          </div>
        )}
      </div>

      {/* Row 2: Textarea (supports file drag-and-drop) + attached material pills + optional local path row */}
      <label className="block">
        <span className="sr-only">输入研究指导或补充说明</span>
        <Textarea
          rows={2}
          value={text}
          disabled={disabled || submitting}
          onChange={(e) => {
            setText(e.target.value);
            if (savedNotice) setSavedNotice(null);
          }}
          placeholder="写下直发给研究 Agent 的意见或材料说明（支持拖入文件）…"
          className="min-h-[54px]"
        />
      </label>

      {materials.length > 0 ? (
        <div className="flex flex-wrap gap-1.5" aria-label="已附研究材料">
          {materials.map((item) => (
            <span
              key={item.id}
              className="inline-flex items-center gap-1.5 rounded-full border border-mr-border bg-mr-surface-subtle px-2.5 py-0.5 text-[12px] text-mr-ink max-w-full"
            >
              <span className="text-mr-ink-muted shrink-0">
                {item.kind === "linked_local" ? "路径" : "文件"}
              </span>
              <code className="font-mono text-[12px] truncate">{item.label}</code>
              {item.sizeLabel ? (
                <span className="text-mr-ink-muted shrink-0 mr-tabular">
                  {item.sizeLabel}
                </span>
              ) : null}
              <button
                type="button"
                aria-label={`移除材料 ${item.label}`}
                onClick={() => setMaterials((prev) => prev.filter((m) => m.id !== item.id))}
                className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-muted hover:text-mr-ink cursor-pointer shrink-0"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            </span>
          ))}
        </div>
      ) : null}

      {showPathInput ? (
        <div className="flex items-center gap-1.5 rounded-[10px] bg-mr-surface-subtle p-1.5 border border-mr-divider">
          <input
            type="text"
            aria-label="服务器本地路径"
            value={pathDraft}
            onChange={(e) => setPathDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                addServerPath();
              }
            }}
            placeholder="/data/benchmarks/eeg_v2"
            className="h-7 flex-1 min-w-0 rounded-[8px] border border-mr-border bg-mr-surface px-2.5 font-mono text-[12px] text-mr-ink placeholder:text-mr-ink-muted"
          />
          <Button size="sm" variant="secondary" onClick={addServerPath}>
            添加
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setShowPathInput(false)}>
            取消
          </Button>
        </div>
      ) : null}

      {/* Row 3: Single-row h-8 5-equal segmented strength bar */}
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-2 text-[12px] leading-[1.35]">
          <span className="font-medium text-mr-ink-secondary">指导力度</span>
          <span className="font-semibold text-mr-accent-fg-soft mr-tabular truncate">
            {strength} · {strengthInfo.label}
          </span>
        </div>
        <div
          role="radiogroup"
          aria-label="选择指导力度 1 至 5"
          className="grid h-8 grid-cols-5 gap-0.5 rounded-[10px] bg-mr-surface-muted p-0.5"
        >
          {([1, 2, 3, 4, 5] as const).map((level) => {
            const item = GUIDANCE_STRENGTH_META[level];
            const active = strength === level;
            return (
              <button
                key={level}
                type="button"
                role="radio"
                aria-checked={active}
                title={`${level} · ${item.label}：${item.hint}`}
                disabled={disabled || submitting}
                onClick={() => setStrength(level)}
                className={cn(
                  "flex items-center justify-center rounded-[8px] font-mono text-[13px] leading-none transition-colors duration-150 cursor-pointer mr-tabular",
                  active
                    ? "bg-mr-surface text-mr-accent-fg-soft font-semibold shadow-[0_1px_4px_rgba(64,61,137,0.12)]"
                    : "text-mr-ink-secondary hover:text-mr-ink",
                )}
              >
                {level}
              </button>
            );
          })}
        </div>
        <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-muted">{strengthInfo.hint}</p>
      </div>

      {/* Row 4a: Conditional visibility toggle when files are attached */}
      {materials.length > 0 ? (
        <label
          htmlFor={hideSwitchId}
          className="flex items-center justify-between gap-2 rounded-[10px] bg-mr-surface-subtle px-3 py-1.5 text-[12px] text-mr-ink-secondary cursor-pointer"
        >
          <span className="inline-flex items-center gap-1.5 min-w-0">
            <EyeOff className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
            <span className="truncate">暂对研究隐藏（仅人类留存）</span>
          </span>
          <Switch
            id={hideSwitchId}
            checked={hideFromAgents}
            onCheckedChange={setHideFromAgents}
            disabled={disabled || submitting}
          />
        </label>
      ) : null}

      {/* Row 4b: Always single-row sticky bottom action bar with Lumen Navy primary CTA */}
      <div className="sticky bottom-0 z-10 -mx-3 px-3 flex items-center justify-between gap-2 border-t border-mr-divider bg-white/98 pt-2 pb-0.5">
        <div className="flex items-center gap-1 shrink-0">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="sr-only"
            aria-label="上传补充材料文件"
            onChange={handleFileChange}
          />
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled || submitting}
            onClick={() => fileInputRef.current?.click()}
            title="选择本地文件，或直接将文件拖入上方输入区"
          >
            <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
            <span>上传</span>
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled || submitting}
            onClick={() => setShowPathInput((open) => !open)}
          >
            <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>路径</span>
          </Button>
        </div>

        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={!canSubmit}
          loading={submitting}
          loadingText="发送中…"
          className="shrink-0 px-3.5"
        >
          <Send className="h-3.5 w-3.5" aria-hidden="true" />
          <span>直接发给研究</span>
        </Button>
      </div>

      {savedNotice ? (
        <p
          role="status"
          className="m-0 rounded-[10px] border-l-[3px] border-l-mr-committed-fg bg-mr-committed-bg px-3 py-2 text-[12px] text-mr-committed-fg"
        >
          {savedNotice}
        </p>
      ) : null}
    </form>
  );
}
