/**
 * Pure, dependency-free multi-session & `/side` state helpers shared between
 * CompanionPane, WritingStudioView, adapters, and Node unit tests.
 */

export type WritingSlashCommand =
  | { kind: "side"; prompt: string }
  | { kind: "fork"; title: string }
  | { kind: "new" };

/**
 * Parse slash shortcuts typed in P4 Writing composers.
 * Returns `null` for ordinary text so normal prompts are never intercepted.
 */
export function parseWritingSlashCommand(input: string): WritingSlashCommand | null {
  const trimmed = input.trim();
  if (!trimmed.startsWith("/")) return null;
  if (/^\/new$/i.test(trimmed)) {
    return { kind: "new" };
  }
  const sideMatch = trimmed.match(/^\/(?:side|btw)(?:\s+([\s\S]*))?$/i);
  if (sideMatch) {
    return {
      kind: "side",
      prompt: (sideMatch[1] ?? "").trim(),
    };
  }
  const forkMatch = trimmed.match(/^\/fork(?:\s+([\s\S]*))?$/i);
  if (forkMatch) {
    return {
      kind: "fork",
      title: (forkMatch[1] ?? "").trim(),
    };
  }
  return null;
}

/**
 * Pure local backfill from a `/side` reply into the main writing input box.
 * Never submits on the user's behalf; preserves any existing unsent text.
 */
export function appendBackfillToMainInput(
  currentInput: string,
  sideReply: string,
): string {
  const cleanReply = sideReply.trim();
  if (!cleanReply) return currentInput;
  const trimmedCurrent = currentInput.trimEnd();
  if (!trimmedCurrent) return cleanReply;
  return `${trimmedCurrent}\n\n${cleanReply}`;
}

/**
 * Monotonic per-session response merge guard against out-of-order / stale async
 * message fetches when switching rapidly between parallel sessions.
 */
export function mergeSessionMessagesMap<T>(
  prevMap: Record<string, T[]>,
  sessionRef: string,
  incomingMessages: T[],
  requestSeq: number,
  latestSeqBySession: Record<string, number>,
): Record<string, T[]> {
  const latest = latestSeqBySession[sessionRef] ?? 0;
  if (requestSeq < latest) {
    return prevMap;
  }
  return {
    ...prevMap,
    [sessionRef]: incomingMessages,
  };
}

/**
 * Keep the currently selected session if still present; otherwise fall back to
 * primary session or first available session.
 */
export function resolveDefaultSelectedSessionRef<
  T extends { session_ref: string; is_primary?: boolean },
>(sessions: readonly T[], currentSelected: string | null): string | null {
  if (
    currentSelected &&
    sessions.some((item) => item.session_ref === currentSelected)
  ) {
    return currentSelected;
  }
  const primary = sessions.find((item) => item.is_primary);
  if (primary) return primary.session_ref;
  return sessions[0]?.session_ref ?? null;
}

export function sessionHasPendingMessages(
  messages: ReadonlyArray<{ status?: string }>,
): boolean {
  return messages.some(
    (msg) =>
      msg.status === "queued" ||
      msg.status === "processing" ||
      msg.status === "running",
  );
}
