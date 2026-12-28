import {
  ProductError,
  readResearchRef,
  type AssetChangeImpact,
  type AssetChangeKind,
  type ResearchAssetItem,
  type ResearchAssetsView,
  type ResearchContentReader,
  type ResearchLibraryEntry,
  type ResearchLibraryItem,
} from "@/api";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import {
  buildDirectoryBreadcrumbs,
  describeAccessPathOmittedReason,
  describeCustody,
  describeCustodyShort,
  describeSummarySource,
  formatByteSize,
  type DirectoryBreadcrumbItem,
} from "@/design-system/mr";

export {
  buildDirectoryBreadcrumbs,
  describeAccessPathOmittedReason,
  describeCustody,
  describeCustodyShort,
  describeSummarySource,
  formatByteSize,
  type DirectoryBreadcrumbItem,
};

export type LibraryEntryMeta = {
  key: ResearchLibraryEntry;
  label: string;
  description: string;
  searchPlaceholder: string;
};

/** Canonical 6 human+agent co-source Research Library entries. */
export const LIBRARY_ENTRIES: readonly ResearchLibraryEntry[] = [
  "questions",
  "baselines",
  "datasets",
  "literature",
  "human",
  "environments",
];

export const LIBRARY_ENTRY_META: Record<ResearchLibraryEntry, LibraryEntryMeta> = {
  questions: {
    key: "questions",
    label: "问题与结论",
    description: "查看研究问题、已做工作、当前认识、未解决事项与后续方向。",
    searchPlaceholder: "输入问题标题、结论关键词或研究线索…",
  },
  baselines: {
    key: "baselines",
    label: "方案与基线",
    description: "沿方法、变体和真实实施，复用具体研究工作的过程、输入与结果。",
    searchPlaceholder: "输入方法名称、变体、实施记录或指标线索…",
  },
  datasets: {
    key: "datasets",
    label: "数据集",
    description: "查找已有或研究中产生的数据资源，按精确内容版本浏览和读取。",
    searchPlaceholder: "输入数据集名称、来源路径或版本说明…",
  },
  literature: {
    key: "literature",
    label: "文献",
    description: "复用文献原文、阅读笔记以及不同研究问题中的判断记录。",
    searchPlaceholder: "输入论文标题、作者、DOI 或阅读笔记关键词…",
  },
  human: {
    key: "human",
    label: "人类指导与资料",
    description: "查看主动指导、协作请求答复与已登记工作材料，管理研究可见性。",
    searchPlaceholder: "输入指导内容、求助事项或材料路径线索…",
  },
  environments: {
    key: "environments",
    label: "环境与资源",
    description: "查找交互与仿真环境、计算运行环境以及物理设备、设施和场地条件。",
    searchPlaceholder: "输入环境名称、仿真器、设备位置或使用条件…",
  },
};

