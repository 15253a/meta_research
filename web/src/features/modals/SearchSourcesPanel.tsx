import * as React from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Globe,
  Loader2,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  Webhook,
} from "lucide-react";
import {
  fetchSearchSources,
  fetchSearchSourceSelection,
  ProductError,
  saveSearchSource,
  saveSearchSourceSelection,
  testSearchSource,
  type ExternalMcpConnection,
  type SearchSourceApiContract,
  type SearchSourceForm,
  type SearchSourceSafeForm,
  type SearchSourceScope,
  type SearchSourceSelection,
  type SearchSourceTestReport,
  type SearchSourceView,
} from "@/api";
import { Badge, Button, Input, Textarea } from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";

export type SearchSourcesPanelProps = {
  scope: SearchSourceScope | { kind: "shared-only" };
  literatureMode?: "provided_only" | "oa_only" | "oa_then_institution";
  onEnsureInitialization?: () => Promise<string>;
  onSelectionSaved?: () => void;
  onSelectionDirtyChange?: (dirty: boolean) => void;
  onToast?: (message: string, tone?: "neutral" | "committed" | "caution" | "blocker") => void;
};

type EditorDraft =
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

type EditorState = {
  draft: EditorDraft;
  source?: SearchSourceView;
  report: SearchSourceTestReport | null;
};

type OperationState = "idle" | "testing" | "saving-source" | "saving-selection";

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

const REASON_NAMES: Record<string, string> = {
  not_probed: "本次测试未验证此能力",
  not_tested: "当前配置尚未测试",
  http_response: "服务器已返回响应",
  not_required: "此接口不需要认证",
  not_required_or_unknown: "未验证认证要求",
  catalog_discovered: "已完成初始化和工具目录发现",
  catalog_only: "只发现目录，未验证业务能力",
  credential_request_accepted_without_authentication_proof:
    "带凭据的请求被接受，尚不能独立证明认证有效",
  parsed_results: "已解析查询结果",
  empty_results: "查询返回空结果",
  mapped_abstract: "已解析结果中的摘要",
  page_read_only: "仅验证网页读取，未验证站内搜索或论文全文",
  login_or_challenge: "页面要求登录或验证码",
  no_readable_content: "未取得可读正文",
  authentication_failed: "服务拒绝认证，请检查凭据",
  credential_missing: "认证方式需要配置 API Key",
  rate_limited: "服务限流，请稍后重试",
  parse_failed: "响应与结果数组或字段映射不匹配",
  connection_failed: "连接失败，请检查地址和服务状态",
  timeout: "请求超时",
  page_format_unsupported: "响应不是可读取的网页格式",
  response_too_large: "响应超过允许大小",
  cross_origin_redirect: "认证请求发生跨站重定向，已停止",
  redirect_invalid: "服务返回无效重定向",
  mcp_probe_failed: "MCP 初始化或工具发现失败",
  mcp_runtime_unavailable: "MCP 运行环境暂不可用",
};

function emptyContract(): SearchSourceApiContract {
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

function newDraft(kind: EditorDraft["kind"]): EditorDraft {
  const common = { name: "", instructions: "" };
  if (kind === "website") return { ...common, kind, url: "" };
  if (kind === "mcp") {
    return { ...common, kind, connectionMode: "replace", connectionJson: "" };
  }
  return {
    ...common,
    kind,
    template: "crossref",
    contract: emptyContract(),
    fixedParameters: "{}",
    credentialMode: "clear",
    credentialValue: "",
  };
}

function editFromSource(source: SearchSourceView): EditorState {
  const form = source.form;
  let draft: EditorDraft;
  if (form.kind === "website") {
    draft = { kind: "website", name: form.name, instructions: form.instructions, url: form.url };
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
      contract: form.template === "custom" ? form.contract : emptyContract(),
      fixedParameters: JSON.stringify(
        form.template === "custom" ? form.contract.fixed_parameters ?? {} : {},
        null,
        2,
      ),
      credentialMode: source.credential_present ? "keep" : "clear",
      credentialValue: "",
    };
  }
  return { source, draft, report: source.needs_retest ? null : source.test };
}

