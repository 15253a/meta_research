import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  Check,
  CheckCircle2,
  Copy,
  Cpu,
  ExternalLink,
  KeyRound,
  Languages,
  Loader2,
  Pause,
  Play,
  Plug,
  Plus,
  Radio,
  RefreshCw,
  Shield,
  SlidersHorizontal,
  Snowflake,
  Sparkles,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import {
  authorizeHumanCommand,
  confirmHumanCommand,
  createHumanCommand,
  executeHumanCommand,
  fetchExternalMcp,
  fetchQuestRuntimeConditions,
  fetchQuestRuntimeDevices,
  fetchRuntimeModels,
  previewHumanCommand,
  ProductError,
  researchStages,
  saveExternalMcp,
  saveQuestRuntimeConditions,
  testExternalMcpConnection,
  type ExternalMcpConfiguration,
  type ExternalMcpConnection,
  type ExternalMcpService,
  type HumanCapabilityAuthorization,
  type HumanCommand,
  type LiteratureConfiguration,
  type QuestResearchTime,
  type QuestRuntimeConditions,
  type ResearchControlAction,
  type ResearchControlProjection,
  type ResearchStyle,
  type RuntimeModelCatalog,
  type StageModels,
} from "@/api";
import {
  changeCodexAccount,
  fetchCodexAccount,
  type CodexAccountView,
  type CodexQuotaView,
} from "@/codexAccountApi";
import { RESEARCH_STYLES, researchStyleLabel } from "@/researchStyle";
import {
  isConditionsObject,
  mergeRuntimeConditionDevices,
  parseRuntimeConditions,
  replaceRuntimeConditionsJson,
  runtimeConditionDeviceIds,
  runtimeConditionDevices,
  updateRuntimeConditionDevices,
  type RuntimeConditionDevice,
  type RuntimeConditionsObject,
} from "@/runtime-conditions-form";
import { timeBudgetHours, validTimeBudget } from "@/timeBudget";
import type {
  SettingsCenterModalProps,
  SettingsTabId,
  ToastHandler,
  WorkbenchData,
} from "@/app/types";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  ProgressBar,
  Switch,
  Textarea,
} from "@/design-system/ui";
import { MetaTrace } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { QuestResearchTimeCard } from "./QuestResearchTimeCard";
import { SearchSourcesPanel } from "./SearchSourcesPanel";
import {
  CUSTOM_MODEL_OPTION,
  describeCatalogDegradedNotice,
  describeEngineHeader,
  isCustomModelValue,
  isValidModelId,
  normalizeDiscoveredModels,
  validateStageModels,
} from "./stageModelConfig";

const SETTINGS_TABS: ReadonlyArray<{
  id: SettingsTabId;
  label: string;
  desc: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  {
    id: "account",
    label: "Codex 账户",
    desc: "登录验证 · 额度状态",
    icon: KeyRound,
  },
  {
    id: "runtime",
    label: "运行条件",
    desc: "风格 · 软预算 · 模型 · GPU",
    icon: SlidersHorizontal,
  },
  {
    id: "sources",
    label: "搜索源",
    desc: "DeepFetch 补充来源",
    icon: BookOpen,
  },
  {
    id: "mcp",
    label: "外部 MCP",
    desc: "系统通用工具与连接测试",
    icon: Plug,
  },
  {
    id: "control",
    label: "研究控制与遥测",
    desc: "暂停/恢复 · OTLP 授权",
    icon: Shield,
  },
  {
    id: "preferences",
    label: "界面与偏好",
    desc: "输出语言 · Fast · 静止画面",
    icon: Languages,
  },
];

