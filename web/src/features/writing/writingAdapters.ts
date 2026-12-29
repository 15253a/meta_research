import {
  ProductError,
  clearWritingSideSession,
  createCompanionSession,
  fetchCompanionSessionMessages,
  fetchCompanionSessions,
  fetchWritingSideSession,
  forkWritingSideSession,
  refreshWritingSessionSnapshot,
  sendCompanionMessage,
  sendWritingSideMessage,
  startNewCompanionSession,
  updateCompanionSession,
  type CompanionFile,
  type CompanionMessage,
  type CompanionSessionMessagesResponse,
  type CompanionSessionSummary,
  type CompanionSessionSwitch,
  type CompanionSideClearResponse,
  type CompanionSideSessionResponse,
  type CompanionWritingMaterial,
  type CompanionWritingRequest,
  type WritingSnapshotRefreshResponse,
} from "@/api";
export {
  appendBackfillToMainInput,
  mergeSessionMessagesMap,
  parseWritingSlashCommand,
  resolveDefaultSelectedSessionRef,
  type WritingSlashCommand,
} from "@/companionMultiSessionState";
export {
  describeSnapshotRefreshOutcome,
  formatSnapshotObservedAt,
} from "@/writingSnapshotState";

/* ── Shared Constants (strictly aligned with companion_writing.py) ───── */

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

/**
 * Non-secret metadata for a provisioned external content-model credential reference.
 * Plaintext API keys are strictly forbidden here.
 */
export type SavedWritingCredentialMeta = {
  api_key_ref: string;
  label: string;
  endpoint: string;
  model: string;
  protocol: WritingTaskApiModel["protocol"];
  savedAt: number;
};

/* ── Route A Adapter & Future Backlog Seam Interfaces ────────────────── */

/**
 * Capability adapter separating UI from single-active-session (Route A) vs
 * future multi-session parallel backend (backlog ticket 1).
 */
export interface WritingSessionCapabilityAdapter {
  readonly mode: "single_active_session" | "multi_session_parallel";
  readonly supportsConcurrentSessions: boolean;
  readonly supportsExplicitSessionRef: boolean;
  readonly supportsHistoricalReadOnlyReplay: boolean;
  readonly discloseBoundaryLabel: string;
  readonly discloseBoundaryDetail: string;
  startNewSession(scopeRef: string, sessionRef?: string | null): Promise<CompanionSessionSwitch>;
  createWritingSession?: (params: {
    scopeRef: string;
    title?: string | null;
  }) => Promise<CompanionSessionSummary>;
  renameSession?: (params: {
    scopeRef: string;
    sessionRef: string;
    title: string;
  }) => Promise<CompanionSessionSummary>;
  archiveSession?: (params: {
    scopeRef: string;
    sessionRef: string;
  }) => Promise<CompanionSessionSummary>;
  fetchSessions?: (
    scopeRef: string,
    signal?: AbortSignal,
  ) => Promise<CompanionSessionSummary[]>;
  fetchSessionMessages?: (params: {
    scopeRef: string;
    sessionRef: string;
    limit?: number;
    beforeOrdinal?: number | null;
    signal?: AbortSignal;
  }) => Promise<CompanionSessionMessagesResponse>;
  sendWritingLaunch(params: {
    scopeRef: string;
    sessionRef?: string | null;
    requirements: string;
    writingRequest: CompanionWritingRequest;
  }): Promise<Record<string, unknown>>;
  sendFollowUpTurn(params: {
    scopeRef: string;
    sessionRef?: string | null;
    message: string;
  }): Promise<Record<string, unknown>>;
}

/**
 * Seam for ephemeral `/side` read-only side conversation (#12c-1).
 */
