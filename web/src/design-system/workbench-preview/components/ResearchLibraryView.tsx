import * as React from "react";
import {
  Archive,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Compass,
  Cpu,
  Database,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileSearch,
  FileText,
  Folder,
  FolderOpen,
  GitFork,
  HardDrive,
  Info,
  Layers,
  MessageSquarePlus,
  Microscope,
  Search,
  Sparkles,
  Upload,
  UserCheck,
  X,
} from "lucide-react";
import type { ResearchLibraryEntry } from "@/api";
import type { OverviewTargetMetricRow } from "@/targetResearchFacts";
import { Badge, Button, Input } from "@/design-system/ui";
import {
  ExactMetricsTable,
  GUIDANCE_STRENGTH_META,
  STAGE_META,
  TechnicalDetailsFold,
  describeCustodyShort,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  P3_ENTRY_META,
  P3_ENTRY_ORDER,
  matchLexicalQuery,
  type PreviewBaselineItem,
  type PreviewBaselineVariant,
  type PreviewCustodyAssetVersion,
  type PreviewHumanArchiveItem,
  type PreviewLiteraturePaper,
  type PreviewLiteratureSnapshot,
  type PreviewQuestionArchiveItem,
  type PreviewResearchLibraryData,
  type PreviewResourceSnapshot,
  type PreviewWorkMaterialItem,
} from "../libraryFixtures";
import { ResearchContentReader } from "./ResearchContentReader";
import { AssetCustodyDrawer } from "./AssetCustodyDrawer";

const PAGE_LIMIT = 20; // Backend default=20, hard cap <= 25

type DrilldownState =
  | null
  | { kind: "paper"; paperId: string; section: "selections" | "notes" | "judgments" }
  | {
      kind: "baseline_variants";
      baselineRef: string;
    }
  | {
      kind: "baseline_variant_detail";
      baselineRef: string;
      variantRef: string;
      slice: "attempts" | "metrics" | "runs" | "evaluations" | "artifacts";
    }
  | {
      kind: "baseline_formal";
      baselineRef: string;
      variantRef: string;
      formalRef: string;
      label: string;
    }
  | {
      kind: "resource";
      resourceKind: "dataset" | "environment";
      ref: string;
      section: "selections" | "references" | "derived";
    }
  | { kind: "guidance_treatments"; constraintRef: string }
  | { kind: "request_responses"; requestRef: string }
  | { kind: "question_cycles"; questionRef: string };

export type ResearchLibraryViewProps = {
  data: PreviewResearchLibraryData;
  /** External jump target from P2 Question Tree -> P3 Question Archive. */
  initialFocusQuestionRef?: string | null;
  onConsumeInitialFocus?: () => void;
  onJumpToQuestionTree: (questionRef: string) => void;
  onJumpToHome: () => void;
  onOpenSteeringInCompanion: () => void;
  onDiscussInCompanion: (citationLabel: string, title: string) => void;
  onToggleWorkMaterialVisibility: (referenceRef: string) => void;
  onUpdateCustodyAssets: (
    updater: (prev: PreviewCustodyAssetVersion[]) => PreviewCustodyAssetVersion[],
  ) => void;
  onToast: (message: string) => void;
};

const ENTRY_ICONS: Record<ResearchLibraryEntry, React.ComponentType<{ className?: string }>> = {
  literature: BookOpen,
  baselines: Microscope,
  datasets: Database,
  environments: Cpu,
  human: UserCheck,
  questions: FileSearch,
};

const JUDGMENT_SOURCE_LABELS: Record<
  PreviewLiteraturePaper["judgments"][number]["sourceKind"],
  { label: string; readAction: string }
> = {
  deepfetch_revision: { label: "DeepFetch 检索", readAction: "阅读 DeepFetch 原文 / 摘要" },
  literature_reference: { label: "研究引用", readAction: "阅读引用记录" },
  idea: { label: "研究思路（Idea）采纳", readAction: "阅读阶段原件" },
  plan: { label: "研究计划（Plan）采纳", readAction: "阅读阶段原件" },
  reasoning: { label: "研究判断（Reasoning）采纳", readAction: "阅读阶段原件" },
};

const ROLE_LABELS: Record<string, string> = {
  implementation: "实现代码",
  checkpoint: "模型权重",
  log: "运行日志",
  analysis: "分析记录",
  data: "数据产物",
  environment: "环境配置",
  literature: "文献材料",
  result: "结果文件",
};

const LEVEL_LABELS: Record<string, string> = {
  reasoning: "研究判断",
  target: "工作交付",
  plan: "研究计划",
  bundle: "执行汇总",
  idea: "研究思路",
  cycle: "研究轮次",
  question: "问题定义",
  variants: "方法变体",
  runs: "实际实施",
  evaluations: "研究评估",
  attempts: "评估尝试",
  metrics: "精确指标",
  artifacts: "关联产物",
};

