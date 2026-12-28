import type {
  CompanionFile,
  CompanionMessage,
  CompanionWritingMaterial,
  CompanionWritingRequest,
  ResearchAssetItem,
  ResearchAssetsView,
} from "@/api";
import type { PreviewScenarioId } from "./scenarios";

/* ── Shared Constants & Material Roles (strictly aligned with companion_writing.py) ── */

export const WRITING_DOCUMENT_TYPE_META: Record<
  CompanionWritingRequest["document_type"],
  { label: string; shortLabel: string; hint: string }
> = {
  report: {
    label: "研究报告",
    shortLabel: "报告",
    hint: "面向课题组或审阅者的严谨进展/结题报告（DOCX / PDF / Markdown）",
  },
  paper: {
    label: "学术文章",
    shortLabel: "论文",
    hint: "突出问题、缺口、方法与证据论证的学术手稿（优先 LaTeX 工程与 PDF）",
  },
  presentation: {
    label: "演示稿",
    shortLabel: "演示",
    hint: "适合组会汇报与答辩的精炼结构化演示文稿（可编辑 PPTX）",
  },
};

export const WRITING_TASK_SCOPE_META: Record<
  CompanionWritingRequest["task_scope"],
  { label: string; hint: string }
> = {
  full_document: {
    label: "完整文件",
    hint: "从结构、论证到正式排版文件完整交付",
  },
  outline: {
    label: "提纲",
    hint: "先敲定章节骨架、图表落位与关键论据映射",
  },
  revision: {
    label: "局部修改",
    hint: "基于已有前稿或反馈定向改写，范围外内容保持不动",
  },
};

export const WRITING_MATERIAL_ROLE_META: Record<
  CompanionWritingMaterial["role"],
  { label: string; group: "content" | "template" }
> = {
  source: { label: "研究材料", group: "content" },
  draft: { label: "前稿", group: "content" },
  feedback: { label: "修改反馈", group: "content" },
  document_template: { label: "主文模板", group: "template" },
  presentation_template: { label: "PPT 模板", group: "template" },
  dependency: { label: "模板依赖、图表或书目", group: "template" },
};

export const WRITING_PROTOCOL_LABELS: Record<
  "openai_chat_completions" | "openai_responses" | "anthropic_messages",
  string
> = {
  openai_chat_completions: "OpenAI Chat Completions（文本）",
  openai_responses: "OpenAI Responses（文本）",
  anthropic_messages: "Anthropic Messages（文本）",
};

export const INLINE_TEXT_PREVIEW_MAX_BYTES = 512 * 1024; // 512 KiB
export const COMPANION_FILE_DOWNLOAD_MAX_BYTES = 64 * 1024 * 1024; // 64 MiB

/* ── Types ───────────────────────────────────────────────────────────── */

export type SelectedWritingMaterial = CompanionWritingMaterial & {
  name: string;
  version_number: number;
};

export type WritingTaskApiModel = Extract<
  CompanionWritingRequest["model"],
  { kind: "task_api" }
>;

/**
 * Local resumable draft persisted per scopeRef in sessionStorage.
 * Plaintext API keys are NEVER part of this type or written to storage.
 */
export type WritingLaunchDraft = {
  document_type: CompanionWritingRequest["document_type"];
  include_presentation: boolean;
  task_scope: CompanionWritingRequest["task_scope"];
  requirements: string;
  materials: SelectedWritingMaterial[];
  model: CompanionWritingRequest["model"];
  output_directory: string | null;
  seedDeliverablePath: string | null;
};

export const INITIAL_WRITING_LAUNCH_DRAFT: WritingLaunchDraft = {
  document_type: "report",
  include_presentation: false,
  task_scope: "full_document",
  requirements: "",
  materials: [],
  model: { kind: "current" },
  output_directory: null,
  seedDeliverablePath: null,
};

export type SavedWritingCredentialRef = {
  api_key_ref: string;
  label: string;
  endpoint: string;
  model: string;
  protocol: WritingTaskApiModel["protocol"];
  savedAtLabel: string;
  status: "active" | "auth_failed";
};

/**
 * Seam for Backend Follow-up Ticket 2 (lightweight T0 research snapshot manifest):
 * Holds version pointers & anti-GC holds rather than bulk-copying files into writing-inputs/.
 */
export type PreviewWritingSnapshot = {
  snapshotRef: string;
  observedAtLabel: string;
  cycleSummary: string;
  questionCount: number;
  pointerCount: number;
  isLatest: boolean;
  refreshCount: number;
};

export type PreviewWritingMessage = {
  id: string;
  role: "user" | "assistant" | "system_notice";
  content: string;
  createdAtLabel: string;
  /** Collapsible first-turn launch metadata (strictly non-secret). */
  launchSummary?: {
    documentType: CompanionWritingRequest["document_type"];
    includePresentation: boolean;
    taskScope: CompanionWritingRequest["task_scope"];
    outputDirectory: string;
    modelLabel: string;
    snapshotLabel: string;
    materials: Array<{ role: CompanionWritingMaterial["role"]; name: string; versionNumber: number }>;
    seedDeliverablePath?: string | null;
  };
  /** Deliverable file paths created or updated in this turn. */
  referencedPaths?: string[];
  /** Explicit 401/403 failure banner preserving the turn for in-place re-key recovery. */
  authError?: {
    httpStatus: 401 | 403;
    apiKeyRef: string;
    endpoint: string;
    model: string;
    protocol: WritingTaskApiModel["protocol"];
    detail: string;
    resolved?: boolean;
  };
};

export type PreviewWritingSession = {
  sessionId: string;
  title: string;
  status: "draft" | "idle" | "running" | "auth_error";
  documentType: CompanionWritingRequest["document_type"];
  includePresentation: boolean;
  taskScope: CompanionWritingRequest["task_scope"];
  outputDirectory: string;
  model: CompanionWritingRequest["model"];
  modelLabel: string;
  snapshot: PreviewWritingSnapshot;
  selectedMaterials: SelectedWritingMaterial[];
  messages: PreviewWritingMessage[];
  updatedAtLabel: string;
};