export interface WritingSideChannelSeam {
  readonly supported: boolean;
  readonly backlogTicketRef: string;
  readonly unavailableReason: string;
  fetchSideSession?: (params: {
    scopeRef: string;
    parentSessionRef: string;
    limit?: number;
    signal?: AbortSignal;
  }) => Promise<CompanionSideSessionResponse>;
  sendSidePrompt?: (params: {
    scopeRef: string;
    parentSessionRef: string;
    prompt: string;
  }) => Promise<Record<string, unknown>>;
  clearSideThread?: (params: {
    scopeRef: string;
    parentSessionRef: string;
  }) => Promise<CompanionSideClearResponse>;
  promoteToSession?: (params: {
    scopeRef: string;
    parentSessionRef: string;
    title?: string | null;
  }) => Promise<CompanionSessionSummary>;
}

/**
 * Seam for lightweight T0 snapshot manifest + single-session manual refresh (#12c-2).
 */
export interface WritingSnapshotSeam {
  readonly mode: "writing_inputs_materialization" | "t0_lightweight_manifest";
  readonly supportsManualRefresh: boolean;
  readonly backlogTicketRef: string;
  readonly discloseBoundaryNote: string;
  refreshSnapshot?: (params: {
    scopeRef: string;
    sessionRef: string;
    idempotencyNonce?: string;
    signal?: AbortSignal;
  }) => Promise<WritingSnapshotRefreshResponse>;
}

export const MULTI_SESSION_WRITING_ADAPTER: WritingSessionCapabilityAdapter = {
  mode: "multi_session_parallel",
  supportsConcurrentSessions: true,
  supportsExplicitSessionRef: true,
  supportsHistoricalReadOnlyReplay: true,
  discloseBoundaryLabel: "多会话并行模式",
  discloseBoundaryDetail:
    "同一项目下可同时并行运行多个独立写作会话、右侧研究助手会话与 /side 临时只读旁支；跨会话互不阻塞，单会话内严格按序执行并各自隔离底层原生会话与外部写作模型绑定。",
  startNewSession(scopeRef: string, sessionRef?: string | null) {
    return startNewCompanionSession(scopeRef, sessionRef);
  },
  createWritingSession({ scopeRef, title }) {
    return createCompanionSession(scopeRef, "writing", title);
  },
  renameSession({ scopeRef, sessionRef, title }) {
    return updateCompanionSession(sessionRef, scopeRef, { title });
  },
  archiveSession({ scopeRef, sessionRef }) {
    return updateCompanionSession(sessionRef, scopeRef, { status: "closed" });
  },
  async fetchSessions(scopeRef: string, signal?: AbortSignal) {
    const res = await fetchCompanionSessions(scopeRef, "writing", false, signal);
    return res.sessions;
  },
  fetchSessionMessages({ scopeRef, sessionRef, limit = 100, beforeOrdinal, signal }) {
    return fetchCompanionSessionMessages(sessionRef, scopeRef, limit, beforeOrdinal, signal);
  },
  sendWritingLaunch({ scopeRef, sessionRef, requirements, writingRequest }) {
    return sendCompanionMessage(requirements, scopeRef, null, writingRequest, sessionRef ?? null);
  },
  sendFollowUpTurn({ scopeRef, sessionRef, message }) {
    return sendCompanionMessage(message, scopeRef, null, undefined, sessionRef ?? null);
  },
};

export const SINGLE_SESSION_ROUTE_A_ADAPTER: WritingSessionCapabilityAdapter = {
  mode: "single_active_session",
  supportsConcurrentSessions: false,
  supportsExplicitSessionRef: false,
  supportsHistoricalReadOnlyReplay: true,
  discloseBoundaryLabel: "单活跃会话模式",
  discloseBoundaryDetail:
    "当前写作与研究助手共享同一项目下的单活跃会话；发起新写作任务或点击「+ 新建会话」会切入新代次，历史会话仅支持只读回看。排队或生成期间不可并发开新会话。",
  startNewSession(scopeRef: string) {
    return startNewCompanionSession(scopeRef);
  },
  sendWritingLaunch({ scopeRef, requirements, writingRequest }) {
    return sendCompanionMessage(requirements, scopeRef, null, writingRequest);
  },
  sendFollowUpTurn({ scopeRef, message }) {
    return sendCompanionMessage(message, scopeRef);
  },
};

