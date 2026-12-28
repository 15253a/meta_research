import * as React from "react";
import {
  ArrowUp,
  CheckCircle2,
  FolderOpen,
  GitBranchPlus,
  Loader2,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  Textarea,
} from "@/design-system/ui";
import { MetaTrace } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  CreationUnderstandingCard,
  isMeaningfulField,
  QUESTION_5_FIELD_SPECS,
  SAMPLE_CREATION_UNDERSTANDING,
  ServerMaterialPickerModal,
  ValidationHint,
  WorkMaterialReferencesList,
  type PreviewCreationUnderstanding,
  type PreviewMaterialReference,
  type Question5Fields,
} from "./CreationSharedParts";
import type { PreviewQuestionTreeNode } from "../scenarios";

type ManualChatTurn = {
  id: string;
  role: "user" | "assistant";
  content: string;
};

type StagedFileEntry = {
  id: string;
  kind: "upload" | "server";
  label: string;
  path: string;
  description: string;
};

/**
 * Full-fidelity Lumen Workspace 2.0 Manual Question Creation Modal.
 * Faithfully preserves the streamlined single-view flow from real `ManualCreation.tsx`:
 * - Inherited Quest Goal banner + Parent Question context bar
 * - Optional 1-sentence intent box for AI drafting (zero mandatory wall)
 * - Side-by-side Material Attachment (browser file upload + server multi-select) & AI Draft/Rewrite (with optional DeepFetch checkbox + live event stream)
 * - Conditional CreationUnderstanding card
 * - 5 QuestionContent fields (3 required, 2 optional) ready for direct submission
 * - Persistent Right Assistant ("问题起草助手 · 一起完善这个问题")
 */
