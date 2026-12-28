import * as React from "react";
import {
  AlertCircle,
  BookOpenCheck,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  Eye,
  EyeOff,
  FileText,
  Folder,
  FolderOpen,
  HardDrive,
  Info,
  Loader2,
  Server,
  SkipForward,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Textarea,
} from "@/design-system/ui";
import { LivePulseBeacon } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";

/* ── Shared Types mirroring real CreationResearchBasis & WorkMaterialReceipt ── */

export type PreviewMaterialReference = {
  referenceRef: string;
  kind: "directory" | "file" | "upload";
  displayName: string;
  absolutePath: string;
  description: string;
  readState: "saved" | "read";
  hiddenFromResearch?: boolean;
  hostLabel?: string;
  readRangesNote?: string;
};

export type PreviewCreationUnderstanding = {
  kind: "prepared" | "literature_revised";
  freshness: "current" | "stale";
  materials: Array<{
    relativePath: string;
    readStatus: "read" | "partial" | "unread";
    summary: string;
    unreadScope?: string;
  }>;
  keyFindings: Array<{
    text: string;
    kind: "observed" | "inferred";
    sources: string[];
  }>;
  gapsAndConflicts: Array<{
    text: string;
    sources: string[];
  }>;
  sourcesCustody: Array<{
    relativePath: string;
    roleLabel: string;
    readStatus: "read" | "partial" | "unread";
    custodyNote: string;
  }>;
  corrections?: Array<{
    subject: string;
    disposition: string;
    explanation: string;
    citations: string[];
  }>;
  searchAssessment?: {
    assessment: string;
    limitations: string[];
  };
};

export type PreviewProgressStepStatus = "done" | "skipped" | "current" | "pending";

export type PreviewFirstQuestionProgress = {
  headline: string;
  elapsedLabel: string;
  freshnessLabel: string;
  isLive: boolean;
  steps: ReadonlyArray<{
    key: "materials" | "deepfetch" | "basis" | "draft";
    label: string;
    status: PreviewProgressStepStatus;
  }>;
  deepfetchSummary?: {
    paperCount: number;
    fulltextCount: number;
    limitations: string[];
  };
  currentWorkText?: string;
  events: ReadonlyArray<{
    time: string;
    status: "completed" | "running" | "failed";
    label: string;
  }>;
};

/* ── Realistic Default Fixtures for Creation Preview ──────────────── */

export const SAMPLE_SERVER_ENTRIES: ReadonlyArray<{
  path: string;
  name: string;
  kind: "directory" | "file";
  meta: string;
}> = [
  {
    path: "/data/sleep-edf-extended",
    name: "sleep-edf-extended",
    kind: "directory",
    meta: "目录 · 39 名受试者匿名脑电 EDF（100Hz）",
  },
  {
    path: "/data/clinical/shhs_anon_subset",
    name: "shhs_anon_subset",
    kind: "directory",
    meta: "目录 · 多中心 125Hz 临床睡眠队列子集",
  },
  {
    path: "/data/baselines/sleepnet_v1_eval.py",
    name: "sleepnet_v1_eval.py",
    kind: "file",
    meta: "文件 · 14.8 KB · 现有基线评估脚本",
  },
  {
    path: "/data/notes/prior_cohort_protocol_notes.md",
    name: "prior_cohort_protocol_notes.md",
    kind: "file",
    meta: "文件 · 9.2 KB · 课题组前期滤波与标注备忘",
  },
];

