import * as React from "react";
import {
  ArrowRight,
  BellRing,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Crosshair,
  FileText,
  GitBranchPlus,
  GitFork,
  History,
  ListTree,
  Maximize2,
  MessageSquareText,
  Minus,
  Plus,
  RotateCcw,
  Scissors,
  Search,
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
import {
  LivePulseBeacon,
  STAGE_META,
  TechnicalDetailsFold,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { ManualQuestionModal } from "./ManualQuestionModal";
import type {
  PreviewHumanRequestRecord,
  PreviewQuestionTreeData,
  PreviewQuestionTreeNode,
} from "../scenarios";

type ViewMode = "canvas" | "outline";
type LifecycleFilter = "all" | "active" | "pruned";
type InspectorTab = "overview" | "history";

type PositionedNode = PreviewQuestionTreeNode & {
  depth: number;
  x: number;
  y: number;
};

type TreeEdge = {
  parentRef: string;
  childRef: string;
  path: string;
  isPruned: boolean;
};

type TreeLayout = {
  nodes: PositionedNode[];
  byRef: Map<string, PositionedNode>;
  edges: TreeEdge[];
  width: number;
  height: number;
};

const NODE_W = 262;
const NODE_H = 114;
const COL_GAP = 86;
const ROW_GAP = 34;
const PAD_X = 48;
const PAD_Y = 36;
const MIN_SCALE = 0.45;
const MAX_SCALE = 1.65;

function clampScale(s: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, s));
}

function depthRoleLabel(depth: number): string {
  if (depth === 0) return "研究根问题";
  if (depth === 1) return "正式子课题";
  return "延伸分支";
}

function collectSubtreeRefs(
  nodes: readonly PreviewQuestionTreeNode[],
  rootRef: string,
): string[] {
  const byParent = new Map<string, string[]>();
  for (const n of nodes) {
    if (n.parentQuestionRef) {
      byParent.set(n.parentQuestionRef, [
        ...(byParent.get(n.parentQuestionRef) ?? []),
        n.questionRef,
      ]);
    }
  }
  const out: string[] = [];
  const stack = [rootRef];
  const seen = new Set<string>();
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (seen.has(cur)) continue;
    seen.add(cur);
    out.push(cur);
    for (const child of byParent.get(cur) ?? []) {
      stack.push(child);
    }
  }
  return out;
}

function collectLineageRefs(
  nodes: readonly PreviewQuestionTreeNode[],
  targetRef: string | null,
): Set<string> {
  const set = new Set<string>();
  if (!targetRef) return set;
  const byRef = new Map(nodes.map((n) => [n.questionRef, n]));
  let cur: PreviewQuestionTreeNode | undefined = byRef.get(targetRef);
  while (cur && !set.has(cur.questionRef)) {
    set.add(cur.questionRef);
    cur = cur.parentQuestionRef ? byRef.get(cur.parentQuestionRef) : undefined;
  }
  for (const desc of collectSubtreeRefs(nodes, targetRef)) {
    set.add(desc);
  }
  return set;
}

function computeTreeLayout(nodes: readonly PreviewQuestionTreeNode[]): TreeLayout {
  const byRefInput = new Map(nodes.map((n) => [n.questionRef, n]));
  const childrenMap = new Map<string, PreviewQuestionTreeNode[]>();
  const roots: PreviewQuestionTreeNode[] = [];

  for (const n of nodes) {
    if (
      n.parentQuestionRef &&
      n.parentQuestionRef !== n.questionRef &&
      byRefInput.has(n.parentQuestionRef)
    ) {
      childrenMap.set(n.parentQuestionRef, [
        ...(childrenMap.get(n.parentQuestionRef) ?? []),
        n,
      ]);
    } else {
      roots.push(n);
    }
  }

  const placed = new Map<string, PositionedNode>();
  const visiting = new Set<string>();
  let nextLeafY = PAD_Y + NODE_H / 2;

  const place = (item: PreviewQuestionTreeNode, depth: number): number => {
    const existing = placed.get(item.questionRef);
    if (existing) return existing.y + NODE_H / 2;
    visiting.add(item.questionRef);
    const kids = (childrenMap.get(item.questionRef) ?? []).filter(
      (k) => !visiting.has(k.questionRef),
    );
    const centers = kids.map((k) => place(k, depth + 1));
    const centerY =
      centers.length > 0
        ? centers.reduce((sum, v) => sum + v, 0) / centers.length
        : nextLeafY;
    if (centers.length === 0) {
      nextLeafY += NODE_H + ROW_GAP;
    }
    visiting.delete(item.questionRef);
    placed.set(item.questionRef, {
      ...item,
      depth,
      x: PAD_X + depth * (NODE_W + COL_GAP),
      y: centerY - NODE_H / 2,
    });
    return centerY;
  };

  for (const r of roots) place(r, 0);
  for (const n of nodes) {
    if (!placed.has(n.questionRef)) place(n, 0);
  }

  const ordered: PositionedNode[] = [];
  const seen = new Set<string>();
  const walk = (item: PreviewQuestionTreeNode) => {
    if (seen.has(item.questionRef)) return;
    seen.add(item.questionRef);
    const p = placed.get(item.questionRef);
    if (p) ordered.push(p);
    for (const c of childrenMap.get(item.questionRef) ?? []) walk(c);
  };
  for (const r of roots) walk(r);
  for (const n of nodes) walk(n);

  const edges: TreeEdge[] = [];
  for (const child of ordered) {
    if (!child.parentQuestionRef) continue;
    const parent = placed.get(child.parentQuestionRef);
    if (!parent) continue;
    const x1 = parent.x + NODE_W;
    const y1 = parent.y + NODE_H / 2;
    const x2 = child.x;
    const y2 = child.y + NODE_H / 2;
    const mid = x1 + Math.max(36, (x2 - x1) * 0.5);
    edges.push({
      parentRef: parent.questionRef,
      childRef: child.questionRef,
      path: `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`,
      isPruned: child.lifecycleStatus === "pruned",
    });
  }

  const maxX = ordered.reduce((m, n) => Math.max(m, n.x + NODE_W + PAD_X), 920);
  const maxY = ordered.reduce((m, n) => Math.max(m, n.y + NODE_H + PAD_Y), 380);

  return {
    nodes: ordered,
    byRef: new Map(ordered.map((n) => [n.questionRef, n])),
    edges,
    width: maxX,
    height: maxY,
  };
}