export type PreviewWorkspaceFile = CompanionFile & {
  mediaType: string;
  description: string;
  /** Lazily read on click when readable && bytes <= 512 KiB && text-like. */
  previewText?: string;
  binaryHint?: string;
};

/** Parallel session record for the right persistent CompanionPane (P1/P2/P3). */
export type PreviewCompanionSessionRecord = {
  sessionId: string;
  generation: number;
  title: string;
  updatedAtLabel: string;
  status: "idle" | "running";
  messages: CompanionMessage[];
};

export type PreviewWritingStudioData = {
  questRef: string | null;
  scopeRef: string | null;
  questTitle: string;
  workspacePath: string | null;
  latestResearchLabel: string;
  latestCycleSummary: string;
  latestQuestionCount: number;
  latestPointerCount: number;
  savedCredentials: SavedWritingCredentialRef[];
  sessions: PreviewWritingSession[];
  files: PreviewWorkspaceFile[];
  /** Paginated RM asset pages (page 0 is initial snapshot; subsequent pages loaded via appendWritingAssetsPage). */
  assetPages: ResearchAssetsView[];
  /** Optional simulated server revision bump to test cross-revision pagination safety. */
  bumpedAssetPage?: ResearchAssetsView;
};

/* ── Safe Local Draft Persistence (sessionStorage, strictly zero plaintext keys) ── */

const DRAFT_STORAGE_PREFIX = "mr-preview:writing-launch-draft:";

function sanitizeModelForStorage(
  model: CompanionWritingRequest["model"],
): CompanionWritingRequest["model"] {
  if (model.kind === "current") return { kind: "current" };
  if (model.kind === "configured_api") {
    return { kind: "configured_api", config_ref: model.config_ref };
  }
  return {
    kind: "task_api",
    endpoint: model.endpoint,
    model: model.model,
    protocol: model.protocol,
    api_key_ref: model.api_key_ref,
    ...(model.instructions ? { instructions: model.instructions } : {}),
  };
}

export function loadScopedWritingDraft(scopeRef: string | null): WritingLaunchDraft {
  if (!scopeRef || typeof window === "undefined") return INITIAL_WRITING_LAUNCH_DRAFT;
  try {
    const raw = window.sessionStorage.getItem(`${DRAFT_STORAGE_PREFIX}${scopeRef}`);
    if (!raw) return INITIAL_WRITING_LAUNCH_DRAFT;
    const parsed = JSON.parse(raw) as Partial<WritingLaunchDraft>;
    if (!parsed || typeof parsed !== "object") return INITIAL_WRITING_LAUNCH_DRAFT;
    const docType =
      parsed.document_type === "paper" || parsed.document_type === "presentation"
        ? parsed.document_type
        : "report";
    const scope =
      parsed.task_scope === "outline" || parsed.task_scope === "revision"
        ? parsed.task_scope
        : "full_document";
    return {
      document_type: docType,
      include_presentation: docType === "presentation" ? false : Boolean(parsed.include_presentation),
      task_scope: scope,
      requirements: typeof parsed.requirements === "string" ? parsed.requirements : "",
      materials: Array.isArray(parsed.materials) ? parsed.materials : [],
      model: parsed.model ? sanitizeModelForStorage(parsed.model) : { kind: "current" },
      output_directory:
        typeof parsed.output_directory === "string" ? parsed.output_directory : null,
      seedDeliverablePath:
        typeof parsed.seedDeliverablePath === "string" ? parsed.seedDeliverablePath : null,
    };
  } catch {
    return INITIAL_WRITING_LAUNCH_DRAFT;
  }
}

export function saveScopedWritingDraft(
  scopeRef: string | null,
  draft: WritingLaunchDraft,
): void {
  if (!scopeRef || typeof window === "undefined") return;
  try {
    const safePayload: WritingLaunchDraft = {
      document_type: draft.document_type,
      include_presentation:
        draft.document_type === "presentation" ? false : draft.include_presentation,
      task_scope: draft.task_scope,
      requirements: draft.requirements,
      materials: draft.materials,
      model: sanitizeModelForStorage(draft.model),
      output_directory: draft.output_directory,
      seedDeliverablePath: draft.seedDeliverablePath,
    };
    window.sessionStorage.setItem(
      `${DRAFT_STORAGE_PREFIX}${scopeRef}`,
      JSON.stringify(safePayload),
    );
  } catch {
    // Ignore storage quota errors in restricted browsing contexts.
  }
}

export function clearScopedWritingDraft(scopeRef: string | null): void {
  if (!scopeRef || typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(`${DRAFT_STORAGE_PREFIX}${scopeRef}`);
  } catch {
    // Ignore storage errors.
  }
}

/* ── File Classification & Validation Helpers ────────────────────────── */

export function isSecondaryWorkspacePath(path: string): boolean {
  return path.startsWith("writing-inputs/") || path.startsWith("companion-history/");
}

export function isTextPreviewableExtension(path: string): boolean {
  return /\.(md|markdown|txt|tex|bib|json|csv|tsv|yaml|yml|py|sh)$/i.test(path);
}

export function classifyFilePreviewState(file: PreviewWorkspaceFile):
  | { kind: "text_ready" }
  | { kind: "text_too_large" }
  | { kind: "unreadable_too_large" }
  | { kind: "binary" } {
  if (!file.readable) {
    return { kind: "unreadable_too_large" };
  }
  if (isTextPreviewableExtension(file.path)) {
    if (typeof file.bytes === "number" && file.bytes > INLINE_TEXT_PREVIEW_MAX_BYTES) {
      return { kind: "text_too_large" };
    }
    return { kind: "text_ready" };
  }
  return { kind: "binary" };
}

export function validateRelativeOutputDirectory(raw: string | null): string | null {
  if (raw === null) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.length > 512) return "输出子目录不能超过 512 个字符。";
  if (
    trimmed.startsWith("/") ||
    trimmed.includes("\\") ||
    trimmed.includes(":") ||
    trimmed.split("/").some((part) => !part || part === "." || part === ".." || part.startsWith("."))
  ) {
    return "请填写安全的相对子目录（例如 deliverables/paper-v2，不能以 / 或 . 开头，不含 ..、\\ 或 :）。";
  }
  return null;
}

