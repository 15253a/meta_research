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
  DirectoryEntryRow,
  ReasoningFullDetail,
  TargetOutcomeCardProps,
} from "@/design-system/mr";

export const SPECIMEN_RECORDER_NODES: Record<
  TimelineSummaryNode["kind"],
  { title: string; node: TimelineSummaryNode }
> = {
  question: {
    title: "Q1 · 跨被试 EEG 睡眠分期域偏移机制与低样本校准策略",
    node: {
      node_key: "question:q_01j9k2m7a4p0",
      kind: "question",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: null,
      stage: null,
      target_ref: null,
      summary:
        "已完成两轮对照核验：在保持跨医院采集设备一致的前提下，通道频段归一化结合轻量域自适应将 N1 阶段宏平均 F1 稳定提升至 0.7840，同时排除了单纯增大模型深度带来的有效收益。",
      summary_kind: "tentative_finding",
      milestone: true,
      reassessment_pending: false,
      status: "ready",
      source_hash: "src_q1_v3",
      summarized_source_hash: "src_q1_v3",
      updated_at: 1766593200,
      sources: [
        { ref: "out_r2_reasoning", label: "reasoning outcome" },
        { ref: "q_01j9k2m7a4p0", label: "Accepted Question" },
      ],
    },
  },
  cycle: {
    title: "第 2 轮研究 · 通道归一化与无监督域校准对照",
    node: {
      node_key: "cycle:cyc_01j9k8x2b9q1",
      kind: "cycle",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: "cyc_01j9k8x2b9q1",
      stage: null,
      target_ref: null,
      summary:
        "本轮聚焦验证频段归一化与无监督测试时校准的独立贡献：5 项核心工作项中 3 项已交付、1 项确认在低信噪比记录上触发科学边界、1 项因受控外网依赖等待授权；综合证据已支持将频段归一化确立为下一轮新基线。",
      summary_kind: "accepted_conclusion",
      milestone: true,
      reassessment_pending: false,
      status: "ready",
      source_hash: "src_c2_v5",
      summarized_source_hash: "src_c2_v5",
      updated_at: 1766594400,
      sources: [
        { ref: "cyc_01j9k8x2b9q1", label: "Cycle identity and focus" },
        { ref: "out_c2_reasoning", label: "reasoning outcome" },
        { ref: "out_c2_bundle", label: "Accepted Bundle report" },
      ],
    },
  },
  stage: {
    title: "执行与证据 · 第 2 轮阶段叙事",
    node: {
      node_key: "stage:cyc_01j9k8x2b9q1:bundle",
      kind: "stage",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: "cyc_01j9k8x2b9q1",
      stage: "bundle",
      target_ref: null,
      summary:
        "已按批复工作包完成基线复现、频段归一化与多通道文献综述核查；低信噪比子集触发科学障碍后未强行补凑参数，而是将样本分布偏差如实上交研究判断决定后续拆题策略。",
      summary_kind: "process",
      milestone: false,
      reassessment_pending: false,
      status: "updating",
      source_hash: "src_st_v4",
      summarized_source_hash: "src_st_v3",
      updated_at: 1766594100,
      sources: [
        { ref: "obs_bundle", label: "bundle stage observation" },
        { ref: "out_c2_bundle", label: "Accepted Bundle report" },
      ],
    },
  },
  target: {
    title: "T2 · 通道频段鲁棒归一化主方案",
    node: {
      node_key: "target:cyc_01j9k8x2b9q1:tgt_01j9k9d3m2r8",
      kind: "target",
      question_ref: "q_01j9k2m7a4p0",
      cycle_ref: "cyc_01j9k8x2b9q1",
      stage: "bundle",
      target_ref: "tgt_01j9k9d3m2r8",
      summary:
        "在 Sleep-EDF 跨被试留一折上，四频段鲁棒分位归一化将宏平均 F1 从 0.7420 提升至 0.7840，同时保持零额外推理延迟。",
      summary_kind: "insufficient_evidence",
      milestone: false,
      reassessment_pending: false,
      status: "ready",
      source_hash: "src_t2_v2",
      summarized_source_hash: "src_t2_v2",
      updated_at: 1766593900,
      sources: [
        { ref: "cmt_01j9k9f5", label: "Accepted Target result and research notes" },
      ],
    },
  },
};