export const REAL_SIDE_CHANNEL_SEAM: WritingSideChannelSeam = {
  supported: true,
  backlogTicketRef: "#12c-1",
  unavailableReason: "",
  fetchSideSession({ scopeRef, parentSessionRef, limit = 100, signal }) {
    return fetchWritingSideSession(parentSessionRef, scopeRef, limit, undefined, signal);
  },
  sendSidePrompt({ scopeRef, parentSessionRef, prompt }) {
    return sendWritingSideMessage(parentSessionRef, scopeRef, prompt);
  },
  clearSideThread({ scopeRef, parentSessionRef }) {
    return clearWritingSideSession(parentSessionRef, scopeRef);
  },
  promoteToSession({ scopeRef, parentSessionRef, title }) {
    return forkWritingSideSession(parentSessionRef, scopeRef, title);
  },
};

export const ROUTE_A_SIDE_CHANNEL_SEAM: WritingSideChannelSeam = {
  supported: false,
  backlogTicketRef: "backlog-writing-sessions-and-light-snapshot#1b",
  unavailableReason:
    "当前为单活跃会话模式，侧边只读旁支对话（/side）待后端多 Session 并行底座完成后接入，此处不模拟本地回复。",
};

export const T0_LIGHTWEIGHT_SNAPSHOT_SEAM: WritingSnapshotSeam = {
  mode: "t0_lightweight_manifest",
  supportsManualRefresh: true,
  backlogTicketRef: "#12c-2",
  discloseBoundaryNote:
    "发起写作时持久化轻量 T0 研究快照清单（语义短号，零 64 位哈希），锁定材料按需只读取用，不再预拷贝大目录；未手动刷新前基准不漂移，支持单会话按需点击「刷新快照」对齐最新研究进展。",
  refreshSnapshot({ scopeRef, sessionRef, idempotencyNonce, signal }) {
    return refreshWritingSessionSnapshot(sessionRef, scopeRef, idempotencyNonce, signal);
  },
};

export const ROUTE_A_SNAPSHOT_SEAM: WritingSnapshotSeam = {
  mode: "writing_inputs_materialization",
  supportsManualRefresh: false,
  backlogTicketRef: "#12c-2",
  discloseBoundaryNote:
    "当前发起写作时，手选资产版本按会话隔离挂载至工作空间只读目录 writing-inputs/，并以开始写作时刻作为研究基准；T0 轻快照清单与单会话手动刷新将在后续工单（#12c-2）接入。",
};

/* ── Safe Scoped sessionStorage Helpers (Strictly ZERO Plaintext Keys) ─ */

const DRAFT_STORAGE_PREFIX = "mr:writing-launch-draft:v1:";
const CRED_META_STORAGE_PREFIX = "mr:writing-cred-meta:v1:";

function sanitizeModelForStorage(
  model: CompanionWritingRequest["model"],
): CompanionWritingRequest["model"] {
  if (model.kind === "current") return { kind: "current" };
  if (model.kind === "configured_api") {
    return {
      kind: "configured_api",
      config_ref: typeof model.config_ref === "string" ? model.config_ref : "",
    };
  }
  return {
    kind: "task_api",
    endpoint: typeof model.endpoint === "string" ? model.endpoint : "",
    model: typeof model.model === "string" ? model.model : "",
    protocol:
      model.protocol === "openai_responses" || model.protocol === "anthropic_messages"
        ? model.protocol
        : "openai_chat_completions",
    api_key_ref: typeof model.api_key_ref === "string" ? model.api_key_ref : "",
    ...(typeof model.instructions === "string" && model.instructions
      ? { instructions: model.instructions }
      : {}),
  };
}

