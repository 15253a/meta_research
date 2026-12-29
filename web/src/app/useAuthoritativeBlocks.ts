import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { performAuthoritativeBlockAction, ProductError } from "@/api";
import {
  createBlockCardLockController,
  resolveAuthoritativeBlockWithRefresh,
  type AuthoritativeBlock,
} from "@/runtimeAlerts";
import type { AuthoritativeBlockState, ToastHandler } from "./types";

export function useAuthoritativeBlocks(
  blocks: readonly AuthoritativeBlock[],
  onRefresh: () => Promise<void>,
  onToast: ToastHandler,
): AuthoritativeBlockState {
  const lockController = useMemo(() => createBlockCardLockController(), []);
  const [pendingByBlockId, setPendingByBlockId] = useState<Record<string, string>>({});
  const submittedRef = useRef<Record<string, string>>({});
  const [submittedBlockGens, setSubmittedBlockGens] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<AuthoritativeBlockState["notice"]>(null);

  // Prune submitted markers once authority clears the block or advances its generation.
  useEffect(() => {
    const activeKeys = new Set(blocks.map((b) => `${b.block_id}:${b.generation}`));
    const current = submittedRef.current;
    let changed = false;
    const next: Record<string, string> = {};
    for (const [k, v] of Object.entries(current)) {
      if (activeKeys.has(k)) {
        next[k] = v;
      } else {
        changed = true;
      }
    }
    if (changed) {
      submittedRef.current = next;
      setSubmittedBlockGens(next);
    }
  }, [blocks]);

  const isCardLocked = useCallback(
    (blockId: string, generation: number): boolean => {
      const genKey = `${blockId}:${generation}`;
      return lockController.isCardLocked(blockId) || Boolean(submittedRef.current[genKey]);
    },
    [lockController],
  );

  const isActionPending = useCallback(
    (blockId: string, action: string): boolean => lockController.isActionPending(blockId, action),
    [lockController],
  );

  const handleAction = useCallback(
    async (block: AuthoritativeBlock, action: string) => {
      const genKey = `${block.block_id}:${block.generation}`;
      if (submittedRef.current[genKey]) return;
      if (!lockController.tryAcquire(block.block_id, action)) return;
      setPendingByBlockId(lockController.snapshot());
      setNotice(null);
      try {
        const result = await resolveAuthoritativeBlockWithRefresh(
          block,
          action,
          onRefresh,
          performAuthoritativeBlockAction,
        );
        if (result === null) {
          const msg = "该阻塞项状态已变化，正在刷新最新状态…";
          setNotice({ tone: "caution", message: msg });
          onToast(msg, "caution");
        } else {
          const next = { ...submittedRef.current, [genKey]: action };
          submittedRef.current = next;
          setSubmittedBlockGens(next);
          const msg = "恢复操作已提交，正在等待系统确认解除阻塞。";
          setNotice({ tone: "neutral", message: msg });
          onToast(msg, "committed");
        }
      } catch (err) {
        const code = err instanceof ProductError ? err.code : "";
        const msg = code
          ? `操作未能提交（${code}），请刷新后重试。`
          : "操作未能提交，请检查服务连接后重试。";
        setNotice({ tone: "blocker", message: msg });
        onToast(msg, "blocker");
      } finally {
        lockController.release(block.block_id);
        setPendingByBlockId(lockController.snapshot());
      }
    },
    [lockController, onRefresh, onToast],
  );

  const clearNotice = useCallback(() => setNotice(null), []);

  return {
    pendingByBlockId,
    submittedBlockGens,
    notice,
    isCardLocked,
    isActionPending,
    handleAction,
    clearNotice,
  };
}