export const SPECIMEN_IDEA_NORMAL: OverviewIdeaSkeleton = {
  candidates: [
    {
      key: "idea_band_norm",
      title: "四频段鲁棒分位归一化（无额外训练参数）",
      summary: "针对跨采集端幅值漂移，在推理前按个体静息基线对 δ/θ/α/β 频带做分位对齐。",
      unknowns: "极端低信噪比受试者的静息段估计可能偏斜。",
    },
    {
      key: "idea_tta_entropy",
      title: "轻量测试时熵最小化校准（单批在线更新）",
      summary: "仅更新归一化层仿射参数，适配跨医院电极阻抗差异。",
      unknowns: "在睡眠阶段类别极度不均衡的短片段上可能发生特征坍塌。",
    },
    {
      key: "idea_lit_audit",
      title: "近 5 年公开跨中心协议与伪迹剔除基准综述",
      summary: "梳理主流临床队列的预处理分歧，确认是否存在不可约硬件失配。",
      unknowns: "部分临床队列未公开原始滤波阶数，需比对补充附录。",
    },
  ],
  recommendation:
    "优先并行验证 idea_band_norm 与 idea_lit_audit；若归一化后仍残余显著设备间差异，再启用 idea_tta_entropy 做受控对照。",
};

export const SPECIMEN_IDEA_NO_VIABLE: OverviewIdeaSkeleton = {
  candidates: [],
  no_viable: {
    summary:
      "在现有公开数据集仅含单通道 Fpz-Cz 且缺少肌电参考通道的前提下，无法直接验证多导联空间滤波假设；建议进入研究判断决定转向或补充新数据源。",
    considered: [
      {
        approach: "独立成分分析（ICA）去眼电伪迹",
        why_unviable: "单导联记录不满足空间源分离的通道数下界要求。",
      },
      {
        approach: "跨导联图注意力融合",
        why_unviable: "当前受管数据集缺失第二颅表参考导联，强行插值会引入伪相关。",
      },
    ],
  },
};

export const SPECIMEN_PLAN_NORMAL: OverviewPlanSkeleton = {
  rationale:
    "基于本轮 4 小时规划投入，优先完成低成本可复现的频段归一化主对照与预处理文献核查，将高风险外网依赖脚本隔离为独立工作包并等待单次授权。",
  obligations: [
    {
      key: "ob_1",
      statement: "确认四频段鲁棒归一化在跨被试留一折上是否显著优于原始 Z-score 基线",
      status: "open",
    },
    {
      key: "ob_2",
      statement: "核查既有文献中跨设备滤波阶数与采样率对齐规范，排除数据管线失配",
      status: "covered",
    },
  ],
  work_briefs: [
    {
      key: "wb_norm_main",
      title: "四频段鲁棒分位归一化实现与跨被试对照评估",
      goal: "在统一随机种子与相同划分下完成基线复现与归一化对照，输出精确指标与错误案例笔记。",
      obligation_keys: ["ob_1"],
      metric_keys: ["macro_f1", "n1_f1", "kappa"],
    },
    {
      key: "wb_protocol_audit",
      title: "跨中心预处理协议定性核查与引用对齐",
      goal: "逐篇核对 12 篇高引论文的带通滤波与伪迹剔除口径，形成可复用对比清单。",
      obligation_keys: ["ob_2"],
    },
  ],
  bundle_disposition: "work_required",
};