export function loadScopedWritingDraft(scopeRef: string | null): WritingLaunchDraft {
  if (!scopeRef || typeof window === "undefined") return INITIAL_WRITING_LAUNCH_DRAFT;
  try {
    const raw = window.sessionStorage.getItem(`${DRAFT_STORAGE_PREFIX}${scopeRef}`);
    if (!raw) return INITIAL_WRITING_LAUNCH_DRAFT;
    const parsed = JSON.parse(raw) as Partial<WritingLaunchDraft>;
    if (!parsed || typeof parsed !== "object") return INITIAL_WRITING_LAUNCH_DRAFT;
    const docType: CompanionWritingRequest["document_type"] =
      parsed.document_type === "paper" || parsed.document_type === "presentation"
        ? parsed.document_type
        : "report";
    const scope: CompanionWritingRequest["task_scope"] =
      parsed.task_scope === "outline" || parsed.task_scope === "revision"
        ? parsed.task_scope
        : "full_document";
    const materials: SelectedWritingMaterial[] = Array.isArray(parsed.materials)
      ? parsed.materials.filter(
          (item): item is SelectedWritingMaterial =>
            Boolean(item) &&
            typeof item === "object" &&
            typeof item.version_ref === "string" &&
            typeof item.content_hash === "string" &&
            typeof item.role === "string" &&
            typeof item.name === "string" &&
            typeof item.version_number === "number",
        )
      : [];
    return {
      document_type: docType,
      include_presentation:
        docType === "presentation" ? false : Boolean(parsed.include_presentation),
      task_scope: scope,
      requirements: typeof parsed.requirements === "string" ? parsed.requirements : "",
      materials,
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

export function loadScopedSavedCredentials(
  scopeRef: string | null,
): SavedWritingCredentialMeta[] {
  if (!scopeRef || typeof window === "undefined") return [];
  try {
    const raw = window.sessionStorage.getItem(`${CRED_META_STORAGE_PREFIX}${scopeRef}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is SavedWritingCredentialMeta => {
        if (!item || typeof item !== "object") return false;
        const rec = item as Record<string, unknown>;
        return (
          typeof rec.api_key_ref === "string" &&
          /^[A-Za-z0-9_-]{1,64}$/.test(rec.api_key_ref) &&
          typeof rec.endpoint === "string" &&
          typeof rec.model === "string" &&
          typeof rec.label === "string" &&
          (rec.protocol === "openai_chat_completions" ||
            rec.protocol === "openai_responses" ||
            rec.protocol === "anthropic_messages")
        );
      })
      .map((item) => ({
        api_key_ref: item.api_key_ref,
        label: item.label,
        endpoint: item.endpoint,
        model: item.model,
        protocol: item.protocol,
        savedAt: typeof item.savedAt === "number" ? item.savedAt : Date.now(),
      }));
  } catch {
    return [];
  }
}

export function upsertScopedSavedCredential(
  scopeRef: string | null,
  record: SavedWritingCredentialMeta,
): SavedWritingCredentialMeta[] {
  const existing = loadScopedSavedCredentials(scopeRef);
  const safeRecord: SavedWritingCredentialMeta = {
    api_key_ref: record.api_key_ref,
    label: record.label,
    endpoint: record.endpoint,
    model: record.model,
    protocol: record.protocol,
    savedAt: record.savedAt,
  };
  const next = [
    safeRecord,
    ...existing.filter((item) => item.api_key_ref !== safeRecord.api_key_ref),
  ].slice(0, 12);
  if (scopeRef && typeof window !== "undefined") {
    try {
      window.sessionStorage.setItem(
        `${CRED_META_STORAGE_PREFIX}${scopeRef}`,
        JSON.stringify(next),
      );
    } catch {
      // Ignore storage quota errors.
    }
  }
  return next;
}

/* ── Validators & File Classification Helpers ────────────────────────── */

export function isSecondaryWorkspacePath(path: string): boolean {
  return path.startsWith("writing-inputs/") || path.startsWith("companion-history/");
}

export function isTextPreviewableExtension(path: string): boolean {
  return /\.(md|markdown|txt|tex|bib|json|csv|tsv|yaml|yml|py|sh|log|toml|ini|rst)$/i.test(
    path,
  );
}

export function guessFileMediaType(path: string): string {
  const lower = path.toLowerCase();
  if (lower.endsWith(".md") || lower.endsWith(".markdown")) return "text/markdown";
  if (lower.endsWith(".tex")) return "application/x-tex";
  if (lower.endsWith(".bib")) return "application/x-bibtex";
  if (lower.endsWith(".json")) return "application/json";
  if (lower.endsWith(".csv")) return "text/csv";
  if (lower.endsWith(".tsv")) return "text/tab-separated-values";
  if (lower.endsWith(".yaml") || lower.endsWith(".yml")) return "application/yaml";
  if (lower.endsWith(".txt") || lower.endsWith(".log")) return "text/plain";
  if (lower.endsWith(".pdf")) return "application/pdf";
  if (lower.endsWith(".docx")) {
    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  }
  if (lower.endsWith(".pptx")) {
    return "application/vnd.openxmlformats-officedocument.presentationml.presentation";
  }
  if (lower.endsWith(".zip")) return "application/zip";
  if (lower.endsWith(".png")) return "image/png";
  if (lower.endsWith(".svg")) return "image/svg+xml";
  if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
  return "application/octet-stream";
}

export function isSafeCompanionDownloadUrl(file: CompanionFile): boolean {
  return (
    file.readable &&
    typeof file.download_url === "string" &&
    file.download_url.startsWith("/api/v1/companion/files/content?")
  );
}

export function classifyFilePreviewState(file: CompanionFile):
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
    trimmed
      .split("/")
      .some((part) => !part || part === "." || part === ".." || part.startsWith("."))
  ) {
    return "请填写安全的相对子目录（例如 deliverables/paper-v2，不能以 / 或 . 开头，不含 ..、\\ 或 :）。";
  }
  return null;
}

export function validateTaskEndpointUrl(endpoint: string): string | null {
  const trimmed = endpoint.trim();
  if (!trimmed) return "请填写完整的外部 API 接口地址。";
  if (trimmed.length > 2048) return "接口地址长度不能超过 2048 个字符。";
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
  savedCredentials: readonly SavedWritingCredentialMeta[] = [],
): string {
  if (model.kind === "current") return "当前研究模型";
  if (model.kind === "configured_api") {
    return model.config_ref ? `预配置 · ${model.config_ref}` : "服务端预配置模型";
  }
  const matched = savedCredentials.find((c) => c.api_key_ref === model.api_key_ref);
  if (matched) return `${matched.label} (${matched.model})`;
  return model.model ? `外部 API · ${model.model}` : "外部 API 模型";
}

export function isManagedCredentialRef(ref: string): boolean {
  return /^writing-[a-f0-9]{32}$/.test(ref.trim());
}

export function formatWritingApiError(error: unknown): string {
  if (error instanceof ProductError) {
    switch (error.code) {
      case "companion_session_busy":
        return "当前会话仍有回复正在排队或生成中，请等待完成后再发起新写作任务或切换新会话。";
      case "writing_credential_not_saved":
        return "外部模型密钥未确认保存（请核对接口地址、模型名、绑定范围与登录状态后重新输入密钥；写作要求已保留）。";
      case "writing_model_unavailable":
        return "所选写作模型暂时不可用，写作要求已保留。请核对模型设置后重试。";
      case "writing_material_version_unavailable":
        return "部分已选研究材料版本已变更或不可用，请刷新材料列表后重新勾选。";
      case "writing_material_quest_scope_invalid":
        return "所选资产属于其他研究项目，单项目写作会话禁止跨项目锁定外部项目资产。";
      case "writing_material_hidden":
        return "所选材料已被设为对研究隐藏，无法锁定到写作快照中。";
      case "writing_snapshot_requires_writing_session":
        return "仅正式写作会话支持刷新研究快照。";
      case "writing_snapshot_not_initialized":
        return "当前写作会话尚未发起写作基准，开始写作后即可按需手动刷新快照。";
      case "writing_snapshot_stale":
        return "本写作会话的快照已被其他操作更新，请刷新页面查看最新基准后再试。";
      case "writing_output_directory_invalid":
        return "输出子目录格式无效，请使用安全相对路径（例如 deliverables）。";
      case "content_model_endpoint_invalid":
      case "content_model_credential_invalid":
        return "外部模型接口地址、模型名称或密钥格式未通过校验，请核对后重试。";
      case "content_model_credential_scope_denied":
        return "该密钥引用与当前项目、接口地址或模型绑定不一致，原位换钥时请保持原地址与模型名不变。";
      case "companion_scope_stale":
        return "当前研究项目状态已切换，请刷新工作台状态后再提交。";
      case "companion_queue_full":
        return "当前助手消息队列已满，请稍候等待已有任务完成后再发送。";
      case "writing_quest_required":
        return "请先选定或创建一个研究项目，再配置外部写作模型或启动写作。";
      case "csrf_token_unavailable":
        return "登录凭据已失效或缺少安全令牌，请刷新页面重新登录后重试。";
      default:
        if (error.httpStatus === 409) {
          return `操作因状态冲突未完成（${error.code}），请刷新后重试。`;
        }
        return `请求未完成（${error.code}），已保留当前输入内容，请稍后重试。`;
    }
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "提交暂未完成，已保留你的写作要求，请稍后重试。";
}

/* ── Real Companion Turn Parsing & Presentation Helpers ──────────────── */

export type ParsedWritingLaunchMeta = {
  documentType: CompanionWritingRequest["document_type"];
  includePresentation: boolean;
  taskScope: CompanionWritingRequest["task_scope"];
  outputDirectory: string;
  model: CompanionWritingRequest["model"];
  snapshotRef: string | null;
  basisObservedAt: string | null;
  materials: Array<{
    role: CompanionWritingMaterial["role"];
    versionRef: string;
    pathLabel: string;
  }>;
};

export function companionMessageBody(message: CompanionMessage): string {
  return (
    (message.role === "user" ? message.display_message : null) ??
    message.content ??
    message.message ??
    message.text ??
    ""
  );
}

/**
 * Safely extract non-secret launch metadata from a real backend writing turn
 * rendered by `companion_writing.py:writing_message`. Returns null for ordinary turns.
 */
export function parseWritingLaunchTurnMeta(
  message: CompanionMessage,
): ParsedWritingLaunchMeta | null {
  if (message.role !== "user" || message.display_message == null) return null;
  const raw = message.content ?? message.message ?? message.text ?? "";
  const marker = "写作任务（普通助手会话）：\n";
  const markerIdx = raw.indexOf(marker);
  if (markerIdx === -1) return null;
  const afterMarker = raw.slice(markerIdx + marker.length);
  const newlineIdx = afterMarker.indexOf("\n");
  const jsonLine = (newlineIdx === -1 ? afterMarker : afterMarker.slice(0, newlineIdx)).trim();
  if (!jsonLine.startsWith("{")) return null;
  try {
    const parsed = JSON.parse(jsonLine) as Record<string, unknown>;
    const docType: CompanionWritingRequest["document_type"] =
      parsed.document_type === "paper" || parsed.document_type === "presentation"
        ? parsed.document_type
        : "report";
    const taskScope: CompanionWritingRequest["task_scope"] =
      parsed.task_scope === "outline" || parsed.task_scope === "revision"
        ? parsed.task_scope
        : "full_document";
    const rawModel =
      parsed.model && typeof parsed.model === "object"
        ? (parsed.model as Record<string, unknown>)
        : {};
    let model: CompanionWritingRequest["model"] = { kind: "current" };
    if (rawModel.kind === "configured_api" && typeof rawModel.config_ref === "string") {
      model = { kind: "configured_api", config_ref: rawModel.config_ref };
    } else if (
      rawModel.kind === "task_api" &&
      typeof rawModel.endpoint === "string" &&
      typeof rawModel.model === "string" &&
      typeof rawModel.api_key_ref === "string"
    ) {
      const protocol =
        rawModel.protocol === "openai_responses" || rawModel.protocol === "anthropic_messages"
          ? rawModel.protocol
          : "openai_chat_completions";
      model = {
        kind: "task_api",
        endpoint: rawModel.endpoint,
        model: rawModel.model,
        protocol,
        api_key_ref: rawModel.api_key_ref,
        ...(typeof rawModel.instructions === "string"
          ? { instructions: rawModel.instructions }
          : {}),
      };
    }

    const rawSnap =
      parsed.writing_snapshot && typeof parsed.writing_snapshot === "object"
        ? (parsed.writing_snapshot as Record<string, unknown>)
        : null;
    const snapshotRef =
      rawSnap && typeof rawSnap.snapshot_ref === "string" ? rawSnap.snapshot_ref : null;
    const rawSci =
      parsed.scientific_context && typeof parsed.scientific_context === "object"
        ? (parsed.scientific_context as Record<string, unknown>)
        : null;
    const basisObservedAt =
      rawSnap && typeof rawSnap.observed_at === "string"
        ? rawSnap.observed_at
        : rawSci && typeof rawSci.basis_observed_at === "string"
          ? rawSci.basis_observed_at
          : rawSci && typeof rawSci.basis_observed_at === "number"
            ? formatCompanionTimestamp(rawSci.basis_observed_at)
            : null;

    const materials: ParsedWritingLaunchMeta["materials"] = [];
    if (Array.isArray(parsed.materials)) {
      for (const entry of parsed.materials) {
        if (!entry || typeof entry !== "object") continue;
        const rec = entry as Record<string, unknown>;
        const role = rec.role;
        if (
          role !== "source" &&
          role !== "draft" &&
          role !== "feedback" &&
          role !== "document_template" &&
          role !== "presentation_template" &&
          role !== "dependency"
        ) {
          continue;
        }
        const rawDisplay = typeof rec.display_name === "string" ? rec.display_name.trim() : "";
        const rawPath = typeof rec.path === "string" ? rec.path : "";
        const shortName =
          rawDisplay || rawPath.split(/[\\/]/).pop() || String(rec.version_ref ?? "材料");
        materials.push({
          role,
          versionRef: typeof rec.version_ref === "string" ? rec.version_ref : "",
          pathLabel: shortName,
        });
      }
    }

    return {
      documentType: docType,
      includePresentation: Boolean(parsed.include_presentation),
      taskScope,
      outputDirectory:
        typeof parsed.output_directory === "string" && parsed.output_directory.trim()
          ? parsed.output_directory
          : "deliverables",
      model,
      snapshotRef,
      basisObservedAt,
      materials,
    };
  } catch {
    return null;
  }
}

/**
 * Inspect turns in the target session generation to recover the active writing model
 * (inherited by follow-up turns via backend `writing_model_json`).
 */
export function resolveActiveSessionWritingMeta(
  messages: readonly CompanionMessage[],
  generation: number,
): ParsedWritingLaunchMeta | null {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const msg = messages[i];
    if ((msg.native_session_generation ?? 1) !== generation) continue;
    const parsed = parseWritingLaunchTurnMeta(msg);
    if (parsed) return parsed;
  }
  return null;
}

export function detectAuthFailureInMessage(
  message: CompanionMessage,
  streamedText?: string | null,
): boolean {
  const code = (message.reason?.code ?? "").toLowerCase();
  if (
    code.includes("auth") ||
    code.includes("credential") ||
    code.includes("401") ||
    code.includes("403")
  ) {
    return true;
  }
  const body = `${streamedText ?? ""} ${companionMessageBody(message)}`.toLowerCase();
  if (!body.trim()) return false;
  return (
    /\b(http\s*401|http\s*403|401\s+unauthorized|403\s+forbidden|authentication_failed|content_model_credential)\b/i.test(
      body,
    ) ||
    (body.includes("鉴权失败") && (body.includes("401") || body.includes("403") || body.includes("密钥")))
  );
}

export function extractReferencedWorkspacePaths(
  text: string,
  files: readonly CompanionFile[],
): string[] {
  if (!text || files.length === 0) return [];
  const matched: string[] = [];
  for (const file of files) {
    if (matched.length >= 6) break;
    if (text.includes(file.path)) {
      matched.push(file.path);
    }
  }
  return matched;
}

export function formatCompanionTimestamp(ts: number | null | undefined): string {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) return "";
  const millis = ts > 1e12 ? ts : ts * 1000;
  try {
    return new Date(millis).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return "";
  }
}

export function sanitizeDisplayTextNoHex64(input: string): string {
  return input.replace(/\b[a-f0-9]{64}\b/gi, (match) => `${match.slice(0, 8)}…`);
}