export function validateTaskEndpointUrl(endpoint: string): string | null {
  const trimmed = endpoint.trim();
  if (!trimmed) return "请填写完整的外部 API 接口地址。";
  if (/[\s\u0000-\u001f]/.test(trimmed)) return "接口地址不能包含空白或控制字符。";
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return "接口地址仅支持 https:// 或 http://。";
    }
    if (parsed.username || parsed.password || parsed.search || parsed.hash) {
      return "接口地址不能携带账号密码、查询参数（?）或锚点（#）。";
    }
  } catch {
    return "接口地址格式无效，请填写完整 URL（例如 https://api.example.com/v1/chat/completions）。";
  }
  return null;
}

export function describeWritingModelShort(
  model: CompanionWritingRequest["model"],
  savedCredentials: readonly SavedWritingCredentialRef[] = [],
): string {
  if (model.kind === "current") return "当前 Codex 模型";
  if (model.kind === "configured_api") {
    return model.config_ref ? `预配置 · ${model.config_ref}` : "服务端预配置模型";
  }
  const matched = savedCredentials.find((c) => c.api_key_ref === model.api_key_ref);
  if (matched) return `${matched.label} (${matched.model})`;
  return model.model ? `外部 API · ${model.model}` : "本次指定外部 API";
}

export function generateSafeCredentialRef(): string {
  const hex = Array.from({ length: 32 }, (_, idx) =>
    ((Date.now() + idx * 7919 + Math.floor(Math.random() * 65535)) % 16).toString(16),
  ).join("");
  return `writing-${hex}`;
}

/* ── Paginated RM Asset Fixtures (exercises real writingMaterialLabel & revision merge) ── */

function makeHex64(seed: string): string {
  const base = seed.replace(/[^a-f0-9]/gi, "").toLowerCase() || "a1b2c3d4";
  return base.repeat(Math.ceil(64 / base.length)).slice(0, 64);
}

function makeAssetItem(opts: {
  assetRef: string;
  versionRef: string;
  versionNumber: number;
  displayName: string;
  sourceKind: "file" | "directory" | "text";
  mediaType: string;
  byteCount: number;
  provenance?: Record<string, unknown>;
}): ResearchAssetItem {
  const contentHash = makeHex64(`${opts.versionRef}9f8e7d`);
  const manifestHash = makeHex64(`${opts.assetRef}3c2b1a`);
  const provenance = opts.provenance
    ? { ...opts.provenance, content_hash: contentHash }
    : {};
  return {
    asset_ref: opts.assetRef,
    version_ref: opts.versionRef,
    memory_ref: opts.versionRef,
    version_number: opts.versionNumber,
    source_kind: opts.sourceKind,
    display_name: opts.displayName,
    media_type: opts.mediaType,
    content_hash: contentHash,
    manifest_hash: manifestHash,
    byte_count: opts.byteCount,
    provenance,
    custody_modes: ["managed"],
    integrity: "verified",
    availability: "available",
    verification_observed_at: 1798350000,
    verification_pending: false,
    accepted_at: 1798350000,
    receipt: {
      issuer: "research_memory",
      kind: "asset_acceptance",
      receipt_ref: `rcpt_${opts.versionRef}`,
      subject_ref: opts.versionRef,
      payload_hash: makeHex64(`rcpt${opts.versionRef}`),
    },
  };
}