export const SPECIMEN_PLAN_NO_NEW_WORK: OverviewPlanSkeleton = {
  rationale:
    "第 1 轮已完整产出全部 4 组基准评估与定性复核记录，当前剩余分歧属于问题范围取舍而非证据缺口，无需重复派发工作项，直接进入研究判断。",
  obligations: [
    {
      key: "ob_1",
      statement: "确认原基线在全部 5 折上的指标分布与波动区间",
      status: "covered",
    },
  ],
  work_briefs: [],
  bundle_disposition: "no_new_work_required",
};

export const SPECIMEN_BUNDLE_SUMMARY: BundleSummaryView = {
  total: 6,
  counts: {
    committed: 2,
    running: 1,
    pending: 1,
    semantic_barrier: 1,
    technical_blocker: 1,
    cancelled: 0,
  },
  report_accepted: true,
  skipped: false,
  escalation: {
    kind: "scope_tradeoff",
    reason: "低信噪比临床子集的伪迹率超过预期阈值，继续在当前单一预处理框架内调参收益极低。",
    details:
      "T3 已在受控基线上证实频段归一化对常规受试者稳定有效，但在电极脱落超过 15% 的记录上仍需专门质控模块。请研究判断评估是否独立新建子课题。",
    suggested_changes: "保留当前主线结论为新基线，并为低信噪比质控单独立项。",
  },
  notes: "其余 2 项已完成交付与指标入账，1 项高风险外网基准脚本处于待授权状态未强行启动。",
};

export const SPECIMEN_REASONING_DETAIL: ReasoningFullDetail = {
  essence:
    "四频段鲁棒分位归一化在跨被试场景下带来稳定且可复现的宏平均 F1 提升（+0.0420），足以确立为下一轮研究的新基线；同时，电极高伪迹记录的失效属于数据质量边界而非模型容量问题。",
  big_picture:
    "整体研究已从“泛化下降归因不明”推进至“常规域偏移已可控 + 极端伪迹边界清晰剥离”的新阶段。",
  key_findings_count: 3,
  cruxes_count: 2,
  key_findings: [
    {
      statement: "四频段分位归一化将 N1 阶段 F1 从 0.4120 提升至 0.4890，且不引入额外推理开销。",
      evidence_refs: ["cmt_01j9k9f5", "ev_01j9k9a1"],
    },
    {
      statement: "文献定性核查证实 9/12 篇临床基准未对 0.5Hz 以下基线漂移做统一高通处理。",
      evidence_refs: ["cmt_01j9k9g8"],
    },
  ],
  cruxes: [
    {
      problem: "电极脱落 >15% 的夜间记录缺少自动化片段拒识机制",
      why_critical: "若混入主评估集，会掩盖常规受试者上的真实算法改进幅度。",
    },
  ],
  reframing:
    "不再试图用单一端到端网络同时吸收常规域偏移与严重硬件伪迹，拆分为「质控拒识」与「域校准」两条独立子课题推进。",
  question_impacts: [
    {
      question_ref: "q_01j9k2m7a4p0",
      statement: "主问题进入第 3 轮：以新基线开展轻量化测试时校准对照。",
    },
    {
      question_ref: "q_01j9m4p9z2w0",
      statement: "新立子课题：夜间低信噪比伪迹自动拒识与质量评分基准。",
    },
  ],
  transition_kind: "next_cycle",
  transition_label: "建议进入下一轮 · 并行新建子课题",
};

