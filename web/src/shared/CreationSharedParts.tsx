import * as React from "react";
import {
  AlertCircle,
  BookOpenCheck,
  Check,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  FileText,
  Folder,
  Info,
  Loader2,
  SkipForward,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { Badge } from "@/design-system/ui";
import { LivePulseBeacon } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";

export type WorkMaterialReferenceItem = {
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

export type CreationUnderstandingView = {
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

export type ProgressStepStatus = "done" | "skipped" | "current" | "pending";

export type FirstQuestionProgressView = {
  headline: string;
  elapsedLabel: string;
  freshnessLabel: string;
  isLive: boolean;
  steps: ReadonlyArray<{
    key: "materials" | "deepfetch" | "basis" | "draft";
    label: string;
    status: ProgressStepStatus;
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
    sequence?: number;
  }>;
};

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
  basis: CreationUnderstandingView;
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

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5 text-[12px]">
        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">材料概览</div>
          {basis.materials.length === 0 ? (
            <p className="m-0 text-mr-ink-muted">尚未记录具体材料摘要。</p>
          ) : (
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
          )}
        </div>

        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">关键发现（区分直接观察与推断）</div>
          {basis.keyFindings.length === 0 ? (
            <p className="m-0 text-mr-ink-muted">暂无关键发现条目。</p>
          ) : (
            <ul className="m-0 p-0 list-none space-y-2">
              {basis.keyFindings.map((f, idx) => (
                <li key={idx} className="space-y-1">
                  <div className="flex items-center gap-1.5">
                    <Badge tone={f.kind === "observed" ? "committed" : "accent"} className="py-0">
                      {f.kind === "observed" ? "直接观察" : "推断"}
                    </Badge>
                    {f.sources.length > 0 ? (
                      <span className="font-mono text-mr-ink-muted truncate">
                        {f.sources.join(" · ")}
                      </span>
                    ) : null}
                  </div>
                  <p className="m-0 leading-[1.5] text-mr-ink">{f.text}</p>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-[11px] border border-mr-divider bg-white p-3 space-y-2">
          <div className="font-semibold text-mr-ink">缺口与冲突</div>
          {basis.gapsAndConflicts.length === 0 ? (
            <p className="m-0 text-mr-ink-muted">暂未发现显著缺口或冲突。</p>
          ) : (
            <ul className="m-0 p-0 list-none space-y-2">
              {basis.gapsAndConflicts.map((g, idx) => (
                <li key={idx} className="space-y-0.5">
                  <p className="m-0 leading-[1.5] text-mr-ink">{g.text}</p>
                  {g.sources.length > 0 ? (
                    <div className="font-mono text-mr-ink-muted">
                      来源：{g.sources.join(" · ")}
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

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
                {c.citations.length > 0 ? (
                  <span className="font-mono text-mr-ink-muted">
                    {c.citations.join(" · ")}
                  </span>
                ) : null}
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

      {basis.sourcesCustody.length > 0 ? (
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
      ) : null}
    </section>
  );
}

export function FirstQuestionProgressCard({
  progress,
  stillMotion,
}: {
  progress: FirstQuestionProgressView;
  stillMotion: boolean;
}) {
  return (
    <div
      data-testid="first-question-progress"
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

      <ol
        role="progressbar"
        aria-label="首问题准备进度"
        className="m-0 p-0 list-none grid grid-cols-2 sm:grid-cols-4 gap-2"
      >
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

      {progress.currentWorkText ? (
        <div className="rounded-[9px] border border-mr-accent-border/70 bg-mr-accent-soft/30 px-3 py-2 text-mr-ink">
          {progress.currentWorkText}
        </div>
      ) : null}

      {progress.deepfetchSummary ? (
        <div
          data-testid="deepfetch-summary"
          className="rounded-[9px] border border-mr-committed-border/80 bg-white px-3 py-2 space-y-1"
        >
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
        <details
          open={progress.isLive}
          data-testid="deepfetch-live-events"
          className="rounded-[9px] border border-mr-divider bg-white px-3 py-2"
        >
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            {progress.isLive
              ? `实时活动记录（${progress.events.length} 条）`
              : `查看本轮起草与检索活动记录（${progress.events.length} 条）`}
          </summary>
          <ul
            role="log"
            aria-label="第一问最近活动"
            className="mt-2 mb-0 p-0 list-none space-y-1.5 font-mono max-h-[220px] overflow-y-auto mr-pane-scroll"
          >
            {progress.events.map((ev, i) => (
              <li
                key={ev.sequence ?? i}
                data-sequence={ev.sequence}
                className={cn(
                  "flex items-start gap-2",
                  ev.status === "failed" ? "text-mr-blocker-fg" : "text-mr-ink-secondary",
                )}
              >
                <span className="text-mr-ink-muted shrink-0 mr-tabular">{ev.time}</span>
                <span className={cn("font-sans", ev.status === "failed" ? "text-mr-blocker-fg" : "text-mr-ink")}>
                  {ev.label}
                </span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

export function WorkMaterialReferencesList({
  items,
  onToggleHidden,
  onRemove,
  busyRef,
}: {
  items: readonly WorkMaterialReferenceItem[];
  onToggleHidden?: (ref: string) => void;
  onRemove?: (ref: string) => void;
  busyRef?: string | null;
}) {
  if (items.length === 0) return null;
  return (
    <div className="space-y-2">
      {items.map((mat) => {
        const isBusy = busyRef === mat.referenceRef;
        return (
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
                    disabled={isBusy}
                    onClick={() => onToggleHidden(mat.referenceRef)}
                    className="inline-flex items-center gap-1 rounded-[7px] px-2 py-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer disabled:opacity-50"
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
                    disabled={isBusy}
                    onClick={() => onRemove(mat.referenceRef)}
                    aria-label={`移除材料 ${mat.displayName}`}
                    className="inline-flex h-6 w-6 items-center justify-center rounded-[7px] text-mr-ink-muted hover:bg-mr-blocker-bg hover:text-mr-blocker-fg cursor-pointer disabled:opacity-50"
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
                  引用编号：{mat.referenceRef}
                  {mat.hostLabel ? ` · 宿主机：${mat.hostLabel}` : ""}
                </div>
                {mat.readRangesNote ? <div>{mat.readRangesNote}</div> : null}
              </div>
            </details>
          </div>
        );
      })}
    </div>
  );
}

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
    placeholder: "简短、稳定的导航标题",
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