function buildActiveAssetPages(): {
  pages: ResearchAssetsView[];
  bumped: ResearchAssetsView;
} {
  // Include real target-root-artifact-NNNN items so writingMaterialLabel() decodes provenance -> readable relative paths!
  const page1Items: ResearchAssetItem[] = [
    makeAssetItem({
      assetRef: "ast_tpl_ieee",
      versionRef: "ver_tpl_ieee_v2",
      versionNumber: 2,
      displayName: "IEEEtran-TNSRE-2026-template.zip",
      sourceKind: "file",
      mediaType: "application/zip",
      byteCount: 184320,
    }),
    makeAssetItem({
      assetRef: "ast_tpl_pptx",
      versionRef: "ver_tpl_lab_deck_v1",
      versionNumber: 1,
      displayName: "Lab-Group-Meeting-Master.pptx",
      sourceKind: "file",
      mediaType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
      byteCount: 612400,
    }),
    makeAssetItem({
      assetRef: "ast_fig_confusion",
      versionRef: "ver_fig_conf_v3",
      versionNumber: 3,
      displayName: "target-root-artifact-0001",
      sourceKind: "file",
      mediaType: "application/pdf",
      byteCount: 94210,
      provenance: {
        schema_ref: "meta-research/target-root-artifact-provenance/v1",
        ordinal: 1,
        artifact_kind: "file",
        declared_relative_path: "figures/sleep_stage_confusion_5fold.pdf",
      },
    }),
    makeAssetItem({
      assetRef: "ast_tbl_ablation",
      versionRef: "ver_tbl_ablation_v2",
      versionNumber: 2,
      displayName: "target-root-artifact-0002",
      sourceKind: "file",
      mediaType: "text/csv",
      byteCount: 14560,
      provenance: {
        schema_ref: "meta-research/target-root-artifact-provenance/v1",
        ordinal: 2,
        artifact_kind: "file",
        declared_relative_path: "tables/four_band_ablation_metrics.csv",
      },
    }),
    makeAssetItem({
      assetRef: "ast_bib_sleep",
      versionRef: "ver_bib_sleep_v4",
      versionNumber: 4,
      displayName: "references-clinical-eeg-12.bib",
      sourceKind: "file",
      mediaType: "application/x-bibtex",
      byteCount: 28900,
    }),
    makeAssetItem({
      assetRef: "ast_draft_v1",
      versionRef: "ver_draft_r1_v1",
      versionNumber: 1,
      displayName: "cycle1-preliminary-manuscript-draft.md",
      sourceKind: "file",
      mediaType: "text/markdown",
      byteCount: 31240,
    }),
  ];

  const page2Items: ResearchAssetItem[] = [
    makeAssetItem({
      assetRef: "ast_reviewer_notes",
      versionRef: "ver_pi_feedback_v1",
      versionNumber: 1,
      displayName: "PI-内部审稿意见与图表要求.md",
      sourceKind: "file",
      mediaType: "text/markdown",
      byteCount: 6420,
    }),
    makeAssetItem({
      assetRef: "ast_fig_psd",
      versionRef: "ver_fig_psd_v1",
      versionNumber: 1,
      displayName: "target-root-artifact-0003",
      sourceKind: "file",
      mediaType: "image/svg+xml",
      byteCount: 73100,
      provenance: {
        schema_ref: "meta-research/target-root-artifact-provenance/v1",
        ordinal: 3,
        artifact_kind: "file",
        declared_relative_path: "figures/delta_band_cross_subject_drift.svg",
      },
    }),
    makeAssetItem({
      assetRef: "ast_protocols_dir",
      versionRef: "ver_protocols_dir_v2",
      versionNumber: 2,
      displayName: "target-root-artifact-0004",
      sourceKind: "directory",
      mediaType: "inode/directory",
      byteCount: 245000,
      provenance: {
        schema_ref: "meta-research/target-root-artifact-provenance/v1",
        ordinal: 4,
        artifact_kind: "directory",
        declared_relative_path: "clinical-protocols/12-cohort-audit",
      },
    }),
    makeAssetItem({
      assetRef: "ast_code_norm",
      versionRef: "ver_code_norm_v3",
      versionNumber: 3,
      displayName: "robust_four_band_norm.py",
      sourceKind: "file",
      mediaType: "text/x-python",
      byteCount: 9840,
    }),
  ];

  const baseView = (
    items: ResearchAssetItem[],
    offset: number,
    hasMore: boolean,
    inventoryRevision: number,
    revision: number,
    totalCount: number,
  ): ResearchAssetsView => ({
    loaded: true,
    status: "ready",
    revision,
    inventory_revision: inventoryRevision,
    items,
    custodies: [],
    roles: [],
    holds: [],
    release_assessments: [],
    reference_revision: 7,
    offset,
    limit: 6,
    total_count: totalCount,
    has_more: hasMore,
  });

  const bumpedNewItem = makeAssetItem({
    assetRef: "ast_new_eval_v1",
    versionRef: "ver_eval_official_v1",
    versionNumber: 1,
    displayName: "sleep-bench-eval-official-report.md",
    sourceKind: "file",
    mediaType: "text/markdown",
    byteCount: 11200,
  });

  return {
    pages: [
      baseView(page1Items, 0, true, 14, 14, 10),
      baseView(page2Items, 6, false, 14, 14, 10),
    ],
    bumped: baseView([bumpedNewItem, ...page1Items.slice(0, 5)], 0, true, 15, 15, 11),
  };
}

function buildEmptyAssetView(): ResearchAssetsView {
  return {
    loaded: true,
    status: "ready",
    revision: 1,
    inventory_revision: 1,
    items: [],
    custodies: [],
    roles: [],
    holds: [],
    release_assessments: [],
    reference_revision: 1,
    offset: 0,
    limit: 6,
    total_count: 0,
    has_more: false,
  };
}

/* ── Shared Workspace Files (deliverables/ + writing-inputs/ + companion-history/) ── */

