import * as React from "react";
import {
  Archive,
  Bell,
  Check,
  ChevronDown,
  Clock,
  Eye,
  FlaskConical,
  FolderKanban,
  GitFork,
  History,
  Home,
  Layers,
  LayoutGrid,
  Pause,
  PenTool,
  Play,
  RefreshCw,
  Settings,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import {
  contrastRatio,
  formatContrastRatio,
  MR_TOKEN_CONTRAST_MATRIX,
} from "@/design-system/lib/contrast";
import { cn } from "@/design-system/lib/cn";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Checkbox,
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Input,
  ProgressBar,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
  Skeleton,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/design-system/ui";
import {
  AuthoritativeBlockCard,
  BundleDistributionBar,
  CompanionThread,
  DirectoryBreadcrumbBar,
  ExactMetricsTable,
  formatElapsedDuration,
  HighRiskAuthCard,
  HumanRequestCard,
  LibraryAssetCard,
  LiveActivityStrip,
  LivePulseBeacon,
  MetaTrace,
  QuestCompletionCard,
  RecorderSummaryNode,
  RuntimeCadenceBars,
  SpectrumStageRail,
  StageSkeletonBlock,
  SteeringComposer,
  TargetOutcomeCard,
  TechnicalDetailsFold,
  type CanonicalTargetStatus,
  type SpectrumStageItem,
  type StageKey,
  type SteeringSubmission,
  type SummaryKind,
} from "@/design-system/mr";
import type { CompanionMessage, HumanRequestItem } from "@/api";
import {
  makeCompletionFixture,
  SPECIMEN_AUTHORITATIVE_BLOCK,
  SPECIMEN_BUNDLE_SUMMARY,
  SPECIMEN_COMPANION_MESSAGES,
  SPECIMEN_DIRECTORY_TREE,
  SPECIMEN_HIGH_RISK_GENERAL_CAP_AUTH,
  SPECIMEN_HIGH_RISK_GENERAL_CAP_REQUEST,
  SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH,
  SPECIMEN_HUMAN_REQUESTS,
  SPECIMEN_IDEA_NO_VIABLE,
  SPECIMEN_IDEA_NORMAL,
  SPECIMEN_METRICS_ROWS,
  SPECIMEN_PLAN_NO_NEW_WORK,
  SPECIMEN_PLAN_NORMAL,
  SPECIMEN_REASONING_DETAIL,
  SPECIMEN_RECORDER_NODES,
  SPECIMEN_TARGETS,
} from "./fixtures";

const NAV_ITEMS = [
  { id: "sec-brand", num: "01", label: "Lumen 令牌与色盘" },
  { id: "sec-type", num: "02", label: "字号阶梯与读数" },
  { id: "sec-ui", num: "03", label: "Radix 标准原语" },
  { id: "sec-rail", num: "04", label: "光谱曲线与紧凑轨" },
  { id: "sec-recorder", num: "05", label: "记录员四层叙事" },
  { id: "sec-skeleton", num: "06", label: "四类阶段骨架块" },
  { id: "sec-target", num: "07", label: "工作项状态与分布" },
  { id: "sec-metrics", num: "08", label: "精确指标读数表" },
  { id: "sec-human", num: "09", label: "人类请求与高风险授权" },
  { id: "sec-block", num: "10", label: "权威阻塞整卡锁" },
  { id: "sec-completion", num: "11", label: "五态结题确认卡" },
  { id: "sec-companion", num: "12", label: "薰衣草助手与纠偏器" },
  { id: "sec-library", num: "13", label: "资料库与目录导航" },
  { id: "sec-tech", num: "14", label: "统一技术详情折叠" },
] as const;

type ShowcaseView = "workspace" | "home";
type WorkbenchScene = "progress" | "approval" | "archive";
type RailPreset =
  | "bundle_running"
  | "idea_running"
  | "reasoning_active"
  | "bundle_blocked"
  | "plan_skipped_bundle";

const RAIL_PRESETS: Record<
  RailPreset,
  { label: string; stages: SpectrumStageItem[]; elapsed: number }
> = {
  bundle_running: {
    label: "执行与证据推进中",
    elapsed: 1468,
    stages: [
      { stage: "idea", status: "completed", caption: "3 条候选路线已接纳" },
      { stage: "plan", status: "completed", caption: "2 个工作包已批复" },
      { stage: "bundle", status: "running", caption: "T2 正在执行第 3/5 折校准" },
      { stage: "reasoning", status: "idle" },
    ],
  },
  idea_running: {
    label: "研究思路构思中",
    elapsed: 194,
    stages: [
      { stage: "idea", status: "running", caption: "正在构思可行路线与风险" },
      { stage: "plan", status: "idle" },
      { stage: "bundle", status: "idle" },
      { stage: "reasoning", status: "idle" },
    ],
  },
  reasoning_active: {
    label: "研究判断终审中",
    elapsed: 412,
    stages: [
      { stage: "idea", status: "completed", caption: "候选路线已接纳" },
      { stage: "plan", status: "completed", caption: "工作包已核对" },
      { stage: "bundle", status: "completed", caption: "证据报告已收口" },
      { stage: "reasoning", status: "running", caption: "正在综合发现与下轮转向" },
    ],
  },
  bundle_blocked: {
    label: "执行阶段权威受阻",
    elapsed: 2810,
    stages: [
      { stage: "idea", status: "completed" },
      { stage: "plan", status: "completed" },
      { stage: "bundle", status: "blocked", caption: "触发权威阻塞，等待人工确认" },
      { stage: "reasoning", status: "idle" },
    ],
  },
  plan_skipped_bundle: {
    label: "跳过执行直达判断",
    elapsed: 85,
    stages: [
      { stage: "idea", status: "skipped", caption: "沿用原方向跳过思路" },
      { stage: "plan", status: "completed", caption: "本轮无需新增工作" },
      { stage: "bundle", status: "skipped", caption: "按计划跳过执行" },
      { stage: "reasoning", status: "active", caption: "待形成全局判断" },
    ],
  },
};

function SectionHeader({
  id,
  index,
  title,
  subtitle,
  spatialContract,
}: {
  id: string;
  index: string;
  title: string;
  subtitle: string;
  spatialContract?: string;
}) {
  return (
    <div
      id={id}
      className="scroll-mt-24 flex flex-wrap items-end justify-between gap-2 pb-3 border-b border-mr-divider"
    >
      <div className="space-y-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[12px] font-semibold text-mr-accent-fg-soft mr-tabular">
            {index}
          </span>
          <h2 className="m-0 text-[18px] leading-[1.35] font-semibold tracking-[-0.015em] text-mr-ink">
            {title}
          </h2>
        </div>
        <p className="m-0 text-[13px] leading-[1.55] text-mr-ink-secondary">{subtitle}</p>
      </div>
      {spatialContract ? (
        <span className="rounded-full border border-mr-border bg-mr-surface px-3 py-0.5 text-[12px] font-medium text-mr-ink-secondary shrink-0">
          {spatialContract}
        </span>
      ) : null}
    </div>
  );
}

/** Dev-only interactive Lumen Workspace 2.0 Design System & Dual-Layout Specimen Gallery. */
export function SpecimenApp() {
  const [stillMotion, setStillMotion] = React.useState(false);
  React.useEffect(() => {
    document.documentElement.dataset.researchMotion = stillMotion ? "still" : "enabled";
  }, [stillMotion]);

  const [tickDelta, setTickDelta] = React.useState(0);
  React.useEffect(() => {
    if (stillMotion) return;
    const timer = window.setInterval(() => setTickDelta((d) => d + 1), 1000);
    return () => window.clearInterval(timer);
  }, [stillMotion]);

  // ── Above-the-fold Real Source Layout Showcase ──
  const [showcaseView, setShowcaseView] = React.useState<ShowcaseView>("workspace");
  const [workbenchScene, setWorkbenchScene] = React.useState<WorkbenchScene>("progress");
  const [wbStage, setWbStage] = React.useState<StageKey>("bundle");
  const [wbTargetFilter, setWbTargetFilter] = React.useState<CanonicalTargetStatus | "all">("all");
  const [wbCompletionPhase, setWbCompletionPhase] = React.useState<
    "awaiting" | "verifying" | "rejected"
  >("awaiting");
  const [wbDirPath, setWbDirPath] = React.useState<string | null>(null);
  const [wbMessages, setWbMessages] = React.useState<CompanionMessage[]>(
    SPECIMEN_COMPANION_MESSAGES,
  );
  const [homeRefreshTime, setHomeRefreshTime] = React.useState("刚刚同步");

  const handleWorkbenchSteering = async (submission: SteeringSubmission) => {
    await new Promise((r) => window.setTimeout(r, 260));
    const scopeLabel = submission.scope === "question" ? "当前问题" : "整个研究";
    const matNote =
      submission.materials.length > 0
        ? `\n（附 ${submission.materials.length} 项材料${submission.hideFromAgents ? " · 暂对研究隐藏" : ""}）`
        : "";
    setWbMessages((prev) => [
      ...prev,
      {
        message_ref: `wb_u_${Date.now()}`,
        role: "user",
        status: "completed",
        content: `${submission.text || "已补充新研究材料"}${matNote}`,
      },
      {
        message_ref: `wb_a_${Date.now()}`,
        role: "assistant",
        status: "completed",
        content: `已记录你的**${scopeLabel}**指导（力度 \`${submission.strength}\`），将在下一决策节点纳入核对。`,
      },
    ]);
  };

  // ── 03 Standard UI states ──
  const [btnLoading, setBtnLoading] = React.useState(false);
  const [selectVal, setSelectVal] = React.useState("balanced");
  const [checkboxChecked, setCheckboxChecked] = React.useState(true);
  const [switchChecked, setSwitchChecked] = React.useState(true);
  const [menuNotice, setMenuNotice] = React.useState<string | null>(null);

  // ── 04 SpectrumStageRail state ──
  const [railPreset, setRailPreset] = React.useState<RailPreset>("bundle_running");
  const [selectedRailStage, setSelectedRailStage] = React.useState<StageKey>("bundle");

  // ── 05 RecorderSummaryNode state ──
  const [recorderLevel, setRecorderLevel] = React.useState<
    "question" | "cycle" | "stage" | "target"
  >("cycle");
  const [recorderVariant, setRecorderVariant] = React.useState<"card" | "inline">("card");
  const [recorderKindOverride, setRecorderKindOverride] = React.useState<SummaryKind | "default">(
    "default",
  );
  const [recorderMilestone, setRecorderMilestone] = React.useState(true);
  const [recorderReassess, setRecorderReassess] = React.useState(false);
  const [recorderStale, setRecorderStale] = React.useState(false);
  const [recorderUpdating, setRecorderUpdating] = React.useState(false);

  // ── 06 StageSkeletonBlock toggles ──
  const [ideaNoViable, setIdeaNoViable] = React.useState(false);
  const [planNoNewWork, setPlanNoNewWork] = React.useState(false);

  // ── 07 TargetOutcomeCard filter ──
  const [targetFilter, setTargetFilter] = React.useState<"all" | CanonicalTargetStatus>("all");

  // ── 08 ExactMetricsTable mode demo ──
  const [metricsWideMode, setMetricsWideMode] = React.useState(false);
  const demoMetricsRows = React.useMemo(() => {
    if (!metricsWideMode) return SPECIMEN_METRICS_ROWS;
    return SPECIMEN_METRICS_ROWS.map((row, idx) =>
      idx === 0
        ? {
            ...row,
            metrics: [
              ...row.metrics,
              { key: "latency_ms", value_text: "12.50" },
              { key: "memory_mb", value_text: "248.0" },
            ],
          }
        : row,
    );
  }, [metricsWideMode]);

  // ── 09 HumanRequest & HighRiskAuthCard state ──
  const [hrKindFilter, setHrKindFilter] = React.useState<"all" | HumanRequestItem["kind"]>("all");
  const [authMode, setAuthMode] = React.useState<"single_target" | "general">("single_target");

  // ── 10 AuthoritativeBlockCard live simulation ──
  const [blockSimulate409, setBlockSimulate409] = React.useState(false);
  const [blockCallCount, setBlockCallCount] = React.useState(0);

  // ── 11 QuestCompletionCard 5-phase switcher ──
  const [completionVariant, setCompletionVariant] = React.useState<
    "awaiting" | "awaiting_pending_guidance" | "verifying" | "ended" | "rejected" | "stale"
  >("awaiting");
  const [completionNotice, setCompletionNotice] = React.useState<string | null>(null);

  // ── 12 CompanionThread live state & sidebar width frame ──
  const [companionMode, setCompanionMode] = React.useState<"ready" | "streaming" | "failed">(
    "ready",
  );
  const [companionFrameWidth, setCompanionFrameWidth] = React.useState<"sidebar" | "drawer">(
    "sidebar",
  );
  const companionMessages: CompanionMessage[] = React.useMemo(() => {
    if (companionMode === "ready") return SPECIMEN_COMPANION_MESSAGES;
    if (companionMode === "streaming") {
      return [
        ...SPECIMEN_COMPANION_MESSAGES,
        {
          message_ref: "msg_02:user",
          role: "user",
          status: "completed",
          content: "如果把第 3 轮的重点改成轻量测试时校准，你建议先做哪组对照？",
        },
        {
          message_ref: "msg_02:assistant",
          role: "assistant",
          status: "running",
          content:
            "正在结合第 2 轮已接纳基线（`0.7840`）整理第 3 轮对照设计：\n\n1. 先固定四频段分位归一化作为基准输入……",
        },
      ];
    }
    return [
      ...SPECIMEN_COMPANION_MESSAGES,
      {
        message_ref: "msg_03:assistant",
        role: "assistant",
        status: "failed",
        content: "",
        reason: { code: "provider_temporarily_unavailable" },
      },
    ];
  }, [companionMode]);

  // ── 13 DirectoryBreadcrumbBar interactive path ──
  const [dirPath, setDirPath] = React.useState<string | null>(null);
  const [selectedFileNotice, setSelectedFileNotice] = React.useState<string | null>(null);
  const currentDirData = SPECIMEN_DIRECTORY_TREE[dirPath ?? ""] ?? SPECIMEN_DIRECTORY_TREE[""];
  const wbDirData = SPECIMEN_DIRECTORY_TREE[wbDirPath ?? ""] ?? SPECIMEN_DIRECTORY_TREE[""];

  const activeRecorder = React.useMemo(() => {
    const base = SPECIMEN_RECORDER_NODES[recorderLevel];
    return {
      title: base.title,
      node: {
        ...base.node,
        summary_kind:
          recorderKindOverride === "default" ? base.node.summary_kind : recorderKindOverride,
        milestone: recorderMilestone,
        reassessment_pending: recorderReassess,
        status: recorderUpdating ? ("updating" as const) : base.node.status,
        source_hash: recorderStale ? "src_newer_v99" : base.node.source_hash,
      },
    };
  }, [
    recorderLevel,
    recorderKindOverride,
    recorderMilestone,
    recorderReassess,
    recorderStale,
    recorderUpdating,
  ]);

  const filteredTargets =
    targetFilter === "all"
      ? SPECIMEN_TARGETS
      : SPECIMEN_TARGETS.filter((item) => item.canonicalStatus === targetFilter);

  const wbTargets =
    wbTargetFilter === "all"
      ? SPECIMEN_TARGETS.slice(0, 4)
      : SPECIMEN_TARGETS.filter((item) => item.canonicalStatus === wbTargetFilter);

  const filteredRequests =
    hrKindFilter === "all"
      ? SPECIMEN_HUMAN_REQUESTS
      : SPECIMEN_HUMAN_REQUESTS.filter((item) => item.kind === hrKindFilter);

  const activeRailIcon =
    workbenchScene === "approval"
      ? "inbox"
      : workbenchScene === "archive"
        ? "library"
        : "tree";

  return (
    <TooltipProvider delayDuration={200}>
      <div
        id="mr-specimen-gallery-root"
        data-specimen-gallery="true"
        data-design-theme="lumen-workspace-2"
        className="min-h-screen text-mr-ink"
      >
        {/* ── Floating Frosted Glass Header (Lumen .lumen-header upgraded) ── */}
        <div className="sticky top-3 z-40 mx-auto max-w-[1480px] px-3 sm:px-5 pt-3">
          <header className="mr-glass-bar flex h-[62px] items-center justify-between gap-4 rounded-[20px] px-4 sm:px-5">
            <div className="flex items-center gap-3 min-w-0">
              <MetaTrace variant="signature" className="h-7 w-7" />
              <div className="min-w-0">
                <div className="text-[15px] leading-[1.2] font-semibold tracking-[-0.015em] text-mr-ink whitespace-nowrap">
                  Meta Research
                </div>
                <div className="text-[12px] leading-[1.2] tracking-[0.06em] uppercase text-mr-ink-muted whitespace-nowrap">
                  LUMEN DESIGN SYSTEM
                </div>
              </div>
            </div>

            <nav aria-label="主分区快捷跳转" className="hidden md:flex items-center gap-1">
              {[
                { href: "#sec-showcase", label: "源码双排版" },
                { href: "#sec-brand", label: "令牌与原语" },
                { href: "#sec-rail", label: "11 组科研元素" },
              ].map((link) => (
                <a
                  key={link.href}
                  href={link.href}
                  className="rounded-[10px] px-3 py-1.5 text-[13px] font-medium text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors"
                >
                  {link.label}
                </a>
              ))}
            </nav>

            <div className="flex items-center gap-3 shrink-0">
              <label className="inline-flex items-center gap-2 text-[12px] font-medium text-mr-ink-secondary cursor-pointer">
                {stillMotion ? (
                  <Pause className="h-3.5 w-3.5 text-mr-ink-muted" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5 text-[#159987]" aria-hidden="true" />
                )}
                <span>静止画面</span>
                <Switch
                  aria-label="切换静止画面模式"
                  checked={stillMotion}
                  onCheckedChange={setStillMotion}
                />
              </label>

              <Sheet>
                <SheetTrigger asChild>
                  <Button size="sm" variant="outline">
                    <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>抽屉原语预览</span>
                  </Button>
                </SheetTrigger>
                <SheetContent side="right">
                  <SheetHeader>
                    <SheetTitle>悬浮侧边抽屉（Radix Sheet）</SheetTitle>
                    <SheetDescription>
                      延续 Lumen 柔紫顶栏与悬浮圆角，用于收容低频运维设置、完整原文阅读与历史版本详情。
                    </SheetDescription>
                  </SheetHeader>
                  <SheetBody className="space-y-4 text-[13px] leading-[1.6] text-mr-ink-secondary">
                    <p className="m-0">
                      按退出键或点击右上角关闭按钮即可安全退出，并自动将键盘焦点返还给触发按钮。
                    </p>
                    <TechnicalDetailsFold
                      defaultOpen
                      fields={[
                        { label: "视觉体系", value: "Lumen Workspace 2.0" },
                        { label: "原语模块", value: "design-system/ui/sheet" },
                        { label: "构建边界", value: "仅开发预览可用，不进入生产产物" },
                      ]}
                    />
                  </SheetBody>
                </SheetContent>
              </Sheet>
            </div>
          </header>
        </div>

        {/* ══════════════════════════════════════════════════════════════════
            ABOVE THE FOLD: Authentic Source Layouts (View A: lumen-shell / View B: StatusHome)
           ══════════════════════════════════════════════════════════════════ */}
        <section
          id="sec-showcase"
          aria-label="Lumen Workspace 2.0 源码双排版实时演示"
          className="scroll-mt-20 border-b border-mr-divider pb-8"
        >
          <div className="mx-auto max-w-[1480px] px-3 sm:px-5 pt-5 space-y-4">
            {/* Clean Lumen view switcher between View A (Research Workspace) & View B (StatusHome) */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2.5 min-w-0">
                <Badge tone="accent">Lumen Workspace 2.0</Badge>
                <span className="text-[13px] text-mr-ink-secondary">
                  严格延续现有源码的清透薄雾蓝白 + 薰衣草紫外 + 翡翠青 + 柔光光谱曲线排版，用 Radix UI 与统一规则升级细节质感
                </span>
              </div>

              <div
                role="tablist"
                aria-label="切换源码核心排版视图"
                className="inline-flex items-center rounded-full border border-mr-border bg-mr-surface/90 p-1 shadow-mr-card shrink-0"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={showcaseView === "workspace"}
                  onClick={() => setShowcaseView("workspace")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-colors cursor-pointer",
                    showcaseView === "workspace"
                      ? "bg-mr-navy text-white shadow-[0_4px_12px_rgba(23,32,51,0.16)]"
                      : "text-mr-ink-secondary hover:text-mr-accent-fg-soft",
                  )}
                >
                  <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>视图 A · 研究现场</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={showcaseView === "home"}
                  onClick={() => setShowcaseView("home")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-colors cursor-pointer",
                    showcaseView === "home"
                      ? "bg-mr-navy text-white shadow-[0_4px_12px_rgba(23,32,51,0.16)]"
                      : "text-mr-ink-secondary hover:text-mr-accent-fg-soft",
                  )}
                >
                  <Home className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>视图 B · 工作台首页</span>
                </button>
              </div>
            </div>

            {showcaseView === "workspace" ? (
              /* ── VIEW A: Authentic Lumen Shell (76px Floating Rail + Center Stage + 400px Lavender Companion) ── */
              <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-[76px_minmax(0,1fr)] xl:grid-cols-[76px_minmax(0,1fr)_400px] items-start">
                {/* 76px Floating Icon Rail (.lumen-rail) */}
                <aside
                  aria-label="左侧悬浮功能图标轨"
                  className="mr-lumen-rail flex flex-row lg:flex-col items-center justify-around lg:justify-start gap-1.5 rounded-[20px] p-2 lg:sticky lg:top-24"
                >
                  {(
                    [
                      {
                        id: "home",
                        label: "工作台",
                        icon: Home,
                        active: false,
                        badge: null,
                        onClick: () => setShowcaseView("home"),
                      },
                      {
                        id: "tree",
                        label: "问题树",
                        icon: GitFork,
                        active: activeRailIcon === "tree",
                        badge: null,
                        onClick: () => setWorkbenchScene("progress"),
                      },
                      {
                        id: "inbox",
                        label: "待办",
                        icon: Bell,
                        active: activeRailIcon === "inbox",
                        badge: 2,
                        onClick: () => setWorkbenchScene("approval"),
                      },
                      {
                        id: "library",
                        label: "资料库",
                        icon: FolderKanban,
                        active: activeRailIcon === "library",
                        badge: null,
                        onClick: () => setWorkbenchScene("archive"),
                      },
                      {
                        id: "writing",
                        label: "写作",
                        icon: PenTool,
                        active: false,
                        badge: null,
                        onClick: () => setWorkbenchScene("archive"),
                      },
                      {
                        id: "settings",
                        label: "设置",
                        icon: Settings,
                        active: false,
                        badge: null,
                        onClick: () => setStillMotion((s) => !s),
                      },
                    ] as const
                  ).map((nav) => {
                    const Icon = nav.icon;
                    return (
                      <button
                        key={nav.id}
                        type="button"
                        onClick={nav.onClick}
                        aria-current={nav.active ? "page" : undefined}
                        className={cn(
                          "relative flex min-h-[56px] w-full max-w-[62px] flex-col items-center justify-center gap-1 rounded-[14px] px-1 py-1.5 transition-all duration-150 cursor-pointer",
                          nav.active
                            ? "bg-mr-navy text-white shadow-[0_6px_16px_rgba(23,32,51,0.16)]"
                            : "text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft",
                        )}
                      >
                        <Icon className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
                        <span className="text-[12px] leading-[1.2] font-medium whitespace-nowrap">
                          {nav.label}
                        </span>
                        {nav.badge ? (
                          <span
                            aria-label={`${nav.badge} 项待办`}
                            className="absolute top-1 right-1 inline-flex min-w-[18px] h-[18px] items-center justify-center rounded-full border-2 border-white bg-[#9E2F2B] px-1 text-[12px] leading-none font-semibold text-white mr-tabular"
                          >
                            {nav.badge}
                          </span>
                        ) : null}
                      </button>
                    );
                  })}
                </aside>

                {/* Center Research Stage */}
                <div className="min-w-0 space-y-4 px-0.5">
                  {/* Top Cycle Badge + Question Title */}
                  <div className="space-y-3 px-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="inline-flex items-center gap-2.5 rounded-[12px] border border-mr-accent-border bg-mr-accent-soft px-3 py-1.5 text-[12px] leading-[1.35] text-mr-accent-fg-soft">
                        <span className="font-medium text-mr-ink-secondary">当前研究轮次</span>
                        <span
                          aria-hidden="true"
                          className="h-3.5 w-px bg-mr-accent-border"
                        />
                        <strong className="font-semibold text-mr-accent-fg-soft mr-tabular">
                          第 2 轮 · 执行与证据
                        </strong>
                      </div>

                      <div className="flex items-center gap-2">
                        <Badge tone="running" dot pulse={!stillMotion}>
                          研究推进中
                        </Badge>
                        <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
                          已运行 {formatElapsedDuration(1468 + tickDelta)}
                        </span>
                      </div>
                    </div>

                    <h1 className="m-0 text-[22px] sm:text-[26px] leading-[1.4] font-semibold tracking-[-0.015em] text-mr-ink">
                      跨被试 EEG 睡眠分期域偏移机制与低样本校准策略
                    </h1>
                  </div>

                  {/* Iconic 76px Silk Glowing Spectrum Stage Rail */}
                  <SpectrumStageRail
                    variant="spectrum"
                    cycleLabel="第 2 轮"
                    stages={RAIL_PRESETS.bundle_running.stages}
                    selectedStage={wbStage}
                    onSelectStage={(st) => {
                      setWbStage(st);
                      setWorkbenchScene("progress");
                    }}
                    elapsedSeconds={1468 + tickDelta}
                  />

                  {/* Signature Lumen 4-Column Borderless Overview Bar (.research-overview) */}
                  <div
                    aria-label="研究四维概览条"
                    className="grid grid-cols-1 gap-4 px-1.5 py-1.5 sm:grid-cols-2 lg:grid-cols-[1.08fr_1.08fr_1.12fr_0.9fr] lg:gap-6"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setWorkbenchScene("progress");
                        setWbStage("bundle");
                      }}
                      className="group flex flex-col gap-1.5 text-left bg-transparent border-0 p-1 cursor-pointer min-w-0"
                    >
                      <span className="inline-flex items-center gap-2 text-[12px] font-semibold text-mr-ink-muted group-hover:text-mr-accent-fg-soft group-hover:underline underline-offset-4">
                        <LivePulseBeacon color="#159987" active={!stillMotion} size="sm" />
                        <span>研究进展</span>
                      </span>
                      <strong className="text-[14px] leading-[1.55] font-semibold text-mr-ink line-clamp-2">
                        2 / 6 项已交付 · T2 执行中
                      </strong>
                      <small className="text-[12px] leading-[1.6] text-mr-ink-muted line-clamp-2">
                        四频段归一化已入账，1 项外部基准等待单次授权
                      </small>
                    </button>

                    <button
                      type="button"
                      onClick={() => {
                        setWorkbenchScene("progress");
                        setWbStage("reasoning");
                      }}
                      className="group flex flex-col gap-1.5 text-left bg-transparent border-0 p-1 cursor-pointer min-w-0"
                    >
                      <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-muted group-hover:text-mr-accent-fg-soft group-hover:underline underline-offset-4">
                        <MetaTrace variant="milestone" className="h-3.5 w-3.5" />
                        <span>本题发现</span>
                      </span>
                      <strong className="text-[14px] leading-[1.55] font-semibold text-mr-ink line-clamp-2">
                        宏平均 F1 稳定提升至 0.7840
                      </strong>
                      <small className="text-[12px] leading-[1.6] text-mr-ink-muted line-clamp-2">
                        N1 阶段由 0.4120 升至 0.4890，零额外推理耗时
                      </small>
                    </button>

                    <button
                      type="button"
                      onClick={() => setWorkbenchScene("approval")}
                      className="group flex flex-col gap-1.5 text-left bg-transparent border-0 p-1 cursor-pointer min-w-0"
                    >
                      <span className="inline-flex items-center gap-2 text-[12px] font-semibold text-mr-ink-muted group-hover:text-mr-accent-fg-soft group-hover:underline underline-offset-4">
                        <span
                          aria-hidden="true"
                          className="inline-block h-1.5 w-1.5 rounded-full bg-[#9A4E07]"
                        />
                        <span>本轮进展</span>
                      </span>
                      <strong className="text-[14px] leading-[1.55] font-semibold text-mr-ink line-clamp-2">
                        待人工审批与边界核对 · 2 项
                      </strong>
                      <small className="text-[12px] leading-[1.6] text-mr-ink-muted line-clamp-2">
                        高伪迹临床记录已标记科学障碍，不误判为故障
                      </small>
                    </button>

                    <button
                      type="button"
                      onClick={() => setWorkbenchScene("archive")}
                      className="group flex flex-col gap-1.5 text-left bg-transparent border-0 p-1 cursor-pointer min-w-0"
                    >
                      <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-muted group-hover:text-mr-accent-fg-soft group-hover:underline underline-offset-4">
                        <PenTool className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
                        <span>研究写作</span>
                      </span>
                      <strong className="text-[14px] leading-[1.55] font-semibold text-mr-ink line-clamp-2">
                        拟交付文件 · 3 项
                      </strong>
                      <small className="text-[12px] leading-[1.6] text-mr-ink-muted line-clamp-2">
                        综合报告、参考实现与跨中心协议核查矩阵
                      </small>
                    </button>
                  </div>

                  {/* Center Content Area Switcher */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider px-1">
                    <div role="tablist" aria-label="切换研究现场主内容" className="flex items-center gap-5">
                      {(
                        [
                          { id: "progress" as const, label: "研究脉络与指标", icon: FlaskConical },
                          { id: "approval" as const, label: "审批与阻断", icon: ShieldAlert },
                          { id: "archive" as const, label: "结题与资料库", icon: Archive },
                        ] as const
                      ).map((tab) => {
                        const Icon = tab.icon;
                        const active = workbenchScene === tab.id;
                        return (
                          <button
                            key={tab.id}
                            type="button"
                            role="tab"
                            aria-selected={active}
                            onClick={() => setWorkbenchScene(tab.id)}
                            className={cn(
                              "inline-flex items-center gap-1.5 border-b-2 pb-2.5 pt-1 text-[13px] transition-colors cursor-pointer",
                              active
                                ? "border-mr-accent text-mr-accent-fg-soft font-semibold"
                                : "border-transparent text-mr-ink-secondary hover:text-mr-accent-fg-soft",
                            )}
                          >
                            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>{tab.label}</span>
                          </button>
                        );
                      })}
                    </div>

                    {workbenchScene === "progress" ? (
                      <span className="text-[12px] text-mr-ink-muted pb-2">
                        点上方光谱卡片可切换对应阶段骨架
                      </span>
                    ) : null}
                  </div>

                  {/* Active Scene Content */}
                  {workbenchScene === "progress" ? (
                    <div className="space-y-3.5">
                      <RecorderSummaryNode
                        title={SPECIMEN_RECORDER_NODES.cycle.title}
                        node={SPECIMEN_RECORDER_NODES.cycle.node}
                      />

                      {wbStage === "idea" ? (
                        <StageSkeletonBlock stage="idea" idea={SPECIMEN_IDEA_NORMAL} />
                      ) : wbStage === "plan" ? (
                        <StageSkeletonBlock stage="plan" plan={SPECIMEN_PLAN_NORMAL} />
                      ) : wbStage === "reasoning" ? (
                        <StageSkeletonBlock
                          stage="reasoning"
                          reasoning={SPECIMEN_REASONING_DETAIL}
                        />
                      ) : (
                        <div className="space-y-3.5">
                          <div className="rounded-[16px] border border-mr-border bg-mr-surface px-5 py-3.5 shadow-mr-card space-y-2">
                            <div className="flex items-center justify-between gap-2 text-[12px]">
                              <span className="font-semibold text-mr-ink">
                                本轮工作项分布（点击图例即可筛选下方卡片）
                              </span>
                              {wbTargetFilter !== "all" ? (
                                <button
                                  type="button"
                                  onClick={() => setWbTargetFilter("all")}
                                  className="text-mr-accent-fg-soft hover:underline cursor-pointer"
                                >
                                  重置筛选
                                </button>
                              ) : null}
                            </div>
                            <BundleDistributionBar
                              total={SPECIMEN_BUNDLE_SUMMARY.total}
                              counts={SPECIMEN_BUNDLE_SUMMARY.counts}
                              activeStatus={wbTargetFilter}
                              onSelectStatus={setWbTargetFilter}
                            />
                          </div>

                          <div className="space-y-3.5">
                            {wbTargets.map((target) => (
                              <TargetOutcomeCard key={target.targetRef} {...target} />
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ) : workbenchScene === "approval" ? (
                    <div className="space-y-3.5">
                      <AuthoritativeBlockCard
                        block={SPECIMEN_AUTHORITATIVE_BLOCK}
                        onAction={async () => {
                          await new Promise((r) => window.setTimeout(r, 900));
                        }}
                      />
                      <HighRiskAuthCard
                        request={SPECIMEN_HUMAN_REQUESTS[3]}
                        authorization={SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH}
                        onDecision={async () => {
                          await new Promise((r) => window.setTimeout(r, 350));
                        }}
                      />
                      <HumanRequestCard
                        request={SPECIMEN_HUMAN_REQUESTS[4]}
                        onRespond={() => undefined}
                      />
                    </div>
                  ) : (
                    <div className="space-y-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12px] font-medium text-mr-ink-muted">
                          点击结题卡主动作体验五态真实流转
                        </span>
                        {wbCompletionPhase !== "awaiting" ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setWbCompletionPhase("awaiting")}
                          >
                            重置为待确认状态
                          </Button>
                        ) : null}
                      </div>

                      <QuestCompletionCard
                        view={makeCompletionFixture(wbCompletionPhase)}
                        onDecision={(decision) => {
                          setWbCompletionPhase(decision === "confirmed" ? "verifying" : "rejected");
                        }}
                      />

                      <LibraryAssetCard
                        entry="datasets"
                        refId="ds_01j9k0edf2"
                        name="Sleep-EDF Extended 跨中心多夜脑电队列"
                        summary="涵盖 78 名受试者 153 晚多导睡眠记录与专家手工分期标注，供跨被试留一折泛化核验。"
                        sourceCount={2}
                        derivedCount={3}
                        referenceCount={7}
                        custody="linked_local"
                        sourceLocation="/data/sleep-edf-extended"
                        onReadOriginal={() => setWbDirPath(null)}
                        onOpenDrawer={() => undefined}
                      />

                      <DirectoryBreadcrumbBar
                        rootLabel="sleep-edf-extended"
                        currentEntryPath={wbDirPath}
                        custody="linked_local"
                        subtreeBytes={wbDirData.subtreeBytes}
                        totalItems={wbDirData.totalItems}
                        accessPath={wbDirData.accessPath}
                        accessPathOmittedReason={wbDirData.omittedReason}
                        items={wbDirData.items}
                        onNavigate={setWbDirPath}
                      />
                    </div>
                  )}
                </div>

                {/* Right 400px Floating Lavender-Gradient LumenCompanion */}
                <aside
                  aria-label="右侧悬浮薰衣草渐层研究助手栏"
                  className="mr-lumen-companion-surface flex flex-col overflow-hidden rounded-[22px] min-w-0 xl:sticky xl:top-24"
                >
                  <CompanionThread
                    seamless
                    questionContextTitle="Q1 · 跨被试 EEG 睡眠分期域偏移"
                    sessionGeneration={2}
                    messages={wbMessages}
                    className="max-h-[450px] overflow-y-auto"
                  />
                  <SteeringComposer
                    seamless
                    questionTitle="Q1 · 跨被试 EEG 睡眠分期域偏移"
                    initialMaterials={[
                      {
                        id: "wb_mat_1",
                        label: "/data/sleep-edf-extended/protocols/filtering_rules.md",
                        kind: "linked_local",
                      },
                    ]}
                    onSubmit={handleWorkbenchSteering}
                  />
                </aside>
              </div>
            ) : (
              /* ── VIEW B: Authentic StatusHome Poetic Layout ── */
              <div className="mx-auto max-w-[1160px] space-y-5 pt-2">
                {/* Poetic Header */}
                <div className="flex flex-wrap items-end justify-between gap-4 px-1">
                  <div>
                    <p className="m-0 mb-2 text-[12px] font-medium tracking-[0.12em] text-mr-accent-fg-soft">
                      从一个问题，到新的发现
                    </p>
                    <h1 className="m-0 text-[28px] sm:text-[31px] leading-[1.3] font-semibold tracking-[-0.025em] text-mr-ink">
                      研究工作台
                      <span className="ml-3 text-[19px] font-normal tracking-[-0.015em] text-mr-ink-muted">
                        / Workspace
                      </span>
                    </h1>
                  </div>
                  <p className="m-0 text-right text-[12px] leading-[1.85] text-mr-ink-muted">
                    思路、计划、证据与判断。
                    <br />
                    在同一条研究脉络里，继续探索。
                  </p>
                </div>

                {/* Rounded-22px Floating Hero Card with Embedded 76px Silk Spectrum */}
                <section
                  aria-label="工作台当前运行状态"
                  className="rounded-[22px] border border-mr-border bg-mr-surface/95 p-6 sm:p-7 shadow-mr-elevated"
                >
                  <SpectrumStageRail
                    variant="spectrum"
                    frameless
                    cycleLabel="第 2 轮"
                    stages={RAIL_PRESETS.bundle_running.stages}
                    selectedStage={wbStage}
                    onSelectStage={setWbStage}
                    elapsedSeconds={1468 + tickDelta}
                  />

                  <div className="mt-6 grid grid-cols-1 gap-7 border-t border-mr-divider pt-6 lg:grid-cols-[1.06fr_1fr] lg:gap-10">
                    {/* Left: Current task + elapsed + Lumen Navy CTA */}
                    <div className="min-w-0 space-y-3.5">
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="text-[12px] font-medium text-mr-ink-muted">
                          当前工作任务
                        </span>
                        <Badge tone="running" dot pulse={!stillMotion}>
                          运行中
                        </Badge>
                      </div>

                      <h2 className="m-0 text-[22px] sm:text-[24px] leading-[1.45] font-semibold tracking-[-0.02em] text-mr-ink">
                        T2 · 测试时轻量化归一化层在线校准（跨被试 5 折滑窗稳定性评估）
                      </h2>

                      <div className="flex flex-wrap items-center gap-3 text-[13px] text-mr-ink-secondary mr-tabular">
                        <span className="inline-flex items-center gap-1.5 font-mono text-mr-ink">
                          <Clock className="h-3.5 w-3.5 text-[#159987]" aria-hidden="true" />
                          <span>已运行 {formatElapsedDuration(1468 + tickDelta)}</span>
                        </span>
                        <span aria-hidden="true" className="text-mr-ink-muted">
                          ·
                        </span>
                        <span>Q1 · 跨被试 EEG 睡眠分期域偏移机制</span>
                      </div>

                      <div className="flex flex-wrap items-center gap-3 pt-2">
                        <Button
                          variant="primary"
                          size="lg"
                          onClick={() => {
                            setShowcaseView("workspace");
                            setWorkbenchScene("progress");
                          }}
                          className="gap-4 px-5"
                        >
                          <span>当前任务与工作日志</span>
                          <MetaTrace variant="entry" working={!stillMotion} className="h-4 w-4 text-white" />
                        </Button>
                        <Button
                          variant="outline"
                          size="lg"
                          onClick={() => {
                            setShowcaseView("workspace");
                            setWorkbenchScene("approval");
                          }}
                        >
                          <span>需要你回应 · 2 项</span>
                        </Button>
                      </div>
                    </div>

                    {/* Right: Runtime Summary & 4+2 Distribution */}
                    <div className="min-w-0 space-y-4 border-t border-mr-divider pt-5 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-7">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12px] font-semibold text-mr-ink-secondary">
                          运行摘要 / 执行与证据
                        </span>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            setHomeRefreshTime(
                              new Date().toLocaleTimeString("zh-CN", { hour12: false }),
                            )
                          }
                        >
                          <RefreshCw className="h-3 w-3" aria-hidden="true" />
                          <span>刷新状态</span>
                        </Button>
                      </div>

                      <dl className="m-0 space-y-2.5 text-[12px] leading-[1.6]">
                        <div className="grid grid-cols-[92px_minmax(0,1fr)] gap-3">
                          <dt className="text-mr-ink-muted">任务状态</dt>
                          <dd className="m-0 font-medium text-mr-ink">推进中（活跃工作项 1 项）</dd>
                        </div>
                        <div className="grid grid-cols-[92px_minmax(0,1fr)] gap-3">
                          <dt className="text-mr-ink-muted">协调说明</dt>
                          <dd className="m-0 text-mr-ink-secondary">
                            高伪迹子集已如实标记科学障碍，待研究判断决定是否单独立项
                          </dd>
                        </div>
                        <div className="grid grid-cols-[92px_minmax(0,1fr)] gap-3">
                          <dt className="text-mr-ink-muted">数据更新时间</dt>
                          <dd className="m-0 font-mono text-mr-ink-secondary mr-tabular">
                            {homeRefreshTime}
                          </dd>
                        </div>
                      </dl>

                      <div className="border-t border-mr-divider pt-3">
                        <BundleDistributionBar
                          total={SPECIMEN_BUNDLE_SUMMARY.total}
                          counts={SPECIMEN_BUNDLE_SUMMARY.counts}
                        />
                      </div>
                    </div>
                  </div>
                </section>

                {/* 3 Rounded-16px Quick Navigation Cards */}
                <nav
                  aria-label="按需查看研究详情"
                  className="grid grid-cols-1 gap-4 md:grid-cols-3"
                >
                  {(
                    [
                      {
                        title: "研究历史",
                        desc: "回看问题、轮次与研究发现",
                        icon: History,
                        onClick: () => {
                          setShowcaseView("workspace");
                          setWorkbenchScene("progress");
                        },
                      },
                      {
                        title: "研究资料",
                        desc: "整理数据、文献与证据",
                        icon: FolderKanban,
                        onClick: () => {
                          setShowcaseView("workspace");
                          setWorkbenchScene("archive");
                        },
                      },
                      {
                        title: "报告与写作",
                        desc: "查看交付物与写作进展",
                        icon: PenTool,
                        onClick: () => {
                          setShowcaseView("workspace");
                          setWorkbenchScene("archive");
                        },
                      },
                    ] as const
                  ).map((card) => {
                    const Icon = card.icon;
                    return (
                      <button
                        key={card.title}
                        type="button"
                        onClick={card.onClick}
                        className="group flex items-start gap-3.5 rounded-[16px] border border-mr-border bg-mr-surface/85 p-5 text-left shadow-mr-card transition-[border-color,box-shadow,background-color] duration-150 hover:border-mr-accent-border hover:bg-mr-surface hover:shadow-mr-card-hover cursor-pointer"
                      >
                        <span className="mt-0.5 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[12px] bg-mr-accent-soft text-mr-accent-fg-soft">
                          <Icon className="h-4 w-4" aria-hidden="true" />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <strong className="text-[15px] font-semibold text-mr-ink group-hover:text-mr-accent-fg-soft transition-colors">
                              {card.title}
                            </strong>
                            <MetaTrace
                              variant="entry"
                              className="h-4 w-4 text-mr-accent-fg-soft opacity-75 group-hover:opacity-100"
                            />
                          </div>
                          <p className="mt-1.5 mb-0 text-[12px] leading-[1.6] text-mr-ink-muted">
                            {card.desc}
                          </p>
                        </div>
                      </button>
                    );
                  })}
                </nav>

                {/* Upgraded Delivery / QuestCompletionCard on StatusHome */}
                <QuestCompletionCard
                  view={makeCompletionFixture(wbCompletionPhase)}
                  onDecision={(decision) => {
                    setWbCompletionPhase(decision === "confirmed" ? "verifying" : "rejected");
                  }}
                />
              </div>
            )}
          </div>
        </section>

        {/* ══════════════════════════════════════════════════════════════════
            LOWER SECTION: Clean Hairline Index + 14 Itemized Chapters
           ══════════════════════════════════════════════════════════════════ */}
        <div className="mx-auto grid max-w-[1400px] grid-cols-1 gap-8 px-4 py-9 sm:px-6 lg:grid-cols-[210px_minmax(0,1fr)]">
          {/* Borderless left hairline table of contents */}
          <aside aria-label="分项检阅目录" className="lg:sticky lg:top-24 lg:self-start min-w-0">
            <nav className="border-l border-mr-divider pl-3.5">
              <div className="mb-2.5 text-[12px] font-semibold text-mr-ink-muted">
                分项检阅（14 章）
              </div>
              <ul className="m-0 flex flex-row flex-wrap gap-x-2 gap-y-1 p-0 list-none lg:flex-col">
                {NAV_ITEMS.map((item) => (
                  <li key={item.id}>
                    <a
                      href={`#${item.id}`}
                      className="flex items-center gap-2 rounded-[8px] px-2.5 py-1.5 text-[12px] leading-[1.35] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors"
                    >
                      <span className="font-mono text-mr-ink-muted mr-tabular">{item.num}</span>
                      <span className="truncate">{item.label}</span>
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
          </aside>

          {/* 14 Chapters Main Content */}
          <main id="main-content" className="space-y-12 min-w-0">
            {/* 01 Brand Identity & Lumen 2.0 Contrast Matrix */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-brand"
                index="01"
                title="Lumen Workspace 2.0 视觉令牌与 WCAG AA 实时对比度"
                subtitle="清透薄雾蓝白画布（#F4F6FB）+ 右上极轻薰衣草光晕 + 悬浮圆角纯白卡片（14/18/22px）+ 墨蓝主交互与提纯紫外强调，全部常态与悬停色对严格 ≥ 4.5:1。"
                spatialContract="全局视觉基座"
              />

              {/* MetaTrace Restraint Showcase */}
              <Card>
                <CardHeader>
                  <CardTitle>轨迹标（MetaTrace）克制规范</CardTitle>
                  <CardDescription>
                    统一用于悬浮顶栏、光谱推进态、记录员重要发现与右侧薰衣草助手圆形光球（lumen-orb）。
                  </CardDescription>
                </CardHeader>
                <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="flex items-center gap-3 rounded-[12px] bg-mr-surface-subtle p-3.5">
                    <MetaTrace variant="signature" />
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">品牌徽标</div>
                      <div className="text-[12px] text-mr-ink-muted">玻璃顶栏主印记</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 rounded-[12px] bg-mr-surface-subtle p-3.5">
                    <MetaTrace variant="active" working active className="text-[#159987]" />
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">活跃推进</div>
                      <div className="text-[12px] text-mr-ink-muted">服从静止画面模式</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 rounded-[12px] bg-mr-surface-subtle p-3.5">
                    <MetaTrace variant="milestone" />
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">重要发现</div>
                      <div className="text-[12px] text-mr-ink-muted">仅标里程碑结论</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 rounded-[12px] bg-mr-surface-subtle p-3.5">
                    <span className="mr-lumen-orb inline-flex h-9 w-9 items-center justify-center rounded-full">
                      <MetaTrace variant="assistant" className="h-6 w-6" />
                    </span>
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">研究助手光球</div>
                      <div className="text-[12px] text-mr-ink-muted">#EEEDFF 柔紫圆标</div>
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Surface & Brand Swatches */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                {[
                  { name: "薄雾画布", hex: "#F4F6FB", cls: "bg-mr-canvas" },
                  { name: "悬浮纯白", hex: "#FFFFFF", cls: "bg-mr-surface" },
                  { name: "内嵌浅槽", hex: "#F7F9FD", cls: "bg-mr-surface-subtle" },
                  { name: "控件浅底", hex: "#EEF1F8", cls: "bg-mr-surface-muted" },
                  { name: "Lumen 墨蓝", hex: "#172033", cls: "bg-mr-navy" },
                  { name: "提纯紫外", hex: "#5349D6", cls: "bg-mr-accent" },
                ].map((swatch) => (
                  <div
                    key={swatch.hex}
                    className="overflow-hidden rounded-[14px] border border-mr-border bg-mr-surface shadow-mr-card"
                  >
                    <div className={cn("h-11 border-b border-mr-divider", swatch.cls)} />
                    <div className="px-3 py-2.5">
                      <div className="text-[12px] font-semibold text-mr-ink">{swatch.name}</div>
                      <div className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
                        {swatch.hex}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* WCAG AA Live Contrast Matrix */}
              <Card>
                <CardHeader>
                  <CardTitle>全量语义色盘与实时无障碍对比度（常态与悬停态均 ≥ 4.5:1）</CardTitle>
                  <CardDescription>
                    科学障碍薰衣草紫灰非红、等待授权清冷雾岩蓝非红、上层协调中性雾蓝非红、待确认结题暖琥珀金非绿。
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
                    {MR_TOKEN_CONTRAST_MATRIX.map((pair) => {
                      const normalCr = contrastRatio(pair.fg, pair.bg);
                      const hoverCr =
                        pair.hoverFg && pair.hoverBg
                          ? contrastRatio(pair.hoverFg, pair.hoverBg)
                          : null;
                      return (
                        <div
                          key={pair.id}
                          style={{ backgroundColor: pair.bg, color: pair.fg }}
                          className="flex flex-col justify-between gap-2 rounded-[12px] border border-mr-border/75 px-3.5 py-2.5"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-[13px] font-semibold leading-[1.35]">
                              {pair.label}
                            </span>
                            <span className="shrink-0 rounded-full bg-black/5 px-2 py-0.5 font-mono text-[12px] mr-tabular">
                              {normalCr >= 4.5 ? "AA" : "未通过"}{" "}
                              {formatContrastRatio(pair.fg, pair.bg)}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-1 font-mono text-[12px] opacity-90 mr-tabular">
                            <span>
                              {pair.fg} / {pair.bg}
                            </span>
                            {hoverCr !== null && pair.hoverFg && pair.hoverBg ? (
                              <span>悬停 {formatContrastRatio(pair.hoverFg, pair.hoverBg)}</span>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </CardContent>
              </Card>
            </section>

            {/* 02 Typography & Tabular Numerals */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-type"
                index="02"
                title="字号阶梯与等宽读数"
                subtitle="全站零 <12px：补齐旧版 8–11px 细碎字号至 12px 底线，叙事与助手正文采用 14px / 1.7 呼吸行距，指标与耗时全量启用 tabular-nums。"
                spatialContract="全站排版规范 · 最小 12px"
              />

              <Card>
                <CardContent className="divide-y divide-mr-divider p-0">
                  {[
                    {
                      spec: "26px / 1.35 · 半粗",
                      role: "首页诗意标题 / 课题主标题",
                      sample: (
                        <span className="text-[24px] leading-[1.35] font-semibold tracking-[-0.02em] text-mr-ink">
                          跨被试 EEG 睡眠分期域偏移机制研究
                        </span>
                      ),
                    },
                    {
                      spec: "16px / 1.40 · 半粗",
                      role: "光谱阶段英文名 / 区块标题",
                      sample: (
                        <span className="text-[16px] leading-[1.4] font-semibold text-mr-ink">
                          Bundle · 执行与证据 · 第 2 轮对照汇总
                        </span>
                      ),
                    },
                    {
                      spec: "14px / 1.70 · 常规",
                      role: "记录员叙事与薰衣草助手正文",
                      sample: (
                        <p className="m-0 text-[14px] leading-[1.7] text-mr-ink">
                          本轮证实四频段鲁棒分位归一化在跨被试场景下稳定有效，且不引入额外推理耗时；高伪迹临床记录触发科学障碍后已转交研究判断拆立前置质控子课题。
                        </p>
                      ),
                    },
                    {
                      spec: "13px / 1.45 · 常规/中等",
                      role: "表格、阶段中文名、按钮与表单控件",
                      sample: (
                        <span className="text-[13px] leading-[1.45] text-mr-ink-secondary">
                          批复工作包 2 项 · 已交付 2 项 · 运行中 1 项 · 科学障碍 1 项
                        </span>
                      ),
                    },
                    {
                      spec: "12px / 1.35 · 最小底线",
                      role: "表头、胶囊徽标、左轨标签、时间戳与精确数值",
                      sample: (
                        <span className="font-mono text-[12px] leading-[1.35] text-mr-ink mr-tabular">
                          macro_f1 = 0.7840 · delta = +0.0420 · 耗时 24 分 28 秒 · 体量 18.42 GB
                        </span>
                      ),
                    },
                  ].map((row) => (
                    <div
                      key={row.spec}
                      className="grid grid-cols-1 gap-2 px-5 py-3.5 sm:grid-cols-[210px_minmax(0,1fr)] sm:items-baseline"
                    >
                      <div>
                        <div className="font-mono text-[12px] font-medium text-mr-accent-fg-soft mr-tabular">
                          {row.spec}
                        </div>
                        <div className="text-[12px] text-mr-ink-muted">{row.role}</div>
                      </div>
                      <div className="min-w-0">{row.sample}</div>
                    </div>
                  ))}
                </CardContent>
              </Card>
            </section>

            {/* 03 Standard Radix UI Primitives */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-ui"
                index="03"
                title="Radix UI 标准原语库（Lumen 柔润统一）"
                subtitle="统一 rounded-10px 控件、rounded-full 柔润胶囊徽标、rounded-22px 薰衣草渐变头弹窗，覆盖 Lumen 墨蓝主按钮与紫外品牌强调按钮。"
                spatialContract="全站通用交互原语"
              />

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>按钮家族、胶囊徽标与无障碍弹窗</CardTitle>
                    <CardDescription>Lumen 墨蓝主交互 + 紫外品牌强调 + 实心琥珀金/砖红高权按钮。</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        variant="primary"
                        loading={btnLoading}
                        loadingText="提交中…"
                        onClick={() => setBtnLoading((v) => !v)}
                      >
                        Lumen 墨蓝主按钮
                      </Button>
                      <Button variant="brand">紫外品牌强调</Button>
                      <Button variant="secondary">次级按钮</Button>
                      <Button variant="outline">柔边按钮</Button>
                      <Button variant="ghost">幽灵按钮</Button>
                      <Button variant="caution">暖琥珀高风险</Button>
                      <Button variant="danger">砖红解锁</Button>
                    </div>

                    <Separator />

                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="committed">已交付</Badge>
                      <Badge tone="running" dot pulse={!stillMotion}>
                        运行中
                      </Badge>
                      <Badge tone="pending">等待高风险授权</Badge>
                      <Badge tone="barrier">科学障碍（非红）</Badge>
                      <Badge tone="blocker">执行遇阻</Badge>
                      <Badge tone="cancelled">已取消</Badge>
                      <Badge tone="escalation">上层协调（非红）</Badge>
                      <Badge tone="caution">待确认结题</Badge>
                    </div>

                    <Separator />

                    <div className="flex flex-wrap items-center gap-2">
                      <Dialog>
                        <DialogTrigger asChild>
                          <Button variant="outline" size="sm">
                            打开柔紫头弹窗
                          </Button>
                        </DialogTrigger>
                        <DialogContent>
                          <DialogHeader>
                            <DialogTitle>Lumen 无障碍模态弹窗</DialogTitle>
                            <DialogDescription>
                              延续源码 research-overview-dialog 的淡薰衣草顶栏与 22px 悬浮圆角，内置键盘焦点管理。
                            </DialogDescription>
                          </DialogHeader>
                          <p className="mt-4 mb-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                            高风险授权二次审阅、阶段历史详情与结论依据核对均复用同一套 Radix Dialog 原语。
                          </p>
                          <DialogFooter>
                            <DialogClose asChild>
                              <Button variant="primary" size="sm">
                                已核对
                              </Button>
                            </DialogClose>
                          </DialogFooter>
                        </DialogContent>
                      </Dialog>

                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="outline" size="sm">
                            <span>更多动作</span>
                            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="start">
                          <DropdownMenuLabel>研究快捷动作</DropdownMenuLabel>
                          <DropdownMenuItem
                            onSelect={() => setMenuNotice("已触发：导出本轮研究摘要")}
                          >
                            导出本轮研究摘要
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onSelect={() => setMenuNotice("已触发：开启新研究助手会话")}
                          >
                            开启新对话会话
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            onSelect={() => setMenuNotice("已触发：核验资料库只读索引")}
                          >
                            核验资料库只读索引
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>

                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button variant="ghost" size="sm">
                            <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>悬停查看说明</span>
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>
                          时间预算是软估计，系统仅如实计时展示偏差，绝不机械强杀研究。
                        </TooltipContent>
                      </Tooltip>
                    </div>

                    {menuNotice ? (
                      <p role="status" className="m-0 text-[12px] text-mr-committed-fg">
                        <Check className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
                        {menuNotice}
                      </p>
                    ) : null}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>表单控件、选项卡与骨架占位</CardTitle>
                    <CardDescription>统一 10px 圆角、#DFE4EE 细线与 #5349D6 紫外聚焦环。</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-3.5">
                    <Tabs defaultValue="controls">
                      <TabsList aria-label="标准原语子视图">
                        <TabsTrigger value="controls">表单控件</TabsTrigger>
                        <TabsTrigger value="skeleton">加载骨架</TabsTrigger>
                      </TabsList>
                      <TabsContent value="controls" className="space-y-3">
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          <label className="space-y-1">
                            <span className="text-[12px] font-medium text-mr-ink-secondary">
                              关键词筛选
                            </span>
                            <Input placeholder="输入问题、方法或数据集线索…" />
                          </label>
                          <div className="space-y-1">
                            <span className="text-[12px] font-medium text-mr-ink-secondary">
                              研究风格
                            </span>
                            <Select value={selectVal} onValueChange={setSelectVal}>
                              <SelectTrigger aria-label="选择研究风格">
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                <SelectItem value="focus">聚焦收敛</SelectItem>
                                <SelectItem value="balanced">平衡探索</SelectItem>
                                <SelectItem value="open">开放发散</SelectItem>
                              </SelectContent>
                            </Select>
                          </div>
                        </div>

                        <label className="block space-y-1">
                          <span className="text-[12px] font-medium text-mr-ink-secondary">
                            补充研究说明
                          </span>
                          <Textarea
                            rows={2}
                            placeholder="简洁描述关注边界、约束或期望核查的指标口径…"
                          />
                        </label>

                        <div className="flex flex-wrap items-center gap-4 pt-1">
                          <label className="inline-flex items-center gap-2 text-[13px] text-mr-ink cursor-pointer">
                            <Checkbox
                              checked={checkboxChecked}
                              onCheckedChange={(val) => setCheckboxChecked(val === true)}
                            />
                            <span>仅作用于当前子问题</span>
                          </label>

                          <label className="inline-flex items-center gap-2 text-[13px] text-mr-ink cursor-pointer">
                            <Switch
                              checked={switchChecked}
                              onCheckedChange={setSwitchChecked}
                            />
                            <span>自动跟随最新输出</span>
                          </label>
                        </div>
                      </TabsContent>
                      <TabsContent value="skeleton" className="space-y-2.5">
                        <Skeleton className="h-5 w-48" />
                        <Skeleton className="h-4 w-full" />
                        <Skeleton className="h-4 w-4/5" />
                        <div className="grid grid-cols-3 gap-2.5 pt-1">
                          <Skeleton className="h-14" />
                          <Skeleton className="h-14" />
                          <Skeleton className="h-14" />
                        </div>
                      </TabsContent>
                    </Tabs>
                  </CardContent>
                </Card>

                <Card className="lg:col-span-2">
                  <CardHeader>
                    <CardTitle>诚实进度条与独立活跃指示原语</CardTitle>
                    <CardDescription>
                      薄雾蓝底轨 #EEF1F8 + 翡翠青活跃光效，静止画面模式下所有流光与呼吸严格暂停定格。
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <div className="space-y-3 rounded-[14px] bg-mr-surface-subtle p-4">
                      <div className="text-[12px] font-semibold text-mr-ink-secondary">
                        确定性进度条（严格基于真实计数）
                      </div>
                      <ProgressBar
                        label="阶段完成度"
                        readout="3 / 4 阶段"
                        value={75}
                        tone="committed"
                        size="sm"
                      />
                      <ProgressBar
                        label="工作包覆盖率"
                        readout="2 / 3 义务"
                        value={66.7}
                        tone="plan"
                        size="sm"
                      />
                      <ProgressBar
                        label="规划投入参考（软估计）"
                        readout="3.4 / 4.0 小时"
                        value={85}
                        tone="caution"
                        size="sm"
                      />
                    </div>

                    <div className="space-y-3 rounded-[14px] bg-mr-surface-subtle p-4">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12px] font-semibold text-mr-ink-secondary">
                          不定长流光条与独立信标原语
                        </span>
                        <div className="flex items-center gap-2.5">
                          <LivePulseBeacon color="#3ECFB2" active={!stillMotion} />
                          <LivePulseBeacon color="#159987" active={!stillMotion} />
                          <RuntimeCadenceBars color="#5349D6" active={!stillMotion} />
                        </div>
                      </div>
                      <ProgressBar
                        label="Idea · 研究思路构思中"
                        readout="思路构思中"
                        indeterminate
                        tone="idea"
                        size="sm"
                      />
                      <ProgressBar
                        label="Bundle · 工作项正在运行"
                        readout="工作项执行中"
                        indeterminate
                        tone="running"
                        size="sm"
                      />
                      <ProgressBar
                        label="Reasoning · 研究判断综合中"
                        readout="判断终审中"
                        indeterminate
                        tone="reasoning"
                        size="sm"
                      />
                    </div>
                  </CardContent>
                </Card>
              </div>
            </section>

            {/* 04 Element 1: SpectrumStageRail (Default Silk Curve + Compact Mode) */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-rail"
                index="04"
                title="Lumen 柔光光谱台（默认曲线版 & 紧凑轨对照）"
                subtitle="默认 variant='spectrum' 升级还原 76px 四色丝绸柔光光谱曲线 + 4 张柔润阶段卡；另提供 variant='compact' 单行 46px 紧凑轨供深度子页面使用。"
                spatialContract="中央舞台主光谱 / 子页紧凑轨"
              />

              <div className="flex flex-wrap items-center gap-2">
                {(Object.keys(RAIL_PRESETS) as RailPreset[]).map((key) => (
                  <Button
                    key={key}
                    size="sm"
                    variant={railPreset === key ? "primary" : "outline"}
                    onClick={() => setRailPreset(key)}
                  >
                    {RAIL_PRESETS[key].label}
                  </Button>
                ))}
              </div>

              <SpectrumStageRail
                variant="spectrum"
                cycleLabel="第 2 轮"
                stages={RAIL_PRESETS[railPreset].stages}
                selectedStage={selectedRailStage}
                onSelectStage={setSelectedRailStage}
                elapsedSeconds={RAIL_PRESETS[railPreset].elapsed + tickDelta}
              />

              <div className="space-y-2">
                <div className="text-[12px] font-medium text-mr-ink-muted">
                  紧凑模式对照（variant=&quot;compact&quot; · 46px 单行流水线）
                </div>
                <SpectrumStageRail
                  variant="compact"
                  cycleLabel="第 2 轮"
                  stages={RAIL_PRESETS[railPreset].stages}
                  selectedStage={selectedRailStage}
                  onSelectStage={setSelectedRailStage}
                  elapsedSeconds={RAIL_PRESETS[railPreset].elapsed + tickDelta}
                />
              </div>

              <LiveActivityStrip
                stage={
                  railPreset === "idea_running"
                    ? "idea"
                    : railPreset === "reasoning_active"
                      ? "reasoning"
                      : "bundle"
                }
                title="T2 · 测试时轻量化归一化层在线校准"
                detail="第 2 轮 · 执行与证据 · 正在第 3/5 折评估 90s 滑窗稳定性"
                elapsedSeconds={RAIL_PRESETS[railPreset].elapsed + tickDelta}
                running={!stillMotion && railPreset !== "bundle_blocked"}
                progressReadout="2 / 6 项已交付"
              />
            </section>

            {/* 05 Element 2: RecorderSummaryNode */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-recorder"
                index="05"
                title="记录员四层叙事节点（卡片版 & 无框简报版）"
                subtitle="延续源码 ResearchBrief / ResearchTimeline 温润留白质感，支持标准圆角白卡与无外框左锚线两种呈现形态。"
                spatialContract="中央主舞台 · 640–960px"
              />

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] border border-mr-border bg-mr-surface p-3.5 shadow-mr-card">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      ["question", "问题层"],
                      ["cycle", "轮次层"],
                      ["stage", "阶段层"],
                      ["target", "工作项层"],
                    ] as const
                  ).map(([lvl, label]) => (
                    <Button
                      key={lvl}
                      size="sm"
                      variant={recorderLevel === lvl ? "primary" : "outline"}
                      onClick={() => {
                        setRecorderLevel(lvl);
                        setRecorderKindOverride("default");
                      }}
                    >
                      {label}
                    </Button>
                  ))}
                  <Button
                    size="sm"
                    variant={recorderVariant === "inline" ? "brand" : "ghost"}
                    onClick={() =>
                      setRecorderVariant((v) => (v === "card" ? "inline" : "card"))
                    }
                  >
                    {recorderVariant === "card" ? "切换无框简报态" : "切回圆角卡片态"}
                  </Button>
                </div>

                <div className="flex flex-wrap items-center gap-3 text-[12px]">
                  <Select
                    value={recorderKindOverride}
                    onValueChange={(v) => setRecorderKindOverride(v as SummaryKind | "default")}
                  >
                    <SelectTrigger aria-label="切换摘要定性类型" className="h-8 w-[156px] text-[12px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="default">按当前层默认定性</SelectItem>
                      <SelectItem value="process">过程摘要</SelectItem>
                      <SelectItem value="tentative_finding">待确认发现</SelectItem>
                      <SelectItem value="accepted_conclusion">已确认结论</SelectItem>
                      <SelectItem value="insufficient_evidence">证据不足</SelectItem>
                    </SelectContent>
                  </Select>

                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                    <Checkbox
                      checked={recorderMilestone}
                      onCheckedChange={(v) => setRecorderMilestone(v === true)}
                    />
                    <span>重要发现</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                    <Checkbox
                      checked={recorderReassess}
                      onCheckedChange={(v) => setRecorderReassess(v === true)}
                    />
                    <span>重新评估中</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                    <Checkbox
                      checked={recorderStale}
                      onCheckedChange={(v) => setRecorderStale(v === true)}
                    />
                    <span>内容待更新</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                    <Checkbox
                      checked={recorderUpdating}
                      onCheckedChange={(v) => setRecorderUpdating(v === true)}
                    />
                    <span>整理更新中</span>
                  </label>
                </div>
              </div>

              <RecorderSummaryNode
                variant={recorderVariant}
                title={activeRecorder.title}
                node={activeRecorder.node}
              />
            </section>

            {/* 06 Element 3: StageSkeletonBlock */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-skeleton"
                index="06"
                title="四类确定性阶段骨架块"
                subtitle="rounded-16px Lumen 柔白面板 + 顶部 3px 对应阶段光谱柔色锚线 + 内部发丝线分隔；完整覆盖无可行路线、无需新增工作与中性非红协调。"
                spatialContract="中央主舞台 · 640–960px"
              />

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant={ideaNoViable ? "caution" : "outline"}
                  onClick={() => setIdeaNoViable((v) => !v)}
                >
                  Idea：{ideaNoViable ? "切换回正常候选路线" : "预览无可行路线态"}
                </Button>
                <Button
                  size="sm"
                  variant={planNoNewWork ? "secondary" : "outline"}
                  onClick={() => setPlanNoNewWork((v) => !v)}
                >
                  Plan：{planNoNewWork ? "切换回正常批复工作包" : "预览无需新增工作态"}
                </Button>
              </div>

              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <StageSkeletonBlock
                  stage="idea"
                  idea={ideaNoViable ? SPECIMEN_IDEA_NO_VIABLE : SPECIMEN_IDEA_NORMAL}
                />
                <StageSkeletonBlock
                  stage="plan"
                  plan={planNoNewWork ? SPECIMEN_PLAN_NO_NEW_WORK : SPECIMEN_PLAN_NORMAL}
                />
                <StageSkeletonBlock stage="bundle" bundleSummary={SPECIMEN_BUNDLE_SUMMARY} />
                <StageSkeletonBlock stage="reasoning" reasoning={SPECIMEN_REASONING_DETAIL} />
              </div>
            </section>

            {/* 07 Element 4: TargetOutcomeCard & BundleDistributionBar */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-target"
                index="07"
                title="工作项 4+2 状态卡与交互式分布条"
                subtitle="8px 轻盈分段分布条（运行段翡翠青柔光）+ 可点击图例筛选；科学障碍薰衣草紫灰非红、等待授权清冷雾岩蓝非红。"
                spatialContract="中央主舞台 · 640–960px"
              />

              <Card>
                <CardContent className="space-y-3">
                  <BundleDistributionBar
                    total={SPECIMEN_BUNDLE_SUMMARY.total}
                    counts={SPECIMEN_BUNDLE_SUMMARY.counts}
                    activeStatus={targetFilter}
                    onSelectStatus={setTargetFilter}
                  />
                  <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-mr-divider">
                    {(
                      [
                        ["all", "全部 6 态"],
                        ["committed", "已交付"],
                        ["running", "运行中"],
                        ["pending", "待启动 / 等授权"],
                        ["semantic_barrier", "科学障碍（非红）"],
                        ["technical_blocker", "执行遇阻（砖红）"],
                        ["cancelled", "已取消"],
                      ] as const
                    ).map(([statusKey, label]) => (
                      <Button
                        key={statusKey}
                        size="sm"
                        variant={targetFilter === statusKey ? "primary" : "ghost"}
                        onClick={() => setTargetFilter(statusKey)}
                      >
                        {label}
                      </Button>
                    ))}
                  </div>
                </CardContent>
              </Card>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                {filteredTargets.map((target) => (
                  <TargetOutcomeCard
                    key={target.targetRef}
                    {...target}
                    className={
                      target.metricsRows && target.metricsRows.length > 0
                        ? "lg:col-span-2"
                        : undefined
                    }
                  />
                ))}
              </div>
            </section>

            {/* 08 Element 5: ExactMetricsTable */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-metrics"
                index="08"
                title="精确指标读数表"
                subtitle="≤5 列自动右对齐小数点与尾零垂直对齐（原样 value_text，不按正负号猜好坏涂色），配 Lumen #F7F9FD 清透表头与 #E9EDF5 发丝分隔。"
                spatialContract="中央主舞台 / 工作项内嵌"
              />

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant={!metricsWideMode ? "primary" : "outline"}
                  onClick={() => setMetricsWideMode(false)}
                >
                  常规指标（≤5 项 · 独立右对齐列）
                </Button>
                <Button
                  size="sm"
                  variant={metricsWideMode ? "primary" : "outline"}
                  onClick={() => setMetricsWideMode(true)}
                >
                  宽指标回退（&gt;5 项 · 键值对模式）
                </Button>
              </div>

              <Card>
                <CardContent>
                  <ExactMetricsTable
                    rows={demoMetricsRows}
                    totalRows={12}
                    truncated
                    researchNoteExcerpt="四频段分位对齐在不修改模型参数量的情况下，显著缩小了不同采集端幅值漂移引起的 N1 阶段混淆。"
                    researchNoteHref="#specimen-full-note"
                    resultAssetHref="#specimen-raw-result"
                  />
                </CardContent>
              </Card>
            </section>

            {/* 09 Element 6: HumanRequestCard & HighRiskAuthCard */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-human"
                index="09"
                title="人类协作请求卡与高风险授权卡"
                subtitle="Lumen rounded-16px 悬浮卡 + 顶部 3px 暖琥珀锚条 + 2 列发丝后果对照 + 实心琥珀主按钮触发柔紫渐变头 Radix 二次确认弹窗。"
                spatialContract="审批与协作流 · 640–840px"
              />

              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[12px] font-semibold text-mr-ink-secondary">
                    高风险授权模式对照：
                  </span>
                  <Button
                    size="sm"
                    variant={authMode === "single_target" ? "primary" : "outline"}
                    onClick={() => setAuthMode("single_target")}
                  >
                    单次高风险工作项授权
                  </Button>
                  <Button
                    size="sm"
                    variant={authMode === "general" ? "primary" : "outline"}
                    onClick={() => setAuthMode("general")}
                  >
                    通用专项能力授权
                  </Button>
                </div>

                <HighRiskAuthCard
                  key={authMode}
                  request={
                    authMode === "single_target"
                      ? SPECIMEN_HUMAN_REQUESTS[3]
                      : SPECIMEN_HIGH_RISK_GENERAL_CAP_REQUEST
                  }
                  authorization={
                    authMode === "single_target"
                      ? SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH
                      : SPECIMEN_HIGH_RISK_GENERAL_CAP_AUTH
                  }
                  onDecision={async () => {
                    await new Promise((r) => window.setTimeout(r, 350));
                  }}
                />
              </div>

              <div className="space-y-3 pt-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      ["all", "全部 6 类请求"],
                      ["library_reconnect", "图书馆访问"],
                      ["external_material_api_access", "外部材料或接口"],
                      ["offline_action", "线下操作"],
                      ["capability_authorization", "权限授权"],
                      ["research_time_extension", "预算调整"],
                      ["system_operation_help", "系统操作协助"],
                    ] as const
                  ).map(([kindKey, label]) => (
                    <Button
                      key={kindKey}
                      size="sm"
                      variant={hrKindFilter === kindKey ? "primary" : "outline"}
                      onClick={() => setHrKindFilter(kindKey)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
                  {filteredRequests.map((req) => (
                    <HumanRequestCard
                      key={req.request_ref}
                      request={req}
                      onRespond={() => undefined}
                    />
                  ))}
                </div>
              </div>
            </section>

            {/* 10 Element 7: AuthoritativeBlockCard */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-block"
                index="10"
                title="权威阻塞卡与整卡防双击锁"
                subtitle="rounded-16px 顶部 3px 珊瑚砖红锚线 + 极轻浅红顶眉 + 实心砖红主按钮；点击瞬间整卡同步锁并支持 409 代次冲突反馈。"
                spatialContract="高优阻断条 · 640–840px"
              />

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[14px] border border-mr-border bg-mr-surface px-4 py-3 text-[12px] shadow-mr-card">
                <label className="inline-flex items-center gap-2 cursor-pointer text-mr-ink-secondary">
                  <Switch
                    checked={blockSimulate409}
                    onCheckedChange={setBlockSimulate409}
                    aria-label="模拟状态代次冲突"
                  />
                  <span>
                    点击按钮时模拟状态代次冲突（关闭则模拟 1.1 秒解锁过程，可连续快点检验整卡锁定）
                  </span>
                </label>
                <span className="font-mono text-mr-ink-muted mr-tabular">
                  实际受理次数：{blockCallCount}
                </span>
              </div>

              <AuthoritativeBlockCard
                block={SPECIMEN_AUTHORITATIVE_BLOCK}
                onAction={async () => {
                  setBlockCallCount((c) => c + 1);
                  await new Promise((r) => window.setTimeout(r, 1100));
                  if (blockSimulate409) {
                    const conflict = Object.assign(new Error("resource.conflict"), {
                      httpStatus: 409,
                    });
                    throw conflict;
                  }
                }}
              />
            </section>

            {/* 11 Element 8: QuestCompletionCard */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-completion"
                index="11"
                title="五态结题确认与归档卡"
                subtitle="升级源码 status-home-delivery-card 风格：rounded-20px 悬浮大卡 + 5 态顶条（待确认暖琥珀绝不冒充森绿已完成）+ 发丝交付清单。"
                spatialContract="文档式结题舞台 · 680–880px"
              />

              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    ["awaiting", "1. 待确认结题"],
                    ["awaiting_pending_guidance", "1b. 待确认（含新指导）"],
                    ["verifying", "2. 核验归档中"],
                    ["ended", "3. 已归档结题"],
                    ["rejected", "4. 已暂不结题"],
                    ["stale", "5. 候选已失效"],
                  ] as const
                ).map(([variant, label]) => (
                  <Button
                    key={variant}
                    size="sm"
                    variant={completionVariant === variant ? "primary" : "outline"}
                    onClick={() => {
                      setCompletionVariant(variant);
                      setCompletionNotice(null);
                    }}
                  >
                    {label}
                  </Button>
                ))}
              </div>

              <QuestCompletionCard
                view={makeCompletionFixture(completionVariant)}
                onDecision={(decision, ack) => {
                  if (decision === "confirmed") {
                    setCompletionVariant("verifying");
                    setCompletionNotice(
                      ack
                        ? "已按知晓待处理指导确认结题，进入核验归档中。"
                        : "已确认交付，进入核验归档中。",
                    );
                  } else {
                    setCompletionVariant("rejected");
                    setCompletionNotice("已退回研究继续重新评估。");
                  }
                }}
              />

              {completionNotice ? (
                <p role="status" className="m-0 text-[12px] text-mr-ink-secondary">
                  <Sparkles className="mr-1 inline h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
                  {completionNotice}
                </p>
              ) : null}
            </section>

            {/* 12 Element 9: CompanionThread & SteeringComposer */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-companion"
                index="12"
                title="Lumen 薰衣草渐层助手与侧栏一体化纠偏器"
                subtitle="还原并升华源码右侧薰衣草渐层助手面板、#EEEDFF 圆形光球头像、清雅深紫外用户气泡与 360–420px 侧栏原生人体工学纠偏器。"
                spatialContract="右侧助手栏 · 360–420px"
              />

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      ["ready", "完整图文与表格渲染"],
                      ["streaming", "流式回复中"],
                      ["failed", "回复失败保留历史"],
                    ] as const
                  ).map(([mode, label]) => (
                    <Button
                      key={mode}
                      size="sm"
                      variant={companionMode === mode ? "primary" : "outline"}
                      onClick={() => setCompanionMode(mode)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div
                  role="radiogroup"
                  aria-label="切换侧边栏样板宽度"
                  className="inline-flex items-center rounded-full border border-mr-border bg-mr-surface p-0.5 text-[12px]"
                >
                  <button
                    type="button"
                    role="radio"
                    aria-checked={companionFrameWidth === "sidebar"}
                    onClick={() => setCompanionFrameWidth("sidebar")}
                    className={cn(
                      "rounded-full px-3 py-1 font-medium transition-colors cursor-pointer",
                      companionFrameWidth === "sidebar"
                        ? "bg-mr-navy text-white"
                        : "text-mr-ink-secondary hover:text-mr-accent-fg-soft",
                    )}
                  >
                    400px 侧栏
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={companionFrameWidth === "drawer"}
                    onClick={() => setCompanionFrameWidth("drawer")}
                    className={cn(
                      "rounded-full px-3 py-1 font-medium transition-colors cursor-pointer",
                      companionFrameWidth === "drawer"
                        ? "bg-mr-navy text-white"
                        : "text-mr-ink-secondary hover:text-mr-accent-fg-soft",
                    )}
                  >
                    520px 抽屉
                  </button>
                </div>
              </div>

              <div
                className={cn(
                  "mr-lumen-companion-surface overflow-hidden rounded-[22px] transition-[max-width] duration-200",
                  companionFrameWidth === "sidebar" ? "max-w-[400px]" : "max-w-[520px]",
                )}
              >
                <CompanionThread
                  seamless
                  questionContextTitle="Q1 · 跨被试 EEG 睡眠分期域偏移机制"
                  sessionGeneration={2}
                  messages={companionMessages}
                />
                <SteeringComposer
                  seamless
                  questionTitle="Q1 · 跨被试 EEG 睡眠分期域偏移机制"
                  initialMaterials={[
                    {
                      id: "demo_path_1",
                      label: "/data/sleep-edf-extended/protocols/filtering_rules.md",
                      kind: "linked_local",
                    },
                  ]}
                  onSubmit={async () => {
                    await new Promise((r) => window.setTimeout(r, 300));
                  }}
                />
              </div>
            </section>

            {/* 13 Element 10: LibraryAssetCard & DirectoryBreadcrumbBar */}
            <section className="space-y-4">
              <SectionHeader
                id="sec-library"
                index="13"
                title="资料库资产卡与单层目录导航"
                subtitle="统一 Lumen rounded-16px 柔白卡片、纯中文托管标（本地外链 / 受管副本）、路线 B 单行三计数与超限诚实提示。"
                spatialContract="资料库主视图 · 640–960px"
              />

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <LibraryAssetCard
                  entry="datasets"
                  refId="ds_01j9k0edf2"
                  name="Sleep-EDF Extended 跨中心多夜脑电队列"
                  summary="涵盖 78 名受试者 153 晚多导睡眠记录与专家手工分期标注，供跨被试留一折泛化核验。"
                  sourceCount={2}
                  derivedCount={3}
                  referenceCount={7}
                  custody="linked_local"
                  sourceLocation="/data/sleep-edf-extended"
                  onReadOriginal={() => setDirPath(null)}
                  onOpenDrawer={() => undefined}
                />
                <LibraryAssetCard
                  entry="questions"
                  refId="q_01j9k2m7a4p0"
                  name="跨被试 EEG 睡眠分期域偏移机制与低样本校准策略"
                  summary="已确认四频段鲁棒分位归一化将宏平均 F1 稳定提升至 0.7840，并清晰剥离极端电极脱落边界。"
                  summarySource="reasoning"
                  custody="managed"
                  onReadOriginal={() => undefined}
                />
              </div>

              <DirectoryBreadcrumbBar
                rootLabel="sleep-edf-extended"
                currentEntryPath={dirPath}
                custody="linked_local"
                subtreeBytes={currentDirData.subtreeBytes}
                totalItems={currentDirData.totalItems}
                accessPath={currentDirData.accessPath}
                accessPathOmittedReason={currentDirData.omittedReason}
                items={currentDirData.items}
                onNavigate={(nextPath) => {
                  setDirPath(nextPath);
                  setSelectedFileNotice(null);
                }}
                onSelectFile={(filePath) =>
                  setSelectedFileNotice(
                    `已选中只读文件：${filePath}（正式业务页将打开分页原文阅读器）`,
                  )
                }
              />

              {selectedFileNotice ? (
                <p role="status" className="m-0 font-mono text-[12px] text-mr-accent-fg-soft">
                  {selectedFileNotice}
                </p>
              ) : null}
            </section>

            {/* 14 Element 11: TechnicalDetailsFold */}
            <section className="space-y-4 pb-12">
              <SectionHeader
                id="sec-tech"
                index="14"
                title="全站统一技术详情折叠原语"
                subtitle="轻盈右箭头触发器 + 圆角浅槽展开面板 + 等宽溯源字段与一键复制，彻底收容底层标识与原始结构，保持主视面清澈。"
                spatialContract="跨区域统一折叠原语"
              />

              <Card>
                <CardContent className="space-y-3">
                  <div className="flex items-center gap-2 text-[13px] text-mr-ink-secondary">
                    <Layers className="h-4 w-4 text-mr-ink-muted shrink-0" aria-hidden="true" />
                    <span>默认折叠；展开后以等宽字体呈现精确溯源信息与原始结构记录。</span>
                  </div>
                  <TechnicalDetailsFold
                    defaultOpen
                    fields={[
                      { label: "研究项目", value: "qst_01j9k0" },
                      { label: "当前轮次", value: "cyc_01j9k8x2b9q1" },
                      { label: "阶段提交", value: "cmt_01j9k9f5" },
                      { label: "投影版本", value: 42 },
                    ]}
                    payload={{
                      schema_ref: "meta-research/research-overview/v1",
                      quest_ref: "qst_01j9k0",
                      cycle_ref: "cyc_01j9k8x2b9q1",
                      canonical_status: "committed",
                    }}
                  />
                </CardContent>
              </Card>
            </section>
          </main>
        </div>
      </div>
    </TooltipProvider>
  );
}
