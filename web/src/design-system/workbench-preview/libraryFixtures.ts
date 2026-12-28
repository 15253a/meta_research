import type { GuidanceStrength, ResearchLibraryEntry } from "@/api";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import type { PreviewScenarioId } from "./scenarios";

/* ── Canonical P3 Entry Order (2A: high-frequency first, questions as archive) ── */

export const P3_ENTRY_ORDER: readonly ResearchLibraryEntry[] = [
  "literature",
  "baselines",
  "datasets",
  "environments",
  "human",
  "questions",
];

export const P3_ENTRY_META: Record<
  ResearchLibraryEntry,
  {
    label: string;
    shortDesc: string;
    emptyTitle: string;
    emptyHint: string;
  }
> = {
  literature: {
    label: "文献",
    shortDesc: "复用文献全文、阅读笔记、跨问题阅读判断，以及 DeepFetch 深检索综述快照。",
    emptyTitle: "当前项目尚未沉淀文献记录",
    emptyHint: "完成 DeepFetch 文献深检索或在研究过程中正式登记文献后，条目会自动汇入这里。",
  },
  baselines: {
    label: "研究方法",
    shortDesc: "沿方法主线、变体与实际实施/评估复用过程、精确指标与产物血缘（含纯定性核查与仅实施记录）。",
    emptyTitle: "当前项目尚未沉淀研究方法与基准",
    emptyHint: "随着首个工作项完成交付并转正，方法主线、变体、精确指标与产物会在此归档。",
  },
  datasets: {
    label: "数据集",
    shortDesc: "查找已有或研究中产生的数据快照，查看来源/派生/引用拓扑，按精确版本读取或浏览目录。",
    emptyTitle: "当前项目尚未登记数据集快照",
    emptyHint: "你可以在右侧「指导与材料」挂载服务器数据目录，或在右上角「底层资产保管」手动登记外链目录。",
  },
  environments: {
    label: "环境与资源",
    shortDesc: "查找仿真与计算运行环境，以及临床设备、实验室和场地等无数字文件的物理环境与使用条件。",
    emptyTitle: "当前项目尚未登记环境与资源",
    emptyHint: "研究团队登记软件运行环境、仿真器或物理实验设施后，会在此展示来源与已知使用条件。",
  },
  human: {
    label: "人类输入",
    shortDesc: "管理已登记工作材料对研究团队的可见性，并回溯历史正式指导、Agent 处理记录与协作求助答复。",
    emptyTitle: "当前项目尚无人类指导或协作记录",
    emptyHint: "点击右上角「发送新指导或材料」即可通过右侧常驻面板下发指导、上传文件或挂载服务器路径。",
  },
  questions: {
    label: "问题档案",
    shortDesc: "面向全部已接纳问题的跨轮次 7 层词法全文检索与各阶段不可变原件归档（树形结构与剪枝请前往「问题树」）。",
    emptyTitle: "当前项目尚未归档研究问题",
    emptyHint: "立项接纳首个研究问题后，其创建依据与历次轮次各阶段原件将完整留档于此。",
  },
};

/* ── Reader Content Models (100% aligned with /api/v1/research-content envelopes) ── */

export type PreviewReaderTextContent = {
  id: string;
  kind: "text";
  title: string;
  sourceRef: string;
  versionRef?: string;
  mediaType: "text/markdown" | "text/plain" | "text/csv" | "text/tab-separated-values";
  custody?: "linked_local" | "managed";
  accessPath?: string | null;
  entryPath?: string | null;
  totalBytes: number;
  /** Chunks simulating real UTF-8 byte-offset pagination (default 16 KiB steps). */
  chunks: Array<{ offset: number; bytes: number; text: string }>;
  downloadable?: boolean;
  citationLabel: string;
};

export type PreviewReaderStructuredSection = {
  heading: string;
  body: string;
};

export type PreviewReaderStructuredContent = {
  id: string;
  kind: "structured_json";
  title: string;
  sourceRef: string;
  versionRef?: string;
  recordKindLabel: string;
  custody?: "linked_local" | "managed";
  /** For guidance records: note when hidden materials were omitted in agent projection. */
  hiddenMaterialNote?: string;
  /** For treatment records: explicit goal impact disclaimer when requires_evolution. */
  goalImpactDisclaimer?: string;
  badges?: Array<{ label: string; tone?: "neutral" | "accent" | "committed" | "caution" | "pending" | "cancelled" }>;
  sections: PreviewReaderStructuredSection[];
  metricsRows?: OverviewTargetMetricRow[];
  metricsTruncated?: boolean;
  metricsTotal?: number;
  rawJson: Record<string, unknown>;
  citationLabel: string;
  /** Optional link to drill into guidance treatments from inside the reader. */
  constraintRefForTreatments?: string;
  treatmentCount?: number;
};

export type PreviewReaderDirectoryEntry = {
  path: string;
  kind: "directory" | "file";
  size?: number | null;
  targetContentId: string;
};

export type PreviewReaderDirectoryContent = {
  id: string;
  kind: "directory";
  title: string;
  rootLabel: string;
  sourceRef: string;
  versionRef?: string;
  entryPath: string | null;
  parentContentId?: string | null;
  custody: "linked_local" | "managed";
  subtreeBytes: number;
  totalItems: number;
  accessPath: string | null;
  accessPathOmittedReason?: string | null;
  items: PreviewReaderDirectoryEntry[];
  citationLabel: string;
  downloadable?: boolean;
};

export type PreviewReaderSelectionsContent = {
  id: string;
  kind: "selections";
  title: string;
  sourceRef: string;
  versionRef: string;
  items: Array<{
    selectionRef: string;
    scopePath: string | null;
    summary: string;
    targetContentId: string;
  }>;
  citationLabel: string;
};

export type PreviewReaderBinaryContent = {
  id: string;
  kind: "binary";
  title: string;
  sourceRef: string;
  versionRef?: string;
  entryPath?: string | null;
  mediaType: string;
  totalBytes: number;
  custody: "linked_local" | "managed";
  accessPath: string | null;
  hint: string;
  citationLabel: string;
};

export type PreviewReaderContent =
  | PreviewReaderTextContent
  | PreviewReaderStructuredContent
  | PreviewReaderDirectoryContent
  | PreviewReaderSelectionsContent
  | PreviewReaderBinaryContent;

/* ── 6 Entry Domain Item Models ── */

export type PreviewLiteraturePaper = {
  paperId: string;
  title: string;
  source: string;
  sourceUrl?: string;
  fulltextStatus: "obtained" | "abstract_only" | "missing";
  questionCount: number;
  judgmentCount: number;
  summary: string;
  readerId: string;
  versionRef?: string;
  selections: Array<{
    selectionRef: string;
    path: string;
    versionRef: string;
    sizeLabel?: string;
    summary: string;
    readerId: string;
  }>;
  notes: Array<{
    referenceRef: string;
    questionRef: string;
    path: string;
    sizeLabel?: string;
    summary: string;
    readerId: string;
  }>;
  judgments: Array<{
    ref: string;
    questionRef: string;
    sourceKind: "deepfetch_revision" | "literature_reference" | "idea" | "plan" | "reasoning";
    fulltextStatus: "obtained" | "abstract_only" | "missing";
    purpose: string;
    summary: string;
    readerId: string;
  }>;
  searchableText: string;
};

export type PreviewLiteratureSnapshot = {
  snapshotRef: string;
  name: string;
  completion: string;
  paperCount: number;
  fulltextCount: number;
  questionRefs: string[];
  summaryExcerpt: string;
  readerId: string;
  searchableText: string;
};

export type PreviewBaselineArtifact = {
  roleRef: string;
  role: "implementation" | "checkpoint" | "log" | "analysis" | "data" | "environment" | "literature" | "result";
  displayName: string;
  subjectKind: "variant_run" | "evaluation_attempt" | "target_commit";
  subjectRef: string;
  versionRef: string;
  selectionPath?: string;
  summary: string;
  readerId: string;
};

export type PreviewBaselineAttempt = {
  evaluationAttemptRef: string;
  variantRunRef: string;
  evaluationRef: string;
  attemptKey: string;
  status: "executed" | "failed";
  summary: string;
  verdict?: string;
  /** Exact verbatim string metrics preserving trailing zeros (attempt preview cap <= 12); null if failed; empty if qualitative. */
  metrics: Array<{ key: string; value_text: string }> | null;
  /** Full metrics section readings (cap <= 64) shown in the dedicated "精确指标表" view. */
  fullMetrics?: Array<{ key: string; value_text: string }>;
  metricsTruncated?: boolean;
  metricsTotal?: number;
  artifactPath?: string;
  artifactReaderId?: string;
  formalRef: string;
};

export type PreviewBaselineRun = {
  variantRunRef: string;
  runKey: string;
  status: "executed" | "failed";
  targetRef: string;
  summary: string;
  runOnly?: boolean;
  formalRef: string;
  readerId?: string;
};

export type PreviewBaselineEvaluation = {
  evaluationRef: string;
  name: string;
  protocolSummary: string;
  requiredMetricKeys: string[];
  summary: string;
  qualitativeOnly?: boolean;
};

export type PreviewBaselineVariant = {
  variantRef: string;
  name: string;
  recipeSummary: string;
  recipe: string;
  runs: PreviewBaselineRun[];
  evaluations: PreviewBaselineEvaluation[];
  attempts: PreviewBaselineAttempt[];
  artifacts: PreviewBaselineArtifact[];
};

export type PreviewBaselineItem = {
  baselineRef: string;
  methodKey: string;
  methodVersion: string;
  identityKind: "explicit_method_version" | "legacy_exact_contract";
  name: string;
  summary: string;
  description: string;
  variants: PreviewBaselineVariant[];
  searchableLayers: Array<{
    level: "variants" | "runs" | "evaluations" | "attempts" | "metrics" | "artifacts";
    ref: string;
    label: string;
    text: string;
    readerId?: string;
  }>;
};

export type PreviewResourceSnapshot = {
  kind: "dataset" | "environment";
  ref: string;
  semanticKey: string;
  name: string;
  meaning: string;
  source: string;
  processing?: string;
  notes: string;
  custody: "linked_local" | "managed" | null;
  /** Declared parent count before Quest visibility filter (may exceed visibleSources.length). */
  sourceCount: number;
  derivedCount: number;
  referenceCount: number;
  visibleSources: Array<{ ref: string; label: string; semanticKey: string }>;
  metadata: Record<string, unknown>;
  /** Undefined for pure physical lab/equipment environments with no digital files. */
  readerId?: string;
  versionRef?: string;
  selections: Array<{ selectionRef: string; versionRef: string; path: string | null; summary: string; readerId: string }>;
  references: Array<{
    referenceRef: string;
    questionRef: string;
    researchRef: string;
    purpose: string;
    notes: string;
    acceptedAt: string;
    readerId?: string;
  }>;
  derived: Array<{ ref: string; label: string; semanticKey: string; summary: string }>;
  searchableText: string;
};

export type PreviewWorkMaterialItem = {
  referenceRef: string;
  alias: string; // Stable M1, M2, ...
  displayName: string;
  kind: "file" | "directory" | "upload";
  absolutePath: string;
  description: string;
  readState: "read" | "not_read";
  visibleToAgents: boolean;
  availability: "available" | "material_missing";
  hostLabel: string;
  registeredAt: string;
  readRangesNote?: string;
  readerId?: string;
};

export type PreviewHumanGuidanceItem = {
  kind: "HumanGuidance";
  ref: string;
  constraintRef: string;
  title: string;
  summary: string;
  strength: GuidanceStrength;
  scopeKind: "quest" | "question" | "cycle" | "target";
  scopeLabel: string;
  status: "active" | "withdrawn";
  createdAt: string;
  readerId: string;
  treatments: Array<{
    treatmentRef: string;
    rootKind: "idea" | "plan" | "bundle" | "reasoning" | "companion";
    disposition: "applied" | "considered" | "deferred" | "goal_alignment_pending";
    goalImpact: "none" | "undetermined" | "requires_evolution";
    summary: string;
    createdAt: string;
    readerId: string;
  }>;
  searchableText: string;
};

export type PreviewHumanRequestArchiveItem = {
  kind: "HumanRequest";
  ref: string;
  requestRef: string;
  title: string;
  summary: string;
  status: "open" | "satisfied" | "declined" | "withdrawn";
  responseCount: number;
  createdAt: string;
  readerId: string;
  responses: Array<{
    responseRef: string;
    decision: "provided" | "declined" | "deferred";
    summary: string;
    decidedAt: string;
    readerId: string;
    uploads?: Array<{ path: string; mediaType: string; sizeLabel: string; readerId: string }>;
  }>;
  searchableText: string;
};

export type PreviewHumanArchiveItem = PreviewHumanGuidanceItem | PreviewHumanRequestArchiveItem;

export type PreviewQuestionArchiveStageCommit = {
  ref: string;
  stage: "idea" | "plan" | "bundle" | "reasoning";
  disposition: string;
  summary: string;
  contentState: "available" | "not_committed";
  readerId?: string;
};