export const SAMPLE_CREATION_UNDERSTANDING: PreviewCreationUnderstanding = {
  kind: "literature_revised",
  freshness: "current",
  materials: [
    {
      relativePath: "/data/sleep-edf-extended",
      readStatus: "partial",
      summary:
        "已核对目录结构与前 8 名受试者 EDF 头文件（采样率 100Hz，Fpz-Cz / Pz-Oz 双导联完整）。",
      unreadScope: "其余 31 名受试者原始波形将在正式运行阶段按折流式读取。",
    },
    {
      relativePath: "/data/notes/prior_cohort_protocol_notes.md",
      readStatus: "read",
      summary: "记录了基线 Z-score 在跨医院队列上 Macro F1 下跌超过 8 个百分点的复现口径。",
    },
  ],
  keyFindings: [
    {
      text: "不同受试者 δ 频段幅值分布跨度达 3.4 倍，全局 Z-score 会压缩浅睡 N1 细微特征。",
      kind: "observed",
      sources: ["prior_cohort_protocol_notes.md §2.1"],
    },
    {
      text: "零额外延迟的分频段鲁棒分位归一化有望在不重训主干权重的前提下稳定缓解域偏移。",
      kind: "inferred",
      sources: ["prior_cohort_protocol_notes.md §3", "OpenAlex #OA-2024-SleepNorm"],
    },
  ],
  gapsAndConflicts: [
    {
      text: "12 篇跨中心文献中有 9 篇未统一 0.5Hz 高通基线漂移阶数，尚缺第二家医院 125Hz 仪器交叉样本。",
      sources: ["OpenAlex 检索汇总", "sleep-edf-extended/README"],
    },
  ],
  sourcesCustody: [
    {
      relativePath: "/data/sleep-edf-extended",
      roleLabel: "原件目录",
      readStatus: "partial",
      custodyNote: "按本地只读外链（linked_local）登记，不复制大体积原始波形目录。",
    },
    {
      relativePath: "/data/notes/prior_cohort_protocol_notes.md",
      roleLabel: "原件文件",
      readStatus: "read",
      custodyNote: "原件只读校验通过，正式立项后绑定至研究资料账本。",
    },
  ],
  corrections: [
    {
      subject: "网络扩容假设优先级",
      disposition: "调整边界",
      explanation:
        "2024–2025 两篇多中心基准综述指出单纯加深 CNN 在跨受试者 N1 分期上收益不足 0.5%，建议首问题聚焦频带分布校准与硬件伪迹分离。",
      citations: ["doi:10.1093/sleep/zsae114", "arXiv:2408.09122 §4.2"],
    },
  ],
  searchAssessment: {
    assessment:
      "已覆盖 Sleep-EDF、SHHS 及跨中心睡眠分期域自适应近三年核心文献，证据充分支撑首问题立项。",
    limitations: [
      "3 篇期刊付费补充附录暂仅取得摘要与正文主表，可在正式研究阶段按需通过机构图书馆补全。",
    ],
  },
};

export const SAMPLE_FIRST_QUESTION_PROGRESS: PreviewFirstQuestionProgress = {
  headline: "第一个问题准备好了",
  elapsedLabel: "本轮耗时 01:48",
  freshnessLabel: "刚刚更新",
  isLive: false,
  steps: [
    { key: "materials", label: "理解已有资料", status: "done" },
    { key: "deepfetch", label: "补充检索", status: "done" },
    { key: "basis", label: "准备研究依据", status: "done" },
    { key: "draft", label: "起草第一问", status: "done" },
  ],
  deepfetchSummary: {
    paperCount: 12,
    fulltextCount: 9,
    limitations: ["3 篇需机构订阅的补充附录仅保存摘要与公开正文表，未虚构全文引用。"],
  },
  events: [
    { time: "22:18:04", status: "completed", label: "读取本地材料：prior_cohort_protocol_notes.md 与 sleep-edf-extended 头文件" },
    { time: "22:18:31", status: "completed", label: "OpenAlex / OpenReview 检索：cross-subject EEG sleep staging domain shift（命中 38 篇）" },
    { time: "22:19:12", status: "completed", label: "筛选并获取开放全文：保留 12 篇高相关论文（9 篇完整 PDF）" },
    { time: "22:19:52", status: "completed", label: "生成结构化课题理解并起草首问题 5 项内容（待你审阅修改）" },
  ],
};

/* ── 1. Shared CreationUnderstanding Card (已有课题的理解) ────────── */

const READ_STATUS_META: Record<
  "read" | "partial" | "unread",
  { label: string; tone: "committed" | "caution" | "neutral" }
> = {
  read: { label: "已读", tone: "committed" },
  partial: { label: "部分已读", tone: "caution" },
  unread: { label: "未读", tone: "neutral" },
};

