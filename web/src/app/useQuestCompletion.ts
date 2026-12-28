import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  decideQuestCompletion,
  fetchCurrentQuestCompletion,
  ProductError,
  startQuestCompletion,
  type PublicSnapshot,
  type QuestCompletionView,
} from "@/api";
import { describeQuestCompletionState } from "@/runtimeAlerts";
import type { RuntimeStatus } from "@/runtimeStatusApi";
import type { QuestCompletionState, ToastHandler } from "./types";

const COMPLETION_STATUS_RANK: Record<string, number> = {
  awaiting_human_confirmation: 1,
  awaiting_human: 1,
  human_confirmed: 2,
  human_rejected: 2,
  rejected: 2,
  domain_accepted: 3,
  domain_rejected: 3,
  ended: 4,
  stale: 4,
};

function completionStatusRank(status?: string | null): number {
  if (!status) return 0;
  return COMPLETION_STATUS_RANK[status.toLowerCase()] ?? 0;
}

export function useQuestCompletion(
  status: RuntimeStatus | null,
  snapshot: PublicSnapshot | null,
  onRefresh: () => Promise<void>,
  onToast: ToastHandler,
): QuestCompletionState {
  const [fetched, setFetched] = useState<QuestCompletionView | null>(null);
  const [localCompletion, setLocalCompletion] = useState<QuestCompletionView | null>(null);
  const [isArchived, setIsArchived] = useState(false);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  const pendingMeta = status?.pending_quest_completion ?? null;
  const foregroundQuestRef =
    status?.foreground?.quest_ref ??
    snapshot?.research_control.foreground?.quest_ref ??
    snapshot?.research_space.current_quest.quest_ref ??
    null;
  const isCompletedState = status?.state === "completed";
  const snapshotCompletion = snapshot?.quest_completion?.current ?? null;

  const loadCompletion = useCallback(
    async (allowStart: boolean) => {
      const canLoadPending = Boolean(pendingMeta);
      if (!canLoadPending && !(isCompletedState && foregroundQuestRef)) {
        setFetched(null);
        setIsArchived(false);
        return;
      }
      setLoading(true);
      try {
        const existing = await fetchCurrentQuestCompletion();
        if (canLoadPending) {
          if (existing) {
            setFetched(existing);
            setIsArchived(existing.status === "ended");
            setError(null);
          } else if (allowStart && pendingMeta) {
            const started = await startQuestCompletion({
              source_outcome_ref: pendingMeta.source_outcome_ref,
              candidate_completion_ref: pendingMeta.candidate_completion_ref,
            });
            setFetched(started);
            setIsArchived(started.status === "ended");
            setError(null);
          }
        } else if (isCompletedState && foregroundQuestRef) {
          // Real backend sets pending_quest_completion=null once state==="completed".
          // Only read-only GET is allowed here; never POST /quest-completions.
          if (
            existing &&
            existing.status === "ended" &&
            (!existing.quest?.quest_ref || existing.quest.quest_ref === foregroundQuestRef)
          ) {
            setFetched(existing);
            setIsArchived(true);
          } else {
            setFetched(null);
            setIsArchived(false);
          }
          setError(null);
        }
      } catch (err) {
        if (canLoadPending) {
          const code = err instanceof ProductError ? err.code : "";
          setError(code ? `未能读取结题确认卡（${code}）` : "暂时无法读取结题确认卡，请稍后重试。");
        }
      } finally {
        setLoading(false);
      }
    },
    [pendingMeta, isCompletedState, foregroundQuestRef],
  );

  const pendingKey = pendingMeta
    ? `${pendingMeta.quest_ref}:${pendingMeta.candidate_completion_ref}:${pendingMeta.context_ref ?? ""}`
    : "";
  useEffect(() => {
    void loadCompletion(false);
  }, [pendingKey, isCompletedState, foregroundQuestRef, loadCompletion]);

  useEffect(() => {
    if (!localCompletion) return;
    const localRank = completionStatusRank(localCompletion.status);
    const authoritativeCandidates = [snapshotCompletion, fetched].filter(
      (c): c is QuestCompletionView =>
        c !== null &&
        c !== localCompletion &&
        c.context_ref === localCompletion.context_ref,
    );
    const caughtUpOrAdvanced = authoritativeCandidates.some(
      (c) =>
        c.status === localCompletion.status ||
        completionStatusRank(c.status) >= localRank,
    );
    if (caughtUpOrAdvanced) {
      setLocalCompletion(null);
    } else if (
      foregroundQuestRef &&
      localCompletion.quest?.quest_ref &&
      localCompletion.quest.quest_ref !== foregroundQuestRef
    ) {
      setLocalCompletion(null);
    }
  }, [localCompletion, snapshotCompletion, fetched, foregroundQuestRef]);

  const effectiveCompletion = useMemo(() => {
    const valid = [localCompletion, fetched, snapshotCompletion].filter(
      (candidate): candidate is QuestCompletionView => {
        if (!candidate) return false;
        if (
          foregroundQuestRef &&
          candidate.quest?.quest_ref &&
          candidate.quest.quest_ref !== foregroundQuestRef
        ) {
          return false;
        }
        return true;
      },
    );
    if (valid.length === 0) return null;
    // Prefer the highest monotonic completion phase for the same context so
    // an older local POST view (e.g., human_confirmed) never shadows ended.
    let best = valid[0];
    for (let i = 1; i < valid.length; i += 1) {
      const next = valid[i];
      if (
        next.context_ref === best.context_ref &&
        completionStatusRank(next.status) > completionStatusRank(best.status)
      ) {
        best = next;
      }
    }
    return best;
  }, [localCompletion, fetched, snapshotCompletion, foregroundQuestRef]);

  const phaseSummary = useMemo(
    () => (effectiveCompletion ? describeQuestCompletionState(effectiveCompletion) : null),
    [effectiveCompletion],
  );

  const openConfirmation = useCallback(async () => {
    await loadCompletion(true);
  }, [loadCompletion]);

  const submitDecision = useCallback(
    async (
      decision: "confirmed" | "rejected",
      options?: { reason?: string; acknowledgePendingGuidance?: boolean },
    ) => {
      const current = effectiveCompletion;
      const preview = current?.human_confirmation?.preview;
      if (!current?.context_ref || !preview?.ref || !preview?.hash) {
        setError("当前结题预览缺少必要校验信息，请刷新后重试。");
        return;
      }
      if (submittingRef.current) return;
      submittingRef.current = true;
      setSubmitting(true);
      setError(null);
      try {
        const updated = await decideQuestCompletion(current.context_ref, {
          preview_ref: preview.ref,
          preview_hash: preview.hash,
          decision,
          reason: options?.reason ?? "",
          acknowledge_pending_guidance: Boolean(options?.acknowledgePendingGuidance),
        });
        setLocalCompletion(updated);
        setFetched(updated);
        setIsArchived(updated.status === "ended");
        onToast(
          decision === "confirmed"
            ? updated.status === "ended"
              ? "研究已确认结题并完成归档。"
              : "已记录结题确认，系统正在核验归档。"
            : "已选择暂不结题，研究将继续推进并重新评估。",
          "committed",
        );
        await onRefresh();
      } catch (err) {
        const code = err instanceof ProductError ? err.code : "";
        if (code === "quest_completion_preview_stale") {
          setError("结题预览已过期，正在刷新最新状态…");
          onToast("结题预览已过期，正在刷新最新状态…", "caution");
          await onRefresh();
          await loadCompletion(false);
        } else if (code === "quest_completion_goal_alignment_pending") {
          setError("存在尚未消化的新指导，请确认是否仍按当前结果结束或选择继续研究。");
        } else {
          setError(code ? `提交结题决定失败（${code}）` : "提交结题决定失败，请稍后重试。");
        }
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
    },
    [effectiveCompletion, loadCompletion, onRefresh, onToast],
  );

  const refresh = useCallback(async () => {
    await loadCompletion(false);
  }, [loadCompletion]);

  return {
    completion: effectiveCompletion,
    isArchived: Boolean(isArchived || effectiveCompletion?.status === "ended"),
    phaseSummary,
    loading,
    submitting,
    error,
    openConfirmation,
    submitDecision,
    refresh,
  };
}