export function ManualQuestionModal({
  open,
  onOpenChange,
  questTitle,
  questGoal,
  questBackground,
  questCompletionCriteria,
  parentNode,
  stillMotion,
  onConfirmAddQuestion,
  onToast,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  questTitle: string;
  questGoal: string;
  questBackground?: string;
  questCompletionCriteria?: string;
  parentNode: PreviewQuestionTreeNode | null;
  stillMotion: boolean;
  onConfirmAddQuestion: (
    parent: PreviewQuestionTreeNode,
    payload: {
      title: string;
      objective: string;
      completionCriteria: string;
      background: string;
      scopeAndConstraints: string;
      useDeepFetch: boolean;
    },
  ) => void;
  onToast: (msg: string) => void;
}) {
  const [intent, setIntent] = React.useState("");
  const [useDeepFetch, setUseDeepFetch] = React.useState(false);
  const [aiRunning, setAiRunning] = React.useState(false);
  const [deepfetchEvents, setDeepfetchEvents] = React.useState<
    Array<{ status: "completed" | "running"; label: string }>
  >([]);
  const [understanding, setUnderstanding] =
    React.useState<PreviewCreationUnderstanding | null>(null);

  const [fields, setFields] = React.useState<Question5Fields>({
    title: "",
    objective: "",
    completion_criteria: "",
    background: "",
    scope_and_constraints: "",
  });

  // Materials: both browser multi-upload & server multi-select
  const [stagedMaterials, setStagedMaterials] = React.useState<StagedFileEntry[]>([]);
  const [savedMaterials, setSavedMaterials] = React.useState<PreviewMaterialReference[]>([]);
  const [pickerOpen, setPickerOpen] = React.useState(false);

  // Right sidebar chat ("问题起草助手")
  const [chatTurns, setChatTurns] = React.useState<ManualChatTurn[]>([]);
  const [chatInput, setChatInput] = React.useState("");

  React.useEffect(() => {
    if (!open) return;
    setIntent("");
    setUseDeepFetch(false);
    setAiRunning(false);
    setDeepfetchEvents([]);
    setUnderstanding(null);
    setFields({
      title: "",
      objective: "",
      completion_criteria: "",
      background: "",
      scope_and_constraints: "",
    });
    setStagedMaterials([]);
    setSavedMaterials([]);
    setChatTurns([]);
    setChatInput("");
  }, [open, parentNode?.questionRef]);

  const requiredComplete =
    isMeaningfulField(fields.title) &&
    isMeaningfulField(fields.objective) &&
    isMeaningfulField(fields.completion_criteria);

  const canConfirm = Boolean(parentNode) && requiredComplete && !aiRunning;

  const handleFileUploadSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.currentTarget.files;
    if (!files || files.length === 0) return;
    const next: StagedFileEntry[] = Array.from(files).map((f, idx) => ({
      id: `up_${Date.now()}_${idx}`,
      kind: "upload",
      label: f.name,
      path: `local-upload://${f.name}`,
      description: `本地上传文件（${Math.max(1, Math.round(f.size / 1024))} KB）`,
    }));
    setStagedMaterials((prev) => [...prev, ...next]);
    e.currentTarget.value = "";
  };

  const handleSaveStagedMaterials = () => {
    if (stagedMaterials.length === 0) return;
    const converted: PreviewMaterialReference[] = stagedMaterials.map((s) => ({
      referenceRef: `mref_${s.id.slice(-6)}`,
      kind: s.kind === "upload" ? "upload" : "directory",
      displayName: s.label,
      absolutePath: s.path,
      description: s.description,
      readState: "saved",
    }));
    setSavedMaterials((prev) => [...prev, ...converted]);
    setStagedMaterials([]);
    onToast(`已保存 ${converted.length} 项附带材料到本问题草稿。`);
  };

  const handleRequestAiDraft = () => {
    if (!parentNode || aiRunning) return;
    setAiRunning(true);
    setDeepfetchEvents([
      {
        status: "running",
        label: useDeepFetch
          ? "正在结合当前总目标、父题与 DeepFetch 文献检索生成结构化草稿…"
          : "正在结合当前总目标、父题上下文与已提供材料生成结构化草稿…",
      },
    ]);

    window.setTimeout(() => {
      const seedIdea =
        intent.trim() ||
        "针对跨医院单导联缺失场景评估轻量化频域插值校准的鲁棒性边界";
      const shortTitle =
        seedIdea.length > 26 ? `${seedIdea.slice(0, 26)}…` : seedIdea;

      setFields({
        title: `Q1.4 · ${shortTitle}`,
        objective: `在「${parentNode.title}」基础上，${seedIdea}，明确该方法在真实临床缺失模式下的收益上限与失效条件。`,
        completion_criteria:
          "完成 5 折跨被试对照与单导联缺失 5% / 15% / 30% 压力消融，输出精确指标与定性边界说明。",
        background:
          "现有四频段归一化在完整双导联上表现稳定，但实际临床记录常伴随短时单导联接触不良。",
        scope_and_constraints:
          "沿用现有匿名只读队列与零额外推理延迟约束，不引入重训大模型。",
      });

      setDeepfetchEvents(
        useDeepFetch
          ? [
              { status: "completed", label: "读取自动继承的项目总目标与上游父题定义" },
              { status: "completed", label: "DeepFetch 检索跨医院单导联缺失相关文献（保留 6 篇）" },
              { status: "completed", label: "已自动填入下方 5 个研究问题字段（可自由修改）" },
            ]
          : [
              { status: "completed", label: "读取自动继承的项目总目标、父题与已关联材料" },
              { status: "completed", label: "已自动填入下方 5 个研究问题字段（可自由修改）" },
            ],
      );

      if (useDeepFetch || savedMaterials.length > 0) {
        setUnderstanding({
          ...SAMPLE_CREATION_UNDERSTANDING,
          kind: useDeepFetch ? "literature_revised" : "prepared",
        });
      }

      setChatTurns((prev) => [
        ...prev,
        {
          id: `ma_${Date.now()}`,
          role: "assistant",
          content:
            "已根据总目标与父题为你起草了 5 项结构化内容并填入左侧表单。你可以直接微调完成标准或范围约束，确认无误后点右下角「确认添加问题」即可直接写入问题树。",
        },
      ]);
      setAiRunning(false);
    }, 550);
  };

  const handleSendChat = () => {
    const text = chatInput.trim();
    if (!text) return;
    setChatInput("");
    setChatTurns((prev) => [
      ...prev,
      { id: `mu_${Date.now()}`, role: "user", content: text },
      {
        id: `ma_${Date.now() + 1}`,
        role: "assistant",
        content:
          "好主意——建议把这条边界直接写进左侧「完成标准」或「范围与约束」里，保持客观可检验且不预定正结果；写完 3 项必填即可直接添加。",
      },
    ]);
  };

  const stepLabel = aiRunning ? "正在补充检索与起草" : "填写研究问题";

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          data-testid="manual-question-modal"
          className="max-w-[min(1140px,calc(100vw-2rem))] h-[min(830px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
        >
          {/* ── Header ── */}
          <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 pr-12 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-mr-accent text-white font-mono text-[14px] font-bold shadow-xs">
                Q?
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <DialogTitle className="text-[16px]">新建研究问题</DialogTitle>
                  <Badge tone="neutral" className="max-w-[260px]">
                    <span className="truncate">当前项目 · {questTitle}</span>
                  </Badge>
                  <Badge
                    tone={aiRunning ? "running" : "accent"}
                    dot
                    pulse={aiRunning && !stillMotion}
                  >
                    {stepLabel}
                  </Badge>
                </div>
                <DialogDescription className="mt-0.5 text-[12px]">
                  自动继承当前项目配置与最新研究目标，补充后即可直接加入问题树（无需等待前置审批）。
                </DialogDescription>
              </div>
            </div>
          </div>

          {/* ── 2-Column Body: Left Streamlined Form | Right 320px 问题起草助手 ── */}
          <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_320px] overflow-hidden bg-[#F8FAFD]">
            {/* LEFT FORM */}
            <div className="min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-4">
              {/* 1. Inherited Quest Goal Banner */}
              <section
                data-testid="manual-inherited-goal-banner"
                className="rounded-[14px] border border-mr-accent-border/80 bg-gradient-to-r from-[#F4F3FF] via-white to-white p-3.5 space-y-1.5 text-[12px]"
              >
                <div className="font-semibold text-mr-accent-fg-soft">
                  当前研究总目标（自动继承）
                </div>
                <p className="m-0 text-[13px] font-medium leading-[1.55] text-mr-ink">
                  {questGoal}
                </p>
                {questBackground ? (
                  <p className="m-0 text-mr-ink-secondary">
                    <strong className="font-medium text-mr-ink">研究背景：</strong>
                    {questBackground}
                  </p>
                ) : null}
                {questCompletionCriteria ? (
                  <p className="m-0 text-mr-ink-secondary">
                    <strong className="font-medium text-mr-ink">完成判定：</strong>
                    {questCompletionCriteria}
                  </p>
                ) : null}
              </section>

              {/* 2. Parent Question Context Bar */}
              {parentNode ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[11px] border border-mr-border bg-white px-3.5 py-2 text-[12px]">
                  <div className="flex items-center gap-2 min-w-0">
                    <GitBranchPlus
                      className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                      aria-hidden="true"
                    />
                    <span className="text-mr-ink-muted shrink-0">关联上游问题：</span>
                    <span className="font-semibold text-mr-ink truncate">
                      将在「{parentNode.title}」下添加此研究问题
                    </span>
                  </div>
                  <span className="font-mono text-mr-ink-muted shrink-0">
                    {parentNode.questionRef}
                  </span>
                </div>
              ) : null}

              {/* 3. Optional Intent Box */}
              <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-mr-ink">
                    补充思路或一句话说明
                  </span>
                  <span className="text-mr-ink-muted">可选 · 仅用于辅助 AI 起草</span>
                </div>
                <Textarea
                  aria-label="补充思路或一句话说明"
                  rows={2}
                  value={intent}
                  onChange={(e) => setIntent(e.target.value)}
                  placeholder="可选：简要描述你想探讨的新方向，便于 AI 帮你生成下方 5 个问题字段；你也可以直接手填下方 5 个字段。"
                  className="text-[13px]"
                />
              </section>

              {/* 4. 2-Column Action Cards: 附带材料 + AI 辅助生成/重写 */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                {/* Left Card: Materials (Upload + Server Multi-Select) */}
                <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2.5 flex flex-col justify-between">
                  <div className="space-y-2">
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">
                        附带材料（可选）
                      </div>
                      <p className="m-0 mt-0.5 text-mr-ink-muted">
                        支持直接上传本地文件，或从服务器路径多选材料供理解与研究使用。
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <label className="inline-flex h-8 items-center gap-1.5 rounded-[9px] border border-mr-border bg-mr-surface-subtle px-2.5 font-medium text-mr-ink hover:bg-white cursor-pointer transition-colors">
                        <Upload className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
                        <span>上传本地文件</span>
                        <input
                          type="file"
                          multiple
                          onChange={handleFileUploadSelect}
                          className="sr-only"
                        />
                      </label>

                      <Button
                        variant="outline"
                        size="sm"
                        data-testid="manual-pick-server-material-btn"
                        onClick={() => setPickerOpen(true)}
                      >
                        <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>选择服务器路径</span>
                      </Button>
                    </div>

                    {stagedMaterials.length > 0 ? (
                      <div className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/45 p-2.5 space-y-2">
                        <div className="flex flex-wrap gap-1.5">
                          {stagedMaterials.map((s) => (
                            <span
                              key={s.id}
                              className="inline-flex items-center gap-1 rounded-[7px] border border-mr-divider bg-white px-2 py-0.5 text-mr-ink"
                            >
                              <span className="max-w-[160px] truncate font-mono">
                                {s.label}
                              </span>
                              <button
                                type="button"
                                aria-label={`移除 ${s.label}`}
                                onClick={() =>
                                  setStagedMaterials((prev) =>
                                    prev.filter((item) => item.id !== s.id),
                                  )
                                }
                                className="text-mr-ink-muted hover:text-mr-blocker-fg cursor-pointer"
                              >
                                <X className="h-3 w-3" aria-hidden="true" />
                              </button>
                            </span>
                          ))}
                        </div>
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={handleSaveStagedMaterials}
                        >
                          保存所选材料（{stagedMaterials.length}）
                        </Button>
                      </div>
                    ) : null}

                    <WorkMaterialReferencesList
                      items={savedMaterials}
                      onRemove={(ref) =>
                        setSavedMaterials((prev) =>
                          prev.filter((m) => m.referenceRef !== ref),
                        )
                      }
                    />
                  </div>
                </section>

                {/* Right Card: AI Draft / Rewrite + DeepFetch Checkbox */}
                <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2.5 flex flex-col justify-between">
                  <div className="space-y-2.5">
                    <div>
                      <div className="text-[13px] font-semibold text-mr-ink">
                        AI 辅助生成 / 重写
                      </div>
                      <p className="m-0 mt-0.5 text-mr-ink-muted">
                        基于已继承总目标、附带材料与当前填写内容，在后台生成结构化问题草稿并填入下方。
                      </p>
                    </div>

                    <label className="flex items-center gap-2 rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={useDeepFetch}
                        onChange={(e) => setUseDeepFetch(e.currentTarget.checked)}
                        className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                      />
                      <span className="font-medium text-mr-ink">
                        同时运行文献检索（DeepFetch）
                      </span>
                    </label>

                    <Button
                      variant="secondary"
                      size="sm"
                      data-testid="manual-ai-draft-btn"
                      disabled={aiRunning}
                      onClick={handleRequestAiDraft}
                      className="w-full"
                    >
                      {aiRunning ? (
                        <>
                          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                          <span>AI 正在生成问题草稿…</span>
                        </>
                      ) : (
                        <>
                          <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>AI 生成 / 重写问题草稿</span>
                        </>
                      )}
                    </Button>

                    {deepfetchEvents.length > 0 ? (
                      <ul className="m-0 p-2 rounded-[9px] border border-mr-divider bg-mr-surface-subtle/65 list-none space-y-1">
                        {deepfetchEvents.map((ev, i) => (
                          <li key={i} className="flex items-start gap-1.5 text-mr-ink-secondary">
                            <CheckCircle2
                              className={cn(
                                "mt-0.5 h-3.5 w-3.5 shrink-0",
                                ev.status === "completed"
                                  ? "text-mr-committed-fg"
                                  : "text-mr-accent-fg-soft",
                              )}
                              aria-hidden="true"
                            />
                            <span>{ev.label}</span>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                </section>
              </div>

              {/* 5. Conditional CreationUnderstanding Card */}
              {understanding ? <CreationUnderstandingCard basis={understanding} /> : null}

              {/* 6. 5 QuestionContent Fields (3 required, 2 optional — direct submission ready!) */}
              <section className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-[14px] font-semibold text-mr-ink">
                    研究问题详情（3 项必填，2 项可选 · 填完即可直接添加）
                  </div>
                  <ValidationHint
                    ok={requiredComplete}
                    text={
                      requiredComplete
                        ? "必填内容已齐备"
                        : "待补齐标题、核心目标与完成标准"
                    }
                  />
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                  {QUESTION_5_FIELD_SPECS.map((spec) => (
                    <label
                      key={spec.key}
                      className={cn(
                        "block space-y-1",
                        spec.fullWidth && "md:col-span-2",
                      )}
                    >
                      <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                        <span>{spec.label}</span>
                        {spec.required ? (
                          <Badge tone="accent" className="py-0">
                            必填
                          </Badge>
                        ) : (
                          <span className="font-normal text-mr-ink-muted">可选</span>
                        )}
                      </span>
                      {spec.rows === 1 ? (
                        <Input
                          aria-label={spec.label}
                          value={fields[spec.key]}
                          onChange={(e) =>
                            setFields({ ...fields, [spec.key]: e.target.value })
                          }
                          placeholder={spec.placeholder}
                          className="h-9 text-[13px]"
                        />
                      ) : (
                        <Textarea
                          aria-label={spec.label}
                          rows={spec.rows}
                          value={fields[spec.key]}
                          onChange={(e) =>
                            setFields({ ...fields, [spec.key]: e.target.value })
                          }
                          placeholder={spec.placeholder}
                          className="text-[13px]"
                        />
                      )}
                    </label>
                  ))}
                </div>
              </section>
            </div>

            {/* RIGHT SIDEBAR: 问题起草助手 */}
            <aside className="hidden lg:flex flex-col min-h-0 border-l border-mr-divider bg-white overflow-hidden">
              <div className="shrink-0 border-b border-mr-divider px-4 py-3 space-y-1">
                <div className="flex items-center gap-2">
                  <MetaTrace variant="entry" className="h-4 w-4 text-mr-accent-fg-soft" />
                  <span className="text-[13px] font-semibold text-mr-ink">
                    问题起草助手
                  </span>
                </div>
                <p className="m-0 text-[12px] text-mr-ink-muted">
                  一起完善这个问题——讨论未知点、边界范围或补充检索，无需等待前置审批。
                </p>
              </div>

              <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3.5 space-y-2.5 text-[12px]">
                {chatTurns.length === 0 ? (
                  <div className="rounded-[11px] border border-dashed border-mr-border bg-mr-surface-subtle/60 p-3 leading-[1.6] text-mr-ink-secondary">
                    可以直接讨论问题表述、边界范围或是否需要勾选 DeepFetch 检索；或者直接点左侧「AI 生成 / 重写问题草稿」。
                  </div>
                ) : (
                  chatTurns.map((t) => (
                    <div
                      key={t.id}
                      className={cn(
                        "rounded-[11px] px-3 py-2 space-y-1 leading-[1.55]",
                        t.role === "user"
                          ? "ml-6 bg-mr-accent text-white"
                          : "mr-3 border border-mr-divider bg-mr-surface-subtle text-mr-ink",
                      )}
                    >
                      <div className="text-[12px] opacity-80">
                        {t.role === "user" ? "你" : "研究助手"}
                      </div>
                      <p className="m-0">{t.content}</p>
                    </div>
                  ))
                )}
              </div>

              <div className="shrink-0 border-t border-mr-divider p-3 space-y-1.5 bg-mr-surface-subtle/40">
                <div className="flex items-end gap-1.5">
                  <Textarea
                    rows={2}
                    aria-label="和问题起草助手讨论"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        handleSendChat();
                      }
                    }}
                    placeholder="讨论要解决的未知、适用范围，或让助手提出改进建议……"
                    className="min-h-[56px] bg-white text-[12px]"
                  />
                  <Button
                    variant="primary"
                    size="sm"
                    aria-label="发送讨论消息"
                    onClick={handleSendChat}
                    className="h-9 w-9 p-0 shrink-0"
                  >
                    <ArrowUp className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
                <div className="text-[12px] text-mr-ink-muted">
                  Enter 发送 · Shift+Enter 换行
                </div>
              </div>
            </aside>
          </div>

          {/* ── Sticky Footer ── */}
          <footer className="shrink-0 flex flex-wrap items-center justify-between gap-3 border-t border-mr-border bg-white px-5 py-3 text-[12px]">
            <span className="font-medium text-mr-ink">
              {aiRunning
                ? "正在生成问题草稿…"
                : requiredComplete
                  ? "所有必填内容已就绪，可直接点击「确认添加问题」。"
                  : "请补齐 3 项必填内容（标题、核心目标、完成标准）后确认添加问题。"}
            </span>

            <div className="flex items-center gap-2 shrink-0">
              <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
                取消
              </Button>
              <Button
                variant="primary"
                size="md"
                data-testid="manual-confirm-add-btn"
                disabled={!canConfirm}
                onClick={() => {
                  if (!parentNode) return;
                  onConfirmAddQuestion(parentNode, {
                    title: fields.title.trim(),
                    objective: fields.objective.trim(),
                    completionCriteria: fields.completion_criteria.trim(),
                    background: fields.background.trim(),
                    scopeAndConstraints: fields.scope_and_constraints.trim(),
                    useDeepFetch,
                  });
                  onOpenChange(false);
                }}
              >
                <GitBranchPlus className="h-4 w-4" aria-hidden="true" />
                <span>确认添加问题</span>
              </Button>
            </div>
          </footer>
        </DialogContent>
      </Dialog>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        onConfirmSelection={(item) => {
          setStagedMaterials((prev) => [
            ...prev,
            {
              id: `srv_${Date.now()}`,
              kind: "server",
              label: item.displayName,
              path: item.absolutePath,
              description: item.description,
            },
          ]);
        }}
      />
    </>
  );
}
