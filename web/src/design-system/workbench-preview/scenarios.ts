import type {
  BundleSummaryView,
  CompanionMessage,
  HumanRequestItem,
  QuestCompletionView,
} from "@/api";
import type {
  OverviewIdeaSkeleton,
  OverviewPlanSkeleton,
} from "@/researchOverviewApi";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import type {
  ReasoningFullDetail,
  SpectrumStageItem,
  StageKey,
  TargetOutcomeCardProps,
} from "@/design-system/mr";
import {
  makeCompletionFixture,
  SPECIMEN_AUTHORITATIVE_BLOCK,
  SPECIMEN_BUNDLE_SUMMARY,
  SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH,
  SPECIMEN_IDEA_NORMAL,
  SPECIMEN_METRICS_ROWS,
  SPECIMEN_PLAN_NORMAL,
  SPECIMEN_REASONING_DETAIL,
} from "@/design-system/specimen/fixtures";

export type PreviewScenarioId =
  | "active"
  | "barrier_escalation"
  | "authoritative_block"
  | "awaiting_completion"
  | "ended"
  | "empty_onboarding";

export type ScenarioMeta = {
  id: PreviewScenarioId;
  label: string;
  shortDesc: string;
};

export const PREVIEW_SCENARIOS: readonly ScenarioMeta[] = [
  {
    id: "active",
    label: "活跃推进中",
    shortDesc: "Bundle 活跳 · 1 条最急授权 + 1 条待办 · 底部程序日志实时写入",
  },
  {
    id: "barrier_escalation",
    label: "科学障碍与协调",
    shortDesc: "非红语义障碍 / 待授权 / Bundle 上层协调 · 纯定性空指标",
  },
  {
    id: "authoritative_block",
    label: "权威阻塞",
    shortDesc: "砖红阻塞卡 · 整卡并发锁与代次核验反馈",
  },
  {
    id: "awaiting_completion",
    label: "待确认结题",
    shortDesc: "暖琥珀金结题提醒条 · 点击弹结题审阅（含待处理新指导）",
  },
  {
    id: "ended",
    label: "已归档完成",
    shortDesc: "森绿归档条 · 交付物直下 · 完整历史时间线",
  },
  {
    id: "empty_onboarding",
    label: "首次进入空态",
    shortDesc: "干净新手引导 · 支持全新开始或继续未完成草稿",
  },
];

export type GoalRevisionHistoryEntry = {
  version: string;
  revisionRef: string;
  updatedAt: string;
  goal: string;
  background: string;
  completionCriteria: string;
  rationale: string;
};

export type AttemptedWorkRow = {
  action: string;
  outcome: string;
};

export type PreviewHumanRequestHelpContext = {
  background: string;
  attempted_work?: AttemptedWorkRow[];
  problem: string;
  requested_delivery?: string;
  impact?: string;
};

export type PreviewHumanRequestRecord = {
  item: HumanRequestItem;
  helpContext: PreviewHumanRequestHelpContext;
  authorization?: Record<string, unknown>;
  /** Soft budget details for research_time_extension requests. */
  budgetContext?: {
    elapsedMinutes: number;
    initialBudgetMinutes: number;
    requestedDeltaMinutes: number;
    remainingWorkSummary: string;
  };
  /** Pre-populated companion Q&A inside the per-request drawer. */
  requestCompanionMessages: Array<{
    id: string;
    role: "user" | "assistant";
    content: string;
    summaryForSubmission?: string;
  }>;
  /** Populated for historical resolved items. */
  historicalReply?: {
    decidedAt: string;
    decisionLabel: string;
    humanNote: string;
    evaluationSummary: string;
  };
};

export type StreamEventItem = {
  id: string;
  timestamp: string;
  kind: "thought" | "tool" | "observation" | "output";
  title: string;
  body: string;
  toolName?: string;
  toolDuration?: string;
  metricsSnippet?: Array<{ key: string; value_text: string }>;
};

export type PreviewRootSession = {
  sessionRef: string;
  title: string;
  shortTitle: string;
  kind: "stage" | "target";
  stage: StageKey;
  cycleRef: string;
  cycleOrdinal: number;
  targetRef?: string;
  status: "executing" | "waiting" | "completed" | "paused" | "blocked";
  isCurrent: boolean;
  elapsedSeconds: number;
  lastUpdatedSecondsAgo: number;
  outputBytes: number;
  subagents: Array<{
    name: string;
    role: string;
    status: "running" | "completed" | "waiting";
  }>;
  events: StreamEventItem[];
  progressiveQueue?: StreamEventItem[];
};

export type LogTokenSegment = {
  text: string;
  tone?: "plain" | "dim" | "info" | "ok" | "metric" | "warn" | "bar";
  rawAnsiPrefix?: string;
  rawAnsiSuffix?: string;
};

export type ProgramLogLine = {
  id: string;
  segments: LogTokenSegment[];
};

export type ProgramLogTargetStream = {
  targetRef: string;
  targetLabel: string;
  fileName: string;
  filePath: string;
  status: "running" | "completed" | "pending";
  byteStart: number;
  byteEnd: number;
  earlierLines: ProgramLogLine[];
  fileLines: ProgramLogLine[];
  rawOutputLines: ProgramLogLine[];
  progressiveFileLines?: ProgramLogLine[];
};

export type TargetSignalAnchor = {
  kind: "discovery" | "barrier" | "pending" | "blocker";
  label: string;
  headline: string;
  opensHumanRequestRef?: string;
};

export type PreviewTimelineTarget = TargetOutcomeCardProps & {
  sessionRef: string;
  signalAnchor?: TargetSignalAnchor;
};

export type PreviewStageNodeData = {
  stage: StageKey;
  status: SpectrumStageItem["status"];
  sessionRef: string;
  recorderNode: TimelineSummaryNode;
  idea?: OverviewIdeaSkeleton;
  plan?: OverviewPlanSkeleton;
  bundleSummary?: BundleSummaryView;
  reasoning?: ReasoningFullDetail;
  targets?: PreviewTimelineTarget[];
};

export type PreviewCycleNodeData = {
  cycleRef: string;
  ordinal: number;
  title: string;
  /** Concise 2-3 line strategic conclusion + pivot rationale exposed even when historical cycle is folded. */
  strategicVerdict?: string;
  recorderNode: TimelineSummaryNode;
  defaultOpen: boolean;
  stages: PreviewStageNodeData[];
};

export type PreviewQuestionNodeData = {
  questionRef: string;
  title: string;
  recorderNode: TimelineSummaryNode;
  cycles: PreviewCycleNodeData[];
};

export type CompanionFileEntry = {
  id: string;
  name: string;
  sizeLabel: string;
  updatedAt: string;
  description: string;
};

export type HistoricalQuestSummary = {
  questRef: string;
  title: string;
  statusLabel: string;
  updatedAt: string;
  summary: string;
};

export type PreviewScenarioData = {
  id: PreviewScenarioId;
  questRef: string;
  questTitle: string;
  goalVersion: string;
  goalHistory: GoalRevisionHistoryEntry[];
  activeQuestionTitle: string;
  activeCycleLabel: string;
  activeStage: StageKey;
  isLiveRunning: boolean;
  elapsedSeconds: number;
  liveHeadline: string;
  stages: SpectrumStageItem[];
  inlineBundleSummary?: BundleSummaryView | null;
  authoritativeBlocks: AuthoritativeBlock[];
  humanRequests: PreviewHumanRequestRecord[];
  completionView?: QuestCompletionView | null;
  timelineQuestions: PreviewQuestionNodeData[];
  historicalQuests: HistoricalQuestSummary[];
  sessions: PreviewRootSession[];
  defaultSessionRef: string;
  companionMessages: CompanionMessage[];
  companionFiles: CompanionFileEntry[];
  programLogs: ProgramLogTargetStream[];
  logStatusText: string;
};

const COMPACT_COMPANION_MESSAGES: CompanionMessage[] = [
  {
    message_ref: "msg_01:user",
    role: "user",
    status: "completed",
    content: "请帮我核对一下第 2 轮里四频段归一化和原始 Z-score 的精确指标差距，以及目前有没有还没解决的边界问题？",
  },
  {
    message_ref: "msg_01:assistant",
    role: "assistant",
    status: "completed",
    content: [
      "## 第 2 轮核心对照摘要",
      "",
      "根据已接纳交卷记录（`cmt_01j9k9f5`），**四频段鲁棒分位归一化**在全部 5 折跨被试验证上均稳定优于原始 Z-score 基线：",
      "",
      "| 方法 | Macro F1 | N1 F1 | 增量 |",
      "| :--- | ---: | ---: | ---: |",
      "| Z-score 基线 | `0.7420` | `0.4120` | — |",
      "| 四频段归一化 | `0.7840` | `0.4890` | `+0.0420` |",
      "| 去 δ 频带消融 | `0.7610` | `0.4510` | `-0.0230` |",
      "",
      "### 核心发现与边界",
      "",
      "- [x] 零额外推理延迟，跨随机种子标准差仅 `0.0010`（Cohen κ `0.7500`）。",
      "- [x] 12 篇临床协议核查完成，9 篇未统一 0.5Hz 基线漂移处理。",
      "- [ ] **科学边界（非故障）**：电极脱落 >15% 记录跌破可辨识下界，建议独立新建前置质控子课题。",
      "",
      "> 如需把「增加 0.3Hz 高通对照」或外部测试路径正式交给下一轮研究，请展开下方 **指导与材料** 设定范围与力度后下发。",
    ].join("\n"),
  },
];

const SHARED_GOAL_HISTORY: GoalRevisionHistoryEntry[] = [
  {
    version: "v2",
    revisionRef: "goal_rev_0002",
    updatedAt: "2026-12-25 10:15",
    goal: "识别跨被试 EEG 睡眠分期泛化下降的主导机制，并交付无需重训即可稳定提升 N1 与宏平均 F1 的可复现预处理基线。",
    background:
      "现有公开睡眠分期模型在跨医院队列上宏平均 F1 下跌超过 8 个百分点；第 1 轮已排除模型深度不足的假设，本版聚焦频带分布偏移与极端硬件伪迹的分离界定。",
    completionCriteria:
      "在跨被试留一折上宏平均 F1 提升 ≥ 0.0300，给出关键消融、定性协议核查与高伪迹边界说明，并提供可复现参考脚本。",
    rationale:
      "依据第 1 轮研究判断收敛目标：剔除重训 32 层网络分支，将研究精力集中在零额外延迟的频段归一化与高伪迹边界识别。",
  },
  {
    version: "v1",
    revisionRef: "goal_rev_0001",
    updatedAt: "2026-12-24 16:40",
    goal: "探究跨被试 EEG 睡眠分期性能退化原因，并验证网络深度扩展与预处理校准的改进幅度。",
    background:
      "基于 Sleep-EDF 与多中心公开协议，先摸清跨受试者退化的主要瓶颈来源。",
    completionCriteria:
      "形成跨被试留一折基准读数，并识别至少一条具有统计稳定性的改进路线。",
    rationale: "项目初始立项版本。",
  },
];

const SHARED_HISTORICAL_QUESTS: HistoricalQuestSummary[] = [
  {
    questRef: "qst_01j9k0",
    title: "当前 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准",
    statusLabel: "当前项目",
    updatedAt: "刚刚更新",
    summary: "正在第 2 轮执行与证据阶段，已发现四频段鲁棒分位归一化稳定收益。",
  },
  {
    questRef: "qst_01j8h3",
    title: "历史 · 临床呼吸音湿啰音弱监督分段检测复现",
    statusLabel: "已归档",
    updatedAt: "2026-12-18",
    summary: "已完成 3 轮研究与交付归档，最终在 ICBHI 基准上将灵敏度稳定至 0.7680。",
  },
];

const SHARED_COMPANION_FILES: CompanionFileEntry[] = [
  {
    id: "cf_1",
    name: "fold5_ablation_summary.md",
    sizeLabel: "8.4 KB",
    updatedAt: "13:18",
    description: "第 2 轮 5 折交叉验证精确指标汇总与尾零对照表",
  },
  {
    id: "cf_2",
    name: "cross_center_protocols.csv",
    sizeLabel: "14.2 KB",
    updatedAt: "12:54",
    description: "12 篇临床队列滤波阶数、采样率与伪迹剔除口径对照矩阵",
  },
];

const QUALITATIVE_ONLY_METRICS: OverviewTargetMetricRow[] = [
  {
    run_key: "run_qual_protocol_12",
    method_label: "12 篇跨中心临床协议定性核查",
    attempt_key: "eval_qual_01",
    metrics: [],
    summary: "逐篇核对 0.5Hz 高通基线漂移、50/60Hz 陷波阶数与人工伪迹标注口径，全部引用与原论文表 2 一致。",
    verdict: "定性复核通过",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_qual_artifact_audit",
    method_label: "高伪迹子集波形人工抽检（n=18）",
    attempt_key: "eval_qual_02",
    metrics: [],
    summary: "抽检发现 14/18 段异常记录存在连续 >90s 电极脱落饱和，属于信号缺失而非分类器误判。",
    verdict: "确认科学边界",
    evaluation_status: "measurement_accepted",
  },
];

