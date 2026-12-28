import * as React from "react";
import {
  Activity,
  Cpu,
  FilePlus2,
  FolderOpen,
  HardDrive,
  History,
  KeyRound,
  Languages,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import type { QuestCompletionView } from "@/api";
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
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "@/design-system/ui";
import {
  MetaTrace,
  QuestCompletionCard,
  RecorderSummaryNode,
  STAGE_META,
  StageSkeletonBlock,
} from "@/design-system/mr";
import type {
  GoalRevisionHistoryEntry,
  PreviewQuestionNodeData,
  PreviewStageNodeData,
} from "../scenarios";

/* ── 0. Question Overview Dialog (triggered from top context row) ─── */
export function QuestionOverviewDialog({
  open,
  onOpenChange,
  question,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  question: PreviewQuestionNodeData | null;
}) {
  if (!question) return null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="question-overview-dialog"
        className="max-w-[min(660px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex items-center gap-2 mb-0.5">
            <Badge tone="bundle">当前研究问题概览</Badge>
            {question.recorderNode.milestone ? (
              <Badge tone="accent" className="gap-1">
                <MetaTrace variant="milestone" className="h-3.5 w-3.5" />
                <span>★ 重要发现</span>
              </Badge>
            ) : null}
          </div>
          <DialogTitle>{question.title}</DialogTitle>
          <DialogDescription>
            汇总本子课题跨轮核心脉络与已开展轮次（共 {question.cycles.length} 轮）。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          <RecorderSummaryNode node={question.recorderNode} />

          <div className="space-y-2">
            <div className="text-[12px] font-semibold text-mr-ink-secondary">
              已开展研究轮次
            </div>
            <ul className="m-0 p-0 list-none divide-y divide-mr-divider border-t border-mr-divider">
              {question.cycles.map((c) => (
                <li key={c.cycleRef} className="py-2.5 space-y-1 text-[13px]">
                  <div className="flex items-center gap-2 font-semibold text-mr-ink">
                    <span className="font-mono text-[12px] text-mr-accent-fg-soft">
                      C{c.ordinal}
                    </span>
                    <span>{c.title}</span>
                  </div>
                  {c.recorderNode.summary ? (
                    <p className="m-0 text-[12px] leading-[1.58] text-mr-ink-secondary">
                      {c.recorderNode.summary}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── 1. M1 Quest Completion Modal ─────────────────────────────────── */
export function QuestCompletionModal({
  open,
  onOpenChange,
  view,
  onDecision,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  view: QuestCompletionView | null;
  onDecision: (
    decision: "confirmed" | "rejected",
    acknowledgePendingGuidance: boolean,
  ) => Promise<void>;
}) {
  const [busyDecision, setBusyDecision] = React.useState<
    "confirmed" | "rejected" | null
  >(null);

  if (!view) return null;

  const handleDecision = async (
    decision: "confirmed" | "rejected",
    ack: boolean,
  ) => {
    setBusyDecision(decision);
    try {
      await onDecision(decision, ack);
    } finally {
      setBusyDecision(null);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="quest-completion-modal"
        className="max-w-[min(780px,calc(100vw-2rem))] p-0 overflow-hidden"
      >
        <DialogHeader className="m-0 rounded-none px-6 py-4">
          <DialogTitle>项目结题与交付审阅</DialogTitle>
          <DialogDescription>
            对照原始研究目标、完成标准与拟交付文件清单，决定正式归档结束或退回继续评估。
          </DialogDescription>
        </DialogHeader>
        <div className="p-5 max-h-[76vh] overflow-y-auto mr-pane-scroll">
          <QuestCompletionCard
            view={view}
            busyDecision={busyDecision}
            onDecision={handleDecision}
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── 2. Compact Top-Bar Goal Revision History Dialog ─────────────── */
export function GoalHistoryDialog({
  open,
  onOpenChange,
  history,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  history: readonly GoalRevisionHistoryEntry[];
}) {
  const current = history[0] ?? null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="goal-history-dialog"
        className="max-w-[min(680px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex items-center gap-2 mb-0.5">
            <Badge tone="accent">当前生效 {current?.version ?? "v1"}</Badge>
            <span className="font-mono text-[12px] text-mr-ink-muted">
              {current?.revisionRef}
            </span>
          </div>
          <DialogTitle>当前研究目标与版本演进</DialogTitle>
          <DialogDescription>
            研究目标允许随跨轮证据合理演进；所有历史修订均完整留痕，不会覆盖既有科学事实。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          {current ? (
            <div className="rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/30 p-4 space-y-2.5">
              <div className="text-[14px] font-semibold text-mr-ink leading-[1.5]">
                {current.goal}
              </div>
              <dl className="m-0 grid grid-cols-1 gap-2.5 text-[13px] leading-[1.55]">
                <div>
                  <dt className="text-[12px] font-medium text-mr-ink-muted">研究背景</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink-secondary">{current.background}</dd>
                </div>
                <div>
                  <dt className="text-[12px] font-medium text-mr-ink-muted">完成标准</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink-secondary">
                    {current.completionCriteria}
                  </dd>
                </div>
                <div>
                  <dt className="text-[12px] font-medium text-mr-ink-muted">本版调整依据</dt>
                  <dd className="m-0 mt-0.5 text-mr-ink">{current.rationale}</dd>
                </div>
              </dl>
            </div>
          ) : null}

          {history.length > 1 ? (
            <div className="space-y-2">
              <div className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-mr-ink-secondary">
                <History className="h-3.5 w-3.5" aria-hidden="true" />
                <span>目标修订历史（v1 → {current?.version}）</span>
              </div>
              <ol className="m-0 p-0 list-none space-y-2">
                {history.map((entry, idx) => (
                  <li
                    key={entry.revisionRef}
                    className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/70 p-3 space-y-1 text-[12px]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                        <Badge tone={idx === 0 ? "committed" : "neutral"}>
                          {entry.version}
                        </Badge>
                        <span className="font-mono text-mr-ink-muted">
                          {entry.revisionRef}
                        </span>
                      </span>
                      <span className="font-mono text-mr-ink-muted mr-tabular">
                        {entry.updatedAt}
                      </span>
                    </div>
                    <p className="m-0 text-[13px] text-mr-ink">{entry.goal}</p>
                    <p className="m-0 text-mr-ink-secondary">
                      调整说明：{entry.rationale}
                    </p>
                  </li>
                ))}
              </ol>
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ── 3. Stage Formal Result Dialog ────────────────────────────────── */
export function StageResultDialog({
  stageData,
  onClose,
}: {
  stageData: PreviewStageNodeData | null;
  onClose: () => void;
}) {
  const meta = stageData ? STAGE_META[stageData.stage] : null;

  return (
    <Dialog open={Boolean(stageData)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        data-testid="stage-result-dialog"
        className="max-w-[min(740px,calc(100vw-2rem))]"
      >
        {stageData && meta ? (
          <>
            <DialogHeader>
              <div className="flex items-center gap-2 mb-0.5">
                <Badge tone={meta.tone}>
                  {meta.index} {meta.englishName}
                </Badge>
                <span className="text-[12px] text-mr-ink-muted">阶段正式结果</span>
              </div>
              <DialogTitle>{meta.label} · 完整结构化产物</DialogTitle>
              <DialogDescription>{meta.description}</DialogDescription>
            </DialogHeader>

            <div className="mt-4 space-y-4">
              <RecorderSummaryNode node={stageData.recorderNode} />

              {stageData.stage === "idea" && stageData.idea ? (
                <StageSkeletonBlock stage="idea" idea={stageData.idea} />
              ) : null}
              {stageData.stage === "plan" && stageData.plan ? (
                <StageSkeletonBlock stage="plan" plan={stageData.plan} />
              ) : null}
              {stageData.stage === "bundle" && stageData.bundleSummary ? (
                <StageSkeletonBlock
                  stage="bundle"
                  bundleSummary={stageData.bundleSummary}
                />
              ) : null}
              {stageData.stage === "reasoning" && stageData.reasoning ? (
                <StageSkeletonBlock
                  stage="reasoning"
                  reasoning={stageData.reasoning}
                />
              ) : null}
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

/* ── 4. Settings & Host Resource Monitor Right Sheet ──────────────── */
export function SettingsMonitorSheet({
  open,
  onOpenChange,
  stillMotion,
  onToggleStillMotion,
  outputLanguage,
  onChangeOutputLanguage,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  stillMotion: boolean;
  onToggleStillMotion: (still: boolean) => void;
  outputLanguage: "zh" | "en";
  onChangeOutputLanguage: (lang: "zh" | "en") => void;
}) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" data-testid="settings-monitor-sheet">
        <SheetHeader>
          <div className="flex items-center gap-2 text-[12px] text-mr-accent-fg-soft font-semibold">
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            <span>聚合控制台</span>
          </div>
          <SheetTitle>设置与运行监控</SheetTitle>
          <SheetDescription>
            集中收容运行条件、Codex 账户、宿主机资源监控与界面偏好，保持顶栏清爽专注。
          </SheetDescription>
        </SheetHeader>

        <SheetBody className="space-y-5">
          {/* 1. Host CPU / GPU Monitor */}
          <section className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/75 p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
                <Activity className="h-4 w-4 text-mr-running-fg" aria-hidden="true" />
                <span>宿主机 CPU · GPU 监控</span>
              </span>
              <Badge tone="committed" dot>
                采样正常
              </Badge>
            </div>

            <div className="space-y-2.5 mr-tabular">
              <ProgressBar
                label="GPU 0 · NVIDIA A100-SXM4-80GB 显存"
                value={43}
                readout="34.2 / 80.0 GiB"
                tone="running"
                size="sm"
              />
              <ProgressBar
                label="宿主机 CPU 利用率（32 核）"
                value={38}
                readout="38% · 负载 11.4"
                tone="plan"
                size="sm"
              />
              <ProgressBar
                label="工作区数据卷剩余容量"
                value={24}
                readout="可用 412 GiB"
                tone="committed"
                size="sm"
              />
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1 text-[12px] text-mr-ink-muted mr-tabular">
              <span className="inline-flex items-center gap-1">
                <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                <span>活跃子进程：2</span>
              </span>
              <span className="inline-flex items-center gap-1">
                <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
                <span>只读外链挂载正常</span>
              </span>
            </div>
          </section>

          {/* 2. Quest Runtime Conditions */}
          <section className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-2.5">
            <div className="text-[13px] font-semibold text-mr-ink">
              Quest 运行条件（软配置）
            </div>
            <dl className="m-0 grid grid-cols-2 gap-2.5 text-[12px]">
              <div className="rounded-[10px] bg-mr-surface-subtle p-2.5">
                <dt className="text-mr-ink-muted">研究风格</dt>
                <dd className="m-0 mt-0.5 font-semibold text-mr-ink">均衡探索（Balanced）</dd>
              </div>
              <div className="rounded-[10px] bg-mr-surface-subtle p-2.5">
                <dt className="text-mr-ink-muted">时间软预算（Appetite）</dt>
                <dd className="m-0 mt-0.5 font-semibold text-mr-ink mr-tabular">
                  4 小时（不强杀）
                </dd>
              </div>
              <div className="rounded-[10px] bg-mr-surface-subtle p-2.5">
                <dt className="text-mr-ink-muted">文献获取策略</dt>
                <dd className="m-0 mt-0.5 font-semibold text-mr-ink">开放获取优先 + 机构库</dd>
              </div>
              <div className="rounded-[10px] bg-mr-surface-subtle p-2.5">
                <dt className="text-mr-ink-muted">并行执行上限</dt>
                <dd className="m-0 mt-0.5 font-semibold text-mr-ink mr-tabular">
                  最多 2 个工作项
                </dd>
              </div>
            </dl>
          </section>

          {/* 3. Codex Account */}
          <section className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
                <KeyRound className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                <span>Codex 账户状态</span>
              </span>
              <Badge tone="committed">已认证</Badge>
            </div>
            <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
              当前主推理与编码会话正常运行；凭据仅驻留宿主机受控配置，绝不写入日志或提示词。
            </p>
          </section>

          {/* 4. Language & Motion Preferences */}
          <section className="rounded-[14px] border border-mr-border bg-mr-surface p-4 space-y-3">
            <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
              <Languages className="h-4 w-4 text-mr-ink-secondary" aria-hidden="true" />
              <span>语言与动效偏好</span>
            </div>

            <div className="flex items-center justify-between gap-3 text-[13px]">
              <div>
                <div className="font-medium text-mr-ink">静止画面模式</div>
                <div className="text-[12px] text-mr-ink-muted">
                  冻结心跳波、光谱流光与流式自动追加，便于专注阅读
                </div>
              </div>
              <Switch
                checked={stillMotion}
                onCheckedChange={onToggleStillMotion}
                aria-label="切换静止画面模式"
              />
            </div>

            <div className="flex items-center justify-between gap-3 border-t border-mr-divider pt-3 text-[13px]">
              <div className="font-medium text-mr-ink">研究输出语言</div>
              <div className="inline-flex rounded-[9px] bg-mr-surface-muted p-0.5 text-[12px]">
                <button
                  type="button"
                  onClick={() => onChangeOutputLanguage("zh")}
                  className={`rounded-[7px] px-2.5 py-1 cursor-pointer ${
                    outputLanguage === "zh"
                      ? "bg-mr-surface font-semibold text-mr-accent-fg-soft shadow-xs"
                      : "text-mr-ink-secondary"
                  }`}
                >
                  简体中文
                </button>
                <button
                  type="button"
                  onClick={() => onChangeOutputLanguage("en")}
                  className={`rounded-[7px] px-2.5 py-1 cursor-pointer ${
                    outputLanguage === "en"
                      ? "bg-mr-surface font-semibold text-mr-accent-fg-soft shadow-xs"
                      : "text-mr-ink-secondary"
                  }`}
                >
                  English
                </button>
              </div>
            </div>
          </section>
        </SheetBody>
      </SheetContent>
    </Sheet>
  );
}

/* ── 5. Clean First-Time Onboarding Empty View (routes straight to full QuestCreationModal) ── */
export function EmptyOnboardingView({
  onOpenFullQuestCreation,
  onLaunchDemoQuest,
}: {
  onOpenFullQuestCreation: (mode: "fresh" | "draft_ready") => void;
  onLaunchDemoQuest: () => void;
}) {
  return (
    <div
      data-testid="empty-onboarding-view"
      className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll px-4 py-8 flex items-start justify-center"
    >
      <div className="w-full max-w-[760px] rounded-[22px] border border-mr-border bg-mr-surface/95 shadow-mr-elevated overflow-hidden">
        <div className="mr-lumen-dialog-header border-b border-mr-border px-6 py-5 space-y-2">
          <div className="inline-flex items-center gap-2">
            <MetaTrace variant="signature" className="h-7 w-7" />
            <Badge tone="accent">研究空间已就绪</Badge>
          </div>
          <h1 className="m-0 text-[20px] leading-[1.35] font-semibold tracking-[-0.015em] text-mr-ink">
            开始一项新的长期自主研究，或续接未完成草稿
          </h1>
          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
            打开标准「创建 Quest」工作台，完整填写研究简报（目标/背景/边界）、探索风格与软预算、本机计算卡、文献全文与搜索源、服务器材料与第一问草案。
          </p>
        </div>

        <div className="p-6 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3">
              <div className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink">
                <FilePlus2 className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                <span>全新创建 Quest</span>
              </div>
              <p className="m-0 text-[12px] leading-[1.6] text-mr-ink-secondary">
                进入完整双栏创建表单（研究简报、GPU 检测、文献与检索源、起草第一问与确认预览），右侧研究助手全程协同。
              </p>
              <Button
                variant="primary"
                size="sm"
                onClick={() => onOpenFullQuestCreation("fresh")}
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                <span>打开创建 Quest 表单</span>
              </Button>
            </div>

            <div className="rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/30 p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink">
                  <FolderOpen className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                  <span>继续未完成草稿（1）</span>
                </span>
                <Badge tone="pending">修订 #3</Badge>
              </div>
              <p className="m-0 text-[12px] leading-[1.6] text-mr-ink-secondary">
                跨被试 EEG 睡眠分期域偏移机制与低样本校准策略（已挂接本地目录并完成 DeepFetch 与第一问起草）。
              </p>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => onOpenFullQuestCreation("draft_ready")}
              >
                <span>打开草稿并复核确认</span>
              </Button>
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-mr-divider pt-3 text-[12px] text-mr-ink-muted">
            <span>或直接切回已处于运行态的示例项目总览</span>
            <Button variant="outline" size="sm" onClick={onLaunchDemoQuest}>
              <span>进入运行中示例工作台</span>
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