export type PreviewQuestionArchiveCycle = {
  cycleRef: string;
  round: number;
  label: string;
  status: string;
  currentStage: "idea" | "plan" | "bundle" | "reasoning";
  cycleFocus: string;
  summary: string;
  targetCounts: {
    committed: number;
    running: number;
    pending: number;
    semantic_barrier: number;
    technical_blocker: number;
    cancelled: number;
  };
  stages: PreviewQuestionArchiveStageCommit[];
};

export type PreviewQuestionArchiveItem = {
  questionRef: string;
  parentQuestionRef: string | null;
  title: string;
  status: "active" | "pruned";
  summary: string;
  summarySource: "reasoning" | "objective";
  latestOutcomeOneLine: string | null;
  readerId: string;
  creationBasisReaderId?: string;
  cycles: PreviewQuestionArchiveCycle[];
  /** 7-layer lexical search corpus (priority: reasoning < target < plan < bundle < idea < cycle < question). */
  searchLayers: Array<{
    level: "reasoning" | "target" | "plan" | "bundle" | "idea" | "cycle" | "question";
    ref: string;
    label: string;
    text: string;
    readerId: string;
    cycleRef?: string;
  }>;
};

/* ── Global RM Custody Inventory Models (4A: Advanced Custody Drawer) ── */

export type PreviewCustodyHold = {
  holdRef: string;
  reason: string;
  active: boolean;
  placedAt: string;
  releasedAt: string | null;
  placementReceiptRef: string;
  releaseReceiptRef: string | null;
};

export type PreviewCustodyRole = {
  roleRef: string;
  role: "quest_source_material" | "evidence";
  questRef: string;
  acceptedAt: string;
  receiptRef: string;
};

export type PreviewCustodyChange = {
  changeRef: string;
  kind: "initial" | "supplement" | "substantive_change" | "correction" | "retirement";
  versionRef: string;
  predecessorVersionRef: string | null;
  explanation: string;
  error?: string;
  scope?: string;
  impact?: Array<{
    workRef: string;
    judgment: "unaffected" | "recheck" | "redo" | "unknown";
    explanation: string;
  }>;
  noAffectedWorkExplanation?: string;
  acceptedAt: string;
  receiptRef: string;
};

export type PreviewCustodyAssetVersion = {
  assetRef: string;
  versionRef: string;
  memoryRef: string;
  versionNumber: number;
  lifecycleRevision: number;
  state: "current" | "superseded" | "retired";
  predecessorVersionRef: string | null;
  successorVersionRefs: string[];
  sourceKind: "text" | "file" | "directory" | "local_path" | "repository" | "link" | "system_artifact";
  displayName: string;
  mediaType: string;
  byteCount: number;
  custodyModes: Array<"managed" | "linked_local">;
  sourceLocator: string | null;
  integrity: "verified" | "failed" | "pending";
  availability: "available" | "unavailable";
  acceptedAt: string;
  /** True for system owner-managed formal content that cannot be retired. */
  isOwnerManagedContent?: boolean;
  activeReferenceRefs: string[];
  roles: PreviewCustodyRole[];
  holds: PreviewCustodyHold[];
  changes: PreviewCustodyChange[];
  receiptRef: string;
  contentHashPreview: string;
  lastReleaseAssessment?: {
    assessmentRef: string;
    eligible: boolean;
    reasonCodes: string[];
    assessedAt: string;
    referenceRevision: number;
  };
  readerId?: string;
};

export type PreviewResearchLibraryData = {
  questRef: string | null;
  questTitle: string;
  queryRevision: string;
  referenceRevision: number;
  papers: PreviewLiteraturePaper[];
  snapshots: PreviewLiteratureSnapshot[];
  baselines: PreviewBaselineItem[];
  datasets: PreviewResourceSnapshot[];
  environments: PreviewResourceSnapshot[];
  workMaterials: PreviewWorkMaterialItem[];
  humanItems: PreviewHumanArchiveItem[];
  questions: PreviewQuestionArchiveItem[];
  contents: Record<string, PreviewReaderContent>;
  custodyAssets: PreviewCustodyAssetVersion[];
};

/* ── Realistic Lexical Matcher (mirrors rg_semantic_search.py semantics) ── */

export function matchLexicalQuery(
  rawQuery: string,
  text: string,
): { matched: boolean; snippet: string } {
  const cleaned = rawQuery.trim();
  if (!cleaned) return { matched: true, snippet: "" };

  const lowerText = text.toLowerCase();
  const quotedPhrases: string[] = [];
  const remainder = cleaned.replace(/"([^"]+)"/g, (_, phrase: string) => {
    const p = phrase.trim().toLowerCase();
    if (p) quotedPhrases.push(p);
    return " ";
  });

  // All double-quoted exact phrases must match
  for (const phrase of quotedPhrases) {
    if (!lowerText.includes(phrase)) {
      return { matched: false, snippet: "" };
    }
  }

  // Split mixed CJK / ASCII tokens
  const tokens =
    remainder
      .toLowerCase()
      .match(/[\u4e00-\u9fff]+|[a-z0-9][a-z0-9._:/-]*/g)
      ?.slice(0, 32) ?? [];

  if (tokens.length === 0) {
    const anchor = quotedPhrases[0] ?? "";
    return { matched: true, snippet: extractSnippet(text, anchor) };
  }

  let hits = 0;
  let firstAnchor = quotedPhrases[0] ?? "";
  for (const token of tokens) {
    let hit = lowerText.includes(token);
    // CJK >= 4 chars: tolerant 2-gram ordered coverage >= 50% (mirrors _match_cjk_lis_bigrams)
    if (!hit && /^[\u4e00-\u9fff]{4,}$/.test(token)) {
      const bigrams: string[] = [];
      for (let i = 0; i < token.length - 1; i += 1) {
        bigrams.push(token.slice(i, i + 2));
      }
      let cursor = 0;
      let matchedBigrams = 0;
      for (const bg of bigrams) {
        const idx = lowerText.indexOf(bg, cursor);
        if (idx >= 0) {
          matchedBigrams += 1;
          cursor = idx + 1;
        }
      }
      if (matchedBigrams / bigrams.length >= 0.5) {
        hit = true;
      }
    }
    if (hit) {
      hits += 1;
      if (!firstAnchor) firstAnchor = token;
    }
  }

  const required = tokens.length <= 2 ? tokens.length : Math.max(2, Math.ceil(tokens.length / 2));
  if (hits < required) return { matched: false, snippet: "" };
  return { matched: true, snippet: extractSnippet(text, firstAnchor) };
}

function extractSnippet(text: string, anchor: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (!flat) return "";
  if (!anchor) return flat.slice(0, 140) + (flat.length > 140 ? "…" : "");
  const idx = flat.toLowerCase().indexOf(anchor.toLowerCase());
  if (idx < 0) return flat.slice(0, 140) + (flat.length > 140 ? "…" : "");
  const start = Math.max(0, idx - 36);
  const end = Math.min(flat.length, start + 140);
  return `${start > 0 ? "…" : ""}${flat.slice(start, end)}${end < flat.length ? "…" : ""}`;
}

/* ── Rich Multi-Scenario Fixtures ── */

function buildGlobalCustodyAssets(questRef: string): PreviewCustodyAssetVersion[] {
  return [
    {
      assetRef: "ast_01j9k0edf",
      versionRef: "ver_01j9k0_edf",
      memoryRef: "ver_01j9k0_edf",
      versionNumber: 1,
      lifecycleRevision: 1,
      state: "current",
      predecessorVersionRef: null,
      successorVersionRefs: [],
      sourceKind: "directory",
      displayName: "sleep-edf-extended",
      mediaType: "inode/directory",
      byteCount: 14_820_410_368,
      custodyModes: ["linked_local"],
      sourceLocator: "/data/sleep-edf-extended",
      integrity: "verified",
      availability: "available",
      acceptedAt: "2026-12-24 16:40",
      activeReferenceRefs: ["ds_sleep_edf_raw", "q_01j9k1"],
      roles: [
        {
          roleRef: "role_01j9k0_01",
          role: "quest_source_material",
          questRef,
          acceptedAt: "2026-12-24 16:42",
          receiptRef: "rcpt_rg_role_01",
        },
      ],
      holds: [],
      changes: [
        {
          changeRef: "chg_01j9k0_init",
          kind: "initial",
          versionRef: "ver_01j9k0_edf",
          predecessorVersionRef: null,
          explanation: "登记宿主机 Sleep-EDF Extended 本地只读外链目录（39 受试者，零副本拷贝）。",
          acceptedAt: "2026-12-24 16:40",
          receiptRef: "rcpt_rm_chg_01",
        },
      ],
      receiptRef: "rcpt_rm_ver_01j9k0_edf",
      contentHashPreview: "managed-dir-manifest",
      readerId: "cnt_dir_sleep_edf_root",
    },
    {
      assetRef: "ast_01j9k4f5",
      versionRef: "ver_01j9k4_f5",
      memoryRef: "ver_01j9k4_f5",
      versionNumber: 2,
      lifecycleRevision: 2,
      state: "current",
      predecessorVersionRef: "ver_01j9k4_f5_v1",
      successorVersionRefs: [],
      sourceKind: "text",
      displayName: "fold5_ablation_summary.md",
      mediaType: "text/markdown; charset=utf-8",
      byteCount: 48_640,
      custodyModes: ["managed"],
      sourceLocator: null,
      integrity: "verified",
      availability: "available",
      acceptedAt: "2026-12-25 14:22",
      activeReferenceRefs: ["cmt_01j9k9f5", "q_01j9k4"],
      roles: [
        {
          roleRef: "role_01j9k4_02",
          role: "evidence",
          questRef,
          acceptedAt: "2026-12-25 14:25",
          receiptRef: "rcpt_rg_role_02",
        },
      ],
      holds: [
        {
          holdRef: "hold_01j9k4_audit",
          reason: "论文审稿复核期保留精确五折消融读数",
          active: true,
          placedAt: "2026-12-25 15:00",
          releasedAt: null,
          placementReceiptRef: "rcpt_rm_hold_01",
          releaseReceiptRef: null,
        },
      ],
      changes: [
        {
          changeRef: "chg_01j9k4_v1",
          kind: "initial",
          versionRef: "ver_01j9k4_f5_v1",
          predecessorVersionRef: null,
          explanation: "第 2 轮初版 5 折对照草稿。",
          acceptedAt: "2026-12-25 11:10",
          receiptRef: "rcpt_rm_chg_02a",
        },
        {
          changeRef: "chg_01j9k4_v2",
          kind: "supplement",
          versionRef: "ver_01j9k4_f5",
          predecessorVersionRef: "ver_01j9k4_f5_v1",
          explanation: "补齐随机种子 seed=42/1024/2048 标准差与去 δ 频带消融逐折读数。",
          acceptedAt: "2026-12-25 14:22",
          receiptRef: "rcpt_rm_chg_02b",
        },
      ],
      receiptRef: "rcpt_rm_ver_01j9k4_f5",
      contentHashPreview: "exact-managed-object",
      readerId: "cnt_doc_fold5_summary",
    },
    {
      assetRef: "ast_01j9k3proto",
      versionRef: "ver_01j9k3_proto",
      memoryRef: "ver_01j9k3_proto",
      versionNumber: 1,
      lifecycleRevision: 1,
      state: "current",
      predecessorVersionRef: null,
      successorVersionRefs: [],
      sourceKind: "file",
      displayName: "cross_center_protocols.csv",
      mediaType: "text/csv; charset=utf-8",
      byteCount: 14_540,
      custodyModes: ["managed"],
      sourceLocator: null,
      integrity: "verified",
      availability: "available",
      acceptedAt: "2026-12-25 12:18",
      activeReferenceRefs: ["cmt_01j9k9p3"],
      roles: [
        {
          roleRef: "role_01j9k3_01",
          role: "evidence",
          questRef,
          acceptedAt: "2026-12-25 12:20",
          receiptRef: "rcpt_rg_role_03",
        },
      ],
      holds: [],
      changes: [
        {
          changeRef: "chg_01j9k3_init",
          kind: "initial",
          versionRef: "ver_01j9k3_proto",
          predecessorVersionRef: null,
          explanation: "12 篇跨中心临床滤波协议逐篇人工复核表。",
          acceptedAt: "2026-12-25 12:18",
          receiptRef: "rcpt_rm_chg_03",
        },
      ],
      receiptRef: "rcpt_rm_ver_01j9k3_proto",
      contentHashPreview: "exact-managed-object",
      readerId: "cnt_doc_protocols_csv",
    },
    {
      assetRef: "ast_01j9k8scratch",
      versionRef: "ver_01j9k8_draft",
      memoryRef: "ver_01j9k8_draft",
      versionNumber: 1,
      lifecycleRevision: 1,
      state: "current",
      predecessorVersionRef: null,
      successorVersionRefs: [],
      sourceKind: "text",
      displayName: "deprecated_bandpass_notes.md",
      mediaType: "text/markdown; charset=utf-8",
      byteCount: 2_480,
      custodyModes: ["managed"],
      sourceLocator: null,
      integrity: "verified",
      availability: "available",
      acceptedAt: "2026-12-24 19:05",
      activeReferenceRefs: [],
      roles: [],
      holds: [],
      changes: [
        {
          changeRef: "chg_01j9k8_init",
          kind: "initial",
          versionRef: "ver_01j9k8_draft",
          predecessorVersionRef: null,
          explanation: "早期参数探索手记（未被任何正式结论引用，可演示安全评估与审慎退役）。",
          acceptedAt: "2026-12-24 19:05",
          receiptRef: "rcpt_rm_chg_04",
        },
      ],
      receiptRef: "rcpt_rm_ver_01j9k8_draft",
      contentHashPreview: "exact-managed-object",
    },
  ];
}