export const SPECIMEN_METRICS_ROWS: OverviewTargetMetricRow[] = [
  {
    run_key: "run_zscore_base",
    method_label: "原始 Z-score 基线（对照）",
    attempt_key: "eval_01",
    metrics: [
      { key: "macro_f1", value_text: "0.7420" },
      { key: "n1_f1", value_text: "0.4120" },
      { key: "kappa", value_text: "0.7100" },
    ],
    summary: "5 折跨被试留一验证均已完成，作为本轮对照基线。",
    verdict: "对照基线",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_band_robust",
    method_label: "四频段鲁棒分位归一化（主方案）",
    attempt_key: "eval_02",
    metrics: [
      { key: "macro_f1", value_text: "0.7840" },
      { key: "n1_f1", value_text: "0.4890" },
      { key: "kappa", value_text: "0.7500" },
      { key: "delta_f1", value_text: "+0.0420" },
    ],
    summary: "全部 5 折稳定优于对照基线，尾零读数完整保留。",
    verdict: "显著优于基线",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_qualitative_review",
    method_label: "12 篇跨中心协议定性核查",
    attempt_key: "eval_03",
    metrics: [],
    summary: "逐篇核对采样率、陷波滤波与伪迹标注规则，引用与原文 100% 对齐。",
    verdict: "定性复核通过",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_ablation_no_delta",
    method_label: "消融：移除 δ 频带独立缩放",
    attempt_key: "eval_04",
    metrics: [
      { key: "macro_f1", value_text: "0.7610" },
      { key: "delta_f1", value_text: "-0.0230" },
    ],
    summary: "移除慢波频带对齐后 N3/N2 混淆率回升。",
    verdict: "证实 δ 频带必要",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_ablation_clip_3sigma",
    method_label: "消融：改用 3σ 硬截断替代分位缩放",
    attempt_key: "eval_05",
    metrics: [
      { key: "macro_f1", value_text: "0.7700" },
      { key: "delta_f1", value_text: "-0.0140" },
    ],
    summary: "硬截断在睡眠纺锤波幅值较高的受试者上引入轻微失真。",
    verdict: "略弱于主方案",
    evaluation_status: "measurement_accepted",
  },
  {
    run_key: "run_seed_stability",
    method_label: "多随机种子复现核验（seed=1024）",
    attempt_key: "eval_06",
    metrics: [
      { key: "macro_f1", value_text: "0.7835" },
      { key: "std_f1", value_text: "0.0010" },
    ],
    summary: "跨随机种子标准差保持在千分之一量级。",
    verdict: "复现稳定",
    evaluation_status: "measurement_accepted",
  },
];

export const SPECIMEN_TARGETS: TargetOutcomeCardProps[] = [
  {
    targetRef: "tgt_01j9k9d3m2r8",
    label: "T1 · 四频段鲁棒分位归一化主对照",
    canonicalStatus: "committed",
    statusLabel: "结果已接纳",
    summary: "完成全部 5 折跨被试验证与 2 组关键消融，宏平均 F1 稳定提升至 0.7840。",
    metricsRows: SPECIMEN_METRICS_ROWS.slice(0, 3),
    metricsRowsTotal: 3,
    researchNoteExcerpt: "四频段分位对齐有效吸收了跨设备增益漂移，尤其改善 N1 过渡段识别。",
    researchNoteHref: "#specimen-note-t1",
    resultAssetHref: "#specimen-result-t1",
    runRef: "tr_01j9k9d301",
  },
  {
    targetRef: "tgt_01j9k9e7p4q2",
    label: "T2 · 测试时轻量化归一化层在线校准",
    canonicalStatus: "running",
    statusLabel: "执行中",
    summary: "正在第 3/5 折评估不同滑窗长度（30s / 90s / 180s）对校准稳定性的影响。",
    runRef: "tr_01j9k9e702",
  },
  {
    targetRef: "tgt_01j9k9f1n8v5",
    label: "T3 · 外部公开基准包受控拉取与复现",
    canonicalStatus: "pending",
    statusLabel: "等待高风险授权",
    summary: "需访问外部公开镜像仓库拉取第三方评测工具包，已自动暂停并向你发起单次授权请求。",
    barrierOrBlockerReason: "等待你审阅并决定是否放行本次高风险单次执行授权（非故障，不标红）。",
    runRef: "tr_01j9k9f103",
  },
  {
    targetRef: "tgt_01j9k9g4k2x9",
    label: "T4 · 高伪迹临床记录鲁棒性压力核验",
    canonicalStatus: "semantic_barrier",
    statusLabel: "遇到科学障碍",
    summary: "在电极脱落占比 >15% 的临床记录子集上，仅靠单通道频段归一化无法恢复有效生理波形。",
    barrierOrigin: "agent",
    barrierOrBlockerReason:
      "信噪比跌破信息论可辨识下界（有效信号占比 < 22%），继续调参会过拟合噪声，建议转交研究判断拆立前置质控子课题。",
    runRef: "tr_01j9k9g404",
  },
  {
    targetRef: "tgt_01j9k9h8w1c3",
    label: "T5 · 全量夜间长序列缓存预构建",
    canonicalStatus: "technical_blocker",
    statusLabel: "执行遇阻",
    summary: "生成预处理特征缓存时磁盘写满导致子进程退出，局部自动重试已耗尽。",
    barrierOrigin: "system",
    barrierOrBlockerReason: "临时工作区所在分区剩余空间不足（< 128 MB），释放空间或切换输出卷后可恢复。",
    runRef: "tr_01j9k9h805",
  },
  {
    targetRef: "tgt_01j9k9j2d6m7",
    label: "T6 · 深层 32 层残差对照（已由新方案替代）",
    canonicalStatus: "cancelled",
    statusLabel: "已取消",
    summary: "上游第 1 轮已证伪单纯加深网络的有效性，本轮按计划收口取消该冗余分支以节省算力。",
    runRef: "tr_01j9k9j206",
  },
];

