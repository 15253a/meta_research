import * as React from "react";
import { AlertTriangle, ChevronUp } from "lucide-react";
import type { CompanionMessage } from "@/api";
import { useReplyStream } from "@/chatReplyStream";
import { Badge, Button, MarkdownContent } from "@/design-system/ui";
import {
  COMPANION_MESSAGE_PAGE_SIZE,
  isMessagePending,
  messageBody,
  type OptimisticCompanionMessage,
} from "./companionAdapters";

export type CompanionMessageStreamProps = {
  ready: boolean;
  scopeRef: string | null;
  messages: readonly CompanionMessage[];
  optimisticMessages: readonly OptimisticCompanionMessage[];
  unprojectedReplies: readonly OptimisticCompanionMessage[];
  emptyHeading: string;
  emptyBody: string;
  onSettled: () => void;
};

function AssistantReplyBubble({
  message,
  scopeRef,
  onSettled,
}: {
  message: CompanionMessage;
  scopeRef: string | null;
  onSettled: () => void;
}) {
  const pending = isMessagePending(message.status);
  const interactionRef = message.message_ref?.endsWith(":assistant")
    ? message.message_ref.slice(0, -":assistant".length)
    : null;
  const streamPath =
    pending && interactionRef && scopeRef
      ? `/api/v1/companion/messages/${encodeURIComponent(interactionRef)}/stream?scope_ref=${encodeURIComponent(scopeRef)}`
      : null;
  const preview = useReplyStream(streamPath, onSettled);

  const displayText =
    pending && preview?.text ? preview.text : messageBody(message);
  const stillReplying =
    pending &&
    (!preview || ["queued", "processing", "running"].includes(preview.status));
  const failed =
    message.status === "failed" || (pending && preview?.status === "failed");
  const bubbleRef = React.useRef<HTMLElement | null>(null);

  React.useEffect(() => {
    if (!pending || !preview?.text) return;
    const container = bubbleRef.current?.closest<HTMLElement>(".lumen-chat");
    if (!container) return;
    const distanceFromBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    if (distanceFromBottom <= 140) {
      container.scrollTop = container.scrollHeight;
    }
  }, [pending, preview?.text]);

  return (
    <article
      ref={bubbleRef}
      data-message-role="assistant"
      data-message-status={message.status ?? "completed"}
      className="lumen-message space-y-2 min-w-0"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] leading-[1.35] text-mr-ink-muted">
        <span className="font-semibold text-mr-ink-secondary">研究助手</span>
        <div className="flex items-center gap-1.5">
          {message.native_session_generation != null ? (
            <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
              会话 {message.native_session_generation}
            </span>
          ) : null}
          {stillReplying ? (
            <Badge tone="accent" role="status">
              {displayText ? "正在回复…" : "正在核对研究记录…"}
            </Badge>
          ) : failed ? (
            <Badge tone="blocker">回复未完成</Badge>
          ) : null}
        </div>
      </div>

      {displayText ? (
        <MarkdownContent content={displayText} />
      ) : stillReplying ? (
        <p role="status" className="m-0 text-[13px] text-mr-ink-muted">
          正在汇总当前研究进展与证据…
        </p>
      ) : null}

      {failed ? (
        <div className="space-y-1.5 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2.5 text-[13px] text-mr-blocker-fg">
          <div role="alert" className="flex items-start gap-1.5 font-medium">
            <AlertTriangle
              className="mt-0.5 h-3.5 w-3.5 shrink-0"
              aria-hidden="true"
            />
            <span>本次回复未完成，消息和已有记录已保留。</span>
          </div>
          {message.reason?.code ? (
            <details className="text-[12px] text-mr-blocker-fg/90">
              <summary className="cursor-pointer font-medium">技术详情</summary>
              <code className="mt-1 block break-all font-mono text-[12px]">
                {message.reason.code}
              </code>
            </details>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function UserMessageBubble({
  message,
  optimisticStatus,
}: {
  message: CompanionMessage;
  optimisticStatus?: "sending" | "queued";
}) {
  const text = messageBody(message);
  const pending = isMessagePending(message.status);

  return (
    <article
      data-message-role="user"
      data-message-status={optimisticStatus ?? message.status ?? "completed"}
      className="lumen-message me ml-6 rounded-[16px] rounded-tr-[5px] bg-[#4B44C4] px-3.5 py-2.5 text-white shadow-[0_6px_18px_rgba(75,68,196,0.16)] space-y-1.5 min-w-0"
    >
      <div className="flex items-center justify-between gap-2 text-[12px] leading-[1.35] font-medium text-[#E5E3FF]">
        <span>你</span>
        {optimisticStatus === "sending" ? (
          <span role="status">正在发送…</span>
        ) : optimisticStatus === "queued" || pending ? (
          <span role="status">已发送</span>
        ) : null}
      </div>

      <p className="m-0 whitespace-pre-wrap break-words text-[13px] leading-[1.6] text-white">
        {text}
      </p>

      {message.display_message != null ? (
        <details className="rounded-[9px] bg-white/12 px-2.5 py-1.5 text-[12px] text-[#EEF0FF]">
          <summary className="cursor-pointer font-medium">写作设置与来源</summary>
          <pre className="mt-1.5 mb-0 max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] text-white/95">
            {message.content ?? message.message ?? message.text ?? ""}
          </pre>
        </details>
      ) : null}
    </article>
  );
}

export function CompanionMessageStream({
  ready,
  scopeRef,
  messages,
  optimisticMessages,
  unprojectedReplies,
  emptyHeading,
  emptyBody,
  onSettled,
}: CompanionMessageStreamProps) {
  const [visibleCount, setVisibleCount] = React.useState(
    COMPANION_MESSAGE_PAGE_SIZE,
  );

  React.useEffect(() => {
    setVisibleCount(COMPANION_MESSAGE_PAGE_SIZE);
  }, [scopeRef]);

  const hiddenCount = Math.max(0, messages.length - visibleCount);
  const visibleMessages = hiddenCount ? messages.slice(-visibleCount) : messages;
  const hasAnyMessages =
    visibleMessages.length > 0 ||
    optimisticMessages.length > 0 ||
    unprojectedReplies.length > 0;

  return (
    <div className="space-y-3.5 min-w-0">
      {hiddenCount > 0 ? (
        <div className="flex justify-center">
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              setVisibleCount((cur) => cur + COMPANION_MESSAGE_PAGE_SIZE)
            }
            className="h-7 px-3 text-[12px]"
          >
            <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              显示更早的 {Math.min(hiddenCount, COMPANION_MESSAGE_PAGE_SIZE)}{" "}
              条消息
            </span>
          </Button>
        </div>
      ) : null}

      {ready && visibleMessages.length > 0
        ? visibleMessages.map((msg, index) => {
            if (msg.role === "system") {
              const sysText = messageBody(msg);
              return (
                <article
                  key={msg.message_ref ?? `system-${index}`}
                  data-message-role="system"
                  data-message-status={msg.status ?? "completed"}
                  className="lumen-message lumen-system-message rounded-[12px] border border-mr-divider bg-white/80 text-[12px]"
                >
                  <details className="assistant-fold">
                    <summary className="assistant-fold-summary flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2 text-mr-ink-secondary">
                      <span className="font-semibold shrink-0">状态</span>
                      {sysText ? (
                        <span className="truncate text-mr-ink-muted">
                          {sysText}
                        </span>
                      ) : null}
                    </summary>
                    <div className="assistant-fold-body border-t border-mr-divider px-3 py-2 text-mr-ink whitespace-pre-wrap break-words">
                      {sysText}
                    </div>
                  </details>
                </article>
              );
            }

            if (msg.role === "user") {
              return (
                <UserMessageBubble
                  key={msg.message_ref ?? `user-${index}`}
                  message={msg}
                />
              );
            }

            return (
              <AssistantReplyBubble
                key={msg.message_ref ?? `assistant-${index}`}
                message={msg}
                scopeRef={scopeRef}
                onSettled={onSettled}
              />
            );
          })
        : !hasAnyMessages ? (
            <article className="lumen-message rounded-[14px] border border-[#E2E4F5] bg-white/85 px-3.5 py-3 space-y-1">
              <div className="text-[12px] font-semibold text-mr-accent-fg-soft">
                {emptyHeading}
              </div>
              <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                {emptyBody}
              </p>
            </article>
          ) : null}

      {optimisticMessages.map((msg) => (
        <UserMessageBubble
          key={`optimistic-${msg.localRef}`}
          message={{
            scope_ref: msg.scopeRef,
            role: "user",
            content: msg.content,
            status: "queued",
          }}
          optimisticStatus={msg.status}
        />
      ))}

      {unprojectedReplies.map((msg) => (
        <AssistantReplyBubble
          key={`reply-${msg.localRef}`}
          message={{
            message_ref: msg.interactionRef
              ? `${msg.interactionRef}:assistant`
              : undefined,
            scope_ref: msg.scopeRef,
            role: "assistant",
            status: "queued",
            content: "",
          }}
          scopeRef={msg.scopeRef}
          onSettled={onSettled}
        />
      ))}
    </div>
  );
}