export function buildResearchLibraryForScenario(
  scenarioId: PreviewScenarioId,
): PreviewResearchLibraryData {
  if (scenarioId === "empty_onboarding") {
    return {
      questRef: null,
      questTitle: "",
      queryRevision: "qrev_000000000000",
      referenceRevision: 1,
      papers: [],
      snapshots: [],
      baselines: [],
      datasets: [],
      environments: [],
      workMaterials: [],
      humanItems: [],
      questions: [],
      contents: {},
      custodyAssets: buildGlobalCustodyAssets("quest_demo_global"),
    };
  }

  const questRef = "quest_01j9k0";
  const isEnded = scenarioId === "ended";
  const isAwaiting = scenarioId === "awaiting_completion";

  const contents: Record<string, PreviewReaderContent> = {
    cnt_doc_fold5_summary: {
      id: "cnt_doc_fold5_summary",
      kind: "text",
      title: "fold5_ablation_summary.md",
      sourceRef: "ver_01j9k4_f5",
      versionRef: "ver_01j9k4_f5",
      mediaType: "text/markdown",
      custody: "managed",
      accessPath: null,
      entryPath: "fold5_ablation_summary.md",
      totalBytes: 48_640,
      downloadable: true,
      citationLabel: "fold5_ablation_summary.md (ver_01j9k4_f5)",
      chunks: [
        {
          offset: 0,
          bytes: 16_384,
          text: [
            "# 第 2 轮 · 五折跨被试四频段鲁棒分位归一化消融记录",
            "",
            "> **事实声明**：全部指标按原始结果文件字面量保留四位小数尾零，未进行浮点舍入。",
            "",
            "## 1. 核心对照读数（5 折留一折跨被试）",
            "",
            "| 方法变体 | Macro F1 | N1 F1 | Cohen κ | 相对基线增量 | 跨种子 Std |",
            "| :--- | ---: | ---: | ---: | ---: | ---: |",
            "| 全局 Z-score 基线 (`v1`) | `0.7420` | `0.4120` | `0.7080` | — | `0.0020` |",
            "| 四频段鲁棒分位归一化 (`v2`) | `0.7840` | `0.4890` | `0.7500` | `+0.0420` | `0.0010` |",
            "| 消融：去除 δ 频带分位校准 | `0.7610` | `0.4510` | `0.7290` | `-0.0230` | `0.0020` |",
            "| 消融：去除在线滑窗平滑 | `0.7790` | `0.4760` | `0.7440` | `-0.0050` | `0.0010` |",
            "",
            "## 2. 机理分析与关键发现",
            "",
            "- **δ 频带跨被试幅值漂移**：39 名受试者的 δ 频段（0.5–4 Hz）四分位距跨度达到 **3.4 倍**；全局 Z-score 直接被低频高幅值主导，导致 N1 浅睡的 θ/α 过渡能量被系统性压扁。",
            "- **零额外推理延迟**：频带分位统计在 30s epoch 滑窗内以纯 NumPy 矢量化完成，单晚 8 小时整夜记录前处理耗时 `< 18 ms`，无需重训主干网络。",
          ].join("\n"),
        },
        {
          offset: 16_384,
          bytes: 16_384,
          text: [
            "",
            "## 3. 逐折明细（Fold 1 – Fold 5）",
            "",
            "| Fold | 受试者数 | Z-score Macro F1 | 四频段 Macro F1 | N1 F1 提升 |",
            "| :--- | ---: | ---: | ---: | ---: |",
            "| Fold 1 | 8 | `0.7480` | `0.7910` | `+0.0810` |",
            "| Fold 2 | 8 | `0.7310` | `0.7760` | `+0.0720` |",
            "| Fold 3 | 8 | `0.7460` | `0.7880` | `+0.0790` |",
            "| Fold 4 | 8 | `0.7390` | `0.7800` | `+0.0740` |",
            "| Fold 5 | 7 | `0.7460` | `0.7850` | `+0.0790` |",
            "",
            "- 全部 5 折均出现正向增益，未观察到单折退化。",
          ].join("\n"),
        },
        {
          offset: 32_768,
          bytes: 15_872,
          text: [
            "",
            "## 4. 已知科学边界（非程序故障）",
            "",
            "- 在抽检的 18 段异常低分夜间片段中，**14 段存在连续 >90s 的硬件电极脱落削顶**（饱和率 >15%）。",
            "- 当信号缺失率超过 15% 时，任何纯归一化预处理都跌破可辨识下界；建议在后续子课题中引入前置质控门限而非强行推理。",
            "",
            "— 文件末尾（已完整读取 48.6 KB / 48.6 KB）",
          ].join("\n"),
        },
      ],
    },
    cnt_doc_protocols_csv: {
      id: "cnt_doc_protocols_csv",
      kind: "text",
      title: "cross_center_protocols.csv",
      sourceRef: "ver_01j9k3_proto",
      versionRef: "ver_01j9k3_proto",
      mediaType: "text/csv",
      custody: "managed",
      accessPath: null,
      entryPath: "cross_center_protocols.csv",
      totalBytes: 14_540,
      downloadable: true,
      citationLabel: "cross_center_protocols.csv (ver_01j9k3_proto)",
      chunks: [
        {
          offset: 0,
          bytes: 14_540,
          text: [
            "paper_id,center_name,sampling_hz,highpass_hz,filter_order,notch_hz,artifact_policy",
            "doi:10.1038/s41746-021-00440-5,Sleep-EDF/MASS,100,0.3,4th-Butterworth,50,manual_clip_500uV",
            "doi:10.1109/TNSRE.2022.3147260,SHHS-1,125,0.5,2nd-Butterworth,60,unspecified",
            "doi:10.1109/TNSRE.2017.2721116,Sleep-EDF-20,100,0.5,unspecified,50,drop_unknown_epochs",
            "doi:10.1109/TNSRE.2021.3076234,ISRUC-S3,200,0.3,4th-Butterworth,50,bandpass_0.3_35",
          ].join("\n"),
        },
      ],
    },
    cnt_doc_deepfetch_summary: {
      id: "cnt_doc_deepfetch_summary",
      kind: "text",
      title: "DeepFetch 文献深检索综述 · summary.md",
      sourceRef: "literature_snapshot_01j9k1a",
      versionRef: "literature_snapshot_01j9k1a",
      mediaType: "text/markdown",
      custody: "managed",
      accessPath: null,
      entryPath: "summary.md",
      totalBytes: 24_120,
      downloadable: false,
      citationLabel: "DeepFetch 快照 literature_snapshot_01j9k1a",
      chunks: [
        {
          offset: 0,
          bytes: 16_384,
          text: [
            "# 跨医院 EEG 睡眠分期域偏移文献深检索综述（DeepFetch #1）",
            "",
            "- **覆盖范围**：共检索并筛选 14 篇核心同行评审论文，其中 **11 篇获取完整全文**，3 篇仅摘要。",
            "- **关联问题**：`q_01j9k1`（根问题）、`q_01j9k4`（频段归一化消融）。",
            "",
            "## 共识与空白点",
            "",
            "1. **跨中心掉点主要来自低频幅值漂移与滤波协议不一致**（Perslev et al., 2021; Phan et al., 2022）。",
            "2. **N1 浅睡阶段最敏感**：超过 70% 的跨医院 F1 损失集中在 N1 ↔ Wake 与 N1 ↔ N2 边界。",
            "3. **现有文献缺口**：多数域自适应方案依赖目标医院无标签整夜数据重新微调网络，缺乏零延迟、免重训的前置频带鲁棒归一化对照。",
          ].join("\n"),
        },
        {
          offset: 16_384,
          bytes: 7_736,
          text: [
            "",
            "## 纳入核心文献清单（节选）",
            "",
            "- **U-Sleep** (`doi:10.1038/s41746-021-00440-5`)：19,924 条多中心记录证明通道与采样率泛化能力，但未剥离前置高通阶数差异。",
            "- **SleepTransformer** (`doi:10.1109/TNSRE.2022.3147260`)：时频谱图输入下对 δ/θ 能量尺度敏感。",
            "- **AttnSleep** (`doi:10.1109/TNSRE.2021.3076234`)：多分辨率卷积对硬件电极脱落片段极易产生高置信误判。",
          ].join("\n"),
        },
      ],
    },
    cnt_lit_usleep_note: {
      id: "cnt_lit_usleep_note",
      kind: "text",
      title: "U-Sleep 跨中心协议阅读笔记",
      sourceRef: "literature_reference_usleep_01",
      versionRef: "ver_lit_usleep_note",
      mediaType: "text/markdown",
      custody: "managed",
      accessPath: null,
      entryPath: "notes/usleep_protocol_notes.md",
      totalBytes: 4_820,
      downloadable: true,
      citationLabel: "U-Sleep 阅读笔记 (doi:10.1038/s41746-021-00440-5)",
      chunks: [
        {
          offset: 0,
          bytes: 4_820,
          text: [
            "# U-Sleep（Perslev et al., npj Digital Medicine 2021）阅读笔记",
            "",
            "- **文献标识**：`doi:10.1038/s41746-021-00440-5`",
            "- **核心借鉴**：全卷积重采样至 128Hz 统一输入，采用受试者级中位数与四分位距（IQR）缩放抑制极端伪迹。",
            "- **对本研究的直接启发**：U-Sleep 仅做**全频段** IQR 缩放，仍会被 0.5–4 Hz 高幅值 δ 波牵制；我们据此提出**按 δ/θ/α/β 四频段分别做鲁棒分位归一化**。",
          ].join("\n"),
        },
      ],
    },
    cnt_lit_usleep_pdf: {
      id: "cnt_lit_usleep_pdf",
      kind: "binary",
      title: "Perslev_2021_USleep_Fulltext.pdf",
      sourceRef: "literature_usleep_01",
      versionRef: "ver_lit_usleep_pdf",
      entryPath: "Perslev_2021_USleep_Fulltext.pdf",
      mediaType: "application/pdf",
      totalBytes: 3_421_880,
      custody: "managed",
      accessPath: "/var/lib/meta-research/run/content-views/lit_usleep/Perslev_2021_USleep_Fulltext.pdf",
      hint: "这是受管只读 PDF 原件（单二进制文件豁免 256 MiB 目录缓存上限），可原位访问只读路径或直接下载。",
      citationLabel: "Perslev_2021_USleep_Fulltext.pdf (ver_lit_usleep_pdf)",
    },
    cnt_dir_sleep_edf_root: {
      id: "cnt_dir_sleep_edf_root",
      kind: "directory",
      title: "Sleep-EDF Extended 匿名受试者波形目录",
      rootLabel: "sleep-edf-extended",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      entryPath: null,
      parentContentId: null,
      custody: "linked_local",
      subtreeBytes: 14_820_410_368,
      totalItems: 4,
      accessPath: "/data/sleep-edf-extended",
      accessPathOmittedReason: null,
      downloadable: true,
      citationLabel: "数据集目录 /data/sleep-edf-extended (ver_01j9k0_edf)",
      items: [
        { path: "subjects", kind: "directory", size: 14_819_980_000, targetContentId: "cnt_dir_sleep_edf_subjects" },
        { path: "splits", kind: "directory", size: 412_000, targetContentId: "cnt_dir_sleep_edf_splits" },
        { path: "README.md", kind: "file", size: 6_420, targetContentId: "cnt_file_sleep_edf_readme" },
        { path: "cohort_manifest.csv", kind: "file", size: 11_948, targetContentId: "cnt_doc_protocols_csv" },
      ],
    },
    cnt_dir_sleep_edf_subjects: {
      id: "cnt_dir_sleep_edf_subjects",
      kind: "directory",
      title: "Sleep-EDF Extended · subjects/",
      rootLabel: "sleep-edf-extended",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      entryPath: "subjects",
      parentContentId: "cnt_dir_sleep_edf_root",
      custody: "linked_local",
      subtreeBytes: 14_819_980_000,
      totalItems: 3,
      accessPath: "/data/sleep-edf-extended/subjects",
      accessPathOmittedReason: null,
      downloadable: true,
      citationLabel: "/data/sleep-edf-extended/subjects",
      items: [
        { path: "subjects/sub-01", kind: "directory", size: 382_400_000, targetContentId: "cnt_dir_sleep_edf_sub01" },
        { path: "subjects/SC4001E0-PSG.edf", kind: "file", size: 48_234_496, targetContentId: "cnt_bin_edf_sample" },
        { path: "subjects/SC4001EC-Hypnogram.edf", kind: "file", size: 18_432, targetContentId: "cnt_bin_edf_sample" },
      ],
    },
    cnt_dir_sleep_edf_sub01: {
      id: "cnt_dir_sleep_edf_sub01",
      kind: "directory",
      title: "Sleep-EDF Extended · subjects/sub-01/",
      rootLabel: "sleep-edf-extended",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      entryPath: "subjects/sub-01",
      parentContentId: "cnt_dir_sleep_edf_subjects",
      custody: "linked_local",
      subtreeBytes: 382_400_000,
      totalItems: 2,
      accessPath: "/data/sleep-edf-extended/subjects/sub-01",
      accessPathOmittedReason: null,
      downloadable: true,
      citationLabel: "/data/sleep-edf-extended/subjects/sub-01",
      items: [
        { path: "subjects/sub-01/SC4001E0-PSG.edf", kind: "file", size: 48_234_496, targetContentId: "cnt_bin_edf_sample" },
        { path: "subjects/sub-01/README.md", kind: "file", size: 6_420, targetContentId: "cnt_file_sleep_edf_readme" },
      ],
    },
    cnt_dir_sleep_edf_splits: {
      id: "cnt_dir_sleep_edf_splits",
      kind: "directory",
      title: "Sleep-EDF Extended · splits/",
      rootLabel: "sleep-edf-extended",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      entryPath: "splits",
      parentContentId: "cnt_dir_sleep_edf_root",
      custody: "linked_local",
      subtreeBytes: 412_000,
      totalItems: 1,
      accessPath: "/data/sleep-edf-extended/splits",
      accessPathOmittedReason: null,
      downloadable: true,
      citationLabel: "/data/sleep-edf-extended/splits",
      items: [
        { path: "splits/fold5_subject_ids.csv", kind: "file", size: 14_540, targetContentId: "cnt_doc_protocols_csv" },
      ],
    },
    cnt_file_sleep_edf_readme: {
      id: "cnt_file_sleep_edf_readme",
      kind: "text",
      title: "README.md",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      mediaType: "text/markdown",
      custody: "linked_local",
      accessPath: "/data/sleep-edf-extended/README.md",
      entryPath: "README.md",
      totalBytes: 6_420,
      downloadable: true,
      citationLabel: "/data/sleep-edf-extended/README.md",
      chunks: [
        {
          offset: 0,
          bytes: 6_420,
          text: [
            "# Sleep-EDF Extended 本地只读外链说明",
            "",
            "- **托管方式**：`linked_local`（原位只读外链，零副本拷贝，可在宿主机目录按需补充新受试者队列）。",
            "- **通道与采样率**：Fpz-Cz / Pz-Oz 双导联 EEG，100 Hz 采样，AASM / R&K 30 秒睡眠分期标注。",
            "- **隐私合规**：已彻底去除姓名与就诊号，仅保留匿名受试者编号。",
          ].join("\n"),
        },
      ],
    },
    cnt_bin_edf_sample: {
      id: "cnt_bin_edf_sample",
      kind: "binary",
      title: "SC4001E0-PSG.edf",
      sourceRef: "dataset_sleep_edf_raw",
      versionRef: "ver_01j9k0_edf",
      entryPath: "subjects/SC4001E0-PSG.edf",
      mediaType: "application/octet-stream",
      totalBytes: 48_234_496,
      custody: "linked_local",
      accessPath: "/data/sleep-edf-extended/subjects/SC4001E0-PSG.edf",
      hint: "二进制生理信号 EDF 原件，支持原位读取宿主机只读路径或直接下载原件；衍生特征请写入独立工作空间。",
      citationLabel: "/data/sleep-edf-extended/subjects/SC4001E0-PSG.edf",
    },
    cnt_dir_managed_oversized: {
      id: "cnt_dir_managed_oversized",
      kind: "directory",
      title: "四频段归一化缓存特征目录（超 256 MiB 受管目录）",
      rootLabel: "band4-features-v2",
      sourceRef: "dataset_band4_features",
      versionRef: "ver_ds_band4_v2",
      entryPath: null,
      parentContentId: null,
      custody: "managed",
      subtreeBytes: 612_480_000,
      totalItems: 2,
      accessPath: null,
      accessPathOmittedReason: "subtree_exceeds_limit",
      downloadable: true,
      citationLabel: "受管特征快照 dataset_band4_features (ver_ds_band4_v2)",
      items: [
        { path: "fold1_summary", kind: "directory", size: 84_120_000, targetContentId: "cnt_dir_managed_subfold" },
        { path: "feature_schema.md", kind: "file", size: 6_420, targetContentId: "cnt_file_sleep_edf_readme" },
      ],
    },
    cnt_dir_managed_subfold: {
      id: "cnt_dir_managed_subfold",
      kind: "directory",
      title: "四频段归一化缓存特征目录 · fold1_summary/",
      rootLabel: "band4-features-v2",
      sourceRef: "dataset_band4_features",
      versionRef: "ver_ds_band4_v2",
      entryPath: "fold1_summary",
      parentContentId: "cnt_dir_managed_oversized",
      custody: "managed",
      subtreeBytes: 84_120_000,
      totalItems: 1,
      accessPath: "/var/lib/meta-research/run/content-views/band4_f1/fold1_summary",
      accessPathOmittedReason: null,
      downloadable: true,
      citationLabel: "dataset_band4_features · fold1_summary/",
      items: [
        { path: "fold1_summary/fold5_ablation_summary.md", kind: "file", size: 48_640, targetContentId: "cnt_doc_fold5_summary" },
      ],
    },
    cnt_sel_band4_multi: {
      id: "cnt_sel_band4_multi",
      kind: "selections",
      title: "四频段归一化 5 折数据集 · 多范围选区",
      sourceRef: "dataset_band4_features",
      versionRef: "ver_ds_band4_v2",
      citationLabel: "dataset_band4_features (多选区)",
      items: [
        {
          selectionRef: "sel_band4_01",
          scopePath: "fold1_summary",
          summary: "Fold 1 受管缓存特征子目录（84.1 MB，已展开本地只读路径）",
          targetContentId: "cnt_dir_managed_subfold",
        },
        {
          selectionRef: "sel_band4_02",
          scopePath: null,
          summary: "整个受管特征快照根目录（612.5 MB，超出整目录直挂上限，可逐层浏览）",
          targetContentId: "cnt_dir_managed_oversized",
        },
      ],
    },
    cnt_env_pytorch_readme: {
      id: "cnt_env_pytorch_readme",
      kind: "text",
      title: "PyTorch 2.5 + MNE-Python 1.8 运行环境说明",
      sourceRef: "env_pytorch_mne_v1",
      versionRef: "ver_env_mne_v1",
      mediaType: "text/markdown",
      custody: "managed",
      accessPath: null,
      entryPath: "environment.yml",
      totalBytes: 3_120,
      downloadable: true,
      citationLabel: "环境快照 env_pytorch_mne_v1 (ver_env_mne_v1)",
      chunks: [
        {
          offset: 0,
          bytes: 3_120,
          text: [
            "# PyTorch 2.5 + MNE-Python 1.8 计算环境配置",
            "",
            "```yaml",
            "name: sleep-eeg-r9",
            "dependencies:",
            "  - python=3.11.10",
            "  - pytorch=2.5.1+cu124",
            "  - mne=1.8.0",
            "  - scipy=1.14.1",
            "  - scikit-learn=1.5.2",
            "```",
            "",
            "- **硬件基线**：NVIDIA A100 80GB × 1，确定性种子固定 (`CUBLAS_WORKSPACE_CONFIG=:4096:8`)。",
          ].join("\n"),
        },
      ],
    },
    cnt_human_guidance_01: {
      id: "cnt_human_guidance_01",
      kind: "structured_json",
      title: "正式指导 · 优先检验零延迟前置频带归一化并保留原始尾零读数",
      sourceRef: "soft_constraint_01j9k4g",
      recordKindLabel: "正式主动指导",
      hiddenMaterialNote:
        "注：后端读取单条指导原文时会按 Agent 视图过滤已隐藏材料；若需管理被隐藏的工作材料，请在「人类输入」顶部工作材料区操作。",
      badges: [
        { label: "有效", tone: "committed" },
        { label: "力度 4 · 强烈要求", tone: "accent" },
        { label: "作用范围：指定研究问题", tone: "neutral" },
      ],
      sections: [
        {
          heading: "正式指导原文",
          body: "第 2 轮不要继续堆叠更深网络重训，请优先验证免重训、零额外推理延迟的频段鲁棒分位归一化；所有 F1 与标准差读数必须原样保留四位小数尾零，便于直接对照临床基线。",
        },
        {
          heading: "随附研究材料（当前对研究可见）",
          body: "M1 · sleep-edf-extended 本地外链目录；M2 · 临床滤波协议复核参考清单.pdf",
        },
      ],
      constraintRefForTreatments: "soft_constraint_01j9k4g",
      treatmentCount: 2,
      citationLabel: "正式指导 soft_constraint_01j9k4g",
      rawJson: {
        constraint_ref: "soft_constraint_01j9k4g",
        meaning: "formally_submitted_guidance",
        status: "active",
        guidance: {
          text: "第 2 轮不要继续堆叠更深网络重训，请优先验证免重训、零额外推理延迟的频段鲁棒分位归一化；所有 F1 与标准差读数必须原样保留四位小数尾零。",
          strength: 4,
          semantic_scope: { kind: "question", quest_ref: questRef, question_ref: "q_01j9k1" },
        },
        treatment_count: 2,
      },
    },
    cnt_human_treatment_01: {
      id: "cnt_human_treatment_01",
      kind: "structured_json",
      title: "处理反馈 · 研究计划（Plan）已采纳指导并更新本轮工作包",
      sourceRef: "guidance_effect_01j9k5t1",
      recordKindLabel: "指导处理记录",
      badges: [
        { label: "已采纳", tone: "committed" },
        { label: "处理来源：研究计划", tone: "accent" },
      ],
      sections: [
        { heading: "对指导的理解", body: "停止网络扩容路线，集中第 2 轮算力验证四频段鲁棒分位归一化与消融，并严格保留四位小数精度。" },
        { heading: "处理理由与研究变化", body: "已将 5 折四频段归一化消融与 12 篇临床协议核查列为本轮必交义务；旧的 32 层扩容路线不再派发新工作。" },
        { heading: "后续工作", body: "由执行与证据阶段拆分具体工作项并核验跨随机种子方差。" },
      ],
      citationLabel: "指导处理记录 guidance_effect_01j9k5t1",
      rawJson: {
        treatment_ref: "guidance_effect_01j9k5t1",
        guide_ref: "soft_constraint_01j9k4g",
        disposition: "applied",
        goal_impact: "none",
        binding: { identity: { root_kind: "plan" } },
      },
    },
    cnt_human_treatment_02: {
      id: "cnt_human_treatment_02",
      kind: "structured_json",
      title: "处理反馈 · 研究综合（Reasoning）提出目标边界演进建议",
      sourceRef: "guidance_effect_01j9k6t2",
      recordKindLabel: "指导处理记录",
      goalImpactDisclaimer: "这是处理者（Reasoning）提出的目标影响评估，不等于研究目标已经修改；目标变更须经人类正式确认。",
      badges: [
        { label: "已采纳", tone: "committed" },
        { label: "提出目标演化", tone: "caution" },
        { label: "处理来源：研究综合", tone: "accent" },
      ],
      sections: [
        { heading: "对指导的理解", body: "结合人类对临床落地零延迟的要求及高伪迹电极脱落证据，建议将前置质控门限纳入下一阶段验收口径。" },
        { heading: "处理理由与后续工作", body: "已在问题树独立提出 Q1.2 支线；等待人类审阅是否同步演进项目 Goal。" },
      ],
      citationLabel: "指导处理记录 guidance_effect_01j9k6t2",
      rawJson: {
        treatment_ref: "guidance_effect_01j9k6t2",
        guide_ref: "soft_constraint_01j9k4g",
        disposition: "applied",
        goal_impact: "requires_evolution",
        binding: { identity: { root_kind: "reasoning" } },
      },
    },
    cnt_human_req_01: {
      id: "cnt_human_req_01",
      kind: "structured_json",
      title: "协作求助 · 申请第二家医院 125Hz 匿名测试队列只读访问路径",
      sourceRef: "hr_01j9ka11api2",
      recordKindLabel: "协作求助记录",
      badges: [
        { label: "已处理", tone: "committed" },
        { label: "外部材料与权限", tone: "pending" },
      ],
      sections: [
        { heading: "求助事项", body: "当前仅在 100Hz Sleep-EDF 队列验证了电极脱落阈值；需补充第二家医院 125Hz 匿名只读测试集以核验跨设备误杀率。" },
        { heading: "研究背景", body: "12 篇临床协议核查显示跨医院采样率与 0.5Hz 高通滤波阶数差异明显，单设备阈值外推存在风险。" },
      ],
      citationLabel: "协作求助 hr_01j9ka11api2",
      rawJson: {
        request_ref: "hr_01j9ka11api2",
        status: "satisfied",
        response_count: 1,
      },
    },
    cnt_human_resp_01: {
      id: "cnt_human_resp_01",
      kind: "structured_json",
      title: "人类答复 · 提供匿名化 125Hz 抽检样本说明与脱敏切片",
      sourceRef: "hresp_01j9ka11_r1",
      recordKindLabel: "人类答复原文",
      badges: [{ label: "已提供材料", tone: "committed" }],
      sections: [
        { heading: "答复正文", body: "第二医院完整队列审批预计下周到位，先附上 6 例匿名 125Hz 抽检协议说明供当前轮次核对高通滤波参数，严禁外传原始波形。" },
      ],
      citationLabel: "人类答复 hresp_01j9ka11_r1",
      rawJson: {
        response_ref: "hresp_01j9ka11_r1",
        request_ref: "hr_01j9ka11api2",
        decision: "provided",
      },
    },
    cnt_q1_original: {
      id: "cnt_q1_original",
      kind: "structured_json",
      title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
      sourceRef: "q_01j9k1",
      recordKindLabel: "已立项研究问题原文",
      badges: [{ label: "已保留（active）", tone: "committed" }],
      sections: [
        { heading: "核心目标", body: "识别跨医院/跨被试 EEG 睡眠分期宏平均 F1 下跌的主导机制，并交付无需重训、零额外延迟的可复现预处理基线。" },
        { heading: "完成标准", body: "在 5 折跨被试留一折上 Macro F1 提升 ≥ 0.0300，给出关键消融、12 篇临床协议定性复核与高伪迹边界界定。" },
        { heading: "范围与约束", body: "仅使用匿名化 Sleep-EDF 与获授权只读本地临床队列；严禁上传受试者原始波形至外部服务。" },
      ],
      citationLabel: "研究问题 q_01j9k1",
      rawJson: { question_ref: "q_01j9k1", lifecycle_status: "active", schema_ref: "meta-research/question/v1" },
    },
    cnt_q1_creation_basis: {
      id: "cnt_q1_creation_basis",
      kind: "structured_json",
      title: "Q1 · 问题创建依据（Creation Basis）",
      sourceRef: "creation_basis_01j9k1",
      recordKindLabel: "问题立项依据",
      badges: [{ label: "DeepFetch 文献深检支撑", tone: "accent" }],
      sections: [
        { heading: "立项理解", body: "基于用户提供的 Sleep-EDF 本地目录与 DeepFetch #1 检索到的 14 篇核心文献，确认跨中心掉点主要源于低频幅值分布偏移与滤波口径不统一。" },
        { heading: "检索评估与文献承接", body: "已获取 11/14 篇核心论文全文，覆盖 U-Sleep、SleepTransformer、AttnSleep 与 DeepSleepNet 等主流对照基线。" },
      ],
      citationLabel: "创建依据 creation_basis_01j9k1",
      rawJson: { basis_ref: "creation_basis_01j9k1", route: "deepfetch", literature_snapshot: "literature_snapshot_01j9k1a" },
    },
    cnt_q1_c1_reasoning: {
      id: "cnt_q1_c1_reasoning",
      kind: "structured_json",
      title: "第 1 轮 · 研究综合（Reasoning）正式结论原件",
      sourceRef: "reasoning_content_01j9k1_c1",
      recordKindLabel: "阶段正式交接原件 · Reasoning",
      badges: [
        { label: "已接纳", tone: "committed" },
        { label: "决定：进入下一轮（next_cycle）", tone: "accent" },
      ],
      sections: [
        { heading: "核心判断（Essence）", body: "排除单纯加深主干网络容量（12 层 → 32 层仅 +0.0020 且延迟 ×2.8）的假设；定位到 δ 频段跨受试者 3.4 倍幅值漂移才是 N1 浅睡掉点主因。" },
        { heading: "全局理解与下轮转向", body: "第 2 轮转向验证免重训、零延迟的四频段鲁棒分位归一化，并独立核查 12 篇临床滤波协议。" },
      ],
      metricsRows: [
        {
          run_key: "run_c1_depth12",
          method_label: "12 层基线主干（Z-score）",
          metrics: [
            { key: "macro_f1", value_text: "0.7420" },
            { key: "n1_f1", value_text: "0.4120" },
          ],
          verdict: "基线对照",
        },
        {
          run_key: "run_c1_depth32",
          method_label: "32 层扩容全量重训",
          metrics: [
            { key: "macro_f1", value_text: "0.7440" },
            { key: "n1_f1", value_text: "0.4150" },
          ],
          verdict: "收益微弱且延迟 ×2.8",
        },
      ],
      citationLabel: "第 1 轮研究判断 reasoning_content_01j9k1_c1",
      rawJson: { commit_ref: "cmt_c1_reasoning", stage: "reasoning", disposition: "next_cycle" },
    },
    cnt_q1_c2_plan: {
      id: "cnt_q1_c2_plan",
      kind: "structured_json",
      title: "第 2 轮 · 研究计划（Plan）签批工作包原件",
      sourceRef: "plan_content_01j9k9_c2",
      recordKindLabel: "阶段正式交接原件 · Plan",
      badges: [{ label: "已签批（2 项核心义务）", tone: "committed" }],
      sections: [
        { heading: "本轮核心义务", body: "1) 在 5 折跨被试划分上验证四频段鲁棒分位归一化与去 δ 消融；2) 复核 12 篇跨中心临床滤波协议并定位高伪迹电极脱落边界。" },
        { heading: "防重干核对", body: "直接复用第 1 轮 Z-score 基线与 Sleep-EDF 5 折切分快照，不再重复训练 32 层扩容对照组。" },
      ],
      citationLabel: "第 2 轮研究计划 plan_content_01j9k9_c2",
      rawJson: { commit_ref: "cmt_c2_plan", stage: "plan", obligations_count: 2 },
    },
  };

  // Build 26 papers so users can genuinely test pagination (limit <= 25: Page 1 has 20, Page 2 has 6) in active mode!
  const corePapers: PreviewLiteraturePaper[] = [
    {
      paperId: "doi:10.1038/s41746-021-00440-5",
      title: "U-Sleep: resilient high-frequency sleep staging",
      source: "npj Digital Medicine (2021) · doi:10.1038/s41746-021-00440-5",
      sourceUrl: "https://doi.org/10.1038/s41746-021-00440-5",
      fulltextStatus: "obtained",
      questionCount: 2,
      judgmentCount: 3,
      summary: "在 19,924 条多中心 PSG 队列验证全卷积睡眠分期；采用受试者级中位数/IQR 缩放，但未按频段分离 δ 低频幅值漂移。",
      readerId: "cnt_lit_usleep_pdf",
      versionRef: "ver_lit_usleep_pdf",
      selections: [
        {
          selectionRef: "sel_usleep_full",
          path: "Perslev_2021_USleep_Fulltext.pdf",
          versionRef: "ver_lit_usleep_pdf",
          sizeLabel: "3.3 MB",
          summary: "完整同行评审 PDF 原件（经 literature.register 登记入库，Methods §2.3 含受试者级 IQR 归一化定义）",
          readerId: "cnt_lit_usleep_pdf",
        },
      ],
      notes: [
        {
          referenceRef: "lref_usleep_note_1",
          questionRef: "q_01j9k1",
          path: "notes/usleep_protocol_notes.md",
          sizeLabel: "4.7 KB",
          summary: "拆解全频段 IQR 与四频段分位归一化的核心差异，指出 δ 频段压扁 N1 浅睡的机理。",
          readerId: "cnt_lit_usleep_note",
        },
      ],
      judgments: [
        {
          ref: "judg_usleep_1",
          questionRef: "q_01j9k1",
          sourceKind: "deepfetch_revision",
          fulltextStatus: "obtained",
          purpose: "作为跨中心多队列基线规范对照",
          summary: "DeepFetch 拉回全文并核对：证实重采样统一输入可行，但全频段缩放未能消除跨医院 δ 频段幅值差异。",
          readerId: "cnt_lit_usleep_note",
        },
        {
          ref: "judg_usleep_2",
          questionRef: "q_01j9k4",
          sourceKind: "plan",
          fulltextStatus: "obtained",
          purpose: "第 2 轮 Plan 直接采用其受试者级鲁棒分位思路并升级为四频段拆分",
          summary: "支撑四频段鲁棒分位归一化工作包设计，零额外推理延迟。",
          readerId: "cnt_q1_c2_plan",
        },
        {
          ref: "judg_usleep_3",
          questionRef: "q_01j9k1",
          sourceKind: "reasoning",
          fulltextStatus: "obtained",
          purpose: "第 1 轮 Reasoning 排除盲目扩容假设的外部文献依据",
          summary: "与其消融结论一致：前置分布对齐收益显著高于单纯加深卷积层数。",
          readerId: "cnt_q1_c1_reasoning",
        },
      ],
      searchableText:
        "U-Sleep resilient high-frequency sleep staging Perslev 2021 npj Digital Medicine doi:10.1038/s41746-021-00440-5 IQR 归一化 δ 频段 跨中心 睡眠分期",
    },
    {
      paperId: "doi:10.1109/TNSRE.2022.3147260",
      title: "SleepTransformer: Automatic Sleep Staging With Interpretability and Uncertainty Quantification",
      source: "IEEE TNSRE (2022) · doi:10.1109/TNSRE.2022.3147260",
      sourceUrl: "https://doi.org/10.1109/TNSRE.2022.3147260",
      fulltextStatus: "obtained",
      questionCount: 2,
      judgmentCount: 3,
      summary: "基于时频谱图与 Transformer 注意力的睡眠分期模型；SHHS-1 队列采用 125Hz 采样与 0.5Hz 二阶高通滤波（由 DeepFetch 直接获取全文，未另行登记独立 PDF 文件）。",
      readerId: "cnt_doc_deepfetch_summary",
      // Intentionally empty selections: authentic DeepFetch-only fulltext case!
      selections: [],
      notes: [
        {
          referenceRef: "lref_st_note_1",
          questionRef: "q_01j9k6",
          path: "cross_center_protocols.csv",
          sizeLabel: "14.2 KB",
          summary: "记录其 125Hz / 0.5Hz 二阶高通滤波口径及未公开人工伪迹剔除细节。",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
      judgments: [
        {
          ref: "judg_st_0",
          questionRef: "q_01j9k1",
          sourceKind: "deepfetch_revision",
          fulltextStatus: "obtained",
          purpose: "DeepFetch 深检索自动获取并纳入首轮背景文献库",
          summary: "DeepFetch 已获取全文：证实 SHHS-1 采用 125Hz 采样与 0.5Hz 二阶高通滤波，对浅睡频段能量敏感。",
          readerId: "cnt_doc_deepfetch_summary",
        },
        {
          ref: "judg_st_1",
          questionRef: "q_01j9k1",
          sourceKind: "literature_reference",
          fulltextStatus: "obtained",
          purpose: "对比时频谱输入下的跨设备采样率敏感性",
          summary: "说明 100Hz 与 125Hz 高通阶数差异会直接影响浅睡 N1 频段能量占比。",
          readerId: "cnt_doc_protocols_csv",
        },
        {
          ref: "judg_st_2",
          questionRef: "q_01j9k6",
          sourceKind: "idea",
          fulltextStatus: "obtained",
          purpose: "启发不确定性估计与电极脱落片段筛选边界",
          summary: "单纯靠预测熵无法区分电极削顶与真实浅睡过渡。",
          readerId: "cnt_doc_deepfetch_summary",
        },
      ],
      searchableText:
        "SleepTransformer Phan 2022 IEEE TNSRE doi:10.1109/TNSRE.2022.3147260 125Hz 0.5Hz 高通滤波 不确定性 跨设备 SHHS",
    },
    {
      paperId: "doi:10.1109/TNSRE.2021.3076234",
      title: "An Attention-Based Deep Learning Approach for Sleep Stage Classification With Single-Channel EEG (AttnSleep)",
      source: "IEEE TNSRE (2021) · doi:10.1109/TNSRE.2021.3076234",
      fulltextStatus: "abstract_only",
      questionCount: 1,
      judgmentCount: 1,
      summary: "多分辨率卷积与自适应特征重校准（AFR）单导联睡眠分期；仅获取摘要与公开实验协议表，高伪迹电极脱落片段易出现高置信误判。",
      readerId: "cnt_doc_protocols_csv",
      selections: [],
      notes: [],
      judgments: [
        {
          ref: "judg_attn_1",
          questionRef: "q_01j9k6",
          sourceKind: "literature_reference",
          fulltextStatus: "abstract_only",
          purpose: "核对多分辨率卷积的带通 0.3–35Hz 预处理协议",
          summary: "仅摘要可用；已从公开表格提取 0.3–35Hz 滤波设定，未引用未经核验的正文细节。",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
      searchableText:
        "AttnSleep Eldele 2021 IEEE TNSRE doi:10.1109/TNSRE.2021.3076234 单导联 多分辨率卷积 电极脱落 0.3-35Hz abstract_only",
    },
    {
      paperId: "doi:10.1109/TNSRE.2017.2721116",
      title: "DeepSleepNet: A Model for Automatic Sleep Stage Scoring Based on Raw Single-Channel EEG",
      source: "IEEE TNSRE (2017) · doi:10.1109/TNSRE.2017.2721116",
      fulltextStatus: "obtained",
      questionCount: 1,
      judgmentCount: 1,
      summary: "经典双分支 CNN + BiLSTM 基线模型，采用 Sleep-EDF 20 受试者划分与标准全局 Z-score 归一化。",
      readerId: "cnt_doc_protocols_csv",
      selections: [],
      notes: [],
      judgments: [
        {
          ref: "judg_dsn_1",
          questionRef: "q_01j9k1",
          sourceKind: "deepfetch_revision",
          fulltextStatus: "obtained",
          purpose: "提供传统全局 Z-score 基线对照设定",
          summary: "全局 Z-score 在单中心表现稳定，但跨中心队列 N1 F1 明显滑坡。",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
      searchableText:
        "DeepSleepNet Supratak 2017 Z-score 基线 Sleep-EDF BiLSTM 单导联 睡眠分期",
    },
    {
      paperId: "doi:10.1016/j.bspc.2023.104812",
      title: "Cross-Hospital Artifact Rejection and Electrode Detachment Detection in Overnight Polysomnography",
      source: "Biomedical Signal Processing and Control (2023) · doi:10.1016/j.bspc.2023.104812",
      fulltextStatus: "missing",
      questionCount: 1,
      judgmentCount: 1,
      summary: "讨论夜间 PSG 电极脱落削顶与饱和片段的前置质控规则；当前无开放全文，已记录元信息待图书馆权限恢复后补读。",
      readerId: "cnt_doc_deepfetch_summary",
      selections: [],
      notes: [],
      judgments: [
        {
          ref: "judg_art_1",
          questionRef: "q_01j9k6",
          sourceKind: "literature_reference",
          fulltextStatus: "missing",
          purpose: "作为 Q1.2 电极脱落质控门限候选参考",
          summary: "尚未取得全文（missing），当前不作为定量结论依据。",
          readerId: "cnt_doc_deepfetch_summary",
        },
      ],
      searchableText:
        "Cross-Hospital Artifact Rejection Electrode Detachment PSG 电极脱落 质控 missing 无全文",
    },
  ];

  // Add 18 supplemental protocol-audit references (total 23 papers; with page size 20 -> demonstrates real pagination cleanly!)
  const extraProtocolPapers: PreviewLiteraturePaper[] = Array.from({ length: 18 }, (_, i) => {
    const idx = i + 6;
    const hz = i % 2 === 0 ? "100Hz" : "125Hz";
    const status: PreviewLiteraturePaper["fulltextStatus"] =
      i % 5 === 0 ? "abstract_only" : "obtained";
    return {
      paperId: `doi:10.1093/sleep/zsad${String(100 + idx)}`,
      title: `跨中心临床睡眠脑电协议核查文献 #${idx}（${hz} 队列基线漂移与滤波阶数对照）`,
      source: `SLEEP Clinical Cohort Archive (202${(i % 4) + 1}) · doi:10.1093/sleep/zsad${String(100 + idx)}`,
      fulltextStatus: status,
      questionCount: 1,
      judgmentCount: 1,
      summary: `已纳入 12+ 篇临床协议定性核查队列：记录 ${hz} 采样条件下的 0.5Hz 高通基线漂移处理与伪迹标注规范。`,
      readerId: "cnt_doc_protocols_csv",
      selections: [],
      notes: [],
      judgments: [
        {
          ref: `judg_proto_${idx}`,
          questionRef: "q_01j9k6",
          sourceKind: "literature_reference",
          fulltextStatus: status,
          purpose: "跨医院滤波协议口径核对",
          summary: `确认 ${hz} 采集设定及高通阶数差异。`,
          readerId: "cnt_doc_protocols_csv",
        },
      ],
      searchableText: `临床协议 核查 ${hz} 0.5Hz 高通 基线漂移 滤波阶数 doi:10.1093/sleep/zsad${String(100 + idx)}`,
    };
  });

  const papers = [...corePapers, ...extraProtocolPapers];

  const snapshots: PreviewLiteratureSnapshot[] = [
    {
      snapshotRef: "literature_snapshot_01j9k1a",
      name: "DeepFetch #1 · 跨医院 EEG 睡眠分期域偏移与前置归一化文献综述",
      completion: "已完成（14 篇筛选 · 11 篇全文）",
      paperCount: 14,
      fulltextCount: 11,
      questionRefs: ["q_01j9k1", "q_01j9k4"],
      summaryExcerpt:
        "系统梳理 U-Sleep、SleepTransformer、AttnSleep 等 14 篇多中心睡眠分期研究，聚焦低频 δ 幅值漂移与 0.5Hz 高通协议差异。",
      readerId: "cnt_doc_deepfetch_summary",
      searchableText: "DeepFetch 文献综述 跨医院 EEG 睡眠分期 U-Sleep SleepTransformer 域偏移",
    },
    {
      snapshotRef: "literature_snapshot_01j9k6b",
      name: "DeepFetch #2 · 临床 PSG 电极脱落高伪迹质控规范专项检索",
      completion: "已完成（9 篇筛选 · 6 篇全文）",
      paperCount: 9,
      fulltextCount: 6,
      questionRefs: ["q_01j9k6", "q_01j9k9"],
      summaryExcerpt:
        "梳理夜间脑电硬件削顶、电极饱和与跨采样率（100Hz/125Hz）前置质控阈值文献，识别 3 篇需图书馆权限补全全文的论文。",
      readerId: "cnt_doc_deepfetch_summary",
      searchableText: "DeepFetch 电极脱落 高伪迹 PSG 质控 100Hz 125Hz",
    },
  ];

  const baselines: PreviewBaselineItem[] = [
    {
      baselineRef: "bl_band4_norm_v2",
      methodKey: "band4_robust_quantile_norm",
      methodVersion: "v2.0",
      identityKind: "explicit_method_version",
      name: "四频段鲁棒分位归一化（vs 全局 Z-score 基线）",
      summary:
        "无需重训主干网络的零延迟前置预处理方法；在 5 折跨被试验证上 Macro F1 达 0.7840（较 Z-score 基线 +0.0420，跨种子 Std 0.0010）。",
      description:
        "按 δ(0.5–4Hz)/θ(4–8Hz)/α(8–12Hz)/β(12–30Hz) 分别计算受试者滑窗中位数与四分位距并重构归一化输入，消除低频高幅值对 N1 浅睡的压制。",
      variants: [
        {
          variantRef: "var_band4_full",
          name: "主方案 · 四频段分位归一化 + 在线滑窗平滑",
          recipeSummary: "δ/θ/α/β 四频段 IQR 缩放 + 30s 因果滑窗（零额外推理延迟）",
          recipe:
            "1) 0.5–30Hz 零相移带通分离四频段；2) 各频段按受试者前 10 分钟因果滑窗计算中位数与 [P10, P90] 分位距；3) 等权合成标准化波形输入冻结主干。",
          runs: [
            {
              variantRunRef: "vrun_band4_5fold",
              runKey: "5fold_cross_subject_seed3",
              status: "executed",
              targetRef: "tgt_01j9k9_01",
              summary: "完成全部 5 折 × 3 随机种子（42/1024/2048）跨被试推理评估，单晚预处理耗时 16.4 ms。",
              formalRef: "vrun_band4_5fold",
              readerId: "cnt_doc_fold5_summary",
            },
            {
              variantRunRef: "vrun_band4_125hz_dryrun",
              runKey: "125hz_resample_preprocess_only",
              status: "executed",
              targetRef: "tgt_01j9k9_04",
              summary: "仅实施预处理流水线冒烟（125Hz → 100Hz 抗混叠重采样输出缓存），尚未关联定量评估。",
              runOnly: true,
              formalRef: "vrun_band4_125hz_dryrun",
              readerId: "cnt_dir_managed_subfold",
            },
          ],
          evaluations: [
            {
              evaluationRef: "eval_sleepedf_5fold",
              name: "Sleep-EDF 5 折跨被试留一折标准评估协议",
              protocolSummary: "39 受试者 5 折受试者级隔离，必报 macro_f1 / n1_f1 / cohen_kappa / delta_vs_zscore / seed_std",
              requiredMetricKeys: ["macro_f1", "n1_f1", "cohen_kappa", "delta_vs_zscore", "seed_std"],
              summary: "定量五折对照 + 多随机种子稳定性核查。",
            },
          ],
          attempts: [
            {
              evaluationAttemptRef: "att_band4_main",
              variantRunRef: "vrun_band4_5fold",
              evaluationRef: "eval_sleepedf_5fold",
              attemptKey: "四频段归一化（主方案 · 5 折汇总）",
              status: "executed",
              summary: "全部 5 折正向提升，N1 浅睡 F1 提升最显著（+0.0770）。",
              verdict: "已验证 · 达标（≥ +0.0300）",
              metrics: [
                { key: "macro_f1", value_text: "0.7840" },
                { key: "n1_f1", value_text: "0.4890" },
                { key: "cohen_kappa", value_text: "0.7500" },
                { key: "delta_vs_zscore", value_text: "+0.0420" },
                { key: "seed_std", value_text: "0.0010" },
              ],
              fullMetrics: [
                { key: "macro_f1", value_text: "0.7840" },
                { key: "n1_f1", value_text: "0.4890" },
                { key: "n2_f1", value_text: "0.8510" },
                { key: "n3_f1", value_text: "0.8320" },
                { key: "rem_f1", value_text: "0.8260" },
                { key: "wake_f1", value_text: "0.9220" },
                { key: "cohen_kappa", value_text: "0.7500" },
                { key: "delta_vs_zscore", value_text: "+0.0420" },
                { key: "seed_std", value_text: "0.0010" },
                { key: "latency_ms", value_text: "16.40" },
              ],
              metricsTruncated: true,
              metricsTotal: 18,
              artifactPath: "fold5_ablation_summary.md",
              artifactReaderId: "cnt_doc_fold5_summary",
              formalRef: "att_band4_main",
            },
            {
              evaluationAttemptRef: "att_zscore_base",
              variantRunRef: "vrun_band4_5fold",
              evaluationRef: "eval_sleepedf_5fold",
              attemptKey: "全局 Z-score 原始基线（同 5 折对照）",
              status: "executed",
              summary: "沿用第 1 轮冻结主干与相同受试者切分。",
              verdict: "基线对照",
              metrics: [
                { key: "macro_f1", value_text: "0.7420" },
                { key: "n1_f1", value_text: "0.4120" },
                { key: "cohen_kappa", value_text: "0.7080" },
                { key: "delta_vs_zscore", value_text: "0.0000" },
                { key: "seed_std", value_text: "0.0020" },
              ],
              formalRef: "att_zscore_base",
            },
            {
              evaluationAttemptRef: "att_nodelta_ablation",
              variantRunRef: "vrun_band4_5fold",
              evaluationRef: "eval_sleepedf_5fold",
              attemptKey: "消融对照：去除 δ 频带独立分位校准",
              status: "executed",
              summary: "去除 δ 频带单独归一化后 Macro F1 回落 0.0230，证实 δ 频带漂移为核心贡献源。",
              verdict: "消融证实核心机理",
              metrics: [
                { key: "macro_f1", value_text: "0.7610" },
                { key: "n1_f1", value_text: "0.4510" },
                { key: "cohen_kappa", value_text: "0.7290" },
                { key: "delta_vs_zscore", value_text: "+0.0190" },
                { key: "seed_std", value_text: "0.0020" },
              ],
              formalRef: "att_nodelta_ablation",
            },
            {
              evaluationAttemptRef: "att_corrupt_subset_failed",
              variantRunRef: "vrun_band4_5fold",
              evaluationRef: "eval_sleepedf_5fold",
              attemptKey: "全量含 >15% 电极脱落子集自动评测（失败）",
              status: "failed",
              summary: "遇到连续 >90s 电极削顶全零信号，分位距退化为 0，评测按失败记录（metrics 为 null，不填 0 冒充）。",
              verdict: "评估失败 · 触发科学边界调查",
              metrics: null,
              formalRef: "att_corrupt_subset_failed",
            },
          ],
          artifacts: [
            {
              roleRef: "arole_01",
              role: "result",
              displayName: "fold5_ablation_summary.md",
              subjectKind: "evaluation_attempt",
              subjectRef: "att_band4_main",
              versionRef: "ver_01j9k4_f5",
              summary: "完整 5 折对照与逐折消融指标报告（保留四位尾零原文）",
              readerId: "cnt_doc_fold5_summary",
            },
            {
              roleRef: "arole_02",
              role: "data",
              displayName: "band4-features-v2 / fold1_summary",
              subjectKind: "variant_run",
              subjectRef: "vrun_band4_5fold",
              versionRef: "ver_ds_band4_v2",
              selectionPath: "fold1_summary",
              summary: "四频段归一化中间特征缓存目录",
              readerId: "cnt_dir_managed_subfold",
            },
            {
              roleRef: "arole_03",
              role: "environment",
              displayName: "environment.yml (PyTorch 2.5 + MNE 1.8)",
              subjectKind: "target_commit",
              subjectRef: "cmt_01j9k9f5",
              versionRef: "ver_env_mne_v1",
              summary: "锁定依赖版本与 CUDA 确定性配置",
              readerId: "cnt_env_pytorch_readme",
            },
          ],
        },
      ],
      searchableLayers: [
        {
          level: "metrics",
          ref: "att_band4_main",
          label: "主方案精确指标",
          text: "macro_f1 0.7840 n1_f1 0.4890 cohen_kappa 0.7500 delta_vs_zscore +0.0420 seed_std 0.0010 四频段鲁棒分位归一化",
          readerId: "cnt_doc_fold5_summary",
        },
        {
          level: "variants",
          ref: "var_band4_full",
          label: "去 δ 频带消融",
          text: "去除 δ 频带分位校准 回落 0.7610 因果滑窗 零额外推理延迟 Z-score 基线 0.7420",
          readerId: "cnt_doc_fold5_summary",
        },
        {
          level: "runs",
          ref: "vrun_band4_125hz_dryrun",
          label: "125Hz 重采样仅实施",
          text: "125Hz 重采样 抗混叠 预处理 仅实施 未评估 Run-only",
          readerId: "cnt_dir_managed_subfold",
        },
      ],
    },
    {
      baselineRef: "bl_protocol_qual_audit_v1",
      methodKey: "clinical_protocol_qualitative_audit",
      methodVersion: "v1.0",
      identityKind: "explicit_method_version",
      name: "跨中心临床滤波协议定性核查方法（通用非数值 Baseline）",
      summary:
        "面向 12 篇多中心睡眠文献与高伪迹片段的定性核查流程；证实 9/12 篇未统一 0.5Hz 高通阶数，14/18 异常片段属硬件电极脱落。",
      description:
        "体现通用科研 Baseline 抽象：不限于数值跑分，文献与协议核查流程同样沿「方法 → 实施 → 定性评估」留档复用。",
      variants: [
        {
          variantRef: "var_proto_12papers",
          name: "12 篇临床协议口径对照 + 18 段高伪迹波形抽检",
          recipeSummary: "逐篇核查采样率 / 0.5Hz 高通阶数 / 陷波频率 / 人工伪迹剔除规则",
          recipe:
            "按统一提取表逐篇核对原文 Methods 章节与公开脚本，不基于摘要臆测未披露参数；高伪迹片段按饱和时长 >90s 人工复核标注。",
          runs: [
            {
              variantRunRef: "vrun_proto_audit_01",
              runKey: "audit_12_clinical_protocols",
              status: "executed",
              targetRef: "tgt_01j9k9_02",
              summary: "完成 12 篇临床论文协议字段逐条核对并导出 cross_center_protocols.csv。",
              formalRef: "vrun_proto_audit_01",
              readerId: "cnt_doc_protocols_csv",
            },
          ],
          evaluations: [
            {
              evaluationRef: "eval_proto_coverage",
              name: "覆盖度与引用事实对齐定性自检",
              protocolSummary: "核查每一条协议参数均对应原文出处，禁止推测缺失参数",
              requiredMetricKeys: [],
              summary: "纯定性核查（无数值指标）：覆盖 12/12 篇，9 篇存在 0.5Hz 基线漂移阶数不一致。",
              qualitativeOnly: true,
            },
          ],
          attempts: [
            {
              evaluationAttemptRef: "att_proto_qual",
              variantRunRef: "vrun_proto_audit_01",
              evaluationRef: "eval_proto_coverage",
              attemptKey: "12 篇临床协议覆盖与引用核查",
              status: "executed",
              summary: "纯定性复核通过：9/12 篇高通阶数不统一，14/18 低分片段证实为连续 >90s 电极脱落。",
              verdict: "定性复核通过 · 事实对齐",
              metrics: [],
              artifactPath: "cross_center_protocols.csv",
              artifactReaderId: "cnt_doc_protocols_csv",
              formalRef: "att_proto_qual",
            },
          ],
          artifacts: [
            {
              roleRef: "arole_proto_01",
              role: "analysis",
              displayName: "cross_center_protocols.csv",
              subjectKind: "variant_run",
              subjectRef: "vrun_proto_audit_01",
              versionRef: "ver_01j9k3_proto",
              summary: "12 篇临床滤波与伪迹处理协议对照原表",
              readerId: "cnt_doc_protocols_csv",
            },
          ],
        },
      ],
      searchableLayers: [
        {
          level: "evaluations",
          ref: "att_proto_qual",
          label: "临床协议定性核查",
          text: "12 篇 临床协议 定性核查 0.5Hz 高通 滤波阶数 电极脱落 90s 无数值指标",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
    },
  ];

  const datasets: PreviewResourceSnapshot[] = [
    {
      kind: "dataset",
      ref: "ds_sleep_edf_raw",
      semanticKey: "sleep-edf-extended-raw",
      name: "Sleep-EDF Extended 匿名受试者原始波形目录",
      meaning: "宿主机只读外链的 39 受试者多夜 PSG/EEG 原始队列（100Hz，零副本拷贝，可在目录原地补充新队列）。",
      source: "/data/sleep-edf-extended（宿主机只读外链）",
      processing: "仅完成受试者编号匿名化与原样目录挂载，未做重采样或滤波修改。",
      notes: "作为全项目所有 5 折跨被试对照的统一原始数据基准。",
      custody: "linked_local",
      sourceCount: 0,
      derivedCount: 2,
      referenceCount: 4,
      visibleSources: [],
      metadata: {
        sampling_rate_hz: 100,
        subject_count: 39,
        channels: ["EEG Fpz-Cz", "EEG Pz-Oz", "EOG horizontal"],
        format: "EDF+ binary",
        total_size_gb: "13.80",
      },
      readerId: "cnt_dir_sleep_edf_root",
      versionRef: "ver_01j9k0_edf",
      selections: [
        {
          selectionRef: "sel_edf_root",
          versionRef: "ver_01j9k0_edf",
          path: null,
          summary: "整个本地外链目录（含 subjects/ 波形、splits/ 划分与 README.md）",
          readerId: "cnt_dir_sleep_edf_root",
        },
        {
          selectionRef: "sel_edf_splits",
          versionRef: "ver_01j9k0_edf",
          path: "splits",
          summary: "仅 5 折受试者划分表子目录",
          readerId: "cnt_dir_sleep_edf_splits",
        },
      ],
      references: [
        {
          referenceRef: "dref_01",
          questionRef: "q_01j9k1",
          researchRef: "vrun_band4_5fold",
          purpose: "作为 5 折跨被试训练与评估的统一输入数据源",
          notes: "严格受试者级留一折，零受试者泄漏。",
          acceptedAt: "2026-12-25 09:15",
          readerId: "cnt_doc_fold5_summary",
        },
        {
          referenceRef: "dref_02",
          questionRef: "q_01j9k6",
          researchRef: "att_corrupt_subset_failed",
          purpose: "抽检 18 段异常低分夜间波形定位硬件电极脱落",
          notes: "确认 14/18 段出现连续 >90s 电极脱落削顶。",
          acceptedAt: "2026-12-25 13:40",
          readerId: "cnt_doc_fold5_summary",
        },
      ],
      derived: [
        {
          ref: "ds_band4_features",
          label: "四频段鲁棒分位归一化 5 折缓存特征集（v2）",
          semanticKey: "band4-features-v2",
          summary: "基于原始波形派生的四频段分位归一化特征缓存（612.5 MB 受管目录）",
        },
        {
          ref: "ds_artifact_audit_18",
          label: "高伪迹电极脱落抽检标注子集（n=18）",
          semanticKey: "artifact-audit-18",
          summary: "从异常低分夜间记录抽出的 18 段人工波形核查切片",
        },
      ],
      searchableText:
        "Sleep-EDF Extended 原始波形 linked_local 外链目录 /data/sleep-edf-extended 100Hz 39 受试者 EDF PSG",
    },
    {
      kind: "dataset",
      ref: "ds_band4_features",
      semanticKey: "band4-features-v2",
      name: "四频段鲁棒分位归一化 5 折缓存特征集（v2）",
      meaning: "研究中产生的派生受管特征目录（含多范围选区；总体积 612.5 MB，超出整目录 256 MiB 直挂上限，演示逐级浏览子目录）。",
      source: "由本轮四频段预处理流水线生成并转正为受管快照",
      processing: "0.5–30Hz 零相移带通 → δ/θ/α/β 四频段因果滑窗 [P10, P90] 分位归一化。",
      notes: "同时关联原始 Sleep-EDF 与另一内部预研切分快照（共声明 2 个上游来源，当前项目可见 1 个）。",
      custody: "managed",
      sourceCount: 2,
      derivedCount: 0,
      referenceCount: 2,
      visibleSources: [
        { ref: "ds_sleep_edf_raw", label: "Sleep-EDF Extended 匿名受试者原始波形目录", semanticKey: "sleep-edf-extended-raw" },
      ],
      metadata: {
        feature_bands: ["delta 0.5-4Hz", "theta 4-8Hz", "alpha 8-12Hz", "beta 12-30Hz"],
        window_seconds: 30,
        subtree_mb: 612.5,
      },
      readerId: "cnt_sel_band4_multi",
      versionRef: "ver_ds_band4_v2",
      selections: [
        {
          selectionRef: "sel_band4_01",
          versionRef: "ver_ds_band4_v2",
          path: "fold1_summary",
          summary: "Fold 1 受管缓存特征子目录（84.1 MB，可直接展开只读路径）",
          readerId: "cnt_dir_managed_subfold",
        },
        {
          selectionRef: "sel_band4_02",
          versionRef: "ver_ds_band4_v2",
          path: null,
          summary: "整目录快照（612.5 MB，超 256 MiB 整目录直挂上限）",
          readerId: "cnt_dir_managed_oversized",
        },
      ],
      references: [
        {
          referenceRef: "dref_b4_01",
          questionRef: "q_01j9k4",
          researchRef: "att_band4_main",
          purpose: "支撑四频段归一化与去 δ 频带消融五折定量对照",
          notes: "对应 Macro F1 0.7840（+0.0420）主结论。",
          acceptedAt: "2026-12-25 14:22",
          readerId: "cnt_doc_fold5_summary",
        },
      ],
      derived: [],
      searchableText:
        "四频段 鲁棒分位归一化 缓存特征集 managed 受管副本 612MB subtree_exceeds_limit 多选区 fold1",
    },
  ];

  const environments: PreviewResourceSnapshot[] = [
    {
      kind: "environment",
      ref: "env_pytorch_mne_v1",
      semanticKey: "pytorch25-mne18-cu124",
      name: "PyTorch 2.5 + MNE-Python 1.8 脑电信号处理与计算环境",
      meaning: "可复现的宿主机 Python/CUDA 计算运行环境，锁定 MNE-Python 1.8.0 滤波内核与确定性推理参数。",
      source: "宿主机 Conda 环境 sleep-eeg-r9（A100 80GB · CUDA 12.4）",
      notes: "全部五折评估与消融均在此环境固定随机种子运行，保证结果完全复现。",
      custody: "managed",
      sourceCount: 0,
      derivedCount: 0,
      referenceCount: 3,
      visibleSources: [],
      metadata: {
        python: "3.11.10",
        pytorch: "2.5.1+cu124",
        mne: "1.8.0",
        gpu: "NVIDIA A100-SXM4-80GB",
        deterministic_seed: true,
      },
      readerId: "cnt_env_pytorch_readme",
      versionRef: "ver_env_mne_v1",
      selections: [
        {
          selectionRef: "sel_env_yml",
          versionRef: "ver_env_mne_v1",
          path: "environment.yml",
          summary: "完整依赖锁定清单与确定性配置说明",
          readerId: "cnt_env_pytorch_readme",
        },
      ],
      references: [
        {
          referenceRef: "eref_01",
          questionRef: "q_01j9k4",
          researchRef: "vrun_band4_5fold",
          purpose: "执行 5 折四频段归一化对照与 3 随机种子稳定性验证",
          notes: "零额外推理延迟验证在同一 GPU 节点完成。",
          acceptedAt: "2026-12-25 11:00",
          readerId: "cnt_doc_fold5_summary",
        },
      ],
      derived: [],
      searchableText:
        "PyTorch 2.5 MNE-Python 1.8 CUDA 12.4 A100 计算环境 environment.yml 确定性 复现",
    },
    {
      kind: "environment",
      ref: "env_clinical_psg_room_b3",
      semanticKey: "hospital-psg-grael-4k-room-b3",
      name: "合作医院睡眠监测室 · 64 导联 PSG 采集仪（物理设备环境）",
      meaning: "线下临床脑电采集硬件与监测场地，用于核对真实医院 125Hz 硬件滤波阶数与电极阻抗脱落机理（纯物理环境，无数字附件）。",
      source: "合作三甲医院睡眠医学中心 B 区 3 号监测室 · Compumedics Grael 4K PSG",
      notes: "硬件内置 0.5Hz 二阶模拟高通滤波与 50Hz 陷波；夜间患者翻身导致前额电极阻抗 >20kΩ 时会触发硬件饱和削顶。访问受伦理审批约束，不可直接联网采集。",
      custody: null,
      sourceCount: 0,
      derivedCount: 0,
      referenceCount: 1,
      visibleSources: [],
      metadata: {
        device_model: "Compumedics Grael 4K PSG",
        hardware_sampling_hz: [100, 125, 256],
        analog_highpass_hz: 0.5,
        analog_highpass_order: 2,
        electrode_saturation_threshold_kohm: 20,
        access_condition: "仅限线下伦理审批后由临床技师导出匿名 EDF",
      },
      // Intentionally NO readerId: authentic physical lab environment with zero digital files!
      selections: [],
      references: [
        {
          referenceRef: "eref_phys_01",
          questionRef: "q_01j9k6",
          researchRef: "vrun_proto_audit_01",
          purpose: "核实 125Hz 硬件模拟高通与电极脱落削顶的物理成因",
          notes: "解释了为何纯软件归一化无法恢复 >15% 电极脱落片段。",
          acceptedAt: "2026-12-25 13:50",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
      derived: [],
      searchableText:
        "合作医院 睡眠监测室 PSG 采集仪 Compumedics Grael 4K 物理设备 125Hz 0.5Hz 高通 电极阻抗 削顶 无数字文件",
    },
  ];

  const workMaterials: PreviewWorkMaterialItem[] = [
    {
      referenceRef: "wm_ref_01",
      alias: "M1",
      displayName: "sleep-edf-extended",
      kind: "directory",
      absolutePath: "/data/sleep-edf-extended",
      description: "宿主机原始 39 受试者 Sleep-EDF 本地只读目录（立项时挂载）。",
      readState: "read",
      visibleToAgents: true,
      availability: "available",
      hostLabel: "lab-a100-node01 · Linux x86_64 · research",
      registeredAt: "2026-12-24 16:40",
      readRangesNote: "研究工具已读取 README.md 与 splits/（共 2 次读取记录）",
      readerId: "cnt_dir_sleep_edf_root",
    },
    {
      referenceRef: "wm_ref_02",
      alias: "M2",
      displayName: "临床滤波协议复核参考清单.csv",
      kind: "upload",
      absolutePath: "<quest>/uploaded-materials/sub-02/cross_center_protocols.csv",
      description: "研究者整理的多中心滤波参数核对表，随第 2 轮指导附上。",
      readState: "read",
      visibleToAgents: true,
      availability: "available",
      hostLabel: "lab-a100-node01 · Linux x86_64 · research",
      registeredAt: "2026-12-25 08:15",
      readRangesNote: "研究工具已完整读取 14.5 KB",
      readerId: "cnt_doc_protocols_csv",
    },
    {
      referenceRef: "wm_ref_03",
      alias: "M3",
      displayName: "第二医院伦理预审内部草稿（暂不对研究公开）.md",
      kind: "upload",
      absolutePath: "<quest>/uploaded-materials/sub-03/ethics_internal_draft.md",
      description: "含医院内部联络流程草稿，暂时设为对研究隐藏，待正式脱敏后再决定是否公开。",
      readState: "not_read",
      visibleToAgents: false,
      availability: "available",
      hostLabel: "lab-a100-node01 · Linux x86_64 · research",
      registeredAt: "2026-12-25 14:50",
      readerId: "cnt_file_sleep_edf_readme",
    },
  ];

  const humanItems: PreviewHumanArchiveItem[] = [
    {
      kind: "HumanGuidance",
      ref: "soft_constraint_01j9k4g",
      constraintRef: "soft_constraint_01j9k4g",
      title: "优先检验零延迟前置频带归一化，停止盲目扩容重训并保留四位尾零",
      summary:
        "第 2 轮不要继续堆叠更深网络重训，请优先验证免重训、零额外推理延迟的频段鲁棒分位归一化；所有 F1 与标准差读数必须原样保留四位小数尾零。",
      strength: 4,
      scopeKind: "question",
      scopeLabel: "指定研究问题 · Q1",
      status: "active",
      createdAt: "2026-12-25 08:15",
      readerId: "cnt_human_guidance_01",
      treatments: [
        {
          treatmentRef: "guidance_effect_01j9k5t1",
          rootKind: "plan",
          disposition: "applied",
          goalImpact: "none",
          summary: "已采纳：停止 32 层扩容路线，将四频段鲁棒分位归一化 5 折消融与临床协议核查签批为本轮核心工作包。",
          createdAt: "2026-12-25 08:32",
          readerId: "cnt_human_treatment_01",
        },
        {
          treatmentRef: "guidance_effect_01j9k6t2",
          rootKind: "reasoning",
          disposition: "applied",
          goalImpact: "requires_evolution",
          summary: "已采纳，并结合电极脱落证据建议将前置质控门限纳入下阶段目标边界（仅处理者评估，不等于目标已改）。",
          createdAt: "2026-12-25 15:05",
          readerId: "cnt_human_treatment_02",
        },
      ],
      searchableText:
        "指导 零延迟 频带归一化 四位尾零 停止扩容 重训 强烈要求 Plan Reasoning 已采纳 目标演化",
    },
    {
      kind: "HumanRequest",
      ref: "hr_01j9ka11api2",
      requestRef: "hr_01j9ka11api2",
      title: "申请第二家医院 125Hz 匿名测试队列只读访问路径",
      summary:
        "当前仅在 100Hz Sleep-EDF 队列验证了电极脱落阈值，需补充第二家医院 125Hz 匿名只读样本核验跨设备误杀率。",
      status: "satisfied",
      responseCount: 1,
      createdAt: "2026-12-25 11:20",
      readerId: "cnt_human_req_01",
      responses: [
        {
          responseRef: "hresp_01j9ka11_r1",
          decision: "provided",
          summary: "先提供 6 例匿名 125Hz 抽检协议说明供当前轮次核对高通阶数，完整队列下周审批到位后补充。",
          decidedAt: "2026-12-25 12:05",
          readerId: "cnt_human_resp_01",
          uploads: [
            {
              path: "cross_center_protocols.csv",
              mediaType: "text/csv",
              sizeLabel: "14.5 KB",
              readerId: "cnt_doc_protocols_csv",
            },
          ],
        },
      ],
      searchableText: "求助 协作 第二医院 125Hz 只读测试队列 匿名样本 高通阶数 答复",
    },
  ];

  const questions: PreviewQuestionArchiveItem[] = [
    {
      questionRef: "q_01j9k1",
      parentQuestionRef: null,
      title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
      status: "active",
      summary: isEnded
        ? "已确认结题：四频段鲁棒分位归一化在 5 折跨被试上达 Macro F1 0.7840（+0.0420，零延迟），并界定 >15% 电极脱落物理边界。"
        : "第 1 轮研究判断已排除单纯扩容假设（+0.0020）；第 2 轮已推进四频段鲁棒分位归一化与临床协议复核。",
      summarySource: "reasoning",
      latestOutcomeOneLine: isEnded
        ? "四频段归一化零延迟提升 +0.0420，已完成最终交付归档。"
        : "排除扩容假设，确认 δ 频段幅值漂移主导 N1 掉点。",
      readerId: "cnt_q1_original",
      creationBasisReaderId: "cnt_q1_creation_basis",
      cycles: [
        {
          cycleRef: "cyc_01j9k9",
          round: 2,
          label: isEnded ? "第 2 轮 · 已完成" : isAwaiting ? "第 2 轮 · 待确认结题" : "第 2 轮 · 进行中",
          status: isEnded ? "completed" : "active",
          currentStage: isEnded || isAwaiting ? "reasoning" : "bundle",
          cycleFocus: "验证四频段鲁棒分位归一化消融、核查 12 篇临床滤波协议并定位电极脱落边界",
          summary: isEnded
            ? "全部核心义务交付并通过研究综合结题核验。"
            : "主对照指标已接纳（Macro F1 0.7840，+0.0420），正推进高伪迹边界收口。",
          targetCounts: {
            committed: 2,
            running: isEnded ? 0 : 1,
            pending: 0,
            semantic_barrier: 1,
            technical_blocker: 0,
            cancelled: 0,
          },
          stages: [
            {
              ref: "cmt_c2_plan",
              stage: "plan",
              disposition: "已签批本轮工作包",
              summary: "签批 5 折四频段归一化消融与 12 篇临床协议核查 2 项核心义务。",
              contentState: "available",
              readerId: "cnt_q1_c2_plan",
            },
            {
              ref: "cmt_c2_bundle",
              stage: "bundle",
              disposition: isEnded ? "已汇总交卷" : "推进中（主对照已交付）",
              summary: "已接纳四频段 5 折消融报告（0.7840）与 12 篇协议对照表。",
              contentState: "available",
              readerId: "cnt_doc_fold5_summary",
            },
          ],
        },
        {
          cycleRef: "cyc_01j9k1",
          round: 1,
          label: "第 1 轮 · 已完成",
          status: "completed",
          currentStage: "reasoning",
          cycleFocus: "基线复现与 12 层 → 32 层深度扩容对照排查",
          summary: "证实 32 层扩容仅提升 +0.0020 且延迟 ×2.8，转向频段分布归一化路线。",
          targetCounts: {
            committed: 2,
            running: 0,
            pending: 0,
            semantic_barrier: 0,
            technical_blocker: 0,
            cancelled: 0,
          },
          stages: [
            {
              ref: "cmt_c1_reasoning",
              stage: "reasoning",
              disposition: "建议进入下一轮（next_cycle）",
              summary: "排除单纯扩容假设，定位 δ 频段跨被试 3.4 倍幅值漂移为主导机制。",
              contentState: "available",
              readerId: "cnt_q1_c1_reasoning",
            },
          ],
        },
      ],
      searchLayers: [
        {
          level: "reasoning",
          ref: "cmt_c1_reasoning",
          label: "第 1 轮研究判断",
          text: "排除 32 层扩容 假设 +0.0020 定位 δ 频段 3.4 倍幅值漂移 N1 浅睡掉点主因",
          readerId: "cnt_q1_c1_reasoning",
          cycleRef: "cyc_01j9k1",
        },
        {
          level: "target",
          ref: "cmt_01j9k9f5",
          label: "第 2 轮主对照交卷",
          text: "四频段鲁棒分位归一化 Macro F1 0.7840 Z-score 基线 0.7420 +0.0420 跨种子 std 0.0010 电极脱落 >15%",
          readerId: "cnt_doc_fold5_summary",
          cycleRef: "cyc_01j9k9",
        },
        {
          level: "plan",
          ref: "cmt_c2_plan",
          label: "第 2 轮研究计划",
          text: "签批 5 折四频段归一化消融 12 篇临床滤波协议 0.5Hz 高通 复用 Sleep-EDF",
          readerId: "cnt_q1_c2_plan",
          cycleRef: "cyc_01j9k9",
        },
        {
          level: "question",
          ref: "q_01j9k1",
          label: "问题定义",
          text: "跨被试 EEG 睡眠分期 域偏移机制 低样本校准 零额外延迟",
          readerId: "cnt_q1_original",
        },
      ],
    },
    {
      questionRef: "q_01j9k4",
      parentQuestionRef: "q_01j9k1",
      title: "Q1.1 · 四频段鲁棒分位归一化与 δ 频带消融验证",
      status: "active",
      summary: "定量拆解 δ/θ/α/β 四频段分位缩放对 N1 浅睡与宏平均 F1 的独立收益，并核验推理零额外延迟与随机种子稳定性。",
      summarySource: "objective",
      latestOutcomeOneLine: null,
      readerId: "cnt_doc_fold5_summary",
      cycles: [],
      searchLayers: [
        {
          level: "target",
          ref: "cmt_01j9k9f5",
          label: "五折消融报告",
          text: "去 δ 频带消融 0.7610 四频段归一化 0.7840 N1 F1 0.4890 seed 42 1024 2048",
          readerId: "cnt_doc_fold5_summary",
        },
        {
          level: "question",
          ref: "q_01j9k4",
          label: "子问题目标",
          text: "四频段鲁棒分位归一化 δ 频带消融验证 零额外延迟 随机种子稳定性",
          readerId: "cnt_doc_fold5_summary",
        },
      ],
    },
    {
      questionRef: "q_01j9k6",
      parentQuestionRef: "q_01j9k1",
      title: "Q1.2 · 电极脱落高伪迹边界界定与前置质控门限",
      status: "active",
      summary: "分离算法泛化不足与硬件电极脱落导致的信号缺失，建立可解释的劣质片段自动识别与过滤边界。",
      summarySource: "objective",
      latestOutcomeOneLine: null,
      readerId: "cnt_doc_protocols_csv",
      cycles: [],
      searchLayers: [
        {
          level: "question",
          ref: "q_01j9k6",
          label: "子问题目标",
          text: "电极脱落 高伪迹 边界界定 前置质控门限 100Hz 125Hz 采样率 0.5Hz 高通",
          readerId: "cnt_doc_protocols_csv",
        },
      ],
    },
    {
      questionRef: "q_01j9k2",
      parentQuestionRef: "q_01j9k1",
      title: "Q1.3 · 深度残差卷积扩容（12 层 → 32 层）全量重训探索",
      status: "pruned",
      summary: "第 1 轮已证实 32 层扩容仅提升 +0.0020 且推理延迟增加 2.8 倍；已剪枝停止后续投入，历史对照证据完整归档。",
      summarySource: "reasoning",
      latestOutcomeOneLine: "收益微弱（+0.0020），已排除单纯扩容假设。",
      readerId: "cnt_q1_c1_reasoning",
      cycles: [],
      searchLayers: [
        {
          level: "reasoning",
          ref: "out_01j9k2_r1",
          label: "第 1 轮反证结论",
          text: "深度残差卷积扩容 12 层 32 层 仅提升 +0.0020 延迟 2.8 倍 已剪枝 历史证据保留",
          readerId: "cnt_q1_c1_reasoning",
        },
      ],
    },
  ];

  return {
    questRef,
    questTitle: "跨医院脑电（EEG）睡眠分期域偏移机制与低样本零延迟校准策略研究",
    queryRevision: "qrev_01j9k9a7b2c4",
    referenceRevision: 7,
    papers,
    snapshots,
    baselines,
    datasets,
    environments,
    workMaterials,
    humanItems,
    questions,
    contents,
    custodyAssets: buildGlobalCustodyAssets(questRef),
  };
}