export function readText(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function itemDisplayName(item: ResearchLibraryItem, fallback: string): string {
  return (
    readText(item.name) ||
    readText(item.label) ||
    readText(item.title) ||
    readText(item.display_name) ||
    readText(item.version_label) ||
    fallback
  );
}

export function numericCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

export function stripReaderEntryPath(reader: ResearchContentReader): ResearchContentReader {
  if ("arguments" in reader && reader.arguments && typeof reader.arguments === "object") {
    const rest = { ...reader.arguments };
    delete rest.entry_path;
    return { operation_id: reader.operation_id, arguments: rest };
  }
  const rest = { ...(reader as Record<string, unknown>) };
  delete rest.entry_path;
  return rest as ResearchContentReader;
}

export function readerBaseSignature(reader: ResearchContentReader | null | undefined): string {
  const fields = readResearchRef(reader);
  return JSON.stringify([
    fields.source_ref ?? "",
    fields.version_ref ?? "",
    fields.selection_path ?? "",
  ]);
}

const DOMAIN_LABELS: Record<string, string> = {
  applied: "已采纳",
  considered: "已考虑",
  deferred: "暂缓处理",
  not_used: "未采用",
  goal_alignment_pending: "目标调整待处理",
  none: "未提出目标变化",
  undetermined: "目标影响尚未确定",
  requires_evolution: "提出目标演化",
  quest: "整个研究项目",
  question: "指定研究问题",
  cycle: "指定研究轮次",
  target: "指定研究工作",
  active: "有效",
  withdrawn: "已撤回",
  idea: "研究思路",
  plan: "研究计划",
  bundle: "执行与证据",
  reasoning: "研究判断",
  companion: "研究助手",
  completed: "已完成",
  skipped: "已跳过",
  requested: "已请求（进行中）",
  next_cycle: "建议进入下一轮",
  complete_quest: "建议结题确认",
  direct: "直达路线",
  deepfetch: "文献深检索",
  obtained: "已有全文",
  abstract_only: "仅摘要",
  missing: "暂无全文",
  pruned: "已移出（保留档案）",
};

export function humanDomainLabel(value: string): string {
  return DOMAIN_LABELS[value] ?? value;
}

export type ParsedStructuredOriginal = {
  record: Record<string, unknown>;
  incomplete: boolean;
  isGuidance: boolean;
  guidanceText: string;
  guidanceStatus: string;
  guidanceStrength: number | null;
  guidanceScopeKind: string | null;
  treatmentCount: number | null;
  constraintRef: string;
  isTreatment: boolean;
  treatmentDisposition: string;
  treatmentGoalImpact: string;
  treatmentRootKind: string;
  visibleFields: Array<{ key: string; label: string; value: string }>;
  keyFindings: Array<{ statement: string; evidenceRefs: string[] }>;
  cruxes: Array<{ problem: string; whyCritical: string }>;
  questionImpacts: Array<{ questionRef: string; statement: string }>;
  metricsRows: OverviewTargetMetricRow[];
};

const STRUCTURED_FIELD_SPECS: ReadonlyArray<readonly [string, string]> = [
  ["title", "标题"],
  ["name", "名称"],
  ["text", "原文"],
  ["summary", "摘要"],
  ["purpose", "研究用途"],
  ["reading_summary", "阅读摘要"],
  ["source", "来源"],
  ["fulltext_status", "全文状态"],
  ["record_ref", "文献标识"],
  ["notes", "备注"],
  ["note", "说明"],
  ["body", "正文"],
  ["markdown", "正文"],
  ["objective", "核心目标"],
  ["completion_criteria", "完成标准"],
  ["background", "背景"],
  ["scope_and_constraints", "范围与约束"],
  ["essence", "核心判断"],
  ["big_picture", "全局理解"],
  ["reframing", "认知重构"],
  ["support_scope", "证据支持范围"],
  ["obligation", "求助事项"],
  ["business_purpose", "研究背景"],
  ["understanding", "对指导的理解"],
  ["reasons", "处理理由"],
  ["changes", "研究变化"],
  ["continuing_work", "后续工作"],
];

export function parseStructuredOriginal(body: string): ParsedStructuredOriginal | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return null;
  }
  const record = parsed as Record<string, unknown>;
  const guidance =
    record.guidance && typeof record.guidance === "object" && !Array.isArray(record.guidance)
      ? (record.guidance as Record<string, unknown>)
      : null;
  const isGuidance = record.meaning === "formally_submitted_guidance";
  const isTreatment = typeof record.disposition === "string" && Boolean(record.guide_ref);
  const scope =
    guidance?.semantic_scope &&
    typeof guidance.semantic_scope === "object" &&
    !Array.isArray(guidance.semantic_scope)
      ? (guidance.semantic_scope as Record<string, unknown>)
      : null;
  const binding =
    record.binding && typeof record.binding === "object" && !Array.isArray(record.binding)
      ? (record.binding as Record<string, unknown>)
      : null;
  const identity =
    binding?.identity &&
    typeof binding.identity === "object" &&
    !Array.isArray(binding.identity)
      ? (binding.identity as Record<string, unknown>)
      : null;

  const incomplete = isGuidance
    ? !readText(guidance?.text) || typeof record.treatment_count !== "number"
    : isTreatment &&
      ["understanding", "reasons", "changes", "continuing_work", "goal_impact"].some(
        (key) => !readText(record[key]),
      );

  const visibleFields: Array<{ key: string; label: string; value: string }> = [];
  for (const [key, label] of STRUCTURED_FIELD_SPECS) {
    if (typeof record[key] === "string" && (record[key] as string).trim() !== "") {
      visibleFields.push({ key, label, value: record[key] as string });
    }
  }

  const keyFindings = Array.isArray(record.key_findings)
    ? record.key_findings
        .filter(
          (item): item is Record<string, unknown> =>
            Boolean(item) && typeof item === "object" && !Array.isArray(item),
        )
        .map((item) => ({
          statement: readText(item.statement),
          evidenceRefs: Array.isArray(item.evidence_refs)
            ? item.evidence_refs.map((ref) => String(ref))
            : [],
        }))
        .filter((item) => item.statement.length > 0)
    : [];

  const cruxes = Array.isArray(record.cruxes)
    ? record.cruxes
        .filter(
          (item): item is Record<string, unknown> =>
            Boolean(item) && typeof item === "object" && !Array.isArray(item),
        )
        .map((item) => ({
          problem: readText(item.problem),
          whyCritical: readText(item.why_critical),
        }))
        .filter((item) => item.problem.length > 0 || item.whyCritical.length > 0)
    : [];

  const questionImpacts = Array.isArray(record.question_impacts)
    ? record.question_impacts
        .filter(
          (item): item is Record<string, unknown> =>
            Boolean(item) && typeof item === "object" && !Array.isArray(item),
        )
        .map((item) => ({
          questionRef: readText(item.question_ref),
          statement: readText(item.statement),
        }))
        .filter((item) => item.questionRef.length > 0 || item.statement.length > 0)
    : [];

  const rawMetricsRows = Array.isArray(record.metrics_rows)
    ? (record.metrics_rows as OverviewTargetMetricRow[])
    : [];

  return {
    record,
    incomplete,
    isGuidance,
    guidanceText: readText(guidance?.text),
    guidanceStatus: readText(record.status),
    guidanceStrength:
      typeof guidance?.strength === "number" && Number.isFinite(guidance.strength)
        ? guidance.strength
        : null,
    guidanceScopeKind: scope ? readText(scope.kind) || null : null,
    treatmentCount:
      typeof record.treatment_count === "number" ? record.treatment_count : null,
    constraintRef: readText(record.constraint_ref),
    isTreatment,
    treatmentDisposition: readText(record.disposition),
    treatmentGoalImpact: readText(record.goal_impact),
    treatmentRootKind: readText(identity?.root_kind),
    visibleFields,
    keyFindings,
    cruxes,
    questionImpacts,
    metricsRows: rawMetricsRows,
  };
}