export const SPECIMEN_HUMAN_REQUESTS: HumanRequestItem[] = [
  {
    request_ref: "hr_01j9ka10lib1",
    request_id: "req_lib_01",
    revision: 1,
    issuer: "deepfetch",
    quest_ref: "quest:qst_01j9k0",
    kind: "library_reconnect",
    status: "open",
    obligation: "机构图书馆会话已过期，需要你重新完成校园网认证以继续下载 3 篇临床期刊全文。",
    business_purpose: "核对 Sleep-EDF 之外的 3 个多中心队列滤波参数附录。",
    acceptance_conditions: ["在浏览器完成机构登录并确认可打开目标期刊 PDF"],
    direct_waiters: [{ waiter_ref: "w1", wait_scope: "local" }],
  },
  {
    request_ref: "hr_01j9ka11api2",
    request_id: "req_api_02",
    revision: 2,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "external_material_api_access",
    status: "open",
    obligation: "请提供 PhysioNet 公开受控队列的只读访问凭证或本地已下载目录路径。",
    business_purpose: "作为跨医院外部泛化测试集验证四频段归一化的迁移能力。",
    acceptance_conditions: ["提供本地只读目录路径或受控只读访问令牌"],
    direct_waiters: [{ waiter_ref: "w2", wait_scope: "local" }],
  },
  {
    request_ref: "hr_01j9ka12off3",
    request_id: "req_off_03",
    revision: 1,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "offline_action",
    status: "open",
    obligation: "请确认临床合作方是否允许在匿名化导出中保留采样设备型号字段。",
    business_purpose: "判断设备硬件差异是否为跨院域偏移的主导因素。",
    direct_waiters: [{ waiter_ref: "w3", wait_scope: "quest" }],
  },
  {
    request_ref: "hr_01j9ka13auth4",
    request_id: "req_auth_04",
    revision: 1,
    issuer: "bundle",
    quest_ref: "quest:qst_01j9k0",
    kind: "capability_authorization",
    status: "open",
    obligation: "在独立工位拉取并运行公开第三方脑电评测基准脚本（单次执行授权）。",
    business_purpose: "确保指标计算口径与已发表临床基准完全一致。",
    target_assertion: {
      target_ref: "tgt_01j9k9f1n8v5",
      help_context: {
        background: "复现公开睡眠分期评测脚本（sleep-bench-eval v1.4）并比对官方指标。",
        problem: "该脚本需在隔离环境内从公开镜像下载约 48 MB 依赖轮子。",
        impact: "同意后仅放行 T3 这一次精确工作项执行，不会授权其他任务或后续轮次访问外网。",
      },
    },
    direct_waiters: [{ waiter_ref: "w4", wait_scope: "local" }],
  },
  {
    request_ref: "hr_01j9ka14time5",
    request_id: "req_time_05",
    revision: 1,
    issuer: "plan",
    quest_ref: "quest:qst_01j9k0",
    kind: "research_time_extension",
    status: "open",
    obligation: "第 2 轮发现高价值跨设备频带规律，申请将本课题参考投入时长增加 3 小时以补齐多中心验证。",
    business_purpose: "当前 4 小时软预算已接近，补充 3 小时可一次性完成全部外部队列留一折核验；不延长也可按现有证据收口。",
    direct_waiters: [{ waiter_ref: "w5", wait_scope: "quest" }],
  },
  {
    request_ref: "hr_01j9ka15sys6",
    request_id: "req_sys_06",
    revision: 3,
    issuer: "runtime",
    quest_ref: "quest:qst_01j9k0",
    kind: "system_operation_help",
    status: "satisfied",
    obligation: "协助清理宿主机只读挂载缓存后重试第 2 轮特征归档操作。",
    business_purpose: "恢复受管只读副本写入通道，避免重复计算已完成特征。",
    direct_waiters: [{ waiter_ref: "w6", wait_scope: "local" }],
  },
];

