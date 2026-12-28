import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  Check,
  CheckCircle2,
  Cpu,
  Globe,
  KeyRound,
  Languages,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  Server,
  SlidersHorizontal,
  Sparkles,
  Terminal,
  Trash2,
  Webhook,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import { RESEARCH_STYLES } from "@/researchStyle";
import type {
  ExternalMcpConnection,
  ExternalMcpService,
  LiteratureConfiguration,
  ResearchStyle,
  SearchSourceApiContract,
  SearchSourceSafeForm,
  SearchSourceTestReport,
  SearchSourceView,
} from "@/api";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
  ProgressBar,
  Switch,
  Textarea,
} from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";

type SettingsSectionId = "runtime" | "literature" | "account" | "preferences";

const SECTIONS: Array<{
  id: SettingsSectionId;
  label: string;
  desc: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  {
    id: "runtime",
    label: "研究运行条件",
    desc: "风格 · 软预算 · 阶段模型 · GPU",
    icon: SlidersHorizontal,
  },
  {
    id: "literature",
    label: "文献与外部能力",
    desc: "DeepFetch 搜索源 · 图书馆 · MCP",
    icon: BookOpen,
  },
  {
    id: "account",
    label: "Codex 账户与引擎",
    desc: "登录额度 · Fast 快速通道",
    icon: KeyRound,
  },
  {
    id: "preferences",
    label: "界面偏好与遥测",
    desc: "输出语言 · 静止画面 · 遥测授权",
    icon: Languages,
  },
];

const STAGE_MODEL_OPTIONS = [
  "gpt-5.4",
  "gpt-5.3-codex",
  "gpt-5.2",
  "o4-mini-high",
];

const STAGE_LABELS: Array<{
  key: "idea" | "plan" | "bundle" | "target" | "reasoning";
  label: string;
}> = [
  { key: "idea", label: "研究构想（Idea）" },
  { key: "plan", label: "研究计划（Plan）" },
  { key: "bundle", label: "工作安排（Bundle）" },
  { key: "target", label: "任务执行（Target）" },
  { key: "reasoning", label: "综合判断（Reasoning）" },
];

const GPU_CHOICES = [
  {
    uuid: "GPU-9b4a2e11-440c-a100-0001",
    name: "NVIDIA A100-SXM4-80GB",
    memoryGib: "80.0 GiB",
  },
  {
    uuid: "GPU-9b4a2e11-440c-a100-0002",
    name: "NVIDIA A100-SXM4-80GB",
    memoryGib: "80.0 GiB",
  },
];

/* ── Real-Contract DeepFetch Search Source Helpers & Fixtures ─────── */

type SearchSourceDraft =
  | { kind: "website"; name: string; instructions: string; url: string }
  | {
      kind: "api";
      name: string;
      instructions: string;
      template: "crossref" | "custom";
      contract: SearchSourceApiContract;
      fixedParameters: string;
      credentialMode: "keep" | "replace" | "clear";
      credentialValue: string;
    }
  | {
      kind: "mcp";
      name: string;
      instructions: string;
      connectionMode: "keep" | "replace";
      connectionJson: string;
    };

type SearchSourceEditorState = {
  source?: SearchSourceView;
  draft: SearchSourceDraft;
  probeQuery: string;
  report: SearchSourceTestReport | null;
  testing: boolean;
  error: string | null;
};

const CAPABILITY_NAMES: Record<string, string> = {
  connection: "连接",
  authentication: "认证",
  search: "搜索",
  abstract: "摘要",
  page_read: "网页读取",
  fulltext: "论文全文",
};

const CAPABILITY_STATUS_META: Record<
  "verified" | "unverified" | "limited" | "failed",
  { label: string; tone: "committed" | "neutral" | "caution" | "blocker" }
> = {
  verified: { label: "已验证", tone: "committed" },
  unverified: { label: "未验证", tone: "neutral" },
  limited: { label: "受限", tone: "caution" },
  failed: { label: "失败", tone: "blocker" },
};

const CAPABILITY_REASON_NAMES: Record<string, string> = {
  not_probed: "本次测试未验证此能力",
  http_response: "服务器已返回响应",
  not_required: "此接口不需要认证",
  not_required_or_unknown: "未验证认证要求",
  catalog_discovered: "已完成初始化和工具目录发现",
  catalog_only: "只发现目录，未验证业务能力",
  credential_request_accepted_without_authentication_proof:
    "带凭据的请求被接受，尚不能独立证明认证有效",
  parsed_results: "已解析查询结果",
  mapped_abstract: "已解析结果中的摘要",
  page_read_only: "仅验证网页读取，未验证站内搜索或论文全文",
  credential_missing: "认证方式需要配置 API Key",
};

function emptyApiContract(): SearchSourceApiContract {
  return {
    endpoint: "",
    method: "GET",
    query_parameter: "q",
    limit_parameter: "limit",
    fixed_parameters: {},
    auth: { kind: "none" },
    items_path: ["items"],
    fields: { title: ["title"], url: ["url"] },
    result_kind: "paper_metadata",
  };
}

function newSearchSourceDraft(kind: SearchSourceDraft["kind"]): SearchSourceDraft {
  const common = { name: "", instructions: "" };
  if (kind === "website") {
    return { ...common, kind: "website", url: "" };
  }
  if (kind === "mcp") {
    return {
      ...common,
      kind: "mcp",
      connectionMode: "replace",
      connectionJson: JSON.stringify(
        {
          transport: "streamable_http",
          url: "https://mcp.lab.internal/literature-search",
          headers: {},
        },
        null,
        2,
      ),
    };
  }
  return {
    ...common,
    kind: "api",
    template: "crossref",
    contract: emptyApiContract(),
    fixedParameters: "{}",
    credentialMode: "clear",
    credentialValue: "",
  };
}

function draftFromSearchSource(source: SearchSourceView): SearchSourceEditorState {
  const form = source.form;
  let draft: SearchSourceDraft;
  if (form.kind === "website") {
    draft = {
      kind: "website",
      name: form.name,
      instructions: form.instructions,
      url: form.url,
    };
  } else if (form.kind === "mcp") {
    draft = {
      kind: "mcp",
      name: form.name,
      instructions: form.instructions,
      connectionMode: source.connection_present ? "keep" : "replace",
      connectionJson: "",
    };
  } else {
    draft = {
      kind: "api",
      name: form.name,
      instructions: form.instructions,
      template: form.template,
      contract: form.template === "custom" ? form.contract : emptyApiContract(),
      fixedParameters: JSON.stringify(
        form.template === "custom" ? form.contract.fixed_parameters ?? {} : {},
        null,
        2,
      ),
      credentialMode: source.credential_present ? "keep" : "clear",
      credentialValue: "",
    };
  }
  return {
    source,
    draft,
    probeQuery: "deep learning",
    report: source.needs_retest ? null : source.test,
    testing: false,
    error: null,
  };
}

function sourceKindLabel(form: SearchSourceSafeForm): string {
  if (form.kind === "website") return "网页源 website";
  if (form.kind === "mcp") return "搜索型 MCP";
  return form.template === "crossref" ? "API 源 · Crossref" : "API 源 · 自定义 GET";
}