export function SettingsCenterModal({
  open,
  initialTab = "runtime",
  data,
  stillMotion,
  onToggleStillMotion,
  onOpenChange,
  onToast,
}: SettingsCenterModalProps) {
  const [activeTab, setActiveTab] = React.useState<SettingsTabId>(initialTab);

  React.useEffect(() => {
    if (open && initialTab) {
      setActiveTab(initialTab);
    }
  }, [open, initialTab]);

  const questRef =
    data.activeQuestRef ??
    data.snapshot?.research_space.current_quest.quest_ref ??
    null;
  const questionRef =
    data.snapshot?.research_space.current_question?.question_ref ??
    data.snapshot?.research_control.foreground?.question_ref ??
    null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        hideClose
        data-testid="settings-center-modal"
        className="max-w-[min(1140px,calc(100vw-2rem))] h-[min(860px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
      >
        {/* Header */}
        <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 flex items-center justify-between gap-3">
          <div className="flex items-start gap-3 min-w-0">
            <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-white border border-mr-accent-border shadow-xs">
              <MetaTrace
                variant="entry"
                className="h-5 w-5 text-mr-accent-fg-soft"
              />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <DialogTitle className="text-[16px]">修改配置</DialogTitle>
                <Badge tone="neutral">系统配置</Badge>
                {questRef ? (
                  <span className="font-mono text-[12px] text-mr-ink-muted truncate max-w-[260px]">
                    当前 Quest · {questRef}
                  </span>
                ) : null}
              </div>
              <DialogDescription className="mt-0.5 text-[12px]">
                管理 Codex 账户、研究运行条件、DeepFetch 搜索源、外部 MCP 服务、研究控制与界面偏好。
              </DialogDescription>
            </div>
          </div>

          <button
            type="button"
            aria-label="关闭系统配置"
            onClick={() => onOpenChange(false)}
            className="inline-flex h-8 w-8 items-center justify-center rounded-[10px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {/* Body: Left Tab Rail + Right Active Tab Content */}
        <div className="flex-1 min-h-0 grid grid-cols-1 md:grid-cols-[232px_minmax(0,1fr)] overflow-hidden bg-[#F8FAFD]">
          <nav
            aria-label="配置分类"
            className="shrink-0 flex md:flex-col gap-1 overflow-x-auto md:overflow-y-auto border-b md:border-b-0 md:border-r border-mr-border bg-white p-2.5"
          >
            {SETTINGS_TABS.map((tab) => {
              const Icon = tab.icon;
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setActiveTab(tab.id)}
                  className={cn(
                    "flex items-start gap-2.5 rounded-[11px] px-3 py-2.5 text-left transition-colors cursor-pointer shrink-0 md:shrink md:w-full",
                    active
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft"
                      : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                  )}
                >
                  <Icon className="h-4 w-4 mt-0.5 shrink-0" aria-hidden="true" />
                  <div className="min-w-0">
                    <div
                      className={cn(
                        "text-[13px] leading-tight",
                        active ? "font-semibold" : "font-medium",
                      )}
                    >
                      {tab.label}
                    </div>
                    <div className="hidden md:block mt-0.5 text-[12px] text-mr-ink-muted truncate">
                      {tab.desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </nav>

          <div className="min-h-0 overflow-y-auto mr-pane-scroll p-5">
            {activeTab === "account" ? (
              <CodexAccountTab open={open} onToast={onToast} />
            ) : null}

            {activeTab === "runtime" ? (
              <RuntimeConditionsTab
                questRef={questRef}
                questionRef={questionRef}
                onToast={onToast}
              />
            ) : null}

            {activeTab === "sources" ? (
              <div className="space-y-4">
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    DeepFetch 搜索源配置
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    {questRef
                      ? `管理共享搜索源并配置当前 Quest（${questRef}）允许使用的补充检索来源。`
                      : "当前无活跃 Quest，可直接管理共享搜索源供新建研究时选择。"}
                  </p>
                </div>
                <SearchSourcesPanel
                  scope={
                    questRef
                      ? { kind: "quest", questRef }
                      : { kind: "shared-only" }
                  }
                  onToast={onToast}
                />
              </div>
            ) : null}

            {activeTab === "mcp" ? (
              <ExternalMcpTab onToast={onToast} />
            ) : null}

            {activeTab === "control" ? (
              <ResearchControlAndTelemetryTab
                data={data}
                onToast={onToast}
              />
            ) : null}

            {activeTab === "preferences" ? (
              <PreferencesTab
                data={data}
                stillMotion={stillMotion}
                onToggleStillMotion={onToggleStillMotion}
              />
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ══════════════════════════════════════════════════════════════════
   TAB 1: CODEX ACCOUNT (fetchCodexAccount / changeCodexAccount)
   ══════════════════════════════════════════════════════════════════ */

const CODEX_PLAN_LABELS: Record<string, string> = {
  plus: "Plus",
  pro: "Pro",
  free: "Free",
  team: "Team",
  business: "Business",
  enterprise: "Enterprise",
  edu: "Edu",
};

function trustedVerificationUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" &&
      url.hostname === "auth.openai.com" &&
      !url.username &&
      !url.password &&
      (!url.port || url.port === "443")
      ? url.href
      : null;
  } catch {
    return null;
  }
}

function formatPercent(val: number): string {
  return Number.isInteger(val)
    ? `${val}%`
    : `${val.toFixed(1).replace(/\.0$/, "")}%`;
}

function formatResetTimestamp(ts: number | null): string | null {
  if (ts === null) return null;
  try {
    const ms = ts > 1e12 ? ts : ts * 1000;
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return null;
  }
}

function CodexAccountTab({
  open,
  onToast,
}: {
  open: boolean;
  onToast: ToastHandler;
}) {
  const [view, setView] = React.useState<CodexAccountView | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [failed, setFailed] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);
  const [confirmLogout, setConfirmLogout] = React.useState(false);

  const aliveRef = React.useRef(true);
  const readingRef = React.useRef<AbortController | null>(null);
  const mutatingRef = React.useRef(false);

  const refresh = React.useCallback(async () => {
    if (mutatingRef.current) return;
    readingRef.current?.abort();
    const controller = new AbortController();
    readingRef.current = controller;
    setLoading(true);
    try {
      const next = await fetchCodexAccount(controller.signal);
      if (aliveRef.current && !controller.signal.aborted) {
        setView(next);
        setFailed(false);
      }
    } catch {
      if (aliveRef.current && !controller.signal.aborted) {
        setFailed(true);
      }
    } finally {
      if (readingRef.current === controller) readingRef.current = null;
      if (aliveRef.current) setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    aliveRef.current = true;
    if (open) void refresh();
    return () => {
      aliveRef.current = false;
      readingRef.current?.abort();
    };
  }, [open, refresh]);

  const pendingLogin = view?.login?.status === "pending";

  React.useEffect(() => {
    if (!open) return;
    const timer = window.setInterval(
      () => {
        if (!document.hidden && !readingRef.current) void refresh();
      },
      pendingLogin ? 2_000 : 30_000,
    );
    return () => window.clearInterval(timer);
  }, [open, pendingLogin, refresh]);

  const runAction = async (
    action: "login" | "login/cancel" | "logout",
    body: object = {},
  ) => {
    if (mutatingRef.current) return;
    mutatingRef.current = true;
    readingRef.current?.abort();
    setBusy(true);
    setError(null);
    setCopied(false);
    setConfirmLogout(false);
    try {
      const next = await changeCodexAccount(action, body);
      if (aliveRef.current) {
        setView(next);
        setFailed(false);
        if (next.error_code) {
          setError("操作未完成，请刷新账户状态后重试。");
        } else if (action === "logout") {
          onToast("已退出当前 Codex 账户。", "neutral");
        } else if (action === "login/cancel") {
          onToast("已取消本次登录验证。", "neutral");
        }
      }
    } catch {
      if (aliveRef.current) {
        setError("操作未完成，请刷新账户状态后重试。");
      }
    } finally {
      mutatingRef.current = false;
      if (aliveRef.current) setBusy(false);
    }
  };

  const quota: CodexQuotaView | null = view?.quota ?? null;
  const meterPct = quota
    ? quota.used_percent !== null
      ? Math.max(0, Math.min(100, quota.used_percent))
      : quota.exhausted
        ? 100
        : null
    : null;
  const verifyUrl = trustedVerificationUrl(view?.login?.verification_url);
  const resetText = quota ? formatResetTimestamp(quota.resets_at) : null;

  const statusTone =
    failed || view?.status === "unavailable"
      ? "neutral"
      : view?.status === "authenticated"
        ? quota?.exhausted
          ? "blocker"
          : "committed"
        : "caution";

  const statusText =
    failed || view?.status === "unavailable"
      ? "状态未知"
      : view?.status === "authenticated"
        ? quota?.exhausted
          ? "额度受限"
          : "已连接"
        : view?.status === "unauthenticated"
          ? "未登录"
          : "读取中…";

  return (
    <div className="space-y-4 text-[13px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
            Codex 账户与额度
          </h3>
          <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
            此账户用于本机服务的 Codex 推理调用。
          </p>
        </div>
        <Badge tone={statusTone}>{statusText}</Badge>
      </div>

      {/* Account Identity Card */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
        {view?.account ? (
          <dl className="m-0 grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]">
            <div>
              <dt className="text-mr-ink-muted">账户</dt>
              <dd className="m-0 mt-0.5 font-semibold text-[13px] text-mr-ink break-all">
                {view.account.email ?? "未提供邮箱"}
              </dd>
            </div>
            <div>
              <dt className="text-mr-ink-muted">登录方式</dt>
              <dd className="m-0 mt-0.5 font-medium text-mr-ink">
                {view.account.type === "chatgpt" ? "ChatGPT" : "API Key"}
              </dd>
            </div>
            <div>
              <dt className="text-mr-ink-muted">套餐</dt>
              <dd className="m-0 mt-0.5">
                <Badge tone="accent">
                  {CODEX_PLAN_LABELS[view.account.plan_type ?? ""] ??
                    view.account.plan_type ??
                    "未提供"}
                </Badge>
              </dd>
            </div>
          </dl>
        ) : view?.status === "unauthenticated" ? (
          <div className="rounded-[11px] border border-mr-caution-border bg-mr-caution-bg/60 p-3.5 space-y-1">
            <div className="font-semibold text-mr-caution-fg">
              尚未连接 Codex 账户
            </div>
            <p className="m-0 text-[12px] text-mr-ink-secondary">
              请点击下方「登录 Codex」完成官方设备码授权，登录后会自动检测可用额度。
            </p>
          </div>
        ) : (
          <p className="m-0 text-[12px] text-mr-ink-muted" role="status">
            {loading ? "正在读取 Codex 账户状态…" : statusText}
          </p>
        )}

        {/* Quota Section */}
        {quota ? (
          <div
            aria-label="Codex 额度状态"
            className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 p-3.5 space-y-2.5 text-[12px]"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-mr-ink">当前额度</span>
              <strong
                className={cn(
                  quota.exhausted
                    ? "text-mr-blocker-fg"
                    : "text-mr-committed-fg",
                )}
              >
                {quota.exhausted
                  ? "额度已耗尽"
                  : quota.unlimited
                    ? "无限制"
                    : quota.remaining_percent !== null
                      ? `剩余 ${formatPercent(quota.remaining_percent)}`
                      : quota.ordinary_usage_allowed === true
                        ? "额度可用"
                        : "已读取"}
              </strong>
            </div>

            {meterPct !== null ? (
              <ProgressBar
                label="Codex 额度使用率"
                value={meterPct}
                tone={
                  quota.exhausted
                    ? "blocker"
                    : quota.remaining_percent !== null &&
                        quota.remaining_percent <= 20
                      ? "caution"
                      : "committed"
                }
                size="sm"
              />
            ) : null}

            <div className="flex flex-wrap gap-x-4 gap-y-1 text-mr-ink-secondary mr-tabular">
              {quota.used_percent !== null ? (
                <span>已使用 {formatPercent(quota.used_percent)}</span>
              ) : null}
              {resetText ? <span>重置时间：{resetText}</span> : null}
              {quota.secondary_used_percent !== null ? (
                <span>
                  次级窗口已用 {formatPercent(quota.secondary_used_percent)}
                </span>
              ) : null}
              {quota.unlimited ? (
                <span>无限积分</span>
              ) : quota.has_credits && quota.balance ? (
                <span>积分余额：{quota.balance}</span>
              ) : null}
            </div>

            {quota.exhausted ? (
              <div
                role="status"
                className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
              >
                当前账户可用额度已耗尽或受限，建议点击下方「切换账户」登录其他 Codex 账户，或等待额度重置后再试。
              </div>
            ) : null}
          </div>
        ) : null}

        {failed || view?.status === "unavailable" ? (
          <div
            role="alert"
            className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
          >
            暂时无法确认账户状态。
            {view?.account ? "上方保留上次读取的账户信息。" : "请刷新后重试。"}
          </div>
        ) : null}

        {/* Action Buttons */}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button
            variant="primary"
            size="sm"
            disabled={busy || pendingLogin}
            onClick={() => void runAction("login")}
          >
            {view?.status === "authenticated" ? "切换账户" : "登录 Codex"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={busy || loading}
            onClick={() => void refresh()}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", loading && "animate-spin")}
              aria-hidden="true"
            />
            <span>{loading ? "刷新中…" : "刷新账户"}</span>
          </Button>
          {view?.account ? (
            <Button
              variant="ghost"
              size="sm"
              disabled={busy || pendingLogin}
              className="text-mr-blocker-fg hover:bg-mr-blocker-bg"
              onClick={() => setConfirmLogout(true)}
            >
              退出账户
            </Button>
          ) : null}
        </div>

        {/* Inline Logout Confirmation */}
        {confirmLogout ? (
          <div
            aria-label="确认退出 Codex"
            className="rounded-[11px] border border-mr-blocker-border bg-mr-blocker-bg/60 p-3 space-y-2 text-[12px]"
          >
            <p className="m-0 text-mr-blocker-fg font-medium">
              退出此账户后，新的 Codex 调用需要重新登录。确认退出？
            </p>
            <div className="flex items-center gap-2">
              <Button
                variant="danger"
                size="sm"
                disabled={busy}
                onClick={() => void runAction("logout")}
              >
                确认退出
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setConfirmLogout(false)}
              >
                保留当前账户
              </Button>
            </div>
          </div>
        ) : null}

        {/* Device Code Login Flow */}
        {pendingLogin ? (
          <section
            aria-label="Codex 登录验证"
            aria-live="polite"
            className="rounded-[12px] border border-mr-accent-border bg-mr-accent-soft/35 p-4 space-y-3 text-[12px]"
          >
            <div className="flex items-center justify-between gap-2">
              <strong className="text-[13px] text-mr-ink">完成 Codex 登录</strong>
              <Badge tone="running" dot pulse>
                等待验证
              </Badge>
            </div>
            <p className="m-0 text-mr-ink-secondary">
              {view?.account
                ? "完成新账户登录前，当前账户继续保留。"
                : "打开官方登录页面，输入下方一次性设备验证码。"}
            </p>

            {view?.login?.user_code ? (
              <div className="flex flex-wrap items-center gap-2">
                <code className="rounded-[9px] border border-mr-border bg-white px-3 py-1.5 font-mono text-[15px] font-bold tracking-widest text-mr-ink">
                  {view.login.user_code}
                </code>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    if (!navigator.clipboard) {
                      setError("请手动复制验证码。");
                      return;
                    }
                    void navigator.clipboard
                      .writeText(view.login!.user_code!)
                      .then(() => setCopied(true))
                      .catch(() => setError("复制失败，请手动复制验证码。"));
                  }}
                >
                  {copied ? (
                    <Check className="h-3.5 w-3.5 text-mr-committed-fg" aria-hidden="true" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{copied ? "已复制" : "复制验证码"}</span>
                </Button>
              </div>
            ) : (
              <p className="m-0 text-mr-ink-muted">正在取得验证码…</p>
            )}

            <div className="flex flex-wrap items-center gap-2">
              {verifyUrl ? (
                <a
                  href={verifyUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-8 items-center gap-1.5 rounded-[10px] bg-mr-accent px-3 text-[12px] font-semibold text-white hover:bg-mr-accent-hover transition-colors"
                >
                  <span>打开官方登录页面</span>
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                </a>
              ) : view?.login?.verification_url ? (
                <span role="alert" className="text-mr-blocker-fg">
                  未取得可信的官方登录地址（仅允许 auth.openai.com），请取消后重试。
                </span>
              ) : null}

              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() =>
                  void runAction("login/cancel", { login_id: view!.login!.id })
                }
              >
                取消登录
              </Button>
            </div>
          </section>
        ) : null}

        {view?.login?.status === "completed" ? (
          <p role="status" className="m-0 text-[12px] text-mr-committed-fg font-medium">
            Codex 账户已更新。
          </p>
        ) : view?.login?.status === "cancelled" ? (
          <p role="status" className="m-0 text-[12px] text-mr-ink-secondary">
            已取消本次登录。
          </p>
        ) : view?.login?.status === "failed" ? (
          <p role="alert" className="m-0 text-[12px] text-mr-blocker-fg">
            登录未完成或已过期，请重新登录。{view.account ? "原账户仍保留。" : ""}
          </p>
        ) : null}

        {error ? (
          <p role="alert" className="m-0 text-[12px] text-mr-blocker-fg">
            {error}
          </p>
        ) : null}
      </section>
    </div>
  );
}

/* ══════════════════════════════════════════════════════════════════
   TAB 2: RUNTIME CONDITIONS
   ══════════════════════════════════════════════════════════════════ */

const MODEL_STAGE_LABELS: Record<keyof StageModels, string> = {
  idea: "研究构想（Idea）",
  plan: "研究计划（Plan）",
  bundle: "工作安排（Bundle）",
  target: "任务执行（Target）",
  reasoning: "综合判断（Reasoning）",
};

const MAX_CONDITIONS_LENGTH = 24_000;

function RuntimeConditionsTab({
  questRef,
  questionRef,
  onToast,
}: {
  questRef: string | null;
  questionRef: string | null;
  onToast: ToastHandler;
}) {
  const [basis, setBasis] = React.useState<QuestRuntimeConditions | null>(null);
  const [text, setText] = React.useState("");
  const [researchStyle, setResearchStyle] =
    React.useState<ResearchStyle>("balanced");
  const [library, setLibrary] = React.useState<
    LiteratureConfiguration | undefined
  >(undefined);
  const [stageModels, setStageModels] = React.useState<StageModels | undefined>(
    undefined,
  );
  const [modelCatalog, setModelCatalog] =
    React.useState<RuntimeModelCatalog | null>(null);
  const [modelsRefreshing, setModelsRefreshing] = React.useState(false);
  const [modelsRefreshError, setModelsRefreshError] = React.useState<
    string | null
  >(null);
  const [customModelStages, setCustomModelStages] = React.useState<
    Partial<Record<keyof StageModels, boolean>>
  >({});
  const modelsRefreshAbortRef = React.useRef<AbortController | null>(null);
  const [timeBudgetChange, setTimeBudgetChange] = React.useState<
    { expected_revision: string; total_seconds: number | null } | undefined
  >(undefined);
  const [timeBasis, setTimeBasis] = React.useState<QuestResearchTime | null>(
    null,
  );
  const [timeRefresh, setTimeRefresh] = React.useState(0);
  const [rememberedHours, setRememberedHours] = React.useState("24");
  const [loading, setLoading] = React.useState(Boolean(questRef));
  const [saving, setSaving] = React.useState(false);
  const [saved, setSaved] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [conflict, setConflict] = React.useState(false);
  const [attempt, setAttempt] = React.useState(0);
  const [devices, setDevices] = React.useState<RuntimeConditionDevice[]>([]);
  const [devicesLoading, setDevicesLoading] = React.useState(false);
  const [devicesError, setDevicesError] = React.useState<string | null>(null);

  const parsed = React.useMemo(() => parseRuntimeConditions(text), [text]);
  const dataObj = parsed.kind === "structured" ? parsed.data : {};
  const litObj = isConditionsObject(dataObj.literature)
    ? dataObj.literature
    : {};
  const literatureEditable =
    dataObj.literature === undefined || isConditionsObject(dataObj.literature);
  const selectedIds = runtimeConditionDeviceIds(dataObj);
  const selectedDevices = runtimeConditionDevices(dataObj) ?? [];
  const choices = React.useMemo(() => {
    const merged = mergeRuntimeConditionDevices(devices, selectedDevices);
    for (const uuid of selectedIds ?? []) {
      if (!merged.some((d) => d.uuid === uuid)) merged.push({ uuid });
    }
    return merged;
  }, [devices, selectedDevices, selectedIds]);

  const controlsDisabled =
    loading || !basis || saving || parsed.kind !== "structured";
  const currentBudgetValue =
    timeBudgetChange || !timeBasis
      ? typeof dataObj.time_budget === "string"
        ? dataObj.time_budget
        : "open"
      : timeBasis.approved_seconds == null
        ? "open"
        : `${Number((timeBasis.approved_seconds / 3600).toFixed(2))}h`;
  const invalidBudget =
    parsed.kind === "structured" &&
    typeof dataObj.time_budget === "string" &&
    !validTimeBudget(dataObj.time_budget);
  const discoveredModels = React.useMemo(
    () =>
      normalizeDiscoveredModels(modelCatalog, basis?.available_stage_models),
    [modelCatalog, basis?.available_stage_models],
  );
  const stageModelValidation = React.useMemo(
    () => validateStageModels(stageModels),
    [stageModels],
  );
  const engineHeader = React.useMemo(
    () => describeEngineHeader(modelCatalog),
    [modelCatalog],
  );
  const catalogDegradedNotice = React.useMemo(
    () => describeCatalogDegradedNotice(modelCatalog),
    [modelCatalog],
  );

  React.useEffect(() => {
    return () => {
      modelsRefreshAbortRef.current?.abort();
    };
  }, []);

  const handleRefreshModels = async () => {
    if (modelsRefreshing) return;
    modelsRefreshAbortRef.current?.abort();
    const controller = new AbortController();
    modelsRefreshAbortRef.current = controller;
    setModelsRefreshing(true);
    setModelsRefreshError(null);
    try {
      const fresh = await fetchRuntimeModels(true, controller.signal);
      if (controller.signal.aborted) return;
      setModelCatalog(fresh);
      onToast("已刷新当前执行引擎的模型列表。", "committed");
    } catch {
      if (!controller.signal.aborted) {
        setModelsRefreshError(
          "在线刷新模型列表失败，已保留当前已配置模型；可稍后重试或直接输入自定义模型标识。",
        );
      }
    } finally {
      if (modelsRefreshAbortRef.current === controller) {
        setModelsRefreshing(false);
      }
    }
  };

  React.useEffect(() => {
    if (!questRef) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    let current = true;
    setLoading(true);
    setError(null);
    void fetchQuestRuntimeConditions(questRef, controller.signal)
      .then((value) => {
        if (!current) return;
        const safeText = typeof value?.text === "string" ? value.text : "";
        setBasis(value);
        setText(safeText);
        setResearchStyle(value?.research_style ?? "balanced");
        setLibrary(value?.literature_configuration);
        setStageModels(value?.stage_models);
        setModelCatalog(value?.model_catalog ?? null);
        setModelsRefreshError(null);
        setCustomModelStages({});
        setTimeBudgetChange(undefined);
        setConflict(false);
        const doc = parseRuntimeConditions(safeText);
        if (doc.kind === "structured") {
          const sel = runtimeConditionDevices(doc.data);
          if (sel) {
            setDevices((prev) =>
              mergeRuntimeConditionDevices(
                prev,
                sel.map(({ uuid, name, memory_total_mib }) => ({
                  uuid,
                  name,
                  memory_total_mib,
                })),
              ),
            );
          }
          if (typeof doc.data.time_budget === "string") {
            const h = timeBudgetHours(doc.data.time_budget);
            if (h) setRememberedHours(h);
          }
        }
      })
      .catch(() => {
        if (current && !controller.signal.aborted) {
          setError("运行条件读取失败，请重试。");
        }
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
      controller.abort();
    };
  }, [questRef, attempt]);

  React.useEffect(() => {
    if (!questRef || !questionRef) {
      setDevicesLoading(false);
      return;
    }
    const controller = new AbortController();
    let current = true;
    setDevicesLoading(true);
    setDevicesError(null);
    void fetchQuestRuntimeDevices(questRef, questionRef, controller.signal)
      .then((devs) => {
        if (current && Array.isArray(devs)) {
          setDevices((prev) => mergeRuntimeConditionDevices(prev, devs));
        }
      })
      .catch(() => {
        if (current && !controller.signal.aborted) {
          setDevicesError("完整设备清单读取失败，当前已选设备仍保留。");
        }
      })
      .finally(() => {
        if (current) setDevicesLoading(false);
      });
    return () => {
      current = false;
      controller.abort();
    };
  }, [questRef, questionRef, attempt]);

  const editText = (next: string) => {
    setText(next);
    setSaved(false);
    const doc = parseRuntimeConditions(next);
    const nextLit =
      doc.kind === "structured" && isConditionsObject(doc.data.literature)
        ? doc.data.literature
        : null;
    const mode = nextLit?.mode;
    if (
      mode === "oa_only" ||
      mode === "oa_then_institution" ||
      mode === "provided_only"
    ) {
      setLibrary((prev) =>
        prev
          ? {
              ...prev,
              mode,
              institution_required:
                mode === "oa_then_institution" && prev.institution_required,
            }
          : prev,
      );
    }
  };

  const editFields = (nextObj: RuntimeConditionsObject) => {
    if (controlsDisabled || parsed.kind !== "structured") return;
    const nextText = replaceRuntimeConditionsJson(parsed, nextObj);
    if (nextText.length > MAX_CONDITIONS_LENGTH) {
      setError("修改后超过 24,000 字，请在高级编辑中缩短内容后再试。");
      return;
    }
    editText(nextText);
  };

  const stageModelsChanged = researchStages.some(
    (st) => stageModels?.[st] !== basis?.stage_models?.[st],
  );
  const dirty =
    Boolean(basis) &&
    (Boolean(timeBudgetChange) ||
      text !== basis!.text ||
      researchStyle !== (basis!.research_style ?? "balanced") ||
      JSON.stringify(library) !==
        JSON.stringify(basis!.literature_configuration) ||
      stageModelsChanged);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (
      !questRef ||
      !basis ||
      saving ||
      conflict ||
      invalidBudget ||
      !stageModelValidation.valid ||
      !text.trim() ||
      text.length > MAX_CONDITIONS_LENGTH
    ) {
      return;
    }
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const updated = await saveQuestRuntimeConditions(
        questRef,
        text,
        basis.revision,
        researchStyle,
        library,
        stageModels,
        timeBudgetChange,
      );
      setBasis(updated);
      setText(updated.text);
      setResearchStyle(updated.research_style ?? "balanced");
      setLibrary(updated.literature_configuration);
      setStageModels(updated.stage_models);
      if (updated.model_catalog) {
        setModelCatalog((prev) => {
          if (
            prev?.observed_at != null &&
            updated.model_catalog?.observed_at != null &&
            updated.model_catalog.observed_at < prev.observed_at
          ) {
            return prev;
          }
          return updated.model_catalog ?? prev;
        });
      }
      setCustomModelStages({});
      setTimeBudgetChange(undefined);
      setSaved(true);
      setTimeRefresh((v) => v + 1);
      onToast("运行条件已保存，将应用于后续新调用。", "committed");
    } catch (caught) {
      const stale =
        caught instanceof ProductError &&
        ["runtime_conditions_stale", "quest_time_budget_revision_stale"].includes(
          caught.code,
        );
      setConflict(stale);
      setError(
        stale
          ? "运行条件已变化。当前编辑已保留，请核对最新版本后再继续。"
          : "保存失败，当前编辑已保留，请重试。",
      );
    } finally {
      setSaving(false);
    }
  };

  if (!questRef) {
    return (
      <div className="rounded-[14px] border border-mr-border bg-white p-5 space-y-2 text-[13px]">
        <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
          研究运行条件
        </h3>
        <p className="m-0 text-mr-ink-secondary leading-[1.6]">
          尚无当前活跃 Quest。创建 Quest 后可在此调整研究风格、软时长预算、各阶段模型、全文获取策略与已选计算卡；您现在可以先在「Codex 账户」「搜索源」「外部 MCP」「界面与偏好」中配置系统级设置。
        </p>
      </div>
    );
  }

  return (
    <form onSubmit={(e) => void handleSave(e)} className="space-y-4 text-[12px]">
      <div>
        <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
          研究运行条件
        </h3>
        <p className="m-0 mt-0.5 text-mr-ink-muted">
          保存后用于后续新调用，不改变正在进行的调用或已保存的研究成果。
        </p>
      </div>

      {loading ? (
        <p role="status" className="m-0 text-mr-ink-muted">
          正在读取运行条件…
        </p>
      ) : null}

      <QuestResearchTimeCard
        questRef={questRef}
        refreshKey={String(timeRefresh)}
        onObserved={setTimeBasis}
      />

      {/* Style & Soft Time Budget */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
          <label className="block space-y-1">
            <span className="font-semibold text-mr-ink">研究风格</span>
            <select
              aria-label="研究风格"
              value={researchStyle}
              disabled={loading || !basis || saving}
              onChange={(e) => {
                setResearchStyle(e.currentTarget.value as ResearchStyle);
                setSaved(false);
              }}
              className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
            >
              {RESEARCH_STYLES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
            <span className="block text-mr-ink-muted">
              当前已保存：{basis ? researchStyleLabel(basis.research_style ?? "balanced") : "—"} ·{" "}
              {RESEARCH_STYLES.find((s) => s.value === researchStyle)?.description}
            </span>
          </label>

          <div className="space-y-1">
            <span className="block font-semibold text-mr-ink">
              建议总时长（小时）
            </span>
            <div className="flex items-center gap-2">
              <Input
                type="number"
                min="0.01"
                step="0.01"
                aria-label="建议总时长（小时）"
                disabled={
                  controlsDisabled ||
                  currentBudgetValue === "open" ||
                  (!questRef.startsWith("initialization:") && !timeBasis)
                }
                value={
                  currentBudgetValue === "open"
                    ? ""
                    : timeBudgetHours(currentBudgetValue)
                }
                onChange={(e) => {
                  const raw = e.target.value;
                  setRememberedHours(raw);
                  const nextVal = raw.trim() ? `${raw.trim()}h` : "";
                  editFields({ ...dataObj, time_budget: nextVal });
                  if (timeBasis && validTimeBudget(nextVal)) {
                    setTimeBudgetChange({
                      expected_revision:
                        timeBudgetChange?.expected_revision ??
                        timeBasis.budget_revision,
                      total_seconds: Math.round(Number(raw) * 3600),
                    });
                  }
                }}
                placeholder="例如 24"
                className="h-9 flex-1 font-mono text-[13px]"
              />
              <button
                type="button"
                aria-pressed={currentBudgetValue === "open"}
                disabled={
                  controlsDisabled ||
                  (!questRef.startsWith("initialization:") && !timeBasis)
                }
                onClick={() => {
                  const nextVal =
                    currentBudgetValue === "open"
                      ? `${rememberedHours || "24"}h`
                      : "open";
                  editFields({ ...dataObj, time_budget: nextVal });
                  if (timeBasis && validTimeBudget(nextVal)) {
                    setTimeBudgetChange({
                      expected_revision:
                        timeBudgetChange?.expected_revision ??
                        timeBasis.budget_revision,
                      total_seconds:
                        nextVal === "open"
                          ? null
                          : Math.round(Number(timeBudgetHours(nextVal)) * 3600),
                    });
                  }
                }}
                className={cn(
                  "h-9 rounded-[9px] border px-3 text-[12px] font-medium whitespace-nowrap cursor-pointer disabled:opacity-50",
                  currentBudgetValue === "open"
                    ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                    : "border-mr-border bg-mr-surface-subtle text-mr-ink-secondary",
                )}
              >
                不设总时长建议
              </button>
            </div>
            {invalidBudget ? (
              <span role="alert" className="block text-mr-blocker-fg">
                请输入大于 0 的小时数（最多两位小数）。
              </span>
            ) : (
              <span className="block text-mr-ink-muted">
                软规划参考，保存后保留历史已用时间与偏差。
              </span>
            )}
          </div>
        </div>
      </section>

      {/* Stage Models */}
      <section
        aria-label="研究阶段模型"
        className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-[13px] text-mr-ink">
                研究阶段模型
              </span>
              <Badge tone="neutral" className="font-mono text-[12px]">
                {engineHeader}
              </Badge>
            </div>
            <p className="m-0 text-mr-ink-muted">
              各阶段按当前执行引擎与所选模型能力自动匹配最高可用推理强度；保存后，各阶段从下一次新调用开始生效。
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading || saving || modelsRefreshing}
            onClick={() => void handleRefreshModels()}
            aria-label="刷新模型列表"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", modelsRefreshing && "animate-spin")}
              aria-hidden="true"
            />
            <span>{modelsRefreshing ? "正在刷新…" : "刷新模型列表"}</span>
          </Button>
        </div>
        {modelsRefreshError || catalogDegradedNotice ? (
          <div
            role="status"
            className="flex items-start gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg px-3 py-2 text-[12px] text-mr-caution-fg"
          >
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{modelsRefreshError ?? catalogDegradedNotice}</span>
          </div>
        ) : null}
        {stageModels && basis ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {researchStages.map((stage) => {
              const currentValue = stageModels[stage] ?? "";
              const useCustomInput =
                Boolean(customModelStages[stage]) ||
                isCustomModelValue(currentValue, discoveredModels);
              const stageInvalid = !isValidModelId(currentValue);
              return (
                <div
                  key={stage}
                  data-testid={`stage-model-field-${stage}`}
                  className="space-y-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor={`stage-model-${stage}`}
                      className="font-medium text-mr-ink-secondary"
                    >
                      {MODEL_STAGE_LABELS[stage]}
                    </label>
                    {useCustomInput && discoveredModels.length > 0 ? (
                      <button
                        type="button"
                        aria-label={`为${MODEL_STAGE_LABELS[stage]}从列表选择`}
                        disabled={loading || saving}
                        onClick={() => {
                          setCustomModelStages((prev) => ({
                            ...prev,
                            [stage]: false,
                          }));
                          if (
                            !discoveredModels.some(
                              (item) => item.model_id === currentValue,
                            )
                          ) {
                            setStageModels({
                              ...stageModels,
                              [stage]: discoveredModels[0].model_id,
                            });
                            setSaved(false);
                          }
                        }}
                        className="text-[12px] text-mr-accent-fg-soft hover:underline cursor-pointer disabled:opacity-50"
                      >
                        从列表选择
                      </button>
                    ) : null}
                  </div>
                  {useCustomInput ? (
                    <Input
                      id={`stage-model-${stage}`}
                      type="text"
                      aria-label={MODEL_STAGE_LABELS[stage]}
                      value={currentValue}
                      disabled={loading || saving}
                      placeholder="输入自定义模型标识"
                      onChange={(e) => {
                        setStageModels({
                          ...stageModels,
                          [stage]: e.currentTarget.value,
                        });
                        setSaved(false);
                      }}
                      className="h-9 w-full font-mono text-[12px]"
                    />
                  ) : (
                    <select
                      id={`stage-model-${stage}`}
                      aria-label={MODEL_STAGE_LABELS[stage]}
                      value={currentValue}
                      disabled={loading || saving}
                      onChange={(e) => {
                        const selected = e.currentTarget.value;
                        if (selected === CUSTOM_MODEL_OPTION) {
                          setCustomModelStages((prev) => ({
                            ...prev,
                            [stage]: true,
                          }));
                          return;
                        }
                        setStageModels({
                          ...stageModels,
                          [stage]: selected,
                        });
                        setSaved(false);
                      }}
                      className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[12px] font-mono text-mr-ink"
                    >
                      {discoveredModels.map((m) => (
                        <option key={m.model_id} value={m.model_id}>
                          {m.display_name && m.display_name !== m.model_id
                            ? `${m.display_name} (${m.model_id})`
                            : m.model_id}
                        </option>
                      ))}
                      <option value={CUSTOM_MODEL_OPTION}>
                        自定义模型标识…
                      </option>
                    </select>
                  )}
                  {stageInvalid ? (
                    <span
                      role="alert"
                      className="block text-[12px] text-mr-blocker-fg"
                    >
                      请输入有效的模型标识（非空且不含空白字符）。
                    </span>
                  ) : null}
                </div>
              );
            })}
          </div>
        ) : !loading ? (
          <p className="m-0 text-mr-ink-muted">
            暂时无法读取阶段模型，请重新读取配置。
          </p>
        ) : null}
      </section>

      {/* Literature Fulltext Configuration */}
      <section
        aria-label="图书馆与全文获取"
        className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3"
      >
        <div className="font-semibold text-[13px] text-mr-ink">
          图书馆与全文获取
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              文献全文获取范围
            </span>
            <select
              aria-label="文献全文获取范围"
              value={
                library?.mode ??
                (typeof litObj.mode === "string" ? litObj.mode : "")
              }
              disabled={loading || !basis || saving}
              onChange={(e) => {
                const mode = e.currentTarget
                  .value as LiteratureConfiguration["mode"];
                if (library) {
                  setLibrary({
                    ...library,
                    mode,
                    institution_required:
                      mode === "oa_then_institution" &&
                      library.institution_required,
                  });
                }
                if (parsed.kind === "structured" && literatureEditable) {
                  editFields({ ...dataObj, literature: { ...litObj, mode } });
                }
                setSaved(false);
              }}
              className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
            >
              <option value="oa_then_institution">
                公开全文与可选图书馆下载
              </option>
              <option value="oa_only">仅获取开放全文</option>
              <option value="provided_only">只使用我提供的材料</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              图书馆／数据库入口链接
            </span>
            <Input
              aria-label="图书馆／数据库入口链接"
              type="url"
              value={library?.library_entry_url ?? ""}
              disabled={loading || !basis || saving || !library}
              onChange={(e) => {
                if (library) {
                  setLibrary({
                    ...library,
                    library_entry_url: e.currentTarget.value,
                  });
                }
                setSaved(false);
              }}
              placeholder="https://library.example.edu/resource"
            />
          </label>
        </div>

        {library ? (
          <label className="inline-flex items-center gap-2 cursor-pointer text-mr-ink">
            <input
              type="checkbox"
              aria-label="必须使用机构访问"
              checked={library.institution_required}
              disabled={
                loading ||
                !basis ||
                saving ||
                library.mode !== "oa_then_institution"
              }
              onChange={(e) => {
                setLibrary({
                  ...library,
                  institution_required: e.currentTarget.checked,
                });
                setSaved(false);
              }}
              className="h-4 w-4 accent-[#5349D6]"
            />
            <span>必须使用机构访问</span>
          </label>
        ) : null}

        <label className="block space-y-1">
          <span className="font-medium text-mr-ink-secondary">文献排除范围</span>
          <Textarea
            aria-label="文献排除范围"
            rows={2}
            maxLength={MAX_CONDITIONS_LENGTH}
            value={
              typeof litObj.scope_exclusions === "string"
                ? litObj.scope_exclusions
                : ""
            }
            disabled={controlsDisabled || !literatureEditable}
            onChange={(e) =>
              editFields({
                ...dataObj,
                literature: {
                  ...litObj,
                  scope_exclusions: e.currentTarget.value,
                },
              })
            }
            placeholder="例如：排除的主题、来源或年代；没有可留空"
          />
        </label>
      </section>

      {/* Local GPUs */}
      <fieldset
        disabled={controlsDisabled || selectedIds === null}
        className="m-0 rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5"
      >
        <legend className="px-1 font-semibold text-[13px] text-mr-ink">
          本机计算卡
        </legend>
        {devicesLoading ? (
          <p role="status" className="m-0 text-mr-ink-muted">
            正在读取设备清单…
          </p>
        ) : null}
        {devicesError ? (
          <p className="m-0 text-mr-caution-fg">{devicesError}</p>
        ) : null}
        {choices.length > 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {choices.map((dev) => {
              const checked = selectedIds?.includes(dev.uuid) ?? false;
              return (
                <label
                  key={dev.uuid}
                  className={cn(
                    "flex items-center gap-2.5 rounded-[10px] border px-3 py-2 cursor-pointer transition-colors",
                    checked
                      ? "border-mr-accent bg-mr-accent-soft/45"
                      : "border-mr-divider bg-mr-surface-subtle/50",
                  )}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    aria-label={`${dev.name || "GPU"} · ${dev.uuid}`}
                    onChange={(e) => {
                      if (!selectedIds) return;
                      const next = e.currentTarget.checked
                        ? [...selectedIds, dev.uuid]
                        : selectedIds.filter((id) => id !== dev.uuid);
                      editFields(
                        updateRuntimeConditionDevices(dataObj, next, choices),
                      );
                    }}
                    className="h-4 w-4 accent-[#5349D6]"
                  />
                  <Cpu className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                  <span className="min-w-0">
                    <span className="block font-semibold text-mr-ink truncate">
                      {dev.name || "GPU"}
                    </span>
                    <span className="block font-mono text-mr-ink-muted truncate">
                      {dev.memory_total_mib !== undefined
                        ? `${Number((dev.memory_total_mib / 1024).toFixed(1))} GiB · `
                        : ""}
                      {dev.uuid}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        ) : !devicesLoading ? (
          <p className="m-0 text-mr-ink-muted">暂无可选设备。</p>
        ) : null}
      </fieldset>

      {/* Advanced Raw JSON / Text */}
      <details className="rounded-[12px] border border-mr-divider bg-white px-3.5 py-2.5">
        <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
          高级：JSON / 原文编辑
        </summary>
        <div className="mt-2.5 space-y-1.5">
          {!loading && basis && parsed.kind !== "structured" ? (
            <p className="m-0 text-mr-caution-fg">
              {parsed.kind === "invalid"
                ? "原文中的 JSON 暂时无法解析，上方选项已暂停同步，请在此修正。"
                : "当前运行条件是自由文本，请在此直接修改。"}
            </p>
          ) : null}
          <Textarea
            aria-label="运行条件内容"
            rows={10}
            maxLength={MAX_CONDITIONS_LENGTH}
            value={text}
            disabled={loading || !basis || saving}
            onChange={(e) => editText(e.currentTarget.value)}
            className="font-mono text-[12px]"
          />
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
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setConflict(false);
            setAttempt((v) => v + 1);
          }}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>读取最新运行条件并替换当前编辑</span>
        </Button>
      ) : null}

      {saved ? (
        <p role="status" className="m-0 font-medium text-mr-committed-fg">
          已保存，将用于后续新调用。
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
        {!basis && !loading ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => setAttempt((v) => v + 1)}
          >
            重新读取
          </Button>
        ) : null}
        <Button
          type="submit"
          variant="primary"
          disabled={
            !basis ||
            loading ||
            saving ||
            conflict ||
            invalidBudget ||
            !stageModelValidation.valid ||
            !text.trim() ||
            text.length > MAX_CONDITIONS_LENGTH ||
            !dirty
          }
          loading={saving}
          loadingText="正在保存…"
        >
          保存运行条件
        </Button>
      </div>
    </form>
  );
}

/* ══════════════════════════════════════════════════════════════════
   TAB 4: EXTERNAL MCP SERVICES (fetchExternalMcp / saveExternalMcp / testExternalMcpConnection)
   ══════════════════════════════════════════════════════════════════ */

type McpServiceDraft = Omit<ExternalMcpService, "connection"> & {
  savedServiceId?: string;
  transport: ExternalMcpConnection["transport"];
  command: string;
  argumentsJson: string;
  environmentJson: string;
  workingDirectory: string;
  url: string;
  headersJson: string;
};

const MCP_FAILURE_REASONS: Record<string, string> = {
  timeout: "连接超时，请检查服务是否正在运行。",
  authentication_failed: "服务拒绝认证，请检查请求头。",
  process_start_failed: "服务进程无法启动，请检查命令和工作目录。",
  invalid_protocol: "服务未返回有效的 MCP 协议响应。",
  invalid_catalog: "服务工具目录格式无效。",
  response_too_large: "服务响应超过允许大小。",
  unreachable: "无法连接服务，请检查地址或启动配置。",
};

function toMcpDraft(svc: ExternalMcpService, persisted = true): McpServiceDraft {
  const c = svc.connection;
  return {
    service_id: svc.service_id,
    ...(persisted ? { savedServiceId: svc.service_id } : {}),
    name: svc.name,
    allowed_root_kinds: [...svc.allowed_root_kinds],
    research_instructions: svc.research_instructions,
    transport: c.transport,
    command: c.transport === "stdio" ? c.command : "",
    argumentsJson: JSON.stringify(
      c.transport === "stdio" ? c.arguments : [],
      null,
      2,
    ),
    environmentJson: JSON.stringify(
      c.transport === "stdio" ? c.environment : {},
      null,
      2,
    ),
    workingDirectory: c.transport === "stdio" ? c.working_directory ?? "" : "",
    url: c.transport === "streamable_http" ? c.url : "",
    headersJson: JSON.stringify(
      c.transport === "streamable_http" ? c.headers : {},
      null,
      2,
    ),
  };
}

function parseJsonStringObj(raw: string, label: string): Record<string, string> {
  const val: unknown = JSON.parse(raw);
  if (
    !val ||
    typeof val !== "object" ||
    Array.isArray(val) ||
    Object.values(val).some((v) => typeof v !== "string")
  ) {
    throw new Error(`${label}必须是 JSON 字符串对象。`);
  }
  return val as Record<string, string>;
}

function buildMcpConnection(draft: McpServiceDraft): ExternalMcpConnection {
  if (draft.transport === "streamable_http") {
    return {
      transport: "streamable_http",
      url: draft.url,
      headers: parseJsonStringObj(draft.headersJson, "请求头"),
    };
  }
  const parsedArgs: unknown = JSON.parse(draft.argumentsJson);
  if (
    !Array.isArray(parsedArgs) ||
    parsedArgs.some((v) => typeof v !== "string")
  ) {
    throw new Error("启动参数必须是 JSON 字符串数组。");
  }
  return {
    transport: "stdio",
    command: draft.command,
    arguments: parsedArgs,
    environment: parseJsonStringObj(draft.environmentJson, "环境变量"),
    ...(draft.workingDirectory.trim()
      ? { working_directory: draft.workingDirectory.trim() }
      : {}),
  };
}

function ExternalMcpTab({ onToast }: { onToast: ToastHandler }) {
  const [basis, setBasis] = React.useState<ExternalMcpConfiguration | null>(null);
  const [services, setServices] = React.useState<McpServiceDraft[]>([]);
  const [attempt, setAttempt] = React.useState(0);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState(false);
  const [testingIdx, setTestingIdx] = React.useState<number | null>(null);
  const [testResult, setTestResult] = React.useState<{
    index: number;
    ok: boolean;
    text: string;
  } | null>(null);
  const [conflict, setConflict] = React.useState(false);
  const [saved, setSaved] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    const controller = new AbortController();
    let current = true;
    setLoading(true);
    setError(null);
    void fetchExternalMcp(controller.signal)
      .then((cfg) => {
        if (!current) return;
        setBasis(cfg);
        setServices(cfg.services.map((s) => toMcpDraft(s, true)));
        setConflict(false);
        setSaved(false);
        setTestResult(null);
      })
      .catch(() => {
        if (current && !controller.signal.aborted) {
          setError("外部 MCP 配置读取失败，请重试。");
        }
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
      controller.abort();
    };
  }, [attempt]);

  const disabled = loading || !basis || busy;

  const editService = (idx: number, patch: Partial<McpServiceDraft>) => {
    setServices((prev) =>
      prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)),
    );
    setSaved(false);
    setTestResult(null);
  };

  const addService = () => {
    if (!basis) return;
    let id = 1;
    while (services.some((s) => s.service_id === `service_${id}`)) id += 1;
    setServices((prev) => [
      ...prev,
      toMcpDraft(
        {
          service_id: `service_${id}`,
          name: "",
          connection: {
            transport: "stdio",
            command: "",
            arguments: [],
            environment: {},
          },
          allowed_root_kinds: [...basis.root_kinds],
          research_instructions: "",
        },
        false,
      ),
    ]);
    setSaved(false);
    setTestResult(null);
  };

  const handleTest = async (idx: number) => {
    const target = services[idx];
    if (!target) return;
    setBusy(true);
    setTestingIdx(idx);
    setTestResult(null);
    setError(null);
    try {
      const savedId =
        target.savedServiceId && target.savedServiceId === target.service_id
          ? target.savedServiceId
          : undefined;
      const res = await testExternalMcpConnection(
        buildMcpConnection(target),
        savedId,
      );
      setTestResult({
        index: idx,
        ok: res.status === "ready",
        text:
          res.status === "ready"
            ? `连接成功：${res.server_name ?? target.name}，发现 ${res.tool_count ?? 0} 个工具（未执行业务操作）。`
            : MCP_FAILURE_REASONS[res.reason_code ?? ""] ??
              `连接失败（${res.reason_code ?? "unknown"}）。`,
      });
    } catch (caught) {
      setTestResult({
        index: idx,
        ok: false,
        text:
          caught instanceof SyntaxError
            ? "JSON 配置无法解析，请检查后重试。"
            : caught instanceof ProductError
              ? `连接配置无效或服务暂不可用（${caught.code}）。`
              : caught instanceof Error
                ? caught.message
                : "连接测试失败。",
      });
    } finally {
      setBusy(false);
      setTestingIdx(null);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!basis || busy || conflict) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const payload: ExternalMcpService[] = services.map((s) => ({
        service_id: s.service_id,
        name: s.name,
        connection: buildMcpConnection(s),
        allowed_root_kinds: s.allowed_root_kinds,
        research_instructions: s.research_instructions,
      }));
      const updated = await saveExternalMcp(payload, basis.revision);
      setBasis(updated);
      setServices(updated.services.map((s) => toMcpDraft(s, true)));
      setSaved(true);
      onToast("外部 MCP 服务配置已保存。", "committed");
    } catch (caught) {
      const stale =
        caught instanceof ProductError &&
        caught.code === "external_mcp_config_stale";
      setConflict(stale);
      setError(
        stale
          ? "外部 MCP 配置已变化。当前编辑已保留，请核对最新版本后继续。"
          : caught instanceof SyntaxError
            ? "JSON 配置无法解析，当前编辑已保留。"
            : caught instanceof Error
              ? caught.message
              : "保存失败，请检查配置。",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={(e) => void handleSave(e)}
      aria-label="外部 MCP 服务"
      className="space-y-4 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
            外部 MCP 服务
          </h3>
          <p className="m-0 mt-0.5 text-mr-ink-muted">
            服务于整个系统的研究 Agent，按已选阶段类型授权；保存后用于后续新操作。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={disabled || services.length >= 32}
          onClick={addService}
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>添加服务</span>
        </Button>
      </div>

      {loading ? (
        <p role="status" className="m-0 text-mr-ink-muted">
          正在读取外部 MCP 配置…
        </p>
      ) : null}

      {!loading && basis && services.length === 0 ? (
        <div className="rounded-[14px] border border-mr-divider bg-white p-5 text-center text-mr-ink-muted">
          尚未配置外部 MCP 服务，点击右上角「添加服务」登记新的 stdio 或 Streamable HTTP 工具。
        </div>
      ) : null}

      {services.map((svc, idx) => (
        <fieldset
          key={idx}
          disabled={disabled}
          className="m-0 rounded-[14px] border border-mr-border bg-white p-4 space-y-3"
        >
          <legend className="px-1 font-semibold text-[13px] text-mr-ink">
            {svc.name || `服务 ${idx + 1}`}
          </legend>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">服务标识</span>
              <Input
                aria-label="服务标识"
                value={svc.service_id}
                maxLength={32}
                required
                pattern="[a-z][a-z0-9_\-]{0,31}"
                onChange={(e) =>
                  editService(idx, { service_id: e.currentTarget.value })
                }
                className="font-mono"
              />
            </label>
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">服务名称</span>
              <Input
                aria-label="服务名称"
                value={svc.name}
                maxLength={200}
                required
                onChange={(e) =>
                  editService(idx, { name: e.currentTarget.value })
                }
              />
            </label>
            <label className="block space-y-1">
              <span className="font-medium text-mr-ink-secondary">连接方式</span>
              <select
                aria-label="连接方式"
                value={svc.transport}
                onChange={(e) =>
                  editService(idx, {
                    transport: e.currentTarget
                      .value as McpServiceDraft["transport"],
                  })
                }
                className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
              >
                <option value="stdio">本机进程（stdio）</option>
                <option value="streamable_http">Streamable HTTP</option>
              </select>
            </label>
          </div>

          {svc.transport === "stdio" ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  启动命令
                </span>
                <Input
                  aria-label="启动命令"
                  value={svc.command}
                  required
                  onChange={(e) =>
                    editService(idx, { command: e.currentTarget.value })
                  }
                  className="font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  工作目录（可选）
                </span>
                <Input
                  aria-label="工作目录"
                  value={svc.workingDirectory}
                  onChange={(e) =>
                    editService(idx, {
                      workingDirectory: e.currentTarget.value,
                    })
                  }
                  className="font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  启动参数（JSON 字符串数组）
                </span>
                <Textarea
                  aria-label="启动参数"
                  rows={2}
                  value={svc.argumentsJson}
                  onChange={(e) =>
                    editService(idx, { argumentsJson: e.currentTarget.value })
                  }
                  className="font-mono text-[12px]"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  环境变量（JSON 字符串对象）
                </span>
                <Textarea
                  aria-label="环境变量"
                  rows={2}
                  value={svc.environmentJson}
                  onChange={(e) =>
                    editService(idx, {
                      environmentJson: e.currentTarget.value,
                    })
                  }
                  className="font-mono text-[12px]"
                />
              </label>
            </div>
          ) : (
            <div className="space-y-2.5">
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  服务地址 URL
                </span>
                <Input
                  aria-label="服务地址"
                  type="url"
                  required
                  value={svc.url}
                  onChange={(e) =>
                    editService(idx, { url: e.currentTarget.value })
                  }
                  className="font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-mr-ink-secondary">
                  请求头（JSON 字符串对象）
                </span>
                <Textarea
                  aria-label="请求头"
                  rows={2}
                  value={svc.headersJson}
                  onChange={(e) =>
                    editService(idx, { headersJson: e.currentTarget.value })
                  }
                  className="font-mono text-[12px]"
                />
              </label>
            </div>
          )}

          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium text-mr-ink-secondary">
                允许使用此服务的 Root 类型
              </span>
              <div className="flex gap-1.5">
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-[12px]"
                  onClick={() =>
                    editService(idx, {
                      allowed_root_kinds: [...(basis?.root_kinds ?? [])],
                    })
                  }
                >
                  全选
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-[12px]"
                  onClick={() => editService(idx, { allowed_root_kinds: [] })}
                >
                  清空
                </Button>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              {(basis?.root_kinds ?? []).map((kind) => {
                const on = svc.allowed_root_kinds.includes(kind);
                return (
                  <label
                    key={kind}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-[8px] border px-2.5 py-1 cursor-pointer",
                      on
                        ? "border-mr-accent bg-mr-accent-soft/45 text-mr-accent-fg-soft font-semibold"
                        : "border-mr-divider bg-mr-surface-subtle text-mr-ink-secondary",
                    )}
                  >
                    <input
                      type="checkbox"
                      aria-label={kind}
                      checked={on}
                      onChange={(e) =>
                        editService(idx, {
                          allowed_root_kinds: e.currentTarget.checked
                            ? [...svc.allowed_root_kinds, kind]
                            : svc.allowed_root_kinds.filter((k) => k !== kind),
                        })
                      }
                      className="h-3.5 w-3.5 accent-[#5349D6]"
                    />
                    <span>
                      {kind === "deepfetch"
                        ? "DeepFetch"
                        : kind.charAt(0).toUpperCase() + kind.slice(1)}
                    </span>
                  </label>
                );
              })}
            </div>
          </div>

          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              研究使用说明（可选）
            </span>
            <Textarea
              aria-label="研究使用说明"
              rows={2}
              maxLength={24_000}
              value={svc.research_instructions}
              onChange={(e) =>
                editService(idx, {
                  research_instructions: e.currentTarget.value,
                })
              }
              placeholder="说明可用工具与研究用途。"
            />
          </label>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-mr-divider">
            <Button
              variant="outline"
              size="sm"
              loading={testingIdx === idx}
              loadingText="正在测试连接…"
              onClick={() => void handleTest(idx)}
            >
              测试连接
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="text-mr-blocker-fg hover:bg-mr-blocker-bg"
              onClick={() => {
                setServices((prev) => prev.filter((_, i) => i !== idx));
                setSaved(false);
                setTestResult(null);
              }}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>删除服务</span>
            </Button>
          </div>

          {testResult?.index === idx ? (
            <div
              role="status"
              className={cn(
                "rounded-[9px] border px-3 py-2",
                testResult.ok
                  ? "border-mr-committed-border bg-mr-committed-bg text-mr-committed-fg"
                  : "border-mr-blocker-border bg-mr-blocker-bg text-mr-blocker-fg",
              )}
            >
              {testResult.text}
            </div>
          ) : null}
        </fieldset>
      ))}

      {error ? (
        <div
          role="alert"
          className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
        >
          {error}
        </div>
      ) : null}

      {conflict ? (
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => {
            setConflict(false);
            setAttempt((v) => v + 1);
          }}
        >
          读取最新外部 MCP 并替换当前编辑
        </Button>
      ) : null}

      {saved ? (
        <p role="status" className="m-0 font-medium text-mr-committed-fg">
          外部 MCP 配置已保存，将用于后续新操作。
        </p>
      ) : null}

      <div className="flex justify-end gap-2">
        {!loading && !basis ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => setAttempt((v) => v + 1)}
          >
            重新读取外部 MCP
          </Button>
        ) : null}
        <Button
          type="submit"
          variant="primary"
          disabled={disabled || conflict}
          loading={busy && testingIdx === null}
          loadingText="正在保存…"
        >
          保存外部 MCP
        </Button>
      </div>
    </form>
  );
}