export const SPECIMEN_HIGH_RISK_SINGLE_TARGET_AUTH = {
  capability: "execute_high_risk_target",
  scope: {
    authorization_mode: "single_target",
    target_ref: "tgt_01j9k9f1n8v5",
    brief_key: "wb_external_bench",
  },
};

export const SPECIMEN_HIGH_RISK_GENERAL_CAP_REQUEST: HumanRequestItem = {
  request_ref: "hr_01j9ka16cap7",
  request_id: "req_cap_07",
  revision: 1,
  issuer: "companion",
  quest_ref: "quest:qst_01j9k0",
  kind: "capability_authorization",
  status: "open",
  obligation: "调用 Crossref 公共只读 API 批量补全 24 篇候选文献的 DOI 与发表年份。",
  business_purpose: "消除手工核对文献元数据的遗漏，确保引用列表精确可追溯。",
  direct_waiters: [{ waiter_ref: "w7", wait_scope: "local" }],
};

export const SPECIMEN_HIGH_RISK_GENERAL_CAP_AUTH = {
  capability: "external_api_call",
  scope: {
    endpoint: "https://api.crossref.org/works (仅 GET 只读)",
    duration: "仅当前研究问题周期有效",
    exclusions: ["禁止上传本地研究笔记与受试者数据", "禁止访问非 Crossref 域名"],
    summary: "只读查询公开文献 DOI、作者与期刊年份元数据。",
  },
};

export const SPECIMEN_AUTHORITATIVE_BLOCK: AuthoritativeBlock = {
  block_id: "stage:run_01j9kb22:stage_rejection_limit_reached",
  scope_kind: "stage",
  scope_ref: "run_01j9kb22",
  run_ref: "run_01j9kb22",
  target_ref: null,
  resource_key: null,
  block_reason: "stage_rejection_limit_reached",
  generation: 4,
  allowed_actions: ["acknowledge_and_continue", "reset_retry_budget"],
  summary: "Bundle stage reached rejection limit and paused for operator confirmation.",
  summary_zh: "执行与证据阶段连续 8 次交卷校验未通过，已暂停自动推进等待人工确认",
  action_hint_zh:
    "请先核对最近一次交卷卡点与工作项证据完整性；确认现场已修正后点击下方按钮解除暂停并继续推进。",
};

