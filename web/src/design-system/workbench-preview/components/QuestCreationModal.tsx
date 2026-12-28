import * as React from "react";
import {
  ArrowUp,
  Check,
  CheckCircle2,
  Cpu,
  FolderOpen,
  Globe,
  HardDrive,
  Loader2,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";
import { RESEARCH_STYLES } from "@/researchStyle";
import type { LiteratureConfiguration, ResearchStyle } from "@/api";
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
import { MetaTrace, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  CreationUnderstandingCard,
  FirstQuestionProgressCard,
  isMeaningfulField,
  QUESTION_5_FIELD_SPECS,
  SAMPLE_CREATION_UNDERSTANDING,
  SAMPLE_FIRST_QUESTION_PROGRESS,
  ServerMaterialPickerModal,
  ValidationHint,
  WorkMaterialReferencesList,
  type PreviewCreationUnderstanding,
  type PreviewFirstQuestionProgress,
  type PreviewMaterialReference,
  type Question5Fields,
} from "./CreationSharedParts";

export type QuestCreationPresetMode = "fresh" | "draft_ready";

type HostGpuItem = {
  uuid: string;
  name: string;
  memoryGib: string;
};

const HOST_GPUS: readonly HostGpuItem[] = [
  { uuid: "GPU-9b4a2e11-440c-a100-0001", name: "NVIDIA A100-SXM4-80GB", memoryGib: "80.0 GiB" },
  { uuid: "GPU-9b4a2e11-440c-a100-0002", name: "NVIDIA A100-SXM4-80GB", memoryGib: "80.0 GiB" },
];

const SUPPLEMENTARY_SEARCH_SOURCES = [
  { id: "src_europe_pmc", name: "Europe PMC 医学文献 API", kindLabel: "API · 已测试" },
  { id: "src_crossref", name: "Crossref DOI 标题元数据", kindLabel: "API · 已测试" },
  { id: "src_physionet", name: "PhysioNet 公开脑电基准页", kindLabel: "网站 · 已测试" },
];

type ChatTurn = {
  id: string;
  role: "user" | "assistant";
  content: string;
  draftRev: number;
  sessionGen: number;
};

const DRAFT_PRESET_PROPOSAL: Question5Fields = {
  title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
  objective:
    "识别跨医院/跨被试 EEG 睡眠分期宏平均 F1 下降的主导机制，并交付无需重训、零额外延迟的可复现预处理基线。",
  completion_criteria:
    "在 5 折跨被试留一折上 Macro F1 提升 ≥ 0.0300，给出关键消融、12 篇临床协议定性核查与高伪迹边界说明。",
  background:
    "现有公开睡眠分期模型跨医院队列宏平均 F1 下跌超 8 个百分点；本地备忘提示不同受试者 δ 频段幅值跨度达 3.4 倍。",
  scope_and_constraints:
    "仅使用匿名化 Sleep-EDF 与获授权本地只读队列；严禁上传原始受试者波形至外部服务。",
};

const DRAFT_PRESET_MATERIALS: PreviewMaterialReference[] = [
  {
    referenceRef: "mref_sleep_edf",
    kind: "directory",
    displayName: "sleep-edf-extended",
    absolutePath: "/data/sleep-edf-extended",
    description: "39 名受试者 100Hz 匿名化脑电目录（宿主机只读外链）。",
    readState: "read",
    readRangesNote: "已读取头文件与受试者清单（0..16,384 B）",
  },
  {
    referenceRef: "mref_prior_notes",
    kind: "file",
    displayName: "prior_cohort_protocol_notes.md",
    absolutePath: "/data/notes/prior_cohort_protocol_notes.md",
    description: "课题组前期基线复现与跨中心滤波参数备忘。",
    readState: "read",
    readRangesNote: "完整读取（0..9,412 B）",
  },
];

/**
 * Full-fidelity Lumen Workspace 2.0 Quest Creation Workbench Dialog.
 * Faithfully preserves every carefully designed section, field, epistemic disclosure,
 * right-hand Research Start summary + AI intent chat, DeepFetch progress & CreationUnderstanding,
 * and Confirmation Preview (will_happen / will_not_happen) from real `QuestCreation.tsx`.
 */
export function QuestCreationModal({
  open,
  onOpenChange,
  initialMode = "fresh",
  stillMotion,
  onOpenSystemSettings,
  onCreatedQuest,
  onToast,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialMode?: QuestCreationPresetMode;
  stillMotion: boolean;
  onOpenSystemSettings?: () => void;
  onCreatedQuest: (goal: string, firstQuestionTitle: string) => void;
  onToast: (msg: string) => void;
}) {
  const [presetMode, setPresetMode] = React.useState<QuestCreationPresetMode>(initialMode);
  const [draftRev, setDraftRev] = React.useState(initialMode === "draft_ready" ? 3 : 1);
  const [autosaveText, setAutosaveText] = React.useState("草稿已同步");

  // Section 1: 研究简报 (Goal full-width + Background & Boundary side-by-side)
  const [goal, setGoal] = React.useState("");
  const [background, setBackground] = React.useState("");
  const [boundary, setBoundary] = React.useState("");

  // Section 2: 研究方式与资源
  const [researchStyle, setResearchStyle] = React.useState<ResearchStyle>("balanced");
  const [timeBudgetOpen, setTimeBudgetOpen] = React.useState(false);
  const [timeBudgetHours, setTimeBudgetHours] = React.useState("720");
  const [rememberedHours, setRememberedHours] = React.useState("720");
  const [selectedGpus, setSelectedGpus] = React.useState<string[]>(() =>
    HOST_GPUS.map((g) => g.uuid),
  );
  const [probingGpus, setProbingGpus] = React.useState(false);

  // Section 3: 文献检索与全文配置 (Search Sources ≠ Fulltext Acquisition)
  const [literatureMode, setLiteratureMode] =
    React.useState<LiteratureConfiguration["mode"]>("oa_then_institution");
  const [libraryUrl, setLibraryUrl] = React.useState("");
  const [institutionRequired, setInstitutionRequired] = React.useState(false);
  const [acquisitionStatus, setAcquisitionStatus] = React.useState<
    "not-checked" | "probing" | "ready" | "waiting_user"
  >("not-checked");
  const [savedSearchSourceIds, setSavedSearchSourceIds] = React.useState<string[]>([
    "src_europe_pmc",
    "src_crossref",
  ]);
  const [checkedSearchSourceIds, setCheckedSearchSourceIds] = React.useState<string[]>([
    "src_europe_pmc",
    "src_crossref",
  ]);

  // Section 4: 研究材料（服务器原始材料只读关联）
  const [materials, setMaterials] = React.useState<PreviewMaterialReference[]>([]);
  const [pickerOpen, setPickerOpen] = React.useState(false);

  // Section 5: 起草第一问的方式 (direct default vs deepfetch)
  const [route, setRoute] = React.useState<"direct" | "deepfetch">("direct");

  // Section 6 & 7: CreationUnderstanding + FirstQuestionProgress + Proposal (5 fields)
  const [understanding, setUnderstanding] =
    React.useState<PreviewCreationUnderstanding | null>(null);
  const [progress, setProgress] =
    React.useState<PreviewFirstQuestionProgress | null>(null);
  const [generating, setGenerating] = React.useState(false);
  const [proposal, setProposal] = React.useState<Question5Fields | null>(null);
  const [proposalStale, setProposalStale] = React.useState(false);

  // Right Sidebar: Research Assistant (Intent Drafting Session)
  const [sessionGen, setSessionGen] = React.useState(1);
  const [chatTurns, setChatTurns] = React.useState<ChatTurn[]>([]);
  const [chatInput, setChatInput] = React.useState("");

  const applyPreset = React.useCallback((mode: QuestCreationPresetMode) => {
    setPresetMode(mode);
    if (mode === "draft_ready") {
      setDraftRev(3);
      setAutosaveText("已恢复草稿 · 已自动保存");
      setGoal(
        "识别跨被试 EEG 睡眠分期泛化下降的主导机制，并交付无需重训即可稳定提升 N1 与宏平均 F1 的可复现预处理基线。",
      );
      setBackground(
        "公开睡眠分期模型在跨医院队列上宏平均 F1 下跌超过 8 个百分点；希望首问题先明确频带偏移与硬件伪迹的边界。",
      );
      setBoundary(
        "留一折 Macro F1 提升 ≥ 0.0300，给出消融与 12 篇临床协议核查。\n\n范围与排除：排除非同行评审动物实验与单通道早期小样本报告。",
      );
      setResearchStyle("balanced");
      setTimeBudgetOpen(false);
      setTimeBudgetHours("24");
      setRememberedHours("24");
      setSelectedGpus(HOST_GPUS.map((g) => g.uuid));
      setLiteratureMode("oa_then_institution");
      setLibraryUrl("https://lib.university.edu.cn/ezproxy");
      setInstitutionRequired(false);
      setAcquisitionStatus("ready");
      setSavedSearchSourceIds(["src_europe_pmc", "src_crossref"]);
      setCheckedSearchSourceIds(["src_europe_pmc", "src_crossref"]);
      setMaterials(DRAFT_PRESET_MATERIALS);
      setRoute("deepfetch");
      setUnderstanding(SAMPLE_CREATION_UNDERSTANDING);
      setProgress(SAMPLE_FIRST_QUESTION_PROGRESS);
      setProposal({ ...DRAFT_PRESET_PROPOSAL });
      setProposalStale(false);
      setSessionGen(1);
      setChatTurns([
        {
          id: "qt_1",
          role: "user",
          content: "帮我判断一下首问题应不应该先把 32 层网络扩容也放进去？",
          draftRev: 2,
          sessionGen: 1,
        },
        {
          id: "qt_2",
          role: "assistant",
          content:
            "结合刚刚检索到的两篇多中心综述，单纯加深 CNN 对跨受试者浅睡 N1 提升微弱且推理开销大。建议首问题聚焦「频带鲁棒归一化 + 硬件伪迹边界」，左侧草稿由你最终定夺。",
          draftRev: 3,
          sessionGen: 1,
        },
      ]);
    } else {
      setDraftRev(1);
      setAutosaveText("新草稿已建立 · 关闭自动保留");
      setGoal("");
      setBackground("");
      setBoundary("");
      setResearchStyle("balanced");
      setTimeBudgetOpen(false);
      setTimeBudgetHours("720");
      setRememberedHours("720");
      setSelectedGpus(HOST_GPUS.map((g) => g.uuid));
      setLiteratureMode("oa_then_institution");
      setLibraryUrl("");
      setInstitutionRequired(false);
      setAcquisitionStatus("not-checked");
      setSavedSearchSourceIds(["src_europe_pmc", "src_crossref"]);
      setCheckedSearchSourceIds(["src_europe_pmc", "src_crossref"]);
      setMaterials([]);
      setRoute("direct");
      setUnderstanding(null);
      setProgress(null);
      setProposal(null);
      setProposalStale(false);
      setSessionGen(1);
      setChatTurns([]);
    }
    setGenerating(false);
    setChatInput("");
  }, []);

  React.useEffect(() => {
    if (open) {
      applyPreset(initialMode);
    }
  }, [open, initialMode, applyPreset]);

  const markDraftEdited = () => {
    setDraftRev((r) => r + 1);
    setAutosaveText("草案已自动保存");
    if (proposal) setProposalStale(true);
  };

  const searchSelectionDirty =
    JSON.stringify([...checkedSearchSourceIds].sort()) !==
    JSON.stringify([...savedSearchSourceIds].sort());

  const parsedBudgetNum = Number(timeBudgetHours);
  const timeBudgetValid =
    timeBudgetOpen ||
    (Number.isFinite(parsedBudgetNum) &&
      parsedBudgetNum > 0 &&
      /^\d+(?:\.\d{1,2})?$/.test(timeBudgetHours.trim()));

  const draftComplete =
    isMeaningfulField(goal) &&
    isMeaningfulField(boundary) &&
    timeBudgetValid;

  const proposalComplete =
    Boolean(proposal) &&
    isMeaningfulField(proposal!.title) &&
    isMeaningfulField(proposal!.objective) &&
    isMeaningfulField(proposal!.completion_criteria);

  const canConfirm =
    draftComplete &&
    proposalComplete &&
    !proposalStale &&
    !searchSelectionDirty &&
    !generating;

  const currentStageIndex = !draftComplete
    ? 1
    : !proposal || proposalStale || !proposalComplete
      ? 2
      : 3;

  const selectedStyleMeta =
    RESEARCH_STYLES.find((s) => s.value === researchStyle) ?? RESEARCH_STYLES[1];

  const handleGenerateFirstQuestion = () => {
    if (!draftComplete || searchSelectionDirty || generating) return;
    setGenerating(true);
    setProposalStale(false);
    setProgress({
      headline:
        route === "deepfetch"
          ? "正在检索并整理相关文献，准备起草第一个问题…"
          : "正在根据研究简报与已提供材料起草第一个问题…",
      elapsedLabel: "已用时 00:08",
      freshnessLabel: "刚刚更新 · 后台运行中",
      isLive: true,
      steps: [
        {
          key: "materials",
          label: "理解已有资料",
          status: materials.length > 0 ? "done" : "skipped",
        },
        {
          key: "deepfetch",
          label: "补充检索",
          status: route === "deepfetch" ? "current" : "skipped",
        },
        { key: "basis", label: "准备研究依据", status: "pending" },
        { key: "draft", label: "起草第一问", status: "pending" },
      ],
      events: [
        {
          time: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
          status: "running",
          label:
            route === "deepfetch"
              ? "正在调用允许搜索源执行 DeepFetch 文献检索与全文校验…"
              : "正在解析研究目标、完成标准与约束边界…",
        },
      ],
    });

    window.setTimeout(() => {
      const cleanGoal = goal.trim();
      const shortTitle =
        cleanGoal.length > 28 ? `${cleanGoal.slice(0, 28)}…` : cleanGoal;
      const boundaryParts = boundary.split(/\n\n范围与排除：/);
      setProposal({
        title: `Q1 · ${shortTitle}`,
        objective: cleanGoal,
        completion_criteria: boundaryParts[0]?.trim() || boundary.trim(),
        background: background.trim(),
        scope_and_constraints: boundaryParts[1]?.trim() || "",
      });
      if (route === "deepfetch" || materials.length > 0) {
        setUnderstanding({
          ...SAMPLE_CREATION_UNDERSTANDING,
          kind: route === "deepfetch" ? "literature_revised" : "prepared",
        });
      }
      setProgress({
        ...SAMPLE_FIRST_QUESTION_PROGRESS,
        steps: [
          {
            key: "materials",
            label: "理解已有资料",
            status: materials.length > 0 ? "done" : "skipped",
          },
          {
            key: "deepfetch",
            label: "补充检索",
            status: route === "deepfetch" ? "done" : "skipped",
          },
          { key: "basis", label: "准备研究依据", status: "done" },
          { key: "draft", label: "起草第一问", status: "done" },
        ],
        deepfetchSummary:
          route === "deepfetch"
            ? SAMPLE_FIRST_QUESTION_PROGRESS.deepfetchSummary
            : undefined,
      });
      setGenerating(false);
      onToast("已起草第一个研究问题（5 项字段均可自由编辑），核对确认预览后即可创建。");
    }, 650);
  };

  const handleSendChat = () => {
    const text = chatInput.trim();
    if (!text) return;
    setChatInput("");
    if (text === "/new") {
      setSessionGen((g) => g + 1);
      setChatTurns([]);
      onToast("已开启创建助手新会话，左侧草稿、材料与历史记录均完整保留。");
      return;
    }
    const userTurn: ChatTurn = {
      id: `u_${Date.now()}`,
      role: "user",
      content: text,
      draftRev,
      sessionGen,
    };
    const replyTurn: ChatTurn = {
      id: `a_${Date.now() + 1}`,
      role: "assistant",
      content:
        "已结合你当前的「研究简报」与资源设置整理建议：建议在「边界」中明确量化验收阈值与明确不做的范围；如需我修改，你可以把采纳后的措辞直接填入左侧表单，我不会擅自覆盖你的草稿。",
      draftRev,
      sessionGen,
    };
    setChatTurns((prev) => [...prev, userTurn, replyTurn]);
  };

  const footerNote = !isMeaningfulField(goal) || !isMeaningfulField(boundary)
    ? "请先填写「目标」与「边界」两项必填内容，再生成第一个研究问题。"
    : !timeBudgetValid
      ? "请修正时间预算小时数（大于 0，最多两位小数）或选择「不设总时长建议」。"
      : searchSelectionDirty
        ? "补充搜索源勾选尚未保存，请先保存或撤销修改后再继续。"
        : !proposal
          ? "研究简报已完整，请点击「生成第一个问题」起草首问题。"
          : proposalStale
            ? "研究依据已变化，请重新生成或复核首问题草稿后再确认。"
            : !proposalComplete
              ? "请补齐首问题的 3 项必填字段（标题、核心目标、完成标准）。"
              : "所有依据与首问题草稿已就绪，点击右侧按钮正式创建 Quest 并启动首轮研究。";

  const statusPill = generating
    ? { label: "首问题生成中", tone: "running" as const }
    : proposalStale
      ? { label: "依据已变化", tone: "caution" as const }
      : canConfirm
        ? { label: "待最终确认", tone: "committed" as const }
        : { label: "草案中", tone: "pending" as const };

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          data-testid="quest-creation-modal"
          className="max-w-[min(1240px,calc(100vw-2rem))] h-[min(860px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
        >
          {/* ── Top Modal Header ── */}
          <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 pr-12 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-white border border-mr-accent-border shadow-xs">
                <MetaTrace variant="entry" className="h-5 w-5 text-mr-accent-fg-soft" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <DialogTitle className="text-[16px]">
                    创建 Quest，并决定第一个研究问题
                  </DialogTitle>
                  <Badge tone="neutral">关闭自动保留草稿</Badge>
                  <Badge tone={statusPill.tone} dot pulse={generating && !stillMotion}>
                    {statusPill.label}
                  </Badge>
                </div>
                <DialogDescription className="mt-0.5 text-[12px]">
                  先填写研究目标与边界，系统会协助起草第一问；经你确认后才会正式创建。
                </DialogDescription>
              </div>
            </div>

            {/* Discreet Preview State Switcher so reviewer can inspect blank vs populated draft instantly */}
            <div
              role="group"
              aria-label="预览状态快捷切换"
              className="inline-flex items-center rounded-[9px] border border-dashed border-mr-accent-border bg-white/80 p-0.5 text-[12px] shrink-0"
            >
              <button
                type="button"
                data-testid="qc-preset-fresh"
                onClick={() => applyPreset("fresh")}
                className={cn(
                  "rounded-[7px] px-2.5 py-1 font-medium cursor-pointer transition-colors",
                  presetMode === "fresh"
                    ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                空白新建态
              </button>
              <button
                type="button"
                data-testid="qc-preset-draft"
                onClick={() => applyPreset("draft_ready")}
                className={cn(
                  "rounded-[7px] px-2.5 py-1 font-medium cursor-pointer transition-colors",
                  presetMode === "draft_ready"
                    ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                完整草稿待确认态
              </button>
            </div>
          </div>

          {/* ── 2-Column Body: Left Continuous Scrollable Form | Right 344px Start Summary + Assistant ── */}
          <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_344px] overflow-hidden bg-[#F8FAFD]">
            {/* LEFT CONTINUOUS FORM */}
            <div className="min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-5">
              {/* Passive 3-Step Indicator (NEVER a forced wizard wall) */}
              <ol
                aria-label="创建流程进度指示"
                className="m-0 p-0 list-none grid grid-cols-3 gap-2 text-[12px]"
              >
                {[
                  { idx: 1, label: "01 研究简报与资源" },
                  { idx: 2, label: "02 第一问草稿" },
                  { idx: 3, label: "03 确认创建" },
                ].map((st) => {
                  const done = currentStageIndex > st.idx;
                  const active = currentStageIndex === st.idx;
                  return (
                    <li
                      key={st.idx}
                      className={cn(
                        "flex items-center gap-2 rounded-[10px] border px-3 py-1.5 font-medium",
                        active
                          ? "border-mr-accent bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                          : done
                            ? "border-mr-committed-border bg-mr-committed-bg/55 text-mr-committed-fg"
                            : "border-mr-divider bg-white/70 text-mr-ink-muted",
                      )}
                    >
                      {done ? (
                        <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      ) : null}
                      <span className="truncate">{st.label}</span>
                    </li>
                  );
                })}
              </ol>

              {/* SECTION 1: 研究简报 (Goal full-width row 1; Background & Boundary side-by-side row 2) */}
              <section
                data-journey-section="basis"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    1. 研究简报
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    说明核心目标、已有背景，以及必须遵守的范围与约束
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                  {/* Full-width Goal on Row 1 */}
                  <label className="md:col-span-2 block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                      <span>目标</span>
                      <Badge tone="accent" className="py-0">
                        必填
                      </Badge>
                    </span>
                    <Textarea
                      aria-label="研究目标"
                      rows={3}
                      value={goal}
                      onChange={(e) => {
                        setGoal(e.target.value);
                        markDraftEdited();
                      }}
                      placeholder="说明这项研究最终要回答的核心问题，以及期望交付的成果或证据形态。"
                      className="text-[13px]"
                    />
                  </label>

                  {/* Row 2 Left: Background */}
                  <label className="block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
                      <span>背景</span>
                      <span className="font-normal text-mr-ink-muted">可选</span>
                    </span>
                    <Textarea
                      aria-label="研究背景"
                      rows={3}
                      value={background}
                      onChange={(e) => {
                        setBackground(e.target.value);
                        markDraftEdited();
                      }}
                      placeholder="简述已有基础、研究动机，或希望第一问优先切入的方向。"
                      className="text-[13px]"
                    />
                  </label>

                  {/* Row 2 Right: Boundary (completion criteria + scope exclusions) */}
                  <label className="block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                      <span>边界</span>
                      <Badge tone="accent" className="py-0">
                        必填
                      </Badge>
                    </span>
                    <Textarea
                      aria-label="研究边界与完成标准"
                      rows={3}
                      value={boundary}
                      onChange={(e) => {
                        setBoundary(e.target.value);
                        markDraftEdited();
                      }}
                      placeholder="写明完成标准、不做的范围，以及数据、方法或工作条件上的硬约束。"
                      className="text-[13px]"
                    />
                  </label>
                </div>
              </section>

              {/* SECTION 2: 研究方式与资源 (Style + TimeBudgetField + Host Compute GPUs) */}
              <section
                data-journey-section="configuration"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    2. 研究方式与资源
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    设定探索风格、时间预算参考与允许使用的计算设备
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-[12px]">
                  {/* Research Style */}
                  <div className="space-y-1.5">
                    <label className="block space-y-1">
                      <span className="font-semibold text-mr-ink">研究风格</span>
                      <select
                        aria-label="研究风格"
                        value={researchStyle}
                        onChange={(e) => {
                          setResearchStyle(e.target.value as ResearchStyle);
                          markDraftEdited();
                        }}
                        className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                      >
                        {RESEARCH_STYLES.map((s) => (
                          <option key={s.value} value={s.value}>
                            {s.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <p className="m-0 text-mr-ink-muted leading-[1.5]">
                      {selectedStyleMeta.description} 作为持续研究偏好，始终遵守你写明的边界条件。
                    </p>
                  </div>

                  {/* TimeBudgetField (Appetite soft reference) */}
                  <div className="space-y-1.5">
                    <span className="block font-semibold text-mr-ink">
                      时间预算（小时）
                    </span>
                    <div className="flex items-center gap-2">
                      <Input
                        type="number"
                        min="0.01"
                        step="0.01"
                        aria-label="时间预算（小时）"
                        disabled={timeBudgetOpen}
                        value={timeBudgetOpen ? "" : timeBudgetHours}
                        onChange={(e) => {
                          setTimeBudgetHours(e.target.value);
                          setRememberedHours(e.target.value);
                          markDraftEdited();
                        }}
                        placeholder="输入小时数，例如 24"
                        className="h-9 flex-1 font-mono text-[13px]"
                      />
                      <button
                        type="button"
                        aria-pressed={timeBudgetOpen}
                        onClick={() => {
                          setTimeBudgetOpen((prev) => {
                            const next = !prev;
                            if (!next && !timeBudgetHours.trim()) {
                              setTimeBudgetHours(rememberedHours || "720");
                            }
                            return next;
                          });
                          markDraftEdited();
                        }}
                        className={cn(
                          "h-9 rounded-[9px] border px-3 text-[12px] font-medium whitespace-nowrap cursor-pointer transition-colors",
                          timeBudgetOpen
                            ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                            : "border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:text-mr-ink",
                        )}
                      >
                        不设总时长建议
                      </button>
                    </div>
                    {!timeBudgetValid ? (
                      <p role="alert" className="m-0 text-mr-blocker-fg font-medium">
                        请输入大于 0 的小时数，最多两位小数。
                      </p>
                    ) : (
                      <p className="m-0 text-mr-ink-muted">
                        规划参考，可随时调整，超出不会自动中止。
                      </p>
                    )}
                  </div>
                </div>

                {/* Local Compute GPUs */}
                <div className="border-t border-mr-divider pt-3.5 space-y-2.5 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-semibold text-mr-ink">本机计算卡</div>
                      <div className="text-mr-ink-muted">
                        从当前运行研究的服务器实时检测 · 检测到 {HOST_GPUS.length} 张计算卡，已选{" "}
                        {selectedGpus.length} 张。点击设备可更改选择。
                      </div>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={probingGpus}
                      onClick={() => {
                        setProbingGpus(true);
                        window.setTimeout(() => {
                          setProbingGpus(false);
                          onToast("已重新检测宿主机计算卡：2 张 NVIDIA A100-SXM4-80GB 就绪。");
                        }, 360);
                      }}
                    >
                      <RefreshCw
                        className={cn("h-3.5 w-3.5", probingGpus && "animate-spin")}
                        aria-hidden="true"
                      />
                      <span>{probingGpus ? "正在检测…" : "重新检测"}</span>
                    </Button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {HOST_GPUS.map((gpu, idx) => {
                      const on = selectedGpus.includes(gpu.uuid);
                      return (
                        <button
                          key={gpu.uuid}
                          type="button"
                          aria-pressed={on}
                          onClick={() => {
                            setSelectedGpus((prev) =>
                              prev.includes(gpu.uuid)
                                ? prev.filter((id) => id !== gpu.uuid)
                                : [...prev, gpu.uuid],
                            );
                            markDraftEdited();
                          }}
                          className={cn(
                            "flex items-center justify-between gap-2.5 rounded-[11px] border px-3 py-2 text-left transition-colors cursor-pointer",
                            on
                              ? "border-mr-accent bg-mr-accent-soft/45"
                              : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
                          )}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <Cpu
                              className={cn(
                                "h-4 w-4 shrink-0",
                                on ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                              )}
                              aria-hidden="true"
                            />
                            <div className="min-w-0">
                              <div className="font-semibold text-mr-ink truncate">
                                GPU {idx} · {gpu.name}
                              </div>
                              <div className="font-mono text-mr-ink-muted truncate">
                                {gpu.memoryGib} · {gpu.uuid}
                              </div>
                            </div>
                          </div>
                          {on ? (
                            <CheckCircle2
                              className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                              aria-hidden="true"
                            />
                          ) : null}
                        </button>
                      );
                    })}
                  </div>

                  <div className="rounded-[9px] bg-mr-surface-subtle px-3 py-1.5 text-mr-ink-secondary">
                    可用计算资源：已选 {selectedGpus.length} 张设备，建议时间预算{" "}
                    {timeBudgetOpen ? "不设总时长建议" : `${timeBudgetHours || "720"} 小时`}
                    ；实际用时将在研究中记录，预算不作为自动截止时间。
                  </div>
                </div>
              </section>

              {/* SECTION 3: 文献检索与全文配置 (Strictly separating Fulltext vs Search Sources) */}
              <section
                data-journey-section="literature"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    3. 文献检索与全文配置
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    设置补充检索时的来源范围与论文全文下载方式（二者分开配置）
                  </p>
                </div>

                {/* Card A: 全文获取 */}
                <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/55 p-3.5 space-y-3 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[13px] font-semibold text-mr-ink">
                      全文获取
                    </span>
                    <span className="text-mr-ink-muted">设置随草稿自动保存</span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <label className="space-y-1">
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
                          setAcquisitionStatus("not-checked");
                          markDraftEdited();
                        }}
                        className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                      >
                        <option value="oa_then_institution">
                          公开全文与可选图书馆下载
                        </option>
                        <option value="oa_only">仅获取开放全文</option>
                        <option value="provided_only" disabled={materials.length === 0}>
                          只使用我提供的材料{materials.length === 0 ? "（需先关联材料）" : ""}
                        </option>
                      </select>
                    </label>

                    {literatureMode === "oa_then_institution" ? (
                      <label className="space-y-1">
                        <span className="font-medium text-mr-ink-secondary">
                          图书馆／数据库入口链接（可选）
                        </span>
                        <Input
                          type="url"
                          value={libraryUrl}
                          onChange={(e) => {
                            setLibraryUrl(e.target.value);
                            setAcquisitionStatus("not-checked");
                            markDraftEdited();
                          }}
                          placeholder="例如 https://library.example.edu/resource"
                          className="h-9 bg-white font-mono text-[12px]"
                        />
                      </label>
                    ) : null}
                  </div>

                  {literatureMode === "oa_then_institution" ? (
                    <label className="inline-flex items-center gap-2 cursor-pointer text-mr-ink-secondary">
                      <input
                        type="checkbox"
                        checked={institutionRequired}
                        onChange={(e) => {
                          setInstitutionRequired(e.currentTarget.checked);
                          markDraftEdited();
                        }}
                        className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                      />
                      <span>必须使用机构访问（需要机构权限时保留登录求助）</span>
                    </label>
                  ) : null}

                  {literatureMode !== "provided_only" ? (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <Badge
                          tone={
                            acquisitionStatus === "ready"
                              ? "committed"
                              : acquisitionStatus === "probing"
                                ? "running"
                                : "pending"
                          }
                          dot
                        >
                          {acquisitionStatus === "ready"
                            ? "全文获取已就绪"
                            : acquisitionStatus === "probing"
                              ? "正在检测…"
                              : "设置已保存，待检测"}
                        </Badge>
                        <span className="text-mr-ink-secondary truncate">
                          {acquisitionStatus === "ready"
                            ? literatureMode === "oa_only"
                              ? "下载开放网页和 PDF，无需图书馆登录。"
                              : "优先获取公开全文，需要时使用可选图书馆入口。"
                            : "检测当前下载方式是否可用，不会启动研究。"}
                        </span>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={acquisitionStatus === "probing"}
                        onClick={() => {
                          setAcquisitionStatus("probing");
                          window.setTimeout(() => {
                            setAcquisitionStatus("ready");
                            onToast("全文获取通道检测就绪（不会启动研究）。");
                          }, 340);
                        }}
                      >
                        <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>
                          {acquisitionStatus === "ready" ? "重新检测全文获取" : "检测全文获取"}
                        </span>
                      </Button>
                    </div>
                  ) : (
                    <p className="m-0 text-mr-ink-secondary">
                      使用已提供的研究材料，不下载新的文献全文。
                    </p>
                  )}
                </div>

                {/* Card B: 检索来源 (Search Sources Selection) */}
                <div className="rounded-[12px] border border-mr-divider bg-white p-3.5 space-y-2.5 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-semibold text-mr-ink">
                        检索来源
                      </span>
                      <span className="text-mr-ink-muted">与全文下载分开配置</span>
                    </div>
                    {onOpenSystemSettings ? (
                      <button
                        type="button"
                        onClick={onOpenSystemSettings}
                        className="font-medium text-mr-accent-fg-soft hover:underline cursor-pointer"
                      >
                        管理共享搜索源 →
                      </button>
                    ) : null}
                  </div>

                  {/* Always-on Defaults */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {literatureMode === "provided_only" ? (
                      <span className="text-mr-ink-muted">仅使用已提供材料</span>
                    ) : (
                      <>
                        {["OpenReview", "OpenAlex", "Web"].map((src) => (
                          <span
                            key={src}
                            className="inline-flex items-center gap-1 rounded-full border border-mr-committed-border bg-mr-committed-bg px-2.5 py-0.5 font-medium text-mr-committed-fg"
                          >
                            <Check className="h-3 w-3" aria-hidden="true" />
                            <span>{src}</span>
                          </span>
                        ))}
                        <span className="text-mr-ink-muted">默认始终启用</span>
                      </>
                    )}
                  </div>

                  {/* Supplementary Sources Checkboxes */}
                  <div className="flex flex-wrap gap-2">
                    {SUPPLEMENTARY_SEARCH_SOURCES.map((src) => {
                      const checked = checkedSearchSourceIds.includes(src.id);
                      return (
                        <label
                          key={src.id}
                          className={cn(
                            "inline-flex items-center gap-2 rounded-[9px] border px-2.5 py-1.5 cursor-pointer transition-colors",
                            checked
                              ? "border-mr-accent-border bg-mr-accent-soft/45 text-mr-ink"
                              : "border-mr-divider bg-mr-surface-subtle/60 text-mr-ink-secondary",
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(e) => {
                              const on = e.currentTarget.checked;
                              setCheckedSearchSourceIds((prev) =>
                                on ? [...prev, src.id] : prev.filter((id) => id !== src.id),
                              );
                            }}
                            className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                          />
                          <span className="font-medium">{src.name}</span>
                          <span className="text-mr-ink-muted">{src.kindLabel}</span>
                        </label>
                      );
                    })}
                  </div>

                  {searchSelectionDirty ? (
                    <div
                      role="status"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-mr-caution-border bg-mr-caution-bg/65 px-3 py-2 text-mr-caution-fg"
                    >
                      <span>允许来源有未保存的修改，保存后才会用于本次创建草稿。</span>
                      <div className="flex items-center gap-1.5">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setCheckedSearchSourceIds(savedSearchSourceIds)}
                        >
                          撤销修改
                        </Button>
                        <Button
                          variant="caution"
                          size="sm"
                          onClick={() => {
                            setSavedSearchSourceIds(checkedSearchSourceIds);
                            onToast("已保存当前创建草稿的允许检索来源。");
                          }}
                        >
                          保存允许来源
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </div>
              </section>

              {/* SECTION 4: 研究材料（可选 · 服务器原始材料只读关联） */}
              <section
                data-journey-section="materials"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3 text-[12px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                      4. 研究材料（可选）
                    </h3>
                    <p className="m-0 mt-0.5 text-mr-ink-muted">
                      可关联服务器上的已有文件或目录，系统起草第一问时会优先阅读并展示处理情况（不复制原始大目录）。
                    </p>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    data-testid="qc-pick-server-material-btn"
                    onClick={() => setPickerOpen(true)}
                  >
                    <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>选择服务器文件或目录</span>
                  </Button>
                </div>

                {materials.length === 0 ? (
                  <div className="rounded-[10px] border border-dashed border-mr-border bg-mr-surface-subtle/60 px-3.5 py-2.5 text-mr-ink-muted">
                    尚未关联服务器材料；可跳过此项直接按目标起草，也可随时点击右上角选择只读目录或文件。
                  </div>
                ) : (
                  <WorkMaterialReferencesList
                    items={materials}
                    onToggleHidden={(ref) =>
                      setMaterials((prev) =>
                        prev.map((m) =>
                          m.referenceRef === ref
                            ? { ...m, hiddenFromResearch: !m.hiddenFromResearch }
                            : m,
                        ),
                      )
                    }
                    onRemove={(ref) => {
                      setMaterials((prev) => prev.filter((m) => m.referenceRef !== ref));
                      markDraftEdited();
                    }}
                  />
                )}
              </section>

              {/* SECTION 5: 起草第一问的方式 (DeepFetch vs Direct) */}
              <section
                data-journey-section="route"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3 text-[12px]"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    5. 起草第一问的方式
                  </h3>
                  <p className="m-0 mt-0.5 text-mr-ink-muted">
                    决定是否先补充检索相关文献；生成后仍可自由编辑并确认
                  </p>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <button
                    type="button"
                    aria-pressed={route === "deepfetch"}
                    onClick={() => {
                      setRoute("deepfetch");
                      markDraftEdited();
                    }}
                    className={cn(
                      "rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                      route === "deepfetch"
                        ? "border-mr-accent bg-mr-accent-soft/45"
                        : "border-mr-divider bg-mr-surface-subtle/50 hover:bg-white",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2 text-[13px] font-semibold text-mr-ink">
                      <span className="inline-flex items-center gap-1.5">
                        <Search className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                        <span>先运行 DeepFetch</span>
                      </span>
                      {route === "deepfetch" ? (
                        <CheckCircle2 className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                      ) : null}
                    </div>
                    <p className="m-0 leading-[1.5] text-mr-ink-secondary">
                      先联网检索相关研究并获取可用全文，再结合文献起草第一个问题。
                    </p>
                  </button>

                  <button
                    type="button"
                    aria-pressed={route === "direct"}
                    onClick={() => {
                      setRoute("direct");
                      markDraftEdited();
                    }}
                    className={cn(
                      "rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                      route === "direct"
                        ? "border-mr-accent bg-mr-accent-soft/45"
                        : "border-mr-divider bg-mr-surface-subtle/50 hover:bg-white",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2 text-[13px] font-semibold text-mr-ink">
                      <span className="inline-flex items-center gap-1.5">
                        <Sparkles className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                        <span>直接根据目标生成</span>
                      </span>
                      {route === "direct" ? (
                        <CheckCircle2 className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                      ) : null}
                    </div>
                    <p className="m-0 leading-[1.5] text-mr-ink-secondary">
                      不发起联网检索，直接根据当前目标、边界与已提供材料起草。
                    </p>
                  </button>
                </div>
              </section>

              {/* SECTION 6 (Conditional): 已有课题的理解 (CreationUnderstanding) */}
              {understanding ? (
                <CreationUnderstandingCard basis={understanding} />
              ) : null}

              {/* SECTION 7: 系统起草的第一个研究问题 + Confirmation Preview (will_happen / will_not_happen) */}
              <section
                data-journey-section="question-proposal"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                      6. 系统起草的第一个研究问题
                    </h3>
                    <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                      5 个结构化字段（3 项必填，2 项可选）均支持逐项修改，确认前不会正式启动
                    </p>
                  </div>
                  <Button
                    variant={proposal ? "outline" : "primary"}
                    size="sm"
                    data-testid="qc-generate-first-question-btn"
                    disabled={!draftComplete || searchSelectionDirty || generating}
                    onClick={handleGenerateFirstQuestion}
                  >
                    {generating ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                        <span>正在起草…</span>
                      </>
                    ) : (
                      <>
                        <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{proposal ? "重新生成并覆盖" : "生成第一个问题"}</span>
                      </>
                    )}
                  </Button>
                </div>

                {progress ? (
                  <FirstQuestionProgressCard
                    progress={progress}
                    stillMotion={stillMotion}
                  />
                ) : null}

                {!proposal ? (
                  <div className="rounded-[12px] border border-dashed border-mr-border bg-mr-surface-subtle/60 p-5 text-center space-y-1.5 text-[13px]">
                    <div className="font-semibold text-mr-ink">
                      尚未生成第一个研究问题草稿
                    </div>
                    <p className="m-0 text-[12px] text-mr-ink-muted">
                      完成上方「目标」与「边界」后，点击「生成第一个问题」；你可以随时在右侧与研究助手讨论打磨方向。
                    </p>
                  </div>
                ) : (
                  <>
                    {proposalStale ? (
                      <div
                        role="status"
                        className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/70 px-3 py-2 text-[12px] text-mr-caution-fg"
                      >
                        上方研究简报或配置已变动，请点击「重新生成并覆盖」或核对下方字段后确认。
                      </div>
                    ) : null}

                    {/* 5 QuestionContent Fields (3 required, 2 optional) */}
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
                            <span>{spec.questLabel}</span>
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
                              value={proposal[spec.key]}
                              onChange={(e) => {
                                setProposal({ ...proposal, [spec.key]: e.target.value });
                                setProposalStale(false);
                              }}
                              placeholder={spec.placeholder}
                              className="h-9 text-[13px]"
                            />
                          ) : (
                            <Textarea
                              rows={spec.rows}
                              value={proposal[spec.key]}
                              onChange={(e) => {
                                setProposal({ ...proposal, [spec.key]: e.target.value });
                                setProposalStale(false);
                              }}
                              placeholder={spec.placeholder}
                              className="text-[13px]"
                            />
                          )}
                        </label>
                      ))}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <ValidationHint
                        ok={proposalComplete}
                        text={
                          proposalComplete
                            ? "首问题 3 项必填字段完整 · 已自动保存 · 确认前仍可自由修改"
                            : "请补齐首问题标题、核心目标与完成标准三项必填字段"
                        }
                      />
                    </div>

                    {/* Confirmation Preview: will_happen vs will_not_happen */}
                    <div
                      data-testid="qc-confirmation-preview"
                      className={cn(
                        "rounded-[13px] border p-3.5 space-y-2.5 text-[12px]",
                        canConfirm
                          ? "border-mr-committed-border bg-mr-committed-bg/45"
                          : "border-mr-caution-border bg-mr-caution-bg/45",
                      )}
                    >
                      <div className="font-semibold text-[13px] text-mr-ink">
                        {canConfirm
                          ? "确认预览 · 已就绪，可直接确认并开始研究"
                          : "确认预览 · 完成上方核对后即可确认创建"}
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        <div className="rounded-[10px] border border-mr-divider bg-white p-2.5 space-y-1">
                          <div className="font-semibold text-mr-committed-fg">将发生</div>
                          <p className="m-0 leading-[1.55] text-mr-ink">
                            正式登记 Quest 研究目标与软预算；接纳第一个研究问题并写入问题树；激活第 1 轮研究推进（Idea 阶段）。
                          </p>
                        </div>
                        <div className="rounded-[10px] border border-mr-divider bg-white p-2.5 space-y-1">
                          <div className="font-semibold text-mr-ink-secondary">不会发生</div>
                          <p className="m-0 leading-[1.55] text-mr-ink-secondary">
                            不会修改或复制宿主机外链原始数据目录；不会因软时长到期自动中止任务；不会绕过高风险操作审批。
                          </p>
                        </div>
                      </div>

                      <TechnicalDetailsFold
                        label="查看创建预览与提交回执"
                        fields={[
                          { label: "立项编号", value: "init_01j9kd77" },
                          { label: "草稿修订", value: `r${draftRev}` },
                          { label: "计算资源包", value: `env_gpu_${selectedGpus.length}x_current` },
                          { label: "预览状态", value: canConfirm ? "current（可确认）" : "waiting" },
                          { label: "待签发回执", value: "quest_goal · broad_auth · question_identity · cycle_activation" },
                        ]}
                      />
                    </div>
                  </>
                )}
              </section>
            </div>

            {/* RIGHT SIDEBAR: 你的研究起点 + 研究助手（Intent Drafting Session） */}
            <aside className="hidden lg:flex flex-col min-h-0 border-l border-mr-divider bg-white overflow-hidden">
              {/* 1. Live Read-Only Mirror: 你的研究起点 */}
              <div className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/65 p-4 space-y-2.5 text-[12px]">
                <div className="text-[13px] font-semibold text-mr-ink">
                  你的研究起点
                </div>
                <dl className="m-0 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-mr-ink-muted">时间预算</dt>
                    <dd className="m-0 font-mono font-semibold text-mr-ink mr-tabular">
                      {timeBudgetOpen ? "不设上限" : `${timeBudgetHours || "720"} 小时`}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-mr-ink-muted">登记设备</dt>
                    <dd className="m-0 font-semibold text-mr-ink truncate">
                      {selectedGpus.length > 0
                        ? `${selectedGpus.length} × A100-80GB`
                        : "仅 CPU（未选计算卡）"}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-mr-ink-muted">全文获取</dt>
                    <dd className="m-0 font-medium text-mr-ink truncate">
                      {literatureMode === "provided_only"
                        ? "仅已提供材料"
                        : literatureMode === "oa_only"
                          ? "仅开放全文"
                          : "公开全文 + 可选图书馆"}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-mr-ink-muted">探索风格</dt>
                    <dd className="m-0 font-medium text-mr-ink">{selectedStyleMeta.label}</dd>
                  </div>
                </dl>
              </div>

              {/* 2. Research Assistant (Intent Drafting Session) */}
              <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
                <div className="shrink-0 border-b border-mr-divider px-4 py-3 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <MetaTrace variant="entry" className="h-4 w-4 text-mr-accent-fg-soft" />
                      <span className="text-[13px] font-semibold text-mr-ink">研究助手</span>
                    </div>
                    <Badge tone="neutral" className="font-mono">
                      会话 {sessionGen} · r{draftRev}
                    </Badge>
                  </div>
                  <p className="m-0 text-[12px] text-mr-ink-muted">
                    协助梳理目标与检索，打磨第一问；支持输入 <code className="font-mono">/new</code> 开启新会话并保留草稿。
                  </p>
                </div>

                <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3.5 space-y-2.5 text-[12px]">
                  {chatTurns.length === 0 ? (
                    <div className="rounded-[11px] border border-dashed border-mr-border bg-mr-surface-subtle/60 p-3 leading-[1.6] text-mr-ink-secondary">
                      可以在这里讨论研究目标、是否需要 DeepFetch，或一起打磨第一问；左侧表单内容始终由你编辑，助手不会擅自覆盖。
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
                          t.draftRev < draftRev && "opacity-75",
                        )}
                      >
                        <div className="flex items-center justify-between gap-2 text-[12px] opacity-80">
                          <span>{t.role === "user" ? "你" : "研究助手"}</span>
                          <span className="font-mono">draft r{t.draftRev}</span>
                        </div>
                        <p className="m-0">{t.content}</p>
                      </div>
                    ))
                  )}
                </div>

                <div className="shrink-0 border-t border-mr-divider p-3 space-y-2 bg-mr-surface-subtle/40">
                  <div className="flex items-end gap-1.5">
                    <Textarea
                      rows={2}
                      aria-label="与创建助手讨论"
                      value={chatInput}
                      onChange={(e) => setChatInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          handleSendChat();
                        }
                      }}
                      placeholder="输入想法或问题…（/new 新会话）"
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
                  <p className="m-0 text-[12px] text-mr-ink-muted">
                    在这里讨论研究想法；采纳的建议可填入左侧草稿，核对后再确认创建。
                  </p>
                </div>
              </div>
            </aside>
          </div>

          {/* ── Sticky Bottom Action Footer ── */}
          <footer className="shrink-0 flex flex-wrap items-center justify-between gap-3 border-t border-mr-border bg-white px-5 py-3">
            <div className="min-w-0 flex-1 space-y-0.5 text-[12px]">
              <div className="font-medium text-mr-ink truncate">{footerNote}</div>
              <div className="text-mr-ink-muted mr-tabular">
                {autosaveText} · 修订 r{draftRev}
              </div>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  onOpenChange(false);
                  onToast("已放弃本次创建草稿。");
                }}
              >
                放弃创建
              </Button>
              <Button
                variant="primary"
                size="md"
                data-testid="qc-confirm-create-btn"
                disabled={!canConfirm}
                onClick={() => {
                  onCreatedQuest(goal.trim(), proposal?.title ?? "Q1");
                  onOpenChange(false);
                }}
              >
                <HardDrive className="h-4 w-4" aria-hidden="true" />
                <span>确认创建 Quest 与第一个问题</span>
              </Button>
            </div>
          </footer>
        </DialogContent>
      </Dialog>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        onConfirmSelection={(item) => {
          setMaterials((prev) => [...prev, item]);
          markDraftEdited();
          onToast(`已关联服务器材料「${item.displayName}」到创建草稿。`);
        }}
      />
    </>
  );
}