/* ══════════════════════════════════════════════════════════════════
   TAB 5: RESEARCH CONTROL (pause/resume) & TELEMETRY AUTHORIZATION
   ══════════════════════════════════════════════════════════════════ */

const CONTROL_ACTION_LABELS: Record<ResearchControlAction, string> = {
  pause: "暂停当前研究",
  resume: "继续当前研究",
  normal_switch: "安全切换问题",
  forced_switch: "强制切换问题",
  cancel: "取消本轮研究",
  abandon: "放弃本轮研究",
  prune: "剪裁问题分支",
  restore: "恢复已剪裁问题",
};

function ResearchControlAndTelemetryTab({
  data,
  onToast,
}: {
  data: WorkbenchData;
  onToast: ToastHandler;
}) {
  const control: ResearchControlProjection | undefined =
    data.snapshot?.research_control;
  const foreground = control?.status === "ready" ? control.foreground : null;
  const commands = data.snapshot?.human_collaboration?.commands.items ?? [];
  const authorizations =
    data.snapshot?.human_collaboration?.commands.authorizations ?? [];

  // Pause / Resume quick command state
  const [quickCmd, setQuickCmd] = React.useState<HumanCommand | null>(null);
  const [quickBusy, setQuickBusy] = React.useState<"preview" | "execute" | null>(
    null,
  );
  const [quickError, setQuickError] = React.useState<string | null>(null);

  const quickAction: "pause" | "resume" | null =
    foreground?.status === "active"
      ? "pause"
      : foreground?.status === "suspended"
        ? "resume"
        : null;

  const foregroundKey = foreground
    ? `${foreground.quest_ref}:${foreground.cycle_ref}:${foreground.question_ref}:${foreground.epoch}:${foreground.status}`
    : "";

  React.useEffect(() => {
    setQuickCmd(null);
    setQuickError(null);
  }, [foregroundKey]);

  const handlePrepareQuickControl = async () => {
    if (!foreground || !quickAction || quickBusy) return;
    setQuickBusy("preview");
    setQuickError(null);
    try {
      const draftCmd = await createHumanCommand(`quest:${foreground.quest_ref}`, {
        command_kind: "research_control",
        payload: {
          action: quickAction,
          target: {
            quest_ref: foreground.quest_ref,
            cycle_ref: foreground.cycle_ref,
            question_ref: foreground.question_ref,
            epoch: foreground.epoch,
            target_scope: "cycle",
          },
          reason: "operator_requested",
        },
      });
      const previewed = await previewHumanCommand(draftCmd);
      setQuickCmd(previewed);
      void data.refreshAll();
    } catch (caught) {
      setQuickError(
        caught instanceof Error ? caught.message : "准备研究控制预览失败。",
      );
    } finally {
      setQuickBusy(null);
    }
  };

  const handleConfirmExecuteQuickControl = async () => {
    if (!quickCmd || quickBusy) return;
    setQuickBusy("execute");
    setQuickError(null);
    try {
      let cmd = quickCmd;
      if (!cmd.confirmation_receipt) {
        cmd = await confirmHumanCommand(cmd);
        setQuickCmd(cmd);
      }
      await executeHumanCommand(cmd);
      setQuickCmd(null);
      onToast(
        quickAction === "pause" ? "研究已暂停。" : "研究已继续推进。",
        "committed",
      );
      void data.refreshAll();
    } catch (caught) {
      setQuickError(
        caught instanceof Error ? caught.message : "执行研究控制失败。",
      );
    } finally {
      setQuickBusy(null);
    }
  };

  // Telemetry opt-in authorization
  const currentTelemetryAuth = authorizations
    .filter(
      (a) =>
        a.scope_ref === "runtime:telemetry" &&
        a.capability === "opentelemetry_export" &&
        a.is_current !== false,
    )
    .reduce<HumanCapabilityAuthorization | null>(
      (latest, item) =>
        !latest || item.created_at >= latest.created_at ? item : latest,
      null,
    );

  const reqScope =
    currentTelemetryAuth?.requirement &&
    typeof currentTelemetryAuth.requirement.scope === "object" &&
    currentTelemetryAuth.requirement.scope !== null
      ? (currentTelemetryAuth.requirement.scope as Record<string, unknown>)
      : null;
  const authorizedEndpoint =
    typeof reqScope?.endpoint === "string" ? reqScope.endpoint : "";
  const telemetryActive =
    currentTelemetryAuth?.decision === "granted" &&
    currentTelemetryAuth.effective_decision !== "revoked";

  const [endpoint, setEndpoint] = React.useState(authorizedEndpoint);
  const [telemetryBusy, setTelemetryBusy] = React.useState<
    "prepare" | "authorize" | null
  >(null);
  const [telemetryError, setTelemetryError] = React.useState<string | null>(null);
  const [pendingTelemetryCmd, setPendingTelemetryCmd] =
    React.useState<HumanCommand | null>(null);

  React.useEffect(() => {
    setEndpoint(authorizedEndpoint);
  }, [authorizedEndpoint]);

  const projectedPendingTelemetry = React.useMemo(
    () =>
      commands.find(
        (c) =>
          c.scope_ref === "runtime:telemetry" &&
          c.draft.command_kind === "capability_authorization" &&
          !c.executed &&
          c.status !== "cancelled" &&
          !authorizations.some(
            (a) =>
              a.confirmation_receipt_ref ===
              c.confirmation_receipt?.receipt_ref,
          ),
      ) ?? null,
    [commands, authorizations],
  );

  const activeTelemetryCmd = pendingTelemetryCmd ?? projectedPendingTelemetry;

  const frozenTelemetryEndpoint = React.useMemo(() => {
    if (!activeTelemetryCmd) return "";
    if (activeTelemetryCmd.draft.command_kind === "capability_authorization") {
      const scope = activeTelemetryCmd.draft.payload.scope;
      if (scope && typeof scope.endpoint === "string" && scope.endpoint.trim()) {
        return scope.endpoint.trim();
      }
    }
    for (const owner of activeTelemetryCmd.impact_preview?.owner_previews ?? []) {
      const assertion = owner.target_assertion;
      if (
        assertion &&
        typeof assertion.endpoint === "string" &&
        assertion.endpoint.trim()
      ) {
        return assertion.endpoint.trim();
      }
      const assertionScope =
        assertion && typeof assertion.scope === "object" && assertion.scope !== null
          ? (assertion.scope as Record<string, unknown>)
          : null;
      if (
        assertionScope &&
        typeof assertionScope.endpoint === "string" &&
        assertionScope.endpoint.trim()
      ) {
        return assertionScope.endpoint.trim();
      }
    }
    return "";
  }, [activeTelemetryCmd]);

  const frozenTelemetryAction = React.useMemo<"enable" | "revoke" | null>(() => {
    if (!activeTelemetryCmd) return null;
    if (activeTelemetryCmd.draft.command_kind === "capability_authorization") {
      if (activeTelemetryCmd.draft.payload.decision === "revoked") return "revoke";
      if (activeTelemetryCmd.draft.payload.decision === "granted") return "enable";
    }
    for (const owner of activeTelemetryCmd.impact_preview?.owner_previews ?? []) {
      const decision = owner.target_assertion?.decision;
      if (decision === "revoked") return "revoke";
      if (decision === "granted") return "enable";
    }
    return null;
  }, [activeTelemetryCmd]);

  const telemetryEndpointMismatch = Boolean(
    activeTelemetryCmd &&
      !telemetryActive &&
      (!frozenTelemetryEndpoint || endpoint.trim() !== frozenTelemetryEndpoint),
  );

  const handleStartTelemetryCommand = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetEndpoint = (
      telemetryActive ? authorizedEndpoint : endpoint
    ).trim();
    if (!targetEndpoint || telemetryBusy !== null) return;
    setTelemetryBusy("prepare");
    setTelemetryError(null);
    try {
      const created = await createHumanCommand("runtime:telemetry", {
        command_kind: "capability_authorization",
        payload: {
          capability: "opentelemetry_export",
          decision: telemetryActive ? "revoked" : "granted",
          scope: {
            schema_ref: "meta-research/opentelemetry-export-scope/v1",
            provider: "otlp_http",
            endpoint: targetEndpoint,
            credential_ref: null,
          },
        },
      });
      const previewed = await previewHumanCommand(created);
      setPendingTelemetryCmd(previewed);
      void data.refreshAll();
    } catch (caught) {
      setTelemetryError(
        caught instanceof Error ? caught.message : "建立遥测授权草案失败。",
      );
    } finally {
      setTelemetryBusy(null);
    }
  };

  const handleConfirmAuthorizeTelemetry = async () => {
    if (
      !activeTelemetryCmd ||
      telemetryBusy !== null ||
      telemetryEndpointMismatch
    ) {
      return;
    }
    setTelemetryBusy("authorize");
    setTelemetryError(null);
    try {
      let cmd = activeTelemetryCmd;
      if (
        !cmd.impact_preview ||
        cmd.impact_preview.status !== "current" ||
        cmd.impact_preview.draft_revision !== cmd.draft_revision
      ) {
        cmd = await previewHumanCommand(cmd);
      }
      if (!cmd.confirmation_receipt) {
        cmd = await confirmHumanCommand(cmd);
      }
      await authorizeHumanCommand(cmd);
      setPendingTelemetryCmd(null);
      onToast("遥测导出授权状态已更新。", "committed");
      void data.refreshAll();
    } catch (caught) {
      setTelemetryError(
        caught instanceof Error ? caught.message : "签发遥测授权失败。",
      );
    } finally {
      setTelemetryBusy(null);
    }
  };

  return (
    <div className="space-y-4 text-[12px]">
      <div>
        <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
          研究控制与遥测授权
        </h3>
        <p className="m-0 mt-0.5 text-mr-ink-muted">
          所有研究控制与遥测导出均走严格的「草案 → 影响预览 → 人类确认 → 执行/授权」流程。
        </p>
      </div>

      {/* Research Control Pause / Resume */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-semibold text-[13px] text-mr-ink">
            当前研究进程控制
          </div>
          {foreground ? (
            <Badge
              tone={foreground.status === "suspended" ? "caution" : "committed"}
            >
              {foreground.stage} · {foreground.status} · Epoch {foreground.epoch}
            </Badge>
          ) : (
            <Badge tone="neutral">无活跃前台轮次</Badge>
          )}
        </div>

        {foreground ? (
          <>
            <p className="m-0 text-mr-ink-secondary">
              当前工作问题：{foreground.question_ref} · 轮次：{foreground.cycle_ref} ·
              托管运行数：{control?.managed_runs.length ?? 0}。
            </p>

            {quickAction && control?.actions.includes(quickAction) ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant={quickAction === "pause" ? "caution" : "primary"}
                    size="sm"
                    disabled={
                      quickBusy !== null ||
                      Boolean(foreground.pending_operation_ref)
                    }
                    loading={quickBusy === "preview"}
                    loadingText="正在核对影响预览…"
                    onClick={() => void handlePrepareQuickControl()}
                  >
                    {quickAction === "pause" ? (
                      <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{CONTROL_ACTION_LABELS[quickAction]}</span>
                  </Button>
                  {foreground.pending_operation_ref ? (
                    <span className="text-mr-ink-muted">
                      已有进行中的控制操作，请等待其收敛。
                    </span>
                  ) : null}
                </div>

                {quickCmd?.impact_preview ? (
                  <div className="rounded-[11px] border border-mr-caution-border bg-mr-caution-bg/50 p-3 space-y-2">
                    <div className="font-semibold text-mr-ink">
                      确认{quickAction === "pause" ? "暂停" : "继续"}当前研究？
                    </div>
                    {quickCmd.impact_preview.owner_previews.map((owner) => (
                      <div
                        key={owner.digest}
                        className="rounded-[8px] bg-white p-2.5 space-y-1"
                      >
                        <div className="font-mono text-mr-ink-muted">
                          {owner.source_owner}
                        </div>
                        <div>
                          <strong>会发生：</strong>
                          {owner.will_happen.join("；") || "无"}
                        </div>
                        <div>
                          <strong>不会发生：</strong>
                          {owner.will_not_happen.join("；") || "无"}
                        </div>
                      </div>
                    ))}
                    <div className="flex items-center gap-2">
                      <Button
                        variant="caution"
                        size="sm"
                        loading={quickBusy === "execute"}
                        loadingText="正在执行…"
                        onClick={() => void handleConfirmExecuteQuickControl()}
                      >
                        确认并{quickAction === "pause" ? "暂停" : "继续"}研究
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={quickBusy !== null}
                        onClick={() => setQuickCmd(null)}
                      >
                        取消
                      </Button>
                    </div>
                  </div>
                ) : null}
              </div>
            ) : (
              <p className="m-0 text-mr-ink-muted">
                当前前台状态暂不支持快捷暂停/继续操作。
              </p>
            )}
          </>
        ) : (
          <p className="m-0 text-mr-ink-muted">
            当前没有运行中的前台研究轮次，启动 Quest 后可在此进行暂停或继续控制。
          </p>
        )}

        {quickError ? (
          <p role="alert" className="m-0 text-mr-blocker-fg">
            {quickError}
          </p>
        ) : null}
      </section>

      {/* OpenTelemetry Opt-In Authorization */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex items-center gap-1.5 font-semibold text-[13px] text-mr-ink">
            <Radio className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <span>OpenTelemetry 导出授权（默认仅本地）</span>
          </div>
          <Badge tone={telemetryActive ? "committed" : "neutral"}>
            {telemetryActive ? "已授权导出" : "仅本地留存"}
          </Badge>
        </div>

        <p className="m-0 text-mr-ink-secondary leading-[1.55]">
          本地持久事实始终保留；开启后仅向你指定的 OTLP/HTTP 地址发送脱敏白名单事件。
        </p>

        <form
          onSubmit={(e) => void handleStartTelemetryCommand(e)}
          className="space-y-2.5"
        >
          <label className="block space-y-1">
            <span className="font-medium text-mr-ink-secondary">
              OTLP/HTTP Endpoint
            </span>
            <Input
              aria-label="OpenTelemetry OTLP HTTP endpoint"
              type="url"
              required
              disabled={telemetryActive || telemetryBusy !== null}
              placeholder="http://127.0.0.1:4318/v1/logs"
              value={telemetryActive ? authorizedEndpoint : endpoint}
              onChange={(e) => setEndpoint(e.target.value)}
              className="font-mono"
            />
          </label>
          <Button
            type="submit"
            variant={telemetryActive ? "outline" : "primary"}
            size="sm"
            disabled={
              telemetryBusy !== null ||
              !(telemetryActive ? authorizedEndpoint : endpoint).trim()
            }
            loading={telemetryBusy === "prepare"}
            loadingText="正在生成影响预览…"
          >
            {telemetryActive ? "准备撤销遥测导出授权" : "准备开启遥测导出授权"}
          </Button>
        </form>

        {activeTelemetryCmd ? (
          <div className="rounded-[11px] border border-mr-accent-border bg-mr-accent-soft/35 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-semibold text-mr-ink">
                待确认遥测授权草案（r{activeTelemetryCmd.draft_revision}）
              </div>
              {frozenTelemetryAction ? (
                <Badge
                  tone={frozenTelemetryAction === "revoke" ? "caution" : "accent"}
                >
                  {frozenTelemetryAction === "revoke"
                    ? "撤销导出授权"
                    : "开启导出授权"}
                </Badge>
              ) : null}
            </div>
            <div className="rounded-[8px] border border-mr-divider bg-white p-2.5 space-y-1">
              <div>
                <strong>签发动作：</strong>
                {frozenTelemetryAction === "revoke"
                  ? "撤销遥测导出授权（恢复仅本地留存）"
                  : frozenTelemetryAction === "enable"
                    ? "开启遥测导出授权"
                    : "更新遥测导出授权"}
              </div>
              <div className="break-all">
                <strong>草案绑定地址：</strong>
                <span className="font-mono text-mr-ink">
                  {frozenTelemetryEndpoint || "未指定"}
                </span>
              </div>
            </div>
            {telemetryEndpointMismatch ? (
              <div
                role="alert"
                className="rounded-[8px] border border-mr-caution-border bg-mr-caution-bg/70 px-2.5 py-2 text-mr-caution-fg font-medium"
              >
                当前输入的 Endpoint 与草案绑定地址不一致；请先点击「准备开启遥测导出授权」为新地址生成预览，再确认签发。
              </div>
            ) : null}
            {activeTelemetryCmd.impact_preview?.owner_previews.map((owner) => (
              <div
                key={owner.digest}
                className="rounded-[8px] bg-white p-2.5 space-y-1"
              >
                <div>
                  <strong>会发生：</strong>
                  {owner.will_happen.join("；") || "无"}
                </div>
                <div>
                  <strong>不会发生：</strong>
                  {owner.will_not_happen.join("；") || "无"}
                </div>
              </div>
            ))}
            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                size="sm"
                disabled={telemetryBusy !== null || telemetryEndpointMismatch}
                loading={telemetryBusy === "authorize"}
                loadingText="正在确认并签发授权…"
                onClick={() => void handleConfirmAuthorizeTelemetry()}
              >
                确认预览并签发授权
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={telemetryBusy !== null}
                onClick={() => setPendingTelemetryCmd(null)}
              >
                暂不确认
              </Button>
            </div>
          </div>
        ) : null}

        {telemetryError ? (
          <p role="alert" className="m-0 text-mr-blocker-fg">
            {telemetryError}
          </p>
        ) : null}
      </section>
    </div>
  );
}

/* ══════════════════════════════════════════════════════════════════
   TAB 6: PREFERENCES (output_language, codex_fast_mode, stillMotion)
   ══════════════════════════════════════════════════════════════════ */

function PreferencesTab({
  data,
  stillMotion,
  onToggleStillMotion,
}: {
  data: WorkbenchData;
  stillMotion: boolean;
  onToggleStillMotion: () => void;
}) {
  const outputLanguage = data.preferences.output_language;
  const codexFastMode = Boolean(data.preferences.codex_fast_mode);
  const saving = data.preferencesSaving;

  return (
    <div className="space-y-4 text-[12px]">
      <div>
        <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
          界面与系统偏好
        </h3>
        <p className="m-0 mt-0.5 text-mr-ink-muted">
          所有偏好立即持久化，应用于后续研究输出与本地工作台渲染。
        </p>
      </div>

      {/* Output Language */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="font-semibold text-[13px] text-mr-ink">
              研究输出语言
            </div>
            <p className="m-0 mt-0.5 text-mr-ink-muted">
              控制研究报告、阶段总结与助手回复的默认自然语言（专业术语与代码保持原样）。
            </p>
          </div>
          {saving ? (
            <Loader2
              className="h-4 w-4 animate-spin text-mr-accent-fg-soft"
              aria-hidden="true"
            />
          ) : null}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {(
            [
              { value: "zh", title: "中文（简体）", desc: "默认推荐，中文讲解与科研总结" },
              { value: "en", title: "English", desc: "Outputs and research summaries in English" },
            ] as const
          ).map((opt) => {
            const selected = outputLanguage === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                aria-pressed={selected}
                disabled={saving}
                onClick={() =>
                  void data.updatePreferences({ output_language: opt.value })
                }
                className={cn(
                  "flex items-center justify-between gap-2 rounded-[11px] border p-3 text-left transition-colors cursor-pointer disabled:opacity-55",
                  selected
                    ? "border-mr-accent bg-mr-accent-soft/45"
                    : "border-mr-divider bg-mr-surface-subtle/50 hover:bg-white",
                )}
              >
                <div>
                  <div className="font-semibold text-[13px] text-mr-ink">
                    {opt.title}
                  </div>
                  <div className="text-mr-ink-muted">{opt.desc}</div>
                </div>
                {selected ? (
                  <CheckCircle2
                    className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                    aria-hidden="true"
                  />
                ) : null}
              </button>
            );
          })}
        </div>
      </section>

      {/* Codex Fast Mode */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4">
        <div className="flex items-center justify-between gap-4">
          <div className="flex items-start gap-2.5 min-w-0">
            <Zap
              className="h-4 w-4 mt-0.5 text-mr-accent-fg-soft shrink-0"
              aria-hidden="true"
            />
            <div>
              <div className="font-semibold text-[13px] text-mr-ink">
                Codex Fast 快速通道
              </div>
              <p className="m-0 mt-0.5 text-mr-ink-muted">
                对所有根阶段新轮次生效，可实时切换，不影响正在进行的调用。
              </p>
            </div>
          </div>
          <Switch
            aria-label="切换 Codex Fast 快速通道"
            checked={codexFastMode}
            disabled={saving}
            onCheckedChange={(checked) =>
              void data.updatePreferences({ codex_fast_mode: checked })
            }
          />
        </div>
      </section>

      {/* Still Motion Mode */}
      <section className="rounded-[14px] border border-mr-border bg-white p-4">
        <div className="flex items-center justify-between gap-4">
          <div className="flex items-start gap-2.5 min-w-0">
            {stillMotion ? (
              <Snowflake
                className="h-4 w-4 mt-0.5 text-mr-accent-fg-soft shrink-0"
                aria-hidden="true"
              />
            ) : (
              <Sparkles
                className="h-4 w-4 mt-0.5 text-mr-accent-fg-soft shrink-0"
                aria-hidden="true"
              />
            )}
            <div>
              <div className="font-semibold text-[13px] text-mr-ink">
                静止画面模式
              </div>
              <p className="m-0 mt-0.5 text-mr-ink-muted">
                关闭呼吸脉冲、流式进度条动画与过渡动效，适合长时间专注阅读或低功耗环境。
              </p>
            </div>
          </div>
          <Switch
            aria-label="切换静止画面模式"
            checked={stillMotion}
            onCheckedChange={() => onToggleStillMotion()}
          />
        </div>
      </section>
    </div>
  );
}