const BASE_COMPLETION_VIEW: QuestCompletionView = {
  context_ref: "qcomp_01j9kc01",
  status: "awaiting_human_confirmation",
  quest: { quest_ref: "qst_01j9k0", status: "active" },
  candidate_completion_ref: "cc_01j9kc02",
  candidate_completion_hash: "cc_hash_demo_preview",
  candidate_completion: {
    title: "跨被试 EEG 睡眠分期域偏移机制分析与四频段鲁棒基线交付",
    rationale:
      "全部核心完成标准均已通过跨被试 5 折定量对照与 12 篇临床协议定性核查，高伪迹边界已清晰记录并在交付报告中给出前置质控建议。",
    deliverables: [
      {
        version_ref: "av_01j9kd01",
        title: "最终综合研究报告（含 5 折精确指标表与失败边界分析）",
        path: "deliverables/final_research_report.md",
      },
      {
        version_ref: "av_01j9kd02",
        title: "四频段鲁棒分位归一化参考实现与复现脚本",
        path: "deliverables/band_robust_norm_v2.py",
      },
      {
        version_ref: "av_01j9kd03",
        title: "12 篇跨中心预处理协议核查矩阵（CSV）",
        path: "deliverables/protocol_audit_matrix.csv",
      },
    ],
  },
  source: {
    quest_ref: "qst_01j9k0",
    cycle_ref: "cyc_01j9k8x2b9q1",
    scientific_outcome_ref: "out_c2_reasoning",
    foreground_epoch: 2,
  },
  goal_revision: {
    goal_revision_ref: "goal_rev_0003",
    goal: "识别跨被试 EEG 睡眠分期泛化下降的主导机制，并交付无需重训即可稳定提升 N1/宏平均 F1 的可复现预处理基线。",
    background: "现有公开模型在跨医院睡眠队列上宏平均 F1 下跌超过 8 个百分点，亟需明确算法与硬件边界。",
    completion_criteria: "在跨被试留一折上宏平均 F1 提升 ≥ 0.0300，给出消融证据、边界条件与完整复现脚本。",
  },
  human_confirmation: {
    status: "pending",
    preview: {
      status: "current",
      ref: "prev_01j9kc99",
      hash: "prev_hash_demo",
    },
    decision: null,
  },
  domain_acceptance: { status: "pending" },
  ending_transition: null,
  successor_cycle: null,
};

export function makeCompletionFixture(
  variant: "awaiting" | "awaiting_pending_guidance" | "verifying" | "ended" | "rejected" | "stale",
): QuestCompletionView {
  switch (variant) {
    case "awaiting":
      return { ...BASE_COMPLETION_VIEW };
    case "awaiting_pending_guidance":
      return {
        ...BASE_COMPLETION_VIEW,
        pending_guidance: {
          has_pending: true,
          pending_count: 2,
          items: [
            { kind: "guidance", ref: "g_01", reason: "补充对比 0.3Hz 高通滤波窗口" },
            { kind: "material", ref: "M3", reason: "新挂载外部医院匿名化测试子集" },
          ],
        },
      };
    case "verifying":
      return {
        ...BASE_COMPLETION_VIEW,
        status: "human_confirmed",
        human_confirmation: {
          ...BASE_COMPLETION_VIEW.human_confirmation,
          status: "confirmed",
          decision: { decision: "confirmed" },
        },
      };
    case "ended":
      return {
        ...BASE_COMPLETION_VIEW,
        status: "ended",
        quest: { quest_ref: "qst_01j9k0", status: "ended" },
        human_confirmation: {
          ...BASE_COMPLETION_VIEW.human_confirmation,
          status: "confirmed",
          decision: { decision: "confirmed" },
        },
        domain_acceptance: { status: "accepted", completion_ref: "comp_01j9ke88" },
      };
    case "rejected":
      return {
        ...BASE_COMPLETION_VIEW,
        status: "rejected",
        human_confirmation: {
          ...BASE_COMPLETION_VIEW.human_confirmation,
          status: "rejected",
          decision: { decision: "rejected" },
        },
      };
    case "stale":
      return {
        ...BASE_COMPLETION_VIEW,
        status: "stale",
        human_confirmation: {
          status: "stale",
          preview: { status: "stale", ref: "prev_01j9kc99", hash: "prev_hash_demo" },
          decision: null,
        },
      };
  }
}