function buildSharedWorkspaceFiles(scopeRef: string): PreviewWorkspaceFile[] {
  const ws = "init_ws_01j9k0";
  const dl = (path: string, sha: string) =>
    `/api/v1/companion/files/content?scope_ref=${encodeURIComponent(scopeRef)}&workspace_ref=${encodeURIComponent(ws)}&path=${encodeURIComponent(path)}&sha256=${sha}`;

  const reportMd = [
    "# 跨医院脑电睡眠分期域偏移机制与零延迟校准研究报告（v2）",
    "",
    "> 写作基准快照：第 2 轮 Bundle（已接纳交卷 `cmt_01j9k9f5` · `eval_qual_01`）",
    "",
    "## 1. 核心结论",
    "",
    "跨医院队列上的睡眠分期泛化下降，主导原因并非网络深度不足（第 1 轮已证 32 层扩容仅带来 `+0.0020` 收益且延迟增加 2.8 倍），而是 **δ 频段（0.5–4 Hz）跨受试者 3.4 倍幅值漂移** 与高通滤波口径不一致。",
    "",
    "在推理前施加 **四频段鲁棒分位归一化**，无需重新训练模型、零额外推理延迟，即在全部 5 折跨被试验证上将宏平均 F1 由 `0.7420` 提升至 `0.7840`（`+0.0420`，跨随机种子标准差 `0.0010`），浅睡 N1 F1 由 `0.4120` 提升至 `0.4890`。",
    "",
    "## 2. 精确对照读数（保留原始尾零）",
    "",
    "| 方法 | Macro F1 | N1 F1 | Cohen κ | 相对基线增量 |",
    "| :--- | ---: | ---: | ---: | ---: |",
    "| Z-score 基线 | `0.7420` | `0.4120` | `0.7010` | — |",
    "| 四频段鲁棒分位归一化（主方案） | `0.7840` | `0.4890` | `0.7500` | `+0.0420` |",
    "| 去 δ 频带消融 | `0.7610` | `0.4510` | `0.7240` | `-0.0230` |",
    "",
    "## 3. 适用边界与负结果说明",
    "",
    "- **硬件电极脱落边界**：在连续脱落占比 >15% 的 18 段高伪迹记录中，14 段存在连续 >90s 信号饱和，属于物理信号缺失；单纯频段归一化无法恢复缺失信息，需独立前置质控筛选。",
    "- **临床协议核查**：12 篇公开临床队列中有 9 篇未统一 0.5Hz 高通基线漂移阶数，部署时建议核对前端硬件滤波器参数。",
  ].join("\n");

  const paperTex = [
    "% IEEE TNSRE Manuscript Draft — Revision 2",
    "\\documentclass[journal]{IEEEtran}",
    "\\usepackage{amsmath,booktabs,graphicx}",
    "\\title{Zero-Latency Four-Band Robust Quantile Normalization for Cross-Hospital EEG Sleep Staging}",
    "\\begin{document}",
    "\\maketitle",
    "\\begin{abstract}",
    "Cross-hospital EEG sleep staging suffers severe generalization drops, particularly in stage N1.",
    "Rather than deepening backbone capacity (+0.0020 Macro F1 at 2.8x latency), we identify a 3.4x",
    "cross-subject amplitude drift in the delta band (0.5--4 Hz) as the dominant factor.",
    "Our zero-latency four-band robust quantile normalization raises 5-fold Macro F1 from 0.7420 to",
    "0.7840 (+0.0420, seed std 0.0010) and N1 F1 from 0.4120 to 0.4890 without retraining.",
    "\\end{abstract}",
    "",
    "\\section{Introduction}",
    "Clinical deployment of automated polysomnography (PSG) staging across institutions...",
    "\\section{Method: Four-Band Robust Quantile Normalization}",
    "For each 30-second epoch $x(t)$, we decompose the signal into $\\delta, \\theta, \\alpha, \\beta$ bands...",
    "\\end{document}",
  ].join("\n");

  const ablationCsv = [
    "method,macro_f1,n1_f1,cohen_kappa,seed_std,latency_overhead_ms",
    "zscore_baseline,0.7420,0.4120,0.7010,0.0020,0.00",
    "four_band_robust_quantile,0.7840,0.4890,0.7500,0.0010,0.00",
    "ablation_no_delta_band,0.7610,0.4510,0.7240,0.0015,0.00",
    "depth_32_retrain_cycle1,0.7440,0.4150,0.7030,0.0030,18.40",
  ].join("\n");

  const slidesOutlineMd = [
    "# 组会汇报 PPT 提纲（12 页 · 约 15 分钟）",
    "",
    "1. **封面**：跨医院 EEG 睡眠分期域偏移机制与零延迟校准",
    "2. **痛点**：跨中心 Macro F1 下跌 >8 个点，N1 浅睡误判率最高",
    "3. **排错路径（第 1 轮反证）**：32 层扩容仅 +0.0020，排除容量瓶颈",
    "4. **核心发现**：δ 频段 3.4 倍跨被试幅值漂移 + 9/12 临床协议滤波不统一",
    "5. **方法设计**：四频段鲁棒分位归一化（推理前零延迟、免重训）",
    "6. **核心定量结果**：5 折 Macro F1 `0.7420 → 0.7840`（`+0.0420`），N1 `0.4120 → 0.4890`",
    "7. **消融拆解**：去除 δ 频带即回落 `-0.0230`，验证机制归因",
    "8. **诚实边界**：电极脱落 >15% 属信号缺失，建议立项前置质控",
    "9. **下一步**：等待 T3 官方评分口径只读核验后定稿投稿",
  ].join("\n");

  const sha1 = makeHex64("delivreportv2");
  const sha2 = makeHex64("delivpapertex");
  const sha3 = makeHex64("delivpaperpdf");
  const sha4 = makeHex64("delivslidespptx");
  const sha5 = makeHex64("delivslidesmd");
  const sha6 = makeHex64("delivablationcsv");
  const sha7 = makeHex64("delivlargezip");
  const sha8 = makeHex64("inputieeecls");
  const sha9 = makeHex64("inputdraftv1");
  const sha10 = makeHex64("historysess1");

  return [
    {
      workspace_ref: ws,
      path: "deliverables/sleep-eeg-report-v2.md",
      sha256: sha1,
      bytes: 18420,
      readable: true,
      download_url: dl("deliverables/sleep-eeg-report-v2.md", sha1),
      mediaType: "text/markdown",
      description: "第 2 轮研究综合报告（Markdown 正式版）",
      previewText: reportMd,
    },
    {
      workspace_ref: ws,
      path: "deliverables/paper-ieee-tnsre/main.tex",
      sha256: sha2,
      bytes: 26310,
      readable: true,
      download_url: dl("deliverables/paper-ieee-tnsre/main.tex", sha2),
      mediaType: "application/x-tex",
      description: "IEEE TNSRE 投稿主稿 LaTeX 源文件",
      previewText: paperTex,
    },
    {
      workspace_ref: ws,
      path: "deliverables/paper-ieee-tnsre/manuscript-v2.pdf",
      sha256: sha3,
      bytes: 1482900,
      readable: true,
      download_url: dl("deliverables/paper-ieee-tnsre/manuscript-v2.pdf", sha3),
      mediaType: "application/pdf",
      description: "编译版学术论文 PDF（含 5 折混淆矩阵与频带漂移图）",
      binaryHint: "PDF 二进制排版成品，点击「下载原件」在本地 PDF 阅读器中审阅完整双栏版面与矢量插图。",
    },
    {
      workspace_ref: ws,
      path: "deliverables/group-meeting-slides-v1.pptx",
      sha256: sha4,
      bytes: 2340100,
      readable: true,
      download_url: dl("deliverables/group-meeting-slides-v1.pptx", sha4),
      mediaType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
      description: "12 页组会汇报可编辑 PPTX（配报告配套图表）",
      binaryHint: "可编辑 PPTX 演示文稿，点击「下载原件」用 PowerPoint / Keynote 打开演示或微调母版。",
    },
    {
      workspace_ref: ws,
      path: "deliverables/group-meeting-outline.md",
      sha256: sha5,
      bytes: 4920,
      readable: true,
      download_url: dl("deliverables/group-meeting-outline.md", sha5),
      mediaType: "text/markdown",
      description: "组会汇报 12 页故事线与每页讲稿要点",
      previewText: slidesOutlineMd,
    },
    {
      workspace_ref: ws,
      path: "deliverables/tables/ablation-metrics.csv",
      sha256: sha6,
      bytes: 1240,
      readable: true,
      download_url: dl("deliverables/tables/ablation-metrics.csv", sha6),
      mediaType: "text/csv",
      description: "与交卷原件一致的消融对照精确指标表（保留尾零）",
      previewText: ablationCsv,
    },
    {
      workspace_ref: ws,
      path: "deliverables/supplementary-waveforms-bundle.zip",
      sha256: sha7,
      bytes: 78_643_200, // 75 MiB (> 64 MiB download limit)
      readable: false,
      download_url: dl("deliverables/supplementary-waveforms-bundle.zip", sha7),
      mediaType: "application/zip",
      description: "高分辨率补充波形附件压缩包（超过 64 MiB 在线下载上限）",
      binaryHint: "该文件体积超过单文件 64 MiB 在线下载上限，请直接在宿主机助手持久化目录中获取。",
    },
    {
      workspace_ref: ws,
      path: "writing-inputs/01-IEEEtran.cls",
      sha256: sha8,
      bytes: 91200,
      readable: true,
      download_url: dl("writing-inputs/01-IEEEtran.cls", sha8),
      mediaType: "text/plain",
      description: "上次手选主文模板的只读输入副本（原样保留）",
      previewText: "% IEEEtran.cls — Read-only mounted copy from Research Memory version ver_tpl_ieee_v2\n% (Writing Agent never modifies writing-inputs/ in place.)\n\\NeedsTeXFormat{LaTeX2e}\n\\ProvidesClass{IEEEtran}[2026/01/15 v1.8b]",
    },
    {
      workspace_ref: ws,
      path: "writing-inputs/02-cycle1-preliminary-draft.md",
      sha256: sha9,
      bytes: 31240,
      readable: true,
      download_url: dl("writing-inputs/02-cycle1-preliminary-draft.md", sha9),
      mediaType: "text/markdown",
      description: "上次手选第 1 轮前稿的只读输入副本",
      previewText: "# 第 1 轮初步手稿（只读输入副本）\n\n第 1 轮完成了 12 层与 32 层网络深度对比，证实扩容并非泛化退化主因。",
    },
    {
      workspace_ref: ws,
      path: "companion-history/sess-01-native-session-1.json",
      sha256: sha10,
      bytes: 12840,
      readable: true,
      download_url: dl("companion-history/sess-01-native-session-1.json", sha10),
      mediaType: "application/json",
      description: "历史原生会话 1 的归档记录（/new 切换前导出）",
      previewText: JSON.stringify(
        {
          generation: 1,
          scope_ref: scopeRef,
          turns: 4,
          summary: "立项初期与研究助手核对 Sleep-EDF 5 折基线口径。",
        },
        null,
        2,
      ),
    },
  ];
}

