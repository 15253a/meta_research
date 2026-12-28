import {
  fetchLiteratureSnapshot,
  ProductError,
  type AssetReceipt,
  type AutonomousCreationView,
  type CreationResearchBasis,
  type ManualQuestionCreationRawView,
  type QuestionEvidenceView,
  type QuestionHistoryView,
  type QuestionTreeItem,
} from "@/api";
import type { BadgeTone } from "@/design-system/ui";
import { HUMAN_REQUEST_KIND_META, STAGE_META, type StageKey } from "@/design-system/mr";
import type {
  CreationUnderstandingView,
  WorkMaterialReferenceItem,
} from "@/shared/CreationSharedParts";
import type { WorkMaterialReceipt } from "@/workMaterialApi";

export function objectValue(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

export function recordText(
  source: Record<string, unknown> | null | undefined,
  ...keys: string[]
): string | null {
  if (!source) return null;
  for (const key of keys) {
    const val = source[key];
    if (typeof val === "string" && val.trim().length > 0) {
      return val.trim();
    }
  }
  return null;
}

export function isCurrentQuestion(item: QuestionTreeItem): boolean {
  const foreground = item.cycle_binding.foreground;
  return (
    item.cycle_binding.status === "bound" &&
    foreground?.quest_ref === item.quest_ref &&
    foreground.question_ref === item.question_ref &&
    foreground.cycle_ref === item.cycle_binding.cycle_ref
  );
}

export function depthRoleLabel(depth: number): string {
  if (depth === 0) return "研究根问题";
  if (depth === 1) return "正式子课题";
  return "延伸分支";
}

export function resolveStageKey(stage: string | null | undefined): StageKey | null {
  if (!stage) return null;
  const normalized = stage.trim().toLowerCase();
  if (
    normalized === "idea" ||
    normalized === "plan" ||
    normalized === "bundle" ||
    normalized === "reasoning"
  ) {
    return normalized;
  }
  return null;
}

export function stageDisplayLabel(stage: string | null | undefined): string {
  const key = resolveStageKey(stage);
  if (key) return STAGE_META[key].label;
  return stage?.trim() || "未绑定阶段";
}

export function lifecycleStatusMeta(item: QuestionTreeItem): {
  label: string;
  shortLabel: string;
  tone: BadgeTone;
} {
  const revSuffix =
    item.lifecycle_revision !== null ? ` r${item.lifecycle_revision}` : "";
  if (item.lifecycle_status === "active") {
    return {
      label: `已保留${revSuffix}`,
      shortLabel: "已保留",
      tone: "committed",
    };
  }
  if (item.lifecycle_status === "pruned") {
    return {
      label: `已移出${revSuffix}`,
      shortLabel: "已移出",
      tone: "cancelled",
    };
  }
  return {
    label: "状态暂不可用",
    shortLabel: "暂不可用",
    tone: "neutral",
  };
}

export function cycleBindingCopy(item: QuestionTreeItem): string {
  const binding = item.cycle_binding;
  if (binding.status === "not_bound") {
    return "本轮未选择此题";
  }
  if (binding.status === "unavailable") {
    return "本轮研究绑定暂不可用";
  }
  if (!binding.foreground || !binding.cycle_ref) {
    return "暂时无法确认本轮是否聚焦此题";
  }
  return `本轮已选择此题 · ${stageDisplayLabel(binding.foreground.stage)}阶段`;
}

export function cycleBindingTechnicalCopy(item: QuestionTreeItem): string {
  const binding = item.cycle_binding;
  if (binding.status !== "bound" || !binding.foreground || !binding.cycle_ref) {
    return `${binding.status} · ${binding.reason?.code ?? "cycle_binding_not_bound"}`;
  }
  return `${binding.cycle_ref} · ${binding.foreground.stage} · epoch ${binding.foreground.epoch} · ${binding.foreground.status}`;
}

export function relatedHumanRequestCount(item: QuestionTreeItem): number {
  return item.related_human_requests.status === "ready"
    ? item.related_human_requests.items.length
    : 0;
}

export function relatedOpenHumanRequestCount(item: QuestionTreeItem): number {
  if (item.related_human_requests.status !== "ready") return 0;
  return item.related_human_requests.items.filter(
    (req) => req.status === "open" || req.status === "unsatisfied",
  ).length;
}

export function humanRequestKindLabel(kind: string): string {
  if (kind in HUMAN_REQUEST_KIND_META) {
    return HUMAN_REQUEST_KIND_META[kind as keyof typeof HUMAN_REQUEST_KIND_META].label;
  }
  return kind;
}

export function relatedHumanRequestCopy(item: QuestionTreeItem): string {
  const related = item.related_human_requests;
  if (related.status !== "ready") {
    return "关联待回应事项暂不可用";
  }
  if (related.items.length === 0) {
    return "当前没有关联待回应事项";
  }
  const openCount = relatedOpenHumanRequestCount(item);
  if (openCount > 0) {
    return `共 ${related.items.length} 项（其中 ${openCount} 项待你回应）`;
  }
  return `共 ${related.items.length} 项（均已处理或关闭）`;
}

export function relatedHumanRequestTechnicalCopy(item: QuestionTreeItem): string {
  const related = item.related_human_requests;
  if (related.status !== "ready") {
    return `${related.status} · ${related.reason?.code ?? "human_request_projection_unavailable"}`;
  }
  if (related.items.length === 0) return "当前问题没有显式关联 HumanRequest";
  return related.items
    .map((req) => {
      const bindings = req.bindings
        .map((b) => `${b.source}.${b.field}=${b.ref}`)
        .join(", ");
      return `${req.request_ref} · ${req.kind} · ${req.status}${bindings ? ` · ${bindings}` : ""}`;
    })
    .join(" / ");
}

export function furthestAcceptedStageResultCopy(item: QuestionTreeItem): string {
  const result = item.furthest_accepted_stage_result;
  if (!result) return "尚未形成已接纳的阶段结果";
  const stageText = stageDisplayLabel(result.stage);
  const parts = [stageText, "已接纳"];
  if (typeof result.disposition === "string" && result.disposition.trim()) {
    parts.push(result.disposition.trim());
  }
  return parts.join(" · ");
}

export function furthestAcceptedStageResultTechnicalCopy(
  item: QuestionTreeItem,
): string {
  const result = item.furthest_accepted_stage_result;
  if (!result) return "none";
  return [result.result_ref, result.source, result.stage, result.kind, result.status]
    .filter((value): value is string => typeof value === "string" && value.length > 0)
    .join(" · ");
}

export function questionInspectorBasis(item: QuestionTreeItem): string {
  return [
    item.quest_ref,
    item.question_ref,
    item.content_hash,
    item.question_receipt_ref,
    item.lifecycle_revision,
  ].join(":");
}

export function validateEvidenceResponse(
  value: QuestionEvidenceView,
  question: QuestionTreeItem,
): QuestionEvidenceView {
  if (
    value.question_ref !== question.question_ref ||
    value.quest_ref !== question.quest_ref ||
    (value.status === "ready" &&
      (value.binding?.question_receipt_ref !== question.question_receipt_ref ||
        value.items.some(
          (item) =>
            item.evidence_ref !== item.role.version_ref ||
            item.evidence_ref !== item.asset.version_ref ||
            item.role.quest_ref !== question.quest_ref,
        )))
  ) {
    throw new Error("question_evidence_response_identity_invalid");
  }
  return value;
}

export function validateHistoryResponse(
  value: QuestionHistoryView,
  question: QuestionTreeItem,
): QuestionHistoryView {
  const readyPageInvalid =
    value.status === "ready" &&
    (!value.question ||
      !value.lifecycle ||
      !Number.isInteger(value.offset) ||
      value.offset < 0 ||
      !Number.isInteger(value.limit) ||
      value.limit < 1 ||
      !Number.isInteger(value.total_count) ||
      value.total_count < 1 ||
      value.total_count !== value.lifecycle.revision ||
      value.offset >= value.total_count ||
      value.events.length < 1 ||
      value.events.length > value.limit ||
      value.events.length !== Math.min(value.limit, value.total_count - value.offset) ||
      value.has_more !== value.offset + value.events.length < value.total_count ||
      value.events.some((event, index) => {
        const revision = value.offset + index + 1;
        return (
          !event.affected_question_refs.includes(question.question_ref) ||
          event.lifecycle_revision !== revision ||
          (event.action === "accepted" &&
            (revision !== 1 ||
              event.question_ref !== question.question_ref ||
              event.record_ref !== question.question_ref ||
              event.status !== "active" ||
              event.receipt_ref !==
                value.question?.receipts.question_acceptance.receipt_ref)) ||
          (event.action === "prune" && event.status !== "pruned") ||
          (event.action === "restore" && event.status !== "active") ||
          (revision !== 1 && event.action === "accepted")
        );
      }) ||
      (value.offset === 0 && value.events[0]?.action !== "accepted") ||
      (!value.has_more &&
        value.events.at(-1)?.status !== value.lifecycle.status));

  if (
    value.question_ref !== question.question_ref ||
    readyPageInvalid ||
    (value.status === "ready" &&
      (value.question?.question_ref !== question.question_ref ||
        value.question.quest_ref !== question.quest_ref ||
        value.question.parent_question_ref !== question.parent_question_ref ||
        value.question.content.content_ref !== question.content_ref ||
        value.question.content.content_hash !== question.content_hash ||
        value.question.receipts.question_acceptance.receipt_ref !==
          question.question_receipt_ref ||
        value.lifecycle?.question_ref !== question.question_ref ||
        value.lifecycle.quest_ref !== question.quest_ref ||
        (question.lifecycle_revision !== null &&
          value.lifecycle.revision < question.lifecycle_revision)))
  ) {
    throw new Error("question_history_response_identity_invalid");
  }
  return value;
}

export function formatTimestamp(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "";
  const ms = value < 1e12 ? value * 1000 : value;
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function autonomousStatusCopy(current: AutonomousCreationView): string {
  if (current.human_request) {
    return "自动路径已暂停；待处理的求助请求保持可见。";
  }
  if (current.status === "ready_for_reasoning_resume") {
    return "新研究问题与上下文已接纳；当前研究判断可继续恢复推进。";
  }
  if (current.content_acceptance.status === "accepted") {
    return "新问题内容已接纳；等待研究图谱身份与上下文绑定。";
  }
  if (
    current.acquisition_mode === "direct" ||
    (current.deepfetch && !current.deepfetch.required)
  ) {
    return "已按直达路线形成后续研究问题，跳过额外文献深检索。";
  }
  if (!current.deepfetch) {
    return "已固定自动创建范围；正在准备后续研究上下文。";
  }
  if (current.deepfetch.status === "succeeded") {
    return "DeepFetch 已形成文献快照；正在接纳自动形成的正式问题。";
  }
  if (["queued", "running", "accepting"].includes(current.deepfetch.status)) {
    return "DeepFetch 正在检索研究材料；完成后将自动接纳新问题。";
  }
  return "已固定自动创建范围；等待启动文献检索与起草。";
}

function isAcceptedAssetReceipt(
  receipt: unknown,
): receipt is AssetReceipt & { status: "accepted" } {
  const rec = objectValue(receipt);
  return Boolean(
    rec &&
      rec.status === "accepted" &&
      typeof rec.issuer === "string" &&
      typeof rec.kind === "string" &&
      typeof rec.receipt_ref === "string" &&
      typeof rec.subject_ref === "string" &&
      typeof rec.payload_hash === "string",
  );
}

export async function hydrateManualResearchReceipt(
  raw: ManualQuestionCreationRawView,
  signal?: AbortSignal,
): Promise<(AssetReceipt & { status: "accepted" }) | null> {
  const deepfetch = raw.research_path.deepfetch;
  const embedded = deepfetch?.literature_snapshot;
  if (embedded && isAcceptedAssetReceipt(embedded.receipt)) {
    const identityMatches =
      (embedded.snapshot_ref === undefined ||
        embedded.snapshot_ref === deepfetch.snapshot_ref) &&
      (embedded.request_ref === undefined ||
        embedded.request_ref === deepfetch.request_ref) &&
      (embedded.creation_context_kind === undefined ||
        embedded.creation_context_kind === "manual_question_creation") &&
      (embedded.creation_context_ref === undefined ||
        embedded.creation_context_ref === raw.context_ref) &&
      (embedded.quest_ref === undefined || embedded.quest_ref === raw.quest_ref);
    if (identityMatches) return embedded.receipt;
  }
  if (deepfetch?.status !== "succeeded" || !deepfetch.snapshot_ref) return null;

  try {
    const snapshot = await fetchLiteratureSnapshot(deepfetch.snapshot_ref, signal);
    if (
      snapshot.snapshot_ref !== deepfetch.snapshot_ref ||
      snapshot.request_ref !== deepfetch.request_ref ||
      snapshot.creation_context_kind !== "manual_question_creation" ||
      snapshot.creation_context_ref !== raw.context_ref ||
      snapshot.quest_ref !== raw.quest_ref ||
      !isAcceptedAssetReceipt(snapshot.receipt) ||
      snapshot.receipt.subject_ref !== snapshot.snapshot_ref
    ) {
      return null;
    }
    return snapshot.receipt;
  } catch (caught) {
    if ((caught as Error).name === "AbortError") throw caught;
    return null;
  }
}

type BasisSource = CreationResearchBasis["sources"][number];

function sourceRoleLabel(source: BasisSource): string {
  switch (source.source?.kind) {
    case "original_file":
      return "原件";
    case "work_file":
      return "处理结果";
    case "material_reference":
      return "资料入口";
    default:
      return "资料";
  }
}

function sourceCustodyNote(source: BasisSource): string {
  if (source.intake_state === "failed") return "正式接纳失败，尚未完成保管。";
  if (source.intake_state === "pending") return "已选择保管，正式接纳尚未完成。";
  if (source.binding?.version_ref) {
    if (source.custody === "managed") return "已由系统保管选中的精确版本。";
    if (source.custody === "linked_local") {
      return "已建立选中版本的本地引用；来源变化会影响后续读取。";
    }
    return "已接纳为正式资料。";
  }
  if (source.selection_reason) return "已选择保管，尚无已接纳的资料版本。";
  if (source.intake_state === "accepted") return "已接纳为正式资料。";
  if (source.source?.kind === "work_file") {
    return "未选择正式保管，临时处理副本不会自动入库。";
  }
  if (
    source.source?.kind === "original_file" ||
    source.source?.kind === "material_reference"
  ) {
    return "原件保留在原路径，研究全流程只读可用。";
  }
  return "未选择正式保管。";
}

export function mapCreationBasisToUnderstandingView(
  basis: CreationResearchBasis,
): CreationUnderstandingView {
  const rawSources = Array.isArray(basis.sources) ? basis.sources : [];
  const pathByKey = new Map(
    rawSources.map((s) => [s.material_key, s.relative_path]),
  );

  const materials = (
    Array.isArray(basis.understanding?.materials)
      ? basis.understanding.materials
      : []
  ).map((m) => ({
    relativePath: pathByKey.get(m.material_key) ?? m.material_key,
    readStatus: m.read_status,
    summary: m.summary,
    unreadScope: m.unread_scope || undefined,
  }));

  const keyFindings = (
    Array.isArray(basis.understanding?.key_findings)
      ? basis.understanding.key_findings
      : []
  ).map((f) => ({
    text: f.text,
    kind: f.kind,
    sources: (Array.isArray(f.sources) ? f.sources : []).map((c) => {
      const label = pathByKey.get(c.material_key) ?? c.material_key;
      const loc = c.location?.trim();
      return loc ? `${label} · ${loc}` : label;
    }),
  }));

  const gapsAndConflicts = (
    Array.isArray(basis.understanding?.gaps_and_conflicts)
      ? basis.understanding.gaps_and_conflicts
      : []
  ).map((g) => ({
    text: g.text,
    sources: (Array.isArray(g.sources) ? g.sources : []).map((c) => {
      const label = pathByKey.get(c.material_key) ?? c.material_key;
      const loc = c.location?.trim();
      return loc ? `${label} · ${loc}` : label;
    }),
  }));

  const sourcesCustody = rawSources.map((s) => {
    const readStatus =
      s.coverage?.read_status ?? s.coverage?.kind ?? ("unread" as const);
    return {
      relativePath: s.relative_path,
      roleLabel: sourceRoleLabel(s),
      readStatus,
      custodyNote: sourceCustodyNote(s),
    };
  });

  const corrections = (
    Array.isArray(basis.corrections) ? basis.corrections : []
  ).map((c) => ({
    subject: c.subject,
    disposition: c.disposition,
    explanation: c.explanation,
    citations: (Array.isArray(c.citations) ? c.citations : []).map((cit) =>
      cit.locator ? `${cit.paper_id} · ${cit.locator}` : cit.paper_id,
    ),
  }));

  return {
    kind: basis.kind,
    freshness: basis.freshness,
    materials,
    keyFindings,
    gapsAndConflicts,
    sourcesCustody,
    corrections: corrections.length > 0 ? corrections : undefined,
    searchAssessment: basis.search_assessment
      ? {
          assessment: basis.search_assessment.assessment,
          limitations: Array.isArray(basis.search_assessment.limitations)
            ? basis.search_assessment.limitations
            : [],
        }
      : undefined,
  };
}

export function mapWorkMaterialsToReferenceItems(
  receipts: readonly WorkMaterialReceipt[],
): WorkMaterialReferenceItem[] {
  const deduped = new Map<string, WorkMaterialReferenceItem>();
  for (const receipt of receipts) {
    for (const ref of receipt.references) {
      const abs = ref.source.absolute_path;
      const displayName = abs.split(/[\\/]/).filter(Boolean).at(-1) || abs;
      const notes: string[] = [];
      if (ref.unexpanded) notes.push("目录未整体展开。");
      if (ref.read_ranges.length > 0) {
        notes.push(`已记录 ${ref.read_ranges.length} 段读取范围。`);
      }
      if (ref.failures.length > 0) {
        notes.push(`存在 ${ref.failures.length} 条访问失败记录。`);
      }
      deduped.set(ref.reference_ref, {
        referenceRef: ref.reference_ref,
        kind: ref.source.kind === "directory" ? "directory" : "file",
        displayName,
        absolutePath: abs,
        description: ref.description || ref.source.description || "",
        readState: ref.read_state === "read" ? "read" : "saved",
        hiddenFromResearch: ref.visible_to_agents === false,
        hostLabel: `${ref.source.server.hostname} (${ref.source.server.platform})`,
        readRangesNote: notes.join(" "),
      });
    }
  }
  return Array.from(deduped.values());
}

const MANUAL_ERROR_MESSAGES: Record<string, string> = {
  creation_input_stale: "材料集合或已读内容已经变化，请刷新理解后复核问题草案。",
  creation_understanding_required: "请先阅读当前材料并形成理解，再继续保存或确认。",
  creation_understanding_invalid: "资料初步理解结果格式校验未通过，系统未能保存该次理解，请重试。",
  creation_revision_invalid: "结合文献更新课题理解时校验未通过，请重试。",
  creation_reassessment_invalid: "重新评估资料变更时校验未通过，请重试。",
  creation_source_not_accepted: "选中材料尚未完成正式接纳，请刷新状态后重试。",
  manual_proposal_basis_stale: "问题草案依据已变化，请复核并保存当前版本后再确认。",
  manual_creation_capability_unavailable: "当前项目状态暂不支持新建后续研究问题。",
  manual_creation_target_mismatch: "返回的创建上下文与所选父问题不一致，请刷新重试。",
  manual_creation_context_stale: "当前创建上下文已变更，请重新打开。",
  manual_question_creation_cancelled: "本次手动创建已取消，无法继续写入。",
};

export function formatManualError(caught: unknown): {
  code: string;
  message: string;
} {
  if (caught instanceof ProductError) {
    return {
      code: caught.code,
      message: MANUAL_ERROR_MESSAGES[caught.code] ?? `操作未能完成（${caught.code}）。`,
    };
  }
  if (caught && typeof caught === "object") {
    const rec = caught as Record<string, unknown>;
    const code =
      typeof rec.code === "string" ? rec.code : "manual_creation_action_failed";
    const msg =
      MANUAL_ERROR_MESSAGES[code] ??
      (typeof rec.message === "string" && rec.message.trim()
        ? rec.message
        : `操作未能完成（${code}）。`);
    return { code, message: msg };
  }
  return {
    code: "manual_creation_action_failed",
    message: "操作没有完成；当前创建上下文保持不变。",
  };
}