/* ── Asset Custody Pure Helpers ─────────────────────────────────────── */

export type AssetChangeDraft = {
  kind: "supplement" | "substantive_change" | "correction";
  explanation: string;
  error: string;
  scope: string;
  evidenceRefs: string[];
  impact: AssetChangeImpact[];
  noAffectedWorkExplanation: string;
};

export type AssetHistoryCursor = {
  versionRef: string | null;
  roles: string | null;
  holds: string | null;
  assessments: string | null;
  rolesMore: boolean;
  holdsMore: boolean;
  assessmentsMore: boolean;
};

export const ASSET_CHANGE_KIND_LABELS: Record<AssetChangeKind, string> = {
  initial: "首次保留",
  supplement: "补充",
  substantive_change: "实质变更",
  correction: "更正",
  retirement: "退役",
};

export const ASSET_LIFECYCLE_LABELS: Record<
  "current" | "superseded" | "retired" | "unselected",
  string
> = {
  current: "当前可复用版本",
  superseded: "已有后继版本",
  retired: "已退役",
  unselected: "尚未选为当前版本",
};

export const ASSET_IMPACT_LABELS: Record<AssetChangeImpact["judgment"], string> = {
  unaffected: "不受影响",
  recheck: "需要复核",
  redo: "需要重做",
  unknown: "待核实",
};

