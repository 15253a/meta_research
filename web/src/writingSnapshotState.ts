/**
 * Pure, dependency-free state helpers for P4 Writing T0 lightweight snapshot
 * display and manual single-session refresh feedback (#12c-2).
 */

export type WritingSnapshotLockedMaterialLike = {
  version_ref: string;
  asset_ref?: string | null;
  role: string;
  display_name: string;
  media_type?: string | null;
  custody?: string | null;
};

export type WritingSnapshotSummaryLike = {
  snapshot_ref: string;
  observed_at: string;
  quest_ref: string;
  question_ref?: string | null;
  goal_revision_ref?: string | null;
  availability: string;
  question_count: number;
  cycle_count: number;
  locked_materials_count: number;
  locked_materials: WritingSnapshotLockedMaterialLike[];
  visible_work_materials_count: number;
  has_pending_refresh: boolean;
};

export type WritingSnapshotDeltaLike = {
  previous_snapshot_ref?: string | null;
  snapshot_ref: string;
  previous_observed_at?: string | null;
  observed_at: string;
  goal_changed?: boolean;
  added_questions?: Array<Record<string, unknown>>;
  updated_questions?: Array<Record<string, unknown>>;
  added_cycles?: Array<Record<string, unknown>>;
  updated_cycles?: Array<Record<string, unknown>>;
  added_visible_work_materials?: Array<Record<string, unknown>>;
  removed_visible_work_materials?: Array<Record<string, unknown>>;
  locked_materials_unchanged?: boolean;
  removed_locked_materials?: Array<Record<string, unknown>>;
  has_changes?: boolean;
};

export type WritingSnapshotRefreshOutcomeLike = {
  refreshed: boolean;
  replayed?: boolean;
  snapshot?: WritingSnapshotSummaryLike | null;
  previous_snapshot_ref?: string | null;
  delta?: WritingSnapshotDeltaLike | null;
};

export function formatSnapshotObservedAt(
  value: string | number | null | undefined,
): string {
  if (value == null || value === "") return "未建立基准";
  const date =
    typeof value === "number"
      ? new Date(value > 1e12 ? value : value * 1000)
      : new Date(value);
  if (Number.isNaN(date.getTime())) {
    return typeof value === "string" ? value : "未建立基准";
  }
  const pad = (n: number) => String(n).padStart(2, "0");
  const month = pad(date.getMonth() + 1);
  const day = pad(date.getDate());
  const hour = pad(date.getHours());
  const minute = pad(date.getMinutes());
  return `${month}-${day} ${hour}:${minute}`;
}

export function describeSnapshotRefreshOutcome(
  result: WritingSnapshotRefreshOutcomeLike,
): string {
  const delta = result.delta;
  const parts: string[] = [];
  if (delta) {
    if (delta.goal_changed) parts.push("目标已更新");
    const addedQ = delta.added_questions?.length ?? 0;
    const updatedQ = delta.updated_questions?.length ?? 0;
    if (addedQ > 0) parts.push(`新增 ${addedQ} 个问题`);
    if (updatedQ > 0) parts.push(`更新 ${updatedQ} 个问题`);
    const addedC = delta.added_cycles?.length ?? 0;
    const updatedC = delta.updated_cycles?.length ?? 0;
    if (addedC > 0) parts.push(`新增 ${addedC} 轮研究`);
    if (updatedC > 0) parts.push(`更新 ${updatedC} 轮研究`);
    const addedM = delta.added_visible_work_materials?.length ?? 0;
    const removedM = delta.removed_visible_work_materials?.length ?? 0;
    if (addedM > 0) parts.push(`新增 ${addedM} 项可见材料`);
    if (removedM > 0) parts.push(`移除 ${removedM} 项已隐藏材料`);
    const removedLocked = delta.removed_locked_materials?.length ?? 0;
    if (removedLocked > 0) {
      parts.push(`已剔除 ${removedLocked} 项不可用或已隐藏锁定材料`);
    }
  }
  if (parts.length > 0) {
    return `快照已刷新（${parts.join(" · ")}），将在本会话下一轮写作自动同步，不影响其他并行写作会话。`;
  }
  return "快照时间已刷新，当前研究基准已是最新（无新增研究变动）。";
}
