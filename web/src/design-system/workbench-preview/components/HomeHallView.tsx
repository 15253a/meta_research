import * as React from "react";
import {
  AlertTriangle,
  ArrowRight,
  BellRing,
  CheckCircle2,
  Clock,
  FileCheck2,
  FolderOpen,
  GitFork,
  Plus,
  Search,
  Sparkles,
} from "lucide-react";
import { Badge, Button, Input } from "@/design-system/ui";
import {
  LivePulseBeacon,
  MetaTrace,
  STAGE_META,
  STAGE_ORDER,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import type {
  PreviewInitializationDraftItem,
  PreviewQuestCatalogItem,
  PreviewScenarioId,
  QuestHallStatus,
} from "../scenarios";

type HallFilter = "all" | "active" | "needs_decision" | "ended";

export type HomeHallViewProps = {
  quests: readonly PreviewQuestCatalogItem[];
  drafts: readonly PreviewInitializationDraftItem[];
  currentScenarioId: PreviewScenarioId;
  stillMotion: boolean;
  onOpenQuest: (quest: PreviewQuestCatalogItem) => void;
  onStartNewQuest: () => void;
  onContinueDraft: (draft: PreviewInitializationDraftItem) => void;
};

function questStatusMeta(status: QuestHallStatus): {
  label: string;
  tone: "running" | "caution" | "barrier" | "blocker" | "committed" | "cancelled";
  dot?: boolean;
  pulse?: boolean;
} {
  switch (status) {
    case "running":
      return { label: "自主推进中", tone: "running", dot: true, pulse: true };
    case "paused":
      return { label: "已暂停", tone: "caution", dot: true };
    case "barrier_escalation":
      return { label: "进行中 · 含科学障碍与协调", tone: "barrier", dot: true };
    case "awaiting_quest_completion":
      return { label: "待你确认结题", tone: "caution", dot: true };
    case "authoritative_block":
      return { label: "权威阻塞 · 需排障", tone: "blocker", dot: true };
    case "ended":
      return { label: "已归档完成", tone: "committed", dot: true };
  }
}

function isDecisionWaiting(quest: PreviewQuestCatalogItem): boolean {
  return (
    quest.status === "awaiting_quest_completion" ||
    quest.pendingHumanRequests > 0
  );
}

/**
 * Precision Architectural Optical Prism Artwork for the Meta Research Home Hero.
 * High-DPI vector composition blending deep Lumen midnight-navy with faceted optical quartz refraction
 * across the 4 canonical stage wavelengths (#3ECFB2 / #5A97F5 / #8B7FF6 / #F0A96C).
 */
function OpticalPrismHeroArtwork({ animate }: { animate: boolean }) {
  return (
    <svg
      viewBox="0 0 1120 320"
      preserveAspectRatio="xMaxYMid slice"
      aria-hidden="true"
      focusable="false"
      className="pointer-events-none absolute inset-0 h-full w-full select-none"
    >
      <defs>
        {/* Deep Lumen Midnight Studio Backdrop */}
        <linearGradient id="mr-hero-bg" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#0E1526" />
          <stop offset="48%" stopColor="#141E38" />
          <stop offset="100%" stopColor="#1B254A" />
        </linearGradient>

        {/* Left quiet legibility vignette guaranteeing >12:1 text contrast */}
        <linearGradient id="mr-hero-left-mask" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#0E1526" stopOpacity="0.96" />
          <stop offset="44%" stopColor="#121B32" stopOpacity="0.82" />
          <stop offset="68%" stopColor="#121B32" stopOpacity="0.12" />
          <stop offset="100%" stopColor="#121B32" stopOpacity="0" />
        </linearGradient>

        {/* Soft calibrated optical lens caustics (restrained, zero neon glare) */}
        <radialGradient id="mr-hero-caustic-violet" cx="71%" cy="48%" r="36%">
          <stop offset="0%" stopColor="#8B7FF6" stopOpacity="0.28" />
          <stop offset="55%" stopColor="#5349D6" stopOpacity="0.10" />
          <stop offset="100%" stopColor="#141E38" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="mr-hero-caustic-jade" cx="88%" cy="22%" r="28%">
          <stop offset="0%" stopColor="#3ECFB2" stopOpacity="0.22" />
          <stop offset="100%" stopColor="#141E38" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="mr-hero-caustic-amber" cx="92%" cy="82%" r="26%">
          <stop offset="0%" stopColor="#F0A96C" stopOpacity="0.18" />
          <stop offset="100%" stopColor="#141E38" stopOpacity="0" />
        </radialGradient>

        {/* Precision optical quartz prism facet fills */}
        <linearGradient id="mr-prism-face-main" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.22" />
          <stop offset="42%" stopColor="#B8C8FF" stopOpacity="0.09" />
          <stop offset="100%" stopColor="#5349D6" stopOpacity="0.14" />
        </linearGradient>
        <linearGradient id="mr-prism-face-side" x1="0%" y1="100%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#1E2A4D" stopOpacity="0.65" />
          <stop offset="60%" stopColor="#6D72E8" stopOpacity="0.18" />
          <stop offset="100%" stopColor="#E2EAFF" stopOpacity="0.24" />
        </linearGradient>
        <linearGradient id="mr-prism-face-top" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.30" />
          <stop offset="100%" stopColor="#9183F9" stopOpacity="0.12" />
        </linearGradient>

        {/* Collimated incoming white-silver inquiry beam */}
        <linearGradient id="mr-beam-in" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#E2E8F0" stopOpacity="0" />
          <stop offset="45%" stopColor="#E2E8F0" stopOpacity="0.38" />
          <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.95" />
        </linearGradient>

        {/* 4 Canonical Refracted Lumen Wavelengths */}
        <linearGradient id="mr-ray-idea" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#B9F5E8" stopOpacity="0.92" />
          <stop offset="55%" stopColor="#3ECFB2" stopOpacity="0.82" />
          <stop offset="100%" stopColor="#3ECFB2" stopOpacity="0.06" />
        </linearGradient>
        <linearGradient id="mr-ray-plan" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#C8DFFF" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#5A97F5" stopOpacity="0.85" />
          <stop offset="100%" stopColor="#5A97F5" stopOpacity="0.06" />
        </linearGradient>
        <linearGradient id="mr-ray-bundle" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#DFDBFF" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#8B7FF6" stopOpacity="0.88" />
          <stop offset="100%" stopColor="#8B7FF6" stopOpacity="0.08" />
        </linearGradient>
        <linearGradient id="mr-ray-reasoning" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#FFE4CC" stopOpacity="0.92" />
          <stop offset="55%" stopColor="#F0A96C" stopOpacity="0.82" />
          <stop offset="100%" stopColor="#F0A96C" stopOpacity="0.06" />
        </linearGradient>

        {/* Subtle fine optical reticle pattern */}
        <pattern id="mr-optical-grid" width="32" height="32" patternUnits="userSpaceOnUse">
          <path
            d="M 32 0 L 0 0 0 32"
            fill="none"
            stroke="#94A3B8"
            strokeOpacity="0.065"
            strokeWidth="1"
          />
        </pattern>
      </defs>

      {/* Studio backdrop + calibrated micro-grid + optical caustics */}
      <rect width="1120" height="320" fill="url(#mr-hero-bg)" />
      <rect width="1120" height="320" fill="url(#mr-optical-grid)" />
      <rect width="1120" height="320" fill="url(#mr-hero-caustic-violet)" />
      <rect width="1120" height="320" fill="url(#mr-hero-caustic-jade)" />
      <rect width="1120" height="320" fill="url(#mr-hero-caustic-amber)" />

      {/* Right Optical Instrument Assembly (centered around x=810, y=160) */}
      <g>
        {/* Outer calibrated goniometer rings */}
        <circle
          cx="820"
          cy="160"
          r="212"
          fill="none"
          stroke="#CBD5E1"
          strokeOpacity="0.11"
          strokeWidth="1"
          strokeDasharray="3 7"
        />
        <circle
          cx="820"
          cy="160"
          r="156"
          fill="none"
          stroke="#CBD5E1"
          strokeOpacity="0.16"
          strokeWidth="1"
        />
        <circle
          cx="820"
          cy="160"
          r="110"
          fill="none"
          stroke="#9183F9"
          strokeOpacity="0.18"
          strokeWidth="1"
          strokeDasharray="16 8 2 8"
        />

        {/* Calibrated radial vernier tick marks around outer ring */}
        {[0, 30, 60, 120, 150, 180, 210, 240, 300, 330].map((deg) => {
          const rad = (deg * Math.PI) / 180;
          const x1 = 820 + Math.cos(rad) * 149;
          const y1 = 160 + Math.sin(rad) * 149;
          const x2 = 820 + Math.cos(rad) * 163;
          const y2 = 160 + Math.sin(rad) * 163;
          return (
            <line
              key={deg}
              x1={x1}
              y1={y1}
              x2={x2}
              y2={y2}
              stroke="#E2E8F0"
              strokeOpacity="0.22"
              strokeWidth="1"
            />
          );
        })}

        {/* Optical axis hairlines */}
        <line
          x1="540"
          y1="160"
          x2="1100"
          y2="160"
          stroke="#CBD5E1"
          strokeOpacity="0.10"
          strokeWidth="1"
        />
        <line
          x1="820"
          y1="14"
          x2="820"
          y2="306"
          stroke="#CBD5E1"
          strokeOpacity="0.09"
          strokeWidth="1"
        />

        {/* Soft dispersion fan ribbons emerging from the prism */}
        <path
          d="M 838,144 C 915,126 1005,86 1120,44 L 1120,62 C 1005,100 915,134 842,150 Z"
          fill="url(#mr-ray-idea)"
          opacity="0.22"
        />
        <path
          d="M 844,152 C 928,142 1018,120 1120,98 L 1120,120 C 1018,136 928,152 846,160 Z"
          fill="url(#mr-ray-plan)"
          opacity="0.24"
        />
        <path
          d="M 846,162 C 930,166 1020,178 1120,192 L 1120,214 C 1020,194 930,178 844,170 Z"
          fill="url(#mr-ray-bundle)"
          opacity="0.26"
        />
        <path
          d="M 840,172 C 916,192 1008,228 1120,268 L 1120,286 C 1008,244 916,204 836,180 Z"
          fill="url(#mr-ray-reasoning)"
          opacity="0.22"
        />

        {/* Incoming Collimated Research Beam (left -> prism entry face) */}
        <line
          x1="548"
          y1="186"
          x2="758"
          y2="152"
          stroke="url(#mr-beam-in)"
          strokeWidth="2.4"
          strokeLinecap="round"
        />
        <line
          x1="548"
          y1="186"
          x2="758"
          y2="152"
          stroke="#FFFFFF"
          strokeOpacity="0.22"
          strokeWidth="7"
          strokeLinecap="round"
        />

        {/* Crisp Refracted 4-Stage Optical Vector Arcs */}
        <path
          d="M 838,147 C 922,126 1012,88 1120,50"
          fill="none"
          stroke="url(#mr-ray-idea)"
          strokeWidth="2.2"
          strokeLinecap="round"
        />
        <path
          d="M 845,156 C 932,146 1022,126 1120,108"
          fill="none"
          stroke="url(#mr-ray-plan)"
          strokeWidth="2.4"
          strokeLinecap="round"
        />
        <path
          d="M 845,166 C 932,172 1022,186 1120,202"
          fill="none"
          stroke="url(#mr-ray-bundle)"
          strokeWidth="2.6"
          strokeLinecap="round"
        />
        <path
          d="M 838,175 C 920,198 1010,236 1120,276"
          fill="none"
          stroke="url(#mr-ray-reasoning)"
          strokeWidth="2.2"
          strokeLinecap="round"
        />

        {/* Living subtle optical impulse traveling along the primary collimated + bundle vector (freezes in Still mode) */}
        <path
          d="M 556,185 L 760,152 L 845,166 C 932,172 1022,186 1116,201"
          pathLength={100}
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2.2"
          strokeLinecap="round"
          data-motion-active={animate ? "true" : "false"}
          className="mr-hero-optical-pulse"
        />

        {/* Architectural Faceted Optical Quartz Prism (3D isometric precision crystal) */}
        <g>
          {/* Subtle back refractive plane */}
          <polygon
            points="820,44 904,226 736,226"
            fill="url(#mr-prism-face-side)"
            stroke="#94A3B8"
            strokeOpacity="0.26"
            strokeWidth="1"
          />
          {/* Front primary crystal plane */}
          <polygon
            points="806,56 882,216 728,216"
            fill="url(#mr-prism-face-main)"
            stroke="#E2EAFF"
            strokeOpacity="0.58"
            strokeWidth="1.35"
          />
          {/* Top-right Fresnel bevel facet */}
          <polygon
            points="806,56 820,44 904,226 882,216"
            fill="url(#mr-prism-face-top)"
            stroke="#FFFFFF"
            strokeOpacity="0.34"
            strokeWidth="1"
          />
          {/* Internal refraction caustic chord */}
          <polygon
            points="758,152 846,146 846,178 758,156"
            fill="#FFFFFF"
            fillOpacity="0.20"
          />
          {/* Crisp apex specular glint */}
          <circle cx="806" cy="56" r="2.6" fill="#FFFFFF" fillOpacity="0.92" />
          <circle cx="758" cy="152" r="2.8" fill="#FFFFFF" fillOpacity="0.95" />
          <circle cx="845" cy="166" r="2.4" fill="#DFDBFF" fillOpacity="0.95" />
        </g>

        {/* Stage wavelength precision nodes on the outer goniometer ring */}
        <circle cx="964" cy="100" r="3.5" fill="#3ECFB2" />
        <circle cx="974" cy="136" r="3.5" fill="#5A97F5" />
        <circle cx="974" cy="180" r="4" fill="#8B7FF6" stroke="#FFFFFF" strokeWidth="1.2" />
        <circle cx="962" cy="222" r="3.5" fill="#F0A96C" />

        {/* Subtle optical alignment fiducials (+) */}
        {[
          [668, 86],
          [944, 62],
          [1038, 152],
          [692, 248],
        ].map(([x, y], i) => (
          <g key={i} stroke="#CBD5E1" strokeOpacity="0.28" strokeWidth="1">
            <line x1={x - 4} y1={y} x2={x + 4} y2={y} />
            <line x1={x} y1={y - 4} x2={x} y2={y + 4} />
          </g>
        ))}
      </g>

      {/* Smooth left legibility gradient mask */}
      <rect width="1120" height="320" fill="url(#mr-hero-left-mask)" />
    </svg>
  );
}

export function HomeHallView({
  quests,
  drafts,
  currentScenarioId,
  stillMotion,
  onOpenQuest,
  onStartNewQuest,
  onContinueDraft,
}: HomeHallViewProps) {
  const [filter, setFilter] = React.useState<HallFilter>("all");
  const [searchQuery, setSearchQuery] = React.useState("");

  // Strictly projected counts from the real Quest list
  const counts = React.useMemo(() => {
    let running = 0;
    let awaitingDecision = 0;
    let ended = 0;
    let blocked = 0;
    for (const q of quests) {
      if (q.status === "ended") {
        ended += 1;
      } else {
        running += 1;
      }
      if (isDecisionWaiting(q)) {
        awaitingDecision += 1;
      }
      if (q.status === "authoritative_block") {
        blocked += 1;
      }
    }
    return {
      total: quests.length,
      running,
      awaitingDecision,
      ended,
      blocked,
    };
  }, [quests]);

  const filteredQuests = React.useMemo(() => {
    const keyword = searchQuery.trim().toLowerCase();
    return quests.filter((q) => {
      if (filter === "active" && q.status === "ended") return false;
      if (filter === "needs_decision" && !isDecisionWaiting(q)) return false;
      if (filter === "ended" && q.status !== "ended") return false;
      if (!keyword) return true;
      return (
        q.title.toLowerCase().includes(keyword) ||
        q.goalSummary.toLowerCase().includes(keyword) ||
        q.questRef.toLowerCase().includes(keyword) ||
        q.currentNote.toLowerCase().includes(keyword)
      );
    });
  }, [quests, filter, searchQuery]);

  return (
    <div
      data-testid="home-hall-view"
      className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll pr-0.5 pb-3 space-y-4"
    >
      {/* ── 1. Brand Hero Banner (Optical Prism Visual + Live Quest Stats + Primary CTAs) ── */}
      <section
        aria-label="Meta Research 品牌概览与项目统计"
        data-testid="home-hero-banner"
        className="relative overflow-hidden rounded-[22px] border border-[#232F52] shadow-[0_18px_46px_rgba(16,24,44,0.16)] min-h-[246px] flex items-stretch"
      >
        <OpticalPrismHeroArtwork animate={!stillMotion} />

        <div className="relative z-10 flex w-full flex-col justify-between gap-5 px-6 py-6 sm:px-7 sm:py-6 max-w-[680px]">
          {/* Eyebrow Lockup */}
          <div className="space-y-2.5">
            <div className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/8 px-3 py-1 backdrop-blur-md">
              <MetaTrace variant="signature" className="h-4 w-4" />
              <span className="text-[12px] font-semibold tracking-[0.04em] text-[#E8EDFF]">
                META RESEARCH · LUMEN WORKSPACE
              </span>
            </div>

            <h1 className="m-0 text-[25px] sm:text-[28px] leading-[1.24] font-semibold tracking-[-0.02em] text-white">
              长期自主科研项目大厅
            </h1>

            <p className="m-0 max-w-[540px] text-[14px] leading-[1.6] text-[#CBD5E1]">
              从提出问题到形成可核查的新发现——统一掌握全部研究项目的当前轮次、累计投入与待你拍板的关键决策点。
            </p>
          </div>

          {/* Live Projected Quest Counts + Primary CTAs */}
          <div className="space-y-4">
            <div
              data-testid="home-quest-stats"
              className="flex flex-wrap items-center gap-2 text-[13px] mr-tabular"
            >
              <span className="inline-flex items-center gap-1.5 rounded-[10px] border border-white/16 bg-white/10 px-3 py-1.5 font-semibold text-white backdrop-blur-sm">
                <span>共 {counts.total} 个研究项目</span>
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[10px] border border-white/12 bg-white/7 px-3 py-1.5 text-[#E2E8F0] backdrop-blur-sm">
                <span className="h-2 w-2 rounded-full bg-[#3ECFB2]" aria-hidden="true" />
                <span>进行中 {counts.running}</span>
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[10px] border border-[#F0A96C]/35 bg-[#F0A96C]/14 px-3 py-1.5 font-medium text-[#FFE6CC] backdrop-blur-sm">
                <span className="h-2 w-2 rounded-full bg-[#F0A96C]" aria-hidden="true" />
                <span>等待你拍板 {counts.awaitingDecision}</span>
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[10px] border border-white/12 bg-white/7 px-3 py-1.5 text-[#D1FAE5] backdrop-blur-sm">
                <span className="h-2 w-2 rounded-full bg-[#34D399]" aria-hidden="true" />
                <span>已归档 {counts.ended}</span>
              </span>
              {counts.blocked > 0 ? (
                <span className="inline-flex items-center gap-1.5 rounded-[10px] border border-[#F87171]/40 bg-[#9E2F2B]/35 px-3 py-1.5 font-medium text-[#FEE2E2] backdrop-blur-sm">
                  <AlertTriangle className="h-3.5 w-3.5 text-[#FCA5A5]" aria-hidden="true" />
                  <span>需人工排障 {counts.blocked}</span>
                </span>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                data-testid="home-new-quest-btn"
                onClick={onStartNewQuest}
                className="inline-flex h-10 items-center gap-2 rounded-[11px] bg-white px-4 text-[13px] font-semibold text-[#121A2E] shadow-[0_6px_20px_rgba(0,0,0,0.22)] hover:bg-[#EEF2FF] transition-colors cursor-pointer"
              >
                <Plus className="h-4 w-4 text-[#5349D6]" aria-hidden="true" />
                <span>发起新研究</span>
              </button>

              {drafts.length > 0 ? (
                <button
                  type="button"
                  data-testid="home-continue-draft-btn"
                  onClick={() => onContinueDraft(drafts[0])}
                  className="inline-flex h-10 items-center gap-2 rounded-[11px] border border-white/24 bg-white/10 px-4 text-[13px] font-medium text-white backdrop-blur-sm hover:bg-white/18 transition-colors cursor-pointer"
                >
                  <FolderOpen className="h-4 w-4 text-[#C4CEFF]" aria-hidden="true" />
                  <span>继续草稿（{drafts.length}）</span>
                </button>
              ) : null}
            </div>
          </div>
        </div>
      </section>

      {/* ── 2. Unfinished Initialization Drafts Strip (maps to quest_creation.current) ── */}
      {drafts.length > 0 ? (
        <section
          aria-label="未完成立项草稿"
          data-testid="home-drafts-section"
          className="rounded-[16px] border border-mr-accent-border/80 bg-gradient-to-r from-[#F4F3FF] via-white to-white p-4 shadow-mr-card space-y-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <FolderOpen className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <h2 className="m-0 text-[14px] font-semibold text-mr-ink">
                未完成立项草稿（{drafts.length}）
              </h2>
              <span className="text-[12px] text-mr-ink-muted">
                草稿已自动保存，可随时续接并提交立项
              </span>
            </div>
          </div>

          <div className="space-y-2">
            {drafts.map((draft) => (
              <div
                key={draft.initializationId}
                className="flex flex-wrap items-center justify-between gap-4 rounded-[12px] border border-mr-divider bg-white px-4 py-3"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-[12px]">
                    <Badge tone="pending">{draft.statusLabel}</Badge>
                    <Badge tone="neutral">{draft.routeLabel}</Badge>
                    <span className="font-mono text-mr-ink-muted mr-tabular">
                      上次编辑 {draft.updatedAtLabel}
                    </span>
                  </div>
                  <div className="text-[14px] font-semibold text-mr-ink">
                    {draft.title}
                  </div>
                  <p className="m-0 text-[13px] leading-[1.55] text-mr-ink-secondary line-clamp-2">
                    {draft.goalExcerpt}
                  </p>
                  <div className="text-[12px] text-mr-ink-muted">
                    {draft.mountedSummary}
                  </div>
                </div>

                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => onContinueDraft(draft)}
                  className="shrink-0"
                >
                  <span>继续编辑草稿</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {/* ── 3. All Quests Hall (Filter Bar + Clickable Project Cards) ── */}
      <section aria-label="全部研究项目列表" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "all", label: `全部项目 (${counts.total})` },
                { id: "active", label: `进行中 (${counts.running})` },
                { id: "needs_decision", label: `待你拍板 (${counts.awaitingDecision})` },
                { id: "ended", label: `已归档 (${counts.ended})` },
              ] as const
            ).map((tab) => {
              const active = filter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFilter(tab.id)}
                  aria-pressed={active}
                  className={cn(
                    "rounded-[10px] px-3 py-1.5 text-[12px] font-medium transition-colors cursor-pointer mr-tabular",
                    active
                      ? "bg-mr-navy text-white font-semibold shadow-xs"
                      : "border border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                  )}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <div className="relative w-full sm:w-[260px]">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
              aria-hidden="true"
            />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="搜索项目标题、目标或编号…"
              aria-label="搜索研究项目"
              className="h-9 pl-8 text-[13px] bg-white"
            />
          </div>
        </div>

        {filteredQuests.length === 0 ? (
          <div className="rounded-[16px] border border-dashed border-mr-border bg-white/80 p-8 text-center space-y-2">
            <div className="text-[14px] font-semibold text-mr-ink">
              当前筛选下没有匹配的研究项目
            </div>
            <p className="m-0 text-[13px] text-mr-ink-muted">
              可切换筛选标签或清空搜索关键词查看全部研究项目。
            </p>
          </div>
        ) : (
          <div
            data-testid="home-quest-grid"
            className="grid grid-cols-1 xl:grid-cols-2 gap-3"
          >
            {filteredQuests.map((quest) => {
              const st = questStatusMeta(quest.status);
              const isCurrent = quest.scenarioId === currentScenarioId;
              const stageMeta = STAGE_META[quest.stage];
              const stageIdx = STAGE_ORDER.indexOf(quest.stage);

              return (
                <article
                  key={quest.questRef}
                  data-testid={`quest-card-${quest.questRef}`}
                  onClick={() => onOpenQuest(quest)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onOpenQuest(quest);
                    }
                  }}
                  tabIndex={0}
                  role="button"
                  aria-label={`进入研究项目：${quest.title}`}
                  className={cn(
                    "group relative flex flex-col justify-between gap-3 rounded-[16px] border bg-white p-4 text-left transition-[border-color,box-shadow,transform] duration-150 cursor-pointer",
                    "hover:shadow-mr-card-hover hover:border-mr-accent-border focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
                    isCurrent
                      ? "border-mr-accent-border ring-1 ring-mr-accent-border/50 bg-gradient-to-b from-[#FAF9FF] to-white"
                      : quest.status === "authoritative_block"
                        ? "border-mr-blocker-border/80"
                        : quest.status === "awaiting_quest_completion"
                          ? "border-mr-caution-border/85"
                          : "border-mr-border",
                  )}
                >
                  {/* Top Row: Status Badges + Current Indicator */}
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone={st.tone} dot={st.dot} pulse={st.pulse && !stillMotion}>
                          {st.label}
                        </Badge>
                        {quest.pendingHumanRequests > 0 ? (
                          <Badge tone="caution" className="gap-1">
                            <BellRing className="h-3 w-3" aria-hidden="true" />
                            <span>待你回应 {quest.pendingHumanRequests}</span>
                          </Badge>
                        ) : null}
                        {isCurrent ? (
                          <Badge tone="accent">当前打开</Badge>
                        ) : null}
                      </div>

                      <span className="font-mono text-[12px] text-mr-ink-muted mr-tabular">
                        {quest.questRef} · {quest.goalVersion}
                      </span>
                    </div>

                    {/* Title & Goal Summary */}
                    <div className="space-y-1">
                      <h3 className="m-0 text-[15px] leading-[1.4] font-semibold text-mr-ink group-hover:text-mr-accent-fg-soft transition-colors">
                        {quest.title}
                      </h3>
                      <p className="m-0 text-[13px] leading-[1.58] text-mr-ink-secondary line-clamp-2">
                        {quest.goalSummary}
                      </p>
                    </div>

                    {/* Pending Decision / Authoritative Block / Current Note Strip */}
                    {quest.pendingRequestHint ? (
                      <div
                        className={cn(
                          "flex items-start gap-2 rounded-[10px] border-l-[3px] px-3 py-2 text-[12px] leading-[1.5]",
                          quest.status === "authoritative_block"
                            ? "border-l-[#9E2F2B] bg-mr-blocker-bg/70 text-mr-blocker-fg"
                            : quest.status === "awaiting_quest_completion"
                              ? "border-l-[#9A4E07] bg-mr-caution-bg/75 text-mr-caution-fg"
                              : "border-l-[#5349D6] bg-mr-accent-soft/55 text-mr-ink",
                        )}
                      >
                        {quest.status === "authoritative_block" ? (
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        ) : quest.status === "awaiting_quest_completion" ? (
                          <FileCheck2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        ) : (
                          <Sparkles className="mt-0.5 h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                        )}
                        <span className="font-medium">{quest.pendingRequestHint}</span>
                      </div>
                    ) : (
                      <p className="m-0 rounded-[10px] bg-mr-surface-subtle px-3 py-2 text-[12px] leading-[1.55] text-mr-ink-secondary">
                        {quest.currentNote}
                      </p>
                    )}
                  </div>

                  {/* Bottom Metadata Strip: Stage + Cycle + Elapsed + Updated + CTA */}
                  <div className="space-y-2.5 border-t border-mr-divider pt-2.5">
                    {/* Compact 4-Stage Progress Ribbon */}
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-semibold text-mr-ink mr-tabular">
                          {quest.cycleLabel}
                        </span>
                        <span aria-hidden="true" className="text-mr-border-strong">
                          ·
                        </span>
                        <span
                          style={{ color: stageMeta.color }}
                          className="font-medium truncate"
                        >
                          {stageMeta.englishName} {stageMeta.label}
                        </span>
                      </div>

                      <div
                        aria-label={`当前阶段：${stageMeta.label}`}
                        className="flex items-center gap-1 shrink-0"
                      >
                        {STAGE_ORDER.map((sKey, idx) => {
                          const done =
                            quest.status === "ended" || idx < stageIdx;
                          const active =
                            quest.status !== "ended" && idx === stageIdx;
                          return (
                            <span
                              key={sKey}
                              title={`${STAGE_META[sKey].englishName} · ${STAGE_META[sKey].label}`}
                              className={cn(
                                "h-1.5 rounded-full transition-all",
                                active ? "w-6" : "w-3.5",
                                done
                                  ? "bg-[#156B54]"
                                  : active
                                    ? quest.status === "authoritative_block"
                                      ? "bg-[#9E2F2B]"
                                      : quest.status === "awaiting_quest_completion"
                                        ? "bg-[#9A4E07]"
                                        : "bg-[#5349D6]"
                                    : "bg-mr-surface-muted",
                              )}
                            />
                          );
                        })}
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-2 text-[12px] text-mr-ink-muted mr-tabular min-w-0">
                      <div className="flex items-center gap-2.5 min-w-0 truncate">
                        <span className="inline-flex items-center gap-1 shrink-0">
                          <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>
                            <strong className="font-medium text-mr-ink">{quest.cumulativeElapsedLabel}</strong>
                            <span className="text-mr-ink-muted"> / {quest.softBudgetLabel}</span>
                          </span>
                        </span>
                        <span className="inline-flex items-center gap-1 shrink-0">
                          <GitFork className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>{quest.questionCount} 题</span>
                        </span>
                        <span className="truncate">{quest.updatedAtLabel}</span>
                      </div>

                      <span className="inline-flex items-center gap-1 font-semibold text-mr-accent-fg-soft group-hover:translate-x-0.5 transition-transform shrink-0 whitespace-nowrap">
                        {quest.status === "running" ? (
                          <LivePulseBeacon color="#159987" active={!stillMotion} size="sm" />
                        ) : quest.status === "ended" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-mr-committed-fg" aria-hidden="true" />
                        ) : null}
                        <span>进入工作台</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