function parseJsonStringMap(raw: string, label: string): Record<string, string> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error(`${label}必须是合法 JSON 对象。`);
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label}必须是 JSON 字符串对象。`);
  }
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(parsed)) {
    if (typeof v !== "string") {
      throw new Error(`${label}的值必须全部为字符串。`);
    }
    out[k] = v;
  }
  return out;
}

function parseMcpConnectionJson(raw: string): ExternalMcpConnection {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("MCP 连接配置不是合法的 JSON，请检查后重试。");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !("transport" in parsed)) {
    throw new Error("请填写包含 transport（stdio 或 streamable_http）的完整 MCP 连接 JSON。");
  }
  const obj = parsed as Record<string, unknown>;
  if (obj.transport === "streamable_http" && typeof obj.url === "string" && obj.url.trim()) {
    const headersRaw = obj.headers ?? {};
    const headers = parseJsonStringMap(JSON.stringify(headersRaw), "请求头");
    return { transport: "streamable_http", url: obj.url.trim(), headers };
  }
  if (obj.transport === "stdio" && typeof obj.command === "string" && obj.command.trim()) {
    const argsRaw = obj.arguments ?? [];
    if (!Array.isArray(argsRaw) || !argsRaw.every((x): x is string => typeof x === "string")) {
      throw new Error("MCP stdio 的 arguments 必须是字符串数组。");
    }
    const envRaw = obj.environment ?? {};
    const environment = parseJsonStringMap(JSON.stringify(envRaw), "环境变量");
    const wd = typeof obj.working_directory === "string" && obj.working_directory.trim()
      ? obj.working_directory.trim()
      : undefined;
    return {
      transport: "stdio",
      command: obj.command.trim(),
      arguments: argsRaw,
      environment,
      ...(wd ? { working_directory: wd } : {}),
    };
  }
  throw new Error("MCP transport 必须是 stdio（含 command）或 streamable_http（含 url）。");
}

function buildSimulatedSearchSourceReport(
  draft: SearchSourceDraft,
  hasSavedCredential: boolean,
): SearchSourceTestReport {
  const now = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  const testRef = `test_${Date.now().toString(36)}`;
  if (draft.kind === "website") {
    return {
      test_ref: testRef,
      configuration_token: "cfg_web_preview",
      tested_at: now,
      result_count: null,
      tools: [],
      capabilities: {
        connection: { status: "verified", reason: "http_response" },
        authentication: { status: "unverified", reason: "not_required_or_unknown" },
        page_read: { status: "verified", reason: "http_response" },
        search: { status: "unverified", reason: "page_read_only" },
        abstract: { status: "unverified", reason: "page_read_only" },
        fulltext: { status: "unverified", reason: "page_read_only" },
      },
    };
  }
  if (draft.kind === "mcp") {
    return {
      test_ref: testRef,
      configuration_token: "cfg_mcp_preview",
      tested_at: now,
      result_count: null,
      tools: [
        { name: "search_papers", description: "按关键词与年份筛选论文元数据" },
        { name: "get_paper_abstract", description: "读取指定 DOI / 条目的完整摘要" },
      ],
      capabilities: {
        connection: { status: "verified", reason: "catalog_discovered" },
        authentication: { status: "unverified", reason: "not_required_or_unknown" },
        search: { status: "unverified", reason: "catalog_only" },
        abstract: { status: "unverified", reason: "catalog_only" },
        fulltext: { status: "unverified", reason: "catalog_only" },
      },
    };
  }
  if (draft.template === "crossref") {
    return {
      test_ref: testRef,
      configuration_token: "cfg_crossref_preview",
      tested_at: now,
      result_count: 5,
      tools: [],
      capabilities: {
        connection: { status: "verified", reason: "http_response" },
        authentication: { status: "verified", reason: "not_required" },
        search: { status: "verified", reason: "parsed_results" },
        abstract: { status: "unverified", reason: "not_probed" },
        fulltext: { status: "unverified", reason: "not_probed" },
      },
    };
  }
  const needsKey = draft.contract.auth.kind !== "none";
  const keyProvided =
    (draft.credentialMode === "replace" && draft.credentialValue.trim().length > 0) ||
    (draft.credentialMode === "keep" && hasSavedCredential);
  const authFailed = needsKey && !keyProvided;
  return {
    test_ref: testRef,
    configuration_token: "cfg_custom_api_preview",
    tested_at: now,
    result_count: authFailed ? null : 8,
    tools: [],
    capabilities: {
      connection: { status: "verified", reason: "http_response" },
      authentication: authFailed
        ? { status: "failed", reason: "credential_missing" }
        : needsKey
          ? {
              status: "limited",
              reason: "credential_request_accepted_without_authentication_proof",
            }
          : { status: "verified", reason: "not_required" },
      search: authFailed
        ? { status: "unverified", reason: "not_probed" }
        : { status: "verified", reason: "parsed_results" },
      abstract:
        !authFailed && draft.contract.fields.abstract?.length
          ? { status: "verified", reason: "mapped_abstract" }
          : { status: "unverified", reason: "not_probed" },
      fulltext: { status: "unverified", reason: "not_probed" },
    },
  };
}

const INITIAL_SHARED_SEARCH_SOURCES: SearchSourceView[] = [
  {
    source_id: "src_europe_pmc",
    version: 2,
    credential_present: false,
    connection_present: false,
    needs_retest: false,
    form: {
      kind: "api",
      template: "custom",
      name: "Europe PMC 医学文献 API",
      instructions: "优先用于生物医学与临床睡眠队列摘要检索。",
      contract: {
        endpoint: "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        method: "GET",
        query_parameter: "query",
        limit_parameter: "pageSize",
        fixed_parameters: { format: "json", resultType: "core" },
        auth: { kind: "none" },
        items_path: ["resultList", "result"],
        fields: {
          title: ["title"],
          url: ["fullTextUrlList", "fullTextUrl", "0", "url"],
          doi: ["doi"],
          abstract: ["abstractText"],
        },
        result_kind: "abstract",
      },
    },
    test: {
      test_ref: "test_epmc_02",
      configuration_token: "tok_epmc",
      tested_at: "11:20:08",
      result_count: 10,
      tools: [],
      capabilities: {
        connection: { status: "verified", reason: "http_response" },
        authentication: { status: "verified", reason: "not_required" },
        search: { status: "verified", reason: "parsed_results" },
        abstract: { status: "verified", reason: "mapped_abstract" },
        fulltext: { status: "unverified", reason: "not_probed" },
      },
    },
  },
  {
    source_id: "src_crossref_works",
    version: 1,
    credential_present: false,
    connection_present: false,
    needs_retest: false,
    form: {
      kind: "api",
      template: "crossref",
      name: "Crossref DOI 标题元数据",
      instructions: "用于补齐期刊发表年份、DOI 与卷期校验。",
    },
    test: {
      test_ref: "test_cr_01",
      configuration_token: "tok_cr",
      tested_at: "10:05:14",
      result_count: 5,
      tools: [],
      capabilities: {
        connection: { status: "verified", reason: "http_response" },
        authentication: { status: "verified", reason: "not_required" },
        search: { status: "verified", reason: "parsed_results" },
        abstract: { status: "unverified", reason: "not_probed" },
        fulltext: { status: "unverified", reason: "not_probed" },
      },
    },
  },
  {
    source_id: "src_physionet_web",
    version: 1,
    credential_present: false,
    connection_present: false,
    needs_retest: false,
    form: {
      kind: "website",
      name: "PhysioNet 公开脑电基准页",
      url: "https://physionet.org/content/",
      instructions: "核对 Sleep-EDF / SHHS 官方数据说明与版本变更日志。",
    },
    test: {
      test_ref: "test_pn_01",
      configuration_token: "tok_pn",
      tested_at: "09:40:12",
      result_count: null,
      tools: [],
      capabilities: {
        connection: { status: "verified", reason: "http_response" },
        authentication: { status: "unverified", reason: "not_required_or_unknown" },
        page_read: { status: "verified", reason: "http_response" },
        search: { status: "unverified", reason: "page_read_only" },
        abstract: { status: "unverified", reason: "page_read_only" },
        fulltext: { status: "unverified", reason: "page_read_only" },
      },
    },
  },
];

/* ── Real-Contract External MCP Helpers & Fixtures ────────────────── */

const MCP_ROOT_KINDS: ReadonlyArray<{ key: string; label: string }> = [
  { key: "idea", label: "Idea" },
  { key: "plan", label: "Plan" },
  { key: "bundle", label: "Bundle" },
  { key: "target", label: "Target" },
  { key: "reasoning", label: "Reasoning" },
];

type ExternalMcpDraft = {
  editingServiceId?: string;
  service_id: string;
  name: string;
  transport: "stdio" | "streamable_http";
  command: string;
  argumentsJson: string;
  environmentJson: string;
  workingDirectory: string;
  url: string;
  headersJson: string;
  allowed_root_kinds: string[];
  research_instructions: string;
};

type ExternalMcpEditorState = {
  draft: ExternalMcpDraft;
  testing: boolean;
  testResult: { ok: boolean; text: string; tools?: string[] } | null;
  error: string | null;
};

const INITIAL_EXTERNAL_MCPS: ExternalMcpService[] = [
  {
    service_id: "zotero_lab",
    name: "Zotero 团队文献库",
    connection: {
      transport: "streamable_http",
      url: "https://mcp.lab.internal/zotero",
      headers: { "X-Lab-Client": "meta-research" },
    },
    allowed_root_kinds: ["idea", "plan", "reasoning"],
    research_instructions: "读取课题组共享文献笔记与标注标签，只读查询不改写条目。",
  },
  {
    service_id: "chart_inspector",
    name: "多模态图表解析 MCP",
    connection: {
      transport: "stdio",
      command: "python",
      arguments: ["-m", "chart_inspector_mcp", "--readonly"],
      environment: { LOG_LEVEL: "info" },
      working_directory: "/opt/lab-tools/chart-mcp",
    },
    allowed_root_kinds: ["target", "reasoning"],
    research_instructions: "用于读取波形图与消融曲线原始坐标并校验标注。",
  },
];

function draftFromExternalMcp(service: ExternalMcpService): ExternalMcpDraft {
  const c = service.connection;
  return {
    editingServiceId: service.service_id,
    service_id: service.service_id,
    name: service.name,
    transport: c.transport,
    command: c.transport === "stdio" ? c.command : "",
    argumentsJson: JSON.stringify(c.transport === "stdio" ? c.arguments : [], null, 2),
    environmentJson: JSON.stringify(c.transport === "stdio" ? c.environment : {}, null, 2),
    workingDirectory: c.transport === "stdio" ? c.working_directory ?? "" : "",
    url: c.transport === "streamable_http" ? c.url : "",
    headersJson: JSON.stringify(c.transport === "streamable_http" ? c.headers : {}, null, 2),
    allowed_root_kinds: [...service.allowed_root_kinds],
    research_instructions: service.research_instructions,
  };
}

function newExternalMcpDraft(existing: readonly ExternalMcpService[]): ExternalMcpDraft {
  let idx = existing.length + 1;
  while (existing.some((s) => s.service_id === `service_${idx}`)) {
    idx += 1;
  }
  return {
    service_id: `service_${idx}`,
    name: "",
    transport: "stdio",
    command: "",
    argumentsJson: "[]",
    environmentJson: "{}",
    workingDirectory: "",
    url: "",
    headersJson: "{}",
    allowed_root_kinds: ["idea", "plan", "bundle", "target", "reasoning"],
    research_instructions: "",
  };
}

function buildConnectionFromMcpDraft(draft: ExternalMcpDraft): ExternalMcpConnection {
  if (draft.transport === "streamable_http") {
    if (!draft.url.trim()) {
      throw new Error("请填写 Streamable HTTP 服务地址 URL。");
    }
    const headers = parseJsonStringMap(draft.headersJson, "请求头");
    return { transport: "streamable_http", url: draft.url.trim(), headers };
  }
  if (!draft.command.trim()) {
    throw new Error("请填写本机进程启动命令（command）。");
  }
  let parsedArgs: unknown;
  try {
    parsedArgs = JSON.parse(draft.argumentsJson);
  } catch {
    throw new Error("启动参数必须是合法的 JSON 字符串数组。");
  }
  if (!Array.isArray(parsedArgs) || !parsedArgs.every((v): v is string => typeof v === "string")) {
    throw new Error("启动参数必须是 JSON 字符串数组，例如 [\"-m\", \"my_mcp\"]。");
  }
  const environment = parseJsonStringMap(draft.environmentJson, "环境变量");
  return {
    transport: "stdio",
    command: draft.command.trim(),
    arguments: parsedArgs,
    environment,
    ...(draft.workingDirectory.trim()
      ? { working_directory: draft.workingDirectory.trim() }
      : {}),
  };
}

/**
 * Full editable System Settings Center opened from Left Main Nav ("系统配置").
 * Strictly maps to real backend editable configurations (`RuntimeConditions`, `SearchSourcesSettings`,
 * `ExternalMcpSettings`, `CodexAccount`, `OutputLanguage`, `CodexFastMode`, `ResearchMotion`, `Telemetry`).
 */
export function SettingsCenterModal({
  open,
  onOpenChange,
  questRef,
  hasActiveQuest,
  stillMotion,
  onToggleStillMotion,
  outputLanguage,
  onChangeOutputLanguage,
  onSavedToast,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  questRef: string;
  hasActiveQuest: boolean;
  stillMotion: boolean;
  onToggleStillMotion: (still: boolean) => void;
  outputLanguage: "zh" | "en";
  onChangeOutputLanguage: (lang: "zh" | "en") => void;
  onSavedToast: (msg: string) => void;
}) {
  const [section, setSection] = React.useState<SettingsSectionId>("runtime");

  // 1. Runtime conditions editable state
  const [researchStyle, setResearchStyle] = React.useState<ResearchStyle>("balanced");
  const [timeBudgetMode, setTimeBudgetMode] = React.useState<"open" | "preset">("preset");
  const [timeBudgetHours, setTimeBudgetHours] = React.useState("4");
  const [stageModels, setStageModels] = React.useState<Record<string, string>>({
    idea: "gpt-5.4",
    plan: "gpt-5.4",
    bundle: "gpt-5.3-codex",
    target: "gpt-5.3-codex",
    reasoning: "gpt-5.4",
  });
  const [selectedGpus, setSelectedGpus] = React.useState<string[]>([
    GPU_CHOICES[0].uuid,
  ]);
  const [runtimeDirty, setRuntimeDirty] = React.useState(false);

  // 2. Literature, DeepFetch Search Sources & External MCP full CRUD/test state
  const [literatureMode, setLiteratureMode] =
    React.useState<LiteratureConfiguration["mode"]>("oa_then_institution");
  const [libraryUrl, setLibraryUrl] = React.useState("https://lib.university.edu.cn/ezproxy");
  const [institutionRequired, setInstitutionRequired] = React.useState(false);
  const [scopeExclusions, setScopeExclusions] = React.useState(
    "排除非同行评审的动物实验与仅含单通道脑电的早期小样本报告",
  );

  // Shared Search Sources + Current Quest allowed selection
  const [sharedSources, setSharedSources] = React.useState<SearchSourceView[]>(
    INITIAL_SHARED_SEARCH_SOURCES,
  );
  const [allowedSourceIds, setAllowedSourceIds] = React.useState<string[]>([
    "src_europe_pmc",
    "src_crossref_works",
  ]);
  const [sourceEditor, setSourceEditor] = React.useState<SearchSourceEditorState | null>(null);

  // System-wide External MCP Services
  const [externalMcps, setExternalMcps] = React.useState<ExternalMcpService[]>(
    INITIAL_EXTERNAL_MCPS,
  );
  const [mcpEditor, setMcpEditor] = React.useState<ExternalMcpEditorState | null>(null);
  const [mcpRowTestStatus, setMcpRowTestStatus] = React.useState<
    Record<string, { testing: boolean; text: string; ok: boolean }>
  >({});

  // 3. Codex account & engine editable state
  const [codexFastMode, setCodexFastMode] = React.useState(true);
  const [quotaRefreshing, setQuotaRefreshing] = React.useState(false);

  // 4. Telemetry opt-in
  const [telemetryEnabled, setTelemetryEnabled] = React.useState(false);
  const [telemetryEndpoint, setTelemetryEndpoint] = React.useState("");

  const advancedJsonPreview = React.useMemo(
    () =>
      JSON.stringify(
        {
          research_style: researchStyle,
          time_budget:
            timeBudgetMode === "open" ? "open" : `${timeBudgetHours || "4"}h`,
          literature: {
            mode: literatureMode,
            scope_exclusions: scopeExclusions,
          },
          devices: selectedGpus,
        },
        null,
        2,
      ),
    [researchStyle, timeBudgetMode, timeBudgetHours, literatureMode, scopeExclusions, selectedGpus],
  );

  const toggleGpu = (uuid: string) => {
    setSelectedGpus((prev) =>
      prev.includes(uuid) ? prev.filter((id) => id !== uuid) : [...prev, uuid],
    );
    setRuntimeDirty(true);
  };

  const handleSaveRuntime = () => {
    setRuntimeDirty(false);
    const styleMeta = RESEARCH_STYLES.find((s) => s.value === researchStyle);
    onSavedToast(
      `已保存运行条件（${styleMeta?.label ?? researchStyle} · ${
        timeBudgetMode === "open" ? "不设软预算上限" : `${timeBudgetHours} 小时软预算`
      } · 已选 ${selectedGpus.length} 块 GPU），将对后续新调用生效。`,
    );
  };

  /* ── DeepFetch Search Source Editor Actions ── */
  const updateSourceDraft = (nextDraft: SearchSourceDraft) => {
    setSourceEditor((prev) =>
      prev ? { ...prev, draft: nextDraft, report: null, error: null } : null,
    );
  };

  const validateSearchSourceDraft = (draft: SearchSourceDraft, isEditing: boolean) => {
    if (!draft.name.trim()) throw new Error("请填写来源名称。");
    if (draft.kind === "website") {
      if (!draft.url.trim() || !/^https?:\/\//i.test(draft.url.trim())) {
        throw new Error("请填写以 http:// 或 https:// 开头的有效网站地址。");
      }
      return;
    }
    if (draft.kind === "mcp") {
      if (draft.connectionMode === "replace" || !isEditing) {
        parseMcpConnectionJson(draft.connectionJson);
      }
      return;
    }
    if (draft.template === "custom") {
      if (!draft.contract.endpoint.trim() || !/^https?:\/\//i.test(draft.contract.endpoint.trim())) {
        throw new Error("请填写有效的自定义 GET 端点 URL。");
      }
      if (!draft.contract.query_parameter.trim()) {
        throw new Error("请填写查询参数名（如 q 或 query）。");
      }
      parseJsonStringMap(draft.fixedParameters, "固定参数");
      if (
        (draft.contract.auth.kind === "header" || draft.contract.auth.kind === "query") &&
        !draft.contract.auth.name.trim()
      ) {
        throw new Error("请填写认证请求头或查询参数的字段名。");
      }
    }
  };

  const handleTestSearchSource = () => {
    if (!sourceEditor || sourceEditor.testing) return;
    try {
      validateSearchSourceDraft(sourceEditor.draft, Boolean(sourceEditor.source));
    } catch (err) {
      setSourceEditor((prev) =>
        prev
          ? { ...prev, error: err instanceof Error ? err.message : "配置无效，请检查。" }
          : null,
      );
      return;
    }
    const snapshotDraft = sourceEditor.draft;
    const savedCred = Boolean(sourceEditor.source?.credential_present);
    setSourceEditor((prev) => (prev ? { ...prev, testing: true, error: null, report: null } : null));
    window.setTimeout(() => {
      const report = buildSimulatedSearchSourceReport(snapshotDraft, savedCred);
      setSourceEditor((prev) =>
        prev ? { ...prev, testing: false, report } : null,
      );
    }, 340);
  };

  const handleSaveSearchSource = (enableInCurrentQuest: boolean) => {
    if (!sourceEditor) return;
    try {
      validateSearchSourceDraft(sourceEditor.draft, Boolean(sourceEditor.source));
    } catch (err) {
      setSourceEditor((prev) =>
        prev
          ? { ...prev, error: err instanceof Error ? err.message : "保存失败，请检查配置。" }
          : null,
      );
      return;
    }

    const d = sourceEditor.draft;
    let safeForm: SearchSourceSafeForm;
    let credPresent = Boolean(sourceEditor.source?.credential_present);
    let connPresent = Boolean(sourceEditor.source?.connection_present);

    if (d.kind === "website") {
      safeForm = {
        kind: "website",
        name: d.name.trim(),
        instructions: d.instructions.trim(),
        url: d.url.trim(),
      };
    } else if (d.kind === "mcp") {
      const parsedConn =
        d.connectionMode === "replace" ? parseMcpConnectionJson(d.connectionJson) : null;
      connPresent = true;
      safeForm = {
        kind: "mcp",
        name: d.name.trim(),
        instructions: d.instructions.trim(),
        connection_transport:
          parsedConn?.transport ??
          (sourceEditor.source?.form.kind === "mcp"
            ? sourceEditor.source.form.connection_transport
            : "streamable_http"),
      };
    } else if (d.template === "crossref") {
      credPresent = false;
      safeForm = {
        kind: "api",
        template: "crossref",
        name: d.name.trim(),
        instructions: d.instructions.trim(),
      };
    } else {
      const fixedMap = parseJsonStringMap(d.fixedParameters, "固定参数");
      if (d.credentialMode === "replace") credPresent = Boolean(d.credentialValue.trim());
      if (d.credentialMode === "clear") credPresent = false;
      safeForm = {
        kind: "api",
        template: "custom",
        name: d.name.trim(),
        instructions: d.instructions.trim(),
        contract: {
          ...d.contract,
          endpoint: d.contract.endpoint.trim(),
          fixed_parameters: fixedMap,
        },
      };
    }

    const existing = sourceEditor.source;
    const savedId = existing?.source_id ?? `src_${Date.now().toString(36)}`;
    const savedView: SearchSourceView = {
      source_id: savedId,
      version: (existing?.version ?? 0) + 1,
      form: safeForm,
      credential_present: credPresent,
      connection_present: connPresent,
      test: sourceEditor.report,
      needs_retest: !sourceEditor.report,
    };

    setSharedSources((prev) => [
      ...prev.filter((item) => item.source_id !== savedId),
      savedView,
    ]);
    if (enableInCurrentQuest && hasActiveQuest) {
      setAllowedSourceIds((prev) => (prev.includes(savedId) ? prev : [...prev, savedId]));
    }
    setSourceEditor(null);
    onSavedToast(
      `共享搜索源「${savedView.form.name}」已保存（v${savedView.version}）${
        enableInCurrentQuest && hasActiveQuest ? "并已启用到当前研究" : ""
      }。`,
    );
  };

  /* ── External MCP Editor Actions ── */
  const updateMcpDraft = (patch: Partial<ExternalMcpDraft>) => {
    setMcpEditor((prev) =>
      prev
        ? {
            ...prev,
            draft: { ...prev.draft, ...patch },
            testResult: null,
            error: null,
          }
        : null,
    );
  };

  const handleTestMcpInEditor = () => {
    if (!mcpEditor || mcpEditor.testing) return;
    try {
      buildConnectionFromMcpDraft(mcpEditor.draft);
    } catch (err) {
      setMcpEditor((prev) =>
        prev
          ? { ...prev, error: err instanceof Error ? err.message : "连接配置无效。" }
          : null,
      );
      return;
    }
    const label = mcpEditor.draft.name.trim() || mcpEditor.draft.service_id || "external-mcp";
    const transport = mcpEditor.draft.transport;
    setMcpEditor((prev) => (prev ? { ...prev, testing: true, error: null, testResult: null } : null));
    window.setTimeout(() => {
      const sampleTools =
        transport === "stdio"
          ? ["inspect_artifact", "query_local_index", "read_metadata"]
          : ["search_catalog", "fetch_record", "list_collections"];
      setMcpEditor((prev) =>
        prev
          ? {
              ...prev,
              testing: false,
              testResult: {
                ok: true,
                text: `连接成功：${label}，发现 ${sampleTools.length} 个工具；仅读取工具目录，未执行业务操作。`,
                tools: sampleTools,
              },
            }
          : null,
      );
    }, 340);
  };

  const handleSaveExternalMcp = () => {
    if (!mcpEditor) return;
    const d = mcpEditor.draft;
    const trimmedId = d.service_id.trim();
    if (!/^[a-z][a-z0-9_-]{0,31}$/.test(trimmedId)) {
      setMcpEditor((prev) =>
        prev
          ? {
              ...prev,
              error: "服务标识必须以小写字母开头，仅含小写字母、数字、下划线或连字符（最长 32 位）。",
            }
          : null,
      );
      return;
    }
    if (!d.name.trim()) {
      setMcpEditor((prev) => (prev ? { ...prev, error: "请填写服务名称。" } : null));
      return;
    }
    const duplicate = externalMcps.some(
      (s) => s.service_id === trimmedId && s.service_id !== d.editingServiceId,
    );
    if (duplicate) {
      setMcpEditor((prev) =>
        prev ? { ...prev, error: `服务标识「${trimmedId}」已存在，请更换标识。` } : null,
      );
      return;
    }
    let conn: ExternalMcpConnection;
    try {
      conn = buildConnectionFromMcpDraft(d);
    } catch (err) {
      setMcpEditor((prev) =>
        prev ? { ...prev, error: err instanceof Error ? err.message : "连接配置无效。" } : null,
      );
      return;
    }

    const nextService: ExternalMcpService = {
      service_id: trimmedId,
      name: d.name.trim(),
      connection: conn,
      allowed_root_kinds: d.allowed_root_kinds,
      research_instructions: d.research_instructions.trim(),
    };

    setExternalMcps((prev) => {
      if (d.editingServiceId) {
        return prev.map((item) =>
          item.service_id === d.editingServiceId ? nextService : item,
        );
      }
      return [...prev, nextService];
    });
    setMcpEditor(null);
    onSavedToast(`外部 MCP 服务「${nextService.name}」已保存，将用于后续新操作。`);
  };

  const handleDeleteExternalMcp = (serviceId: string, name: string) => {
    setExternalMcps((prev) => prev.filter((item) => item.service_id !== serviceId));
    if (mcpEditor?.draft.editingServiceId === serviceId) {
      setMcpEditor(null);
    }
    onSavedToast(`已删除外部 MCP 服务「${name}」。`);
  };

  const handleQuickTestMcpRow = (service: ExternalMcpService) => {
    setMcpRowTestStatus((prev) => ({
      ...prev,
      [service.service_id]: { testing: true, text: "正在测试连接…", ok: true },
    }));
    window.setTimeout(() => {
      setMcpRowTestStatus((prev) => ({
        ...prev,
        [service.service_id]: {
          testing: false,
          ok: true,
          text: `连接成功：${service.name}，发现 3 个工具；未执行业务操作。`,
        },
      }));
    }, 320);
  };

  const splitDotPath = (val: string) =>
    val
      .split(".")
      .map((part) => part.trim())
      .filter(Boolean);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="settings-center-modal"
        className="max-w-[min(980px,calc(100vw-2rem))] p-0 overflow-hidden"
      >
        {/* Top Header */}
        <DialogHeader className="mr-lumen-dialog-header border-b border-mr-border px-5 py-4">
          <div className="flex items-center gap-2 text-[12px] font-semibold text-mr-accent-fg-soft">
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            <span>系统配置中心</span>
            {hasActiveQuest ? (
              <span className="rounded-full bg-white/85 border border-mr-border px-2 py-0.5 font-mono text-[12px] font-normal text-mr-ink-muted">
                当前项目 · {questRef}
              </span>
            ) : null}
          </div>
          <DialogTitle>系统配置</DialogTitle>
          <DialogDescription>
            所有配置保存后仅作用于后续新发起的调用，不会打断正在运行的任务或改动已保存的研究成果。
          </DialogDescription>
        </DialogHeader>

        {/* Two-Column Body: Left Category Nav + Right Spacious Editable Form */}
        <div className="grid grid-cols-1 md:grid-cols-[224px_minmax(0,1fr)] h-[min(710px,calc(100vh-112px))] min-h-[440px] overflow-hidden">
          {/* Left Category Menu */}
          <nav
            aria-label="系统配置分类"
            className="border-b md:border-b-0 md:border-r border-mr-divider bg-mr-surface-subtle/60 p-2.5 flex md:flex-col gap-1 overflow-x-auto md:overflow-y-auto"
          >
            {SECTIONS.map((item) => {
              const Icon = item.icon;
              const active = section === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  data-testid={`settings-tab-${item.id}`}
                  onClick={() => setSection(item.id)}
                  className={cn(
                    "flex items-start gap-2.5 rounded-[12px] px-3 py-2.5 text-left transition-colors cursor-pointer shrink-0 md:w-full",
                    active
                      ? "bg-white text-mr-accent-fg-soft shadow-[0_2px_8px_rgba(64,61,137,0.08)] ring-1 ring-mr-accent-border/70"
                      : "text-mr-ink-secondary hover:bg-white/70 hover:text-mr-ink",
                  )}
                >
                  <Icon
                    className={cn(
                      "mt-0.5 h-4 w-4 shrink-0",
                      active ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                    )}
                    aria-hidden="true"
                  />
                  <div className="min-w-0">
                    <div className="text-[13px] font-semibold leading-[1.3]">
                      {item.label}
                    </div>
                    <div className="hidden md:block mt-0.5 text-[12px] text-mr-ink-muted leading-[1.35]">
                      {item.desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </nav>

          {/* Right Editable Content Pane */}
          <div className="flex flex-col min-h-0 overflow-hidden bg-white">
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-5">
              {/* TAB 1: Runtime Conditions */}
              {section === "runtime" ? (
                <>
                  {!hasActiveQuest ? (
                    <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle p-3.5 text-[13px] text-mr-ink-secondary">
                      尚无进行中的研究项目。创建项目后可在此调整当前项目的风格、软预算、阶段模型与本机 GPU；全局搜索源与外部 MCP 可在左侧「文献与外部能力」直接新增与配置。
                    </div>
                  ) : null}

                  {/* Research Style */}
                  <section className="space-y-2.5">
                    <div>
                      <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                        研究风格（持续倾向）
                      </h3>
                      <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                        决定研究在聚焦收敛与横向探索之间的倾向，仍须遵循你明确设定的硬边界。
                      </p>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      {RESEARCH_STYLES.map((style) => {
                        const selected = researchStyle === style.value;
                        return (
                          <button
                            key={style.value}
                            type="button"
                            onClick={() => {
                              setResearchStyle(style.value);
                              setRuntimeDirty(true);
                            }}
                            className={cn(
                              "rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                              selected
                                ? "border-mr-accent bg-mr-accent-soft/45"
                                : "border-mr-divider bg-mr-surface-subtle/50 hover:border-mr-border",
                            )}
                          >
                            <div className="flex items-center justify-between gap-1">
                              <span
                                className={cn(
                                  "text-[13px] font-semibold",
                                  selected ? "text-mr-accent-fg-soft" : "text-mr-ink",
                                )}
                              >
                                {style.label}
                              </span>
                              {selected ? (
                                <CheckCircle2
                                  className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                                  aria-hidden="true"
                                />
                              ) : null}
                            </div>
                            <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-secondary">
                              {style.description}
                            </p>
                          </button>
                        );
                      })}
                    </div>
                  </section>

                  {/* Soft Time Budget (Appetite) */}
                  <section className="space-y-2.5 border-t border-mr-divider pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                          建议总时长（Appetite 软参考）
                        </h3>
                        <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                          供计划阶段安排投入尺度；超时绝不机械强杀，高价值线索可随时加时。
                        </p>
                      </div>
                      <Badge tone="neutral" className="font-mono mr-tabular">
                        已累计推进 1 小时 09 分
                      </Badge>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setTimeBudgetMode("open");
                          setRuntimeDirty(true);
                        }}
                        className={cn(
                          "rounded-[9px] border px-3 py-1.5 text-[12px] font-medium cursor-pointer",
                          timeBudgetMode === "open"
                            ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                            : "border-mr-border bg-white text-mr-ink-secondary",
                        )}
                      >
                        不设建议上限
                      </button>
                      {["2", "4", "8", "24"].map((h) => (
                        <button
                          key={h}
                          type="button"
                          onClick={() => {
                            setTimeBudgetMode("preset");
                            setTimeBudgetHours(h);
                            setRuntimeDirty(true);
                          }}
                          className={cn(
                            "rounded-[9px] border px-3 py-1.5 font-mono text-[12px] font-medium cursor-pointer mr-tabular",
                            timeBudgetMode === "preset" && timeBudgetHours === h
                              ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                              : "border-mr-border bg-white text-mr-ink-secondary",
                          )}
                        >
                          {h} 小时
                        </button>
                      ))}
                      <label className="inline-flex items-center gap-1.5 text-[12px] text-mr-ink-secondary">
                        <span>自定义</span>
                        <Input
                          type="number"
                          min="0.5"
                          step="0.5"
                          value={timeBudgetMode === "preset" ? timeBudgetHours : ""}
                          onFocus={() => setTimeBudgetMode("preset")}
                          onChange={(e) => {
                            setTimeBudgetMode("preset");
                            setTimeBudgetHours(e.target.value);
                            setRuntimeDirty(true);
                          }}
                          className="h-8 w-20 font-mono text-[12px]"
                          aria-label="自定义建议小时数"
                        />
                        <span>小时</span>
                      </label>
                    </div>
                  </section>

                  {/* Per-Stage Models */}
                  <section className="space-y-2.5 border-t border-mr-divider pt-4">
                    <div>
                      <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                        研究阶段模型分配
                      </h3>
                      <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                        推理强度固定为 Ultra（max）。保存后从各阶段下一次新调用开始切换，在跑调用沿用原模型。
                      </p>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {STAGE_LABELS.map((item) => (
                        <label
                          key={item.key}
                          className="flex items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px]"
                        >
                          <span className="font-medium text-mr-ink shrink-0">
                            {item.label}
                          </span>
                          <select
                            aria-label={`${item.label} 模型`}
                            value={stageModels[item.key]}
                            onChange={(e) => {
                              setStageModels((prev) => ({
                                ...prev,
                                [item.key]: e.target.value,
                              }));
                              setRuntimeDirty(true);
                            }}
                            className="h-7 rounded-[7px] border border-mr-border bg-white px-2 font-mono text-[12px] text-mr-ink"
                          >
                            {STAGE_MODEL_OPTIONS.map((m) => (
                              <option key={m} value={m}>
                                {m}
                              </option>
                            ))}
                          </select>
                        </label>
                      ))}
                    </div>
                  </section>

                  {/* Local GPUs */}
                  <section className="space-y-2.5 border-t border-mr-divider pt-4">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                          本机计算卡（可用 GPU 选择）
                        </h3>
                        <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                          勾选允许当前项目调度的 GPU，未选则按纯 CPU 条件安排后续工作。
                        </p>
                      </div>
                      <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
                        已选 {selectedGpus.length} / {GPU_CHOICES.length}
                      </span>
                    </div>
                    <div className="space-y-2">
                      {GPU_CHOICES.map((gpu, idx) => {
                        const checked = selectedGpus.includes(gpu.uuid);
                        return (
                          <label
                            key={gpu.uuid}
                            className={cn(
                              "flex items-center justify-between gap-3 rounded-[11px] border px-3 py-2.5 cursor-pointer transition-colors",
                              checked
                                ? "border-mr-accent-border bg-mr-accent-soft/35"
                                : "border-mr-divider bg-mr-surface-subtle/50",
                            )}
                          >
                            <div className="flex items-center gap-2.5 min-w-0">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleGpu(gpu.uuid)}
                                className="h-4 w-4 accent-[#5349D6] cursor-pointer"
                              />
                              <Cpu
                                className="h-4 w-4 text-mr-running-fg shrink-0"
                                aria-hidden="true"
                              />
                              <div className="min-w-0">
                                <div className="text-[13px] font-semibold text-mr-ink truncate">
                                  GPU {idx} · {gpu.name}
                                </div>
                                <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                                  {gpu.memoryGib} · {gpu.uuid}
                                </div>
                              </div>
                            </div>
                          </label>
                        );
                      })}
                    </div>
                  </section>

                  {/* Advanced JSON Fold */}
                  <details className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/50 px-3.5 py-2.5 text-[12px]">
                    <summary className="cursor-pointer font-semibold text-mr-ink-secondary hover:text-mr-ink select-none">
                      高级：运行条件 JSON 原文预览
                    </summary>
                    <pre className="mt-2 mb-0 overflow-x-auto rounded-[8px] border border-mr-divider bg-white p-2.5 font-mono text-[12px] leading-[1.5] text-mr-ink">
                      {advancedJsonPreview}
                    </pre>
                  </details>
                </>
              ) : null}

              {/* TAB 2: Literature, DeepFetch Search Sources & External MCP (Full Add / Edit / Test Closure) */}
              {section === "literature" ? (
                <>
                  {/* 2A. Literature Fulltext Acquisition Strategy */}
                  <section className="space-y-3">
                    <div>
                      <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                        图书馆与全文获取策略（DeepFetch）
                      </h3>
                      <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                        与下方检索来源分开配置。无机构库时沿允许范围内的公开网页、PDF 与开放获取路线下载；未获全文会如实记录仅摘要状态。
                      </p>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <label className="space-y-1 text-[12px]">
                        <span className="font-medium text-mr-ink-secondary">
                          文献全文获取范围
                        </span>
                        <select
                          aria-label="文献全文获取范围"
                          value={literatureMode}
                          onChange={(e) => {
                            setLiteratureMode(
                              e.target.value as LiteratureConfiguration["mode"],
                            );
                            setRuntimeDirty(true);
                          }}
                          className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                        >
                          <option value="oa_then_institution">
                            公开全文与可选图书馆下载
                          </option>
                          <option value="oa_only">仅获取开放全文（OA Only）</option>
                          <option value="provided_only">只使用我提供的材料</option>
                        </select>
                      </label>

                      <label className="space-y-1 text-[12px]">
                        <span className="font-medium text-mr-ink-secondary">
                          图书馆 / 数据库入口链接
                        </span>
                        <Input
                          type="url"
                          value={libraryUrl}
                          disabled={literatureMode !== "oa_then_institution"}
                          onChange={(e) => {
                            setLibraryUrl(e.target.value);
                            setRuntimeDirty(true);
                          }}
                          className="h-9 text-[12px] font-mono"
                        />
                      </label>
                    </div>

                    <div className="flex items-center justify-between gap-3 rounded-[10px] bg-mr-surface-subtle px-3 py-2 text-[12px]">
                      <span className="text-mr-ink-secondary">
                        必须使用机构访问（仅在启用图书馆下载时生效）
                      </span>
                      <Switch
                        checked={institutionRequired}
                        disabled={literatureMode !== "oa_then_institution"}
                        onCheckedChange={(v) => {
                          setInstitutionRequired(v);
                          setRuntimeDirty(true);
                        }}
                        aria-label="必须使用机构访问"
                      />
                    </div>

                    <label className="block space-y-1 text-[12px]">
                      <span className="font-medium text-mr-ink-secondary">
                        文献排除范围
                      </span>
                      <Textarea
                        rows={2}
                        value={scopeExclusions}
                        onChange={(e) => {
                          setScopeExclusions(e.target.value);
                          setRuntimeDirty(true);
                        }}
                        placeholder="例如：排除的主题、来源或年代；没有可留空"
                      />
                    </label>
                  </section>

                  {/* 2B. DeepFetch Search Sources — Full Add / Edit / Test / Enable */}
                  <section
                    aria-label="DeepFetch 搜索源"
                    data-testid="settings-search-sources-section"
                    className="space-y-3 border-t border-mr-divider pt-5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                            DeepFetch 搜索源管理
                          </h3>
                          <Badge tone="neutral">
                            当前启用 {allowedSourceIds.length} 项补充来源
                          </Badge>
                        </div>
                        <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                          共享来源保存后可供各个研究项目按需勾选；测试只检查配置能力，不会自动保存或启用来源。
                        </p>
                      </div>

                      <Button
                        variant="primary"
                        size="sm"
                        data-testid="add-search-source-btn"
                        onClick={() =>
                          setSourceEditor({
                            draft: newSearchSourceDraft("api"),
                            probeQuery: "deep learning",
                            report: null,
                            testing: false,
                            error: null,
                          })
                        }
                      >
                        <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>新增搜索源</span>
                      </Button>
                    </div>

                    {/* Always-on default sources strip */}
                    <div className="flex flex-wrap items-center gap-2 rounded-[11px] border border-mr-divider bg-mr-surface-subtle/75 px-3 py-2 text-[12px]">
                      {literatureMode === "provided_only" ? (
                        <span className="text-mr-ink-secondary">
                          当前文献策略为「只使用我提供的材料」，外部默认搜索源暂不触发。
                        </span>
                      ) : (
                        <>
                          <span className="font-medium text-mr-ink-secondary">
                            默认始终启用：
                          </span>
                          {["OpenReview", "OpenAlex", "Web"].map((name) => (
                            <span
                              key={name}
                              className="inline-flex items-center gap-1 rounded-full border border-mr-committed-border bg-mr-committed-bg px-2.5 py-0.5 font-medium text-mr-committed-fg"
                            >
                              <Check className="h-3 w-3" aria-hidden="true" />
                              <span>{name}</span>
                            </span>
                          ))}
                        </>
                      )}
                    </div>

                    {/* Existing Shared Search Sources List */}
                    <div className="divide-y divide-mr-divider rounded-[12px] border border-mr-divider overflow-hidden bg-white">
                      {sharedSources.map((src) => {
                        const enabled = allowedSourceIds.includes(src.source_id);
                        const isEditingThis = sourceEditor?.source?.source_id === src.source_id;
                        const testBadge = src.needs_retest
                          ? { label: "需重测", tone: "caution" as const }
                          : src.test
                            ? { label: "已测试", tone: "committed" as const }
                            : { label: "尚未测试", tone: "neutral" as const };
                        return (
                          <div
                            key={src.source_id}
                            className={cn(
                              "flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-[13px] transition-colors",
                              isEditingThis && "bg-mr-accent-soft/35",
                            )}
                          >
                            <div className="flex items-start gap-2.5 min-w-0 flex-1">
                              <input
                                type="checkbox"
                                checked={enabled}
                                disabled={!hasActiveQuest}
                                aria-label={`在当前研究启用 ${src.form.name}`}
                                onChange={(e) => {
                                  const checked = e.currentTarget.checked;
                                  setAllowedSourceIds((prev) =>
                                    checked
                                      ? [...prev, src.source_id]
                                      : prev.filter((id) => id !== src.source_id),
                                  );
                                  onSavedToast(
                                    `已${checked ? "勾选启用" : "取消启用"}当前研究补充搜索源「${src.form.name}」。`,
                                  );
                                }}
                                className="mt-1 h-4 w-4 accent-[#5349D6] cursor-pointer shrink-0"
                              />
                              <div className="min-w-0 space-y-0.5">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="font-semibold text-mr-ink">
                                    {src.form.name}
                                  </span>
                                  <Badge tone="neutral">{sourceKindLabel(src.form)}</Badge>
                                  <Badge tone={testBadge.tone}>{testBadge.label}</Badge>
                                  <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
                                    v{src.version}
                                  </span>
                                </div>
                                <div className="text-[12px] text-mr-ink-muted truncate">
                                  {src.form.kind === "website"
                                    ? src.form.url
                                    : src.form.kind === "api" && src.form.template === "custom"
                                      ? src.form.contract.endpoint
                                      : src.form.kind === "api"
                                        ? "Crossref works (query.title + rows)"
                                        : `MCP 传输：${src.form.connection_transport ?? "已私密保存"}`}
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-1.5 shrink-0">
                              <Button
                                variant="outline"
                                size="sm"
                                data-testid={`edit-search-source-${src.source_id}`}
                                onClick={() => setSourceEditor(draftFromSearchSource(src))}
                              >
                                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>编辑 / 测试</span>
                              </Button>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* Inline Add / Edit Search Source Form Panel */}
                    {sourceEditor ? (
                      <div
                        data-testid="search-source-editor"
                        className="rounded-[14px] border border-mr-accent-border bg-mr-surface-subtle/70 p-3.5 space-y-3"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider pb-2.5">
                          <div className="space-y-0.5">
                            <div className="flex items-center gap-2 text-[14px] font-semibold text-mr-ink">
                              <span>
                                {sourceEditor.source
                                  ? `编辑共享搜索源（v${sourceEditor.source.version}）`
                                  : "新增共享搜索源"}
                              </span>
                              {sourceEditor.source ? (
                                <span className="text-[12px] font-normal text-mr-ink-muted">
                                  凭据{sourceEditor.source.credential_present ? "已配置" : "未配置"} ·
                                  MCP 连接{sourceEditor.source.connection_present ? "已配置" : "未配置"}
                                </span>
                              ) : null}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => setSourceEditor(null)}
                            aria-label="关闭搜索源编辑表单"
                            className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer"
                          >
                            <X className="h-4 w-4" aria-hidden="true" />
                          </button>
                        </div>

                        {/* 3-Kind Selector */}
                        <div className="space-y-1.5">
                          <div className="text-[12px] font-semibold text-mr-ink-secondary">
                            来源类型{sourceEditor.source ? "（已有源不可切换类型）" : ""}
                          </div>
                          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                            {(
                              [
                                {
                                  kind: "website",
                                  label: "网页源（website）",
                                  desc: "指定学术网站或基准主页，验证有界网页读取",
                                  icon: Globe,
                                },
                                {
                                  kind: "api",
                                  label: "API 源（api）",
                                  desc: "Crossref 预设模板或自定义 GET JSON 端点",
                                  icon: Webhook,
                                },
                                {
                                  kind: "mcp",
                                  label: "搜索型 MCP（mcp）",
                                  desc: "接入支持文献查询的 MCP 工具目录（私密保存）",
                                  icon: Server,
                                },
                              ] as const
                            ).map((opt) => {
                              const Icon = opt.icon;
                              const active = sourceEditor.draft.kind === opt.kind;
                              return (
                                <button
                                  key={opt.kind}
                                  type="button"
                                  data-testid={`search-source-kind-${opt.kind}`}
                                  disabled={Boolean(sourceEditor.source)}
                                  onClick={() => updateSourceDraft(newSearchSourceDraft(opt.kind))}
                                  className={cn(
                                    "rounded-[11px] border p-2.5 text-left transition-colors space-y-1",
                                    sourceEditor.source
                                      ? "opacity-65 cursor-not-allowed"
                                      : "cursor-pointer",
                                    active
                                      ? "border-mr-accent bg-white shadow-xs"
                                      : "border-mr-divider bg-white/60 hover:bg-white",
                                  )}
                                >
                                  <div className="flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink">
                                    <Icon
                                      className={cn(
                                        "h-3.5 w-3.5 shrink-0",
                                        active ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                                      )}
                                      aria-hidden="true"
                                    />
                                    <span>{opt.label}</span>
                                  </div>
                                  <p className="m-0 text-[12px] leading-[1.4] text-mr-ink-muted">
                                    {opt.desc}
                                  </p>
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        {/* Common Name + Type-specific Fields */}
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12px]">
                          <label className="space-y-1">
                            <span className="font-medium text-mr-ink-secondary">
                              来源名称 *
                            </span>
                            <Input
                              aria-label="来源名称"
                              value={sourceEditor.draft.name}
                              onChange={(e) =>
                                updateSourceDraft({
                                  ...sourceEditor.draft,
                                  name: e.target.value,
                                })
                              }
                              placeholder="例如：Semantic Scholar 自定义 API"
                              className="h-9 bg-white text-[13px]"
                            />
                          </label>

                          <label className="space-y-1">
                            <span className="font-medium text-mr-ink-secondary">
                              测试查询词（probe_query）
                            </span>
                            <Input
                              aria-label="测试查询词"
                              value={sourceEditor.probeQuery}
                              onChange={(e) =>
                                setSourceEditor((prev) =>
                                  prev
                                    ? { ...prev, probeQuery: e.target.value, report: null }
                                    : null,
                                )
                              }
                              placeholder="deep learning"
                              className="h-9 bg-white text-[13px]"
                            />
                          </label>

                          {/* Website URL */}
                          {sourceEditor.draft.kind === "website" ? (
                            <label className="sm:col-span-2 space-y-1">
                              <span className="font-medium text-mr-ink-secondary">
                                网站地址 URL *
                              </span>
                              <Input
                                aria-label="网站地址"
                                type="url"
                                value={sourceEditor.draft.url}
                                onChange={(e) => {
                                  if (sourceEditor.draft.kind !== "website") return;
                                  updateSourceDraft({
                                    ...sourceEditor.draft,
                                    url: e.target.value,
                                  });
                                }}
                                placeholder="https://paperswithcode.com/"
                                className="h-9 bg-white font-mono text-[12px]"
                              />
                            </label>
                          ) : null}

                          {/* API Template & Custom GET Contract */}
                          {sourceEditor.draft.kind === "api" ? (
                            <>
                              <label className="sm:col-span-2 space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  API 模板
                                </span>
                                <select
                                  aria-label="API 模板"
                                  value={sourceEditor.draft.template}
                                  onChange={(e) => {
                                    const nextTpl =
                                      e.target.value === "custom" ? "custom" : "crossref";
                                    if (sourceEditor.draft.kind !== "api") return;
                                    updateSourceDraft({
                                      ...sourceEditor.draft,
                                      template: nextTpl,
                                    });
                                  }}
                                  className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                                >
                                  <option value="crossref">
                                    Crossref 论文标题搜索（预设模板 · 无需 API Key）
                                  </option>
                                  <option value="custom">自定义 GET JSON 端点与字段映射</option>
                                </select>
                              </label>

                              {sourceEditor.draft.template === "crossref" ? (
                                <p className="sm:col-span-2 m-0 rounded-[9px] bg-white px-3 py-2 text-[12px] text-mr-ink-secondary border border-mr-divider">
                                  使用 Crossref works 的 <code className="font-mono">query.title</code> 与{" "}
                                  <code className="font-mono">rows</code>，自动解析{" "}
                                  <code className="font-mono">message.items</code>，无需配置 API Key。
                                </p>
                              ) : (
                                <>
                                  <label className="sm:col-span-2 space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      GET 端点 URL *
                                    </span>
                                    <Input
                                      aria-label="GET 端点"
                                      type="url"
                                      value={sourceEditor.draft.contract.endpoint}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          contract: {
                                            ...sourceEditor.draft.contract,
                                            endpoint: e.target.value,
                                          },
                                        });
                                      }}
                                      placeholder="https://api.semanticscholar.org/graph/v1/paper/search"
                                      className="h-9 bg-white font-mono text-[12px]"
                                    />
                                  </label>

                                  <label className="space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      查询参数名 *
                                    </span>
                                    <Input
                                      aria-label="查询参数名"
                                      value={sourceEditor.draft.contract.query_parameter}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          contract: {
                                            ...sourceEditor.draft.contract,
                                            query_parameter: e.target.value,
                                          },
                                        });
                                      }}
                                      className="h-9 bg-white font-mono text-[12px]"
                                    />
                                  </label>

                                  <label className="space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      数量参数名（可选）
                                    </span>
                                    <Input
                                      aria-label="数量参数名"
                                      value={sourceEditor.draft.contract.limit_parameter ?? ""}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          contract: {
                                            ...sourceEditor.draft.contract,
                                            limit_parameter: e.target.value || undefined,
                                          },
                                        });
                                      }}
                                      className="h-9 bg-white font-mono text-[12px]"
                                    />
                                  </label>

                                  <label className="space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      认证方式
                                    </span>
                                    <select
                                      aria-label="认证方式"
                                      value={sourceEditor.draft.contract.auth.kind}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        const k = e.target.value;
                                        const nextAuth: SearchSourceApiContract["auth"] =
                                          k === "bearer"
                                            ? { kind: "bearer" }
                                            : k === "header"
                                              ? { kind: "header", name: "x-api-key" }
                                              : k === "query"
                                                ? { kind: "query", name: "api_key" }
                                                : { kind: "none" };
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          contract: {
                                            ...sourceEditor.draft.contract,
                                            auth: nextAuth,
                                          },
                                        });
                                      }}
                                      className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                                    >
                                      <option value="none">无认证</option>
                                      <option value="bearer">Bearer Key</option>
                                      <option value="header">指定请求头（Header）</option>
                                      <option value="query">指定查询参数（Query）</option>
                                    </select>
                                  </label>

                                  {sourceEditor.draft.contract.auth.kind === "header" ||
                                  sourceEditor.draft.contract.auth.kind === "query" ? (
                                    <label className="space-y-1">
                                      <span className="font-medium text-mr-ink-secondary">
                                        认证字段名 *
                                      </span>
                                      <Input
                                        aria-label="认证字段名"
                                        value={sourceEditor.draft.contract.auth.name}
                                        onChange={(e) => {
                                          if (sourceEditor.draft.kind !== "api") return;
                                          const k = sourceEditor.draft.contract.auth.kind;
                                          if (k !== "header" && k !== "query") return;
                                          updateSourceDraft({
                                            ...sourceEditor.draft,
                                            contract: {
                                              ...sourceEditor.draft.contract,
                                              auth: { kind: k, name: e.target.value },
                                            },
                                          });
                                        }}
                                        className="h-9 bg-white font-mono text-[12px]"
                                      />
                                    </label>
                                  ) : (
                                    <label className="space-y-1">
                                      <span className="font-medium text-mr-ink-secondary">
                                        结果性质
                                      </span>
                                      <select
                                        aria-label="结果性质"
                                        value={sourceEditor.draft.contract.result_kind}
                                        onChange={(e) => {
                                          if (sourceEditor.draft.kind !== "api") return;
                                          const rk = e.target.value;
                                          if (
                                            rk === "paper_metadata" ||
                                            rk === "abstract" ||
                                            rk === "web_lead"
                                          ) {
                                            updateSourceDraft({
                                              ...sourceEditor.draft,
                                              contract: {
                                                ...sourceEditor.draft.contract,
                                                result_kind: rk,
                                              },
                                            });
                                          }
                                        }}
                                        className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                                      >
                                        <option value="paper_metadata">论文元数据</option>
                                        <option value="abstract">摘要</option>
                                        <option value="web_lead">网页线索</option>
                                      </select>
                                    </label>
                                  )}

                                  <label className="space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      API Key 操作（保存后不回显）
                                    </span>
                                    <select
                                      aria-label="API Key 操作"
                                      value={sourceEditor.draft.credentialMode}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        const m = e.target.value;
                                        if (m === "keep" || m === "replace" || m === "clear") {
                                          updateSourceDraft({
                                            ...sourceEditor.draft,
                                            credentialMode: m,
                                            credentialValue: "",
                                          });
                                        }
                                      }}
                                      className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                                    >
                                      {sourceEditor.source ? (
                                        <option value="keep">保留当前 Key</option>
                                      ) : null}
                                      <option value="replace">填写 / 替换 Key</option>
                                      <option value="clear">不使用 / 清除 Key</option>
                                    </select>
                                  </label>

                                  {sourceEditor.draft.credentialMode === "replace" ? (
                                    <label className="space-y-1">
                                      <span className="font-medium text-mr-ink-secondary">
                                        新 API Key（私密）
                                      </span>
                                      <Input
                                        aria-label="新 API Key"
                                        type="password"
                                        autoComplete="new-password"
                                        value={sourceEditor.draft.credentialValue}
                                        onChange={(e) => {
                                          if (sourceEditor.draft.kind !== "api") return;
                                          updateSourceDraft({
                                            ...sourceEditor.draft,
                                            credentialValue: e.target.value,
                                          });
                                        }}
                                        placeholder="输入后加密保存在宿主机"
                                        className="h-9 bg-white font-mono text-[12px]"
                                      />
                                    </label>
                                  ) : null}

                                  <label className="space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      结果数组路径（点分隔）
                                    </span>
                                    <Input
                                      aria-label="结果数组路径"
                                      value={sourceEditor.draft.contract.items_path.join(".")}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          contract: {
                                            ...sourceEditor.draft.contract,
                                            items_path: splitDotPath(e.target.value),
                                          },
                                        });
                                      }}
                                      placeholder="data 或 resultList.result"
                                      className="h-9 bg-white font-mono text-[12px]"
                                    />
                                  </label>

                                  <label className="sm:col-span-2 space-y-1">
                                    <span className="font-medium text-mr-ink-secondary">
                                      固定参数（JSON 字符串对象）
                                    </span>
                                    <Textarea
                                      aria-label="固定参数"
                                      rows={2}
                                      value={sourceEditor.draft.fixedParameters}
                                      onChange={(e) => {
                                        if (sourceEditor.draft.kind !== "api") return;
                                        updateSourceDraft({
                                          ...sourceEditor.draft,
                                          fixedParameters: e.target.value,
                                        });
                                      }}
                                      className="bg-white font-mono text-[12px]"
                                    />
                                  </label>

                                  <details className="sm:col-span-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2">
                                    <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                                      字段映射路径（标题 / URL / DOI / arXiv / 版本 / 摘要）
                                    </summary>
                                    <div className="mt-2.5 grid grid-cols-2 sm:grid-cols-3 gap-2">
                                      {(
                                        [
                                          ["title", "标题 *"],
                                          ["url", "结果 URL *"],
                                          ["doi", "DOI"],
                                          ["arxiv", "arXiv"],
                                          ["version", "版本"],
                                          ["abstract", "摘要"],
                                        ] as const
                                      ).map(([fieldKey, fieldLabel]) => (
                                        <label key={fieldKey} className="space-y-1">
                                          <span className="text-mr-ink-muted">{fieldLabel}</span>
                                          <Input
                                            value={
                                              sourceEditor.draft.kind === "api"
                                                ? sourceEditor.draft.contract.fields[fieldKey]?.join(
                                                    ".",
                                                  ) ?? ""
                                                : ""
                                            }
                                            onChange={(e) => {
                                              if (sourceEditor.draft.kind !== "api") return;
                                              const nextFields = {
                                                ...sourceEditor.draft.contract.fields,
                                              };
                                              const parts = splitDotPath(e.target.value);
                                              if (
                                                fieldKey === "title" ||
                                                fieldKey === "url" ||
                                                parts.length > 0
                                              ) {
                                                nextFields[fieldKey] = parts;
                                              } else {
                                                delete nextFields[fieldKey];
                                              }
                                              updateSourceDraft({
                                                ...sourceEditor.draft,
                                                contract: {
                                                  ...sourceEditor.draft.contract,
                                                  fields: nextFields,
                                                },
                                              });
                                            }}
                                            className="h-8 bg-mr-surface-subtle font-mono text-[12px]"
                                          />
                                        </label>
                                      ))}
                                    </div>
                                  </details>
                                </>
                              )}
                            </>
                          ) : null}

                          {/* MCP Search Source Connection */}
                          {sourceEditor.draft.kind === "mcp" ? (
                            <>
                              <label className="sm:col-span-2 space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  MCP 连接操作
                                </span>
                                <select
                                  aria-label="MCP 连接操作"
                                  value={sourceEditor.draft.connectionMode}
                                  onChange={(e) => {
                                    if (sourceEditor.draft.kind !== "mcp") return;
                                    updateSourceDraft({
                                      ...sourceEditor.draft,
                                      connectionMode:
                                        e.target.value === "keep" ? "keep" : "replace",
                                      connectionJson: "",
                                    });
                                  }}
                                  className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                                >
                                  {sourceEditor.source ? (
                                    <option value="keep">保留当前私密连接</option>
                                  ) : null}
                                  <option value="replace">填写 / 替换完整连接 JSON</option>
                                </select>
                              </label>

                              {sourceEditor.draft.connectionMode === "replace" ? (
                                <div className="sm:col-span-2 space-y-1.5">
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-medium text-mr-ink-secondary">
                                      MCP 连接配置（私密 JSON，保存后不回显）*
                                    </span>
                                    <div className="flex items-center gap-1.5">
                                      <button
                                        type="button"
                                        onClick={() => {
                                          if (sourceEditor.draft.kind !== "mcp") return;
                                          updateSourceDraft({
                                            ...sourceEditor.draft,
                                            connectionJson: JSON.stringify(
                                              {
                                                transport: "streamable_http",
                                                url: "https://mcp.lab.internal/literature-search",
                                                headers: {},
                                              },
                                              null,
                                              2,
                                            ),
                                          });
                                        }}
                                        className="rounded-[7px] border border-mr-border bg-white px-2 py-0.5 text-[12px] text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer"
                                      >
                                        填入 HTTP 示例
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => {
                                          if (sourceEditor.draft.kind !== "mcp") return;
                                          updateSourceDraft({
                                            ...sourceEditor.draft,
                                            connectionJson: JSON.stringify(
                                              {
                                                transport: "stdio",
                                                command: "python",
                                                arguments: ["-m", "lab_search_mcp"],
                                                environment: {},
                                              },
                                              null,
                                              2,
                                            ),
                                          });
                                        }}
                                        className="rounded-[7px] border border-mr-border bg-white px-2 py-0.5 text-[12px] text-mr-ink-secondary hover:text-mr-accent-fg-soft cursor-pointer"
                                      >
                                        填入 stdio 示例
                                      </button>
                                    </div>
                                  </div>
                                  <Textarea
                                    aria-label="MCP 连接配置"
                                    rows={4}
                                    spellCheck={false}
                                    value={sourceEditor.draft.connectionJson}
                                    onChange={(e) => {
                                      if (sourceEditor.draft.kind !== "mcp") return;
                                      updateSourceDraft({
                                        ...sourceEditor.draft,
                                        connectionJson: e.target.value,
                                      });
                                    }}
                                    className="bg-white font-mono text-[12px]"
                                  />
                                </div>
                              ) : (
                                <p className="sm:col-span-2 m-0 rounded-[9px] bg-white px-3 py-2 text-[12px] text-mr-ink-secondary border border-mr-divider">
                                  服务器保留完整私密连接，认证凭据、环境变量和启动参数不会明文回显。
                                </p>
                              )}
                            </>
                          ) : null}

                          <label className="sm:col-span-2 space-y-1">
                            <span className="font-medium text-mr-ink-secondary">
                              来源使用说明
                            </span>
                            <Textarea
                              aria-label="来源使用说明"
                              rows={2}
                              value={sourceEditor.draft.instructions}
                              onChange={(e) =>
                                updateSourceDraft({
                                  ...sourceEditor.draft,
                                  instructions: e.target.value,
                                })
                              }
                              placeholder="告诉研究 Agent 何时适合优先查询这个来源，以及有哪些覆盖局限。"
                              className="bg-white text-[13px]"
                            />
                          </label>
                        </div>

                        {/* Honest Capability Scope Explanation */}
                        <p className="m-0 text-[12px] text-mr-ink-muted">
                          {sourceEditor.draft.kind === "mcp"
                            ? "MCP 测试只初始化连接并发现工具目录，搜索、摘要和全文能力仍需实际研究调用验证。"
                            : sourceEditor.draft.kind === "website"
                              ? "网站测试验证有界网页读取。主页可达不证明站内搜索或论文全文可用。"
                              : "API 测试发起有界 GET 查询，并报告实际解析结果。空结果、认证失败、限流和格式不匹配分别展示。"}
                        </p>

                        {sourceEditor.error ? (
                          <div
                            role="alert"
                            className="flex items-start gap-2 rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-[12px] text-mr-blocker-fg"
                          >
                            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                            <span>{sourceEditor.error}</span>
                          </div>
                        ) : null}

                        {/* Test Connection Report Matrix */}
                        {sourceEditor.report ? (
                          <div
                            data-testid="search-source-test-report"
                            className="rounded-[12px] border border-mr-border bg-white p-3.5 space-y-2.5"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
                              <span className="font-semibold text-mr-ink">
                                能力检测结果（测试于 {sourceEditor.report.tested_at}）
                              </span>
                              <span className="font-mono text-mr-ink-muted mr-tabular">
                                {sourceEditor.report.result_count === null
                                  ? "未验证结果数量"
                                  : `返回 ${sourceEditor.report.result_count} 条解析结果`}
                              </span>
                            </div>

                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                              {Object.entries(sourceEditor.report.capabilities).map(
                                ([capKey, capRes]) => {
                                  const meta = CAPABILITY_STATUS_META[capRes.status];
                                  return (
                                    <div
                                      key={capKey}
                                      className="flex items-center justify-between gap-2 rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-1.5 text-[12px]"
                                    >
                                      <div className="min-w-0">
                                        <span className="font-semibold text-mr-ink">
                                          {CAPABILITY_NAMES[capKey] ?? capKey}
                                        </span>
                                        <span className="ml-1.5 text-mr-ink-muted">
                                          {CAPABILITY_REASON_NAMES[capRes.reason] ?? capRes.reason}
                                        </span>
                                      </div>
                                      <Badge tone={meta.tone} className="shrink-0">
                                        {meta.label}
                                      </Badge>
                                    </div>
                                  );
                                },
                              )}
                            </div>

                            {sourceEditor.report.tools.length > 0 ? (
                              <div className="pt-1 space-y-1 text-[12px]">
                                <div className="font-medium text-mr-ink-secondary">
                                  发现的 MCP 工具（{sourceEditor.report.tools.length}）
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                  {sourceEditor.report.tools.map((tool) => (
                                    <span
                                      key={tool.name}
                                      className="inline-flex items-center gap-1 rounded-[7px] border border-mr-divider bg-mr-surface-subtle px-2 py-0.5 font-mono text-mr-ink"
                                    >
                                      <Wrench className="h-3 w-3 text-mr-accent-fg-soft" aria-hidden="true" />
                                      <span>{tool.name}</span>
                                    </span>
                                  ))}
                                </div>
                              </div>
                            ) : null}
                          </div>
                        ) : null}

                        {/* Editor Action Bar */}
                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                          <Button
                            variant="outline"
                            size="sm"
                            data-testid="test-search-source-btn"
                            disabled={sourceEditor.testing}
                            onClick={handleTestSearchSource}
                          >
                            <RefreshCw
                              className={cn(
                                "h-3.5 w-3.5",
                                sourceEditor.testing && "animate-spin",
                              )}
                              aria-hidden="true"
                            />
                            <span>
                              {sourceEditor.testing ? "正在测试连接…" : "测试连接"}
                            </span>
                          </Button>

                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setSourceEditor(null)}
                            >
                              取消
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              onClick={() => handleSaveSearchSource(false)}
                            >
                              仅保存共享来源
                            </Button>
                            <Button
                              variant="primary"
                              size="sm"
                              data-testid="save-search-source-btn"
                              onClick={() => handleSaveSearchSource(true)}
                            >
                              <Check className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>保存并启用</span>
                            </Button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </section>

                  {/* 2C. System-Wide External MCP Services — Full Add / Edit / Test / Delete */}
                  <section
                    aria-label="系统通用外部 MCP 服务"
                    data-testid="settings-external-mcp-section"
                    className="space-y-3 border-t border-mr-divider pt-5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                            系统通用外部 MCP 服务
                          </h3>
                          <Badge tone="neutral">已配置 {externalMcps.length} 项</Badge>
                        </div>
                        <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                          按授权的根类型（Idea / Plan / Bundle / Target / Reasoning）暴露给研究 Agent；保存后用于后续新操作。
                        </p>
                      </div>

                      <Button
                        variant="primary"
                        size="sm"
                        data-testid="add-external-mcp-btn"
                        onClick={() =>
                          setMcpEditor({
                            draft: newExternalMcpDraft(externalMcps),
                            testing: false,
                            testResult: null,
                            error: null,
                          })
                        }
                      >
                        <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>新增外部 MCP</span>
                      </Button>
                    </div>

                    {/* Configured External MCP Cards */}
                    {externalMcps.length === 0 ? (
                      <div className="rounded-[12px] border border-dashed border-mr-border bg-mr-surface-subtle/60 p-4 text-center text-[13px] text-mr-ink-muted">
                        尚未配置外部 MCP 服务，点击右上角「+ 新增外部 MCP」接入实验室工具或仪器接口。
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {externalMcps.map((mcp) => {
                          const rowStatus = mcpRowTestStatus[mcp.service_id];
                          const isEditingThis =
                            mcpEditor?.draft.editingServiceId === mcp.service_id;
                          return (
                            <div
                              key={mcp.service_id}
                              className={cn(
                                "rounded-[12px] border px-3.5 py-3 space-y-2 transition-colors",
                                isEditingThis
                                  ? "border-mr-accent-border bg-mr-accent-soft/35"
                                  : "border-mr-divider bg-mr-surface-subtle/50",
                              )}
                            >
                              <div className="flex flex-wrap items-start justify-between gap-3">
                                <div className="min-w-0 space-y-1 flex-1">
                                  <div className="flex flex-wrap items-center gap-2">
                                    <Plug
                                      className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                                      aria-hidden="true"
                                    />
                                    <span className="text-[13px] font-semibold text-mr-ink">
                                      {mcp.name}
                                    </span>
                                    <span className="font-mono text-[12px] text-mr-ink-muted">
                                      {mcp.service_id}
                                    </span>
                                    <Badge tone="neutral">
                                      {mcp.connection.transport === "stdio"
                                        ? "本机进程 stdio"
                                        : "Streamable HTTP"}
                                    </Badge>
                                  </div>

                                  <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                                    {mcp.connection.transport === "streamable_http"
                                      ? mcp.connection.url
                                      : `${mcp.connection.command} ${mcp.connection.arguments.join(" ")}`}
                                  </div>

                                  <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                                    <span className="text-mr-ink-muted">授权根类型：</span>
                                    {mcp.allowed_root_kinds.length > 0 ? (
                                      mcp.allowed_root_kinds.map((root) => (
                                        <span
                                          key={root}
                                          className="rounded-[6px] border border-mr-divider bg-white px-1.5 py-0 font-mono text-mr-ink-secondary"
                                        >
                                          {root.charAt(0).toUpperCase() + root.slice(1)}
                                        </span>
                                      ))
                                    ) : (
                                      <span className="text-mr-caution-fg">
                                        未授权任何根类型（暂不向研究提供）
                                      </span>
                                    )}
                                  </div>
                                </div>

                                <div className="flex items-center gap-1.5 shrink-0">
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={rowStatus?.testing}
                                    onClick={() => handleQuickTestMcpRow(mcp)}
                                  >
                                    <RefreshCw
                                      className={cn(
                                        "h-3.5 w-3.5",
                                        rowStatus?.testing && "animate-spin",
                                      )}
                                      aria-hidden="true"
                                    />
                                    <span>测试连接</span>
                                  </Button>
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() =>
                                      setMcpEditor({
                                        draft: draftFromExternalMcp(mcp),
                                        testing: false,
                                        testResult: null,
                                        error: null,
                                      })
                                    }
                                  >
                                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                                    <span>编辑</span>
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    aria-label={`删除 ${mcp.name}`}
                                    onClick={() =>
                                      handleDeleteExternalMcp(mcp.service_id, mcp.name)
                                    }
                                    className="text-mr-blocker-fg hover:bg-mr-blocker-bg hover:text-mr-blocker-fg"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  </Button>
                                </div>
                              </div>

                              {rowStatus ? (
                                <div
                                  role="status"
                                  className="rounded-[8px] border border-mr-committed-border bg-mr-committed-bg/75 px-2.5 py-1.5 text-[12px] text-mr-committed-fg"
                                >
                                  {rowStatus.text}
                                </div>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Inline Add / Edit External MCP Form Panel */}
                    {mcpEditor ? (
                      <div
                        data-testid="external-mcp-editor"
                        className="rounded-[14px] border border-mr-accent-border bg-mr-surface-subtle/70 p-3.5 space-y-3"
                      >
                        <div className="flex items-center justify-between gap-2 border-b border-mr-divider pb-2.5">
                          <div className="text-[14px] font-semibold text-mr-ink">
                            {mcpEditor.draft.editingServiceId
                              ? `编辑外部 MCP 服务（${mcpEditor.draft.editingServiceId}）`
                              : "新增外部 MCP 服务"}
                          </div>
                          <button
                            type="button"
                            onClick={() => setMcpEditor(null)}
                            aria-label="关闭外部 MCP 编辑表单"
                            className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer"
                          >
                            <X className="h-4 w-4" aria-hidden="true" />
                          </button>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12px]">
                          <label className="space-y-1">
                            <span className="font-medium text-mr-ink-secondary">
                              服务名称 *
                            </span>
                            <Input
                              aria-label="外部 MCP 服务名称"
                              value={mcpEditor.draft.name}
                              onChange={(e) => updateMcpDraft({ name: e.target.value })}
                              placeholder="例如：实验室电生理质控工具 MCP"
                              className="h-9 bg-white text-[13px]"
                            />
                          </label>

                          <label className="space-y-1">
                            <span className="font-medium text-mr-ink-secondary">
                              服务标识（service_id）*
                            </span>
                            <Input
                              aria-label="外部 MCP 服务标识"
                              value={mcpEditor.draft.service_id}
                              onChange={(e) => updateMcpDraft({ service_id: e.target.value })}
                              placeholder="lab_eeg_qc"
                              className="h-9 bg-white font-mono text-[12px]"
                            />
                          </label>

                          {/* Transport Switch */}
                          <div className="sm:col-span-2 space-y-1.5">
                            <span className="font-medium text-mr-ink-secondary">
                              传输方式
                            </span>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                              {(
                                [
                                  {
                                    id: "stdio",
                                    label: "本机进程（stdio）",
                                    desc: "填写命令、参数数组、环境变量与可选工作目录",
                                    icon: Terminal,
                                  },
                                  {
                                    id: "streamable_http",
                                    label: "Streamable HTTP",
                                    desc: "填写远端或本机服务 URL 与自定义请求头 JSON",
                                    icon: Globe,
                                  },
                                ] as const
                              ).map((t) => {
                                const Icon = t.icon;
                                const active = mcpEditor.draft.transport === t.id;
                                return (
                                  <button
                                    key={t.id}
                                    type="button"
                                    data-testid={`mcp-transport-${t.id}`}
                                    onClick={() => updateMcpDraft({ transport: t.id })}
                                    className={cn(
                                      "rounded-[10px] border p-2.5 text-left transition-colors cursor-pointer space-y-0.5",
                                      active
                                        ? "border-mr-accent bg-white shadow-xs"
                                        : "border-mr-divider bg-white/60 hover:bg-white",
                                    )}
                                  >
                                    <div className="flex items-center gap-1.5 font-semibold text-mr-ink">
                                      <Icon
                                        className={cn(
                                          "h-3.5 w-3.5",
                                          active ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                                        )}
                                        aria-hidden="true"
                                      />
                                      <span>{t.label}</span>
                                    </div>
                                    <div className="text-mr-ink-muted">{t.desc}</div>
                                  </button>
                                );
                              })}
                            </div>
                          </div>

                          {/* Transport-Specific Fields */}
                          {mcpEditor.draft.transport === "stdio" ? (
                            <>
                              <label className="space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  启动命令（command）*
                                </span>
                                <Input
                                  aria-label="启动命令"
                                  value={mcpEditor.draft.command}
                                  onChange={(e) => updateMcpDraft({ command: e.target.value })}
                                  placeholder="python 或 npx"
                                  className="h-9 bg-white font-mono text-[12px]"
                                />
                              </label>

                              <label className="space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  工作目录（可选）
                                </span>
                                <Input
                                  aria-label="工作目录"
                                  value={mcpEditor.draft.workingDirectory}
                                  onChange={(e) =>
                                    updateMcpDraft({ workingDirectory: e.target.value })
                                  }
                                  placeholder="/opt/lab-tools/mcp-server"
                                  className="h-9 bg-white font-mono text-[12px]"
                                />
                              </label>

                              <label className="space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  启动参数（JSON 字符串数组）
                                </span>
                                <Textarea
                                  aria-label="启动参数"
                                  rows={3}
                                  value={mcpEditor.draft.argumentsJson}
                                  onChange={(e) =>
                                    updateMcpDraft({ argumentsJson: e.target.value })
                                  }
                                  className="bg-white font-mono text-[12px]"
                                />
                              </label>

                              <label className="space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  环境变量（JSON 字符串对象）
                                </span>
                                <Textarea
                                  aria-label="环境变量"
                                  rows={3}
                                  value={mcpEditor.draft.environmentJson}
                                  onChange={(e) =>
                                    updateMcpDraft({ environmentJson: e.target.value })
                                  }
                                  className="bg-white font-mono text-[12px]"
                                />
                              </label>
                            </>
                          ) : (
                            <>
                              <label className="sm:col-span-2 space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  服务地址 URL *
                                </span>
                                <Input
                                  aria-label="外部 MCP 服务地址"
                                  type="url"
                                  value={mcpEditor.draft.url}
                                  onChange={(e) => updateMcpDraft({ url: e.target.value })}
                                  placeholder="https://mcp.lab.internal/tools"
                                  className="h-9 bg-white font-mono text-[12px]"
                                />
                              </label>

                              <label className="sm:col-span-2 space-y-1">
                                <span className="font-medium text-mr-ink-secondary">
                                  请求头（JSON 字符串对象）
                                </span>
                                <Textarea
                                  aria-label="请求头"
                                  rows={3}
                                  value={mcpEditor.draft.headersJson}
                                  onChange={(e) => updateMcpDraft({ headersJson: e.target.value })}
                                  className="bg-white font-mono text-[12px]"
                                />
                              </label>
                            </>
                          )}
                        </div>

                        {/* Authorized Root Kinds Checkboxes */}
                        <div className="space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
                            <span className="font-semibold text-mr-ink-secondary">
                              授权根类型（允许使用此服务的阶段）
                            </span>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() =>
                                  updateMcpDraft({
                                    allowed_root_kinds: MCP_ROOT_KINDS.map((r) => r.key),
                                  })
                                }
                                className="text-mr-accent-fg-soft hover:underline cursor-pointer"
                              >
                                全选
                              </button>
                              <button
                                type="button"
                                onClick={() => updateMcpDraft({ allowed_root_kinds: [] })}
                                className="text-mr-ink-muted hover:text-mr-ink cursor-pointer"
                              >
                                清空选择
                              </button>
                            </div>
                          </div>

                          <div className="flex flex-wrap gap-2">
                            {MCP_ROOT_KINDS.map((root) => {
                              const checked = mcpEditor.draft.allowed_root_kinds.includes(
                                root.key,
                              );
                              return (
                                <label
                                  key={root.key}
                                  className={cn(
                                    "inline-flex items-center gap-1.5 rounded-[9px] border px-3 py-1.5 text-[12px] font-medium cursor-pointer transition-colors",
                                    checked
                                      ? "border-mr-accent bg-white text-mr-accent-fg-soft font-semibold"
                                      : "border-mr-border bg-white/70 text-mr-ink-secondary",
                                  )}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={(e) => {
                                      const on = e.currentTarget.checked;
                                      updateMcpDraft({
                                        allowed_root_kinds: on
                                          ? [...mcpEditor.draft.allowed_root_kinds, root.key]
                                          : mcpEditor.draft.allowed_root_kinds.filter(
                                              (k) => k !== root.key,
                                            ),
                                      });
                                    }}
                                    className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                                  />
                                  <span>{root.label}</span>
                                </label>
                              );
                            })}
                          </div>

                          {mcpEditor.draft.allowed_root_kinds.length === 0 ? (
                            <p className="m-0 text-[12px] text-mr-caution-fg">
                              未选择任何 Root，此服务保存后不会提供给研究操作。
                            </p>
                          ) : null}
                        </div>

                        {/* Research Instructions */}
                        <label className="block space-y-1 text-[12px]">
                          <span className="font-medium text-mr-ink-secondary">
                            研究使用说明（可选）
                          </span>
                          <Textarea
                            aria-label="研究使用说明"
                            rows={2}
                            value={mcpEditor.draft.research_instructions}
                            onChange={(e) =>
                              updateMcpDraft({ research_instructions: e.target.value })
                            }
                            placeholder="例如：可用的仪器、数据含义和研究用途；没有可留空"
                            className="bg-white text-[13px]"
                          />
                        </label>

                        <p className="m-0 text-[12px] text-mr-ink-muted">
                          连接测试只初始化连接并读取工具目录，不调用仪器或业务工具。
                        </p>

                        {mcpEditor.error ? (
                          <div
                            role="alert"
                            className="flex items-start gap-2 rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-[12px] text-mr-blocker-fg"
                          >
                            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                            <span>{mcpEditor.error}</span>
                          </div>
                        ) : null}

                        {mcpEditor.testResult ? (
                          <div
                            role="status"
                            data-testid="external-mcp-test-report"
                            className={cn(
                              "rounded-[10px] border px-3 py-2.5 text-[12px] space-y-1.5",
                              mcpEditor.testResult.ok
                                ? "border-mr-committed-border bg-mr-committed-bg/80 text-mr-committed-fg"
                                : "border-mr-blocker-border bg-mr-blocker-bg text-mr-blocker-fg",
                            )}
                          >
                            <div className="font-medium">{mcpEditor.testResult.text}</div>
                            {mcpEditor.testResult.tools?.length ? (
                              <div className="flex flex-wrap gap-1.5">
                                {mcpEditor.testResult.tools.map((t) => (
                                  <span
                                    key={t}
                                    className="rounded-[6px] border border-mr-committed-border bg-white px-2 py-0.5 font-mono text-mr-ink"
                                  >
                                    {t}
                                  </span>
                                ))}
                              </div>
                            ) : null}
                          </div>
                        ) : null}

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                          <div className="flex items-center gap-2">
                            <Button
                              variant="outline"
                              size="sm"
                              data-testid="test-external-mcp-btn"
                              disabled={mcpEditor.testing}
                              onClick={handleTestMcpInEditor}
                            >
                              <RefreshCw
                                className={cn(
                                  "h-3.5 w-3.5",
                                  mcpEditor.testing && "animate-spin",
                                )}
                                aria-hidden="true"
                              />
                              <span>
                                {mcpEditor.testing ? "正在测试连接…" : "测试连接"}
                              </span>
                            </Button>

                            {mcpEditor.draft.editingServiceId ? (
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() =>
                                  handleDeleteExternalMcp(
                                    mcpEditor.draft.editingServiceId!,
                                    mcpEditor.draft.name || mcpEditor.draft.editingServiceId!,
                                  )
                                }
                                className="text-mr-blocker-fg hover:bg-mr-blocker-bg"
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>删除服务</span>
                              </Button>
                            ) : null}
                          </div>

                          <div className="flex items-center gap-2">
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setMcpEditor(null)}
                            >
                              取消
                            </Button>
                            <Button
                              variant="primary"
                              size="sm"
                              data-testid="save-external-mcp-btn"
                              onClick={handleSaveExternalMcp}
                            >
                              <Check className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>保存外部 MCP</span>
                            </Button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </section>
                </>
              ) : null}

              {/* TAB 3: Codex Account & Fast Mode */}
              {section === "account" ? (
                <>
                  <section className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/60 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <KeyRound
                          className="h-4 w-4 text-mr-accent-fg-soft"
                          aria-hidden="true"
                        />
                        <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                          Codex 账户与配额状态
                        </h3>
                        <Badge tone="committed" dot>
                          已登录 · Pro
                        </Badge>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={quotaRefreshing}
                        onClick={() => {
                          setQuotaRefreshing(true);
                          window.setTimeout(() => {
                            setQuotaRefreshing(false);
                            onSavedToast("已刷新 Codex 账户配额与认证状态。");
                          }, 400);
                        }}
                      >
                        <RefreshCw
                          className={cn(
                            "h-3.5 w-3.5",
                            quotaRefreshing && "animate-spin",
                          )}
                          aria-hidden="true"
                        />
                        <span>刷新状态</span>
                      </Button>
                    </div>

                    <div className="text-[13px] text-mr-ink-secondary space-y-1">
                      <div>
                        当前账号：
                        <strong className="font-mono text-mr-ink">pi@research-lab.org</strong>
                      </div>
                      <div className="text-[12px] text-mr-ink-muted">
                        凭据仅驻留宿主机受控配置，绝不写入日志、审计或模型提示词。
                      </div>
                    </div>

                    <div className="rounded-[10px] border border-mr-divider bg-white p-3 space-y-2 mr-tabular">
                      <ProgressBar
                        label="5 小时窗口剩余配额"
                        value={78}
                        readout="剩余 78% · 约 21:15 重置"
                        tone="committed"
                        size="sm"
                      />
                      <ProgressBar
                        label="7 天周期剩余配额"
                        value={84}
                        readout="剩余 84% · 12-30 09:00 重置"
                        tone="plan"
                        size="sm"
                      />
                    </div>
                  </section>

                  <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5">
                    <div className="flex items-center justify-between gap-3">
                      <div className="space-y-0.5">
                        <div className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink">
                          <Zap
                            className="h-4 w-4 text-mr-accent-fg-soft"
                            aria-hidden="true"
                          />
                          <span>Codex Fast 快速通道</span>
                        </div>
                        <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-muted">
                          默认开启（<code className="font-mono">service_tier="fast"</code>
                          ），仅对后续新发起的根阶段轮次生效；关闭后恢复标准优先级。
                        </p>
                      </div>
                      <Switch
                        checked={codexFastMode}
                        onCheckedChange={(v) => {
                          setCodexFastMode(v);
                          onSavedToast(
                            v
                              ? "已开启 Codex Fast 快速通道（对后续新轮次生效）。"
                              : "已关闭 Codex Fast 快速通道，后续新轮次使用标准优先级。",
                          );
                        }}
                        aria-label="切换 Codex Fast 快速通道"
                      />
                    </div>
                  </section>
                </>
              ) : null}

              {/* TAB 4: Preferences & Telemetry */}
              {section === "preferences" ? (
                <>
                  <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-4">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <div className="text-[14px] font-semibold text-mr-ink">
                          研究输出语言
                        </div>
                        <div className="text-[12px] text-mr-ink-muted">
                          影响研究助手、时间线记录员与后续报告的输出语言
                        </div>
                      </div>
                      <div className="inline-flex rounded-[9px] bg-mr-surface-muted p-0.5 text-[12px]">
                        <button
                          type="button"
                          onClick={() => onChangeOutputLanguage("zh")}
                          className={cn(
                            "rounded-[7px] px-3 py-1 cursor-pointer",
                            outputLanguage === "zh"
                              ? "bg-white font-semibold text-mr-accent-fg-soft shadow-xs"
                              : "text-mr-ink-secondary",
                          )}
                        >
                          简体中文
                        </button>
                        <button
                          type="button"
                          onClick={() => onChangeOutputLanguage("en")}
                          className={cn(
                            "rounded-[7px] px-3 py-1 cursor-pointer",
                            outputLanguage === "en"
                              ? "bg-white font-semibold text-mr-accent-fg-soft shadow-xs"
                              : "text-mr-ink-secondary",
                          )}
                        >
                          English
                        </button>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-3 border-t border-mr-divider pt-3.5">
                      <div>
                        <div className="text-[14px] font-semibold text-mr-ink">
                          静止画面模式
                        </div>
                        <div className="text-[12px] text-mr-ink-muted">
                          冻结四阶段弧形脉冲光效、呼吸点与流式自动追加，不影响后台研究继续推进
                        </div>
                      </div>
                      <Switch
                        checked={stillMotion}
                        onCheckedChange={onToggleStillMotion}
                        aria-label="切换静止画面模式"
                      />
                    </div>
                  </section>

                  <section className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/50 p-4 space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="text-[14px] font-semibold text-mr-ink">
                          遥测导出授权（OpenTelemetry · 选配）
                        </div>
                        <div className="text-[12px] text-mr-ink-muted">
                          默认关闭；如需将运行指标导出到实验室自建观测端点，可在此显式授权。
                        </div>
                      </div>
                      <Switch
                        checked={telemetryEnabled}
                        onCheckedChange={setTelemetryEnabled}
                        aria-label="开启遥测导出授权"
                      />
                    </div>

                    {telemetryEnabled ? (
                      <div className="flex items-center gap-2 pt-1">
                        <Input
                          type="url"
                          value={telemetryEndpoint}
                          onChange={(e) => setTelemetryEndpoint(e.target.value)}
                          placeholder="https://otel.lab.internal:4318/v1/traces"
                          className="font-mono text-[12px]"
                          aria-label="OpenTelemetry 端点"
                        />
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() =>
                            onSavedToast("已更新 OpenTelemetry 导出端点授权配置。")
                          }
                        >
                          保存授权
                        </Button>
                      </div>
                    ) : null}
                  </section>
                </>
              ) : null}
            </div>

            {/* Bottom Sticky Save Footer (for Runtime / Literature tabs) */}
            {section === "runtime" || section === "literature" ? (
              <footer className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider bg-mr-surface-subtle/75 px-5 py-3">
                <span className="text-[12px] text-mr-ink-muted">
                  {runtimeDirty
                    ? "你有未保存的运行条件修改，保存后将应用于后续新调用。"
                    : "当前运行条件已与运行态同步（搜索源与外部 MCP 独立即时保存）。"}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onOpenChange(false)}
                  >
                    关闭
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={!runtimeDirty}
                    onClick={handleSaveRuntime}
                  >
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>保存运行条件</span>
                  </Button>
                </div>
              </footer>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