function parseStringMap(value: unknown, label: string): Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label}必须是 JSON 字符串对象。`);
  }
  const result: Record<string, string> = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item !== "string") {
      throw new Error(`${label}必须是 JSON 字符串对象。`);
    }
    result[key] = item;
  }
  return result;
}

function parseConnectionJson(text: string): ExternalMcpConnection {
  const value: unknown = JSON.parse(text);
  if (!value || typeof value !== "object" || Array.isArray(value) || !("transport" in value)) {
    throw new Error("请填写完整的 MCP 连接 JSON。");
  }
  const rec = value as Record<string, unknown>;
  if (rec.transport === "streamable_http" && typeof rec.url === "string") {
    return {
      transport: "streamable_http",
      url: rec.url,
      headers: parseStringMap("headers" in rec ? rec.headers : {}, "请求头"),
    };
  }
  if (rec.transport === "stdio" && typeof rec.command === "string") {
    const argsValue = "arguments" in rec ? rec.arguments : [];
    if (!Array.isArray(argsValue) || !argsValue.every((item): item is string => typeof item === "string")) {
      throw new Error("MCP arguments 必须是字符串数组。");
    }
    const directory = "working_directory" in rec ? rec.working_directory : undefined;
    if (directory !== undefined && typeof directory !== "string") {
      throw new Error("MCP working_directory 必须是字符串。");
    }
    return {
      transport: "stdio",
      command: rec.command,
      arguments: argsValue,
      environment: parseStringMap("environment" in rec ? rec.environment : {}, "环境变量"),
      ...(directory ? { working_directory: directory } : {}),
    };
  }
  throw new Error("MCP transport 必须是 stdio 或 streamable_http，并填写对应命令或地址。");
}

function toSearchSourceForm(draft: EditorDraft): SearchSourceForm {
  const common = { name: draft.name, instructions: draft.instructions };
  if (draft.kind === "website") {
    return { ...common, kind: "website", url: draft.url };
  }
  if (draft.kind === "mcp") {
    return {
      ...common,
      kind: "mcp",
      connection:
        draft.connectionMode === "keep"
          ? { mode: "keep" }
          : { mode: "replace", value: parseConnectionJson(draft.connectionJson) },
    };
  }
  const credential =
    draft.credentialMode === "replace"
      ? { mode: "replace" as const, value: draft.credentialValue }
      : { mode: draft.credentialMode };
  if (draft.template === "crossref") {
    return { ...common, kind: "api", template: "crossref", credential: { mode: "clear" } };
  }
  return {
    ...common,
    kind: "api",
    template: "custom",
    credential,
    contract: {
      ...draft.contract,
      fixed_parameters: parseStringMap(JSON.parse(draft.fixedParameters), "固定参数"),
    },
  };
}

function isConflictError(caught: unknown): boolean {
  return (
    caught instanceof ProductError &&
    (/stale|conflict/.test(caught.code) || caught.code === "request_failed:409")
  );
}

function formatFailure(caught: unknown, action: string): string {
  if (caught instanceof SyntaxError) return "JSON 配置无法解析，当前编辑已保留。";
  if (caught instanceof ProductError) {
    return `${action}失败，请检查配置或稍后重试。当前编辑已保留（错误代码 ${caught.code}）。`;
  }
  return caught instanceof Error ? caught.message : `${action}失败，当前编辑已保留。`;
}

function scopeKey(scope: SearchSourcesPanelProps["scope"]): string {
  if (scope.kind === "initialization") return `initialization:${scope.initializationId}`;
  if (scope.kind === "quest") return `quest:${scope.questRef}`;
  return "shared-only";
}

function sourceKindLabel(form: SearchSourceSafeForm): string {
  if (form.kind === "website") return "网站";
  if (form.kind === "mcp") return "搜索型 MCP";
  return form.template === "crossref" ? "API · Crossref" : "API · 自定义 GET";
}

export function SearchSourcesPanel(props: SearchSourcesPanelProps) {
  return <SearchSourcesPanelInner key={scopeKey(props.scope)} {...props} />;
}

function SearchSourcesPanelInner({
  scope,
  literatureMode,
  onEnsureInitialization,
  onSelectionSaved,
  onSelectionDirtyChange,
  onToast,
}: SearchSourcesPanelProps) {
  const alive = React.useRef(true);
  const [sources, setSources] = React.useState<SearchSourceView[]>([]);
  const [selection, setSelection] = React.useState<SearchSourceSelection | null>(null);
  const [allowed, setAllowed] = React.useState<string[]>([]);
  const [editor, setEditor] = React.useState<EditorState | null>(null);
  const [sharedOpen, setSharedOpen] = React.useState(scope.kind === "shared-only");
  const [probeQuery, setProbeQuery] = React.useState("deep learning");
  const [operation, setOperation] = React.useState<OperationState>("idle");
  const [loading, setLoading] = React.useState(true);
  const [readFailed, setReadFailed] = React.useState(false);
  const [readAttempt, setReadAttempt] = React.useState(0);
  const [error, setError] = React.useState<string | null>(null);
  const [selectionError, setSelectionError] = React.useState<string | null>(null);
  const [conflict, setConflict] = React.useState<"source" | "selection" | null>(null);
  const [sharedReceipt, setSharedReceipt] = React.useState<{ name: string; version: number } | null>(
    null,
  );
  const [selectionReceipt, setSelectionReceipt] = React.useState<number | null>(null);

  const busy = operation !== "idle";
  const selectionTarget = scope.kind !== "shared-only" || Boolean(onEnsureInitialization);
  const selectionDirty =
    selection === null
      ? allowed.length > 0
      : JSON.stringify([...allowed].sort()) !==
        JSON.stringify([...selection.allowed_source_ids].sort());

  React.useEffect(() => {
    onSelectionDirtyChange?.(selectionDirty);
  }, [onSelectionDirtyChange, selectionDirty]);

  React.useEffect(() => {
    alive.current = true;
    const controller = new AbortController();
    let current = true;
    setLoading(true);
    setReadFailed(false);
    setError(null);
    setSelectionError(null);

    void Promise.all([
      fetchSearchSources(controller.signal),
      scope.kind === "shared-only"
        ? Promise.resolve(null)
        : fetchSearchSourceSelection(scope, controller.signal),
    ])
      .then(([shared, scoped]) => {
        if (!current) return;
        setSources(shared.sources);
        setSelection(scoped?.selection ?? null);
        setAllowed(scoped?.selection.allowed_source_ids ?? []);
        setConflict(null);
      })
      .catch(() => {
        if (current && !controller.signal.aborted) {
          setReadFailed(true);
          setError("搜索源读取失败，请重试。当前编辑不会自动提交。");
        }
      })
      .finally(() => {
        if (current) setLoading(false);
      });

    return () => {
      current = false;
      alive.current = false;
      controller.abort();
    };
  }, [readAttempt, scope]);

  const updateDraft = (draft: EditorDraft) => {
    setEditor((prev) => (prev ? { ...prev, draft, report: null } : null));
    setError(null);
  };

  const openAddEditor = (kind: EditorDraft["kind"] = "website") => {
    setSharedOpen(true);
    setEditor({ draft: newDraft(kind), report: null });
    setError(null);
    setConflict((prev) => (prev === "source" ? null : prev));
  };

  const handleTest = async () => {
    if (!editor || busy) return;
    setOperation("testing");
    setError(null);
    setEditor({ ...editor, report: null });
    try {
      const report = await testSearchSource(
        toSearchSourceForm(editor.draft),
        probeQuery,
        editor.source,
      );
      if (alive.current) {
        setEditor({ ...editor, report });
      }
    } catch (caught) {
      if (alive.current) {
        if (isConflictError(caught)) {
          setConflict("source");
          setError("共享来源已被其他编辑更新。当前草稿已保留，请显式读取最新来源再核对。");
        } else {
          setError(formatFailure(caught, "测试"));
        }
      }
    } finally {
      if (alive.current) setOperation("idle");
    }
  };

  const handleSaveShared = async () => {
    if (!editor || busy || conflict === "source") return;
    setOperation("saving-source");
    setError(null);
    try {
      const result = await saveSearchSource(
        toSearchSourceForm(editor.draft),
        editor.source,
        editor.report?.test_ref,
      );
      if (!alive.current) return;
      setSources((prev) => [
        ...prev.filter((src) => src.source_id !== result.source.source_id),
        result.source,
      ]);
      setEditor(editFromSource(result.source));
      setSharedReceipt({ name: result.source.form.name, version: result.receipt.version });
      onToast?.(`共享来源「${result.source.form.name}」已保存（版本 ${result.receipt.version}）。`, "committed");
    } catch (caught) {
      if (alive.current) {
        if (isConflictError(caught)) {
          setConflict("source");
          setError("共享来源已被其他编辑更新。当前草稿已保留，请显式读取最新来源再核对。");
        } else {
          setError(formatFailure(caught, "保存共享来源"));
        }
      }
    } finally {
      if (alive.current) setOperation("idle");
    }
  };

  const handleSaveSelection = async () => {
    if (busy || !selectionTarget || conflict === "selection") return;
    setOperation("saving-selection");
    setSelectionError(null);
    try {
      let target: SearchSourceScope;
      let basis = selection;
      if (scope.kind === "shared-only") {
        if (!onEnsureInitialization) return;
        target = {
          kind: "initialization",
          initializationId: await onEnsureInitialization(),
        };
        basis = (await fetchSearchSourceSelection(target)).selection;
      } else {
        target = scope;
      }
      if (!basis) throw new Error("当前选择尚未读取，请重新读取后保存。");
      const result = await saveSearchSourceSelection(target, allowed, basis.revision);
      if (!alive.current) return;
      setSelection(result.selection);
      setAllowed(result.selection.allowed_source_ids);
      setSelectionReceipt(result.receipt.revision);
      onSelectionSaved?.();
      onToast?.(
        `已保存${scope.kind === "quest" ? "当前 Quest" : "创建草稿"}允许来源（修订 ${result.receipt.revision}）。`,
        "committed",
      );
    } catch (caught) {
      if (alive.current) {
        if (isConflictError(caught)) {
          setConflict("selection");
          setSelectionError("当前研究的允许来源已变化。勾选草稿已保留，请显式读取最新选择后核对。");
        } else {
          setSelectionError(formatFailure(caught, "保存允许来源"));
        }
      }
    } finally {
      if (alive.current) setOperation("idle");
    }
  };

  const handleReloadConflict = async () => {
    setOperation("saving-source");
    try {
      if (conflict === "selection" && scope.kind !== "shared-only") {
        const latest = await fetchSearchSourceSelection(scope);
        if (!alive.current) return;
        setSelection(latest.selection);
        setAllowed(latest.selection.allowed_source_ids);
        setSelectionError(null);
        setSelectionReceipt(null);
      } else {
        const latest = await fetchSearchSources();
        if (!alive.current) return;
        setSources(latest.sources);
        const latestSource = latest.sources.find(
          (src) => src.source_id === editor?.source?.source_id,
        );
        setEditor(latestSource ? editFromSource(latestSource) : null);
        setError(null);
        setSharedReceipt(null);
      }
      setConflict(null);
    } catch {
      if (alive.current) {
        setError("读取最新搜索源失败，当前草稿已保留。请稍后重试。");
      }
    } finally {
      if (alive.current) setOperation("idle");
    }
  };

  return (
    <section
      aria-label="DeepFetch 搜索源"
      className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="m-0 text-[14px] font-semibold text-mr-ink">检索来源（DeepFetch 搜索源）</h4>
          <p className="m-0 mt-0.5 text-mr-ink-muted">
            与论文全文下载分开配置；勾选补充来源后，后续补充检索按需使用。
          </p>
        </div>
        {selectionTarget && sources.length > 0 ? (
          <Badge tone={selectionDirty ? "caution" : "committed"} data-dirty={selectionDirty}>
            {selectionDirty ? "选择未保存" : `已选 ${allowed.length} 个补充源`}
          </Badge>
        ) : null}
      </div>

      {/* Default Always-Enabled Sources */}
      <div
        aria-label="始终启用的默认搜索源"
        className="flex flex-wrap items-center gap-1.5 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2"
      >
        {literatureMode === "provided_only" ? (
          <span className="text-mr-ink-secondary font-medium">
            当前全文范围为“只使用我提供的材料”，不启用公开默认搜索源。
          </span>
        ) : (
          <>
            {["OpenReview", "OpenAlex", "Web"].map((item) => (
              <Badge key={item} tone="committed" className="gap-1">
                <Check className="h-3 w-3" aria-hidden="true" />
                <span>{item}</span>
              </Badge>
            ))}
            <span className="text-mr-ink-muted ml-1">默认始终启用</span>
          </>
        )}
      </div>

      {/* Scoped Selection */}
      <div aria-label="当前研究允许来源" className="space-y-2.5">
        <div className="font-semibold text-mr-ink">补充来源选择</div>
        {!selectionTarget ? (
          <p className="m-0 text-mr-ink-muted">
            目前可管理共享来源；打开创建草稿或已有 Quest 后，再保存其允许使用的补充来源。
          </p>
        ) : loading ? (
          <p role="status" className="m-0 inline-flex items-center gap-1.5 text-mr-ink-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            <span>正在读取搜索源…</span>
          </p>
        ) : readFailed ? (
          <p className="m-0 text-mr-ink-muted">
            补充来源暂时无法读取，已保存的选择保持不变。
          </p>
        ) : sources.length > 0 ? (
          <fieldset disabled={busy} className="m-0 p-0 border-0 space-y-2">
            <legend className="sr-only">可选补充来源</legend>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {sources.map((src) => {
                const checked = allowed.includes(src.source_id);
                return (
                  <label
                    key={src.source_id}
                    data-selected={checked}
                    className={cn(
                      "flex items-start gap-2.5 rounded-[10px] border px-3 py-2 cursor-pointer transition-colors",
                      checked
                        ? "border-mr-accent bg-mr-accent-soft/45"
                        : "border-mr-divider bg-white hover:bg-mr-surface-subtle",
                    )}
                  >
                    <input
                      type="checkbox"
                      aria-label={`允许 ${src.form.name}`}
                      checked={checked}
                      onChange={(e) => {
                        const nextChecked = e.currentTarget.checked;
                        setAllowed((prev) =>
                          nextChecked
                            ? [...prev, src.source_id]
                            : prev.filter((id) => id !== src.source_id),
                        );
                        setSelectionReceipt(null);
                      }}
                      className="mt-0.5 h-4 w-4 accent-[#5349D6] cursor-pointer"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block font-semibold text-mr-ink truncate">
                        {src.form.name}
                      </span>
                      <span className="block text-mr-ink-muted">
                        {sourceKindLabel(src.form)} ·{" "}
                        {src.needs_retest
                          ? "需要重测"
                          : src.test
                            ? "已有配置测试"
                            : "尚未测试"}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 px-3 py-2.5">
            <div>
              <div className="font-semibold text-mr-ink">当前使用默认来源</div>
              <div className="text-mr-ink-muted">尚无补充来源，需要时可在下方添加共享来源。</div>
            </div>
            <Button variant="outline" size="sm" disabled={busy} onClick={() => openAddEditor("website")}>
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>添加补充来源</span>
            </Button>
          </div>
        )}

        {selectionDirty ? (
          <div
            role="status"
            className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2.5 space-y-2"
          >
            <div className="font-medium text-mr-caution-fg">
              允许来源有未保存的修改，保存后才会用于后续研究。
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="primary"
                size="sm"
                className="search-sources-save-selection"
                disabled={loading || busy || conflict === "selection"}
                loading={operation === "saving-selection"}
                loadingText="正在保存允许来源…"
                onClick={() => void handleSaveSelection()}
              >
                {scope.kind === "quest"
                  ? "保存当前 Quest 允许来源"
                  : "保存创建草稿允许来源"}
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={loading || busy}
                onClick={() => {
                  setAllowed(selection?.allowed_source_ids ?? []);
                  setSelectionReceipt(null);
                  if (conflict !== "selection") setSelectionError(null);
                }}
              >
                撤销选择修改
              </Button>
            </div>
          </div>
        ) : null}

        {selectionError ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
          >
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{selectionError}</span>
          </div>
        ) : null}

        {selectionReceipt !== null ? (
          <div
            role="status"
            className="flex items-center gap-2 rounded-[10px] border border-mr-committed-border bg-mr-committed-bg px-3 py-2 text-mr-committed-fg"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              已保存{scope.kind === "quest" ? "当前 Quest" : "创建草稿"}允许来源（修订{" "}
              {selectionReceipt}），后续新运行使用此选择。
            </span>
          </div>
        ) : null}
      </div>

      {/* Shared Sources CRUD + Test */}
      <details
        open={sharedOpen}
        onToggle={(e) => setSharedOpen(e.currentTarget.open)}
        className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/50 p-3 space-y-3"
      >
        <summary className="cursor-pointer font-semibold text-mr-ink select-none">
          管理共享搜索源（新增、编辑与连接测试 · 共 {sources.length} 个）
        </summary>

        <div className="mt-3 space-y-3" aria-label="共享搜索源管理">
          <p className="m-0 text-mr-ink-muted">
            先保存共享来源，再在上方勾选并保存到当前研究。测试只检查配置，不会保存或启用来源。
          </p>

          <div className="flex flex-wrap items-center gap-1.5">
            {sources.map((src) => {
              const active = editor?.source?.source_id === src.source_id;
              return (
                <Button
                  key={src.source_id}
                  variant={active ? "brand" : "outline"}
                  size="sm"
                  disabled={loading || busy}
                  aria-pressed={active}
                  onClick={() => {
                    setEditor(editFromSource(src));
                    setError(null);
                    setConflict((prev) => (prev === "source" ? null : prev));
                  }}
                >
                  <Pencil className="h-3 w-3" aria-hidden="true" />
                  <span>{src.form.name}</span>
                </Button>
              );
            })}
            <Button
              variant="secondary"
              size="sm"
              disabled={loading || busy}
              onClick={() => openAddEditor("website")}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>添加搜索源</span>
            </Button>
          </div>

          {editor ? (
            <div className="rounded-[12px] border border-mr-border bg-white p-3.5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider pb-2">
                <div className="font-semibold text-[13px] text-mr-ink">
                  {editor.source ? `编辑共享来源：${editor.source.form.name}` : "新增共享来源"}
                </div>
                {editor.source ? (
                  <span className="text-mr-ink-muted">
                    版本 {editor.source.version} · 凭据
                    {editor.source.credential_present ? "已配置" : "未配置"} · MCP 连接
                    {editor.source.connection_present ? "已配置" : "未配置"}
                  </span>
                ) : null}
              </div>

              <fieldset disabled={loading || busy} className="m-0 p-0 border-0 space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="block space-y-1">
                    <span className="font-medium text-mr-ink-secondary">来源类型</span>
                    <select
                      aria-label="来源类型"
                      value={editor.draft.kind}
                      disabled={Boolean(editor.source)}
                      onChange={(e) => {
                        const kind = e.currentTarget.value;
                        if (kind === "website" || kind === "api" || kind === "mcp") {
                          updateDraft(newDraft(kind));
                        }
                      }}
                      className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink disabled:bg-mr-surface-subtle"
                    >
                      <option value="website">网站（website）</option>
                      <option value="api">API（Crossref / 自定义 GET）</option>
                      <option value="mcp">搜索型 MCP</option>
                    </select>
                  </label>

                  <label className="block space-y-1">
                    <span className="font-medium text-mr-ink-secondary">来源名称</span>
                    <Input
                      aria-label="来源名称"
                      maxLength={200}
                      value={editor.draft.name}
                      onChange={(e) =>
                        updateDraft({ ...editor.draft, name: e.currentTarget.value })
                      }
                      placeholder="例如：Europe PMC 医学文献 API"
                    />
                  </label>
                </div>

                <SourceTypeFields
                  draft={editor.draft}
                  saved={Boolean(editor.source)}
                  onEdit={updateDraft}
                />

                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">来源使用说明</span>
                  <Textarea
                    aria-label="来源使用说明"
                    rows={2}
                    maxLength={24000}
                    value={editor.draft.instructions}
                    onChange={(e) =>
                      updateDraft({ ...editor.draft, instructions: e.currentTarget.value })
                    }
                    placeholder="说明适用领域、查询建议或边界注意事项。"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-mr-ink-secondary">测试查询</span>
                  <Input
                    aria-label="测试查询"
                    maxLength={500}
                    value={probeQuery}
                    onChange={(e) => {
                      setProbeQuery(e.currentTarget.value);
                      setEditor((prev) => (prev ? { ...prev, report: null } : null));
                    }}
                  />
                </label>

                <p className="m-0 text-mr-ink-muted">
                  {editor.draft.kind === "mcp"
                    ? "MCP 测试只初始化连接并发现工具目录，搜索、摘要和全文能力仍需实际研究调用验证。"
                    : editor.draft.kind === "website"
                      ? "网站测试验证有界网页读取。主页可达不证明站内搜索或论文全文可用。"
                      : "API 测试发起有界 GET 查询，并报告实际解析结果。空结果、认证失败、限流和格式不匹配分别展示。"}
                </p>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!editor.draft.name.trim() || conflict === "source"}
                    loading={operation === "testing"}
                    loadingText="正在测试当前配置…"
                    onClick={() => void handleTest()}
                  >
                    {editor.source ? "重新测试当前配置" : "测试当前配置"}
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={!editor.draft.name.trim() || conflict === "source"}
                    loading={operation === "saving-source"}
                    loadingText="正在保存共享来源…"
                    onClick={() => void handleSaveShared()}
                  >
                    保存共享来源
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setEditor(null);
                      setSharedReceipt(null);
                      if (!readFailed) setError(null);
                      setConflict((prev) => (prev === "source" ? null : prev));
                    }}
                  >
                    取消编辑
                  </Button>
                </div>
              </fieldset>

              {editor.report ? (
                <TestReportCard report={editor.report} />
              ) : (
                <p className="m-0 text-mr-ink-muted">
                  当前表单没有匹配的测试结果，可测试或保存后再测试。测试结果不代表研究已使用此来源。
                </p>
              )}
            </div>
          ) : null}

          {sharedReceipt ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded-[10px] border border-mr-committed-border bg-mr-committed-bg px-3 py-2 text-mr-committed-fg"
            >
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>
                共享来源「{sharedReceipt.name}」已保存（版本 {sharedReceipt.version}
                ）。当前研究的允许来源未自动改变，请在上方勾选并保存。
              </span>
            </div>
          ) : null}
        </div>
      </details>

      {error ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
        >
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      {conflict ? (
        <Button variant="outline" size="sm" disabled={busy} onClick={() => void handleReloadConflict()}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>
            读取最新{conflict === "source" ? "来源并替换当前编辑" : "选择并替换当前勾选"}
          </span>
        </Button>
      ) : !loading && error && sources.length === 0 ? (
        <Button variant="outline" size="sm" disabled={busy} onClick={() => setReadAttempt((v) => v + 1)}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>重新读取搜索源</span>
        </Button>
      ) : null}
    </section>
  );
}

function SourceTypeFields({
  draft,
  saved,
  onEdit,
}: {
  draft: EditorDraft;
  saved: boolean;
  onEdit: (next: EditorDraft) => void;
}) {
  if (draft.kind === "website") {
    return (
      <label className="block space-y-1">
        <span className="inline-flex items-center gap-1 font-medium text-mr-ink-secondary">
          <Globe className="h-3.5 w-3.5" aria-hidden="true" />
          <span>网站地址</span>
        </span>
        <Input
          aria-label="网站地址"
          type="url"
          value={draft.url}
          onChange={(e) => onEdit({ ...draft, url: e.currentTarget.value })}
          placeholder="https://example.org/..."
        />
      </label>
    );
  }

  if (draft.kind === "mcp") {
    return (
      <div className="space-y-2.5">
        <label className="block space-y-1">
          <span className="inline-flex items-center gap-1 font-medium text-mr-ink-secondary">
            <Plug className="h-3.5 w-3.5" aria-hidden="true" />
            <span>MCP 连接操作</span>
          </span>
          <select
            aria-label="MCP 连接操作"
            value={draft.connectionMode}
            onChange={(e) =>
              onEdit({
                ...draft,
                connectionMode: e.currentTarget.value === "keep" ? "keep" : "replace",
                connectionJson: "",
              })
            }
            className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
          >
            {saved ? <option value="keep">保留当前私密连接</option> : null}
            <option value="replace">替换完整连接</option>
          </select>
        </label>

        {draft.connectionMode === "replace" ? (
          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">MCP 连接配置（私密 JSON）</span>
            <Input
              aria-label="MCP 连接配置"
              type="password"
              autoComplete="new-password"
              spellCheck={false}
              value={draft.connectionJson}
              onChange={(e) => onEdit({ ...draft, connectionJson: e.currentTarget.value })}
              placeholder='{"transport":"streamable_http","url":"https://example.org/mcp","headers":{}}'
            />
            <span className="block text-mr-ink-muted">
              填写 stdio 的 command/arguments/environment，或 streamable_http 的 url/headers。保存后不回显。
            </span>
          </label>
        ) : (
          <p className="m-0 text-mr-ink-muted">
            服务器保留完整连接，认证、环境变量和启动参数不会回显。
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <label className="block space-y-1">
          <span className="inline-flex items-center gap-1 font-medium text-mr-ink-secondary">
            <Webhook className="h-3.5 w-3.5" aria-hidden="true" />
            <span>API 模板</span>
          </span>
          <select
            aria-label="API 模板"
            value={draft.template}
            onChange={(e) =>
              onEdit({
                ...draft,
                template: e.currentTarget.value === "custom" ? "custom" : "crossref",
              })
            }
            className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
          >
            <option value="crossref">Crossref 论文标题搜索</option>
            <option value="custom">自定义 GET JSON</option>
          </select>
        </label>

        {draft.template === "custom" ? (
          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">API Key 操作</span>
            <select
              aria-label="API Key 操作"
              value={draft.credentialMode}
              onChange={(e) => {
                const mode = e.currentTarget.value;
                if (mode === "keep" || mode === "replace" || mode === "clear") {
                  onEdit({ ...draft, credentialMode: mode, credentialValue: "" });
                }
              }}
              className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
            >
              {saved ? <option value="keep">保留当前 Key</option> : null}
              <option value="replace">替换 Key</option>
              <option value="clear">清除／不使用 Key</option>
            </select>
          </label>
        ) : null}
      </div>

      {draft.template === "crossref" ? (
        <p className="m-0 text-mr-ink-muted">
          使用 Crossref works 的 query.title 和 rows，解析 message.items，无需 API Key。
        </p>
      ) : (
        <>
          {draft.credentialMode === "replace" ? (
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">新 API Key（私密，保存后不回显）</span>
              <Input
                aria-label="新 API Key"
                type="password"
                autoComplete="new-password"
                value={draft.credentialValue}
                onChange={(e) => onEdit({ ...draft, credentialValue: e.currentTarget.value })}
              />
            </label>
          ) : null}
          <ApiContractEditor draft={draft} onEdit={onEdit} />
        </>
      )}
    </div>
  );
}

function ApiContractEditor({
  draft,
  onEdit,
}: {
  draft: Extract<EditorDraft, { kind: "api" }>;
  onEdit: (next: EditorDraft) => void;
}) {
  const contract = draft.contract;
  const change = (next: SearchSourceApiContract) => onEdit({ ...draft, contract: next });
  const splitPath = (val: string) =>
    val
      .split(".")
      .map((part) => part.trim())
      .filter(Boolean);

  const fields: Array<[keyof SearchSourceApiContract["fields"], string]> = [
    ["title", "标题"],
    ["url", "结果 URL"],
    ["doi", "DOI"],
    ["arxiv", "arXiv"],
    ["version", "版本"],
    ["abstract", "摘要"],
  ];

  return (
    <div className="space-y-2.5 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 p-3">
      <label className="block space-y-1">
        <span className="font-medium text-mr-ink-secondary">GET 端点</span>
        <Input
          aria-label="GET 端点"
          type="url"
          value={contract.endpoint}
          onChange={(e) => change({ ...contract, endpoint: e.currentTarget.value })}
          placeholder="https://api.example.org/v1/search"
        />
      </label>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">查询参数名</span>
          <Input
            aria-label="查询参数名"
            value={contract.query_parameter}
            onChange={(e) => change({ ...contract, query_parameter: e.currentTarget.value })}
          />
        </label>
        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">数量参数名（可选）</span>
          <Input
            aria-label="数量参数名"
            value={contract.limit_parameter ?? ""}
            onChange={(e) =>
              change({ ...contract, limit_parameter: e.currentTarget.value || undefined })
            }
          />
        </label>
      </div>

      <label className="block space-y-1">
        <span className="font-medium text-mr-ink-secondary">固定参数（JSON 字符串对象）</span>
        <Textarea
          aria-label="固定参数"
          rows={2}
          value={draft.fixedParameters}
          onChange={(e) => onEdit({ ...draft, fixedParameters: e.currentTarget.value })}
          className="font-mono text-[12px]"
        />
      </label>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">认证方式</span>
          <select
            aria-label="认证方式"
            value={contract.auth.kind}
            onChange={(e) => {
              const kind = e.currentTarget.value;
              if (kind === "none" || kind === "bearer") change({ ...contract, auth: { kind } });
              else if (kind === "header" || kind === "query") {
                change({ ...contract, auth: { kind, name: "" } });
              }
            }}
            className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
          >
            <option value="none">无认证</option>
            <option value="bearer">Bearer Key</option>
            <option value="header">指定请求头</option>
            <option value="query">指定查询参数</option>
          </select>
        </label>

        {contract.auth.kind === "header" || contract.auth.kind === "query" ? (
          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">认证字段名</span>
            <Input
              aria-label="认证字段名"
              value={contract.auth.name}
              onChange={(e) => {
                if (contract.auth.kind === "header" || contract.auth.kind === "query") {
                  change({
                    ...contract,
                    auth: { kind: contract.auth.kind, name: e.currentTarget.value },
                  });
                }
              }}
            />
          </label>
        ) : null}

        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">结果数组路径（点分隔，留空为根数组）</span>
          <Input
            aria-label="结果数组路径"
            value={contract.items_path.join(".")}
            onChange={(e) => change({ ...contract, items_path: splitPath(e.currentTarget.value) })}
          />
        </label>

        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">结果性质</span>
          <select
            aria-label="结果性质"
            value={contract.result_kind}
            onChange={(e) => {
              const rk = e.currentTarget.value;
              if (rk === "paper_metadata" || rk === "abstract" || rk === "web_lead") {
                change({ ...contract, result_kind: rk });
              }
            }}
            className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
          >
            <option value="paper_metadata">论文元数据</option>
            <option value="abstract">摘要</option>
            <option value="web_lead">网页线索</option>
          </select>
        </label>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
        {fields.map(([key, label]) => (
          <label key={key} className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              {label}路径{key === "title" || key === "url" ? "" : "（可选）"}
            </span>
            <Input
              aria-label={`${label}字段路径`}
              value={contract.fields[key]?.join(".") ?? ""}
              onChange={(e) => {
                const next = { ...contract.fields };
                const parts = splitPath(e.currentTarget.value);
                if (key === "title" || key === "url" || parts.length > 0) {
                  next[key] = parts;
                } else {
                  delete next[key];
                }
                change({ ...contract, fields: next });
              }}
            />
          </label>
        ))}
      </div>
    </div>
  );
}

function TestReportCard({ report }: { report: SearchSourceTestReport }) {
  return (
    <section
      aria-label="当前配置测试结果"
      className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 p-3 space-y-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-mr-ink">当前配置测试结果</span>
        <span className="font-mono text-mr-ink-muted mr-tabular">
          测试时间 {report.tested_at} ·{" "}
          {report.result_count === null
            ? "未验证结果数量"
            : `返回 ${report.result_count} 条结果`}
        </span>
      </div>
      <p className="m-0 text-mr-ink-muted">
        测试没有保存或启用来源，也不代表研究已使用。
      </p>
      <dl className="m-0 grid grid-cols-1 sm:grid-cols-2 gap-1.5">
        {Object.entries(report.capabilities).map(([name, res]) => {
          const meta = CAPABILITY_STATUS_META[res.status] ?? {
            label: res.status,
            tone: "neutral" as const,
          };
          return (
            <div
              key={name}
              className="flex items-start justify-between gap-2 rounded-[8px] border border-mr-divider bg-white px-2.5 py-1.5"
            >
              <div>
                <dt className="font-semibold text-mr-ink">{CAPABILITY_NAMES[name] ?? name}</dt>
                <dd className="m-0 text-mr-ink-muted">
                  {REASON_NAMES[res.reason] ?? res.reason}
                </dd>
              </div>
              <Badge tone={meta.tone} data-status={res.status} className="shrink-0">
                {meta.label}
              </Badge>
            </div>
          );
        })}
      </dl>
      {report.tools.length > 0 ? (
        <details className="pt-1">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
            发现的 MCP 工具（{report.tools.length}）
          </summary>
          <ul className="mt-1.5 mb-0 pl-4 space-y-1 text-mr-ink-secondary">
            {report.tools.map((tool) => (
              <li key={tool.name}>
                <strong className="font-mono text-mr-ink">{tool.name}</strong>
                {tool.description ? ` · ${tool.description}` : ""}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