export function createEmptyAssetsView(): ResearchAssetsView {
  return {
    loaded: false,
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
    limit: 50,
    total_count: 0,
    has_more: false,
  };
}

export function emptyChangeDraft(versionRef: string | null): AssetChangeDraft {
  return {
    kind: "supplement",
    explanation: "",
    error: "",
    scope: "",
    evidenceRefs: versionRef ? [versionRef] : [],
    impact: [],
    noAffectedWorkExplanation: "",
  };
}

export function emptyHistoryCursor(versionRef: string | null): AssetHistoryCursor {
  return {
    versionRef,
    roles: null,
    holds: null,
    assessments: null,
    rolesMore: versionRef !== null,
    holdsMore: versionRef !== null,
    assessmentsMore: versionRef !== null,
  };
}

export function mergeRows<T>(
  left: readonly T[],
  right: readonly T[],
  key: (value: T) => string,
): T[] {
  const rows = new Map(left.map((value) => [key(value), value]));
  for (const value of right) rows.set(key(value), value);
  return [...rows.values()];
}

export function mergeProjectionHolds(
  current: ResearchAssetsView["holds"],
  incoming: ResearchAssetsView["holds"],
  coveredVersionRefs: Set<string>,
): ResearchAssetsView["holds"] {
  const incomingRefs = new Set(incoming.map((item) => item.hold_ref));
  return mergeRows(
    current.filter(
      (item) =>
        !(
          item.active &&
          coveredVersionRefs.has(item.version_ref) &&
          !incomingRefs.has(item.hold_ref)
        ),
    ),
    incoming,
    (item) => item.hold_ref,
  );
}

export function mergeHoldHistory(
  current: ResearchAssetsView["holds"],
  incoming: ResearchAssetsView["holds"],
): ResearchAssetsView["holds"] {
  const rows = new Map(current.map((item) => [item.hold_ref, item]));
  for (const item of incoming) {
    const existing = rows.get(item.hold_ref);
    if (existing && !existing.active && item.active) continue;
    rows.set(item.hold_ref, item);
  }
  return [...rows.values()];
}

export function mergeResearchAssetPages(
  current: ResearchAssetsView,
  next: ResearchAssetsView,
): ResearchAssetsView {
  const items = mergeRows<ResearchAssetItem>(
    current.items,
    next.items,
    (item) => item.memory_ref,
  );
  return {
    ...current,
    loaded: true,
    revision: Math.max(current.revision, next.revision),
    inventory_revision: next.inventory_revision,
    items,
    custodies: mergeRows(current.custodies, next.custodies, (item) => item.custody_ref),
    roles: mergeRows(current.roles, next.roles, (item) => item.role_ref),
    holds: mergeProjectionHolds(
      current.holds,
      next.holds,
      new Set(next.items.map((item) => item.memory_ref)),
    ),
    release_assessments: mergeRows(
      current.release_assessments,
      next.release_assessments,
      (item) => item.assessment_ref,
    ),
    reference_revision: next.reference_revision,
    total_count: next.total_count,
    has_more: items.length < next.total_count,
  };
}

export function assetErrorCode(caught: unknown): string {
  if (caught instanceof ProductError) return caught.code;
  if (caught instanceof Error && caught.message) return caught.message;
  return "unknown_error";
}