export type QuestionTreeViewProps = {
  data: PreviewQuestionTreeData;
  questTitle: string;
  questGoal: string;
  questBackground?: string;
  questCompletionCriteria?: string;
  humanRequests: readonly PreviewHumanRequestRecord[];
  stillMotion: boolean;
  focusQuestionRef?: string | null;
  onConsumeFocusQuestion?: () => void;
  onJumpToOverview: () => void;
  onOpenQuestionArchive?: (questionRef: string) => void;
  onDiscussQuestion: (node: PreviewQuestionTreeNode) => void;
  onOpenHumanRequest: (requestRef: string) => void;
  onPruneOrRestoreNode: (
    action: "prune" | "restore",
    node: PreviewQuestionTreeNode,
    reason: string,
  ) => void;
  onCreateChildQuestion: (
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
};

export function QuestionTreeView({
  data,
  questTitle,
  questGoal,
  questBackground,
  questCompletionCriteria,
  humanRequests,
  stillMotion,
  focusQuestionRef = null,
  onConsumeFocusQuestion,
  onJumpToOverview,
  onOpenQuestionArchive,
  onDiscussQuestion,
  onOpenHumanRequest,
  onPruneOrRestoreNode,
  onCreateChildQuestion,
  onToast,
}: QuestionTreeViewProps) {
  const [viewMode, setViewMode] = React.useState<ViewMode>("canvas");
  const [filter, setFilter] = React.useState<LifecycleFilter>("all");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [selectedRef, setSelectedRef] = React.useState<string | null>(
    () =>
      data.nodes.find(
        (n) => n.cycleBinding.status === "bound" && n.cycleBinding.isForeground,
      )?.questionRef ??
      data.nodes[0]?.questionRef ??
      null,
  );
  const [hoveredRef, setHoveredRef] = React.useState<string | null>(null);
  const [inspectorOpen, setInspectorOpen] = React.useState(true);
  const [inspectorTab, setInspectorTab] = React.useState<InspectorTab>("overview");

  // Interactive Pan & Zoom state
  const canvasRef = React.useRef<HTMLDivElement | null>(null);
  const dragRef = React.useRef<null | {
    pointerId: number;
    clientX: number;
    clientY: number;
    startX: number;
    startY: number;
  }>(null);
  const [dragging, setDragging] = React.useState(false);
  const [viewport, setViewport] = React.useState({ width: 920, height: 390 });
  const [transform, setTransform] = React.useState({ x: 0, y: 0, scale: 0.92 });

  // Control confirmation dialog (prune / restore)
  const [controlTarget, setControlTarget] = React.useState<{
    action: "prune" | "restore";
    node: PreviewQuestionTreeNode;
  } | null>(null);
  const [controlReason, setControlReason] = React.useState("");

  // Full ManualCreation child question modal target parent
  const [createParent, setCreateParent] =
    React.useState<PreviewQuestionTreeNode | null>(null);

  const visibleNodes = React.useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return data.nodes.filter((n) => {
      if (filter === "active" && n.lifecycleStatus !== "active") return false;
      if (filter === "pruned" && n.lifecycleStatus !== "pruned") return false;
      if (!q) return true;
      return (
        n.title.toLowerCase().includes(q) ||
        n.objective.toLowerCase().includes(q) ||
        n.questionRef.toLowerCase().includes(q)
      );
    });
  }, [data.nodes, filter, searchQuery]);

  const layout = React.useMemo(
    () => computeTreeLayout(visibleNodes),
    [visibleNodes],
  );

  // Keep selectedRef valid whenever scenario or node list changes
  React.useEffect(() => {
    if (selectedRef && data.nodes.some((n) => n.questionRef === selectedRef)) {
      return;
    }
    const fg = data.nodes.find(
      (n) => n.cycleBinding.status === "bound" && n.cycleBinding.isForeground,
    );
    setSelectedRef(fg?.questionRef ?? data.nodes[0]?.questionRef ?? null);
  }, [data.nodes, selectedRef]);

  const selected = React.useMemo(
    () => data.nodes.find((n) => n.questionRef === selectedRef) ?? null,
    [data.nodes, selectedRef],
  );

  const foregroundNode = React.useMemo(
    () =>
      data.nodes.find(
        (n) => n.cycleBinding.status === "bound" && n.cycleBinding.isForeground,
      ) ?? null,
    [data.nodes],
  );

  const counts = React.useMemo(() => {
    let active = 0;
    let pruned = 0;
    for (const n of data.nodes) {
      if (n.lifecycleStatus === "active") active += 1;
      else pruned += 1;
    }
    return { total: data.nodes.length, active, pruned };
  }, [data.nodes]);

  const openRequestsByRef = React.useMemo(() => {
    const map = new Map<string, PreviewHumanRequestRecord>();
    for (const rec of humanRequests) {
      map.set(rec.item.request_ref, rec);
    }
    return map;
  }, [humanRequests]);

  const activeLineage = React.useMemo(
    () => collectLineageRefs(visibleNodes, hoveredRef ?? selectedRef),
    [visibleNodes, hoveredRef, selectedRef],
  );

  const fitCanvas = React.useCallback(() => {
    const el = canvasRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const w = Math.max(1, rect.width);
    const h = Math.max(1, rect.height);
    setViewport({ width: w, height: h });
    const scale = clampScale(
      Math.min(1, Math.min((w - 36) / layout.width, (h - 28) / layout.height)),
    );
    setTransform({
      scale,
      x: (w - layout.width * scale) / 2,
      y: Math.max(10, (h - layout.height * scale) / 2),
    });
  }, [layout.width, layout.height]);

  React.useLayoutEffect(() => {
    if (viewMode !== "canvas") return;
    fitCanvas();
    const el = canvasRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => fitCanvas());
    ro.observe(el);
    return () => {
      ro.disconnect();
    };
  }, [fitCanvas, viewMode, inspectorOpen]);

  const focusNode = React.useCallback(
    (ref: string) => {
      const node = layout.byRef.get(ref);
      const el = canvasRef.current;
      if (!node || !el) return;
      const rect = el.getBoundingClientRect();
      setTransform((prev) => ({
        ...prev,
        x: rect.width / 2 - (node.x + NODE_W / 2) * prev.scale,
        y: rect.height / 2 - (node.y + NODE_H / 2) * prev.scale,
      }));
    },
    [layout.byRef],
  );

  React.useEffect(() => {
    if (!focusQuestionRef) return;
    if (data.nodes.some((n) => n.questionRef === focusQuestionRef)) {
      setFilter("all");
      setSearchQuery("");
      setSelectedRef(focusQuestionRef);
      setInspectorOpen(true);
      requestAnimationFrame(() => focusNode(focusQuestionRef));
    }
    onConsumeFocusQuestion?.();
  }, [focusQuestionRef, data.nodes, focusNode, onConsumeFocusQuestion]);

  const zoomBy = (factor: number) => {
    const el = canvasRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    setTransform((prev) => {
      const nextScale = clampScale(prev.scale * factor);
      const ratio = nextScale / prev.scale;
      return {
        scale: nextScale,
        x: cx - (cx - prev.x) * ratio,
        y: cy - (cy - prev.y) * ratio,
      };
    });
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (viewMode !== "canvas") return;
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    const py = e.clientY - rect.top;
    setTransform((prev) => {
      const nextScale = clampScale(prev.scale * Math.exp(-e.deltaY * 0.0012));
      const ratio = nextScale / prev.scale;
      return {
        scale: nextScale,
        x: px - (px - prev.x) * ratio,
        y: py - (py - prev.y) * ratio,
      };
    });
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (viewMode !== "canvas") return;
    if ((e.target as HTMLElement).closest("button,[data-question-node]")) return;
    dragRef.current = {
      pointerId: e.pointerId,
      clientX: e.clientX,
      clientY: e.clientY,
      startX: transform.x,
      startY: transform.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d || d.pointerId !== e.pointerId) return;
    setDragging(true);
    setTransform((prev) => ({
      ...prev,
      x: d.startX + (e.clientX - d.clientX),
      y: d.startY + (e.clientY - d.clientY),
    }));
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.pointerId !== e.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
  };

  const openCreateModal = (parent: PreviewQuestionTreeNode) => {
    setCreateParent(parent);
  };

  const openControlModal = (
    action: "prune" | "restore",
    node: PreviewQuestionTreeNode,
  ) => {
    setControlTarget({ action, node });
    setControlReason(
      action === "prune"
        ? "当前阶段聚焦更高收益主线，暂移出活跃树（完整保留历史证据，随时可恢复）。"
        : "根据最新研究进展重新启用该分支并纳入后续轮次考量。",
    );
  };

  const affectedRefsForControl = React.useMemo(() => {
    if (!controlTarget) return [];
    if (controlTarget.action === "prune") {
      return collectSubtreeRefs(data.nodes, controlTarget.node.questionRef);
    }
    return [controlTarget.node.questionRef];
  }, [controlTarget, data.nodes]);

  // Minimap projection
  const miniW = 148;
  const miniH = 84;
  const miniSX = miniW / Math.max(1, layout.width);
  const miniSY = miniH / Math.max(1, layout.height);
  const miniVP = {
    x: Math.max(0, (-transform.x / transform.scale) * miniSX),
    y: Math.max(0, (-transform.y / transform.scale) * miniSY),
    w: Math.max(12, Math.min(miniW, (viewport.width / transform.scale) * miniSX)),
    h: Math.max(10, Math.min(miniH, (viewport.height / transform.scale) * miniSY)),
  };

  if (data.nodes.length === 0) {
    return (
      <div
        data-testid="question-tree-empty"
        className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-white/85 p-8 text-center"
      >
        <div className="max-w-[420px] space-y-2.5">
          <GitFork className="mx-auto h-7 w-7 text-mr-ink-muted" aria-hidden="true" />
          <h2 className="m-0 text-[16px] font-semibold text-mr-ink">
            当前研究项目还没有已接纳的问题节点
          </h2>
          <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
            完成项目立项与首问题正式接纳后，系统会在此呈现父子研究拓扑；未确认的临时草案不会冒充正式问题写入问题树。
          </p>
        </div>
      </div>
    );
  }

  return (
    <div
      data-testid="question-tree-view"
      className="flex flex-1 min-h-0 flex-col gap-2.5 overflow-hidden"
    >
      {/* ── 1. Compact Header + Filter/Search/Mode Toolbar ── */}
      <header className="shrink-0 rounded-[16px] border border-mr-border bg-white px-3.5 py-2 shadow-mr-card space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink shrink-0">
              <GitFork className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
              <span>问题树</span>
            </span>
            <Badge tone="neutral" className="font-mono mr-tabular">
              r{data.graphRevision}
            </Badge>
            <div className="flex items-center gap-1">
              {(
                [
                  { id: "all", label: `全部 (${counts.total})` },
                  { id: "active", label: `已保留 (${counts.active})` },
                  { id: "pruned", label: `已移出 (${counts.pruned})` },
                ] as const
              ).map((tab) => {
                const on = filter === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    data-testid={`qtree-filter-${tab.id}`}
                    aria-pressed={on}
                    onClick={() => setFilter(tab.id)}
                    className={cn(
                      "rounded-[8px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors mr-tabular whitespace-nowrap",
                      on
                        ? "bg-mr-navy text-white font-semibold"
                        : "border border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:bg-white hover:text-mr-ink",
                    )}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <div className="relative w-[196px]">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                aria-hidden="true"
              />
              <Input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="筛选标题、目标或编号…"
                aria-label="筛选问题树节点"
                className="h-8 pl-8 text-[12px] bg-mr-surface-subtle/70"
              />
            </div>

            {/* Canvas vs Outline Mode Switch */}
            <div
              role="group"
              aria-label="问题树视图切换"
              className="inline-flex rounded-[9px] border border-mr-border bg-mr-surface-muted/80 p-0.5 text-[12px]"
            >
              <button
                type="button"
                data-testid="qtree-mode-canvas"
                aria-pressed={viewMode === "canvas"}
                onClick={() => setViewMode("canvas")}
                className={cn(
                  "inline-flex items-center gap-1 rounded-[7px] px-2 py-1 font-medium cursor-pointer transition-colors",
                  viewMode === "canvas"
                    ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
                <span>画布</span>
              </button>
              <button
                type="button"
                data-testid="qtree-mode-outline"
                aria-pressed={viewMode === "outline"}
                onClick={() => setViewMode("outline")}
                className={cn(
                  "inline-flex items-center gap-1 rounded-[7px] px-2 py-1 font-medium cursor-pointer transition-colors",
                  viewMode === "outline"
                    ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                    : "text-mr-ink-muted hover:text-mr-ink",
                )}
              >
                <ListTree className="h-3.5 w-3.5" aria-hidden="true" />
                <span>大纲</span>
              </button>
            </div>

            <Button
              variant="primary"
              size="sm"
              data-testid="qtree-create-child-btn"
              disabled={!selected}
              onClick={() => selected && openCreateModal(selected)}
            >
              <GitBranchPlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>新建子问题</span>
            </Button>
          </div>
        </div>

        {/* Unaccepted AutonomousCreation Notice — explicitly kept OUTSIDE the accepted Question topology */}
        {data.autonomousCreation ? (
          <div
            data-testid="qtree-autonomous-creation-banner"
            className="flex items-center justify-between gap-2 rounded-[9px] border border-mr-accent-border/75 bg-mr-accent-soft/45 px-2.5 py-1 text-[12px] min-w-0"
          >
            <div className="flex items-center gap-2 min-w-0">
              <Badge tone="accent" dot pulse={!stillMotion} className="shrink-0">
                {data.autonomousCreation.statusLabel}
              </Badge>
              <span className="font-semibold text-mr-ink truncate">
                {data.autonomousCreation.proposedTitle}
              </span>
              <span className="hidden xl:inline text-mr-ink-secondary truncate">
                · {data.autonomousCreation.progressText}
              </span>
            </div>
            <span className="text-mr-ink-muted shrink-0 whitespace-nowrap">
              接纳前不入树
            </span>
          </div>
        ) : null}
      </header>

      {/* ── 2. Top Interactive Tree Canvas (or Keyboard Outline Mode) ── */}
      <section
        aria-label={viewMode === "canvas" ? "问题树交互画布" : "问题树缩进大纲"}
        className={cn(
          "relative flex flex-col overflow-hidden rounded-[16px] border border-mr-border bg-white shadow-mr-card min-h-0",
          inspectorOpen ? "flex-[1.15] min-h-[250px]" : "flex-1",
        )}
      >
        {viewMode === "canvas" ? (
          <>
            {/* Floating Canvas Controls (Top-Right) */}
            <div className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-[10px] border border-mr-border bg-white/95 p-1 shadow-sm backdrop-blur-sm text-[12px]">
              {foregroundNode ? (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedRef(foregroundNode.questionRef);
                    focusNode(foregroundNode.questionRef);
                  }}
                  title="定位到当前前景攻克问题"
                  className="inline-flex h-7 items-center gap-1 rounded-[7px] px-2 font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft/65 cursor-pointer"
                >
                  <Crosshair className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>聚焦当前</span>
                </button>
              ) : null}
              <span aria-hidden="true" className="h-4 w-px bg-mr-divider" />
              <button
                type="button"
                onClick={fitCanvas}
                title="适配全图"
                aria-label="适配全图"
                className="inline-flex h-7 w-7 items-center justify-center rounded-[7px] text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
              >
                <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => zoomBy(0.86)}
                title="缩小画布"
                aria-label="缩小画布"
                className="inline-flex h-7 w-7 items-center justify-center rounded-[7px] text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
              >
                <Minus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <span className="min-w-[40px] text-center font-mono text-[12px] text-mr-ink-muted mr-tabular">
                {Math.round(transform.scale * 100)}%
              </span>
              <button
                type="button"
                onClick={() => zoomBy(1.16)}
                title="放大画布"
                aria-label="放大画布"
                className="inline-flex h-7 w-7 items-center justify-center rounded-[7px] text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            {/* Subtle Legend & Pan Hint (Bottom-Left) */}
            <div className="pointer-events-none absolute bottom-2.5 left-3 z-10 flex flex-wrap items-center gap-3 rounded-[9px] border border-mr-divider bg-white/90 px-2.5 py-1 text-[12px] text-mr-ink-muted backdrop-blur-sm">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#5349D6]" />
                <span>当前攻克</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#9A4E07]" />
                <span>关联待回应</span>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-0.5 w-3.5 border-t border-dashed border-mr-ink-muted" />
                <span>已移出（可恢复）</span>
              </span>
              <span className="hidden lg:inline text-mr-ink-muted/85">
                空白处拖拽平移 · 滚轮缩放
              </span>
            </div>

            {/* Interactive Dotted Architectural Canvas */}
            <div
              ref={canvasRef}
              data-testid="qtree-canvas"
              onWheel={handleWheel}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
              style={{
                backgroundImage:
                  "radial-gradient(rgba(148, 163, 184, 0.34) 1px, transparent 1px)",
                backgroundSize: "20px 20px",
              }}
              className={cn(
                "relative flex-1 min-h-0 overflow-hidden bg-[#FAFBFE] select-none",
                dragging ? "cursor-grabbing" : "cursor-grab",
              )}
            >
              {layout.nodes.length === 0 ? (
                <div className="flex h-full items-center justify-center text-[13px] text-mr-ink-muted">
                  当前筛选条件下没有匹配的问题节点。
                </div>
              ) : (
                <div
                  role="tree"
                  aria-label="Quest 问题树画布"
                  style={{
                    width: layout.width,
                    height: layout.height,
                    transform: `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`,
                    transformOrigin: "0 0",
                  }}
                  className="relative"
                >
                  {/* Smooth Cubic Bézier Parent -> Child Edges */}
                  <svg
                    width={layout.width}
                    height={layout.height}
                    viewBox={`0 0 ${layout.width} ${layout.height}`}
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 overflow-visible"
                  >
                    {layout.edges.map((edge) => {
                      const highlighted =
                        activeLineage.has(edge.parentRef) &&
                        activeLineage.has(edge.childRef);
                      return (
                        <path
                          key={`${edge.parentRef}:${edge.childRef}`}
                          d={edge.path}
                          fill="none"
                          stroke={
                            highlighted
                              ? edge.isPruned
                                ? "#64748B"
                                : "#5349D6"
                              : "#CBD5E1"
                          }
                          strokeWidth={highlighted ? 2.4 : 1.65}
                          strokeDasharray={edge.isPruned ? "5 5" : undefined}
                          strokeLinecap="round"
                        />
                      );
                    })}
                  </svg>

                  {/* Node Cards */}
                  {layout.nodes.map((node) => {
                    const isSelected = node.questionRef === selectedRef;
                    const isForeground =
                      node.cycleBinding.status === "bound" &&
                      node.cycleBinding.isForeground;
                    const isPruned = node.lifecycleStatus === "pruned";
                    const openHrCount = node.relatedHumanRequestRefs.filter(
                      (ref) => openRequestsByRef.get(ref)?.item.status === "open",
                    ).length;

                    const stageMeta =
                      node.cycleBinding.status === "bound"
                        ? STAGE_META[node.cycleBinding.stage]
                        : null;

                    return (
                      <article
                        key={node.questionRef}
                        data-question-node={node.questionRef}
                        data-testid={`qtree-node-${node.questionRef}`}
                        role="treeitem"
                        aria-level={node.depth + 1}
                        aria-selected={isSelected}
                        tabIndex={isSelected ? 0 : -1}
                        style={{
                          left: node.x,
                          top: node.y,
                          width: NODE_W,
                          height: NODE_H,
                        }}
                        onClick={() => {
                          setSelectedRef(node.questionRef);
                          setInspectorOpen(true);
                        }}
                        onMouseEnter={() => setHoveredRef(node.questionRef)}
                        onMouseLeave={() => setHoveredRef(null)}
                        className={cn(
                          "group absolute flex flex-col justify-between rounded-[14px] border p-3 text-left transition-[border-color,box-shadow,background-color] duration-150 cursor-pointer",
                          isPruned
                            ? "border-dashed border-mr-border-strong bg-mr-surface-subtle/90 text-mr-ink-secondary"
                            : isForeground
                              ? "border-mr-accent bg-gradient-to-b from-[#F5F4FF] to-white shadow-[0_8px_24px_rgba(83,73,214,0.12)]"
                              : "border-mr-border bg-white shadow-mr-card hover:border-mr-accent-border",
                          isSelected &&
                            "ring-2 ring-mr-accent ring-offset-2 ring-offset-[#FAFBFE]",
                        )}
                      >
                        {/* Top Row: Depth Role + Foreground / Pruned Badge + Hover Quick Actions */}
                        <div className="flex items-center justify-between gap-1.5 min-w-0">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="text-[12px] font-medium text-mr-ink-muted shrink-0">
                              {depthRoleLabel(node.depth)}
                            </span>
                            {isForeground ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-mr-accent px-2 py-0 text-[12px] font-semibold text-white shrink-0">
                                <LivePulseBeacon
                                  color="#A5F3FC"
                                  active={
                                    !stillMotion &&
                                    node.cycleBinding.status === "bound" &&
                                    node.cycleBinding.runtimeStatus === "running"
                                  }
                                  size="sm"
                                />
                                <span>当前攻克</span>
                              </span>
                            ) : isPruned ? (
                              <Badge tone="cancelled" className="py-0">
                                已移出
                              </Badge>
                            ) : null}
                          </div>

                          <div className="flex items-center gap-1 shrink-0 opacity-85 group-hover:opacity-100">
                            <button
                              type="button"
                              aria-label={`在 ${node.title} 下新建子问题`}
                              title="在此节点下新建子问题"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedRef(node.questionRef);
                                openCreateModal(node);
                              }}
                              className="inline-flex h-6 w-6 items-center justify-center rounded-[7px] border border-mr-border bg-white text-mr-ink-secondary hover:border-mr-accent hover:text-mr-accent-fg-soft cursor-pointer"
                            >
                              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          </div>
                        </div>

                        {/* Middle: Crisp 2-line Title */}
                        <h3
                          className={cn(
                            "m-0 text-[13px] leading-[1.38] font-semibold line-clamp-2",
                            isPruned ? "text-mr-ink-secondary line-through decoration-mr-border-strong" : "text-mr-ink",
                          )}
                        >
                          {node.title}
                        </h3>

                        {/* Bottom: Stage Binding / Furthest Result + Non-Red HumanRequest Pill */}
                        <div className="flex items-center justify-between gap-1.5 text-[12px] min-w-0">
                          <span className="truncate text-mr-ink-secondary">
                            {isForeground && node.cycleBinding.status === "bound" && stageMeta ? (
                              <span className="font-medium text-mr-accent-fg-soft">
                                {node.cycleBinding.cycleLabel} · {stageMeta.englishName}
                              </span>
                            ) : node.furthestAcceptedResult ? (
                              node.furthestAcceptedResult.dispositionLabel
                            ) : (
                              "尚未进入研究轮次"
                            )}
                          </span>

                          {openHrCount > 0 ? (
                            <span
                              title={`关联 ${openHrCount} 项待你回应`}
                              className="inline-flex items-center gap-1 rounded-full bg-mr-caution-bg border border-mr-caution-border px-1.5 py-0 text-[12px] font-semibold text-mr-caution-fg shrink-0 mr-tabular"
                            >
                              <BellRing className="h-3 w-3" aria-hidden="true" />
                              <span>{openHrCount}</span>
                            </span>
                          ) : (
                            <span className="font-mono text-[12px] text-mr-ink-muted shrink-0 mr-tabular">
                              r{node.lifecycleRevision}
                            </span>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}

              {/* Floating Bottom-Right Minimap */}
              {layout.nodes.length > 0 ? (
                <div className="pointer-events-none absolute bottom-2.5 right-3 z-10 rounded-[10px] border border-mr-border bg-white/92 p-1.5 shadow-sm backdrop-blur-sm">
                  <svg
                    width={miniW}
                    height={miniH}
                    viewBox={`0 0 ${miniW} ${miniH}`}
                    aria-label="问题树缩略小地图"
                  >
                    {layout.edges.map((e) => {
                      const p = layout.byRef.get(e.parentRef);
                      const c = layout.byRef.get(e.childRef);
                      if (!p || !c) return null;
                      return (
                        <line
                          key={`m:${e.parentRef}:${e.childRef}`}
                          x1={(p.x + NODE_W) * miniSX}
                          y1={(p.y + NODE_H / 2) * miniSY}
                          x2={c.x * miniSX}
                          y2={(c.y + NODE_H / 2) * miniSY}
                          stroke="#CBD5E1"
                          strokeWidth="1"
                        />
                      );
                    })}
                    {layout.nodes.map((n) => (
                      <rect
                        key={`mr:${n.questionRef}`}
                        x={n.x * miniSX}
                        y={n.y * miniSY}
                        width={Math.max(8, NODE_W * miniSX)}
                        height={Math.max(5, NODE_H * miniSY)}
                        rx="2"
                        fill={
                          n.questionRef === selectedRef
                            ? "#5349D6"
                            : n.lifecycleStatus === "pruned"
                              ? "#CBD5E1"
                              : "#94A3B8"
                        }
                      />
                    ))}
                    <rect
                      x={miniVP.x}
                      y={miniVP.y}
                      width={miniVP.w}
                      height={miniVP.h}
                      rx="3"
                      fill="rgba(83, 73, 214, 0.08)"
                      stroke="#5349D6"
                      strokeWidth="1.1"
                    />
                  </svg>
                </div>
              ) : null}
            </div>
          </>
        ) : (
          /* Indented Accessible Outline Mode */
          <div
            data-testid="qtree-outline"
            role="tree"
            aria-label="问题树缩进大纲"
            className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3 space-y-1.5 bg-[#FAFBFE]"
          >
            {layout.nodes.map((node) => {
              const isSelected = node.questionRef === selectedRef;
              const isForeground =
                node.cycleBinding.status === "bound" &&
                node.cycleBinding.isForeground;
              const isPruned = node.lifecycleStatus === "pruned";
              return (
                <div
                  key={node.questionRef}
                  role="treeitem"
                  aria-level={node.depth + 1}
                  aria-selected={isSelected}
                  style={{ marginLeft: `${Math.min(node.depth, 4) * 24}px` }}
                  onClick={() => {
                    setSelectedRef(node.questionRef);
                    setInspectorOpen(true);
                  }}
                  className={cn(
                    "flex flex-wrap items-center justify-between gap-2 rounded-[12px] border px-3.5 py-2.5 cursor-pointer transition-colors",
                    isSelected
                      ? "border-mr-accent bg-mr-accent-soft/45"
                      : isPruned
                        ? "border-dashed border-mr-border-strong bg-mr-surface-subtle"
                        : "border-mr-border bg-white hover:border-mr-accent-border",
                  )}
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2 text-[12px]">
                      <span className="font-medium text-mr-ink-muted">
                        {depthRoleLabel(node.depth)}
                      </span>
                      {isForeground ? <Badge tone="accent">当前攻克</Badge> : null}
                      <Badge tone={isPruned ? "cancelled" : "committed"}>
                        {isPruned
                          ? `已移出 r${node.lifecycleRevision}`
                          : `已保留 r${node.lifecycleRevision}`}
                      </Badge>
                      <span className="font-mono text-mr-ink-muted">
                        {node.questionRef}
                      </span>
                    </div>
                    <div
                      className={cn(
                        "text-[14px] font-semibold",
                        isPruned
                          ? "text-mr-ink-secondary line-through decoration-mr-border-strong"
                          : "text-mr-ink",
                      )}
                    >
                      {node.title}
                    </div>
                    <div className="text-[12px] text-mr-ink-secondary truncate">
                      {node.objective}
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedRef(node.questionRef);
                        openCreateModal(node);
                      }}
                    >
                      <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>子题</span>
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* ── 3. Bottom Collapsible Tabbed Inspector Deck ── */}
      {selected ? (
        <section
          aria-label="选中问题详情面板"
          data-testid="qtree-inspector"
          className={cn(
            "shrink-0 flex flex-col rounded-[16px] border border-mr-border bg-white shadow-mr-card overflow-hidden transition-all",
            inspectorOpen ? "h-[310px] min-h-[250px]" : "h-[48px]",
          )}
        >
          {/* Inspector Header + Segmented Tabs */}
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider bg-mr-surface-subtle/60 px-4 py-2">
            <div className="flex items-center gap-2 min-w-0 flex-1">
              <Badge
                tone={selected.lifecycleStatus === "pruned" ? "cancelled" : "committed"}
                dot
              >
                {selected.lifecycleStatus === "pruned"
                  ? `已移出 r${selected.lifecycleRevision}`
                  : `已保留 r${selected.lifecycleRevision}`}
              </Badge>
              {selected.cycleBinding.status === "bound" &&
              selected.cycleBinding.isForeground ? (
                <Badge tone="accent">当前攻克</Badge>
              ) : null}
              <h2 className="m-0 text-[14px] font-semibold text-mr-ink truncate">
                {selected.title}
              </h2>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              {inspectorOpen ? (
                <div
                  role="tablist"
                  aria-label="问题详情页签"
                  className="inline-flex rounded-[9px] border border-mr-border bg-mr-surface-muted/80 p-0.5 text-[12px]"
                >
                  {(
                    [
                      { id: "overview", label: "概览与操作", icon: FileText },
                      {
                        id: "history",
                        label: `问题历史 (${selected.history.length})`,
                        icon: History,
                      },
                    ] as const
                  ).map((t) => {
                    const Icon = t.icon;
                    const active = inspectorTab === t.id;
                    return (
                      <button
                        key={t.id}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        data-testid={`qtree-tab-${t.id}`}
                        onClick={() => setInspectorTab(t.id)}
                        className={cn(
                          "inline-flex items-center gap-1 rounded-[7px] px-2.5 py-1 font-medium cursor-pointer transition-colors whitespace-nowrap",
                          active
                            ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                            : "text-mr-ink-muted hover:text-mr-ink",
                        )}
                      >
                        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t.label}</span>
                      </button>
                    );
                  })}
                </div>
              ) : null}

              <button
                type="button"
                onClick={() => setInspectorOpen((prev) => !prev)}
                aria-label={inspectorOpen ? "收起问题详情面板" : "展开问题详情面板"}
                className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-mr-border bg-white px-2 text-[12px] font-medium text-mr-ink-secondary hover:text-mr-ink cursor-pointer"
              >
                {inspectorOpen ? (
                  <>
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>收起</span>
                  </>
                ) : (
                  <>
                    <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>展开详情</span>
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Inspector Scrollable Body */}
          {inspectorOpen ? (
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-4">
              {/* TAB A: Overview & Lifecycle Actions */}
              {inspectorTab === "overview" ? (
                <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] gap-4">
                  {/* Left: Objective, Criteria, Scope & Action Buttons */}
                  <div className="space-y-3 min-w-0">
                    <div className="space-y-1">
                      <div className="text-[12px] font-semibold text-mr-ink-muted">
                        核心目标与研究问题
                      </div>
                      <p className="m-0 text-[13.5px] leading-[1.6] text-mr-ink">
                        {selected.objective}
                      </p>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[12px]">
                      <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 p-2.5 space-y-0.5">
                        <div className="font-semibold text-mr-ink-secondary">完成标准</div>
                        <p className="m-0 leading-[1.55] text-mr-ink">
                          {selected.completionCriteria}
                        </p>
                      </div>
                      <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 p-2.5 space-y-0.5">
                        <div className="font-semibold text-mr-ink-secondary">范围与约束</div>
                        <p className="m-0 leading-[1.55] text-mr-ink-secondary">
                          {selected.scopeAndConstraints || "无额外硬约束"}
                        </p>
                      </div>
                    </div>

                    {/* Primary Human Actions */}
                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                      {selected.cycleBinding.status === "bound" &&
                      selected.cycleBinding.isForeground ? (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={onJumpToOverview}
                        >
                          <span>前往总览查看本轮推进</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      ) : null}

                      <Button
                        variant="outline"
                        size="sm"
                        data-testid="qtree-discuss-btn"
                        onClick={() => onDiscussQuestion(selected)}
                      >
                        <MessageSquareText className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>与助手讨论</span>
                      </Button>

                      {onOpenQuestionArchive ? (
                        <Button
                          variant="outline"
                          size="sm"
                          data-testid="qtree-open-archive-btn"
                          onClick={() => onOpenQuestionArchive(selected.questionRef)}
                        >
                          <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>查看全轮次原件</span>
                        </Button>
                      ) : null}

                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => openCreateModal(selected)}
                      >
                        <GitBranchPlus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>新建子问题</span>
                      </Button>

                      {selected.lifecycleStatus === "active" ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          data-testid="qtree-prune-btn"
                          onClick={() => openControlModal("prune", selected)}
                          className="text-mr-ink-secondary hover:bg-mr-caution-bg hover:text-mr-caution-fg"
                        >
                          <Scissors className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>剪枝移出</span>
                        </Button>
                      ) : (
                        <Button
                          variant="secondary"
                          size="sm"
                          data-testid="qtree-restore-btn"
                          onClick={() => openControlModal("restore", selected)}
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>恢复保留</span>
                        </Button>
                      )}
                    </div>
                  </div>

                  {/* Right: Structured Owner Projection Facts + Technical Fold */}
                  <div className="space-y-2.5 min-w-0">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[12px]">
                      <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 p-2.5 space-y-0.5">
                        <div className="text-mr-ink-muted">本轮研究绑定</div>
                        <div className="font-semibold text-mr-ink">
                          {selected.cycleBinding.status === "bound"
                            ? `${selected.cycleBinding.cycleLabel} · ${
                                STAGE_META[selected.cycleBinding.stage].label
                              }`
                            : "本轮未选择此题"}
                        </div>
                      </div>

                      <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 p-2.5 space-y-0.5">
                        <div className="text-mr-ink-muted">最远已接纳阶段结果</div>
                        <div className="font-semibold text-mr-ink">
                          {selected.furthestAcceptedResult
                            ? selected.furthestAcceptedResult.kindLabel
                            : "尚无已接纳阶段结果"}
                        </div>
                      </div>
                    </div>

                    {selected.furthestAcceptedResult ? (
                      <p className="m-0 rounded-[10px] border border-mr-divider bg-white px-3 py-2 text-[12px] leading-[1.55] text-mr-ink-secondary">
                        {selected.furthestAcceptedResult.summary}
                      </p>
                    ) : null}

                    {/* Related Human Requests (strictly non-red) */}
                    {selected.relatedHumanRequestRefs.length > 0 ? (
                      <div className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/55 px-3 py-2 space-y-1.5 text-[12px]">
                        <div className="flex items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-caution-fg">
                            <BellRing className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>关联待你回应事项（{selected.relatedHumanRequestRefs.length}）</span>
                          </span>
                          <button
                            type="button"
                            onClick={() =>
                              onOpenHumanRequest(selected.relatedHumanRequestRefs[0])
                            }
                            className="font-semibold text-mr-caution-fg hover:underline cursor-pointer"
                          >
                            打开审阅弹窗 →
                          </button>
                        </div>
                        {selected.relatedHumanRequestRefs.map((ref) => {
                          const rec = openRequestsByRef.get(ref);
                          return (
                            <div key={ref} className="text-mr-ink truncate">
                              · {rec?.item.obligation ?? ref}
                            </div>
                          );
                        })}
                      </div>
                    ) : null}

                    <TechnicalDetailsFold
                      label="查看技术标识与图谱回执"
                      fields={[
                        { label: "问题编号", value: selected.questionRef },
                        {
                          label: "父问题",
                          value: selected.parentQuestionRef ?? "根问题（root）",
                        },
                        { label: "结构版本", value: `r${data.graphRevision}` },
                        { label: "内容编号", value: selected.contentRef },
                        { label: "接纳回执", value: selected.questionReceiptRef },
                        { label: "契约版本", value: selected.schemaRef },
                      ]}
                    />
                  </div>
                </div>
              ) : null}

              {/* TAB B: Lifecycle History Events */}
              {inspectorTab === "history" ? (
                <div data-testid="qtree-history-panel" className="space-y-3">
                  <ol className="relative m-0 pl-5 list-none space-y-3 before:absolute before:left-[7px] before:top-2 before:bottom-2 before:w-[2px] before:bg-mr-divider">
                    {selected.history.map((ev) => (
                      <li
                        key={`${ev.action}:${ev.recordRef}:${ev.lifecycleRevision}`}
                        className="relative rounded-[12px] border border-mr-divider bg-mr-surface-subtle/50 p-3 space-y-1 text-[12px]"
                      >
                        <span
                          aria-hidden="true"
                          className={cn(
                            "absolute -left-[18px] top-4 h-2.5 w-2.5 rounded-full ring-3 ring-white",
                            ev.action === "prune"
                              ? "bg-[#9A4E07]"
                              : ev.action === "restore"
                                ? "bg-[#5349D6]"
                                : "bg-[#156B54]",
                          )}
                        />
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge
                              tone={
                                ev.action === "prune"
                                  ? "caution"
                                  : ev.action === "restore"
                                    ? "accent"
                                    : "committed"
                              }
                            >
                              {ev.action === "accepted"
                                ? "正式接纳"
                                : ev.action === "prune"
                                  ? "剪枝移出"
                                  : "恢复保留"}
                            </Badge>
                            <span className="font-mono font-semibold text-mr-ink mr-tabular">
                              生命周期 r{ev.lifecycleRevision}
                            </span>
                            <span className="font-mono text-mr-ink-muted">
                              {ev.recordRef}
                            </span>
                          </div>
                          <span className="font-mono text-mr-ink-muted mr-tabular">
                            {ev.recordedAt}
                          </span>
                        </div>
                        <p className="m-0 text-[13px] leading-[1.55] text-mr-ink">
                          {ev.note}
                        </p>
                        <div className="flex flex-wrap items-center gap-2 text-mr-ink-muted font-mono">
                          <span>影响节点：{ev.affectedQuestionRefs.join(", ")}</span>
                          <span>·</span>
                          <span>回执 {ev.receiptRef}</span>
                        </div>
                      </li>
                    ))}
                  </ol>
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* ── Control Preview Confirmation Dialog (Prune / Restore) ── */}
      <Dialog
        open={Boolean(controlTarget)}
        onOpenChange={(open) => !open && setControlTarget(null)}
      >
        <DialogContent
          data-testid="qtree-control-dialog"
          className="max-w-[min(560px,calc(100vw-2rem))]"
        >
          {controlTarget ? (
            <>
              <DialogHeader>
                <div className="flex items-center gap-2 mb-0.5">
                  <Badge
                    tone={controlTarget.action === "prune" ? "caution" : "accent"}
                  >
                    {controlTarget.action === "prune"
                      ? "控制预览 · 剪枝移出"
                      : "控制预览 · 恢复保留"}
                  </Badge>
                  <span className="font-mono text-[12px] text-mr-ink-muted">
                    {controlTarget.node.questionRef}
                  </span>
                </div>
                <DialogTitle>
                  {controlTarget.action === "prune"
                    ? "确认将此问题分支移出活跃问题树？"
                    : "确认恢复保留此问题分支？"}
                </DialogTitle>
                <DialogDescription>
                  {controlTarget.node.title}
                </DialogDescription>
              </DialogHeader>

              <div className="mt-3 space-y-3 text-[13px]">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[12px]">
                  <div className="rounded-[11px] border border-mr-caution-border/75 bg-mr-caution-bg/45 p-3 space-y-1">
                    <div className="font-semibold text-mr-caution-fg">将发生什么</div>
                    <ul className="m-0 pl-4 space-y-1 text-mr-ink">
                      {controlTarget.action === "prune" ? (
                        <>
                          <li>
                            将 {affectedRefsForControl.length} 个问题节点标记为{" "}
                            <code className="font-mono">pruned</code>（含其下属子分支）
                          </li>
                          <li>后续新轮次不再自动调度该支线</li>
                        </>
                      ) : (
                        <>
                          <li>
                            将节点重新标记为 <code className="font-mono">active</code>
                          </li>
                          <li>后续研究计划与判断可重新纳入该支线</li>
                        </>
                      )}
                    </ul>
                  </div>

                  <div className="rounded-[11px] border border-mr-committed-border/80 bg-mr-committed-bg/45 p-3 space-y-1">
                    <div className="font-semibold text-mr-committed-fg">不会发生什么</div>
                    <ul className="m-0 pl-4 space-y-1 text-mr-ink">
                      <li>绝不删除任何历史证据、交卷成果或时间线记录</li>
                      <li>随时可在问题树中一键恢复或复查完整历史</li>
                    </ul>
                  </div>
                </div>

                <label className="block space-y-1 text-[12px]">
                  <span className="font-semibold text-mr-ink-secondary">
                    操作说明（写入问题生命周期历史）
                  </span>
                  <Textarea
                    rows={2}
                    value={controlReason}
                    onChange={(e) => setControlReason(e.target.value)}
                  />
                </label>
              </div>

              <DialogFooter className="mt-4">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setControlTarget(null)}
                >
                  取消
                </Button>
                <Button
                  variant={controlTarget.action === "prune" ? "caution" : "primary"}
                  size="sm"
                  data-testid="qtree-confirm-control-btn"
                  onClick={() => {
                    onPruneOrRestoreNode(
                      controlTarget.action,
                      controlTarget.node,
                      controlReason.trim() ||
                        (controlTarget.action === "prune"
                          ? "人工确认剪枝移出活跃树"
                          : "人工确认恢复保留"),
                    );
                    setControlTarget(null);
                  }}
                >
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {controlTarget.action === "prune" ? "确认剪枝移出" : "确认恢复保留"}
                  </span>
                </Button>
              </DialogFooter>
            </>
          ) : null}
        </DialogContent>
      </Dialog>

      {/* ── Full-Fidelity Manual Question Creation Modal (aligned with real ManualCreation.tsx) ── */}
      <ManualQuestionModal
        open={Boolean(createParent)}
        onOpenChange={(open) => !open && setCreateParent(null)}
        questTitle={questTitle}
        questGoal={questGoal}
        questBackground={questBackground}
        questCompletionCriteria={questCompletionCriteria}
        parentNode={createParent}
        stillMotion={stillMotion}
        onConfirmAddQuestion={onCreateChildQuestion}
        onToast={onToast}
      />
    </div>
  );
}
