import * as React from "react";
import {
  ArrowLeftToLine,
  GitFork,
  Loader2,
  Send,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import type { CompanionMessage, CompanionSessionSummary } from "@/api";
import { useReplyStream } from "@/chatReplyStream";
import { Badge, Button, MarkdownContent, Textarea } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";
import { formatCompanionTimestamp } from "./writingAdapters";

export type OptimisticSideTurn = {
  localId: string;
  parentSessionRef: string;
  interactionRef: string | null;
  userText: string;
  createdAt: number;
};

function SideStreamingAssistantMessage({
  message,
  scopeRef,
  stillMotion,
  onSettled,
  onBackfill,
}: {
  message: CompanionMessage;
  scopeRef: string;
  stillMotion: boolean;
  onSettled: () => void;
  onBackfill: (text: string) => void;
}) {
  const isStreaming =
    message.status === "queued" ||
    message.status === "processing" ||
    message.status === "running";
  const interactionRef = message.message_ref?.endsWith(":assistant")
    ? message.message_ref.slice(0, -":assistant".length)
    : null;
  const streamPath =
    isStreaming && interactionRef
      ? `/api/v1/companion/messages/${encodeURIComponent(interactionRef)}/stream?scope_ref=${encodeURIComponent(scopeRef)}`
      : null;

  const live = useReplyStream(streamPath, onSettled);
  const effectiveStatus = live?.status ?? message.status;
  const body = (live?.text || message.content || "").trim();
  const isFailed = effectiveStatus === "failed";

  return (
    <article
      data-testid="p4-side-assistant-turn"
      className={cn(
        "rounded-[14px] border px-3 py-2.5 text-[13px] space-y-2",
        isFailed
          ? "border-mr-blocker-border bg-mr-blocker-bg/60"
          : "border-[#E5E6F4] bg-white",
      )}
    >
      <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
        <span className="inline-flex items-center gap-1.5 font-medium text-mr-ink-secondary">
          <span>旁支查证（只读）</span>
          {isStreaming ? (
            <Loader2
              className={cn("h-3 w-3 text-[#159987]", !stillMotion && "animate-spin")}
              aria-hidden="true"
            />
          ) : null}
        </span>
        {message.created_at ? (
          <span className="mr-tabular">
            {formatCompanionTimestamp(message.created_at)}
          </span>
        ) : null}
      </div>

      {body ? (
        <div className="text-[13px] leading-[1.6] text-mr-ink">
          <MarkdownContent content={body} />
        </div>
      ) : isStreaming ? (
        <p className="m-0 text-[12px] text-mr-ink-muted">
          正在只读核对并整理回复（不影响主写作会话运行）…
        </p>
      ) : isFailed ? (
        <p className="m-0 text-[12px] text-mr-blocker-fg">
          本次旁支回复未完成（{message.reason?.code ?? "failed"}）。
        </p>
      ) : null}

      {!isStreaming && !isFailed && body ? (
        <div className="flex items-center justify-end gap-1.5 pt-1 border-t border-mr-divider/70">
          <Button
            type="button"
            size="sm"
            variant="outline"
            data-testid="p4-side-backfill-btn"
            onClick={() => onBackfill(body)}
            className="h-7 px-2 text-[12px]"
          >
            <ArrowLeftToLine className="h-3.5 w-3.5" aria-hidden="true" />
            <span>带回主输入框</span>
          </Button>
        </div>
      ) : null}
    </article>
  );
}

export type WritingSideThreadPaneProps = {
  scopeRef: string;
  parentSessionTitle: string;
  sideSession: CompanionSessionSummary | null;
  messages: CompanionMessage[];
  optimisticTurns: OptimisticSideTurn[];
  sideInput: string;
  onSideInputChange: (value: string) => void;
  sending: boolean;
  clearing: boolean;
  forking: boolean;
  error: string | null;
  onDismissError: () => void;
  stillMotion: boolean;
  onSend: (event: React.FormEvent) => void;
  onClear: () => void;
  onFork: () => void;
  onBackfill: (text: string) => void;
  onSettled: () => void;
  onClose: () => void;
};

export function WritingSideThreadPane({
  scopeRef,
  parentSessionTitle,
  sideSession,
  messages,
  optimisticTurns,
  sideInput,
  onSideInputChange,
  sending,
  clearing,
  forking,
  error,
  onDismissError,
  stillMotion,
  onSend,
  onClear,
  onFork,
  onBackfill,
  onSettled,
  onClose,
}: WritingSideThreadPaneProps) {
  const scrollRef = React.useRef<HTMLDivElement | null>(null);
  const sideBusy = Boolean(
    sideSession?.is_busy ||
      messages.some((m) =>
        ["queued", "processing", "running"].includes(m.status ?? ""),
      ) ||
      optimisticTurns.length > 0,
  );
  const hasAnyContent = Boolean(
    sideSession || messages.length > 0 || optimisticTurns.length > 0,
  );

  React.useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, optimisticTurns.length]);

  return (
    <aside
      aria-label="侧边对话（/side 只读旁支）"
      data-testid="p4-side-thread-pane"
      className="flex h-full min-h-0 flex-col border-l border-mr-divider bg-mr-surface-subtle/60"
    >
      <header className="shrink-0 border-b border-mr-divider bg-white px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0 flex items-center gap-1.5">
            <ShieldCheck
              className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
              aria-hidden="true"
            />
            <h3 className="m-0 text-[13px] font-semibold text-mr-ink truncate">
              侧边对话 /side
            </h3>
            <Badge tone="neutral">只读不改稿</Badge>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="收起侧边对话"
            onClick={onClose}
            className="h-7 w-7 p-0 shrink-0"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-1.5 text-[12px] text-mr-ink-muted">
          <span className="truncate">关联主稿：{parentSessionTitle}</span>
          <div className="flex items-center gap-1 shrink-0">
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="p4-side-fork-btn"
              disabled={!hasAnyContent || sideBusy || forking || clearing}
              loading={forking}
              loadingText="转换中…"
              title={
                sideBusy
                  ? "请等待旁支当前回复完成后再转为独立写作会话"
                  : "将当前旁支对话转为独立正式写作会话，并清空原旁支槽"
              }
              onClick={onFork}
              className="h-7 px-2 text-[12px]"
            >
              <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
              <span>转为正式写作</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              data-testid="p4-side-clear-btn"
              disabled={!hasAnyContent || clearing || forking}
              loading={clearing}
              loadingText="清空中…"
              title="清空即焚：销毁当前临时旁支并断开绑定，不污染主会话"
              onClick={onClear}
              className="h-7 px-2 text-[12px] text-mr-ink-secondary hover:text-mr-blocker-fg"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>清空即焚</span>
            </Button>
          </div>
        </div>
      </header>

      <div
        ref={scrollRef}
        className="mr-pane-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3"
      >
        {!hasAnyContent ? (
          <div className="rounded-[14px] border border-dashed border-mr-border bg-white/80 p-3.5 text-[12px] leading-[1.6] text-mr-ink-secondary space-y-1.5">
            <div className="font-semibold text-mr-ink">
              临时只读旁支 · 与主写作真正并行
            </div>
            <p className="m-0">
              可随时核对某组数据、试写一段摘要或推敲措辞。旁支不会修改磁盘成稿，也不会混入主写作历史。
            </p>
            <p className="m-0 text-mr-ink-muted">
              满意的结论可点「带回主输入框」审阅后再发；需要展开成独立稿件时点「转为正式写作」或输入{" "}
              <code className="font-mono">/fork</code>。
            </p>
          </div>
        ) : (
          <>
            {messages.map((msg, idx) => {
              const key = msg.message_ref ?? `side-msg-${idx}`;
              if (msg.role === "user") {
                return (
                  <article
                    key={key}
                    data-testid="p4-side-user-turn"
                    className="ml-auto max-w-[90%] rounded-[14px] rounded-tr-[5px] bg-[#4B44C4] px-3 py-2 text-[13px] leading-[1.55] text-white"
                  >
                    <p className="m-0 whitespace-pre-wrap break-words">
                      {msg.content ?? ""}
                    </p>
                  </article>
                );
              }
              return (
                <SideStreamingAssistantMessage
                  key={key}
                  message={msg}
                  scopeRef={scopeRef}
                  stillMotion={stillMotion}
                  onSettled={onSettled}
                  onBackfill={onBackfill}
                />
              );
            })}

            {optimisticTurns.map((turn) => {
              const userProjected =
                turn.interactionRef !== null &&
                messages.some(
                  (m) => m.message_ref === `${turn.interactionRef}:user`,
                );
              const assistantProjected =
                turn.interactionRef !== null &&
                messages.some(
                  (m) => m.message_ref === `${turn.interactionRef}:assistant`,
                );
              return (
                <React.Fragment key={turn.localId}>
                  {!userProjected ? (
                    <article
                      data-testid="p4-side-user-turn"
                      className="ml-auto max-w-[90%] rounded-[14px] rounded-tr-[5px] bg-[#4B44C4] px-3 py-2 text-[13px] leading-[1.55] text-white"
                    >
                      <p className="m-0 whitespace-pre-wrap break-words">
                        {turn.userText}
                      </p>
                    </article>
                  ) : null}
                  {!assistantProjected ? (
                    <SideStreamingAssistantMessage
                      message={{
                        message_ref: turn.interactionRef
                          ? `${turn.interactionRef}:assistant`
                          : undefined,
                        scope_ref: scopeRef,
                        role: "assistant",
                        status: "queued",
                        content: "",
                        created_at: turn.createdAt,
                      }}
                      scopeRef={scopeRef}
                      stillMotion={stillMotion}
                      onSettled={onSettled}
                      onBackfill={onBackfill}
                    />
                  ) : null}
                </React.Fragment>
              );
            })}
          </>
        )}
      </div>

      <form
        onSubmit={onSend}
        data-testid="p4-side-composer"
        className="shrink-0 border-t border-mr-divider bg-white px-3 py-2.5 space-y-2"
      >
        {error ? (
          <div
            role="alert"
            className="flex items-start justify-between gap-2 rounded-[9px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-2.5 py-1.5 text-[12px] text-mr-blocker-fg"
          >
            <span>{error}</span>
            <button
              type="button"
              aria-label="关闭旁支提示"
              onClick={onDismissError}
              className="shrink-0 cursor-pointer"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        ) : null}

        <div className="flex items-end gap-1.5">
          <label className="flex-1 min-w-0">
            <span className="sr-only">向只读旁支提问或输入 /fork 转正式写作</span>
            <Textarea
              rows={2}
              data-testid="p4-side-input"
              value={sideInput}
              onChange={(e) => onSideInputChange(e.target.value)}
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
              placeholder="快速只读查证、试写段落，或输入 /fork 转为独立写作…"
              className="min-h-[48px] max-h-[120px] bg-white text-[13px] leading-[1.55]"
            />
          </label>
          <Button
            type="submit"
            size="sm"
            variant="brand"
            data-testid="p4-side-send-btn"
            disabled={!sideInput.trim() || sending || clearing || forking}
            loading={sending}
            loadingText="…"
            className="h-[48px] px-3 shrink-0"
          >
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
            <span>发送</span>
          </Button>
        </div>
      </form>
    </aside>
  );
}