/* ── Build Parallel Companion Sessions for Right CompanionPane (P1/P2/P3) ── */

export function buildCompanionSessionsForScenario(
  scenarioId: PreviewScenarioId,
  initialMessages: readonly CompanionMessage[],
): PreviewCompanionSessionRecord[] {
  if (scenarioId === "empty_onboarding") {
    return [
      {
        sessionId: "csess_welcome",
        generation: 1,
        title: "新手引导会话",
        updatedAtLabel: "刚刚",
        status: "idle",
        messages: [...initialMessages],
      },
    ];
  }

  return [
    {
      sessionId: "csess_active_2",
      generation: 2,
      title: "第 2 轮指标核对与答疑",
      updatedAtLabel: "刚刚",
      status: "idle",
      messages: [...initialMessages],
    },
    {
      sessionId: "csess_history_1",
      generation: 1,
      title: "立项与第 1 轮基线对齐",
      updatedAtLabel: "昨天 17:40",
      status: "idle",
      messages: [
        {
          message_ref: "hist1_u1",
          role: "user",
          status: "completed",
          content: "帮我确认一下第 1 轮里 32 层网络扩容为什么被排除了，证据够扎实吗？",
        },
        {
          message_ref: "hist1_a1",
          role: "assistant",
          status: "completed",
          content: [
            "已核对第 1 轮研究判断原件（`cmt_c1_reasoning`）：",
            "",
            "- 12 层 → 32 层全量重训在 5 折跨被试验证上仅提升 `+0.0020`（`0.7420 → 0.7440`），低于跨种子波动 `0.0030`；",
            "- 推理单步延迟增加了 **2.8 倍**（`+18.40 ms`），且 N1 浅睡误判分布几乎未变；",
            "- 因此第 1 轮将其剪枝留档，第 2 轮把焦点转到频段幅值偏移与零延迟校准。",
          ].join("\n"),
        },
      ],
    },
  ];
}

/* ── Build P4 Writing Studio Fixtures per Scenario ─────────────────────── */