export const SPECIMEN_COMPANION_MESSAGES: CompanionMessage[] = [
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
      "根据已接纳的工作项交卷记录（`cmt_01j9k9f5`），**四频段鲁棒分位归一化**在全部 5 折跨被试验证上均稳定优于原始 Z-score 基线：",
      "",
      "| 方法对照 | Macro F1 | N1 F1 | Cohen κ | 相对增量 |",
      "| :--- | ---: | ---: | ---: | ---: |",
      "| 原始 Z-score 基线 | `0.7420` | `0.4120` | `0.7100` | — |",
      "| 四频段鲁棒分位归一化 | `0.7840` | `0.4890` | `0.7500` | `+0.0420` |",
      "| 消融：移除 δ 频带缩放 | `0.7610` | `0.4510` | `0.7310` | `-0.0230` |",
      "",
      "### 核心发现与仍待关注的边界",
      "",
      "- [x] 常规受试者上零额外推理延迟，且跨随机种子标准差仅 `0.0010`。",
      "- [x] 12 篇跨中心文献核查已完成，确认 9 篇未统一 0.5Hz 基线漂移处理。",
      "- [ ] **科学边界（非故障）**：在电极脱落 >15% 的临床记录上，信号跌破可辨识下界，建议独立新建前置质控子课题。",
      "",
      "> 如需把「增加 0.3Hz 高通对照」或外部测试路径正式交给下一轮研究，请在下方**研究指导与补充材料**区设置作用范围与力度后下发。",
      "",
      "```python",
      "# 四频段分位对齐核心片段（无须重训下游分类器）",
      "def robust_band_scale(x, q_low=0.10, q_high=0.90):",
      "    lo, hi = np.quantile(x, [q_low, q_high], axis=-1, keepdims=True)",
      "    return (x - 0.5 * (lo + hi)) / np.maximum(hi - lo, 1e-6)",
      "```",
      "",
      "参考资料：[查看完整指标归档说明](https://example.org/meta-research/report-guide)",
    ].join("\n"),
  },
];

export const SPECIMEN_DIRECTORY_TREE: Record<
  string,
  {
    subtreeBytes: number;
    totalItems: number;
    accessPath: string | null;
    omittedReason: string | null;
    items: DirectoryEntryRow[];
  }
> = {
  "": {
    subtreeBytes: 18_420_000_000,
    totalItems: 4,
    accessPath: null,
    omittedReason: "subtree_exceeds_limit",
    items: [
      { path: "subjects", kind: "directory" },
      { path: "protocols", kind: "directory" },
      { path: "README.md", kind: "file", size: 6420 },
      { path: "cohort_manifest.csv", kind: "file", size: 148_320 },
    ],
  },
  subjects: {
    subtreeBytes: 2_450_000_000,
    totalItems: 3,
    accessPath: "/data/sleep-edf-extended/subjects",
    omittedReason: null,
    items: [
      { path: "subjects/sub-01", kind: "directory" },
      { path: "subjects/sub-02", kind: "directory" },
      { path: "subjects/quality_flags.json", kind: "file", size: 24_810 },
    ],
  },
  "subjects/sub-01": {
    subtreeBytes: 142_800_000,
    totalItems: 3,
    accessPath: "/data/sleep-edf-extended/subjects/sub-01",
    omittedReason: null,
    items: [
      { path: "subjects/sub-01/night1_eeg.edf", kind: "file", size: 141_200_000 },
      { path: "subjects/sub-01/night1_hypnogram.csv", kind: "file", size: 96_400 },
      { path: "subjects/sub-01/device_meta.json", kind: "file", size: 3_120 },
    ],
  },
  protocols: {
    subtreeBytes: 8_420_000,
    totalItems: 2,
    accessPath: "/data/sleep-edf-extended/protocols",
    omittedReason: null,
    items: [
      { path: "protocols/filtering_rules.md", kind: "file", size: 12_480 },
      { path: "protocols/electrode_placement.pdf", kind: "file", size: 8_407_520 },
    ],
  },
};