const BASE_HUMAN_REQUEST_HIGH_RISK: PreviewHumanRequestRecord = {
  item: {
    request_ref: "hr_01j9ka13auth4",
    request_id: "req_auth_04",
    revision: 1,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "capability_authorization",
    status: "open",
    obligation: "允许临时联网下载公开脑电评分工具，核对我们的成绩算法与医学论文官方标准是否完全一致。",
    business_purpose: "避免自己写代码自己打分带来口径偏差，确保最终交付结果经得起同行复核。",
    acceptance_conditions: [
      "仅允许这一个核对任务单次只读下载公开软件包（约 48 MB）",
      "严格禁止向任何外部服务器上传本地受试者脑电数据或研究笔记",
    ],
    required_authorization: SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH,
    target_assertion: {
      target_ref: "tgt_01j9k9f1n8v5",
      help_context: {
        background: "仅限 T3 官方评分口径核验这一个独立工位（sleep-bench-eval v1.4）",
        problem: "仅从 pypi.org 只读下载 2 个公开开源解析包（约 48 MB），禁止上传任何本地数据",
        impact: "同意后，系统只放行这一次核对任务联网下载，绝不扩大到其他任务或后续研究轮次；如果拒绝，这个联网核对任务不会启动，研究团队会改用本地离线方式完成复核，不耽误整体进度。",
      },
    },
    direct_waiters: [{ waiter_ref: "w4", wait_scope: "local" }],
  },
  helpContext: {
    background:
      "我们刚跑完新方案（四频段信号自适应对齐）的全部 5 折验证，按团队自己写的评估脚本算出来，睡眠分期综合得分（Macro F1）从基线 0.7420 稳步提高到了 0.7840（+0.0420）。为了避免「自己出题自己打分」埋下口径隐患，当前这一步正要把同一批预测结果交给医学界通用的开源官方评分程序（sleep-bench-eval v1.4）重新验算一遍。",
    attempted_work: [
      {
        action: "先排查本机离线软件库，尽量全程断网运行",
        outcome: "11 个基础软件里已命中 9 个，只缺 2 个公开免费的脑电格式解析小工具（edf-eval-core 与 pyhypno，合计约 48 MB）",
      },
      {
        action: "尝试通读官方评分源码、改为手工重写本地校验脚本",
        outcome: "发现官方程序在睡眠阶段切换边界有一套特殊平滑加权逻辑，手工仿写很难保证小数点后四位完全严丝合缝，直接跑原版官方程序最可信",
      },
    ],
    problem:
      "系统默认禁止研究任务自行访问外部网络；要跑通这个官方评分程序，必须向 Python 官方公开软件源（pypi.org）发起一次只读下载，因此系统自动停在这里等待你拍板。",
    requested_delivery:
      "请你决定：是放行这一次只读下载以完成官方口径核验，还是保持完全离线、改用团队本地脚本直接收口？",
    impact:
      "同意只对当前这一个核对任务生效一次，绝不会自动开放给其他任务或后续轮次；拒绝也不会让研究中断，系统会记录你的意见并按离线口径继续往前推进。",
  },
  authorization: SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH,
  requestCompanionMessages: [
    {
      id: "rc_hr1_1",
      role: "assistant",
      content: [
        "我已逐行核对这个核对任务的脚本与下载清单，用大白话给你总结最关键的两点：",
        "",
        "- **安全边界很干净**：只从公开软件源 `pypi.org` 下载 2 个开源解析包，代码里没有任何上传接口，不会把受试者数据或本地笔记发出去。",
        "- **拒绝也不耽误大事**：如果你更看重全程完全断网，直接点「拒绝」并写一句「用本地离线口径核对即可」，我们已经拿到的 `0.7840` 主结果依然完整有效。",
      ].join("\n"),
      summaryForSubmission: "已核对仅只读下载公开评分依赖、无任何本地数据外传；同意本次单次联网核验。",
    },
  ],
};

const BASE_HUMAN_REQUEST_TIME_EXT: PreviewHumanRequestRecord = {
  item: {
    request_ref: "hr_01j9ka14time5",
    request_id: "req_time_05",
    revision: 1,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "research_time_extension",
    status: "open",
    obligation: "新发现的动态微调办法能把最难识别的浅睡阶段再提一截，是否多批 3 小时跑完剩余 3 折以彻底坐实？",
    business_purpose: "原定 4 小时只是参考预算（绝不会强制掐断任务）；多给 3 小时可一次性跑完 5 折对照，不延长也能凭已达标的主结论正常收口。",
    acceptance_conditions: [
      "拍板是否把参考投入时长增加 2–3 小时，或指示现在就按已有成果进入总结判断",
    ],
    direct_waiters: [{ waiter_ref: "w5", wait_scope: "quest" }],
  },
  helpContext: {
    background:
      "主方案（四频段信号自适应对齐）已经跑完 5 折，综合得分提升 +0.0420，稳稳超过我们原定的 ≥ 0.0300 及格线。紧接着测试的延伸想法「90 秒动态滑动窗口微调」刚完成前 2 折验证：它把全行业最难认准的浅睡 N1 阶段准确率又额外拉高了 +0.0120，而且遇到电极抖动时会自动降速保护、没有跑偏。",
    attempted_work: [
      {
        action: "先完成 30 秒 / 90 秒 / 180 秒三档窗口的前 2 折快速对比",
        outcome: "锁定 90 秒窗口收益最稳（N1 阶段额外 +0.0120），已淘汰表现波动大的 30 秒窗口，帮后面省下了一半算力",
      },
    ],
    problem:
      "本轮累计活跃研究时间已经走到 3 小时 42 分，快贴近最初设定的 4 小时参考预期；要把剩余 3 折全部跑完并做完消融汇总，大概还需要 2.5 到 3 小时。",
    requested_delivery:
      "请你权衡一下：是否愿意多批 3 小时把这项额外收益彻底坐实，还是见好就收、直接用已经达标的主方案成果收口？",
    impact:
      "提醒你放心：即使选择「暂不延长」，系统也绝不会粗暴杀掉正在跑的程序，只是不再继续追加新折次，直接带着现有扎实证据进入研究判断阶段。",
  },
  budgetContext: {
    elapsedMinutes: 222,
    initialBudgetMinutes: 240,
    requestedDeltaMinutes: 180,
    remainingWorkSummary: "跑完动态微调方案剩余 3 折验证，确认浅睡 N1 阶段额外 +0.0120 收益在全部受试者上都站得住脚，再汇总进入研究判断。",
  },
  requestCompanionMessages: [
    {
      id: "rc_hr2_1",
      role: "assistant",
      content: [
        "### 帮你算一笔性价比账",
        "",
        "1. **现在收口已经达标**：主方案的 `0.7840`（`+0.0420`）已经实打实入账，直接结题也能交代过去。",
        "2. **多给 3 小时的好处**：能一次性验证动态微调在 5 折上的普遍性，避免之后再专门开新一轮重复搭环境。",
      ].join("\n"),
      summaryForSubmission: "同意多批 3 小时参考时长，请把剩余 3 折跑完并重点盯紧浅睡 N1 阶段稳定性。",
    },
  ],
};

const BASE_HUMAN_REQUEST_EXTERNAL_MATERIAL: PreviewHumanRequestRecord = {
  item: {
    request_ref: "hr_01j9ka11api2",
    request_id: "req_api_02",
    revision: 2,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "external_material_api_access",
    status: "open",
    obligation: "请提供另一家医院睡眠数据的本地只读文件夹路径，验证我们的「劣质信号自动过滤标准」换设备后是否通用。",
    business_purpose: "判断当前发现的电极脱落过滤门槛，究竟是普适生理规律，还是只适用于现有这一种采集仪器。",
    acceptance_conditions: [
      "填入服务器上的本地只读文件夹路径（系统不复制大文件、不改原文件），或告知暂不引入外部数据",
    ],
    direct_waiters: [{ waiter_ref: "w2", wait_scope: "local" }],
  },
  helpContext: {
    background:
      "在逐段人工抽检 18 条识别得分偏低的夜间记录时，我们发现其中 14 条都出现了连续超过 90 秒的电极脱落或信号削顶——说白了，这批片段已经丢失了真实脑电波形，不是算法笨，而是原始信号坏掉了。团队据此拟定了一套自动过滤劣质片段的质控标准。",
    attempted_work: [
      {
        action: "排查当前已挂载的全部本地研究数据与公开样例目录",
        outcome: "现有数据全部来自同一套 100Hz 采集设备（Sleep-EDF），缺少第二家医院不同采样率设备的真实波形做交叉检验",
      },
    ],
    problem:
      "只有单一设备的样本时，没法拍胸脯保证这套质控过滤门槛换到另一家医院的 125Hz 仪器上不会误杀正常脑电记录。",
    requested_delivery:
      "如果服务器上已经存有另一家医院的匿名化睡眠数据（如 SHHS 子集），请直接给我们一个本地只读路径；如果手头暂时没有，告知我们即可。",
    impact:
      "提供路径后系统只会只读统计信号质量分布，绝不修改或拷贝原始大目录；若暂不提供，最终报告会老实注明「质控阈值当前仅在 100Hz 单设备队列验证」，不影响主线结题。",
  },
  requestCompanionMessages: [
    {
      id: "rc_hr_ext_1",
      role: "assistant",
      content:
        "如果宿主机里已经有 `/data/clinical/shhs_anon_subset` 目录，直接填进去就行：系统走只读外链挂载，不会复制几十 GB 原始数据，也不会改动你的原文件。",
      summaryForSubmission: "已提供本地只读目录 `/data/clinical/shhs_anon_subset`，请仅做信号质量门槛交叉核验。",
    },
  ],
};

const HISTORICAL_HUMAN_REQUEST_RESOLVED: PreviewHumanRequestRecord = {
  item: {
    request_ref: "hr_01j9k102hist",
    request_id: "req_hist_01",
    revision: 2,
    issuer: "deepfetch",
    quest_ref: "quest:qst_01j9k0",
    kind: "library_reconnect",
    status: "satisfied",
    obligation: "重新登录一次学校图书馆，帮系统补下 3 篇关键临床论文的实验参数附录。",
    business_purpose: "核对多中心论文在预处理时到底怎么切高通滤波和去工频干扰，避免我们和同行口径对不上。",
    acceptance_conditions: ["恢复机构文献下载权限并成功拉取 3 篇论文补充附录"],
    direct_waiters: [{ waiter_ref: "w_hist", wait_scope: "local" }],
  },
  helpContext: {
    background:
      "第 1 轮文献排查锁定了 12 篇最有代表性的跨医院睡眠分期论文，其中 9 篇的预处理参数已经在公开正文里查清，但还有 3 篇最关键的滤波阶数细节藏在期刊付费补充附录里。",
    attempted_work: [
      {
        action: "先尝试从开放获取预印本库与公开镜像检索补充表格",
        outcome: "只拿到了论文正文，3 份补充附录表 S2 仍需机构订阅权限才能下载",
      },
    ],
    problem:
      "此前登录的机构图书馆凭证已过期，自动文献下载通道暂时取不到这 3 份附录 PDF。",
    impact:
      "补齐后系统立刻完成了全部 12 篇临床协议对比表，帮第 2 轮精准排除了 0.5Hz 基线漂移口径差异。",
  },
  requestCompanionMessages: [],
  historicalReply: {
    decidedAt: "2026-12-24 21:10",
    decisionLabel: "已协助恢复",
    humanNote: "已在本地浏览器重新连上校园网并刷新图书馆登录态，请继续把剩下 3 份附录下完。",
    evaluationSummary: "3 篇临床附录 PDF 已全部入库归档，并直接支撑了第 2 轮 12 篇跨中心协议定性核查。",
  },
};