export function buildWritingStudioForScenario(
  scenarioId: PreviewScenarioId,
): PreviewWritingStudioData {
  if (scenarioId === "empty_onboarding") {
    return {
      questRef: null,
      scopeRef: null,
      questTitle: "尚未设定研究项目",
      workspacePath: null,
      latestResearchLabel: "暂无研究快照",
      latestCycleSummary: "尚未立项",
      latestQuestionCount: 0,
      latestPointerCount: 0,
      savedCredentials: [],
      sessions: [],
      files: [],
      assetPages: [buildEmptyAssetView()],
    };
  }

  const questRef = "qst_01j9k0";
  const scopeRef = `quest:${questRef}`;
  const workspacePath = "/data/meta-research/workspaces/companion/init_ws_01j9k0";
  const isZeroAssetDemo = scenarioId === "barrier_escalation";
  const activeAssets = buildActiveAssetPages();

  const savedCredentials: SavedWritingCredentialRef[] = [
    {
      api_key_ref: "writing-7f3a91c0b2e448d69a1f3e5c7d9b2a41",
      label: "学术润色专用 · Claude",
      endpoint: "https://api.anthropic.com/v1/messages",
      model: "claude-sonnet-4-5",
      protocol: "anthropic_messages",
      savedAtLabel: "昨天 21:15",
      status: "active",
    },
    {
      api_key_ref: "writing-9c1d44e8a7f240b38e6d12c5f9a03b72",
      label: "审稿精修备用 · OpenAI",
      endpoint: "https://api.openai.com/v1/responses",
      model: "gpt-5.2",
      protocol: "openai_responses",
      savedAtLabel: "3 天前",
      status: "auth_failed",
    },
  ];

  const sessions: PreviewWritingSession[] = [
    {
      sessionId: "wsess_paper_main",
      title: "主论文 · IEEE TNSRE 初稿",
      status: "idle",
      documentType: "paper",
      includePresentation: false,
      taskScope: "full_document",
      outputDirectory: "deliverables/paper-ieee-tnsre",
      model: {
        kind: "task_api",
        endpoint: "https://api.anthropic.com/v1/messages",
        model: "claude-sonnet-4-5",
        protocol: "anthropic_messages",
        api_key_ref: "writing-7f3a91c0b2e448d69a1f3e5c7d9b2a41",
      },
      modelLabel: "学术润色专用 · Claude (claude-sonnet-4-5)",
      snapshot: {
        snapshotRef: "wsnap_t0_c2_01",
        observedAtLabel: "今天 13:15 · 第 2 轮 Bundle（T1/T2 已接纳）",
        cycleSummary: "3 项活跃子课题 · 第 2 轮已接纳 2 份定量消融与 1 份临床协议核查",
        questionCount: 4,
        pointerCount: 18,
        isLatest: false, // Allows testing one-click 「刷新快照到最新研究进度」!
        refreshCount: 0,
      },
      selectedMaterials: [
        {
          version_ref: "ver_tpl_ieee_v2",
          content_hash: makeHex64("ver_tpl_ieee_v29f8e7d"),
          role: "document_template",
          name: "IEEEtran-TNSRE-2026-template.zip",
          version_number: 2,
        },
        {
          version_ref: "ver_fig_conf_v3",
          content_hash: makeHex64("ver_fig_conf_v39f8e7d"),
          role: "dependency",
          name: "figures/sleep_stage_confusion_5fold.pdf",
          version_number: 3,
        },
      ],
      updatedAtLabel: "10 分钟前",
      messages: [
        {
          id: "wm_p1_u1",
          role: "user",
          createdAtLabel: "今天 13:16",
          content:
            "请按 IEEE TNSRE 期刊双栏模板起草完整英文学术论文初稿。重点讲清从第 1 轮排除 32 层扩容到第 2 轮定位 δ 频段幅值漂移的机理故事，保留所有 5 折精确指标尾零，并在 Discussion 如实交代电极脱落 >15% 的适用边界。",
          launchSummary: {
            documentType: "paper",
            includePresentation: false,
            taskScope: "full_document",
            outputDirectory: "deliverables/paper-ieee-tnsre",
            modelLabel: "学术润色专用 · Claude (claude-sonnet-4-5)",
            snapshotLabel: "今天 13:15 · 第 2 轮 Bundle（18 项只读版本指针）",
            materials: [
              { role: "document_template", name: "IEEEtran-TNSRE-2026-template.zip", versionNumber: 2 },
              { role: "dependency", name: "figures/sleep_stage_confusion_5fold.pdf", versionNumber: 3 },
            ],
          },
        },
        {
          id: "wm_p1_a1",
          role: "assistant",
          createdAtLabel: "今天 13:24",
          content: [
            "已完成 IEEE TNSRE 双栏手稿初稿并通过只读核验子智能体复核（数字、尾零、引用与图注一致），已写入共享写作文件夹：",
            "",
            "- **LaTeX 工程主稿**：`deliverables/paper-ieee-tnsre/main.tex`",
            "- **编译预览 PDF**：`deliverables/paper-ieee-tnsre/manuscript-v2.pdf`",
            "- **配套消融数据表**：`deliverables/tables/ablation-metrics.csv`",
            "",
            "### 本版核心结构与核验摘要",
            "1. **Introduction & Mechanism**：以第 1 轮 32 层扩容反证（`+0.0020` / `2.8x` 延迟）自然引出频段偏移假设，去除了冗余免责套话；",
            "2. **Results**：主表与正文严格保留 4 位尾零（Macro F1 `0.7420 → 0.7840`，N1 `0.4120 → 0.4890`，种子标准差 `0.0010`）；",
            "3. **Limitations**：将 14/18 段连续 >90s 电极脱落饱和作为具体科学适用边界写入 Section IV-C。",
            "",
            "你可以点击下方成稿胶囊或左侧文件栏直接预览/下载，或者在下方继续告诉我需要调整哪一节。",
          ].join("\n"),
          referencedPaths: [
            "deliverables/paper-ieee-tnsre/main.tex",
            "deliverables/paper-ieee-tnsre/manuscript-v2.pdf",
            "deliverables/tables/ablation-metrics.csv",
          ],
        },
        {
          id: "wm_p1_u2",
          role: "user",
          createdAtLabel: "今天 13:32",
          content: "Abstract 稍微偏长了一点，压缩到 160 词以内，并把 12 篇临床协议核查的关键数字补一句进 Section IV。",
        },
        {
          id: "wm_p1_a2",
          role: "assistant",
          createdAtLabel: "今天 13:35",
          content: [
            "已原地修订 `deliverables/paper-ieee-tnsre/main.tex` 并重新编译 PDF：",
            "",
            "- **Abstract** 已精简至 **148 词**，直接落位核心机理与 `0.7420 → 0.7840`（`+0.0420`）主读数；",
            "- **Section IV-B** 新增 12 篇临床队列滤波口径核查段落（9/12 篇未统一 0.5Hz 高通阶数），引用与 `eval_qual_01` 保持逐字一致。",
          ].join("\n"),
          referencedPaths: [
            "deliverables/paper-ieee-tnsre/main.tex",
            "deliverables/paper-ieee-tnsre/manuscript-v2.pdf",
          ],
        },
      ],
    },
    {
      sessionId: "wsess_slides_lab",
      title: "组会汇报 PPT 与综合报告",
      status: "idle",
      documentType: "report",
      includePresentation: true,
      taskScope: "full_document",
      outputDirectory: "deliverables",
      model: { kind: "current" },
      modelLabel: "当前 Codex 模型",
      snapshot: {
        snapshotRef: "wsnap_t0_c2_02",
        observedAtLabel: "今天 14:22 · 第 2 轮最新快照",
        cycleSummary: "3 项活跃子课题 · 已同步全部 5 折指标与 12 篇临床协议核查",
        questionCount: 4,
        pointerCount: 21,
        isLatest: true,
        refreshCount: 1,
      },
      selectedMaterials: [
        {
          version_ref: "ver_tpl_lab_deck_v1",
          content_hash: makeHex64("ver_tpl_lab_deck_v19f8e7d"),
          role: "presentation_template",
          name: "Lab-Group-Meeting-Master.pptx",
          version_number: 1,
        },
      ],
      updatedAtLabel: "25 分钟前",
      messages: [
        {
          id: "wm_s1_u1",
          role: "user",
          createdAtLabel: "今天 13:58",
          content:
            "写一份面向课题组周会的中文研究进展报告，并同时生成 12 页可编辑配套 PPT（控制在 15 分钟讲完，重点展示第 1 轮排错到第 2 轮突破的证据链）。",
          launchSummary: {
            documentType: "report",
            includePresentation: true,
            taskScope: "full_document",
            outputDirectory: "deliverables",
            modelLabel: "当前 Codex 模型",
            snapshotLabel: "今天 14:22 · 第 2 轮最新快照（21 项只读版本指针）",
            materials: [
              { role: "presentation_template", name: "Lab-Group-Meeting-Master.pptx", versionNumber: 1 },
            ],
          },
        },
        {
          id: "wm_s1_a1",
          role: "assistant",
          createdAtLabel: "今天 14:04",
          content: [
            "中文综合进展报告与配套 12 页组会 PPT 均已生成并保存到共享目录 `deliverables/`：",
            "",
            "- **中文研究报告**：`deliverables/sleep-eeg-report-v2.md`",
            "- **配套可编辑演示稿**：`deliverables/group-meeting-slides-v1.pptx`",
            "- **12 页讲稿提纲**：`deliverables/group-meeting-outline.md`",
            "",
            "两个文件共享同一份精确读数表，未出现口径漂移。需要增删某页幻灯片或改口语化讲稿时直接在这里说即可。",
          ].join("\n"),
          referencedPaths: [
            "deliverables/sleep-eeg-report-v2.md",
            "deliverables/group-meeting-slides-v1.pptx",
            "deliverables/group-meeting-outline.md",
          ],
        },
      ],
    },
    {
      sessionId: "wsess_sec3_rekey",
      title: "审稿精修线程（演示 401 原地换 Key）",
      status: "auth_error",
      documentType: "paper",
      includePresentation: false,
      taskScope: "revision",
      outputDirectory: "deliverables/paper-ieee-tnsre",
      model: {
        kind: "task_api",
        endpoint: "https://api.openai.com/v1/responses",
        model: "gpt-5.2",
        protocol: "openai_responses",
        api_key_ref: "writing-9c1d44e8a7f240b38e6d12c5f9a03b72",
      },
      modelLabel: "审稿精修备用 · OpenAI (gpt-5.2)",
      snapshot: {
        snapshotRef: "wsnap_t0_c2_03",
        observedAtLabel: "今天 14:10 · 第 2 轮 Bundle",
        cycleSummary: "3 项活跃子课题 · 局部润色任务",
        questionCount: 4,
        pointerCount: 18,
        isLatest: false,
        refreshCount: 0,
      },
      selectedMaterials: [],
      updatedAtLabel: "42 分钟前",
      messages: [
        {
          id: "wm_r1_u1",
          role: "user",
          createdAtLabel: "今天 14:11",
          content:
            "基于 deliverables/paper-ieee-tnsre/main.tex，逐段润色 Section III（Method）的数学符号一致性，确保公式里的频段下标与表 1 完全一致。",
          launchSummary: {
            documentType: "paper",
            includePresentation: false,
            taskScope: "revision",
            outputDirectory: "deliverables/paper-ieee-tnsre",
            modelLabel: "审稿精修备用 · OpenAI (gpt-5.2)",
            snapshotLabel: "今天 14:10 · 第 2 轮 Bundle（18 项只读版本指针）",
            materials: [],
            seedDeliverablePath: "deliverables/paper-ieee-tnsre/main.tex",
          },
        },
        {
          id: "wm_r1_a1",
          role: "assistant",
          createdAtLabel: "今天 14:11",
          content:
            "调用外部写作模型 `gpt-5.2` 时服务商返回 **HTTP 401 鉴权失败**（`authentication_failed`）。按写作约定，我没有悄悄改用默认模型代写，本次对话、前稿路径与要求均已原样保留。请更新该引用的 API 密钥后继续。",
          authError: {
            httpStatus: 401,
            apiKeyRef: "writing-9c1d44e8a7f240b38e6d12c5f9a03b72",
            endpoint: "https://api.openai.com/v1/responses",
            model: "gpt-5.2",
            protocol: "openai_responses",
            detail: "服务端拒收当前绑定密钥（401）。原地更新密钥后，原引用保持不变，可立刻在当前会话续写。",
          },
        },
      ],
    },
  ];

  return {
    questRef,
    scopeRef,
    questTitle:
      scenarioId === "ended"
        ? "跨被试 EEG 睡眠分期域偏移机制与低样本校准（已结题归档）"
        : "跨被试 EEG 睡眠分期域偏移机制与低样本校准",
    workspacePath,
    latestResearchLabel:
      scenarioId === "ended"
        ? "第 2 轮 · 结题归档定版快照"
        : "刚刚 · 第 2 轮最新进展（含最新评估记录）",
    latestCycleSummary:
      scenarioId === "ended"
        ? "4 项子课题 · 全部核心交付物已确认归档"
        : "3 项活跃子课题 · 第 2 轮最新评估与协议核查已同步",
    latestQuestionCount: 4,
    latestPointerCount: 23,
    savedCredentials,
    sessions,
    files: buildSharedWorkspaceFiles(scopeRef),
    assetPages: isZeroAssetDemo ? [buildEmptyAssetView()] : activeAssets.pages,
    bumpedAssetPage: isZeroAssetDemo ? undefined : activeAssets.bumped,
  };
}