export function ResearchLibraryView({
  data,
  initialFocusQuestionRef = null,
  onConsumeInitialFocus,
  onJumpToQuestionTree,
  onJumpToHome,
  onOpenSteeringInCompanion,
  onDiscussInCompanion,
  onToggleWorkMaterialVisibility,
  onUpdateCustodyAssets,
  onToast,
}: ResearchLibraryViewProps) {
  const [entry, setEntry] = React.useState<ResearchLibraryEntry>("literature");
  const [literatureMode, setLiteratureMode] = React.useState<"papers" | "snapshots">("papers");
  const [queryDraft, setQueryDraft] = React.useState("");
  const [queries, setQueries] = React.useState<Record<string, string>>({});
  const [pagesByEntry, setPagesByEntry] = React.useState<Record<string, number>>({});
  const [drilldown, setDrilldown] = React.useState<DrilldownState>(null);

  // Reader & Custody states
  const [activeContentId, setActiveContentId] = React.useState<string | null>(null);
  const [readerLayoutMode, setReaderLayoutMode] = React.useState<"overlay" | "split">("overlay");
  const [custodyOpen, setCustodyOpen] = React.useState(false);
  const [custodyFocusVersionRef, setCustodyFocusVersionRef] = React.useState<string | null>(null);

  // Measure P3 stage width to decide whether side-by-side split is comfortable (>= 1080px)
  const stageRef = React.useRef<HTMLDivElement | null>(null);
  const [stageWidth, setStageWidth] = React.useState<number>(920);

  React.useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (typeof w === "number" && w > 0) {
        setStageWidth(w);
        if (w < 1040) {
          setReaderLayoutMode("overlay");
        }
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Consume deep-link jump from P2 Question Tree -> P3 问题档案
  React.useEffect(() => {
    if (!initialFocusQuestionRef || !data.questRef) return;
    setEntry("questions");
    setCustodyOpen(false);
    setActiveContentId(null);
    setDrilldown({ kind: "question_cycles", questionRef: initialFocusQuestionRef });
    onConsumeInitialFocus?.();
  }, [initialFocusQuestionRef, data.questRef, onConsumeInitialFocus]);

  // Reset drilldown only when questRef genuinely switches (never clobbering initial deep-link focus on mount)
  const prevQuestRef = React.useRef<string | null>(data.questRef);
  React.useEffect(() => {
    if (prevQuestRef.current === data.questRef) return;
    prevQuestRef.current = data.questRef;
    setDrilldown(null);
    setActiveContentId(null);
    setPagesByEntry({});
  }, [data.questRef]);

  const activeQuery = queries[entry] ?? "";
  const currentPageIndex = pagesByEntry[entry] ?? 0;

  const switchEntry = (next: ResearchLibraryEntry) => {
    setEntry(next);
    setQueryDraft(queries[next] ?? "");
    setDrilldown(null);
    setActiveContentId(null);
  };

  const handleSubmitSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setQueries((prev) => ({ ...prev, [entry]: queryDraft.trim() }));
    setPagesByEntry((prev) => ({ ...prev, [entry]: 0 }));
    setDrilldown(null);
  };

  const clearSearch = () => {
    setQueryDraft("");
    setQueries((prev) => ({ ...prev, [entry]: "" }));
    setPagesByEntry((prev) => ({ ...prev, [entry]: 0 }));
  };

  const openReader = (contentId: string) => {
    if (!data.contents[contentId]) {
      onToast("当前预览样例中未附该条目完整原文。");
      return;
    }
    setActiveContentId(contentId);
  };

  const openCustodyAt = (versionRef?: string | null) => {
    setCustodyFocusVersionRef(versionRef ?? null);
    setCustodyOpen(true);
  };

  const activeContent = activeContentId ? data.contents[activeContentId] ?? null : null;
  const canToggleSplit = stageWidth >= 1040;
  const effectiveReaderMode: "overlay" | "split" =
    canToggleSplit ? readerLayoutMode : "overlay";

  // Count badges for 6 tabs
  const entryCounts: Record<ResearchLibraryEntry, number> = {
    literature:
      literatureMode === "papers" ? data.papers.length : data.snapshots.length,
    baselines: data.baselines.length,
    datasets: data.datasets.length,
    environments: data.environments.length,
    human: data.humanItems.length + data.workMaterials.length,
    questions: data.questions.length,
  };

  /* ── Filtered Top-Level Lists (Honest Lexical Match) ── */
  const filteredPapers = React.useMemo(
    () =>
      data.papers.filter(
        (p) =>
          matchLexicalQuery(activeQuery, `${p.title} ${p.paperId} ${p.source} ${p.summary} ${p.searchableText}`).matched,
      ),
    [data.papers, activeQuery],
  );

  const filteredSnapshots = React.useMemo(
    () =>
      data.snapshots.filter(
        (s) =>
          matchLexicalQuery(activeQuery, `${s.name} ${s.summaryExcerpt} ${s.searchableText}`).matched,
      ),
    [data.snapshots, activeQuery],
  );

  const filteredBaselines = React.useMemo(
    () =>
      data.baselines
        .map((bl) => {
          const baseText = `${bl.name} ${bl.methodKey} ${bl.methodVersion} ${bl.summary} ${bl.description}`;
          const direct = matchLexicalQuery(activeQuery, baseText);
          const layerHits = activeQuery
            ? bl.searchableLayers
                .map((layer) => {
                  const res = matchLexicalQuery(activeQuery, `${layer.label} ${layer.text}`);
                  return res.matched ? { ...layer, snippet: res.snippet } : null;
                })
                .filter((x): x is NonNullable<typeof x> => Boolean(x))
            : [];
          return {
            item: bl,
            matched: !activeQuery || direct.matched || layerHits.length > 0,
            hits: layerHits.slice(0, 3),
            totalHits: layerHits.length,
          };
        })
        .filter((x) => x.matched),
    [data.baselines, activeQuery],
  );

  const filteredDatasets = React.useMemo(
    () =>
      data.datasets.filter(
        (d) =>
          matchLexicalQuery(activeQuery, `${d.name} ${d.semanticKey} ${d.meaning} ${d.source} ${d.notes} ${d.searchableText}`).matched,
      ),
    [data.datasets, activeQuery],
  );

  const filteredEnvironments = React.useMemo(
    () =>
      data.environments.filter(
        (env) =>
          matchLexicalQuery(activeQuery, `${env.name} ${env.semanticKey} ${env.meaning} ${env.source} ${env.notes} ${env.searchableText}`).matched,
      ),
    [data.environments, activeQuery],
  );

  const filteredHumanItems = React.useMemo(
    () =>
      data.humanItems.filter(
        (h) =>
          matchLexicalQuery(activeQuery, `${h.title} ${h.summary} ${h.searchableText}`).matched,
      ),
    [data.humanItems, activeQuery],
  );

  const filteredQuestions = React.useMemo(
    () =>
      data.questions
        .map((q) => {
          const direct = matchLexicalQuery(activeQuery, `${q.title} ${q.questionRef} ${q.summary}`);
          const layerHits = activeQuery
            ? q.searchLayers
                .map((layer) => {
                  const res = matchLexicalQuery(activeQuery, `${layer.label} ${layer.text}`);
                  return res.matched ? { ...layer, snippet: res.snippet } : null;
                })
                .filter((x): x is NonNullable<typeof x> => Boolean(x))
            : [];
          return {
            item: q,
            matched: !activeQuery || direct.matched || layerHits.length > 0,
            hits: layerHits.slice(0, 3),
            totalHits: layerHits.length,
          };
        })
        .filter((x) => x.matched),
    [data.questions, activeQuery],
  );

  // Active top-level pagination totals
  const topListTotal = React.useMemo(() => {
    if (drilldown) return 0;
    switch (entry) {
      case "literature":
        return literatureMode === "papers" ? filteredPapers.length : filteredSnapshots.length;
      case "baselines":
        return filteredBaselines.length;
      case "datasets":
        return filteredDatasets.length;
      case "environments":
        return filteredEnvironments.length;
      case "human":
        return filteredHumanItems.length;
      case "questions":
        return filteredQuestions.length;
    }
  }, [
    drilldown,
    entry,
    literatureMode,
    filteredPapers.length,
    filteredSnapshots.length,
    filteredBaselines.length,
    filteredDatasets.length,
    filteredEnvironments.length,
    filteredHumanItems.length,
    filteredQuestions.length,
  ]);

  const pageStart = currentPageIndex * PAGE_LIMIT;
  const pageEnd = pageStart + PAGE_LIMIT;
  const hasPrevPage = currentPageIndex > 0;
  const hasNextPage = pageEnd < topListTotal;

  /* ── Corner Secondary View: Global RM Asset Custody Drawer (4A) ── */
  if (custodyOpen) {
    return (
      <div ref={stageRef} className="flex flex-1 min-h-0 flex-col overflow-hidden">
        <AssetCustodyDrawer
          open={custodyOpen}
          questRef={data.questRef}
          assets={data.custodyAssets}
          referenceRevision={data.referenceRevision}
          focusedVersionRef={custodyFocusVersionRef}
          onClose={() => setCustodyOpen(false)}
          onOpenReader={(readerId) => openReader(readerId)}
          onUpdateAssets={onUpdateCustodyAssets}
          onToast={onToast}
        />
      </div>
    );
  }

  /* ── Empty State: No Quest Selected (still allows corner Custody access!) ── */
  if (!data.questRef) {
    return (
      <div
        ref={stageRef}
        data-testid="p3-library-no-quest"
        className="flex flex-1 min-h-0 flex-col gap-2.5 overflow-hidden"
      >
        <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-2.5 shadow-mr-card">
          <div className="flex items-center gap-2">
            <BookOpen className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <h2 className="m-0 text-[15px] font-semibold text-mr-ink">研究资料</h2>
            <Badge tone="neutral">未选定研究项目</Badge>
          </div>
          <Button
            variant="outline"
            size="sm"
            data-testid="p3-open-custody-btn"
            onClick={() => openCustodyAt(null)}
          >
            <Archive className="h-3.5 w-3.5" aria-hidden="true" />
            <span>底层资产保管（高级）· {data.custodyAssets.length} 项</span>
          </Button>
        </header>

        <div className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-white/85 p-8 text-center">
          <div className="max-w-[460px] space-y-3">
            <BookOpen className="mx-auto h-8 w-8 text-mr-ink-muted" aria-hidden="true" />
            <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
              先选择或创建一个研究项目，再浏览项目内的研究资料
            </h3>
            <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
              六大研究资料入口严格按当前研究项目隔离，防止不同课题的文献、方法和数据串台。你仍可点击右上角「底层资产保管（高级）」预先登记或管理全局本地目录与文件。
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
              <Button variant="primary" size="sm" onClick={onJumpToHome}>
                <span>前往主页选择或新建项目</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
              <Button variant="outline" size="sm" onClick={() => openCustodyAt(null)}>
                <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                <span>打开底层资产保管</span>
              </Button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  /* ── Helper: Drilldown Breadcrumb Rendering ── */
  const renderDrilldownBreadcrumb = () => {
    if (!drilldown) return null;
    const crumbs: Array<{ label: string; onClick?: () => void }> = [
      { label: P3_ENTRY_META[entry].label, onClick: () => setDrilldown(null) },
    ];

    if (drilldown.kind === "paper") {
      const paper = data.papers.find((p) => p.paperId === drilldown.paperId);
      const secLabel =
        drilldown.section === "selections"
          ? "登记的原文文件"
          : drilldown.section === "notes"
            ? "我方笔记"
            : "采用与判断";
      crumbs.push({ label: paper?.title ?? drilldown.paperId });
      crumbs.push({ label: secLabel });
    } else if (drilldown.kind === "baseline_variants") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      crumbs.push({ label: bl?.name ?? drilldown.baselineRef });
    } else if (drilldown.kind === "baseline_variant_detail") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      const vr = bl?.variants.find((v) => v.variantRef === drilldown.variantRef);
      crumbs.push({
        label: bl?.name ?? drilldown.baselineRef,
        onClick: () => setDrilldown({ kind: "baseline_variants", baselineRef: drilldown.baselineRef }),
      });
      crumbs.push({ label: vr?.name ?? drilldown.variantRef });
    } else if (drilldown.kind === "baseline_formal") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      const vr = bl?.variants.find((v) => v.variantRef === drilldown.variantRef);
      crumbs.push({
        label: bl?.name ?? drilldown.baselineRef,
        onClick: () => setDrilldown({ kind: "baseline_variants", baselineRef: drilldown.baselineRef }),
      });
      crumbs.push({
        label: vr?.name ?? drilldown.variantRef,
        onClick: () =>
          setDrilldown({
            kind: "baseline_variant_detail",
            baselineRef: drilldown.baselineRef,
            variantRef: drilldown.variantRef,
            slice: "attempts",
          }),
      });
      crumbs.push({ label: `产物血缘 · ${drilldown.label}` });
    } else if (drilldown.kind === "resource") {
      const pool = drilldown.resourceKind === "dataset" ? data.datasets : data.environments;
      const item = pool.find((x) => x.ref === drilldown.ref);
      const secLabel =
        drilldown.section === "selections"
          ? "材料选区"
          : drilldown.section === "references"
            ? "用途与研究关联"
            : "派生快照";
      crumbs.push({ label: item?.name ?? drilldown.ref });
      crumbs.push({ label: secLabel });
    } else if (drilldown.kind === "guidance_treatments") {
      crumbs.push({ label: "正式指导处理记录" });
    } else if (drilldown.kind === "request_responses") {
      crumbs.push({ label: "协作求助全部答复" });
    } else if (drilldown.kind === "question_cycles") {
      const q = data.questions.find((x) => x.questionRef === drilldown.questionRef);
      crumbs.push({ label: q?.title ?? drilldown.questionRef });
      crumbs.push({ label: "历次轮次与阶段原件" });
    }

    const goBackOneLevel = () => {
      if (drilldown.kind === "baseline_formal") {
        setDrilldown({
          kind: "baseline_variant_detail",
          baselineRef: drilldown.baselineRef,
          variantRef: drilldown.variantRef,
          slice: "attempts",
        });
      } else if (drilldown.kind === "baseline_variant_detail") {
        setDrilldown({ kind: "baseline_variants", baselineRef: drilldown.baselineRef });
      } else {
        setDrilldown(null);
      }
    };

    return (
      <nav
        aria-label="资料下钻层级"
        data-testid="p3-drilldown-breadcrumb"
        className="shrink-0 flex flex-wrap items-center gap-2 rounded-[12px] border border-mr-accent-border/70 bg-mr-accent-soft/35 px-3 py-1.5 text-[12px]"
      >
        <Button size="sm" variant="outline" onClick={goBackOneLevel} className="h-7 px-2">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>返回上一级</span>
        </Button>
        <ol className="m-0 flex flex-wrap items-center gap-1.5 p-0 list-none min-w-0">
          {crumbs.map((c, idx) => (
            <li key={`${c.label}-${idx}`} className="inline-flex items-center gap-1.5 min-w-0">
              {idx > 0 ? <span className="text-mr-ink-muted">/</span> : null}
              {c.onClick ? (
                <button
                  type="button"
                  onClick={c.onClick}
                  className="text-mr-accent-fg-soft font-medium hover:underline cursor-pointer truncate max-w-[240px]"
                >
                  {c.label}
                </button>
              ) : (
                <span className="font-semibold text-mr-ink truncate max-w-[320px]">
                  {c.label}
                </span>
              )}
            </li>
          ))}
        </ol>
      </nav>
    );
  };

  /* ── Renderers for Each Entry & Drilldown ── */
  const renderListOrDrilldownBody = () => {
    /* 1. DRILLDOWN VIEWS */
    if (drilldown?.kind === "paper") {
      const paper = data.papers.find((p) => p.paperId === drilldown.paperId);
      if (!paper) return null;
      const firstSelection = paper.selections[0] ?? null;
      const firstDeepfetchJudgment =
        paper.judgments.find((j) => j.sourceKind === "deepfetch_revision") ?? null;
      return (
        <div className="space-y-3" data-testid="p3-paper-drilldown">
          <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1 min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <FulltextBadge status={paper.fulltextStatus} />
                  <Badge tone="neutral" className="mr-tabular">
                    引用问题 {paper.questionCount}
                  </Badge>
                </div>
                <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{paper.title}</h3>
                <div className="text-[12px] font-mono text-mr-ink-muted">{paper.source}</div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                {firstSelection ? (
                  <Button
                    size="sm"
                    variant="primary"
                    data-testid="p3-paper-detail-download-btn"
                    onClick={() =>
                      paper.selections.length === 1
                        ? onToast(`已触发原文原件下载：${firstSelection.path}（/api/v1/research-content/download）`)
                        : setDrilldown({ kind: "paper", paperId: paper.paperId, section: "selections" })
                    }
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{paper.selections.length === 1 ? "下载原文" : `下载原文 (${paper.selections.length} 份)`}</span>
                  </Button>
                ) : firstDeepfetchJudgment ? (
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => openReader(firstDeepfetchJudgment.readerId)}
                  >
                    <span>阅读 DeepFetch 原文</span>
                  </Button>
                ) : null}
                {paper.sourceUrl ? (
                  <a
                    href={paper.sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-8 items-center gap-1 rounded-[10px] border border-mr-border bg-white px-2.5 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink transition-colors"
                  >
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>打开来源</span>
                  </a>
                ) : null}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => onDiscussInCompanion(`${paper.title} (${paper.paperId})`, paper.title)}
                >
                  <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>带到助手</span>
                </Button>
              </div>
            </div>

            {/* 3 Real Drawers in Agent-aligned default order: judgments -> notes -> selections */}
            <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-mr-divider">
              {(
                [
                  { id: "judgments", label: `采用与判断 (${paper.judgments.length})` },
                  { id: "notes", label: `我方笔记 (${paper.notes.length})` },
                  { id: "selections", label: `登记的原文文件 (${paper.selections.length})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  data-testid={`p3-paper-drawer-${tab.id}`}
                  onClick={() =>
                    setDrilldown({ kind: "paper", paperId: paper.paperId, section: tab.id })
                  }
                  className={cn(
                    "rounded-[8px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors mr-tabular",
                    drilldown.section === tab.id
                      ? "bg-mr-navy text-white font-semibold"
                      : "border border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:bg-white",
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {drilldown.section === "judgments" ? (
            paper.judgments.length === 0 ? (
              <EmptyHintCard title="暂无跨问题采用与判断记录" hint="当 DeepFetch 采纳或研究阶段引用该文献后，会在此自动汇总。" />
            ) : (
              paper.judgments.map((j) => {
                const srcMeta = JUDGMENT_SOURCE_LABELS[j.sourceKind];
                return (
                  <article
                    key={j.ref}
                    className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2 shadow-mr-card"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone="neutral">问题 {j.questionRef}</Badge>
                        <Badge tone="accent">{srcMeta.label}</Badge>
                        <FulltextBadge status={j.fulltextStatus} />
                      </div>
                      <Button
                        size="sm"
                        variant={j.sourceKind === "deepfetch_revision" ? "primary" : "outline"}
                        onClick={() => openReader(j.readerId)}
                      >
                        {srcMeta.readAction}
                      </Button>
                    </div>
                    <div className="text-[12px] font-medium text-mr-ink-secondary">
                      研究用途：{j.purpose}
                    </div>
                    <p className="m-0 text-[13px] leading-[1.6] text-mr-ink">{j.summary}</p>
                  </article>
                );
              })
            )
          ) : null}

          {drilldown.section === "notes" ? (
            paper.notes.length === 0 ? (
              <EmptyHintCard title="暂无我方独立阅读笔记文件" hint="当研究过程专门撰写并挂接笔记文件后，会在此展示；可先看「采用与判断」中的简短阅读小结。" />
            ) : (
              paper.notes.map((n) => (
                <article
                  key={n.referenceRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2 shadow-mr-card"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="accent">关联问题 {n.questionRef}</Badge>
                      <code className="font-mono text-[12px] text-mr-ink-muted">{n.path}</code>
                      {n.sizeLabel ? (
                        <span className="font-mono text-[12px] text-mr-ink-muted">{n.sizeLabel}</span>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button size="sm" variant="primary" onClick={() => openReader(n.readerId)}>
                        阅读笔记全文
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          onToast(`已触发我方笔记下载：${n.path}（/api/v1/research-content/download）`)
                        }
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>下载笔记</span>
                      </Button>
                    </div>
                  </div>
                  <p className="m-0 text-[13px] leading-[1.6] text-mr-ink">{n.summary}</p>
                </article>
              ))
            )
          ) : null}

          {drilldown.section === "selections" ? (
            paper.selections.length === 0 ? (
              paper.fulltextStatus === "obtained" && firstDeepfetchJudgment ? (
                <div
                  data-testid="p3-paper-deepfetch-fulltext-hint"
                  className="rounded-[14px] border border-mr-accent-border bg-mr-accent-soft/35 p-4 flex flex-wrap items-center justify-between gap-3"
                >
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="text-[14px] font-semibold text-mr-ink">
                      该篇全文由 DeepFetch 深检索直接获取（未另行登记为独立原文文件）
                    </div>
                    <p className="m-0 text-[13px] leading-[1.55] text-mr-ink-secondary">
                      可直接在「采用与判断」的 DeepFetch 检索记录中在线阅读全文，或通过上方外部来源链接查看出版商原件。
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => openReader(firstDeepfetchJudgment.readerId)}
                  >
                    阅读 DeepFetch 全文
                  </Button>
                </div>
              ) : (
                <EmptyHintCard
                  title="尚未登记独立原文文件"
                  hint="当前状态为仅摘要或暂无全文，尚未通过 literature.register 绑定原文 PDF 或节选文件。"
                />
              )
            ) : (
              paper.selections.map((sel) => (
                <article
                  key={sel.selectionRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 flex flex-wrap items-center justify-between gap-3 shadow-mr-card"
                >
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[13px] font-semibold text-mr-ink">
                        {sel.path}
                      </span>
                      {sel.sizeLabel ? (
                        <Badge tone="neutral" className="font-mono mr-tabular">
                          {sel.sizeLabel}
                        </Badge>
                      ) : null}
                    </div>
                    <p className="m-0 text-[13px] text-mr-ink-secondary">{sel.summary}</p>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button size="sm" variant="outline" onClick={() => openReader(sel.readerId)}>
                      查看 / 路径
                    </Button>
                    <Button
                      size="sm"
                      variant="primary"
                      data-testid={`p3-download-selection-${sel.selectionRef}`}
                      onClick={() =>
                        onToast(`已触发原文原件下载：${sel.path}（/api/v1/research-content/download）`)
                      }
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>下载原件</span>
                    </Button>
                  </div>
                </article>
              ))
            )
          ) : null}
        </div>
      );
    }

    if (drilldown?.kind === "baseline_variants") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      if (!bl) return null;
      return (
        <div className="space-y-3" data-testid="p3-baseline-variants">
          <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-1.5 shadow-mr-card">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{bl.name}</h3>
              <Badge tone="accent" className="font-mono">
                {bl.methodKey}@{bl.methodVersion}
              </Badge>
            </div>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{bl.description}</p>
          </div>

          {bl.variants.map((vr) => (
            <article
              key={vr.variantRef}
              className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1 min-w-0">
                  <h4 className="m-0 text-[15px] font-semibold text-mr-ink">{vr.name}</h4>
                  <p className="m-0 text-[13px] text-mr-ink-secondary">{vr.recipeSummary}</p>
                </div>
                <Button
                  size="sm"
                  variant="primary"
                  data-testid={`open-variant-${vr.variantRef}`}
                  onClick={() =>
                    setDrilldown({
                      kind: "baseline_variant_detail",
                      baselineRef: bl.baselineRef,
                      variantRef: vr.variantRef,
                      slice: "attempts",
                    })
                  }
                >
                  <span>查看实施、精确指标与产物</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-[12px] text-mr-ink-muted mr-tabular">
                <span>实施 {vr.runs.length}</span>
                <span>·</span>
                <span>评估协议 {vr.evaluations.length}</span>
                <span>·</span>
                <span>评估尝试 {vr.attempts.length}</span>
                <span>·</span>
                <span>关联产物 {vr.artifacts.length}</span>
              </div>
            </article>
          ))}
        </div>
      );
    }

    if (drilldown?.kind === "baseline_variant_detail") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      const vr = bl?.variants.find((v) => v.variantRef === drilldown.variantRef);
      if (!bl || !vr) return null;

      // Quantitative-only rows for the dedicated "精确指标表 (metrics)" view (cap <= 64, verbatim trailing zeros)
      const quantitativeAttempts = vr.attempts.filter(
        (att) => att.status === "executed" && Array.isArray(att.metrics) && att.metrics.length > 0,
      );
      const metricRows: OverviewTargetMetricRow[] = quantitativeAttempts.map((att) => ({
        run_key: att.variantRunRef,
        attempt_key: att.attemptKey,
        method_label: att.attemptKey,
        metrics: att.fullMetrics ?? att.metrics ?? [],
        summary: att.summary,
        verdict: att.verdict ?? "已记录",
        evaluation_status: "measurement_accepted",
      }));
      const anyTruncated = quantitativeAttempts.some((a) => a.metricsTruncated);
      const maxMetricsTotal = quantitativeAttempts.reduce(
        (m, a) => Math.max(m, a.metricsTotal ?? (a.fullMetrics?.length ?? a.metrics?.length ?? 0)),
        0,
      );

      return (
        <div className="space-y-3" data-testid="p3-baseline-variant-detail">
          <div className="rounded-[16px] border border-mr-border bg-white p-4 space-y-3 shadow-mr-card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1 min-w-0">
                <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{vr.name}</h3>
                <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{vr.recipe}</p>
              </div>
              <Button
                size="sm"
                variant="outline"
                onClick={() => onDiscussInCompanion(`${bl.name} / ${vr.name} (${vr.variantRef})`, vr.name)}
              >
                <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>带到助手</span>
              </Button>
            </div>

            {/* 5 Distinct Real Slices: attempts (full qual+quant cards) | metrics (numeric table <=64) | runs | evaluations (protocols) | artifacts */}
            <div className="flex flex-wrap items-center gap-1.5 border-t border-mr-divider pt-2.5">
              {(
                [
                  { id: "attempts", label: `评估尝试 (${vr.attempts.length})` },
                  { id: "metrics", label: `精确指标表 (${quantitativeAttempts.length})` },
                  { id: "runs", label: `实际实施 (${vr.runs.length})` },
                  { id: "evaluations", label: `评估标准 (${vr.evaluations.length})` },
                  { id: "artifacts", label: `全部产物 (${vr.artifacts.length})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  data-testid={`p3-baseline-slice-${tab.id}`}
                  onClick={() =>
                    setDrilldown({
                      kind: "baseline_variant_detail",
                      baselineRef: bl.baselineRef,
                      variantRef: vr.variantRef,
                      slice: tab.id,
                    })
                  }
                  className={cn(
                    "rounded-[8px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors mr-tabular",
                    drilldown.slice === tab.id
                      ? "bg-mr-navy text-white font-semibold"
                      : "border border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:bg-white",
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {/* 1. Attempts: Full evaluation records (quantitative + qualitative + failed) */}
          {drilldown.slice === "attempts" ? (
            vr.attempts.length === 0 ? (
              <EmptyHintCard
                title="该变体尚无评估尝试记录"
                hint="如仅完成了前置实施（Run-only），可切至「实际实施」查看执行记录与产物。"
              />
            ) : (
              <div className="space-y-2.5" data-testid="p3-baseline-attempts-list">
                {vr.attempts.map((att) => {
                  const isFailed = att.status === "failed";
                  const isQualitative = !isFailed && (!att.metrics || att.metrics.length === 0);
                  return (
                    <article
                      key={att.evaluationAttemptRef}
                      data-testid={`p3-attempt-${att.evaluationAttemptRef}`}
                      className="rounded-[15px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="space-y-1 min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <h4 className="m-0 text-[14px] font-semibold text-mr-ink">
                              {att.attemptKey}
                            </h4>
                            <Badge tone={isFailed ? "blocker" : "committed"}>
                              {isFailed ? "评估失败" : "已执行"}
                            </Badge>
                            {isQualitative ? (
                              <Badge tone="neutral">定性核查 · 无数值指标</Badge>
                            ) : null}
                            {att.verdict ? (
                              <Badge tone={isFailed ? "caution" : "accent"}>{att.verdict}</Badge>
                            ) : null}
                          </div>
                          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                            {att.summary}
                          </p>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          {att.artifactReaderId ? (
                            <Button
                              size="sm"
                              variant="primary"
                              onClick={() => openReader(att.artifactReaderId!)}
                            >
                              阅读结果原件
                            </Button>
                          ) : null}
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              setDrilldown({
                                kind: "baseline_formal",
                                baselineRef: bl.baselineRef,
                                variantRef: vr.variantRef,
                                formalRef: att.formalRef,
                                label: att.attemptKey,
                              })
                            }
                          >
                            查看这趟产物
                          </Button>
                        </div>
                      </div>

                      {/* Exact metrics preview pills (verbatim trailing zeros; honest failed/truncation state) */}
                      {isFailed ? (
                        <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-1.5 text-[12px] text-mr-ink-muted">
                          评估未产出有效数值指标（<code className="font-mono">metrics = null</code>，绝不填 0 冒充）。
                        </div>
                      ) : att.metrics && att.metrics.length > 0 ? (
                        <div className="space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 px-3 py-2 text-[12px] font-mono mr-tabular">
                            {att.metrics.map((m) => (
                              <span
                                key={m.key}
                                className="inline-flex items-baseline gap-1 rounded-[7px] bg-white border border-mr-divider px-2 py-0.5"
                              >
                                <span className="text-mr-ink-muted">{m.key}</span>
                                <strong className="text-mr-ink font-semibold" data-metric-value={m.value_text}>
                                  {m.value_text}
                                </strong>
                              </span>
                            ))}
                          </div>
                          {att.metricsTruncated ? (
                            <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-caution-fg">
                              <span>
                                单条尝试预览展示核心 {att.metrics.length} / 共 {att.metricsTotal} 项指标（尾零已原样保留）
                              </span>
                              <button
                                type="button"
                                onClick={() =>
                                  setDrilldown({
                                    kind: "baseline_variant_detail",
                                    baselineRef: bl.baselineRef,
                                    variantRef: vr.variantRef,
                                    slice: "metrics",
                                  })
                                }
                                className="font-semibold text-mr-accent-fg-soft hover:underline cursor-pointer"
                              >
                                在「精确指标表」查看完整宽表 →
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                    </article>
                  );
                })}
              </div>
            )
          ) : null}

          {/* 2. Metrics: Dedicated cross-attempt quantitative comparison table (cap <= 64, verbatim trailing zeros) */}
          {drilldown.slice === "metrics" ? (
            metricRows.length === 0 ? (
              <EmptyHintCard
                title="该变体暂无定量数值指标"
                hint="纯定性核查或尚未完成定量评测的工作不会在此生成伪造数值；请切回「评估尝试」查看完整定性核查结论与原件。"
              />
            ) : (
              <div
                data-testid="p3-baseline-metrics-section"
                className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-0.5">
                    <h4 className="m-0 text-[14px] font-semibold text-mr-ink">
                      精确指标对照宽表（原样保留尾零，不按正负号主观着色）
                    </h4>
                    <p className="m-0 text-[12px] text-mr-ink-muted">
                      仅汇集已产出定量数值的评估结果（单条上限放宽至 64 项）；定性核查与失败记录请见「评估尝试」。
                    </p>
                  </div>
                </div>
                <ExactMetricsTable
                  rows={metricRows}
                  truncated={false}
                  totalRows={metricRows.length}
                  resultAssetHref={
                    vr.attempts.find((a) => a.artifactReaderId)?.artifactPath
                      ? `#${vr.attempts.find((a) => a.artifactReaderId)!.artifactPath}`
                      : null
                  }
                  onOpenLink={() => {
                    const firstArtifactReader = vr.attempts.find((a) => a.artifactReaderId)?.artifactReaderId;
                    if (firstArtifactReader) openReader(firstArtifactReader);
                  }}
                />
                {anyTruncated ? (
                  <p
                    role="note"
                    data-testid="p3-metrics-keys-truncated-note"
                    className="m-0 border-l-2 border-mr-caution-border pl-3 text-[12px] leading-[1.5] text-mr-caution-fg mr-tabular"
                  >
                    部分评估尝试总指标数共 {maxMetricsTotal} 项（已保留全部尾零）；点击上方「查看原始结果文件」可阅读或下载完整结果原件。
                  </p>
                ) : null}
              </div>
            )
          ) : null}

          {/* 3. Runs (including Run-only honest badge & research-formal lineage jump) */}
          {drilldown.slice === "runs" ? (
            <div className="space-y-2">
              {vr.runs.map((run) => (
                <article
                  key={run.variantRunRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2 shadow-mr-card"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-[13px] font-semibold text-mr-ink">
                        {run.runKey}
                      </span>
                      <Badge tone={run.status === "executed" ? "committed" : "blocker"}>
                        {run.status === "executed" ? "已执行" : "失败"}
                      </Badge>
                      {run.runOnly ? (
                        <Badge tone="pending">仅实施 · 尚未关联评估（Run-only）</Badge>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {run.readerId ? (
                        <Button size="sm" variant="primary" onClick={() => openReader(run.readerId!)}>
                          阅读实施记录
                        </Button>
                      ) : null}
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`formal-lineage-${run.variantRunRef}`}
                        onClick={() =>
                          setDrilldown({
                            kind: "baseline_formal",
                            baselineRef: bl.baselineRef,
                            variantRef: vr.variantRef,
                            formalRef: run.formalRef,
                            label: run.runKey,
                          })
                        }
                      >
                        查看这趟产物血缘
                      </Button>
                    </div>
                  </div>
                  <p className="m-0 text-[13px] text-mr-ink-secondary">{run.summary}</p>
                </article>
              ))}
            </div>
          ) : null}

          {/* 4. Evaluation Protocols (explicitly marked as standards/rubrics, not scores) */}
          {drilldown.slice === "evaluations" ? (
            <div className="space-y-2">
              <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2 text-[12px] text-mr-ink-secondary">
                此处展示该变体绑定的「评测标准与必报口径」（不含具体跑分成绩；具体评测结果请看「评估尝试」与「精确指标表」）。
              </div>
              {vr.evaluations.map((ev) => (
                <article
                  key={ev.evaluationRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 space-y-1.5 shadow-mr-card"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <h4 className="m-0 text-[14px] font-semibold text-mr-ink">{ev.name}</h4>
                    {ev.qualitativeOnly ? (
                      <Badge tone="neutral">纯定性核查标准 · 无数值指标</Badge>
                    ) : null}
                  </div>
                  <p className="m-0 text-[13px] text-mr-ink-secondary">{ev.protocolSummary}</p>
                  {ev.requiredMetricKeys.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <span className="text-[12px] text-mr-ink-muted">必报指标：</span>
                      {ev.requiredMetricKeys.map((k) => (
                        <Badge key={k} tone="neutral" className="font-mono">
                          {k}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          ) : null}

          {/* 5. Artifacts (with both Read + direct Download original buttons!) */}
          {drilldown.slice === "artifacts" ? (
            <div className="space-y-2" data-testid="p3-baseline-artifacts-list">
              {vr.artifacts.map((art) => (
                <article
                  key={art.roleRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 flex flex-wrap items-center justify-between gap-3 shadow-mr-card"
                >
                  <div className="space-y-1 min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone="accent">{ROLE_LABELS[art.role] ?? art.role}</Badge>
                      <span className="font-mono text-[13px] font-semibold text-mr-ink">
                        {art.displayName}
                      </span>
                    </div>
                    <p className="m-0 text-[13px] text-mr-ink-secondary">{art.summary}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    <Button size="sm" variant="primary" onClick={() => openReader(art.readerId)}>
                      阅读原件
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      data-testid={`p3-download-artifact-${art.roleRef}`}
                      onClick={() =>
                        onToast(`已触发产物原件下载：${art.displayName}（/api/v1/research-content/download）`)
                      }
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>下载原件</span>
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => openCustodyAt(art.versionRef)}
                    >
                      版本保管
                    </Button>
                  </div>
                </article>
              ))}
            </div>
          ) : null}
        </div>
      );
    }

    if (drilldown?.kind === "baseline_formal") {
      const bl = data.baselines.find((b) => b.baselineRef === drilldown.baselineRef);
      const vr = bl?.variants.find((v) => v.variantRef === drilldown.variantRef);
      if (!bl || !vr) return null;
      return (
        <div className="space-y-2.5" data-testid="p3-baseline-formal">
          <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2 text-[12px] text-mr-ink-secondary">
            已解析 <code className="font-mono text-mr-ink">{drilldown.formalRef}</code> 的正式产物血缘（去重展示该趟工作的代码、配置、数据与结果原件）：
          </div>
          {vr.artifacts.map((art) => (
            <article
              key={art.roleRef}
              className="rounded-[14px] border border-mr-border bg-white p-4 flex flex-wrap items-center justify-between gap-3 shadow-mr-card"
            >
              <div className="space-y-1 min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone="accent">{ROLE_LABELS[art.role] ?? art.role}</Badge>
                  <span className="font-mono text-[13px] font-semibold text-mr-ink">
                    {art.displayName}
                  </span>
                </div>
                <p className="m-0 text-[13px] text-mr-ink-secondary">{art.summary}</p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <Button size="sm" variant="primary" onClick={() => openReader(art.readerId)}>
                  阅读原件
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    onToast(`已触发产物原件下载：${art.displayName}（/api/v1/research-content/download）`)
                  }
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>下载原件</span>
                </Button>
              </div>
            </article>
          ))}
        </div>
      );
    }

    if (drilldown?.kind === "resource") {
      const pool = drilldown.resourceKind === "dataset" ? data.datasets : data.environments;
      const item = pool.find((x) => x.ref === drilldown.ref);
      if (!item) return null;
      return (
        <div className="space-y-3" data-testid="p3-resource-drilldown">
          <div className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{item.name}</h3>
                  {item.custody ? (
                    <Badge tone={item.custody === "linked_local" ? "pending" : "neutral"}>
                      {describeCustodyShort(item.custody)}
                    </Badge>
                  ) : (
                    <Badge tone="neutral">物理 / 非数字环境</Badge>
                  )}
                </div>
                <p className="m-0 text-[13px] text-mr-ink-secondary">{item.meaning}</p>
              </div>
              {item.readerId ? (
                <Button size="sm" variant="primary" onClick={() => openReader(item.readerId!)}>
                  {item.kind === "environment" ? "阅读环境说明/材料" : "浏览目录或原文"}
                </Button>
              ) : null}
            </div>

            {/* Honest parent source disclosure when declared sourceCount > visibleSources.length */}
            {item.sourceCount > 0 ? (
              <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px] text-mr-ink-secondary space-y-1">
                <div>
                  上游声明来源：共{" "}
                  <strong className="font-mono text-mr-ink">{item.sourceCount}</strong> 项
                  {item.sourceCount > item.visibleSources.length
                    ? `（当前项目内可见 ${item.visibleSources.length} 项，其余来自跨项目上游快照）`
                    : ""}
                </div>
                {item.visibleSources.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {item.visibleSources.map((src) => {
                      const canJump = pool.some((candidate) => candidate.ref === src.ref);
                      return canJump ? (
                        <button
                          key={src.ref}
                          type="button"
                          data-testid={`p3-jump-source-${src.ref}`}
                          onClick={() =>
                            setDrilldown({
                              kind: "resource",
                              resourceKind: item.kind,
                              ref: src.ref,
                              section: "selections",
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-full border border-mr-accent-border bg-white px-2.5 py-0.5 text-[12px] font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft transition-colors cursor-pointer"
                        >
                          <span>{src.label}</span>
                          <ArrowRight className="h-3 w-3" aria-hidden="true" />
                        </button>
                      ) : (
                        <Badge key={src.ref} tone="neutral">
                          {src.label}
                        </Badge>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-1.5 border-t border-mr-divider pt-2.5">
              {(
                [
                  { id: "selections", label: `材料选区 (${item.selections.length})` },
                  { id: "references", label: `用途与研究关联 (${item.references.length})` },
                  { id: "derived", label: `派生快照 (${item.derived.length})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() =>
                    setDrilldown({
                      kind: "resource",
                      resourceKind: item.kind,
                      ref: item.ref,
                      section: tab.id,
                    })
                  }
                  className={cn(
                    "rounded-[8px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors mr-tabular",
                    drilldown.section === tab.id
                      ? "bg-mr-navy text-white font-semibold"
                      : "border border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:bg-white",
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {drilldown.section === "selections" ? (
            item.selections.length === 0 ? (
              <EmptyHintCard
                title={item.custody === null ? "物理环境未绑定数字文件选区" : "暂无细粒度材料选区"}
                hint="物理设备或线下场地环境以「位置与来源」「能力与已知使用条件」及「用途与研究关联」为主要依据。"
              />
            ) : (
              item.selections.map((sel) => {
                const targetContent = data.contents[sel.readerId];
                const isDirSelection = targetContent?.kind === "directory";
                return (
                  <article
                    key={sel.selectionRef}
                    className="rounded-[14px] border border-mr-border bg-white p-4 flex flex-wrap items-center justify-between gap-3 shadow-mr-card"
                  >
                    <div className="space-y-0.5 min-w-0 flex-1">
                      <div className="font-mono text-[13px] font-semibold text-mr-ink">
                        {sel.path ?? "整个快照根目录"}
                      </div>
                      <p className="m-0 text-[13px] text-mr-ink-secondary">{sel.summary}</p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      <Button size="sm" variant="primary" onClick={() => openReader(sel.readerId)}>
                        打开浏览
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`p3-download-resource-sel-${sel.selectionRef}`}
                        onClick={() =>
                          onToast(
                            isDirSelection
                              ? `已触发目录无压缩 ZIP64 打包下载：${sel.path ?? item.semanticKey}.zip（/api/v1/research-content/download）`
                              : `已触发原件下载：${sel.path ?? item.semanticKey}（/api/v1/research-content/download）`,
                          )
                        }
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{isDirSelection ? "打包下载 ZIP" : "下载原件"}</span>
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => openCustodyAt(sel.versionRef)}>
                        版本保管
                      </Button>
                    </div>
                  </article>
                );
              })
            )
          ) : null}

          {drilldown.section === "references" ? (
            item.references.length === 0 ? (
              <EmptyHintCard title="尚无研究引用记录" hint="当工作项或问题正式引用该资源后，此处会记录具体用途与来源。" />
            ) : (
              item.references.map((refRow) => (
                <article
                  key={refRow.referenceRef}
                  className="rounded-[14px] border border-mr-border bg-white p-4 space-y-1.5 shadow-mr-card"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                      <Badge tone="accent">问题 {refRow.questionRef}</Badge>
                      <Badge tone="neutral" className="font-mono">
                        工作 {refRow.researchRef}
                      </Badge>
                      <span className="text-mr-ink-muted">{refRow.acceptedAt}</span>
                    </div>
                    {refRow.readerId ? (
                      <Button size="sm" variant="outline" onClick={() => openReader(refRow.readerId!)}>
                        查看关联研究记录
                      </Button>
                    ) : null}
                  </div>
                  <div className="text-[13px] font-medium text-mr-ink">用途：{refRow.purpose}</div>
                  {refRow.notes ? (
                    <p className="m-0 text-[12px] text-mr-ink-secondary">{refRow.notes}</p>
                  ) : null}
                </article>
              ))
            )
          ) : null}

          {drilldown.section === "derived" ? (
            item.derived.length === 0 ? (
              <EmptyHintCard title="暂无由此派生的下游快照" hint="基于该资源加工出的新数据集或环境快照会挂接在此。" />
            ) : (
              item.derived.map((drv) => {
                const canJump = pool.some((candidate) => candidate.ref === drv.ref);
                return (
                  <article
                    key={drv.ref}
                    className="rounded-[14px] border border-mr-border bg-white p-4 flex flex-wrap items-center justify-between gap-3 shadow-mr-card"
                  >
                    <div className="space-y-0.5 min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[14px] font-semibold text-mr-ink">{drv.label}</span>
                        <Badge tone="neutral" className="font-mono">
                          {drv.semanticKey}
                        </Badge>
                      </div>
                      <p className="m-0 text-[13px] text-mr-ink-secondary">{drv.summary}</p>
                    </div>
                    {canJump ? (
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`p3-jump-derived-${drv.ref}`}
                        onClick={() =>
                          setDrilldown({
                            kind: "resource",
                            resourceKind: item.kind,
                            ref: drv.ref,
                            section: "selections",
                          })
                        }
                      >
                        <span>进入此快照</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    ) : (
                      <Badge tone="neutral">归档记录</Badge>
                    )}
                  </article>
                );
              })
            )
          ) : null}
        </div>
      );
    }

    if (drilldown?.kind === "guidance_treatments") {
      const item = data.humanItems.find(
        (x) => x.kind === "HumanGuidance" && x.constraintRef === drilldown.constraintRef,
      );
      if (!item || item.kind !== "HumanGuidance") return null;
      return (
        <div className="space-y-2.5" data-testid="p3-guidance-treatments">
          <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-1.5 shadow-mr-card">
            <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{item.title}</h3>
            <p className="m-0 text-[13px] text-mr-ink-secondary">{item.summary}</p>
          </div>
          {item.treatments.map((tr) => (
            <article
              key={tr.treatmentRef}
              className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2 shadow-mr-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone="committed">
                    {tr.disposition === "applied"
                      ? "已采纳"
                      : tr.disposition === "considered"
                        ? "已考虑"
                        : "暂缓处理"}
                  </Badge>
                  <Badge tone="accent">处理来源：{tr.rootKind}</Badge>
                  {tr.goalImpact === "requires_evolution" ? (
                    <Badge tone="caution">提出目标演化（仅评估，未改目标）</Badge>
                  ) : null}
                  <span className="text-[12px] text-mr-ink-muted">{tr.createdAt}</span>
                </div>
                <Button size="sm" variant="primary" onClick={() => openReader(tr.readerId)}>
                  阅读完整处理记录
                </Button>
              </div>
              <p className="m-0 text-[13px] leading-[1.6] text-mr-ink">{tr.summary}</p>
            </article>
          ))}
        </div>
      );
    }

    if (drilldown?.kind === "request_responses") {
      const item = data.humanItems.find(
        (x) => x.kind === "HumanRequest" && x.requestRef === drilldown.requestRef,
      );
      if (!item || item.kind !== "HumanRequest") return null;
      return (
        <div className="space-y-2.5" data-testid="p3-request-responses">
          <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-1.5 shadow-mr-card">
            <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{item.title}</h3>
            <p className="m-0 text-[13px] text-mr-ink-secondary">{item.summary}</p>
          </div>
          {item.responses.map((resp) => (
            <article
              key={resp.responseRef}
              className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2 shadow-mr-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Badge tone="committed">
                    {resp.decision === "provided"
                      ? "已提供答复"
                      : resp.decision === "declined"
                        ? "已拒绝"
                        : "暂缓"}
                  </Badge>
                  <span className="text-[12px] text-mr-ink-muted">{resp.decidedAt}</span>
                </div>
                <Button size="sm" variant="primary" onClick={() => openReader(resp.readerId)}>
                  阅读答复原文
                </Button>
              </div>
              <p className="m-0 text-[13px] text-mr-ink">{resp.summary}</p>
              {resp.uploads && resp.uploads.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 pt-1.5 border-t border-mr-divider text-[12px]">
                  <span className="text-mr-ink-muted">随附上传文件：</span>
                  {resp.uploads.map((u) => (
                    <div
                      key={u.path}
                      className="inline-flex items-center gap-1 rounded-[8px] border border-mr-border bg-mr-surface-subtle px-2 py-0.5"
                    >
                      <button
                        type="button"
                        onClick={() => openReader(u.readerId)}
                        className="inline-flex items-center gap-1 font-mono text-mr-accent-fg-soft hover:underline cursor-pointer"
                      >
                        <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>
                          {u.path} ({u.sizeLabel})
                        </span>
                      </button>
                      <span aria-hidden="true" className="text-mr-divider">|</span>
                      <button
                        type="button"
                        onClick={() =>
                          onToast(`已触发答复附件下载：${u.path}（/api/v1/research-content/download）`)
                        }
                        className="inline-flex items-center gap-0.5 text-mr-ink-secondary hover:text-mr-ink cursor-pointer"
                      >
                        <Download className="h-3 w-3" aria-hidden="true" />
                        <span>下载</span>
                      </button>
                    </div>
                  ))}
                </div>
              ) : null}
            </article>
          ))}
        </div>
      );
    }

    if (drilldown?.kind === "question_cycles") {
      const q = data.questions.find((x) => x.questionRef === drilldown.questionRef);
      if (!q) return null;
      return (
        <div className="space-y-3" data-testid="p3-question-cycles">
          <div className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={q.status === "pruned" ? "cancelled" : "committed"}>
                    {q.status === "pruned" ? "已移出（历史留档）" : "已保留"}
                  </Badge>
                  <Badge tone={q.summarySource === "reasoning" ? "committed" : "neutral"}>
                    {q.summarySource === "reasoning" ? "摘要来源：研究判断" : "摘要来源：问题目标"}
                  </Badge>
                </div>
                <h3 className="m-0 text-[15px] font-semibold text-mr-ink">{q.title}</h3>
                <p className="m-0 text-[13px] text-mr-ink-secondary">{q.summary}</p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                <Button size="sm" variant="primary" onClick={() => openReader(q.readerId)}>
                  阅读问题原文
                </Button>
                {q.creationBasisReaderId ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => openReader(q.creationBasisReaderId!)}
                  >
                    阅读创建依据
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => onJumpToQuestionTree(q.questionRef)}
                >
                  <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>在问题树中定位</span>
                </Button>
              </div>
            </div>
          </div>

          {q.cycles.length === 0 ? (
            <EmptyHintCard
              title="该问题尚无已归档轮次阶段原件"
              hint="可阅读上方「问题原文」，或在「问题树」中查看该节点的当前状态与父子关系。"
            />
          ) : (
            q.cycles.map((cyc) => (
              <section
                key={cyc.cycleRef}
                className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="accent">{cyc.label}</Badge>
                    <span className="text-[13px] font-semibold text-mr-ink">{cyc.cycleFocus}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-mr-ink-muted mr-tabular">
                    <span>已交付 {cyc.targetCounts.committed}</span>
                    {cyc.targetCounts.running > 0 ? (
                      <span>· 运行中 {cyc.targetCounts.running}</span>
                    ) : null}
                    {cyc.targetCounts.semantic_barrier > 0 ? (
                      <span>· 科学障碍 {cyc.targetCounts.semantic_barrier}</span>
                    ) : null}
                  </div>
                </div>
                <p className="m-0 text-[13px] text-mr-ink-secondary">{cyc.summary}</p>

                <div className="space-y-1.5 pt-1 border-t border-mr-divider">
                  {cyc.stages.map((st) => {
                    const meta = STAGE_META[st.stage];
                    return (
                      <div
                        key={st.ref}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-[11px] border border-mr-divider bg-mr-surface-subtle/50 px-3 py-2"
                      >
                        <div className="space-y-0.5 min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                            <Badge tone={meta.tone}>{meta.label}</Badge>
                            <span className="font-semibold text-mr-ink">{st.disposition}</span>
                          </div>
                          <p className="m-0 text-[12.5px] text-mr-ink-secondary">{st.summary}</p>
                        </div>
                        {st.readerId ? (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => openReader(st.readerId!)}
                          >
                            阅读阶段原件
                          </Button>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              </section>
            ))
          )}
        </div>
      );
    }

    /* 2. TOP-LEVEL LIST VIEWS BY ENTRY */
    if (entry === "literature") {
      if (literatureMode === "snapshots") {
        const slice = filteredSnapshots.slice(pageStart, pageEnd);
        if (slice.length === 0) {
          return (
            <EmptyHintCard
              title={activeQuery ? "没有匹配的 DeepFetch 综述快照" : "尚无 DeepFetch 深检索综述快照"}
              hint={
                activeQuery
                  ? "请尝试更换关键词（支持双引号精确短语），或切换回「单篇文献」视角。"
                  : "开启 DeepFetch 文献深检索后，系统会自动汇总生成综述快照。"
              }
            />
          );
        }
        return (
          <div className="space-y-2.5" data-testid="p3-literature-snapshots-list">
            {slice.map((snap) => (
              <LiteratureSnapshotCard
                key={snap.snapshotRef}
                snapshot={snap}
                onRead={() => openReader(snap.readerId)}
                onDiscuss={() => onDiscussInCompanion(snap.snapshotRef, snap.name)}
              />
            ))}
          </div>
        );
      }

      const slice = filteredPapers.slice(pageStart, pageEnd);
      if (slice.length === 0) {
        return (
          <EmptyHintCard
            title={activeQuery ? "没有找到匹配的文献" : P3_ENTRY_META.literature.emptyTitle}
            hint={
              activeQuery
                ? "请尝试缩短关键词或用英文缩写/DOI 精确短语查找（词法匹配非语义联想）。"
                : P3_ENTRY_META.literature.emptyHint
            }
          />
        );
      }
      return (
        <div className="space-y-2.5" data-testid="p3-literature-papers-list">
          {slice.map((paper) => (
            <LiteraturePaperCard
              key={paper.paperId}
              paper={paper}
              onOpenSection={(section) =>
                setDrilldown({ kind: "paper", paperId: paper.paperId, section })
              }
              onDownloadOriginal={() => {
                if (paper.selections.length === 1) {
                  onToast(
                    `已触发原文原件下载：${paper.selections[0].path}（/api/v1/research-content/download）`,
                  );
                } else {
                  setDrilldown({ kind: "paper", paperId: paper.paperId, section: "selections" });
                }
              }}
              onReadDeepfetch={(readerId) => openReader(readerId)}
              onDiscuss={() =>
                onDiscussInCompanion(`${paper.title} (${paper.paperId})`, paper.title)
              }
            />
          ))}
        </div>
      );
    }

    if (entry === "baselines") {
      const slice = filteredBaselines.slice(pageStart, pageEnd);
      if (slice.length === 0) {
        return (
          <EmptyHintCard
            title={activeQuery ? "没有找到匹配的研究方法" : P3_ENTRY_META.baselines.emptyTitle}
            hint={activeQuery ? "试试方法关键词、指标名或消融名称。" : P3_ENTRY_META.baselines.emptyHint}
          />
        );
      }
      return (
        <div className="space-y-2.5" data-testid="p3-baselines-list">
          {slice.map(({ item, hits, totalHits }) => (
            <BaselineCard
              key={item.baselineRef}
              item={item}
              matchedHits={hits}
              totalMatchedHits={totalHits}
              onOpenVariants={() =>
                setDrilldown({ kind: "baseline_variants", baselineRef: item.baselineRef })
              }
              onOpenFirstVariant={(variant: PreviewBaselineVariant) =>
                setDrilldown({
                  kind: "baseline_variant_detail",
                  baselineRef: item.baselineRef,
                  variantRef: variant.variantRef,
                  slice: "attempts",
                })
              }
              onOpenReader={openReader}
              onDiscuss={() =>
                onDiscussInCompanion(`${item.methodKey}@${item.methodVersion}`, item.name)
              }
            />
          ))}
        </div>
      );
    }

    if (entry === "datasets" || entry === "environments") {
      const list = entry === "datasets" ? filteredDatasets : filteredEnvironments;
      const slice = list.slice(pageStart, pageEnd);
      if (slice.length === 0) {
        return (
          <EmptyHintCard
            title={activeQuery ? "没有找到匹配的资源快照" : P3_ENTRY_META[entry].emptyTitle}
            hint={activeQuery ? "试试名称、路径或设备关键词。" : P3_ENTRY_META[entry].emptyHint}
          />
        );
      }
      return (
        <div className="space-y-2.5" data-testid={`p3-${entry}-list`}>
          {slice.map((res) => (
            <ResourceSnapshotCard
              key={res.ref}
              item={res}
              onRead={res.readerId ? () => openReader(res.readerId!) : undefined}
              onOpenDrawer={(section) =>
                setDrilldown({ kind: "resource", resourceKind: res.kind, ref: res.ref, section })
              }
              onOpenCustody={res.versionRef ? () => openCustodyAt(res.versionRef) : undefined}
              onDiscuss={() => onDiscussInCompanion(`${res.name} (${res.ref})`, res.name)}
            />
          ))}
        </div>
      );
    }

    if (entry === "human") {
      const slice = filteredHumanItems.slice(pageStart, pageEnd);
      return (
        <div className="space-y-3.5" data-testid="p3-human-view">
          {/* 3A: Work Materials Visibility Manager — stays visible across pagination! */}
          <section
            aria-label="已登记工作材料与可见性管理"
            data-testid="p3-work-materials-section"
            className="rounded-[16px] border border-mr-border bg-white p-4 space-y-2.5 shadow-mr-card"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                    已登记工作材料与可见性管理
                  </h3>
                  <Badge tone="neutral" className="mr-tabular">
                    {data.workMaterials.length} 项
                  </Badge>
                </div>
                <p className="m-0 text-[12px] text-mr-ink-muted">
                  一键切换对研究团队是否可见（M1/M2 编号永久固定不漂移）；读取记录不代表理解或研究采用。
                </p>
              </div>
              <Button
                size="sm"
                variant="primary"
                data-testid="p3-human-send-guidance-btn"
                onClick={onOpenSteeringInCompanion}
              >
                <Compass className="h-3.5 w-3.5" aria-hidden="true" />
                <span>发送新指导或材料 →</span>
              </Button>
            </div>

            {data.workMaterials.length === 0 ? (
              <p className="m-0 text-[13px] text-mr-ink-muted">
                当前项目尚未登记工作材料；点击右上角按钮可通过右侧面板上传文件或挂载服务器路径。
              </p>
            ) : (
              <div className="space-y-2">
                {data.workMaterials.map((mat) => (
                  <WorkMaterialRow
                    key={mat.referenceRef}
                    item={mat}
                    onToggleVisibility={() => onToggleWorkMaterialVisibility(mat.referenceRef)}
                    onRead={mat.readerId ? () => openReader(mat.readerId!) : undefined}
                    onDiscuss={() =>
                      onDiscussInCompanion(`${mat.alias} · ${mat.displayName}`, mat.displayName)
                    }
                  />
                ))}
              </div>
            )}
          </section>

          {/* Historical Guidance & Human Requests Archive */}
          <section className="space-y-2.5" aria-label="历史指导与协作求助档案">
            <div className="px-1 text-[13px] font-semibold text-mr-ink-secondary">
              历史正式指导与协作求助档案（{filteredHumanItems.length}）
            </div>
            {slice.length === 0 ? (
              <EmptyHintCard
                title={activeQuery ? "没有匹配的历史指导或求助记录" : "尚无历史正式指导或协作求助"}
                hint="你通过右侧「指导与材料」下发的每一条正式指导与协作答复，都会在此长期留档。"
              />
            ) : (
              slice.map((item) => (
                <HumanArchiveCard
                  key={item.ref}
                  item={item}
                  onRead={() => openReader(item.readerId)}
                  onDrilldown={() =>
                    item.kind === "HumanGuidance"
                      ? setDrilldown({ kind: "guidance_treatments", constraintRef: item.constraintRef })
                      : setDrilldown({ kind: "request_responses", requestRef: item.requestRef })
                  }
                  onDiscuss={() => onDiscussInCompanion(item.ref, item.title)}
                />
              ))
            )}
          </section>
        </div>
      );
    }

    // entry === "questions" (2A: 问题档案 — cross-cycle 7-layer lexical archive + P2 jump)
    const slice = filteredQuestions.slice(pageStart, pageEnd);
    if (slice.length === 0) {
      return (
        <EmptyHintCard
          title={activeQuery ? "未在 7 层历史原件中检索到匹配问题" : P3_ENTRY_META.questions.emptyTitle}
          hint={
            activeQuery
              ? "尝试更换关键词（如指标值、方法名、阶段结论词）。"
              : P3_ENTRY_META.questions.emptyHint
          }
        />
      );
    }
    return (
      <div className="space-y-2.5" data-testid="p3-questions-archive-list">
        {slice.map(({ item, hits, totalHits }) => (
          <QuestionArchiveCard
            key={item.questionRef}
            item={item}
            matchedHits={hits}
            totalMatchedHits={totalHits}
            onReadOriginal={() => openReader(item.readerId)}
            onReadCreationBasis={
              item.creationBasisReaderId ? () => openReader(item.creationBasisReaderId!) : undefined
            }
            onOpenCycles={() =>
              setDrilldown({ kind: "question_cycles", questionRef: item.questionRef })
            }
            onOpenHitReader={openReader}
            onJumpToTree={() => onJumpToQuestionTree(item.questionRef)}
            onDiscuss={() =>
              onDiscussInCompanion(`${item.title} (${item.questionRef})`, item.title)
            }
          />
        ))}
      </div>
    );
  };

  return (
    <div
      ref={stageRef}
      data-testid="p3-research-library-view"
      className="relative flex flex-1 min-h-0 flex-col gap-2.5 overflow-hidden"
    >
      {/* ── 1. Compact Header + 6 Entry Tabs (2A Order) + Lexical Search ── */}
      <header className="shrink-0 rounded-[16px] border border-mr-border bg-white px-4 py-2.5 shadow-mr-card space-y-2.5">
        {/* Top Row: Title + Quest Scope + Corner Advanced Custody Button (4A) */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="inline-flex items-center gap-1.5 text-[15px] font-semibold text-mr-ink shrink-0">
              <BookOpen className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <span>研究资料</span>
            </span>
            <Badge tone="neutral" className="max-w-[340px] truncate">
              当前项目内隔离 · {data.questTitle}
            </Badge>
          </div>

          <Button
            variant="outline"
            size="sm"
            data-testid="p3-open-custody-btn"
            onClick={() => openCustodyAt(null)}
            className="shrink-0"
          >
            <Archive className="h-3.5 w-3.5" aria-hidden="true" />
            <span>底层资产保管（高级）· {data.custodyAssets.length}</span>
          </Button>
        </div>

        {/* Row 2: 6 Entry Tabs (2A Order) + Entry-specific Quick Toggle */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div
            role="tablist"
            aria-label="研究资料六大入口"
            className="flex flex-wrap items-center gap-1"
          >
            {P3_ENTRY_ORDER.map((key) => {
              const Icon = ENTRY_ICONS[key];
              const active = entry === key;
              return (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  data-testid={`p3-tab-${key}`}
                  onClick={() => switchEntry(key)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[10px] px-2.5 py-1.5 text-[13px] font-medium cursor-pointer transition-colors whitespace-nowrap mr-tabular",
                    active
                      ? "bg-mr-navy text-white font-semibold shadow-xs"
                      : "border border-mr-border bg-mr-surface-subtle/70 text-mr-ink-secondary hover:bg-white hover:text-mr-ink",
                  )}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{P3_ENTRY_META[key].label}</span>
                  <span
                    className={cn(
                      "rounded-full px-1.5 py-0 font-mono text-[12px]",
                      active ? "bg-white/18 text-white" : "bg-white text-mr-ink-muted",
                    )}
                  >
                    {entryCounts[key]}
                  </span>
                </button>
              );
            })}
          </div>

          {/* 5A: Literature Dual Mode Switcher */}
          {entry === "literature" && !drilldown ? (
            <div
              role="group"
              aria-label="文献视角切换"
              className="inline-flex rounded-[9px] border border-mr-border bg-mr-surface-muted/80 p-0.5 text-[12px] shrink-0"
            >
              <button
                type="button"
                data-testid="p3-lit-mode-papers"
                aria-pressed={literatureMode === "papers"}
                onClick={() => {
                  setLiteratureMode("papers");
                  setPagesByEntry((prev) => ({ ...prev, literature: 0 }));
                }}
                className={cn(
                  "rounded-[7px] px-2.5 py-1 font-medium cursor-pointer transition-colors",
                  literatureMode === "papers"
                    ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                单篇文献 ({data.papers.length})
              </button>
              <button
                type="button"
                data-testid="p3-lit-mode-snapshots"
                aria-pressed={literatureMode === "snapshots"}
                onClick={() => {
                  setLiteratureMode("snapshots");
                  setPagesByEntry((prev) => ({ ...prev, literature: 0 }));
                }}
                className={cn(
                  "rounded-[7px] px-2.5 py-1 font-medium cursor-pointer transition-colors",
                  literatureMode === "snapshots"
                    ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                深检索综述 ({data.snapshots.length})
              </button>
            </div>
          ) : null}
        </div>

        {/* Row 3: Purpose + Honest Lexical Search Bar */}
        <div className="space-y-1.5">
          <form onSubmit={handleSubmitSearch} className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[240px]">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                aria-hidden="true"
              />
              <Input
                value={queryDraft}
                onChange={(e) => setQueryDraft(e.target.value)}
                aria-label="在当前入口进行词法搜索"
                data-testid="p3-search-input"
                placeholder={`在「${P3_ENTRY_META[entry].label}」中输入关键词或 "精确短语" 查找…`}
                className="h-9 pl-9 pr-8 text-[13px] bg-mr-surface-subtle/60"
              />
              {queryDraft ? (
                <button
                  type="button"
                  aria-label="清空搜索词"
                  onClick={clearSearch}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-mr-ink-muted hover:text-mr-ink cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              ) : null}
            </div>
            <Button type="submit" variant="primary" size="sm" data-testid="p3-search-submit">
              查找
            </Button>
          </form>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
            <span>{P3_ENTRY_META[entry].shortDesc}</span>
            <span className="shrink-0">
              词法关键词匹配（非语义联想）· 支持 <code className="font-mono">&quot;精确短语&quot;</code> 与中英混排
            </span>
          </div>
        </div>
      </header>

      {/* ── 2. Drilldown Breadcrumb (when inside nested slice) ── */}
      {renderDrilldownBreadcrumb()}

      {/* ── 3. Main Stage: List + Reader (1A: Wide Overlay by default, optional Side-by-Side on wide stage) ── */}
      <div className="relative flex flex-1 min-h-0 gap-2.5 overflow-hidden">
        {/* Card List Column */}
        <div
          className={cn(
            "flex flex-col min-h-0 overflow-hidden",
            activeContent && effectiveReaderMode === "split"
              ? "w-[46%] shrink-0"
              : "flex-1 min-w-0",
          )}
        >
          <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll pr-0.5 pb-2 space-y-2.5">
            {renderListOrDrilldownBody()}
          </div>

          {/* Honest Pagination Footer (<= 25 per page, snapshot query_revision) */}
          {!drilldown && topListTotal > 0 ? (
            <nav
              aria-label="资料分页"
              data-testid="p3-pagination-bar"
              className="shrink-0 mt-1.5 flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-mr-border bg-white px-3.5 py-2 text-[12px] shadow-xs mr-tabular"
            >
              <span className="text-mr-ink-secondary">
                第 <strong className="font-mono text-mr-ink">{currentPageIndex + 1}</strong> 页 · 当前展示{" "}
                <strong className="font-mono text-mr-ink">
                  {pageStart + 1}–{Math.min(pageEnd, topListTotal)}
                </strong>{" "}
                / 共 <strong className="font-mono text-mr-ink">{topListTotal}</strong> 项（每页最多 25 条）
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!hasPrevPage}
                  data-testid="p3-page-prev"
                  onClick={() =>
                    setPagesByEntry((prev) => ({
                      ...prev,
                      [entry]: Math.max(0, currentPageIndex - 1),
                    }))
                  }
                >
                  上一页
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!hasNextPage}
                  data-testid="p3-page-next"
                  onClick={() =>
                    setPagesByEntry((prev) => ({
                      ...prev,
                      [entry]: currentPageIndex + 1,
                    }))
                  }
                >
                  下一页
                </Button>
              </div>
            </nav>
          ) : null}
        </div>

        {/* 1A Wide Reading Overlay OR Wide-Screen Side-by-Side Reader */}
        {activeContent ? (
          effectiveReaderMode === "split" ? (
            <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
              <ResearchContentReader
                content={activeContent}
                allContents={data.contents}
                layoutMode="split"
                canToggleSplit={canToggleSplit}
                onToggleLayoutMode={() => setReaderLayoutMode("overlay")}
                onNavigateContent={(id) => openReader(id)}
                onClose={() => setActiveContentId(null)}
                onDiscussInCompanion={onDiscussInCompanion}
                onOpenCustodyVersion={(verRef) => openCustodyAt(verRef)}
                onOpenGuidanceTreatments={(constraintRef) => {
                  setActiveContentId(null);
                  setEntry("human");
                  setDrilldown({ kind: "guidance_treatments", constraintRef });
                }}
                onDownload={(label, isZip) =>
                  onToast(
                    isZip
                      ? `已触发目录无压缩 ZIP64 打包下载：${label}.zip`
                      : `已触发原件下载：${label}`,
                  )
                }
                onToast={onToast}
              />
            </div>
          ) : (
            <div
              data-testid="p3-reader-overlay-shell"
              className="absolute inset-0 z-20 flex bg-[#F4F6FB]/75 pl-4 backdrop-blur-[2px]"
            >
              <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden shadow-[0_12px_36px_rgba(23,32,51,0.16)] rounded-[16px]">
                <ResearchContentReader
                  content={activeContent}
                  allContents={data.contents}
                  layoutMode="overlay"
                  canToggleSplit={canToggleSplit}
                  onToggleLayoutMode={() => setReaderLayoutMode("split")}
                  onNavigateContent={(id) => openReader(id)}
                  onClose={() => setActiveContentId(null)}
                  onDiscussInCompanion={onDiscussInCompanion}
                  onOpenCustodyVersion={(verRef) => openCustodyAt(verRef)}
                  onOpenGuidanceTreatments={(constraintRef) => {
                    setActiveContentId(null);
                    setEntry("human");
                    setDrilldown({ kind: "guidance_treatments", constraintRef });
                  }}
                  onDownload={(label, isZip) =>
                    onToast(
                      isZip
                        ? `已触发目录无压缩 ZIP64 打包下载：${label}.zip`
                        : `已触发原件下载：${label}`,
                    )
                  }
                  onToast={onToast}
                />
              </div>
            </div>
          )
        ) : null}
      </div>
    </div>
  );
}

/* ── Sub-Components: Tailored First-Hand Cards ── */

function EmptyHintCard({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="rounded-[16px] border border-dashed border-mr-border bg-white/85 px-6 py-8 text-center space-y-1.5">
      <div className="text-[14px] font-semibold text-mr-ink">{title}</div>
      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{hint}</p>
    </div>
  );
}

function FulltextBadge({ status }: { status: "obtained" | "abstract_only" | "missing" }) {
  if (status === "obtained") return <Badge tone="committed">已有全文</Badge>;
  if (status === "abstract_only") return <Badge tone="caution">仅摘要</Badge>;
  return <Badge tone="cancelled">暂无全文</Badge>;
}

function LiteraturePaperCard({
  paper,
  onOpenSection,
  onDownloadOriginal,
  onReadDeepfetch,
  onDiscuss,
}: {
  paper: PreviewLiteraturePaper;
  onOpenSection: (section: "selections" | "notes" | "judgments") => void;
  onDownloadOriginal: () => void;
  onReadDeepfetch: (readerId: string) => void;
  onDiscuss: () => void;
}) {
  const hasRegisteredOriginal = paper.selections.length > 0;
  const deepfetchRecord =
    paper.judgments.find((j) => j.sourceKind === "deepfetch_revision") ?? null;

  return (
    <article
      data-testid={`p3-paper-${paper.paperId}`}
      className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card hover:shadow-mr-card-hover transition-shadow"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-0.5 min-w-0 flex-1">
          <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
            {paper.title}
          </h4>
          <div className="text-[12px] font-mono text-mr-ink-muted truncate">{paper.source}</div>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <FulltextBadge status={paper.fulltextStatus} />
          <Badge tone="neutral" className="mr-tabular">
            引用问题 {paper.questionCount}
          </Badge>
        </div>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{paper.summary}</p>

      {/* Honest 3 real drawers + Download original / DeepFetch read button (zero fabricated top-level "阅读原文") */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant="primary"
            onClick={() => onOpenSection("judgments")}
          >
            采用与判断 ({paper.judgments.length})
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onOpenSection("notes")}>
            我方笔记 ({paper.notes.length})
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onOpenSection("selections")}>
            登记的原文文件 ({paper.selections.length})
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {hasRegisteredOriginal ? (
            <Button
              size="sm"
              variant="outline"
              data-testid={`p3-paper-download-${paper.paperId}`}
              onClick={onDownloadOriginal}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>下载原文</span>
            </Button>
          ) : deepfetchRecord && paper.fulltextStatus === "obtained" ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => onReadDeepfetch(deepfetchRecord.readerId)}
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              <span>读 DeepFetch 全文</span>
            </Button>
          ) : null}
          {paper.sourceUrl ? (
            <a
              href={paper.sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
              title="打开原文出版商 / DOI 来源链接"
              className="inline-flex h-8 items-center gap-1 rounded-[10px] px-2 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink transition-colors"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              <span>来源</span>
            </a>
          ) : null}
          <Button size="sm" variant="ghost" onClick={onDiscuss}>
            <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>带到助手</span>
          </Button>
        </div>
      </div>
    </article>
  );
}

function LiteratureSnapshotCard({
  snapshot,
  onRead,
  onDiscuss,
}: {
  snapshot: PreviewLiteratureSnapshot;
  onRead: () => void;
  onDiscuss: () => void;
}) {
  return (
    <article
      data-testid={`p3-snapshot-${snapshot.snapshotRef}`}
      className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-0.5 min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone="accent">DeepFetch 综述快照</Badge>
            <Badge tone="committed" className="mr-tabular">
              共 {snapshot.paperCount} 篇 · 全文 {snapshot.fulltextCount} 篇
            </Badge>
          </div>
          <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">
            {snapshot.name}
          </h4>
        </div>
        <span className="text-[12px] text-mr-ink-muted shrink-0">{snapshot.completion}</span>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{snapshot.summaryExcerpt}</p>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5 text-[12px]">
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="primary" onClick={onRead}>
            阅读综述原文（summary.md）
          </Button>
          <span className="text-mr-ink-muted font-mono">
            关联问题：{snapshot.questionRefs.join(" · ")}
          </span>
        </div>
        <Button size="sm" variant="ghost" onClick={onDiscuss}>
          <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>带到助手</span>
        </Button>
      </div>
    </article>
  );
}

function BaselineCard({
  item,
  matchedHits,
  totalMatchedHits,
  onOpenVariants,
  onOpenFirstVariant,
  onOpenReader,
  onDiscuss,
}: {
  item: PreviewBaselineItem;
  matchedHits: Array<{ level: string; ref: string; label: string; snippet: string; readerId?: string }>;
  totalMatchedHits: number;
  onOpenVariants: () => void;
  onOpenFirstVariant: (variant: PreviewBaselineVariant) => void;
  onOpenReader: (contentId: string) => void;
  onDiscuss: () => void;
}) {
  const firstVariant = item.variants[0];
  return (
    <article
      data-testid={`p3-baseline-${item.baselineRef}`}
      className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card hover:shadow-mr-card-hover transition-shadow"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-0.5 min-w-0 flex-1">
          <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">{item.name}</h4>
          <div className="font-mono text-[12px] text-mr-ink-muted">
            {item.methodKey}@{item.methodVersion}
          </div>
        </div>
        <Badge tone="accent" className="mr-tabular shrink-0">
          {item.variants.length} 个变体
        </Badge>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{item.summary}</p>

      {/* 7-layer lexical search hits (Top 3) */}
      {matchedHits.length > 0 ? (
        <div className="rounded-[12px] border border-mr-accent-border/70 bg-mr-accent-soft/30 p-3 space-y-1.5 text-[12px]">
          <div className="font-semibold text-mr-accent-fg-soft mr-tabular">
            跨层词法命中（展示前 {matchedHits.length} / 共 {totalMatchedHits} 条）
          </div>
          {matchedHits.map((hit) => (
            <div key={`${hit.level}-${hit.ref}`} className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <Badge tone="neutral" className="mr-1.5 py-0">
                  {LEVEL_LABELS[hit.level] ?? hit.level}
                </Badge>
                <span className="text-mr-ink">{hit.snippet}</span>
              </div>
              {hit.readerId ? (
                <button
                  type="button"
                  onClick={() => onOpenReader(hit.readerId!)}
                  className="text-mr-accent-fg-soft font-medium hover:underline shrink-0 cursor-pointer"
                >
                  读原文
                </button>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {firstVariant ? (
            <Button size="sm" variant="primary" onClick={() => onOpenFirstVariant(firstVariant)}>
              查看实施、精确指标与产物
            </Button>
          ) : null}
          <Button size="sm" variant="outline" onClick={onOpenVariants}>
            全部变体 ({item.variants.length})
          </Button>
        </div>
        <Button size="sm" variant="ghost" onClick={onDiscuss}>
          <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>带到助手</span>
        </Button>
      </div>
    </article>
  );
}

function ResourceSnapshotCard({
  item,
  onRead,
  onOpenDrawer,
  onOpenCustody,
  onDiscuss,
}: {
  item: PreviewResourceSnapshot;
  onRead?: () => void;
  onOpenDrawer: (section: "selections" | "references" | "derived") => void;
  onOpenCustody?: () => void;
  onDiscuss: () => void;
}) {
  const custodyShort = describeCustodyShort(item.custody);
  const isPhysicalNoFile = item.kind === "environment" && !onRead;

  return (
    <article
      data-testid={`p3-resource-${item.ref}`}
      className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card hover:shadow-mr-card-hover transition-shadow"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">{item.name}</h4>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {custodyShort ? (
            <Badge tone={item.custody === "linked_local" ? "pending" : "neutral"} className="gap-1">
              <HardDrive className="h-3 w-3" aria-hidden="true" />
              <span>{custodyShort}</span>
            </Badge>
          ) : (
            <Badge tone="neutral">物理 / 非数字环境</Badge>
          )}
        </div>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{item.meaning}</p>

      <div className="text-[12px] leading-[1.5] text-mr-ink-muted break-all">
        <span className="font-medium text-mr-ink-secondary">位置与来源：</span>
        <span className="font-mono">{item.source}</span>
      </div>

      {item.processing ? (
        <div className="text-[12.5px] leading-[1.55] text-mr-ink-secondary">
          <span className="font-medium text-mr-ink">加工过程：</span>
          <span>{item.processing}</span>
        </div>
      ) : null}

      {item.notes ? (
        <p className="m-0 text-[12.5px] leading-[1.55] text-mr-ink-secondary">{item.notes}</p>
      ) : null}

      {/* Route B 3-counts readout (honest about declared sourceCount vs visibleSources) */}
      <div
        data-testid="library-route-b-counts"
        className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-mr-ink-secondary mr-tabular"
      >
        <span>
          来源 <strong className="font-mono font-semibold text-mr-ink">{item.sourceCount}</strong>
          {item.sourceCount > item.visibleSources.length ? (
            <span className="text-mr-ink-muted">（本项目可见 {item.visibleSources.length}）</span>
          ) : null}
        </span>
        <span aria-hidden="true" className="text-mr-ink-muted">
          ·
        </span>
        <span>
          派生 <strong className="font-mono font-semibold text-mr-ink">{item.derivedCount}</strong>
        </span>
        <span aria-hidden="true" className="text-mr-ink-muted">
          ·
        </span>
        <span>
          引用 <strong className="font-mono font-semibold text-mr-ink">{item.referenceCount}</strong>
        </span>
      </div>

      {isPhysicalNoFile ? (
        <div className="flex items-start gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-2 text-[12px] text-mr-ink-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
          <span>纯物理设备或线下场地环境未附数字文件，可展开下方「能力与已知使用条件」及研究关联查看详情。</span>
        </div>
      ) : null}

      {/* Capabilities / Metadata Fold (clean business fields only — raw hashes stripped!) */}
      <div className="border-t border-mr-divider pt-2.5">
        <TechnicalDetailsFold
          label={item.kind === "environment" ? "能力与已知使用条件" : "元数据与技术标识"}
          leading={
            <div className="flex flex-wrap items-center gap-1">
              {onRead ? (
                <Button size="sm" variant="primary" onClick={onRead} className="mr-1">
                  {item.kind === "environment" ? "阅读环境说明" : "浏览目录或原文"}
                </Button>
              ) : null}
              <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("selections")}>
                材料选区 ({item.selections.length})
              </Button>
              <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("references")}>
                用途与关联 ({item.references.length})
              </Button>
              <Button size="sm" variant="ghost" onClick={() => onOpenDrawer("derived")}>
                派生快照 ({item.derivedCount})
              </Button>
              <Button size="sm" variant="ghost" onClick={onDiscuss}>
                <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>带到助手</span>
              </Button>
              {onOpenCustody ? (
                <Button size="sm" variant="ghost" onClick={onOpenCustody}>
                  版本保管
                </Button>
              ) : null}
            </div>
          }
          fields={[
            { label: "语义标识", value: item.semanticKey },
            { label: "快照编号", value: item.ref },
            { label: "托管方式", value: custodyShort || "物理 / 非数字环境" },
          ]}
          payload={item.metadata}
        />
      </div>
    </article>
  );
}

function WorkMaterialRow({
  item,
  onToggleVisibility,
  onRead,
  onDiscuss,
}: {
  item: PreviewWorkMaterialItem;
  onToggleVisibility: () => void;
  onRead?: () => void;
  onDiscuss: () => void;
}) {
  return (
    <div
      data-testid={`p3-work-material-${item.alias}`}
      className={cn(
        "rounded-[12px] border px-3.5 py-2.5 text-[12px] space-y-1.5 transition-colors",
        item.visibleToAgents
          ? "border-mr-divider bg-mr-surface-subtle/35"
          : "border-dashed border-mr-border-strong bg-mr-surface-subtle/85",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          <Badge tone="accent" className="font-mono font-semibold">
            {item.alias}
          </Badge>
          {item.kind === "directory" ? (
            <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
          ) : item.kind === "upload" ? (
            <Upload className="h-4 w-4 text-mr-stage-plan shrink-0" aria-hidden="true" />
          ) : (
            <FileText className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
          )}
          <span className="text-[13px] font-semibold text-mr-ink truncate">
            {item.displayName}
          </span>
          <Badge tone={item.readState === "read" ? "committed" : "pending"}>
            {item.readState === "read" ? "已读取" : "已保存"}
          </Badge>
          {!item.visibleToAgents ? (
            <Badge tone="cancelled">仅人类留存 · 对研究隐藏</Badge>
          ) : null}
        </div>

        {/* One-click visibility toggle (Zero extra confirmation modal!) */}
        <div className="flex flex-wrap items-center gap-1 shrink-0">
          {onRead ? (
            <Button size="sm" variant="outline" onClick={onRead} className="h-7 px-2">
              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{item.kind === "directory" ? "浏览" : "阅读"}</span>
            </Button>
          ) : null}
          <Button
            size="sm"
            variant={item.visibleToAgents ? "ghost" : "secondary"}
            data-testid={`p3-toggle-visibility-${item.alias}`}
            onClick={onToggleVisibility}
            className="h-7 px-2"
          >
            {item.visibleToAgents ? (
              <>
                <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                <span>设为对研究隐藏</span>
              </>
            ) : (
              <>
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                <span>恢复对研究可见</span>
              </>
            )}
          </Button>
          <Button size="sm" variant="ghost" onClick={onDiscuss} className="h-7 px-2">
            <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div className="font-mono text-mr-ink-muted truncate">{item.absolutePath}</div>
      {item.description ? <p className="m-0 text-mr-ink-secondary">{item.description}</p> : null}
      {item.readRangesNote ? (
        <div className="text-mr-ink-muted">{item.readRangesNote}</div>
      ) : null}
    </div>
  );
}

function HumanArchiveCard({
  item,
  onRead,
  onDrilldown,
  onDiscuss,
}: {
  item: PreviewHumanArchiveItem;
  onRead: () => void;
  onDrilldown: () => void;
  onDiscuss: () => void;
}) {
  if (item.kind === "HumanGuidance") {
    const strengthMeta = GUIDANCE_STRENGTH_META[item.strength];
    return (
      <article className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1 min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge tone="accent">正式主动指导</Badge>
              <Badge tone={item.status === "active" ? "committed" : "cancelled"}>
                {item.status === "active" ? "有效" : "已撤回"}
              </Badge>
              <Badge tone="neutral">
                力度 {item.strength} · {strengthMeta.label}
              </Badge>
              <Badge tone="neutral">{item.scopeLabel}</Badge>
            </div>
            <h4 className="m-0 text-[15px] font-semibold text-mr-ink">{item.title}</h4>
          </div>
          <span className="text-[12px] text-mr-ink-muted shrink-0">{item.createdAt}</span>
        </div>

        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{item.summary}</p>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" variant="primary" onClick={onRead}>
              阅读指导原文
            </Button>
            <Button size="sm" variant="outline" onClick={onDrilldown}>
              查看 Agent 处理记录 ({item.treatments.length})
            </Button>
          </div>
          <Button size="sm" variant="ghost" onClick={onDiscuss}>
            <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>带到助手</span>
          </Button>
        </div>
      </article>
    );
  }

  return (
    <article className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1 min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone="pending">历史协作求助</Badge>
            <Badge tone={item.status === "satisfied" ? "committed" : "caution"}>
              {item.status === "satisfied" ? "已处理" : item.status}
            </Badge>
          </div>
          <h4 className="m-0 text-[15px] font-semibold text-mr-ink">{item.title}</h4>
        </div>
        <span className="text-[12px] text-mr-ink-muted shrink-0">{item.createdAt}</span>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{item.summary}</p>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="primary" onClick={onRead}>
            阅读求助原文
          </Button>
          <Button size="sm" variant="outline" onClick={onDrilldown}>
            查看全部回复与附件 ({item.responseCount})
          </Button>
        </div>
        <Button size="sm" variant="ghost" onClick={onDiscuss}>
          <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>带到助手</span>
        </Button>
      </div>
    </article>
  );
}

function QuestionArchiveCard({
  item,
  matchedHits,
  totalMatchedHits,
  onReadOriginal,
  onReadCreationBasis,
  onOpenCycles,
  onOpenHitReader,
  onJumpToTree,
  onDiscuss,
}: {
  item: PreviewQuestionArchiveItem;
  matchedHits: Array<{ level: string; ref: string; label: string; snippet: string; readerId: string }>;
  totalMatchedHits: number;
  onReadOriginal: () => void;
  onReadCreationBasis?: () => void;
  onOpenCycles: () => void;
  onOpenHitReader: (contentId: string) => void;
  onJumpToTree: () => void;
  onDiscuss: () => void;
}) {
  return (
    <article
      data-testid={`p3-question-${item.questionRef}`}
      className="rounded-[16px] border border-mr-border bg-white px-5 py-4 space-y-2.5 shadow-mr-card hover:shadow-mr-card-hover transition-shadow"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-0.5 min-w-0 flex-1">
          <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink">{item.title}</h4>
          <div className="font-mono text-[12px] text-mr-ink-muted">{item.questionRef}</div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          <Badge tone={item.summarySource === "reasoning" ? "committed" : "neutral"}>
            {item.summarySource === "reasoning" ? "摘要来源：研究判断" : "摘要来源：问题目标"}
          </Badge>
          <Badge tone={item.status === "pruned" ? "cancelled" : "committed"}>
            {item.status === "pruned" ? "已移出（保留档案）" : "已保留"}
          </Badge>
        </div>
      </div>

      <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">{item.summary}</p>

      {/* 7-layer lexical search matched hits */}
      {matchedHits.length > 0 ? (
        <div className="rounded-[12px] border border-mr-accent-border/70 bg-mr-accent-soft/30 p-3 space-y-1.5 text-[12px]">
          <div className="inline-flex items-center gap-1.5 font-semibold text-mr-accent-fg-soft mr-tabular">
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              7 层原件词法命中（展示前 {matchedHits.length} / 共 {totalMatchedHits} 条）
            </span>
          </div>
          {matchedHits.map((hit) => (
            <div key={`${hit.level}-${hit.ref}`} className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <Badge tone="neutral" className="mr-1.5 py-0">
                  {LEVEL_LABELS[hit.level] ?? hit.level}
                </Badge>
                <span className="text-mr-ink">{hit.snippet}</span>
              </div>
              <button
                type="button"
                onClick={() => onOpenHitReader(hit.readerId)}
                className="text-mr-accent-fg-soft font-medium hover:underline shrink-0 cursor-pointer"
              >
                直达原件
              </button>
            </div>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="primary" onClick={onOpenCycles}>
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            <span>查看全轮次阶段原件 ({item.cycles.length})</span>
          </Button>
          <Button size="sm" variant="outline" onClick={onReadOriginal}>
            阅读问题原文
          </Button>
          {onReadCreationBasis ? (
            <Button size="sm" variant="ghost" onClick={onReadCreationBasis}>
              创建依据
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            data-testid={`p3-jump-tree-${item.questionRef}`}
            onClick={onJumpToTree}
          >
            <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
            <span>在问题树中定位</span>
          </Button>
        </div>

        <Button size="sm" variant="ghost" onClick={onDiscuss}>
          <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>带到助手</span>
        </Button>
      </div>
    </article>
  );
}