function makeProgramLogs(running: boolean): ProgramLogTargetStream[] {
  return [
    {
      targetRef: "tgt_01j9k9e7p4q2",
      targetLabel: "target_train_v2",
      fileName: "train.log",
      filePath: "work/cycle_02/tgt_01j9k9e7p4q2/logs/train.log",
      status: running ? "running" : "completed",
      byteStart: 4096,
      byteEnd: running ? 18842 : 24610,
      earlierLines: [
        {
          id: "t2_e1",
          segments: [
            { text: "[2026-12-25 13:02:11] ", tone: "dim" },
            { text: "[BOOT]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Python 3.11.9 · PyTorch 2.5.1+cu124 · GPU: NVIDIA A100-SXM4-80GB (mem_free=76.4 GiB)" },
          ],
        },
        {
          id: "t2_e2",
          segments: [
            { text: "[2026-12-25 13:02:14] ", tone: "dim" },
            { text: "[DATA]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Mounted linked_local dataset /data/sleep-edf-extended (39 subjects, fs=100Hz, split=fold_3)" },
          ],
        },
        {
          id: "t2_e3",
          segments: [
            { text: "[2026-12-25 13:02:19] ", tone: "dim" },
            { text: "[NORM]", tone: "ok", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Fitted robust 4-band quantile baseline (q=[0.10, 0.90]) in 2.41s | zero NaN channels" },
          ],
        },
      ],
      fileLines: [
        {
          id: "t2_l1",
          segments: [
            { text: "[2026-12-25 13:16:04] ", tone: "dim" },
            { text: "[INFO]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Fold 3/5 online TTA calibration · window=90s · affine_lr=3.0e-4 · seed=1024" },
          ],
        },
        {
          id: "t2_l2",
          segments: [
            { text: "Epoch 15/50 ", tone: "plain" },
            { text: "[======--------------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " 30% | " },
            { text: "loss=0.1680 val_acc=0.8610 macro_f1=0.7790 n1_f1=0.4810", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " | 13.8s", tone: "dim" },
          ],
        },
        {
          id: "t2_l3",
          segments: [
            { text: "Epoch 16/50 ", tone: "plain" },
            { text: "[=======-------------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " 32% | " },
            { text: "loss=0.1590 val_acc=0.8670 macro_f1=0.7815 n1_f1=0.4860", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " | 14.0s", tone: "dim" },
          ],
        },
        {
          id: "t2_l4",
          segments: [
            { text: "[2026-12-25 13:18:41] ", tone: "dim" },
            { text: "[WARN]", tone: "warn", rawAnsiPrefix: "\\x1b[33m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " sub-27 night2 epoch_idx=412..429 high artifact variance (16.4%); entropy gate clamped lr -> 0.5x" },
          ],
        },
        {
          id: "t2_l5",
          segments: [
            { text: "Epoch 17/50 ", tone: "plain" },
            { text: "[========------------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " 34% | " },
            { text: "loss=0.1490 val_acc=0.8710 macro_f1=0.7830 n1_f1=0.4885", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " | 14.1s", tone: "dim" },
          ],
        },
        {
          id: "t2_l6",
          segments: [
            { text: "Epoch 18/50 ", tone: "plain" },
            { text: "[==========----------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " 36% | " },
            { text: "loss=0.1420 val_acc=0.8740 macro_f1=0.7840 n1_f1=0.4910", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " | 14.2s", tone: "dim" },
          ],
        },
        ...(running
          ? []
          : [
              {
                id: "t2_l7",
                segments: [
                  { text: "[2026-12-25 13:34:12] ", tone: "dim" as const },
                  { text: "[OK]", tone: "ok" as const, rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
                  { text: " Completed 5/5 folds · saved exact_metrics.json (macro_f1=0.7840, std_f1=0.0010)" },
                ],
              },
            ]),
      ],
      rawOutputLines: [
        {
          id: "t2_raw_1",
          segments: [
            { text: "$ python -u scripts/run_tta_fold.py --fold 3 --window 90 --band-norm robust_q10_q90", tone: "info" },
          ],
        },
        {
          id: "t2_raw_2",
          segments: [
            { text: "[stdout] process pid=41892 started under workspace /work/cycle_02/tgt_01j9k9e7p4q2", tone: "dim" },
          ],
        },
        {
          id: "t2_raw_3",
          segments: [
            { text: "[stdout] redirecting detailed epoch stream to logs/train.log (tee enabled)", tone: "plain" },
          ],
        },
        {
          id: "t2_raw_4",
          segments: [
            { text: "[stdout] checkpoint saved: checkpoints/fold3_ep18_best.pt (macro_f1=0.7840)", tone: "ok" },
          ],
        },
      ],
      progressiveFileLines: running
        ? [
            {
              id: "t2_p1",
              segments: [
                { text: "Epoch 19/50 ", tone: "plain" },
                { text: "[===========---------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " 38% | " },
                { text: "loss=0.1375 val_acc=0.8760 macro_f1=0.7865 n1_f1=0.4940", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " | 14.0s", tone: "dim" },
              ],
            },
            {
              id: "t2_p2",
              segments: [
                { text: "[2026-12-25 13:20:09] ", tone: "dim" },
                { text: "[OK]", tone: "ok", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " Fold 3 checkpoint updated -> checkpoints/fold3_ep19.pt (delta_n1=+0.0120)" },
              ],
            },
            {
              id: "t2_p3",
              segments: [
                { text: "Epoch 20/50 ", tone: "plain" },
                { text: "[============--------]", tone: "bar", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " 40% | " },
                { text: "loss=0.1340 val_acc=0.8780 macro_f1=0.7880 n1_f1=0.4960", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " | 13.9s", tone: "dim" },
              ],
            },
          ]
        : [],
    },
    {
      targetRef: "tgt_01j9k9d3m2r8",
      targetLabel: "target_eval_ablation",
      fileName: "eval.log",
      filePath: "work/cycle_02/tgt_01j9k9d3m2r8/logs/eval.log",
      status: running ? "running" : "completed",
      byteStart: 1024,
      byteEnd: 11240,
      earlierLines: [
        {
          id: "t1_e1",
          segments: [
            { text: "[2026-12-25 12:41:02] ", tone: "dim" },
            { text: "[INFO]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Initializing deterministic 5-fold cross-subject evaluation suite" },
          ],
        },
      ],
      fileLines: [
        {
          id: "t1_l1",
          segments: [
            { text: "[2026-12-25 12:55:10] ", tone: "dim" },
            { text: "[EVAL]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " zscore_baseline       | " },
            { text: "macro_f1=0.7420 n1_f1=0.4120 kappa=0.7100", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
          ],
        },
        {
          id: "t1_l2",
          segments: [
            { text: "[2026-12-25 12:57:44] ", tone: "dim" },
            { text: "[EVAL]", tone: "ok", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " robust_4band_quantile | " },
            { text: "macro_f1=0.7840 n1_f1=0.4890 kappa=0.7500 delta_f1=+0.0420", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
          ],
        },
        {
          id: "t1_l3",
          segments: [
            { text: "[2026-12-25 13:04:19] ", tone: "dim" },
            { text: "[EVAL]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " ablation_no_delta     | " },
            { text: "macro_f1=0.7610 delta_f1=-0.0230", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
          ],
        },
        {
          id: "t1_l4",
          segments: [
            { text: "[2026-12-25 13:11:32] ", tone: "dim" },
            { text: "[EVAL]", tone: "info", rawAnsiPrefix: "\\x1b[36m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " seed_stability_1024   | " },
            { text: "macro_f1=0.7835 std_f1=0.0010", tone: "metric", rawAnsiPrefix: "\\x1b[96m", rawAnsiSuffix: "\\x1b[0m" },
          ],
        },
        {
          id: "t1_l5",
          segments: [
            { text: "[2026-12-25 13:18:52] ", tone: "dim" },
            { text: "[OK]", tone: "ok", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
            { text: " Verifying bootstrap 95% CI on remaining sub-cohort (n=1,240 epochs)..." },
          ],
        },
      ],
      rawOutputLines: [
        {
          id: "t1_raw_1",
          segments: [
            { text: "$ python -u scripts/eval_ablation_matrix.py --runs 6 --preserve-precision 4", tone: "info" },
          ],
        },
        {
          id: "t1_raw_2",
          segments: [
            { text: "[stdout] wrote metrics table -> artifacts/exact_metrics_rows.json (6 rows)", tone: "ok" },
          ],
        },
      ],
      progressiveFileLines: running
        ? [
            {
              id: "t1_p1",
              segments: [
                { text: "[2026-12-25 13:19:45] ", tone: "dim" },
                { text: "[OK]", tone: "ok", rawAnsiPrefix: "\\x1b[32m", rawAnsiSuffix: "\\x1b[0m" },
                { text: " Bootstrap 95% CI: [+0.0360, +0.0480] · zero fold inversions" },
              ],
            },
          ]
        : [],
    },
  ];
}

function makeBaseSessions(running: boolean, barrierFocus: boolean): PreviewRootSession[] {
  return [
    {
      sessionRef: "sess_c2_bundle",
      title: "Bundle 主控 · 第 2 轮执行调度与证据汇总",
      shortTitle: "Bundle 主控",
      kind: "stage",
      stage: "bundle",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      status: running ? "executing" : "completed",
      isCurrent: true,
      elapsedSeconds: 4120,
      lastUpdatedSecondsAgo: running ? 2 : 184,
      outputBytes: 15_240,
      subagents: [
        { name: "T1 评估核验", role: "指标对照", status: "completed" },
        { name: "T2 滑窗校准", role: "在线校准", status: running ? "running" : "completed" },
        { name: "T3 外部基准", role: "待单次授权", status: "waiting" },
      ],
      events: [
        {
          id: "ev_b1",
          timestamp: "13:12:08",
          kind: "thought",
          title: "核对本轮工作包覆盖进度",
          body: "T1（四频段鲁棒分位归一化主对照）已交卷并完成 6 组精确指标入账；T2 正在执行第 3/5 折 90s 滑窗在线校准，同时 T3 因拉取外部评测包已发起单次授权请求，不阻塞主线继续推进。",
        },
        {
          id: "ev_b2",
          timestamp: "13:14:22",
          kind: "tool",
          toolName: "inspect_target_evidence",
          toolDuration: "0.8s",
          title: "拉取 T1 精确指标与消融证据",
          body: "读取 T1 交卷摘要、6 组精确指标（保留 4 位小数尾零）及 12 篇临床协议定性核查记录，确认无随机种子倒挂。",
          metricsSnippet: [
            { key: "macro_f1", value_text: "0.7840" },
            { key: "delta_f1", value_text: "+0.0420" },
            { key: "std_f1", value_text: "0.0010" },
          ],
        },
        {
          id: "ev_b3",
          timestamp: "13:17:05",
          kind: "observation",
          title: barrierFocus ? "记录 T4 科学障碍并准备上层协调摘要" : "观察并行工作项状态分布",
          body: barrierFocus
            ? "T4 反馈高伪迹子集（电极脱落 >15%）有效生理信号占比跌破 22%，属真实科学边界而非代码故障；准备在 Bundle 收口说明中以中性上层协调（scope_tradeoff）交由研究判断决定是否拆立质控子课题。"
            : "当前 4 项任务中 1 项已交付、1 项运行中、1 项待人类单次授权、1 项确认科学障碍；持续观察 T2 后台 train.log 的 N1 阶段稳定性，预计无需重复派单。",
        },
        {
          id: "ev_b4",
          timestamp: "13:18:48",
          kind: "output",
          title: "实时进度整理",
          body: "已在时间线同步更新阶段脉络：四频段鲁棒分位归一化在全部常规受试者折上保持一致提升，且推理零额外延迟；待 T2 当前折收敛后整理汇总报告提交研究判断。",
        },
      ],
      progressiveQueue: running
        ? [
            {
              id: "ev_b_live1",
              timestamp: "13:19:15",
              kind: "observation",
              title: "读取 T2 第 19 轮在线校准最新指标",
              body: "T2 第 3 折 Epoch 19 输出显示 val_acc 稳步抬升至 0.8760，N1 F1 达 0.4940，未见类别坍塌迹象。",
              metricsSnippet: [
                { key: "val_acc", value_text: "0.8760" },
                { key: "n1_f1", value_text: "0.4940" },
              ],
            },
            {
              id: "ev_b_live2",
              timestamp: "13:19:42",
              kind: "thought",
              title: "对比 90s 与 30s 滑窗方差",
              body: "90s 滑窗在过渡段比 30s 滑窗波动降低约 35%，且在 sub-27 高伪迹片段自动触发熵门控降学习率，稳定性符合预期。",
            },
            {
              id: "ev_b_live3",
              timestamp: "13:20:10",
              kind: "tool",
              toolName: "check_program_log_tail",
              toolDuration: "0.3s",
              title: "核对后台程序日志尾行与显存占用",
              body: "train.log 与 eval.log 均保持正常追加写入，宿主机 A100 显存稳定在 34.2 / 80.0 GiB，无 OOM 或 IO 阻塞。",
            },
          ]
        : [],
    },
    {
      sessionRef: "sess_t2_tta",
      title: "T2 · 测试时轻量化归一化层在线校准",
      shortTitle: "T2 · 在线校准",
      kind: "target",
      stage: "bundle",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      targetRef: "tgt_01j9k9e7p4q2",
      status: running ? "executing" : "completed",
      isCurrent: false,
      elapsedSeconds: 1840,
      lastUpdatedSecondsAgo: running ? 1 : 210,
      outputBytes: 9_820,
      subagents: [{ name: "熵门控诊断", role: "稳定性核查", status: running ? "running" : "completed" }],
      events: [
        {
          id: "ev_t2_1",
          timestamp: "13:05:12",
          kind: "thought",
          title: "确定仅更新归一化仿射参数的轻量方案",
          body: "冻结全部卷积与注意力主干权重，仅对四频段缩放层后的 16 组仿射参数做单批熵最小化更新，并加设高方差片段学习率衰减门控。",
        },
        {
          id: "ev_t2_2",
          timestamp: "13:16:04",
          kind: "tool",
          toolName: "launch_training_job",
          toolDuration: "running",
          title: "启动第 3/5 折 90s 滑窗校准程序",
          body: "后台进程已输出至 `logs/train.log`（可在底部「程序运行日志」黑窗口实时追尾每个 Epoch 读数）。",
        },
        {
          id: "ev_t2_3",
          timestamp: "13:18:45",
          kind: "observation",
          title: "Epoch 18 验证读数稳定",
          body: "在 sub-27 高伪迹片段自动降学习率后，未出现漂移，N1 阶段 F1 较四频段静态基线继续提升 +0.0120。",
          metricsSnippet: [
            { key: "val_acc", value_text: "0.8740" },
            { key: "delta_n1", value_text: "+0.0120" },
          ],
        },
      ],
      progressiveQueue: running
        ? [
            {
              id: "ev_t2_live1",
              timestamp: "13:19:20",
              kind: "observation",
              title: "Epoch 19 检查点落盘",
              body: "已保存 fold3_ep19.pt，准备进入 Epoch 20 验证。",
              metricsSnippet: [{ key: "macro_f1", value_text: "0.7865" }],
            },
          ]
        : [],
    },
    {
      sessionRef: "sess_t1_norm",
      title: "T1 · 四频段鲁棒分位归一化主对照",
      shortTitle: "T1 · 频段归一化",
      kind: "target",
      stage: "bundle",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      targetRef: "tgt_01j9k9d3m2r8",
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 2640,
      lastUpdatedSecondsAgo: 620,
      outputBytes: 12_410,
      subagents: [],
      events: [
        {
          id: "ev_t1_1",
          timestamp: "12:41:00",
          kind: "tool",
          toolName: "run_cross_subject_eval",
          toolDuration: "18m 42s",
          title: "执行 5 折跨被试留一验证与 2 组关键消融",
          body: "在统一随机种子（seed=1024）与相同受试者划分下对比原始 Z-score、四频段分位归一化、移除 δ 频带、3σ 硬截断四组方案。",
        },
        {
          id: "ev_t1_2",
          timestamp: "13:02:30",
          kind: "output",
          title: "已交卷并接纳正式指标与研究笔记",
          body: "全部 6 组精确指标已原样入账，宏平均 F1 从 0.7420 提升至 0.7840（+0.0420），同时完成 12 篇临床协议定性核查。",
          metricsSnippet: [
            { key: "macro_f1", value_text: "0.7840" },
            { key: "n1_f1", value_text: "0.4890" },
            { key: "kappa", value_text: "0.7500" },
          ],
        },
      ],
    },
    {
      sessionRef: "sess_t4_barrier",
      title: "T4 · 高伪迹临床记录鲁棒性压力核验",
      shortTitle: "T4 · 高伪迹核验",
      kind: "target",
      stage: "bundle",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      targetRef: "tgt_01j9k9g4k2x9",
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 980,
      lastUpdatedSecondsAgo: 890,
      outputBytes: 6_320,
      subagents: [],
      events: [
        {
          id: "ev_t4_1",
          timestamp: "12:48:10",
          kind: "observation",
          title: "波形质量抽检确认电极脱落饱和",
          body: "对 18 段低分记录逐段复核发现，14 段存在连续 >90s 电极脱落与满量程削波，有效生理波形占比低于 22%。",
        },
        {
          id: "ev_t4_2",
          timestamp: "12:56:40",
          kind: "output",
          title: "如实提交科学障碍（origin=agent，非故障）",
          body: "拒绝通过强行调参过拟合噪声伪造高分；已将边界证据整理提交给 Bundle 与研究判断，建议拆立前置质控拒识子课题。",
        },
      ],
    },
    {
      sessionRef: "sess_c2_idea",
      title: "Idea · 第 2 轮候选路线构思",
      shortTitle: "Idea · 思路",
      kind: "stage",
      stage: "idea",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 420,
      lastUpdatedSecondsAgo: 4600,
      outputBytes: 5_180,
      subagents: [],
      events: [
        {
          id: "ev_i1",
          timestamp: "11:42:10",
          kind: "thought",
          title: "结合第 1 轮证伪结论梳理实质不同的 3 条路线",
          body: "第 1 轮已排除“单纯加深网络容量”路线，本轮提出频段鲁棒分位归一化、测试时轻量熵校准、跨中心协议定性核查 3 条互补路线。",
        },
        {
          id: "ev_i2",
          timestamp: "11:48:55",
          kind: "output",
          title: "已提交 3 条候选路线并获接纳",
          body: "建议优先并行验证 idea_band_norm 与 idea_lit_audit，避免把预算提前消耗在未经验证的在线更新策略上。",
        },
      ],
    },
    {
      sessionRef: "sess_c2_plan",
      title: "Plan · 第 2 轮研究计划与工作包批复",
      shortTitle: "Plan · 计划",
      kind: "stage",
      stage: "plan",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 360,
      lastUpdatedSecondsAgo: 4200,
      outputBytes: 6_040,
      subagents: [],
      events: [
        {
          id: "ev_p1",
          timestamp: "11:51:15",
          kind: "output",
          title: "签批 2 项核心义务与受控工作包",
          body: "基于 4 小时参考投入，优先批复四频段归一化主对照与 12 篇临床协议定性核查，并将涉及外网拉包的第三方评测脚本隔离为独立待授权工作包。",
        },
      ],
    },
    {
      sessionRef: "sess_c2_reasoning",
      title: "Reasoning · 第 2 轮全局科学定性",
      shortTitle: "Reasoning · 判断",
      kind: "stage",
      stage: "reasoning",
      cycleRef: "cyc_01j9k8x2b9q1",
      cycleOrdinal: 2,
      status: running ? "waiting" : "completed",
      isCurrent: false,
      elapsedSeconds: running ? 0 : 680,
      lastUpdatedSecondsAgo: running ? 0 : 120,
      outputBytes: running ? 0 : 8_940,
      subagents: [],
      events: running
        ? [
            {
              id: "ev_r_wait",
              timestamp: "等待进入",
              kind: "thought",
              title: "尚未进入第 2 轮研究判断",
              body: "当前仍处于执行与证据（Bundle）阶段；待 Bundle 提交收口报告后，研究判断将综合全部跨轮证据做出转向或结题决定。",
            },
          ]
        : [
            {
              id: "ev_r_done",
              timestamp: "13:38:20",
              kind: "output",
              title: "形成跨轮科学定性与交付建议",
              body: "四频段鲁棒分位归一化在全部 5 折上稳定带来 +0.0420 宏平均 F1 提升并满足原定 ≥ 0.0300 交付门槛；高伪迹边界已清晰记录并在报告中给出前置质控建议。",
            },
          ],
    },
    {
      sessionRef: "sess_c1_idea",
      title: "Idea · 第 1 轮退化归因假设构思",
      shortTitle: "C1 Idea",
      kind: "stage",
      stage: "idea",
      cycleRef: "cyc_01j9j4a1c8m0",
      cycleOrdinal: 1,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 310,
      lastUpdatedSecondsAgo: 28_800,
      outputBytes: 4_120,
      subagents: [],
      events: [
        {
          id: "ev_c1_i1",
          timestamp: "昨日 17:10:22",
          kind: "output",
          title: "提出第 1 轮两条对照假设",
          body: "围绕跨被试退化现象，提出两条可证伪路线：① 扩展残差网络深度（12 层 → 32 层）检验模型表达容量；② 复现原始 Z-score 跨被试 5 折基准并定位高频/低频漂移分布。",
        },
      ],
    },
    {
      sessionRef: "sess_c1_plan",
      title: "Plan · 第 1 轮基线复现与扩容对照计划",
      shortTitle: "C1 Plan",
      kind: "stage",
      stage: "plan",
      cycleRef: "cyc_01j9j4a1c8m0",
      cycleOrdinal: 1,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 260,
      lastUpdatedSecondsAgo: 28_400,
      outputBytes: 3_860,
      subagents: [],
      events: [
        {
          id: "ev_c1_p1",
          timestamp: "昨日 17:16:40",
          kind: "output",
          title: "批复第 1 轮基线复现与 32 层对照工作包",
          body: "先统一 Sleep-EDF 跨被试留一折划分与随机种子，再分别跑 12 层基线与 32 层扩容对照，用相同口径判断容量是否是主要瓶颈。",
        },
      ],
    },
    {
      sessionRef: "sess_c1_bundle",
      title: "Bundle · 第 1 轮基线复现与扩容证伪执行",
      shortTitle: "C1 Bundle",
      kind: "stage",
      stage: "bundle",
      cycleRef: "cyc_01j9j4a1c8m0",
      cycleOrdinal: 1,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 2140,
      lastUpdatedSecondsAgo: 26_100,
      outputBytes: 8_420,
      subagents: [],
      events: [
        {
          id: "ev_c1_b1",
          timestamp: "昨日 17:48:15",
          kind: "tool",
          toolName: "run_depth_ablation",
          toolDuration: "24m 10s",
          title: "完成 12 层基线与 32 层残差网络 5 折对照",
          body: "12 层 Z-score 基线 Macro F1 = 0.7420；32 层残差网络仅录得 0.7440（+0.0020），且跨医院设备增益方差放大 1.6 倍。",
          metricsSnippet: [
            { key: "base_12L", value_text: "0.7420" },
            { key: "deep_32L", value_text: "0.7440" },
            { key: "delta", value_text: "+0.0020" },
          ],
        },
        {
          id: "ev_c1_b2",
          timestamp: "昨日 17:55:02",
          kind: "output",
          title: "第 1 轮证据收口交付",
          body: "两项对照均已验真入账：单纯增加模型深度对跨被试域偏移几乎无有效收益，同时频谱诊断显示 δ/θ 频带幅值跨受试者漂移高达 3.4 倍。",
        },
      ],
    },
    {
      sessionRef: "sess_c1_reasoning",
      title: "Reasoning · 第 1 轮科学定性与转向决策",
      shortTitle: "C1 Reasoning",
      kind: "stage",
      stage: "reasoning",
      cycleRef: "cyc_01j9j4a1c8m0",
      cycleOrdinal: 1,
      status: "completed",
      isCurrent: false,
      elapsedSeconds: 480,
      lastUpdatedSecondsAgo: 25_600,
      outputBytes: 6_210,
      subagents: [],
      events: [
        {
          id: "ev_c1_r1",
          timestamp: "昨日 18:04:19",
          kind: "thought",
          title: "排除模型容量假设，重定第 2 轮攻关方向",
          body: "网络从 12 层加深至 32 层仅带来 +0.0020 波动且加剧对训练设备增益的过拟合，足以证伪「容量不足」假设。",
        },
        {
          id: "ev_c1_r2",
          timestamp: "昨日 18:09:44",
          kind: "output",
          title: "签发进入第 2 轮：转向频段归一化与轻量在线校准",
          body: "决定放弃重训更深主干的分支，第 2 轮聚焦零额外延迟的四频段鲁棒分位归一化、轻量测试时在线校准及跨中心临床预处理协议核查。",
        },
      ],
    },
  ];
}

function summarizeTargetsForBundle(
  targets: readonly PreviewTimelineTarget[],
  opts: {
    report_accepted: boolean;
    escalation: BundleSummaryView["escalation"];
    notes: string;
  },
): BundleSummaryView {
  const counts = {
    committed: 0,
    running: 0,
    pending: 0,
    semantic_barrier: 0,
    technical_blocker: 0,
    cancelled: 0,
  };
  for (const t of targets) {
    counts[t.canonicalStatus] += 1;
  }
  return {
    total: targets.length,
    counts,
    report_accepted: opts.report_accepted,
    skipped: false,
    escalation: opts.escalation,
    notes: opts.notes,
  };
}

function makeTimelineQuestions(
  scenario: PreviewScenarioId,
): PreviewQuestionNodeData[] {
  const isCompletedCycle =
    scenario === "awaiting_completion" || scenario === "ended";
  const isBarrierFocus = scenario === "barrier_escalation";
  const isBlocked = scenario === "authoritative_block";

  const targetT1: PreviewTimelineTarget = {
    targetRef: "tgt_01j9k9d3m2r8",
    label: "T1 · 四频段鲁棒分位归一化主对照",
    canonicalStatus: "committed",
    statusLabel: "结果已接纳",
    summary: "完成全部 5 折跨被试验证与消融对照，宏平均 F1 稳定提升至 0.7840，同时完成 12 篇临床协议定性核查。",
    metricsRows: SPECIMEN_METRICS_ROWS,
    metricsRowsTotal: 8,
    metricsRowsTruncated: true,
    researchNoteExcerpt: "四频段分位对齐有效吸收了跨设备增益漂移，且跨种子标准差仅 0.0010。",
    researchNoteHref: "#preview-note-t1",
    resultAssetHref: "#preview-result-t1",
    runRef: "tr_01j9k9d301",
    sessionRef: "sess_t1_norm",
    signalAnchor: {
      kind: "discovery",
      label: "★ 待确认发现",
      headline: "Macro F1 0.7420 → 0.7840（+0.0420）",
    },
  };

  const targetT2: PreviewTimelineTarget = {
    targetRef: "tgt_01j9k9e7p4q2",
    label: "T2 · 测试时轻量化归一化层在线校准",
    canonicalStatus: isCompletedCycle ? "committed" : "running",
    statusLabel: isCompletedCycle ? "结果已接纳" : "执行中",
    summary: isCompletedCycle
      ? "已完成 5 折 90s 滑窗测试时在线校准，浅睡 N1 阶段额外提升 +0.0120。"
      : "正在第 3/5 折评估 90s 滑窗对 N1 过渡段稳定性的增益（Epoch 18/50，详见底部程序日志）。",
    metricsRows: [
      {
        run_key: "run_tta_90s",
        method_label: "90s 滑窗测试时校准（当前折）",
        attempt_key: "eval_tta_01",
        metrics: [
          { key: "val_acc", value_text: "0.8740" },
          { key: "delta_n1", value_text: "+0.0120" },
        ],
        summary: "熵门控在高伪迹段自动降学习率，未发生坍塌。",
        verdict: isCompletedCycle ? "优于静态基线" : "阶段读数稳定",
        evaluation_status: "measurement_accepted",
      },
    ],
    metricsRowsTotal: 1,
    researchNoteExcerpt: "90s 滑窗在过渡段比 30s 滑窗波动降低约 35%。",
    researchNoteHref: "#preview-note-t2",
    runRef: "tr_01j9k9e702",
    sessionRef: "sess_t2_tta",
  };

  const targetT3: PreviewTimelineTarget = {
    targetRef: "tgt_01j9k9f1n8v5",
    label: "T3 · 外部公开评分工具口径复核",
    canonicalStatus: isCompletedCycle ? "cancelled" : "pending",
    statusLabel: isCompletedCycle ? "已取消" : "等待高风险授权",
    summary: isCompletedCycle
      ? "已由离线交叉验真替代，按计划收口取消外网依赖分支。"
      : "需从公开源只读下载第三方评分依赖包，已自动暂停并等待你拍板（非故障，不标红）。",
    barrierOrBlockerReason: isCompletedCycle
      ? null
      : "等待你在审阅弹窗中决定是否放行本次单次联网下载，或改用本地离线口径。",
    researchNoteExcerpt: "已核对 9/11 离线依赖，仅缺 2 个公开解析小工具（约 48 MB）。",
    researchNoteHref: "#preview-note-t3",
    runRef: "tr_01j9k9f103",
    sessionRef: "sess_c2_bundle",
    signalAnchor: isCompletedCycle
      ? undefined
      : {
          kind: "pending",
          label: "◷ 等待授权",
          headline: "外部公开评分工具复核",
          opensHumanRequestRef: "hr_01j9ka13auth4",
        },
  };

  const targetT4Qualitative: PreviewTimelineTarget = {
    targetRef: "tgt_01j9k9g4k2x9",
    label: "T4 · 高伪迹临床记录鲁棒性压力核验",
    canonicalStatus: "semantic_barrier",
    statusLabel: "遇到科学障碍",
    summary:
      "在电极脱落占比 >15% 的临床子集上，单通道频段归一化无法恢复缺失生理波形，属真实物理与信息论边界（非系统故障）。",
    barrierOrigin: "agent",
    barrierOrBlockerReason:
      "18 段异常记录中 14 段存在连续 >90s 电极脱落饱和，有效生理信号占比 < 22%，建议拆立前置质控拒识子课题。",
    metricsRows: isBarrierFocus ? QUALITATIVE_ONLY_METRICS : [],
    metricsRowsTotal: isBarrierFocus ? 2 : 0,
    researchNoteExcerpt: "纯定性人工抽检 18 段夜间异常波形：14/18 为硬件脱落削波，非模型容量缺陷。",
    researchNoteHref: "#preview-note-t4",
    resultAssetHref: "#preview-result-t4",
    runRef: "tr_01j9k9g404",
    sessionRef: "sess_t4_barrier",
    signalAnchor: {
      kind: "barrier",
      label: "◇ 科学障碍",
      headline: "电极脱落 >15%（非故障）",
    },
  };

  const targetT5Blocker: PreviewTimelineTarget = {
    targetRef: "tgt_01j9k9h8w1c3",
    label: "T5 · 全量夜间长序列缓存预构建",
    canonicalStatus: "technical_blocker",
    statusLabel: "执行遇阻",
    summary: "生成预处理特征缓存时临时卷空间不足导致子进程退出，局部自动重试已耗尽。",
    barrierOrigin: "system",
    barrierOrBlockerReason: "临时工作区所在分区剩余空间不足（< 128 MB），释放空间或切换输出卷后可恢复。",
    researchNoteExcerpt: "已在崩溃前保留前 28 名受试者检查点，解除阻塞后可断点续跑。",
    researchNoteHref: "#preview-note-t5",
    runRef: "tr_01j9k9h805",
    sessionRef: "sess_c2_bundle",
    signalAnchor: {
      kind: "blocker",
      label: "▲ 执行遇阻",
      headline: "临时特征缓存卷空间不足",
    },
  };

  const cycle2Targets: PreviewTimelineTarget[] = isBarrierFocus
    ? [targetT1, targetT4Qualitative, targetT3]
    : isBlocked
      ? [targetT1, targetT3, targetT4Qualitative, targetT5Blocker]
      : [targetT1, targetT2, targetT3, targetT4Qualitative];

  const bundleSummary = summarizeTargetsForBundle(cycle2Targets, {
    report_accepted: isCompletedCycle,
    escalation: isCompletedCycle || isBlocked ? null : SPECIMEN_BUNDLE_SUMMARY.escalation,
    notes: isCompletedCycle
      ? "全部核心对照与定性协议核查已交付入账，高伪迹科学边界已完整记录并提交研究判断。"
      : isBarrierFocus
        ? "主对照收益已稳固，高伪迹边界与跨院采样率缺口已汇总提请上层研究协调。"
        : isBlocked
          ? "已交付主对照，但连续交卷校验受阻且 T5 缓存卷空间不足，已安全停机等待人工核对。"
          : "T1 主对照已交付入账；T2 正在推进第 3 折校准；T3 等待你决定单次联网核验；T4 已确认高伪迹物理边界。",
  });

  const cycle1Node: PreviewCycleNodeData = {
    cycleRef: "cyc_01j9j4a1c8m0",
    ordinal: 1,
    title: "第 1 轮 · 跨被试退化基线复现与模型深度证伪",
    strategicVerdict:
      "网络从 12 层加深至 32 层仅提升 +0.0020，排除单纯扩容路线。→ 下一轮转向四频段归一化与轻量在线校准。",
    defaultOpen: false,
    recorderNode: {
      node_key: "cycle:cyc_01j9j4a1c8m0",
      kind: "cycle",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: "cyc_01j9j4a1c8m0",
      stage: null,
      target_ref: null,
      summary:
        "复现跨被试退化基线（Macro F1 = 0.7420），证伪「加深残差网络至 32 层可缓解跨院域偏移」假设，为第 2 轮聚焦频带归一化确立起点。",
      summary_kind: "accepted_conclusion",
      milestone: false,
      reassessment_pending: false,
      status: "ready",
      source_hash: "src_c1_v2",
      summarized_source_hash: "src_c1_v2",
      updated_at: 1766598000,
      sources: [{ ref: "out_c1_reasoning", label: "reasoning outcome" }],
    },
    stages: [
      {
        stage: "idea",
        status: "completed",
        sessionRef: "sess_c1_idea",
        idea: {
          candidates: [
            {
              key: "idea_c1_depth",
              title: "扩展残差网络深度（12 层 → 32 层）检验模型容量瓶颈",
              summary: "在相同预处理下增加主干深度，检验是否因欠拟合导致跨被试退化。",
            },
            {
              key: "idea_c1_spectral",
              title: "跨受试者频谱幅值漂移基准诊断",
              summary: "量化 δ/θ/α/β 四个睡眠频带在跨医院记录中的分布偏移幅度。",
            },
          ],
          recommendation: "并行完成基线复现与 32 层对照，先排除容量假设。",
        },
        recorderNode: {
          node_key: "stage:cyc_01j9j4a1c8m0:idea",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9j4a1c8m0",
          stage: "idea",
          target_ref: null,
          summary: "提出容量扩展对照与频谱漂移诊断两条初步路线，用于定位跨被试退化根因。",
          summary_kind: "process",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_c1_i",
          summarized_source_hash: "src_c1_i",
          updated_at: 1766591000,
          sources: [{ ref: "out_c1_idea", label: "idea outcome" }],
        },
      },
      {
        stage: "plan",
        status: "completed",
        sessionRef: "sess_c1_plan",
        plan: {
          rationale: "先统一 5 折跨被试划分与随机种子，用最小算力检验加深网络是否有效。",
          obligations: [
            { key: "ob_c1_1", statement: "确立统一划分下的 Z-score 基准读数", status: "covered" },
            { key: "ob_c1_2", statement: "验证加深网络至 32 层能否显著改善泛化", status: "covered" },
          ],
          work_briefs: [
            { key: "wb_c1_base", title: "12 层基线与 32 层扩容 5 折对照", goal: "输出统一口径指标与频带方差诊断。" },
          ],
          bundle_disposition: "work_required",
        },
        recorderNode: {
          node_key: "stage:cyc_01j9j4a1c8m0:plan",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9j4a1c8m0",
          stage: "plan",
          target_ref: null,
          summary: "签批统一 5 折划分下的基线复现与 32 层扩容对照工作包。",
          summary_kind: "process",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_c1_p",
          summarized_source_hash: "src_c1_p",
          updated_at: 1766592000,
          sources: [{ ref: "out_c1_plan", label: "plan outcome" }],
        },
      },
      {
        stage: "bundle",
        status: "completed",
        sessionRef: "sess_c1_bundle",
        bundleSummary: {
          total: 2,
          counts: { committed: 2, running: 0, pending: 0, semantic_barrier: 0, technical_blocker: 0, cancelled: 0 },
          report_accepted: true,
          skipped: false,
          escalation: null,
          notes: "12 层基线录得 0.7420，32 层仅 0.7440（+0.0020）且方差放大，频谱诊断确认 δ/θ 频带跨受试者漂移显著。",
        },
        recorderNode: {
          node_key: "stage:cyc_01j9j4a1c8m0:bundle",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9j4a1c8m0",
          stage: "bundle",
          target_ref: null,
          summary: "2 项基线与扩容对照均已交付：12 层录得 0.7420，32 层仅 0.7440（+0.0020），并定位到 3.4 倍频带幅值漂移。",
          summary_kind: "accepted_conclusion",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_c1_b",
          summarized_source_hash: "src_c1_b",
          updated_at: 1766596000,
          sources: [{ ref: "out_c1_bundle", label: "Accepted Bundle report" }],
        },
      },
      {
        stage: "reasoning",
        status: "completed",
        sessionRef: "sess_c1_reasoning",
        reasoning: {
          essence: "模型深度从 12 层扩至 32 层仅带来 +0.0020 波动且过拟合训练医院设备增益，排除容量瓶颈假设。",
          big_picture: "确认退化主导因素位于输入频段分布漂移，决定第 2 轮转向无参频段归一化与轻量在线校准。",
          key_findings_count: 2,
          cruxes_count: 1,
          transition_kind: "next_cycle",
          transition_label: "进入第 2 轮 · 聚焦预处理校准",
        },
        recorderNode: {
          node_key: "stage:cyc_01j9j4a1c8m0:reasoning",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9j4a1c8m0",
          stage: "reasoning",
          target_ref: null,
          summary: "排除单纯加深网络路线，正式转向第 2 轮频段分布对齐与轻量在线校准。",
          summary_kind: "accepted_conclusion",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_c1_r",
          summarized_source_hash: "src_c1_r",
          updated_at: 1766598000,
          sources: [{ ref: "out_c1_reasoning", label: "reasoning outcome" }],
        },
      },
    ],
  };

  const cycle2Node: PreviewCycleNodeData = {
    cycleRef: "cyc_01j9k8x2b9q1",
    ordinal: 2,
    title: "第 2 轮 · 四频段归一化主对照与在线测试时校准",
    strategicVerdict: isCompletedCycle
      ? "四频段归一化与 90s 在线校准均证实稳定增益（Macro F1 0.7840，+0.0420），已清晰剥离高伪迹边界并提交结题候选。"
      : undefined,
    defaultOpen: true,
    recorderNode: {
      node_key: "cycle:cyc_01j9k8x2b9q1",
      kind: "cycle",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: "cyc_01j9k8x2b9q1",
      stage: null,
      target_ref: null,
      summary: isCompletedCycle
        ? "本轮核心工作包均已收口：常规受试者上四频段归一化与 90s 在线校准均证实稳定增益，并已提交结题候选与交付文件。"
        : "本轮验证频段归一化与轻量在线校准的独立贡献：主对照已稳定交付（0.7840），在线校准推进中，高伪迹边界已确认非代码故障。",
      summary_kind: isCompletedCycle ? "accepted_conclusion" : "tentative_finding",
      milestone: false,
      reassessment_pending: false,
      status: scenario === "active" ? "updating" : "ready",
      source_hash: "src_c2_v6",
      summarized_source_hash: scenario === "active" ? "src_c2_v5" : "src_c2_v6",
      updated_at: 1766642400,
      sources: [
        { ref: "cyc_01j9k8x2b9q1", label: "Cycle identity and focus" },
        { ref: "out_c2_bundle", label: "Accepted Bundle report" },
      ],
    },
    stages: [
      {
        stage: "idea",
        status: "completed",
        sessionRef: "sess_c2_idea",
        idea: SPECIMEN_IDEA_NORMAL,
        recorderNode: {
          node_key: "stage:cyc_01j9k8x2b9q1:idea",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9k8x2b9q1",
          stage: "idea",
          target_ref: null,
          summary:
            "在排除单纯扩容后，提出四频段鲁棒分位归一化、轻量测试时熵校准、跨中心临床协议核查 3 条互补路线，建议优先推进无参归一化与协议核查。",
          summary_kind: "process",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_i2",
          summarized_source_hash: "src_i2",
          updated_at: 1766636800,
          sources: [{ ref: "out_c2_idea", label: "idea outcome" }],
        },
      },
      {
        stage: "plan",
        status: "completed",
        sessionRef: "sess_c2_plan",
        plan: SPECIMEN_PLAN_NORMAL,
        recorderNode: {
          node_key: "stage:cyc_01j9k8x2b9q1:plan",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9k8x2b9q1",
          stage: "plan",
          target_ref: null,
          summary:
            "基于 4 小时参考投入，签批四频段归一化主对照与 12 篇临床协议核查 2 项义务，并将涉外网拉包的第三方评分脚本隔离为独立待授权工作包。",
          summary_kind: "process",
          milestone: false,
          reassessment_pending: false,
          status: "ready",
          source_hash: "src_p2",
          summarized_source_hash: "src_p2",
          updated_at: 1766637600,
          sources: [{ ref: "out_c2_plan", label: "plan outcome" }],
        },
      },
      {
        stage: "bundle",
        status: isCompletedCycle
          ? "completed"
          : isBlocked
            ? "blocked"
            : isBarrierFocus
              ? "active"
              : "running",
        sessionRef: "sess_c2_bundle",
        bundleSummary,
        targets: cycle2Targets,
        recorderNode: {
          node_key: "stage:cyc_01j9k8x2b9q1:bundle",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9k8x2b9q1",
          stage: "bundle",
          target_ref: null,
          summary: isBlocked
            ? "T1 主对照已交付，但连续 8 次交卷校验未通过且 T5 特征缓存卷空间不足，已安全停机等待人工核对解除。"
            : isCompletedCycle
              ? "四频段归一化主对照（0.7840）与 90s 在线校准（+0.0120）均已交付入账；高伪迹边界已如实归档供研究判断定性。"
              : "T1 主对照已稳定交付（0.7420 → 0.7840，零额外延迟）；T2 正在推进第 3/5 折在线校准；T4 确认高伪迹物理边界后未硬凑参数，已准备中性上层协调说明。",
          summary_kind: isCompletedCycle ? "accepted_conclusion" : "tentative_finding",
          milestone: !isCompletedCycle && !isBlocked,
          reassessment_pending: false,
          status: scenario === "active" ? "updating" : "ready",
          source_hash: "src_b2_v4",
          summarized_source_hash: scenario === "active" ? "src_b2_v3" : "src_b2_v4",
          updated_at: 1766642300,
          sources: [
            { ref: "obs_bundle", label: "bundle stage observation" },
            { ref: "out_c2_bundle", label: "Accepted Bundle report" },
          ],
        },
      },
      {
        stage: "reasoning",
        status: isCompletedCycle ? "completed" : "idle",
        sessionRef: "sess_c2_reasoning",
        reasoning: isCompletedCycle ? SPECIMEN_REASONING_DETAIL : undefined,
        recorderNode: {
          node_key: "stage:cyc_01j9k8x2b9q1:reasoning",
          kind: "stage",
          question_ref: "q_01j9k2m7a4p0",
          cycle_ref: "cyc_01j9k8x2b9q1",
          stage: "reasoning",
          target_ref: null,
          summary: isCompletedCycle
            ? "综合两轮定量与定性证据：四频段鲁棒分位归一化稳定超越原定交付门槛，高伪迹边界已剥离清晰，正式提交结题候选供你审阅。"
            : "等待执行汇总，判断是否继续投入在线校准及单独立项高伪迹前置质控。",
          summary_kind: isCompletedCycle ? "accepted_conclusion" : "process",
          milestone: isCompletedCycle,
          reassessment_pending: scenario === "awaiting_completion",
          status: "ready",
          source_hash: "src_r2",
          summarized_source_hash: "src_r2",
          updated_at: isCompletedCycle ? 1766643500 : null,
          sources: isCompletedCycle
            ? [{ ref: "out_c2_reasoning", label: "reasoning outcome" }]
            : [],
        },
      },
    ],
  };

  return [
    {
      questionRef: "q_01j9k2m7a4p0",
      title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
      recorderNode: {
        node_key: "question:q_01j9k2m7a4p0",
        kind: "question",
        question_ref: "q_01j9k2m7a4p0",
        cycle_ref: null,
        stage: null,
        target_ref: null,
        summary: isCompletedCycle
          ? "两轮对照与协议复核均已完成：四频段鲁棒分位归一化在零额外延迟下将跨被试宏平均 F1 稳定提升至 0.7840（+0.0420），同时清晰剥离了电极脱落 >15% 的物理伪迹边界。"
          : "第 1 轮已排除单纯扩容假设；第 2 轮主对照已稳定交付（Macro F1 0.7840，+0.0420），正推进轻量在线校准并界定电极高伪迹边界。",
        summary_kind: isCompletedCycle ? "accepted_conclusion" : "tentative_finding",
        milestone: false,
        reassessment_pending: scenario === "awaiting_completion",
        status: "ready",
        source_hash: "src_q1_v4",
        summarized_source_hash: "src_q1_v4",
        updated_at: 1766641800,
        sources: [
          { ref: "out_c2_bundle", label: "Accepted Bundle report" },
          { ref: "q_01j9k2m7a4p0", label: "Accepted Question" },
        ],
      },
      // Strictly chronological: C1 -> C2
      cycles: [cycle1Node, cycle2Node],
    },
  ];
}

export function buildScenarioData(id: PreviewScenarioId): PreviewScenarioData {
  switch (id) {
    case "active":
      return {
        id,
        questRef: "qst_01j9k0",
        questTitle: SHARED_GOAL_HISTORY[0].goal,
        goalVersion: "v2",
        goalHistory: SHARED_GOAL_HISTORY,
        activeQuestionTitle: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
        activeCycleLabel: "第 2 轮",
        activeStage: "bundle",
        isLiveRunning: true,
        elapsedSeconds: 4120,
        liveHeadline: "Bundle 推进中 · T2 在线校准第 3/5 折实时写入",
        stages: [
          { stage: "idea", status: "completed", caption: "已接纳 3 条候选路线，推荐频段归一化优先" },
          { stage: "plan", status: "completed", caption: "签批 2 项核心义务与主对照工作包" },
          { stage: "bundle", status: "running", caption: "T2 校准推进中 · 1 项待授权" },
          { stage: "reasoning", status: "idle", caption: "等待执行汇总报告后进入" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [],
        humanRequests: [
          BASE_HUMAN_REQUEST_HIGH_RISK,
          BASE_HUMAN_REQUEST_TIME_EXT,
          HISTORICAL_HUMAN_REQUEST_RESOLVED,
        ],
        completionView: null,
        timelineQuestions: makeTimelineQuestions("active"),
        historicalQuests: SHARED_HISTORICAL_QUESTS,
        sessions: makeBaseSessions(true, false),
        defaultSessionRef: "sess_c2_bundle",
        companionMessages: COMPACT_COMPANION_MESSAGES,
        companionFiles: SHARED_COMPANION_FILES,
        programLogs: makeProgramLogs(true),
        logStatusText: "target_train_v2 / train.log 正在写入（2 个并行任务）",
      };

    case "barrier_escalation":
      return {
        id,
        questRef: "qst_01j9k0",
        questTitle: SHARED_GOAL_HISTORY[0].goal,
        goalVersion: "v2",
        goalHistory: SHARED_GOAL_HISTORY,
        activeQuestionTitle: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
        activeCycleLabel: "第 2 轮",
        activeStage: "bundle",
        isLiveRunning: false,
        elapsedSeconds: 4680,
        liveHeadline: "科学障碍边界已记录 · 等待外部路径或上层研究协调",
        stages: [
          { stage: "idea", status: "completed", caption: "已接纳 3 条候选路线" },
          { stage: "plan", status: "completed", caption: "签批 2 项义务与工作包" },
          { stage: "bundle", status: "active", caption: "T4 触及科学边界 · 含上层协调" },
          { stage: "reasoning", status: "idle", caption: "待协调后进入跨轮判断" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [],
        humanRequests: [
          BASE_HUMAN_REQUEST_EXTERNAL_MATERIAL,
          BASE_HUMAN_REQUEST_HIGH_RISK,
          HISTORICAL_HUMAN_REQUEST_RESOLVED,
        ],
        completionView: null,
        timelineQuestions: makeTimelineQuestions("barrier_escalation"),
        historicalQuests: SHARED_HISTORICAL_QUESTS,
        sessions: makeBaseSessions(false, true),
        defaultSessionRef: "sess_t4_barrier",
        companionMessages: [
          {
            message_ref: "msg_bar_1",
            role: "user",
            status: "completed",
            content: "T4 标成了「遇到科学障碍」，是不是代码跑崩了？顶部那个上层协调提示要不要紧？",
          },
          {
            message_ref: "msg_bar_2",
            role: "assistant",
            status: "completed",
            content: [
              "两者**都不是程序故障**，因此界面刻意保持非红色语义分色：",
              "",
              "1. **T4 科学障碍（紫灰石板）**：18 段异常记录中 14 段存在连续 >90s 电极脱落饱和，属于真实物理信噪比下界。Agent 如实交回边界，没有硬凑参数过拟合噪声。",
              "2. **T3 等待高风险授权（冷岩蓝）**：只是在等你决定是否放行一次只读外网拉包。",
              "3. **Bundle 上层协调（中性蓝灰）**：建议把「高伪迹前置质控」拆成独立子课题，不影响已交付的 `0.7840` 主线基线。",
            ].join("\n"),
          },
        ],
        companionFiles: SHARED_COMPANION_FILES,
        programLogs: makeProgramLogs(false),
        logStatusText: "2 份近期运行日志可查阅（当前无活动进程）",
      };

    case "authoritative_block":
      return {
        id,
        questRef: "qst_01j9k0",
        questTitle: SHARED_GOAL_HISTORY[0].goal,
        goalVersion: "v2",
        goalHistory: SHARED_GOAL_HISTORY,
        activeQuestionTitle: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
        activeCycleLabel: "第 2 轮",
        activeStage: "bundle",
        isLiveRunning: false,
        elapsedSeconds: 4890,
        liveHeadline: "阶段主干权威阻塞 · 已安全停机等待人工核对解除",
        stages: [
          { stage: "idea", status: "completed", caption: "3 条候选路线已接纳" },
          { stage: "plan", status: "completed", caption: "2 项义务 · 2 个工作包" },
          { stage: "bundle", status: "blocked", caption: "连续校验未通过 · 等待人工解除" },
          { stage: "reasoning", status: "idle", caption: "阻塞解除后进入" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [SPECIMEN_AUTHORITATIVE_BLOCK],
        humanRequests: [HISTORICAL_HUMAN_REQUEST_RESOLVED],
        completionView: null,
        timelineQuestions: makeTimelineQuestions("authoritative_block"),
        historicalQuests: SHARED_HISTORICAL_QUESTS,
        sessions: makeBaseSessions(false, false),
        defaultSessionRef: "sess_c2_bundle",
        companionMessages: [
          {
            message_ref: "msg_blk_1",
            role: "assistant",
            status: "completed",
            content:
              "当前 Bundle 阶段触发**权威阻塞（代次 #4）**，系统已安全停在原地等待你的排查与解除动作——停摆排障时间不会计入科研时间消耗。点击上方砖红阻塞卡中的解除按钮后，卡片会自动整卡锁定防止并发双击。",
          },
        ],
        companionFiles: SHARED_COMPANION_FILES,
        programLogs: makeProgramLogs(false),
        logStatusText: "已暂停写入 · 可查阅停机前 2 份程序运行日志",
      };

    case "awaiting_completion":
      return {
        id,
        questRef: "qst_01j9k0",
        questTitle: SHARED_GOAL_HISTORY[0].goal,
        goalVersion: "v2",
        goalHistory: SHARED_GOAL_HISTORY,
        activeQuestionTitle: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
        activeCycleLabel: "第 2 轮",
        activeStage: "reasoning",
        isLiveRunning: false,
        elapsedSeconds: 5640,
        liveHeadline: "候选交付物已就绪 · 等待你确认结题或退回重评",
        stages: [
          { stage: "idea", status: "completed", caption: "3 条候选路线已接纳" },
          { stage: "plan", status: "completed", caption: "2 项义务 · 2 个工作包" },
          { stage: "bundle", status: "completed", caption: "2 已交付 · 1 科学边界已记录" },
          { stage: "reasoning", status: "active", caption: "已提交结题候选 · 待你确认" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [],
        humanRequests: [HISTORICAL_HUMAN_REQUEST_RESOLVED],
        completionView: makeCompletionFixture("awaiting_pending_guidance"),
        timelineQuestions: makeTimelineQuestions("awaiting_completion"),
        historicalQuests: SHARED_HISTORICAL_QUESTS,
        sessions: makeBaseSessions(false, false),
        defaultSessionRef: "sess_c2_reasoning",
        companionMessages: COMPACT_COMPANION_MESSAGES,
        companionFiles: SHARED_COMPANION_FILES,
        programLogs: makeProgramLogs(false),
        logStatusText: "2 份本轮完整程序日志已归档",
      };

    case "ended":
      return {
        id,
        questRef: "qst_01j9k0",
        questTitle: SHARED_GOAL_HISTORY[0].goal,
        goalVersion: "v2",
        goalHistory: SHARED_GOAL_HISTORY,
        activeQuestionTitle: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
        activeCycleLabel: "第 2 轮 · 已归档",
        activeStage: "reasoning",
        isLiveRunning: false,
        elapsedSeconds: 5640,
        liveHeadline: "项目已确认结题并归档 · 可随时下载交付原件",
        stages: [
          { stage: "idea", status: "completed", caption: "3 条候选路线已接纳" },
          { stage: "plan", status: "completed", caption: "2 项义务 · 2 个工作包" },
          { stage: "bundle", status: "completed", caption: "全部核心证据已接纳" },
          { stage: "reasoning", status: "completed", caption: "已确认结题并归档" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [],
        humanRequests: [HISTORICAL_HUMAN_REQUEST_RESOLVED],
        completionView: makeCompletionFixture("ended"),
        timelineQuestions: makeTimelineQuestions("ended"),
        historicalQuests: SHARED_HISTORICAL_QUESTS,
        sessions: makeBaseSessions(false, false),
        defaultSessionRef: "sess_c2_reasoning",
        companionMessages: [
          ...COMPACT_COMPANION_MESSAGES,
          {
            message_ref: "msg_end_3",
            role: "assistant",
            status: "completed",
            content:
              "本项目已完成最终结题归档。你可以直接从顶部森绿归档条下载综合报告、参考实现脚本与 12 篇临床协议核查矩阵，或在下方继续就归档证据向我提问。",
          },
        ],
        companionFiles: SHARED_COMPANION_FILES,
        programLogs: makeProgramLogs(false),
        logStatusText: "2 份归档程序运行日志可查阅",
      };

    case "empty_onboarding":
      return {
        id,
        questRef: "",
        questTitle: "尚未设定研究项目",
        goalVersion: "",
        goalHistory: [],
        activeQuestionTitle: "",
        activeCycleLabel: "",
        activeStage: "idea",
        isLiveRunning: false,
        elapsedSeconds: 0,
        liveHeadline: "研究空间已就绪",
        stages: [
          { stage: "idea", status: "idle" },
          { stage: "plan", status: "idle" },
          { stage: "bundle", status: "idle" },
          { stage: "reasoning", status: "idle" },
        ],
        inlineBundleSummary: null,
        authoritativeBlocks: [],
        humanRequests: [],
        completionView: null,
        timelineQuestions: [],
        historicalQuests: SHARED_HISTORICAL_QUESTS.slice(1),
        sessions: [],
        defaultSessionRef: "",
        companionMessages: [
          {
            message_ref: "msg_empty_1",
            role: "assistant",
            status: "completed",
            content:
              "欢迎回到 Meta Research。你可以直接从左侧开始一个全新的研究目标，或恢复上次尚未提交的草稿；项目启动后，我会在这里全程协助你核对进展与下发研究指导。",
          },
        ],
        companionFiles: [],
        programLogs: [],
        logStatusText: "暂无程序运行日志",
      };
  }
}

/* ── Real-contract Quest Hall Catalog & Initialization Drafts ─────── */

export type QuestHallStatus =
  | "running"
  | "paused"
  | "barrier_escalation"
  | "awaiting_quest_completion"
  | "authoritative_block"
  | "ended";

export type PreviewQuestCatalogItem = {
  questRef: string;
  scenarioId: PreviewScenarioId;
  title: string;
  goalSummary: string;
  goalVersion: string;
  status: QuestHallStatus;
  stage: StageKey;
  cycleLabel: string;
  questionCount: number;
  pendingHumanRequests: number;
  pendingRequestHint?: string;
  updatedAtLabel: string;
  cumulativeElapsedLabel: string;
  softBudgetLabel: string;
  currentNote: string;
};

export type PreviewInitializationDraftItem = {
  initializationId: string;
  draftRevision: number;
  statusLabel: string;
  routeLabel: string;
  title: string;
  goalExcerpt: string;
  mountedSummary: string;
  updatedAtLabel: string;
};

export const PREVIEW_QUEST_CATALOG: readonly PreviewQuestCatalogItem[] = [
  {
    questRef: "qst_01j9k0",
    scenarioId: "active",
    title: "跨被试 EEG 睡眠分期域偏移机制与低样本校准",
    goalSummary:
      "识别跨被试 EEG 睡眠分期泛化下降的主导机制，并交付无需重训即可稳定提升 N1 与宏平均 F1 的可复现预处理基线。",
    goalVersion: "v2",
    status: "running",
    stage: "bundle",
    cycleLabel: "第 2 轮",
    questionCount: 3,
    pendingHumanRequests: 2,
    pendingRequestHint: "待审批单次只读依赖下载 · 待拍板是否加时 3 小时",
    updatedAtLabel: "刚刚更新",
    cumulativeElapsedLabel: "3 小时 42 分",
    softBudgetLabel: "建议 4 小时",
    currentNote:
      "四频段鲁棒分位归一化在 5 折上稳定提升 +0.0420（Macro F1 0.7840）；正在推进第 3 折动态滑窗校准。",
  },
  {
    questRef: "qst_01j9m4",
    scenarioId: "awaiting_completion",
    title: "跨被试睡眠分期可复现基线 · 结题交付确认",
    goalSummary:
      "完成 5 折精确指标验证、12 篇跨中心临床协议定性核查与电极脱落高伪迹边界界定，形成可复现交付包。",
    goalVersion: "v2",
    status: "awaiting_quest_completion",
    stage: "reasoning",
    cycleLabel: "第 2 轮",
    questionCount: 2,
    pendingHumanRequests: 0,
    pendingRequestHint: "已提交结题候选（含待评估新指导 1 项），等待你确认结题或退回重评",
    updatedAtLabel: "18 分钟前",
    cumulativeElapsedLabel: "6 小时 15 分",
    softBudgetLabel: "建议 8 小时",
    currentNote:
      "研究判断已整理综合报告、参考实现与临床协议矩阵，等待你审阅交付物并决定是否正式归档。",
  },
  {
    questRef: "qst_01j9f8",
    scenarioId: "barrier_escalation",
    title: "高伪迹脑电与跨中心临床协议边界界定（含科学障碍与协调）",
    goalSummary:
      "分离算法泛化瓶颈与硬件级电极脱落信号缺失，通过纯定性协议核查与范围权衡协调收敛结论边界。",
    goalVersion: "v2",
    status: "barrier_escalation",
    stage: "bundle",
    cycleLabel: "第 2 轮",
    questionCount: 2,
    pendingHumanRequests: 1,
    pendingRequestHint: "需提供第二医院只读数据路径以核验质控门槛",
    updatedAtLabel: "52 分钟前",
    cumulativeElapsedLabel: "5 小时 08 分",
    softBudgetLabel: "建议 8 小时",
    currentNote:
      "12 篇临床协议定性复核已通过；高伪迹子集确认属于科学障碍（非故障），Bundle 正上呈范围权衡协调。",
  },
  {
    questRef: "qst_01j9c2",
    scenarioId: "authoritative_block",
    title: "受控工作区并发复核与计算资源异常恢复验证",
    goalSummary:
      "在受控 GPU 与隔离工作区下复现长程训练中断恢复流程，核查共享资源权威阻塞后的安全续跑路径。",
    goalVersion: "v1",
    status: "authoritative_block",
    stage: "bundle",
    cycleLabel: "第 2 轮",
    questionCount: 1,
    pendingHumanRequests: 0,
    pendingRequestHint: "检测到工作项重试配额耗尽，等待人工核查后单项解锁",
    updatedAtLabel: "2 小时前",
    cumulativeElapsedLabel: "2 小时 50 分",
    softBudgetLabel: "建议 4 小时",
    currentNote:
      "工作项因外部依赖握手超时触发系统权威阻塞（与科研障碍隔离），已安全停驻等待人工确认恢复。",
  },
  {
    questRef: "qst_01j8h3",
    scenarioId: "ended",
    title: "临床呼吸音湿啰音弱监督分段检测复现与交付",
    goalSummary:
      "复现 ICBHI 公开基准上的弱监督湿啰音分段检测流程，形成可复现参考脚本与完整跨折评估归档。",
    goalVersion: "v2",
    status: "ended",
    stage: "reasoning",
    cycleLabel: "第 3 轮 · 已归档",
    questionCount: 4,
    pendingHumanRequests: 0,
    updatedAtLabel: "2026-12-18",
    cumulativeElapsedLabel: "11 小时 20 分",
    softBudgetLabel: "建议 12 小时",
    currentNote:
      "已确认结题并归档 3 份可下载交付原件；ICBHI 基准灵敏度稳定至 0.7680，零未决事项。",
  },
];

export const PREVIEW_INITIALIZATION_DRAFTS: readonly PreviewInitializationDraftItem[] = [
  {
    initializationId: "init_01j9kd77",
    draftRevision: 3,
    statusLabel: "草稿编辑中 · 修订 #3",
    routeLabel: "文献深检（DeepFetch）",
    title: "多中心夜间多导睡眠图（PSG）呼吸事件跨设备迁移鲁棒性研究",
    goalExcerpt:
      "评估跨采样率（100Hz / 125Hz / 256Hz）临床 PSG 设备在低通气事件检出上的分布偏移，交付无监督频域校准基线。",
    mountedSummary: "已挂载本地只读目录 /data/sleep-edf-extended · 已配置初版文献排除范围",
    updatedAtLabel: "2026-12-25 09:42",
  },
];

/* ── Real-contract P2 Question Tree Fixtures ──────────────────────── */

export type PreviewQuestionEvidenceItem = {
  evidenceRef: string;
  displayName: string;
  mediaType: string;
  sizeLabel: string;
  custodyMode: "managed" | "linked_local";
  integrity: "verified" | "pending";
  availability: "available" | "missing";
  summary: string;
  roleReceiptRef: string;
  assetReceiptRef: string;
};

export type PreviewQuestionEvidenceBundle =
  | {
      status: "ready";
      cycleRef: string;
      requestRef: string;
      contextPackRef: string;
      evidenceReferenceRevision: number;
      questionReceiptRef: string;
      items: PreviewQuestionEvidenceItem[];
    }
  | {
      status: "absent";
      reasonCode: string;
      questEvidenceRoleCount: number;
    };

export type PreviewQuestionHistoryEntry = {
  action: "accepted" | "prune" | "restore";
  lifecycleRevision: number;
  status: "active" | "pruned";
  recordRef: string;
  receiptRef: string;
  recordedAt: string;
  affectedQuestionRefs: string[];
  note: string;
};

export type PreviewQuestionTreeNode = {
  questionRef: string;
  questRef: string;
  parentQuestionRef: string | null;
  title: string;
  objective: string;
  completionCriteria: string;
  background: string;
  scopeAndConstraints: string;
  lifecycleStatus: "active" | "pruned";
  lifecycleRevision: number;
  contentRef: string;
  questionReceiptRef: string;
  schemaRef: string;
  cycleBinding:
    | {
        status: "bound";
        cycleRef: string;
        cycleLabel: string;
        stage: StageKey;
        epoch: number;
        runtimeStatus: "running" | "waiting" | "completed" | "paused" | "blocked";
        isForeground: boolean;
      }
    | {
        status: "not_bound";
      };
  furthestAcceptedResult: null | {
    stage: StageKey;
    kindLabel: string;
    dispositionLabel: string;
    summary: string;
    resultRef: string;
  };
  relatedHumanRequestRefs: string[];
  evidence: PreviewQuestionEvidenceBundle;
  history: PreviewQuestionHistoryEntry[];
};

export type PreviewAutonomousCreationNotice = {
  contextRef: string;
  parentQuestionRef: string;
  proposedTitle: string;
  acquisitionMode: "deepfetch" | "direct";
  statusLabel: string;
  progressText: string;
  rationale: string;
};

export type PreviewQuestionTreeData = {
  questRef: string;
  graphRevision: number;
  nodes: PreviewQuestionTreeNode[];
  autonomousCreation: PreviewAutonomousCreationNotice | null;
};

export function buildQuestionTreeForScenario(
  scenarioId: PreviewScenarioId,
): PreviewQuestionTreeData {
  if (scenarioId === "empty_onboarding") {
    return {
      questRef: "",
      graphRevision: 0,
      nodes: [],
      autonomousCreation: null,
    };
  }

  const isEnded = scenarioId === "ended";
  const isBlocked = scenarioId === "authoritative_block";
  const isAwaiting = scenarioId === "awaiting_completion";
  const isBarrier = scenarioId === "barrier_escalation";

  const questRef =
    scenarioId === "ended"
      ? "qst_01j8h3"
      : scenarioId === "awaiting_completion"
        ? "qst_01j9m4"
        : scenarioId === "barrier_escalation"
          ? "qst_01j9f8"
          : scenarioId === "authoritative_block"
            ? "qst_01j9c2"
            : "qst_01j9k0";

  const foregroundStage: StageKey = isEnded || isAwaiting ? "reasoning" : "bundle";
  const foregroundStatus = isEnded
    ? "completed"
    : isBlocked
      ? "blocked"
      : isAwaiting
        ? "waiting"
        : "running";

  const nodes: PreviewQuestionTreeNode[] = [
    {
      questionRef: "q_01j9k1",
      questRef,
      parentQuestionRef: null,
      title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
      objective:
        "识别跨医院/跨被试 EEG 睡眠分期宏平均 F1 下跌的主导机制，并交付无需重训、零额外延迟的可复现预处理基线。",
      completionCriteria:
        "在 5 折跨被试留一折上 Macro F1 提升 ≥ 0.0300，给出关键消融、12 篇临床协议定性复核与高伪迹边界界定。",
      background:
        "公开睡眠分期模型跨医院队列宏平均 F1 下跌超 8 个百分点；第 1 轮已排除单纯扩容假设，第 2 轮聚焦频带分布偏移与硬件伪迹分离。",
      scopeAndConstraints:
        "仅使用匿名化 Sleep-EDF 与获授权只读本地临床队列；严禁上传受试者原始波形至外部服务。",
      lifecycleStatus: "active",
      lifecycleRevision: 1,
      contentRef: "qc_01j9k1_v1",
      questionReceiptRef: "rcpt_rg_q01j9k1",
      schemaRef: "meta-research/question/v1",
      cycleBinding: {
        status: "bound",
        cycleRef: "cyc_01j9k9",
        cycleLabel: isEnded ? "第 3 轮 · 已归档" : "第 2 轮",
        stage: foregroundStage,
        epoch: 2,
        runtimeStatus: foregroundStatus,
        isForeground: true,
      },
      furthestAcceptedResult: {
        stage: isEnded || isAwaiting ? "reasoning" : "plan",
        kindLabel: isEnded
          ? "研究判断 · 已确认结题"
          : isAwaiting
            ? "研究判断 · 待人类确认结题"
            : "研究计划 · 已签批本轮工作包",
        dispositionLabel: isEnded
          ? "已归档交付"
          : isAwaiting
            ? "建议结题确认"
            : "需要开展工作（2 项核心义务）",
        summary: isEnded
          ? "已通过最终交付核验并归档综合报告、参考实现脚本与协议对照表。"
          : "第 1 轮研究判断已排除单纯扩容假设；第 2 轮已签批四频段鲁棒分位归一化与在线滑窗校准工作包。",
        resultRef: isEnded ? "out_01j9ke88" : "pln_01j9k9b2",
      },
      relatedHumanRequestRefs:
        scenarioId === "active"
          ? ["hr_01j9ka13auth4", "hr_01j9ka14time5"]
          : isBarrier
            ? ["hr_01j9ka11api2"]
            : [],
      evidence: {
        status: "ready",
        cycleRef: "cyc_01j9k9",
        requestRef: "req_ae_c2_01",
        contextPackRef: "cp_01j9k9a0",
        evidenceReferenceRevision: 4,
        questionReceiptRef: "rcpt_rg_q01j9k1",
        items: [
          {
            evidenceRef: "ver_01j9k4_f5",
            displayName: "5 折跨被试对照精确指标汇总（fold5_ablation_summary.md）",
            mediaType: "text/markdown",
            sizeLabel: "8.4 KB",
            custodyMode: "managed",
            integrity: "verified",
            availability: "available",
            summary: "记录 Z-score 基线 0.7420 与四频段鲁棒分位归一化 0.7840（+0.0420）及跨种子 std 0.0010。",
            roleReceiptRef: "rcpt_role_01",
            assetReceiptRef: "rcpt_rm_01",
          },
          {
            evidenceRef: "ver_01j9k3_proto",
            displayName: "12 篇跨中心临床滤波协议对照表（cross_center_protocols.csv）",
            mediaType: "text/csv",
            sizeLabel: "14.2 KB",
            custodyMode: "managed",
            integrity: "verified",
            availability: "available",
            summary: "逐篇核对 0.5Hz 高通基线漂移、50/60Hz 陷波阶数与人工伪迹标注口径。",
            roleReceiptRef: "rcpt_role_02",
            assetReceiptRef: "rcpt_rm_02",
          },
          {
            evidenceRef: "ver_01j9k0_edf",
            displayName: "Sleep-EDF Extended 匿名受试者波形目录（/data/sleep-edf-extended）",
            mediaType: "inode/directory",
            sizeLabel: "39 受试者 · 只读外链",
            custodyMode: "linked_local",
            integrity: "verified",
            availability: "available",
            summary: "宿主机本地只读外链数据集，采样率 100Hz，零副本拷贝。",
            roleReceiptRef: "rcpt_role_03",
            assetReceiptRef: "rcpt_rm_03",
          },
        ],
      },
      history: [
        {
          action: "accepted",
          lifecycleRevision: 1,
          status: "active",
          recordRef: "q_01j9k1",
          receiptRef: "rcpt_rg_q01j9k1",
          recordedAt: "2026-12-24 16:45",
          affectedQuestionRefs: ["q_01j9k1"],
          note: "项目立项并正式接纳为 Quest 根研究问题。",
        },
      ],
    },
    {
      questionRef: "q_01j9k4",
      questRef,
      parentQuestionRef: "q_01j9k1",
      title: "Q1.1 · 四频段鲁棒分位归一化与 δ 频带消融验证",
      objective:
        "定量拆解 δ/θ/α/β 四频段分位缩放对 N1 浅睡与宏平均 F1 的独立收益，并核验推理零额外延迟与随机种子稳定性。",
      completionCriteria:
        "完成全部 5 折完整消融矩阵与多随机种子方差读数，所有指标原样保留四位小数。",
      background:
        "第 1 轮排查发现不同受试者 δ 频段幅值跨度达 3.4 倍，致使全局 Z-score 压扁浅睡特征。",
      scopeAndConstraints:
        "不改动上游主干网络权重，仅验证前置频带归一化与在线滑窗统计校准。",
      lifecycleStatus: "active",
      lifecycleRevision: 1,
      contentRef: "qc_01j9k4_v1",
      questionReceiptRef: "rcpt_rg_q01j9k4",
      schemaRef: "meta-research/question/v1",
      cycleBinding: { status: "not_bound" },
      furthestAcceptedResult: {
        stage: "bundle",
        kindLabel: "执行与证据 · 主对照交卷已接纳",
        dispositionLabel: "已交付核心指标",
        summary: "四频段归一化稳定达 Macro F1 0.7840（N1 0.4890），去 δ 频带消融回落至 0.7610，证实 δ 频带校准为核心贡献。",
        resultRef: "cmt_01j9k9f5",
      },
      relatedHumanRequestRefs: [],
      evidence: {
        status: "ready",
        cycleRef: "cyc_01j9k9",
        requestRef: "req_ae_q11_01",
        contextPackRef: "cp_01j9k9b4",
        evidenceReferenceRevision: 3,
        questionReceiptRef: "rcpt_rg_q01j9k4",
        items: [
          {
            evidenceRef: "ver_01j9k4_ablation",
            displayName: "四频段消融与随机种子稳定性日志（eval_ablation_5fold.json）",
            mediaType: "application/json",
            sizeLabel: "22.6 KB",
            custodyMode: "managed",
            integrity: "verified",
            availability: "available",
            summary: "包含 5 折逐折 Macro F1、N1 F1、Cohen κ 0.7500 及 seed=42/1024/2048 标准差 0.0010。",
            roleReceiptRef: "rcpt_role_11",
            assetReceiptRef: "rcpt_rm_11",
          },
        ],
      },
      history: [
        {
          action: "accepted",
          lifecycleRevision: 1,
          status: "active",
          recordRef: "q_01j9k4",
          receiptRef: "rcpt_rg_q01j9k4",
          recordedAt: "2026-12-25 08:20",
          affectedQuestionRefs: ["q_01j9k4"],
          note: "基于第 1 轮研究判断分叉建立正式子课题，聚焦频段归一化消融。",
        },
      ],
    },
    {
      questionRef: "q_01j9k6",
      questRef,
      parentQuestionRef: "q_01j9k1",
      title: "Q1.2 · 电极脱落高伪迹边界界定与前置质控门限",
      objective:
        "分离算法泛化不足与硬件电极脱落导致的信号缺失，建立可解释的劣质片段自动识别与过滤边界。",
      completionCriteria:
        "完成高伪迹子集人工波形抽检与跨设备采样率（100Hz vs 125Hz）误杀率评估。",
      background:
        "第 2 轮抽检发现 18 条异常低分夜间记录中 14 条存在连续 >90s 电极脱落饱和，属于科学边界而非程序故障。",
      scopeAndConstraints:
        "如外部医院数据暂缺，须如实注明阈值仅在 100Hz 单设备队列验证，不得臆造跨设备结论。",
      lifecycleStatus: "active",
      lifecycleRevision: 1,
      contentRef: "qc_01j9k6_v1",
      questionReceiptRef: "rcpt_rg_q01j9k6",
      schemaRef: "meta-research/question/v1",
      cycleBinding: { status: "not_bound" },
      furthestAcceptedResult: {
        stage: "bundle",
        kindLabel: "执行与证据 · 科学边界已核实",
        dispositionLabel: "遇到科学障碍（非故障）",
        summary: "已证实电极脱落 >15% 记录跌破可辨识下界；正等待第二医院只读目录以验证跨设备泛化。",
        resultRef: "cmt_01j9k9g2",
      },
      relatedHumanRequestRefs: isBarrier ? ["hr_01j9ka11api2"] : [],
      evidence: {
        status: "ready",
        cycleRef: "cyc_01j9k9",
        requestRef: "req_ae_q12_01",
        contextPackRef: "cp_01j9k9c1",
        evidenceReferenceRevision: 2,
        questionReceiptRef: "rcpt_rg_q01j9k6",
        items: [
          {
            evidenceRef: "ver_01j9k6_audit",
            displayName: "高伪迹异常波形人工抽检定性记录（n=18 片段）",
            mediaType: "text/markdown",
            sizeLabel: "11.8 KB",
            custodyMode: "managed",
            integrity: "verified",
            availability: "available",
            summary: "纯定性抽检核查（无伪造数值指标）：确认 14/18 段出现连续 >90s 电极脱落削顶。",
            roleReceiptRef: "rcpt_role_12",
            assetReceiptRef: "rcpt_rm_12",
          },
        ],
      },
      history: [
        {
          action: "accepted",
          lifecycleRevision: 1,
          status: "active",
          recordRef: "q_01j9k6",
          receiptRef: "rcpt_rg_q01j9k6",
          recordedAt: "2026-12-25 10:35",
          affectedQuestionRefs: ["q_01j9k6"],
          note: "在根问题下独立拆出高伪迹边界攻关支线。",
        },
      ],
    },
    {
      questionRef: "q_01j9k9",
      questRef,
      parentQuestionRef: "q_01j9k6",
      title: "Q1.2.1 · 100Hz / 125Hz 采样率 0.5Hz 高通基线漂移对齐",
      objective:
        "复核不同医院采集仪器的 0.5Hz 高通滤波阶数差异对 N1 浅睡相位与质控阈值的敏感性。",
      completionCriteria:
        "输出统一只读重采样与高通对齐参考脚本，并在两种采样率上给出相位偏移定性说明。",
      background:
        "12 篇临床协议核查中 9 篇未统一高通阶数，需排除滤波相位差对质控门限的干扰。",
      scopeAndConstraints:
        "作为 Q1.2 下属延伸分支，待外部只读样本到位或进入下轮计划后展开。",
      lifecycleStatus: "active",
      lifecycleRevision: 1,
      contentRef: "qc_01j9k9_v1",
      questionReceiptRef: "rcpt_rg_q01j9k9",
      schemaRef: "meta-research/question/v1",
      cycleBinding: { status: "not_bound" },
      furthestAcceptedResult: null,
      relatedHumanRequestRefs: [],
      evidence: {
        status: "absent",
        reasonCode: "question_context_pack_not_bound",
        questEvidenceRoleCount: 5,
      },
      history: [
        {
          action: "accepted",
          lifecycleRevision: 1,
          status: "active",
          recordRef: "q_01j9k9",
          receiptRef: "rcpt_rg_q01j9k9",
          recordedAt: "2026-12-25 11:50",
          affectedQuestionRefs: ["q_01j9k9"],
          note: "手动新建于 Q1.2 下方，作为跨采样率协议对齐预备子题。",
        },
      ],
    },
    {
      questionRef: "q_01j9k2",
      questRef,
      parentQuestionRef: "q_01j9k1",
      title: "Q1.3 · 深度残差卷积扩容（12 层 → 32 层）全量重训探索",
      objective:
        "检验加深网络容量并全量重训能否直接缓解跨医院受试者分布偏移。",
      completionCriteria:
        "在相同 5 折划分下对比 12 层与 32 层网络 Macro F1 增益及推理延迟开销。",
      background: "项目初期提出的备选假设之一，已在第 1 轮完成对照评估。",
      scopeAndConstraints: "历史验证结果完整留档，移出活跃树仅停止后续继续投入算力。",
      lifecycleStatus: "pruned",
      lifecycleRevision: 2,
      contentRef: "qc_01j9k2_v1",
      questionReceiptRef: "rcpt_rg_q01j9k2",
      schemaRef: "meta-research/question/v1",
      cycleBinding: { status: "not_bound" },
      furthestAcceptedResult: {
        stage: "reasoning",
        kindLabel: "研究判断 · 已有反证（收益不足）",
        dispositionLabel: "已有反证 · 收益不足",
        summary: "12 层扩容至 32 层仅提升 +0.0020，推理延迟增加 2.8 倍；第 1 轮已排除单纯扩容假设，历史证据完整保留。",
        resultRef: "out_01j9k2_r1",
      },
      relatedHumanRequestRefs: [],
      evidence: {
        status: "ready",
        cycleRef: "cyc_01j9k1",
        requestRef: "req_ae_c1_02",
        contextPackRef: "cp_01j9k1d0",
        evidenceReferenceRevision: 1,
        questionReceiptRef: "rcpt_rg_q01j9k2",
        items: [
          {
            evidenceRef: "ver_01j9k2_depth",
            displayName: "第 1 轮 12 层 vs 32 层扩容消融对照表（depth_ablation_c1.md）",
            mediaType: "text/markdown",
            sizeLabel: "6.1 KB",
            custodyMode: "managed",
            integrity: "verified",
            availability: "available",
            summary: "证实 32 层扩容 Macro F1 仅 +0.0020，排除模型容量瓶颈假设。",
            roleReceiptRef: "rcpt_role_09",
            assetReceiptRef: "rcpt_rm_09",
          },
        ],
      },
      history: [
        {
          action: "accepted",
          lifecycleRevision: 1,
          status: "active",
          recordRef: "q_01j9k2",
          receiptRef: "rcpt_rg_q01j9k2",
          recordedAt: "2026-12-24 17:10",
          affectedQuestionRefs: ["q_01j9k2"],
          note: "作为第 1 轮两条对照路线之一正式接纳。",
        },
        {
          action: "prune",
          lifecycleRevision: 2,
          status: "pruned",
          recordRef: "prn_01j9k5a8",
          receiptRef: "rcpt_rg_prn_01",
          recordedAt: "2026-12-25 10:12",
          affectedQuestionRefs: ["q_01j9k2"],
          note: "人类确认剪枝：第 1 轮已证实单纯扩容收益微弱，停止后续投入但完整保留历史证据。",
        },
      ],
    },
  ];

  return {
    questRef,
    graphRevision: 5,
    nodes,
    autonomousCreation:
      scenarioId === "active" || isBarrier
        ? {
            contextRef: "ac_01j9kb02",
            parentQuestionRef: "q_01j9k1",
            proposedTitle: "跨医院单导联缺失场景下的频域鲁棒插值基线",
            acquisitionMode: "deepfetch",
            statusLabel: "自主建题筹备中（尚未入树）",
            progressText: "DeepFetch 文献深检推进中 · 已读取 6 / 10 篇开放获取论文",
            rationale:
              "在接纳为正式 Question 前不会写入问题树拓扑，确保问题树只呈现已确认的正式研究结构。",
          }
        : null,
  };
}