export function CreationUnderstandingCard({
  basis,
  className,
}: {
  basis: PreviewCreationUnderstanding;
  className?: string;
}) {
  return (
    <section
      aria-label="已有课题的理解"
      data-testid="creation-understanding-card"
      className={cn(
        "rounded-[14px] border border-mr-accent-border/80 bg-gradient-to-b from-[#FAF9FF] to-white p-4 space-y-3.5",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <BookOpenCheck className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
          <h4 className="m-0 text-[14px] font-semibold text-mr-ink">
            已有课题的理解
          </h4>
          <Badge tone={basis.kind === "literature_revised" ? "accent" : "neutral"}>
            {basis.kind === "literature_revised"
              ? "结合补充文献修正后"
              : "基于当前已关联资料"}
          </Badge>
        </div>
        {basis.freshness === "stale" ? (
          <Badge tone="caution">依据已变化 · 旧理解仅供参考</Badge>
        ) : null}
      </div>

      {/* 3-Column Understanding Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5 text-[12px]">
        {/* Column 1: Materials Overview */}
        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">材料概览</div>
          <ul className="m-0 p-0 list-none space-y-2">
            {basis.materials.map((m) => {
              const st = READ_STATUS_META[m.readStatus];
              return (
                <li key={m.relativePath} className="space-y-0.5">
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono text-mr-ink truncate" title={m.relativePath}>
                      {m.relativePath.split("/").pop() || m.relativePath}
                    </span>
                    <Badge tone={st.tone} className="shrink-0 py-0">
                      {st.label}
                    </Badge>
                  </div>
                  <p className="m-0 leading-[1.5] text-mr-ink-secondary">{m.summary}</p>
                  {m.unreadScope ? (
                    <p className="m-0 text-mr-ink-muted">未读范围：{m.unreadScope}</p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>

        {/* Column 2: Key Findings (Explicit Observed vs Inferred Epistemic Tag!) */}
        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">关键发现（区分直接观察与推断）</div>
          <ul className="m-0 p-0 list-none space-y-2">
            {basis.keyFindings.map((f, idx) => (
              <li key={idx} className="space-y-1">
                <div className="flex items-center gap-1.5">
                  <Badge tone={f.kind === "observed" ? "committed" : "accent"} className="py-0">
                    {f.kind === "observed" ? "直接观察" : "推断"}
                  </Badge>
                  <span className="font-mono text-mr-ink-muted truncate">
                    {f.sources.join(" · ")}
                  </span>
                </div>
                <p className="m-0 leading-[1.5] text-mr-ink">{f.text}</p>
              </li>
            ))}
          </ul>
        </div>

        {/* Column 3: Gaps & Conflicts */}
        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">缺口与冲突</div>
          <ul className="m-0 p-0 list-none space-y-2">
            {basis.gapsAndConflicts.map((g, idx) => (
              <li key={idx} className="space-y-0.5">
                <p className="m-0 leading-[1.5] text-mr-ink">{g.text}</p>
                <div className="font-mono text-mr-ink-muted">
                  来源：{g.sources.join(" · ")}
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {/* Literature Revisions & Search Assessment */}
      {basis.kind === "literature_revised" && basis.corrections?.length ? (
        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2 text-[12px]">
          <div className="font-semibold text-mr-ink">文献带来的修正与检索评估</div>
          {basis.corrections.map((c, idx) => (
            <div key={idx} className="space-y-0.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold text-mr-ink">{c.subject}</span>
                <Badge tone="caution" className="py-0">
                  {c.disposition}
                </Badge>
                <span className="font-mono text-mr-ink-muted">
                  {c.citations.join(" · ")}
                </span>
              </div>
              <p className="m-0 leading-[1.55] text-mr-ink-secondary">{c.explanation}</p>
            </div>
          ))}
          {basis.searchAssessment ? (
            <div className="border-t border-mr-divider pt-2 space-y-1">
              <p className="m-0 text-mr-ink">{basis.searchAssessment.assessment}</p>
              {basis.searchAssessment.limitations.map((lim, i) => (
                <p key={i} className="m-0 text-mr-ink-muted">
                  局限说明：{lim}
                </p>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Folded Reading Coverage & Custody Details */}
      <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/65 px-3 py-2 text-[12px]">
        <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
          阅读覆盖与资料保管说明（{basis.sourcesCustody.length} 项）
        </summary>
        <ul className="mt-2 mb-0 p-0 list-none space-y-1.5">
          {basis.sourcesCustody.map((s) => (
            <li key={s.relativePath} className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-mono text-mr-ink">
                {s.relativePath} <span className="text-mr-ink-muted">({s.roleLabel})</span>
              </span>
              <span className="text-mr-ink-secondary">{s.custodyNote}</span>
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}

/* ── 2. Shared FirstQuestionProgress Card (4-Stage Meter + Live Activity) ── */

export function FirstQuestionProgressCard({
  progress,
  stillMotion,
}: {
  progress: PreviewFirstQuestionProgress;
  stillMotion: boolean;
}) {
  return (
    <div
      data-testid="first-question-progress-card"
      className="rounded-[13px] border border-mr-border bg-mr-surface-subtle/65 p-3.5 space-y-3 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {progress.isLive ? (
            <LivePulseBeacon color="#5349D6" active={!stillMotion} size="sm" />
          ) : (
            <CheckCircle2 className="h-4 w-4 text-mr-committed-fg shrink-0" aria-hidden="true" />
          )}
          <span className="text-[13px] font-semibold text-mr-ink">
            {progress.headline}
          </span>
        </div>
        <div className="flex items-center gap-2 font-mono text-mr-ink-muted mr-tabular">
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{progress.elapsedLabel}</span>
          </span>
          <span>·</span>
          <span>{progress.freshnessLabel}</span>
        </div>
      </div>

      {/* 4-Step Horizontal Stage Meter */}
      <ol className="m-0 p-0 list-none grid grid-cols-2 sm:grid-cols-4 gap-2">
        {progress.steps.map((step, idx) => (
          <li
            key={step.key}
            className={cn(
              "flex items-center gap-1.5 rounded-[9px] border px-2.5 py-1.5 font-medium",
              step.status === "current"
                ? "border-mr-accent bg-mr-accent-soft/60 text-mr-accent-fg-soft font-semibold"
                : step.status === "done"
                  ? "border-mr-committed-border bg-mr-committed-bg/65 text-mr-committed-fg"
                  : step.status === "skipped"
                    ? "border-mr-divider bg-white/60 text-mr-ink-muted"
                    : "border-mr-divider bg-white text-mr-ink-secondary",
            )}
          >
            {step.status === "done" ? (
              <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            ) : step.status === "current" ? (
              <Loader2
                className={cn("h-3.5 w-3.5 shrink-0", !stillMotion && "animate-spin")}
                aria-hidden="true"
              />
            ) : step.status === "skipped" ? (
              <SkipForward className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <span className="font-mono">{idx + 1}.</span>
            )}
            <span className="truncate">{step.label}</span>
          </li>
        ))}
      </ol>

      {progress.deepfetchSummary ? (
        <div className="rounded-[9px] border border-mr-committed-border/80 bg-white px-3 py-2 space-y-1">
          <div className="font-semibold text-mr-committed-fg">
            补充检索完成：本轮保留 {progress.deepfetchSummary.paperCount} 篇论文，
            {progress.deepfetchSummary.fulltextCount} 篇有全文
          </div>
          {progress.deepfetchSummary.limitations.map((lim, idx) => (
            <p key={idx} className="m-0 text-mr-ink-secondary">
              {lim}
            </p>
          ))}
        </div>
      ) : null}

      {progress.events.length > 0 ? (
        <details open={progress.isLive} className="rounded-[9px] border border-mr-divider bg-white px-3 py-2">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            {progress.isLive
              ? `实时活动记录（${progress.events.length} 条）`
              : `查看本轮起草与检索活动记录（${progress.events.length} 条）`}
          </summary>
          <ul className="mt-2 mb-0 p-0 list-none space-y-1.5 font-mono">
            {progress.events.map((ev, i) => (
              <li key={i} className="flex items-start gap-2 text-mr-ink-secondary">
                <span className="text-mr-ink-muted shrink-0 mr-tabular">{ev.time}</span>
                <span className="font-sans text-mr-ink">{ev.label}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

/* ── 3. Shared WorkMaterialReferences List (with Honest Disclosure) ── */

export function WorkMaterialReferencesList({
  items,
  onToggleHidden,
  onRemove,
}: {
  items: readonly PreviewMaterialReference[];
  onToggleHidden?: (ref: string) => void;
  onRemove?: (ref: string) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div className="space-y-2">
      {items.map((mat) => (
        <div
          key={mat.referenceRef}
          className="rounded-[11px] border border-mr-divider bg-white px-3 py-2.5 text-[12px] space-y-1.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              {mat.kind === "directory" ? (
                <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
              ) : mat.kind === "upload" ? (
                <Upload className="h-4 w-4 text-mr-stage-plan shrink-0" aria-hidden="true" />
              ) : (
                <FileText className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
              )}
              <span className="font-semibold text-[13px] text-mr-ink truncate">
                {mat.displayName}
              </span>
              <Badge tone="neutral">
                {mat.kind === "directory"
                  ? "材料目录"
                  : mat.kind === "upload"
                    ? "本地上传"
                    : "研究文件"}
              </Badge>
              <Badge tone={mat.readState === "read" ? "committed" : "pending"}>
                {mat.readState === "read" ? "已读取" : "已保存"}
              </Badge>
              {mat.hiddenFromResearch ? (
                <Badge tone="cancelled">对研究隐藏</Badge>
              ) : null}
            </div>

            <div className="flex items-center gap-1 shrink-0">
              {onToggleHidden ? (
                <button
                  type="button"
                  onClick={() => onToggleHidden(mat.referenceRef)}
                  className="inline-flex items-center gap-1 rounded-[7px] px-2 py-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                >
                  {mat.hiddenFromResearch ? (
                    <>
                      <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>恢复可见</span>
                    </>
                  ) : (
                    <>
                      <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>设为隐藏</span>
                    </>
                  )}
                </button>
              ) : null}
              {onRemove ? (
                <button
                  type="button"
                  onClick={() => onRemove(mat.referenceRef)}
                  aria-label={`移除材料 ${mat.displayName}`}
                  className="inline-flex h-6 w-6 items-center justify-center rounded-[7px] text-mr-ink-muted hover:bg-mr-blocker-bg hover:text-mr-blocker-fg cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              ) : null}
            </div>
          </div>

          <div className="font-mono text-mr-ink-muted truncate">{mat.absolutePath}</div>
          {mat.description ? (
            <p className="m-0 text-mr-ink-secondary">{mat.description}</p>
          ) : null}

          <details className="text-mr-ink-muted">
            <summary className="cursor-pointer hover:text-mr-ink select-none">
              来源与读取记录
            </summary>
            <div className="mt-1.5 rounded-[8px] bg-mr-surface-subtle p-2 space-y-1">
              <div className="flex items-center gap-1.5 text-mr-ink-secondary">
                <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>读取记录不代表理解或研究采用。</span>
              </div>
              <div className="font-mono">
                引用编号：{mat.referenceRef} · 宿主机：{mat.hostLabel ?? "lab-a100-node01 (linux)"}
              </div>
              {mat.readRangesNote ? <div>{mat.readRangesNote}</div> : null}
            </div>
          </details>
        </div>
      ))}
    </div>
  );
}

/* ── 4. Shared ServerMaterialPicker Modal (选择服务器上的原始材料) ── */

export function ServerMaterialPickerModal({
  open,
  onOpenChange,
  onConfirmSelection,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmSelection: (item: PreviewMaterialReference) => void;
}) {
  const [pathInput, setPathInput] = React.useState("/data");
  const [selectedPath, setSelectedPath] = React.useState<string>(
    SAMPLE_SERVER_ENTRIES[0].path,
  );
  const [description, setDescription] = React.useState("");

  const selectedEntry =
    SAMPLE_SERVER_ENTRIES.find((e) => e.path === selectedPath) ??
    SAMPLE_SERVER_ENTRIES[0];

  const handleConfirm = () => {
    const chosen = selectedEntry;
    onConfirmSelection({
      referenceRef: `mref_${Date.now().toString(36).slice(-6)}`,
      kind: chosen.kind,
      displayName: chosen.name,
      absolutePath: chosen.path,
      description:
        description.trim() || "通过服务器材料选择器关联的只读原始材料。",
      readState: "saved",
      hostLabel: "lab-a100-node01 · Linux x86_64 · 运行账户 research",
    });
    setDescription("");
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="server-material-picker-dialog"
        className="max-w-[min(680px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex items-center gap-2 text-[12px] font-semibold text-mr-accent-fg-soft">
            <Server className="h-3.5 w-3.5" aria-hidden="true" />
            <span>服务器只读材料浏览</span>
          </div>
          <DialogTitle>选择服务器上的原始材料</DialogTitle>
          <DialogDescription>
            选择仅检查来源元数据，不复制原始大文件；使用表单提交保存后才会关联到当前草稿。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-3 space-y-3 text-[12px]">
          {/* Server Identity Strip */}
          <dl className="m-0 grid grid-cols-3 gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle p-2.5">
            <div>
              <dt className="text-mr-ink-muted">服务器</dt>
              <dd className="m-0 font-mono font-semibold text-mr-ink">lab-a100-node01</dd>
            </div>
            <div>
              <dt className="text-mr-ink-muted">系统</dt>
              <dd className="m-0 font-mono text-mr-ink">Linux x86_64</dd>
            </div>
            <div>
              <dt className="text-mr-ink-muted">运行账户</dt>
              <dd className="m-0 font-mono text-mr-ink">research（只读挂载）</dd>
            </div>
          </dl>

          {/* Absolute Path Bar */}
          <div className="flex items-center gap-2">
            <Input
              aria-label="服务器绝对路径"
              value={pathInput}
              onChange={(e) => setPathInput(e.target.value)}
              className="h-9 font-mono text-[12px]"
            />
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPathInput("/data")}
            >
              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              <span>打开目录</span>
            </Button>
          </div>

          {/* Native-order Directory Listing */}
          <div className="rounded-[11px] border border-mr-divider overflow-hidden divide-y divide-mr-divider">
            <div className="flex items-center justify-between bg-mr-surface-subtle px-3 py-1.5 text-mr-ink-muted">
              <span>原生顺序 · 子目录尚未展开</span>
              <span className="font-mono">共 {SAMPLE_SERVER_ENTRIES.length} 项</span>
            </div>
            {SAMPLE_SERVER_ENTRIES.map((entry) => {
              const checked = selectedPath === entry.path;
              return (
                <label
                  key={entry.path}
                  className={cn(
                    "flex items-center justify-between gap-3 px-3 py-2 cursor-pointer transition-colors",
                    checked ? "bg-mr-accent-soft/45" : "bg-white hover:bg-mr-surface-subtle",
                  )}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <input
                      type="radio"
                      name="server-material-choice"
                      checked={checked}
                      onChange={() => setSelectedPath(entry.path)}
                      className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                    />
                    {entry.kind === "directory" ? (
                      <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                    ) : (
                      <FileText className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
                    )}
                    <div className="min-w-0">
                      <div className="font-mono font-semibold text-mr-ink truncate">
                        {entry.path}
                      </div>
                      <div className="text-mr-ink-muted truncate">{entry.meta}</div>
                    </div>
                  </div>
                  <ChevronRight className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                </label>
              );
            })}
          </div>

          <label className="block space-y-1">
            <span className="font-semibold text-mr-ink-secondary">
              原始材料说明（提交时保留原文）
            </span>
            <Textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="说明材料的内容、用途或背景，例如：这是第二家医院的 125Hz 匿名化测试集。"
            />
          </label>
        </div>

        <DialogFooter className="mt-4">
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            data-testid="confirm-server-material-btn"
            onClick={handleConfirm}
          >
            <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
            <span>使用所选材料</span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ── 5. Shared Question 5-Field Metadata & Validation Helper ─────── */

export type Question5Fields = {
  title: string;
  objective: string;
  completion_criteria: string;
  background: string;
  scope_and_constraints: string;
};

export const QUESTION_5_FIELD_SPECS: ReadonlyArray<{
  key: keyof Question5Fields;
  label: string;
  questLabel: string;
  required: boolean;
  rows: number;
  fullWidth?: boolean;
  placeholder: string;
}> = [
  {
    key: "title",
    label: "问题标题",
    questLabel: "首问题标题",
    required: true,
    rows: 1,
    fullWidth: true,
    placeholder: "简短、稳定的导航标题，例如：跨被试 EEG 睡眠分期域偏移机制与低样本校准",
  },
  {
    key: "objective",
    label: "核心目标 / 研究问题",
    questLabel: "首问题核心目标",
    required: true,
    rows: 3,
    placeholder: "要解决的研究问题或要达成的核心里程碑目标。",
  },
  {
    key: "completion_criteria",
    label: "完成标准",
    questLabel: "首问题完成标准",
    required: true,
    rows: 3,
    placeholder: "客观验收/完成标准，保留题意已有的真实要求，不预定正结果。",
  },
  {
    key: "background",
    label: "背景上下文",
    questLabel: "首问题背景上下文",
    required: false,
    rows: 3,
    placeholder: "按需补充理解问题所需的背景，可留空。",
  },
  {
    key: "scope_and_constraints",
    label: "范围与约束",
    questLabel: "首问题范围与约束",
    required: false,
    rows: 3,
    placeholder:
      "按需写适用范围、排除项与会改变题意的真实约束及来源；普通实施偏好不作为硬约束。可留空。",
  },
];

const PLACEHOLDER_TEXTS = new Set([
  "unknown",
  "not_applicable",
  "not applicable",
  "n/a",
  "na",
  "tbd",
  "none",
  "null",
  "-",
  "无",
  "暂无",
  "待定",
  "略",
]);

export function isMeaningfulField(value: string): boolean {
  const cleaned = value.trim();
  if (!cleaned) return false;
  return !PLACEHOLDER_TEXTS.has(cleaned.toLowerCase());
}

export function ValidationHint({ ok, text }: { ok: boolean; text: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 text-[12px] font-medium",
        ok ? "text-mr-committed-fg" : "text-mr-caution-fg",
      )}
    >
      {ok ? (
        <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      )}
      <span>{text}</span>
    </span>
  );
}
