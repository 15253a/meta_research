import * as React from "react";
import {
  AlertCircle,
  ArrowLeft,
  BellRing,
  CheckCircle2,
  Crosshair,
  FileText,
  FolderSearch,
  GitBranchPlus,
  GitFork,
  History,
  ListTree,
  Loader2,
  Maximize2,
  MessageSquareText,
  Minus,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  RefreshCw,
  RotateCcw,
  Scissors,
  Search,
} from "lucide-react";
import {
  confirmHumanCommand,
  createHumanCommand,
  executeHumanCommand,
  fetchQuestionEvidence,
  fetchQuestionHistory,
  previewHumanCommand,
  ProductError,
  type QuestionEvidenceView,
  type QuestionHistoryView,
  type QuestionTreeItem,
} from "@/api";
import type { QuestionTreeWorkspaceProps } from "@/app/types";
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
import { LivePulseBeacon, MetaTrace, STAGE_META } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { AutonomousCreationCard } from "./AutonomousCreationCard";
import {
  cycleBindingCopy,
  cycleBindingTechnicalCopy,
  depthRoleLabel,
  formatTimestamp,
  furthestAcceptedStageResultCopy,
  furthestAcceptedStageResultTechnicalCopy,
  humanRequestKindLabel,
  isCurrentQuestion,
  lifecycleStatusMeta,
  questionInspectorBasis,
  relatedHumanRequestCopy,
  relatedHumanRequestTechnicalCopy,
  relatedOpenHumanRequestCount,
  resolveStageKey,
  validateEvidenceResponse,
  validateHistoryResponse,
} from "./helpers";

type ViewMode = "canvas" | "outline";
type LifecycleFilter = "all" | "active" | "pruned";
type InspectorTabKey = "overview" | "evidence" | "history";

type PositionedQuestion = QuestionTreeItem & {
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
  nodes: PositionedQuestion[];
  byRef: Map<string, PositionedQuestion>;
  edges: TreeEdge[];
  width: number;
  height: number;
};

type InspectorQueryState =
  | {
      mode: "evidence" | "history";
      status: "loading";
      questionRef: string;
      basisKey: string;
    }
  | {
      mode: "evidence";
      status: "ready";
      questionRef: string;
      basisKey: string;
      value: QuestionEvidenceView;
    }
  | {
      mode: "history";
      status: "ready";
      questionRef: string;
      basisKey: string;
      value: QuestionHistoryView;
    }
  | {
      mode: "evidence" | "history";
      status: "error";
      questionRef: string;
      basisKey: string;
      code: string;
    };

const NODE_W = 264;
const NODE_H = 116;
const COL_GAP = 88;
const ROW_GAP = 36;
const PAD_X = 48;
const PAD_Y = 36;
const MIN_SCALE = 0.42;
const MAX_SCALE = 1.75;
const OUTLINE_MEDIA_QUERY = "(max-width: 620px)";

function clampScale(scale: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
}

function collectSubtreeRefs(
  nodes: readonly QuestionTreeItem[],
  rootRef: string,
): string[] {
  const byParent = new Map<string, string[]>();
  for (const n of nodes) {
    if (n.parent_question_ref) {
      byParent.set(n.parent_question_ref, [
        ...(byParent.get(n.parent_question_ref) ?? []),
        n.question_ref,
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
  nodes: readonly QuestionTreeItem[],
  targetRef: string | null,
): Set<string> {
  const set = new Set<string>();
  if (!targetRef) return set;
  const byRef = new Map(nodes.map((n) => [n.question_ref, n]));
  let cur: QuestionTreeItem | undefined = byRef.get(targetRef);
  while (cur && !set.has(cur.question_ref)) {
    set.add(cur.question_ref);
    cur = cur.parent_question_ref ? byRef.get(cur.parent_question_ref) : undefined;
  }
  for (const desc of collectSubtreeRefs(nodes, targetRef)) {
    set.add(desc);
  }
  return set;
}

function computeTreeLayout(items: readonly QuestionTreeItem[]): TreeLayout {
  const byRefInput = new Map(items.map((item) => [item.question_ref, item]));
  const childrenMap = new Map<string, QuestionTreeItem[]>();
  const roots: QuestionTreeItem[] = [];

  for (const item of items) {
    if (
      item.parent_question_ref &&
      item.parent_question_ref !== item.question_ref &&
      byRefInput.has(item.parent_question_ref)
    ) {
      childrenMap.set(item.parent_question_ref, [
        ...(childrenMap.get(item.parent_question_ref) ?? []),
        item,
      ]);
    } else {
      roots.push(item);
    }
  }

  const placed = new Map<string, PositionedQuestion>();
  const visiting = new Set<string>();
  let nextLeafY = PAD_Y + NODE_H / 2;

  const place = (item: QuestionTreeItem, depth: number): number => {
    const existing = placed.get(item.question_ref);
    if (existing) return existing.y + NODE_H / 2;
    visiting.add(item.question_ref);
    const kids = (childrenMap.get(item.question_ref) ?? []).filter(
      (child) => !visiting.has(child.question_ref),
    );
    const centers = kids.map((child) => place(child, depth + 1));
    const centerY =
      centers.length > 0
        ? centers.reduce((sum, val) => sum + val, 0) / centers.length
        : nextLeafY;
    if (centers.length === 0) {
      nextLeafY += NODE_H + ROW_GAP;
    }
    visiting.delete(item.question_ref);
    placed.set(item.question_ref, {
      ...item,
      depth,
      x: PAD_X + depth * (NODE_W + COL_GAP),
      y: centerY - NODE_H / 2,
    });
    return centerY;
  };

  for (const r of roots) place(r, 0);
  for (const item of items) {
    if (!placed.has(item.question_ref)) place(item, 0);
  }

  const ordered: PositionedQuestion[] = [];
  const seen = new Set<string>();
  const walk = (item: QuestionTreeItem) => {
    if (seen.has(item.question_ref)) return;
    seen.add(item.question_ref);
    const p = placed.get(item.question_ref);
    if (p) ordered.push(p);
    for (const child of childrenMap.get(item.question_ref) ?? []) walk(child);
  };
  for (const r of roots) walk(r);
  for (const item of items) walk(item);

  const edges: TreeEdge[] = [];
  for (const child of ordered) {
    if (!child.parent_question_ref) continue;
    const parent = placed.get(child.parent_question_ref);
    if (!parent) continue;
    const x1 = parent.x + NODE_W;
    const y1 = parent.y + NODE_H / 2;
    const x2 = child.x;
    const y2 = child.y + NODE_H / 2;
    const mid = x1 + Math.max(38, (x2 - x1) * 0.5);
    edges.push({
      parentRef: parent.question_ref,
      childRef: child.question_ref,
      path: `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`,
      isPruned: child.lifecycle_status === "pruned",
    });
  }

  const width = ordered.reduce((m, n) => Math.max(m, n.x + NODE_W + PAD_X), 840);
  const height = ordered.reduce((m, n) => Math.max(m, n.y + NODE_H + PAD_Y), 380);

  return {
    nodes: ordered,
    byRef: new Map(ordered.map((n) => [n.question_ref, n])),
    edges,
    width,
    height,
  };
}

function integrityLabel(integrity: string): string {
  switch (integrity) {
    case "verified":
      return "校验通过";
    case "unverified":
      return "待校验";
    case "corrupted":
      return "校验异常";
    default:
      return integrity;
  }
}

function availabilityLabel(availability: string): string {
  switch (availability) {
    case "available":
      return "可读可用";
    case "unavailable":
      return "暂不可读";
    case "missing":
      return "原件缺失";
    default:
      return availability;
  }
}

function EvidenceRegionBody({ value }: { value: QuestionEvidenceView }) {
  if (value.status !== "ready") {
    return (
      <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/65 p-3.5 space-y-2 text-[12px]">
        <div className="font-semibold text-[13px] text-mr-ink">
          {value.status === "absent"
            ? "暂未记录绑定到此研究问题的证据材料"
            : "证据查询暂不可用"}
        </div>
        {typeof value.reason?.quest_evidence_role_count === "number" ? (
          <p className="m-0 text-mr-ink-secondary">
            该项目共有 {value.reason.quest_evidence_role_count} 项证据角色，未自动归入当前研究问题。
          </p>
        ) : null}
        <details className="rounded-[9px] border border-mr-divider bg-white px-2.5 py-1.5 text-[12px]">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            技术详情
          </summary>
          <div className="mt-1.5 font-mono text-mr-ink break-all">
            {value.reason?.code ?? "question_evidence_unavailable"}
          </div>
        </details>
      </div>
    );
  }

  return (
    <div className="space-y-2.5 text-[12px]">
      {value.items.length === 0 ? (
        <div className="rounded-[12px] border border-dashed border-mr-border bg-mr-surface-subtle/50 p-3.5 text-mr-ink-secondary">
          当前研究问题尚未绑定具体证据条目。
        </div>
      ) : (
        <div className="space-y-2">
          {value.items.map((item) => (
            <article
              key={item.evidence_ref}
              className="rounded-[12px] border border-mr-divider bg-white p-3 space-y-1.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <Badge tone="neutral">{item.asset.media_type}</Badge>
                <span className="text-[12px] text-mr-ink-secondary">
                  {integrityLabel(item.asset.integrity)} · {availabilityLabel(item.asset.availability)}
                </span>
              </div>
              <h4 className="m-0 text-[13px] font-semibold text-mr-ink break-words">
                {item.asset.display_name}
              </h4>
              <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle/70 px-2.5 py-1.5 text-[12px]">
                <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                  技术详情
                </summary>
                <dl className="mt-1.5 mb-0 space-y-1">
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">证据标识</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {item.evidence_ref}
                    </dd>
                  </div>
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">角色回执</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {item.role.receipt.receipt_ref}
                    </dd>
                  </div>
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">资产回执</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {item.asset.receipt.receipt_ref}
                    </dd>
                  </div>
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">内容校验值</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {item.asset.content_hash}
                    </dd>
                  </div>
                </dl>
              </details>
            </article>
          ))}
        </div>
      )}

      {value.binding ? (
        <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2 text-[12px]">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            技术详情
          </summary>
          <dl className="mt-2 mb-0 space-y-1">
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">绑定轮次</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.binding.cycle_ref}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">请求标识</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.binding.request_ref}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">上下文包</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.binding.context_pack_ref} · r{value.binding.evidence_reference_revision}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">上下文包校验值</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.binding.context_pack_hash}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">问题回执</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.binding.question_receipt_ref}
              </dd>
            </div>
          </dl>
        </details>
      ) : null}
    </div>
  );
}

function HistoryRegionBody({
  value,
  loadingMore,
  onLoadMore,
}: {
  value: QuestionHistoryView;
  loadingMore: boolean;
  onLoadMore: () => void;
}) {
  if (value.status !== "ready" || !value.question || !value.lifecycle) {
    return (
      <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/65 p-3.5 space-y-2 text-[12px]">
        <div className="font-semibold text-[13px] text-mr-ink">
          {value.status === "absent"
            ? "未找到已立项研究问题"
            : "问题历史暂不可用"}
        </div>
        <details className="rounded-[9px] border border-mr-divider bg-white px-2.5 py-1.5 text-[12px]">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            技术详情
          </summary>
          <div className="mt-1.5 font-mono text-mr-ink break-all">
            {value.reason?.code ?? "question_history_unavailable"}
          </div>
        </details>
      </div>
    );
  }

  const doc = value.question.content.document;
  const lifecycleLabel =
    value.lifecycle.status === "active"
      ? "进行中"
      : value.lifecycle.status === "pruned"
        ? "已移出"
        : value.lifecycle.status;

  const actionMeta = (action: "accepted" | "prune" | "restore") => {
    switch (action) {
      case "accepted":
        return { label: "立项接纳", tone: "committed" as const, dot: "bg-[#156B54]" };
      case "prune":
        return { label: "移出支线", tone: "caution" as const, dot: "bg-[#9A4E07]" };
      case "restore":
        return { label: "恢复支线", tone: "accent" as const, dot: "bg-[#5349D6]" };
    }
  };

  return (
    <div className="space-y-3 text-[12px]">
      <div className="rounded-[12px] border border-mr-divider bg-white p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold text-mr-ink-secondary">
            已立项问题内容 · {lifecycleLabel}（版本 {value.lifecycle.revision}）
          </span>
          <Badge tone={value.lifecycle.status === "active" ? "committed" : "cancelled"}>
            r{value.lifecycle.revision}
          </Badge>
        </div>
        <h4 className="m-0 text-[13.5px] font-semibold text-mr-ink">{doc.title}</h4>
        <p className="m-0 leading-[1.55] text-mr-ink-secondary">{doc.objective}</p>
        {doc.completion_criteria ? (
          <div className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 space-y-0.5">
            <div className="font-semibold text-mr-ink-secondary">完成标准</div>
            <p className="m-0 leading-[1.5] text-mr-ink">{doc.completion_criteria}</p>
          </div>
        ) : null}
        {doc.background ? (
          <div className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 space-y-0.5">
            <div className="font-semibold text-mr-ink-secondary">背景上下文</div>
            <p className="m-0 leading-[1.5] text-mr-ink-secondary">{doc.background}</p>
          </div>
        ) : null}
        {doc.scope_and_constraints ? (
          <div className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 space-y-0.5">
            <div className="font-semibold text-mr-ink-secondary">范围与约束</div>
            <p className="m-0 leading-[1.5] text-mr-ink-secondary">
              {doc.scope_and_constraints}
            </p>
          </div>
        ) : null}

        <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle/70 px-2.5 py-1.5 text-[12px]">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            技术详情
          </summary>
          <dl className="mt-1.5 mb-0 space-y-1">
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">问题标识</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.question.question_ref}（父题：{value.question.parent_question_ref ?? "根节点"}）
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">生命周期</dt>
              <dd className="m-0 font-mono text-mr-ink">
                {value.lifecycle.status} · r{value.lifecycle.revision}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">内容编号</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.question.content.content_ref}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">内容校验值</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.question.content.content_hash}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">内容回执</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.question.receipts.content_acceptance.receipt_ref}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-mr-ink-muted shrink-0">立项回执</dt>
              <dd className="m-0 font-mono text-mr-ink break-all">
                {value.question.receipts.question_acceptance.receipt_ref}
              </dd>
            </div>
          </dl>
        </details>
      </div>

      <ol className="relative m-0 pl-5 list-none space-y-2.5 before:absolute before:left-[7px] before:top-2 before:bottom-2 before:w-[2px] before:bg-mr-divider">
        {value.events.map((event) => {
          const meta = actionMeta(event.action);
          const ts = formatTimestamp(event.recorded_at);
          return (
            <li
              key={`${event.action}:${event.record_ref}:${event.lifecycle_revision}`}
              className="relative rounded-[11px] border border-mr-divider bg-mr-surface-subtle/50 p-2.5 space-y-1.5"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "absolute -left-[18px] top-3.5 h-2.5 w-2.5 rounded-full ring-2 ring-white",
                  meta.dot,
                )}
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={meta.tone}>{meta.label}</Badge>
                  <span className="font-mono font-semibold text-mr-ink mr-tabular">
                    生命周期 r{event.lifecycle_revision}
                  </span>
                </div>
                {ts ? (
                  <span className="font-mono text-mr-ink-muted mr-tabular">
                    {ts}
                  </span>
                ) : null}
              </div>
              <p className="m-0 text-mr-ink-secondary">
                影响节点数：{event.affected_question_refs.length} 项
              </p>
              <details className="rounded-[8px] border border-mr-divider bg-white px-2.5 py-1.5 text-[12px]">
                <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                  技术详情
                </summary>
                <dl className="mt-1.5 mb-0 space-y-1">
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">记录标识</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {event.record_ref}
                    </dd>
                  </div>
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">核验回执</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {event.receipt_ref}
                    </dd>
                  </div>
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">回执校验值</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {event.receipt_hash}
                    </dd>
                  </div>
                  {event.prune_record_ref ? (
                    <div className="flex flex-wrap gap-x-2">
                      <dt className="text-mr-ink-muted shrink-0">移出记录</dt>
                      <dd className="m-0 font-mono text-mr-ink break-all">
                        {event.prune_record_ref}
                      </dd>
                    </div>
                  ) : null}
                  {event.restore_record_ref ? (
                    <div className="flex flex-wrap gap-x-2">
                      <dt className="text-mr-ink-muted shrink-0">恢复记录</dt>
                      <dd className="m-0 font-mono text-mr-ink break-all">
                        {event.restore_record_ref}
                      </dd>
                    </div>
                  ) : null}
                  <div className="flex flex-wrap gap-x-2">
                    <dt className="text-mr-ink-muted shrink-0">影响节点</dt>
                    <dd className="m-0 font-mono text-mr-ink break-all">
                      {event.affected_question_refs.join(", ")}
                    </dd>
                  </div>
                </dl>
              </details>
            </li>
          );
        })}
      </ol>

      {value.has_more ? (
        <Button
          variant="outline"
          size="sm"
          disabled={loadingMore}
          onClick={onLoadMore}
          className="w-full"
        >
          {loadingMore
            ? "正在读取下一页…"
            : `继续读取历史（已显示 ${value.events.length} / ${value.total_count}）`}
        </Button>
      ) : null}
    </div>
  );
}

export function QuestionTreeView({
  data,
  stillMotion,
  selectedNodeRef,
  inspectorTab,
  manualParentRef,
  onSelectNode,
  onOpenManualCreation,
  onDiscussWithCompanion,
  onBackToOverview,
  onToast,
}: QuestionTreeWorkspaceProps) {
  const snapshot = data.snapshot;
  const projection = snapshot?.question_tree ?? null;
  const rawItems: readonly QuestionTreeItem[] =
    projection && projection.status === "ready" ? projection.items : [];
  const graphRevision = snapshot?.owners?.research_graph?.revision ?? null;
  const manualCreationReady = Boolean(
    snapshot?.manual_question_creation?.status === "ready" &&
      projection?.status === "ready",
  );
  const autonomousCurrent = snapshot?.autonomous_creation?.current ?? null;
  const researchControl = snapshot?.research_control ?? null;

  const [viewMode, setViewMode] = React.useState<ViewMode>(() =>
    typeof window !== "undefined" && window.matchMedia(OUTLINE_MEDIA_QUERY).matches
      ? "outline"
      : "canvas",
  );
  const [filter, setFilter] = React.useState<LifecycleFilter>("all");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [inspectorOpen, setInspectorOpen] = React.useState(true);
  const [hoveredRef, setHoveredRef] = React.useState<string | null>(null);

  // Local fallback selection when selectedNodeRef is not yet pinned in URL
  const [localSelectedRef, setLocalSelectedRef] = React.useState<string | null>(
    () =>
      selectedNodeRef ??
      rawItems.find(isCurrentQuestion)?.question_ref ??
      rawItems[0]?.question_ref ??
      null,
  );

  React.useEffect(() => {
    if (selectedNodeRef && rawItems.some((item) => item.question_ref === selectedNodeRef)) {
      setLocalSelectedRef(selectedNodeRef);
      setInspectorOpen(true);
      return;
    }
    if (!localSelectedRef || !rawItems.some((item) => item.question_ref === localSelectedRef)) {
      const next =
        rawItems.find(isCurrentQuestion)?.question_ref ??
        rawItems[0]?.question_ref ??
        null;
      setLocalSelectedRef(next);
    }
  }, [rawItems, selectedNodeRef, localSelectedRef]);

  const effectiveSelectedRef =
    selectedNodeRef && rawItems.some((i) => i.question_ref === selectedNodeRef)
      ? selectedNodeRef
      : localSelectedRef;

  const selected = React.useMemo(
    () => rawItems.find((item) => item.question_ref === effectiveSelectedRef) ?? null,
    [rawItems, effectiveSelectedRef],
  );

  const foregroundNode = React.useMemo(
    () => rawItems.find(isCurrentQuestion) ?? null,
    [rawItems],
  );

  const activeTab: InspectorTabKey = inspectorTab ?? "overview";

  // Responsive outline fallback on narrow screens
  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const media = window.matchMedia(OUTLINE_MEDIA_QUERY);
    const onChange = () => {
      if (media.matches) setViewMode("outline");
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  // Filtered nodes & layout
  const visibleItems = React.useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return rawItems.filter((item) => {
      if (filter === "active" && item.lifecycle_status !== "active") return false;
      if (filter === "pruned" && item.lifecycle_status !== "pruned") return false;
      if (!q) return true;
      return (
        (item.title ?? "").toLowerCase().includes(q) ||
        (item.objective ?? "").toLowerCase().includes(q) ||
        item.question_ref.toLowerCase().includes(q)
      );
    });
  }, [rawItems, filter, searchQuery]);

  const layout = React.useMemo(() => computeTreeLayout(visibleItems), [visibleItems]);

  const counts = React.useMemo(() => {
    let active = 0;
    let pruned = 0;
    for (const item of rawItems) {
      if (item.lifecycle_status === "active") active += 1;
      else if (item.lifecycle_status === "pruned") pruned += 1;
    }
    return { total: rawItems.length, active, pruned };
  }, [rawItems]);

  const activeLineage = React.useMemo(
    () => collectLineageRefs(visibleItems, hoveredRef ?? effectiveSelectedRef),
    [visibleItems, hoveredRef, effectiveSelectedRef],
  );

  // Canvas Pan & Zoom
  const canvasRef = React.useRef<HTMLDivElement | null>(null);
  const dragRef = React.useRef<null | {
    pointerId: number;
    clientX: number;
    clientY: number;
    startX: number;
    startY: number;
  }>(null);
  const [dragging, setDragging] = React.useState(false);
  const [viewport, setViewport] = React.useState({ width: 760, height: 420 });
  const [transform, setTransform] = React.useState({ x: 0, y: 0, scale: 0.92 });

  const fitCanvas = React.useCallback(() => {
    const el = canvasRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const w = Math.max(1, rect.width);
    const h = Math.max(1, rect.height);
    setViewport((prev) =>
      Math.abs(prev.width - w) < 0.5 && Math.abs(prev.height - h) < 0.5
        ? prev
        : { width: w, height: h },
    );
    const scale = clampScale(
      Math.min(1, Math.min((w - 36) / layout.width, (h - 32) / layout.height)),
    );
    setTransform({
      scale,
      x: (w - layout.width * scale) / 2,
      y: Math.max(12, (h - layout.height * scale) / 2),
    });
  }, [layout.width, layout.height]);

  React.useLayoutEffect(() => {
    if (viewMode !== "canvas" || layout.nodes.length === 0) return;
    fitCanvas();
    const el = canvasRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => fitCanvas());
    ro.observe(el);
    return () => ro.disconnect();
  }, [fitCanvas, viewMode, inspectorOpen, layout.nodes.length]);

  const focusNode = React.useCallback(
    (ref: string, moveDomFocus = false) => {
      const node = layout.byRef.get(ref);
      const el = canvasRef.current;
      if (node && el && viewMode === "canvas") {
        const rect = el.getBoundingClientRect();
        setTransform((prev) => ({
          ...prev,
          x: rect.width / 2 - (node.x + NODE_W / 2) * prev.scale,
          y: rect.height / 2 - (node.y + NODE_H / 2) * prev.scale,
        }));
      }
      if (moveDomFocus) {
        requestAnimationFrame(() => {
          const target = document.querySelector<HTMLElement>(
            `[data-question-ref="${CSS.escape(ref)}"]`,
          );
          target?.focus({ preventScroll: true });
          if (viewMode === "outline") target?.scrollIntoView({ block: "nearest" });
        });
      }
    },
    [layout.byRef, viewMode],
  );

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

  const handleWheel = (event: React.WheelEvent<HTMLDivElement>) => {
    if (viewMode !== "canvas") return;
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    const px = event.clientX - rect.left;
    const py = event.clientY - rect.top;
    setTransform((prev) => {
      const nextScale = clampScale(prev.scale * Math.exp(-event.deltaY * 0.0012));
      const ratio = nextScale / prev.scale;
      return {
        scale: nextScale,
        x: px - (px - prev.x) * ratio,
        y: py - (py - prev.y) * ratio,
      };
    });
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (viewMode !== "canvas") return;
    if ((event.target as HTMLElement).closest("button,[data-question-node]")) return;
    dragRef.current = {
      pointerId: event.pointerId,
      clientX: event.clientX,
      clientY: event.clientY,
      startX: transform.x,
      startY: transform.y,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    setDragging(true);
    setTransform((prev) => ({
      ...prev,
      x: drag.startX + (event.clientX - drag.clientX),
      y: drag.startY + (event.clientY - drag.clientY),
    }));
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const handleSelectQuestion = React.useCallback(
    (questionRef: string, tab?: "evidence" | "history" | null) => {
      setLocalSelectedRef(questionRef);
      setInspectorOpen(true);
      onSelectNode(questionRef, tab);
    },
    [onSelectNode],
  );

  // PR #364 anti-regression: NEVER hijack Enter/Space on nested action buttons!
  const handleNodeKeyDown = React.useCallback(
    (event: React.KeyboardEvent<HTMLElement>, questionRef: string) => {
      if (event.target !== event.currentTarget) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        handleSelectQuestion(questionRef);
        return;
      }
      const idx = layout.nodes.findIndex((item) => item.question_ref === questionRef);
      if (idx < 0) return;
      const nextIdx =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? layout.nodes.length - 1
            : event.key === "ArrowRight" || event.key === "ArrowDown"
              ? Math.min(layout.nodes.length - 1, idx + 1)
              : event.key === "ArrowLeft" || event.key === "ArrowUp"
                ? Math.max(0, idx - 1)
                : idx;
      if (nextIdx === idx) return;
      event.preventDefault();
      const next = layout.nodes[nextIdx];
      handleSelectQuestion(next.question_ref);
      focusNode(next.question_ref, true);
    },
    [focusNode, handleSelectQuestion, layout.nodes],
  );

  // Evidence / History real backend queries
  const inspectorAbortRef = React.useRef<AbortController | null>(null);
  const [inspectorQuery, setInspectorQuery] =
    React.useState<InspectorQueryState | null>(null);
  const [historyLoadingMore, setHistoryLoadingMore] = React.useState(false);

  const selectedBasisKey = selected ? questionInspectorBasis(selected) : null;

  const loadInspectorQuery = React.useCallback(
    async (mode: "evidence" | "history", question: QuestionTreeItem) => {
      const basisKey = questionInspectorBasis(question);
      inspectorAbortRef.current?.abort();
      const controller = new AbortController();
      inspectorAbortRef.current = controller;
      setHistoryLoadingMore(false);
      setInspectorQuery({
        mode,
        status: "loading",
        questionRef: question.question_ref,
        basisKey,
      });

      try {
        if (mode === "evidence") {
          const value = validateEvidenceResponse(
            await fetchQuestionEvidence(question.question_ref, controller.signal),
            question,
          );
          if (!controller.signal.aborted) {
            setInspectorQuery({
              mode: "evidence",
              status: "ready",
              questionRef: question.question_ref,
              basisKey,
              value,
            });
          }
        } else {
          const value = validateHistoryResponse(
            await fetchQuestionHistory(question.question_ref, {
              offset: 0,
              limit: 50,
              signal: controller.signal,
            }),
            question,
          );
          if (!controller.signal.aborted) {
            setInspectorQuery({
              mode: "history",
              status: "ready",
              questionRef: question.question_ref,
              basisKey,
              value,
            });
          }
        }
      } catch (caught) {
        if (!controller.signal.aborted) {
          setInspectorQuery({
            mode,
            status: "error",
            questionRef: question.question_ref,
            basisKey,
            code:
              caught instanceof ProductError
                ? caught.code
                : caught instanceof Error
                  ? caught.message
                  : "question_query_failed",
          });
        }
      }
    },
    [],
  );

  const loadMoreHistory = React.useCallback(async () => {
    if (
      !selected ||
      inspectorQuery?.status !== "ready" ||
      inspectorQuery.mode !== "history" ||
      !inspectorQuery.value.has_more ||
      historyLoadingMore
    ) {
      return;
    }
    inspectorAbortRef.current?.abort();
    const controller = new AbortController();
    inspectorAbortRef.current = controller;
    setHistoryLoadingMore(true);
    try {
      const current = inspectorQuery.value;
      const next = validateHistoryResponse(
        await fetchQuestionHistory(selected.question_ref, {
          offset: current.offset + current.events.length,
          limit: current.limit,
          signal: controller.signal,
        }),
        selected,
      );
      if (
        next.status !== "ready" ||
        next.offset !== current.offset + current.events.length ||
        next.total_count !== current.total_count
      ) {
        throw new Error("question_history_page_invalid");
      }
      if (!controller.signal.aborted) {
        setInspectorQuery({
          mode: "history",
          status: "ready",
          questionRef: selected.question_ref,
          basisKey: questionInspectorBasis(selected),
          value: {
            ...next,
            offset: current.offset,
            events: [...current.events, ...next.events],
          },
        });
      }
    } catch (caught) {
      if (!controller.signal.aborted) {
        setInspectorQuery({
          mode: "history",
          status: "error",
          questionRef: selected.question_ref,
          basisKey: questionInspectorBasis(selected),
          code:
            caught instanceof ProductError
              ? caught.code
              : caught instanceof Error
                ? caught.message
                : "question_history_failed",
        });
      }
    } finally {
      if (!controller.signal.aborted) setHistoryLoadingMore(false);
    }
  }, [historyLoadingMore, inspectorQuery, selected]);

  React.useEffect(() => {
    if (!selected || activeTab === "overview") {
      inspectorAbortRef.current?.abort();
      setHistoryLoadingMore(false);
      return;
    }
    if (
      inspectorQuery?.mode === activeTab &&
      inspectorQuery.questionRef === selected.question_ref &&
      inspectorQuery.basisKey === selectedBasisKey
    ) {
      return;
    }
    void loadInspectorQuery(activeTab, selected);
  }, [
    activeTab,
    inspectorQuery?.basisKey,
    inspectorQuery?.mode,
    inspectorQuery?.questionRef,
    loadInspectorQuery,
    selected,
    selectedBasisKey,
  ]);

  React.useEffect(() => () => inspectorAbortRef.current?.abort(), []);

  // Lifecycle control dialog (Prune / Restore via real HumanCommand flow)
  const [controlDialog, setControlDialog] = React.useState<{
    action: "prune" | "restore";
    node: QuestionTreeItem;
    pruneRecordRef?: string;
    rootQuestionRef?: string;
    affectedQuestionRefs?: string[];
  } | null>(null);
  const [controlReason, setControlReason] = React.useState("");
  const [controlBusy, setControlBusy] = React.useState(false);
  const [controlError, setControlError] = React.useState<string | null>(null);

  const matchingPruneRecord = React.useMemo(() => {
    if (!selected || !researchControl) return null;
    return (
      researchControl.recovery_records.find(
        (rec) =>
          rec.root_question_ref === selected.question_ref ||
          rec.affected_question_refs.includes(selected.question_ref),
      ) ?? null
    );
  }, [researchControl, selected]);

  const canPruneSelected = Boolean(
    selected &&
      selected.lifecycle_status === "active" &&
      manualParentRef === null &&
      researchControl?.status === "ready" &&
      researchControl.foreground?.quest_ref === selected.quest_ref &&
      researchControl.actions.includes("prune"),
  );

  const canRestoreSelected = Boolean(
    selected &&
      selected.lifecycle_status === "pruned" &&
      manualParentRef === null &&
      matchingPruneRecord &&
      researchControl?.status === "ready" &&
      researchControl.foreground?.quest_ref === selected.quest_ref &&
      researchControl.actions.includes("restore"),
  );

  const openControlDialog = (action: "prune" | "restore", node: QuestionTreeItem) => {
    const pruneRecord =
      action === "restore"
        ? (matchingPruneRecord &&
            (matchingPruneRecord.root_question_ref === node.question_ref ||
              matchingPruneRecord.affected_question_refs.includes(node.question_ref))
            ? matchingPruneRecord
            : researchControl?.recovery_records.find(
                (rec) =>
                  rec.root_question_ref === node.question_ref ||
                  rec.affected_question_refs.includes(node.question_ref),
              ) ?? null)
        : null;
    if (action === "restore" && !pruneRecord) {
      return;
    }
    setControlError(null);
    setControlReason(
      action === "prune"
        ? "当前阶段聚焦更高收益主线，暂移出活跃树（历史证据完整保留，可随时恢复）。"
        : "根据最新研究进展重新启用该分支并纳入后续轮次考量。",
    );
    setControlDialog({
      action,
      node,
      pruneRecordRef: pruneRecord?.prune_record_ref,
      rootQuestionRef: pruneRecord?.root_question_ref,
      affectedQuestionRefs:
        action === "restore"
          ? pruneRecord?.affected_question_refs &&
            pruneRecord.affected_question_refs.length > 0
            ? [...pruneRecord.affected_question_refs]
            : [pruneRecord?.root_question_ref ?? node.question_ref]
          : undefined,
    });
  };

  const executeLifecycleControl = async () => {
    if (!controlDialog || controlBusy) return;
    const foreground = researchControl?.foreground;
    if (
      researchControl?.status !== "ready" ||
      !foreground ||
      controlDialog.node.quest_ref !== foreground.quest_ref
    ) {
      setControlError("当前前台研究控制上下文不可用，请刷新状态后重试。");
      return;
    }
    if (
      controlDialog.action === "restore" &&
      (!controlDialog.rootQuestionRef || !controlDialog.pruneRecordRef)
    ) {
      setControlError("缺少待恢复剪枝分支的记录信息，请刷新状态后重试。");
      return;
    }
    setControlBusy(true);
    setControlError(null);
    try {
      const targetPayload =
        controlDialog.action === "prune"
          ? {
              quest_ref: foreground.quest_ref,
              cycle_ref: foreground.cycle_ref,
              question_ref: foreground.question_ref,
              epoch: foreground.epoch,
              target_question_ref: controlDialog.node.question_ref,
            }
          : {
              quest_ref: foreground.quest_ref,
              cycle_ref: foreground.cycle_ref,
              question_ref: foreground.question_ref,
              epoch: foreground.epoch,
              target_question_ref: controlDialog.rootQuestionRef,
              prune_record_ref: controlDialog.pruneRecordRef,
            };

      let cmd = await createHumanCommand(`quest:${foreground.quest_ref}`, {
        command_kind: "research_control",
        payload: {
          action: controlDialog.action,
          target: targetPayload,
          reason:
            controlReason.trim() ||
            (controlDialog.action === "prune"
              ? "operator_requested_prune"
              : "operator_requested_restore"),
        },
      });
      cmd = await previewHumanCommand(cmd);
      cmd = await confirmHumanCommand(cmd);
      await executeHumanCommand(cmd);
      await data.refreshAll();
      onToast(
        controlDialog.action === "prune"
          ? "已将该研究问题分支移出活跃问题树（历史证据完整保留）。"
          : "已恢复保留该研究问题分支。",
        "committed",
      );
      setControlDialog(null);
    } catch (caught) {
      const code =
        caught instanceof ProductError
          ? caught.code
          : caught instanceof Error
            ? caught.message
            : "research_control_failed";
      setControlError(`控制命令未能完成（${code}），请刷新状态后重试。`);
    } finally {
      setControlBusy(false);
    }
  };

  const affectedRefsForControl = React.useMemo(() => {
    if (!controlDialog) return [];
    return controlDialog.action === "prune"
      ? collectSubtreeRefs(rawItems, controlDialog.node.question_ref)
      : (controlDialog.affectedQuestionRefs ?? [
          controlDialog.rootQuestionRef ?? controlDialog.node.question_ref,
        ]);
  }, [controlDialog, rawItems]);

  const affectedQuestionsForControl = React.useMemo(() => {
    const byRef = new Map(rawItems.map((item) => [item.question_ref, item]));
    return affectedRefsForControl.map((ref) => {
      const matched = byRef.get(ref);
      return {
        question_ref: ref,
        title: matched?.title ?? matched?.objective ?? ref,
      };
    });
  }, [affectedRefsForControl, rawItems]);

  // Minimap projection
  const miniW = 152;
  const miniH = 88;
  const miniSX = miniW / Math.max(1, layout.width);
  const miniSY = miniH / Math.max(1, layout.height);
  const miniVP = {
    x: Math.max(0, (-transform.x / transform.scale) * miniSX),
    y: Math.max(0, (-transform.y / transform.scale) * miniSY),
    w: Math.max(12, Math.min(miniW, (viewport.width / transform.scale) * miniSX)),
    h: Math.max(10, Math.min(miniH, (viewport.height / transform.scale) * miniSY)),
  };

  const graphLabel =
    graphRevision === null ? "结构版本暂不可用" : `结构版本 r${graphRevision}`;

  // ── Loading State ──
  if (!snapshot || projection?.loaded === false) {
    return (
      <div
        data-testid="question-tree"
        className="flex flex-col gap-3 p-4 sm:p-5 min-h-[calc(100vh-54px)]"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card">
          <div className="flex items-center gap-2">
            <GitFork className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <h1 className="m-0 text-[16px] font-semibold text-mr-ink">问题树</h1>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void data.reloadSnapshot()}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新详情</span>
            </Button>
            <Button variant="ghost" size="sm" onClick={onBackToOverview}>
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>回到总览</span>
            </Button>
          </div>
        </header>

        {autonomousCurrent ? (
          <AutonomousCreationCard
            current={autonomousCurrent}
            stillMotion={stillMotion}
          />
        ) : null}

        <div
          role="status"
          className="flex flex-1 flex-col items-center justify-center gap-3 rounded-[18px] border border-mr-border bg-white p-8 text-center shadow-mr-card"
        >
          <Loader2
            className={cn(
              "h-6 w-6 text-mr-accent-fg-soft",
              !stillMotion && "animate-spin",
            )}
            aria-hidden="true"
          />
          <div className="space-y-1 max-w-[420px]">
            <h2 className="m-0 text-[15px] font-semibold text-mr-ink">
              {data.projectionError
                ? "问题树读取失败，保留当前运行摘要"
                : "正在读取问题树与历史…"}
            </h2>
            <p className="m-0 text-[13px] text-mr-ink-secondary">
              {data.projectionError ??
                "正在同步研究图谱中的正式父子问题结构与只读投影。"}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void data.refreshAll()}
            >
              刷新详情
            </Button>
            <Button variant="ghost" size="sm" onClick={onBackToOverview}>
              回到总览
            </Button>
          </div>
        </div>
      </div>
    );
  }

  // ── Unavailable / Capability Unavailable State ──
  if (!projection || projection.status !== "ready") {
    const reasonCode =
      projection && "reason" in projection && projection.reason?.code
        ? projection.reason.code
        : "question_tree_unavailable";

    return (
      <div
        data-testid="question-tree"
        className="flex flex-col gap-3 p-4 sm:p-5 min-h-[calc(100vh-54px)]"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card">
          <div className="flex items-center gap-2">
            <GitFork className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <h1 className="m-0 text-[16px] font-semibold text-mr-ink">问题树</h1>
            <Badge tone="caution">投影暂不可用</Badge>
          </div>
          <Button variant="ghost" size="sm" onClick={onBackToOverview}>
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>回到总览</span>
          </Button>
        </header>

        {autonomousCurrent ? (
          <AutonomousCreationCard
            current={autonomousCurrent}
            stillMotion={stillMotion}
          />
        ) : null}

        <div
          role="status"
          className="flex flex-1 flex-col items-center justify-center gap-3 rounded-[18px] border border-mr-caution-border bg-white p-8 text-center shadow-mr-card"
        >
          <AlertCircle className="h-7 w-7 text-mr-caution-fg" aria-hidden="true" />
          <div className="space-y-1.5 max-w-[460px]">
            <h2 className="m-0 text-[16px] font-semibold text-mr-ink">
              {projection?.status === "capability_unavailable"
                ? "当前环境暂不支持问题树投影"
                : "问题树投影暂时不可用"}
            </h2>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              系统未伪造任何问题节点；你可以刷新状态重试，或返回总览查看当前研究进展。
            </p>
            <details className="mx-auto mt-2 max-w-[360px] rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-3 py-2 text-left text-[12px]">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                技术详情
              </summary>
              <div className="mt-1.5 font-mono text-mr-ink break-all">
                {projection?.status ?? "unavailable"} · {reasonCode}
              </div>
            </details>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void data.refreshAll()}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新状态</span>
            </Button>
            <Button variant="ghost" size="sm" onClick={onBackToOverview}>
              回到总览
            </Button>
          </div>
        </div>
      </div>
    );
  }

  // ── Empty Ready State ──
  if (rawItems.length === 0) {
    return (
      <div
        data-testid="question-tree"
        className="flex flex-col gap-3 p-4 sm:p-5 min-h-[calc(100vh-54px)]"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card">
          <div className="flex items-center gap-2">
            <GitFork className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <h1 className="m-0 text-[16px] font-semibold text-mr-ink">问题树</h1>
            <Badge tone="neutral" className="font-mono mr-tabular">
              {graphLabel}
            </Badge>
          </div>
          <Button variant="ghost" size="sm" onClick={onBackToOverview}>
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>回到总览</span>
          </Button>
        </header>

        {autonomousCurrent ? (
          <AutonomousCreationCard
            current={autonomousCurrent}
            stillMotion={stillMotion}
          />
        ) : null}

        <div
          data-testid="question-tree-empty"
          className="flex flex-1 flex-col items-center justify-center gap-3 rounded-[18px] border border-dashed border-mr-border bg-white p-8 text-center"
        >
          <GitFork className="h-7 w-7 text-mr-ink-muted" aria-hidden="true" />
          <div className="max-w-[440px] space-y-1.5">
            <h2 className="m-0 text-[16px] font-semibold text-mr-ink">
              当前研究项目还没有已接纳的问题节点
            </h2>
            <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
              完成项目立项与首问题正式接纳后，系统会在此呈现父子研究拓扑；未确认的临时草案不会冒充正式问题写入问题树。
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={onBackToOverview}>
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>回到总览</span>
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div
      data-testid="question-tree"
      className="flex flex-col gap-3 p-3.5 sm:p-4 min-h-[calc(100vh-54px)]"
    >
      {/* ── 1. Compact Header + Filter / Search / Mode / Actions ── */}
      <header className="shrink-0 rounded-[16px] border border-mr-border bg-white px-4 py-2.5 shadow-mr-card space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="inline-flex items-center gap-1.5 shrink-0">
              <GitFork className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <h1 className="m-0 text-[15px] font-semibold text-mr-ink">问题树</h1>
            </span>
            <Badge tone="neutral" className="font-mono mr-tabular">
              {graphLabel}
            </Badge>

            <div className="flex items-center gap-1">
              {(
                [
                  { id: "all", label: `全部 (${counts.total})` },
                  { id: "active", label: `已保留 (${counts.active})` },
                  { id: "pruned", label: `已移出 (${counts.pruned})` },
                ] as const
              ).map((pill) => {
                const active = filter === pill.id;
                return (
                  <button
                    key={pill.id}
                    type="button"
                    data-testid={`qtree-filter-${pill.id}`}
                    aria-pressed={active}
                    onClick={() => setFilter(pill.id)}
                    className={cn(
                      "rounded-[8px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors mr-tabular whitespace-nowrap",
                      active
                        ? "bg-mr-navy text-white font-semibold"
                        : "border border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:bg-white hover:text-mr-ink",
                    )}
                  >
                    {pill.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <div className="relative w-[188px]">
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
                    : "text-mr-ink-secondary hover:text-mr-ink",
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
                    : "text-mr-ink-secondary hover:text-mr-ink",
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
              disabled={!selected || !manualCreationReady}
              title={
                manualCreationReady
                  ? "在选中问题下创建后续研究问题"
                  : "当前项目状态暂不支持新建后续研究问题"
              }
              onClick={() => selected && onOpenManualCreation(selected.question_ref)}
            >
              <GitBranchPlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>新增后续问题</span>
            </Button>

            <Button variant="outline" size="sm" onClick={onBackToOverview}>
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>回到总览</span>
            </Button>

            {selected ? (
              <Button
                variant="ghost"
                size="sm"
                aria-label={inspectorOpen ? "隐藏详情面板" : "展开详情面板"}
                onClick={() => setInspectorOpen((prev) => !prev)}
              >
                {inspectorOpen ? (
                  <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
                )}
              </Button>
            ) : null}
          </div>
        </div>
      </header>

      {/* ── 2. Unaccepted AutonomousCreation Card (outside accepted Question topology) ── */}
      {autonomousCurrent ? (
        <AutonomousCreationCard
          current={autonomousCurrent}
          stillMotion={stillMotion}
        />
      ) : null}

      {/* ── 3. Main Split: Interactive Canvas / Outline + Side Inspector ── */}
      <div
        className={cn(
          "grid flex-1 min-h-0 gap-3",
          inspectorOpen && selected
            ? "grid-cols-1 xl:grid-cols-[minmax(0,1fr)_400px]"
            : "grid-cols-1",
        )}
      >
        {/* LEFT: Canvas or Indented Outline */}
        <section
          aria-label={viewMode === "canvas" ? "问题树交互画布" : "Quest 问题树缩进大纲"}
          className="relative flex flex-col overflow-hidden rounded-[16px] border border-mr-border bg-white shadow-mr-card min-h-[440px] xl:min-h-[560px]"
        >
          {viewMode === "canvas" ? (
            <>
              {/* Floating Canvas Controls */}
              <div
                aria-label="问题树画布工具"
                className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-[10px] border border-mr-border bg-white/95 p-1 shadow-sm backdrop-blur-sm text-[12px]"
              >
                {foregroundNode ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        handleSelectQuestion(foregroundNode.question_ref);
                        focusNode(foregroundNode.question_ref);
                      }}
                      title="定位到当前前景攻克问题"
                      className="inline-flex h-7 items-center gap-1 rounded-[7px] px-2 font-medium text-mr-accent-fg-soft hover:bg-mr-accent-soft/65 cursor-pointer"
                    >
                      <Crosshair className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>聚焦当前</span>
                    </button>
                    <span aria-hidden="true" className="h-4 w-px bg-mr-divider" />
                  </>
                ) : null}
                <button
                  type="button"
                  onClick={fitCanvas}
                  title="适配全图"
                  aria-label="适配全图"
                  className="inline-flex h-7 items-center gap-1 rounded-[7px] px-2 font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                >
                  <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>适配全图</span>
                </button>
                <button
                  type="button"
                  onClick={() => zoomBy(0.85)}
                  title="缩小画布"
                  aria-label="缩小画布"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[7px] text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                >
                  <Minus className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <span className="min-w-[40px] text-center font-mono text-[12px] text-mr-ink-secondary mr-tabular">
                  {Math.round(transform.scale * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() => zoomBy(1.18)}
                  title="放大画布"
                  aria-label="放大画布"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[7px] text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>

              {/* Subtle Legend & Pan Hint */}
              <div className="pointer-events-none absolute bottom-2.5 left-3 z-10 flex flex-wrap items-center gap-3 rounded-[9px] border border-mr-divider bg-white/92 px-2.5 py-1 text-[12px] text-mr-ink-secondary backdrop-blur-sm">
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
                  <span>已移出</span>
                </span>
                <span className="hidden lg:inline text-mr-ink-muted">
                  空白处拖拽平移 · 滚轮缩放
                </span>
              </div>

              {/* Dotted Architectural Canvas */}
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
                  <div className="flex h-full items-center justify-center p-6 text-[13px] text-mr-ink-secondary">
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

                    {layout.nodes.map((node) => {
                      const isSelected = node.question_ref === selected?.question_ref;
                      const isForeground = isCurrentQuestion(node);
                      const isPruned = node.lifecycle_status === "pruned";
                      const openHrCount = relatedOpenHumanRequestCount(node);
                      const boundStageKey = resolveStageKey(
                        node.cycle_binding.foreground?.stage,
                      );
                      const stageMeta = boundStageKey
                        ? STAGE_META[boundStageKey]
                        : null;
                      const titleText =
                        node.title ?? node.objective ?? node.question_ref;

                      return (
                        <article
                          key={node.question_ref}
                          data-question-node={node.question_ref}
                          data-question-ref={node.question_ref}
                          data-testid={`qtree-node-${node.question_ref}`}
                          data-current-question={isForeground ? "true" : undefined}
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
                          onClick={() => handleSelectQuestion(node.question_ref)}
                          onKeyDown={(e) => handleNodeKeyDown(e, node.question_ref)}
                          onMouseEnter={() => setHoveredRef(node.question_ref)}
                          onMouseLeave={() => setHoveredRef(null)}
                          className={cn(
                            "group absolute flex flex-col justify-between rounded-[14px] border p-3 text-left transition-[border-color,box-shadow,background-color] duration-150 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
                            isPruned
                              ? "border-dashed border-mr-border-strong bg-mr-surface-subtle/90 text-mr-ink-secondary"
                              : isForeground
                                ? "border-mr-accent bg-gradient-to-b from-[#F5F4FF] to-white shadow-[0_8px_24px_rgba(83,73,214,0.12)]"
                                : "border-mr-border bg-white shadow-mr-card hover:border-mr-accent-border",
                            isSelected &&
                              "ring-2 ring-mr-accent ring-offset-2 ring-offset-[#FAFBFE]",
                          )}
                        >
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
                                      node.cycle_binding.foreground?.status === "running"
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

                            <button
                              type="button"
                              disabled={!manualCreationReady}
                              aria-label={`在 ${titleText} 下新增子问题`}
                              title={
                                manualCreationReady
                                  ? "在此节点下新增后续问题"
                                  : "当前项目状态暂不支持新建后续问题"
                              }
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectQuestion(node.question_ref);
                                onOpenManualCreation(node.question_ref);
                              }}
                              className="inline-flex h-6 w-6 items-center justify-center rounded-[7px] border border-mr-border bg-white text-mr-ink-secondary hover:border-mr-accent hover:text-mr-accent-fg-soft cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed shrink-0"
                            >
                              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          </div>

                          <h3
                            className={cn(
                              "m-0 text-[13px] leading-[1.38] font-semibold line-clamp-2",
                              isPruned
                                ? "text-mr-ink-secondary line-through decoration-mr-border-strong"
                                : "text-mr-ink",
                            )}
                          >
                            {titleText}
                          </h3>

                          <div className="flex items-center justify-between gap-1.5 text-[12px] min-w-0">
                            <span className="truncate text-mr-ink-secondary">
                              {isForeground && stageMeta ? (
                                <span className="font-medium text-mr-accent-fg-soft">
                                  {stageMeta.label}阶段
                                </span>
                              ) : node.furthest_accepted_stage_result ? (
                                furthestAcceptedStageResultCopy(node)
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
                            ) : node.lifecycle_revision !== null ? (
                              <span className="font-mono text-[12px] text-mr-ink-muted shrink-0 mr-tabular">
                                r{node.lifecycle_revision}
                              </span>
                            ) : null}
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
                      aria-label="问题树小地图"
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
                          key={`mr:${n.question_ref}`}
                          x={n.x * miniSX}
                          y={n.y * miniSY}
                          width={Math.max(8, NODE_W * miniSX)}
                          height={Math.max(5, NODE_H * miniSY)}
                          rx="2"
                          fill={
                            n.question_ref === selected?.question_ref
                              ? "#5349D6"
                              : n.lifecycle_status === "pruned"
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
              aria-label="Quest 问题树缩进大纲"
              className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3.5 space-y-2 bg-[#FAFBFE]"
            >
              {layout.nodes.length === 0 ? (
                <div className="py-12 text-center text-[13px] text-mr-ink-secondary">
                  当前筛选条件下没有匹配的问题节点。
                </div>
              ) : (
                layout.nodes.map((node) => {
                  const isSelected = node.question_ref === selected?.question_ref;
                  const isForeground = isCurrentQuestion(node);
                  const isPruned = node.lifecycle_status === "pruned";
                  const lifeMeta = lifecycleStatusMeta(node);
                  const titleText =
                    node.title ?? node.objective ?? node.question_ref;

                  return (
                    <div
                      key={node.question_ref}
                      data-question-ref={node.question_ref}
                      role="treeitem"
                      aria-level={node.depth + 1}
                      aria-selected={isSelected}
                      tabIndex={isSelected ? 0 : -1}
                      style={{ marginLeft: `${Math.min(node.depth, 4) * 24}px` }}
                      onClick={() => handleSelectQuestion(node.question_ref)}
                      onKeyDown={(e) => handleNodeKeyDown(e, node.question_ref)}
                      className={cn(
                        "flex flex-wrap items-center justify-between gap-2 rounded-[12px] border px-3.5 py-2.5 cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
                        isSelected
                          ? "border-mr-accent bg-mr-accent-soft/45"
                          : isPruned
                            ? "border-dashed border-mr-border-strong bg-mr-surface-subtle"
                            : "border-mr-border bg-white hover:border-mr-accent-border",
                      )}
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                          <span className="font-medium text-mr-ink-muted">
                            {depthRoleLabel(node.depth)}
                          </span>
                          {isForeground ? <Badge tone="accent">当前攻克</Badge> : null}
                          <Badge tone={lifeMeta.tone}>{lifeMeta.label}</Badge>
                        </div>
                        <div
                          className={cn(
                            "text-[14px] font-semibold",
                            isPruned
                              ? "text-mr-ink-secondary line-through decoration-mr-border-strong"
                              : "text-mr-ink",
                          )}
                        >
                          {titleText}
                        </div>
                        {node.objective && node.objective !== titleText ? (
                          <div className="text-[12px] text-mr-ink-secondary line-clamp-2">
                            {node.objective}
                          </div>
                        ) : null}
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={(e) => {
                            e.stopPropagation();
                            onDiscussWithCompanion(
                              node.question_ref,
                              node.title ?? node.objective ?? undefined,
                            );
                          }}
                        >
                          <MessageSquareText className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>与助手讨论此题</span>
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={!manualCreationReady}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleSelectQuestion(node.question_ref);
                            onOpenManualCreation(node.question_ref);
                          }}
                        >
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>新增子问题</span>
                        </Button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </section>

        {/* RIGHT: Side Inspector with Tabs (概览 / 证据与来源 / 问题历史) */}
        {inspectorOpen && selected ? (
          <aside
            aria-label="选中问题详情面板"
            data-testid="qtree-inspector"
            className="flex flex-col overflow-hidden rounded-[16px] border border-mr-border bg-white shadow-mr-card min-h-[380px] xl:max-h-[calc(100vh-148px)]"
          >
            {/* Inspector Header */}
            <div className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/60 px-4 py-3 space-y-2.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone={lifecycleStatusMeta(selected).tone} dot>
                      {lifecycleStatusMeta(selected).label}
                    </Badge>
                    {isCurrentQuestion(selected) ? (
                      <Badge tone="accent">当前攻克</Badge>
                    ) : null}
                  </div>
                  <h2 className="m-0 text-[15px] leading-[1.4] font-semibold text-mr-ink break-words">
                    {selected.title ?? selected.objective ?? selected.question_ref}
                  </h2>
                </div>
              </div>

              {/* Segmented Tabs: 概览 / 证据与来源 / 问题历史 */}
              <div
                role="tablist"
                aria-label="问题详情页签"
                className="grid grid-cols-3 rounded-[10px] border border-mr-border bg-mr-surface-muted/80 p-0.5 text-[12px]"
              >
                {(
                  [
                    { id: "overview", label: "概览", icon: FileText },
                    { id: "evidence", label: "证据与来源", icon: FolderSearch },
                    { id: "history", label: "问题历史", icon: History },
                  ] as const
                ).map((tab) => {
                  const Icon = tab.icon;
                  const active = activeTab === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      data-testid={`qtree-tab-${tab.id}`}
                      onClick={() =>
                        handleSelectQuestion(
                          selected.question_ref,
                          tab.id === "overview" ? null : tab.id,
                        )
                      }
                      className={cn(
                        "inline-flex items-center justify-center gap-1 rounded-[8px] px-2 py-1.5 font-medium cursor-pointer transition-colors whitespace-nowrap",
                        active
                          ? "bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                          : "text-mr-ink-secondary hover:text-mr-ink",
                      )}
                    >
                      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{tab.label}</span>
                      {tab.id === "history" ? (
                        <MetaTrace variant="entry" className="h-3.5 w-3.5" />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Inspector Scrollable Body */}
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-4 space-y-3.5">
              {/* TAB 1: 概览 */}
              {activeTab === "overview" ? (
                <div className="space-y-3.5 text-[12px]">
                  <div className="space-y-1">
                    <div className="font-semibold text-mr-ink-muted">
                      核心目标与研究问题
                    </div>
                    <p className="m-0 text-[13px] leading-[1.6] text-mr-ink">
                      {selected.objective ?? "公开投影未附带目标正文，可切换至「问题历史」查看已立项完整定义。"}
                    </p>
                  </div>

                  {/* Primary Action Buttons */}
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="primary"
                      size="sm"
                      data-testid="qtree-discuss-btn"
                      onClick={() =>
                        onDiscussWithCompanion(
                          selected.question_ref,
                          selected.title ?? selected.objective ?? undefined,
                        )
                      }
                    >
                      <MessageSquareText className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>与助手讨论此题</span>
                    </Button>

                    <Button
                      variant="outline"
                      size="sm"
                      disabled={!manualCreationReady}
                      onClick={() => onOpenManualCreation(selected.question_ref)}
                    >
                      <GitBranchPlus className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>新增后续问题</span>
                    </Button>

                    <Button variant="ghost" size="sm" onClick={onBackToOverview}>
                      <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>回到总览</span>
                    </Button>

                    {canPruneSelected ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="qtree-prune-btn"
                        onClick={() => openControlDialog("prune", selected)}
                        className="text-mr-ink-secondary hover:bg-mr-caution-bg hover:text-mr-caution-fg"
                      >
                        <Scissors className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>剪枝移出</span>
                      </Button>
                    ) : null}

                    {canRestoreSelected ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        data-testid="qtree-restore-btn"
                        onClick={() => openControlDialog("restore", selected)}
                      >
                        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>恢复保留</span>
                      </Button>
                    ) : null}
                  </div>

                  {/* Owner-Projected Readable Facts (NO 64-hex hashes!) */}
                  <div className="grid grid-cols-1 gap-2">
                    <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/55 p-2.5 space-y-0.5">
                      <div className="text-mr-ink-muted">本轮研究绑定</div>
                      <div className="font-semibold text-mr-ink">
                        {cycleBindingCopy(selected)}
                      </div>
                    </div>

                    <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/55 p-2.5 space-y-0.5">
                      <div className="text-mr-ink-muted">最远已接纳阶段结果</div>
                      <div className="font-semibold text-mr-ink">
                        {furthestAcceptedStageResultCopy(selected)}
                      </div>
                    </div>

                    <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/55 p-2.5 space-y-1">
                      <div className="text-mr-ink-muted">关联待你回应事项</div>
                      <div className="font-semibold text-mr-ink">
                        {relatedHumanRequestCopy(selected)}
                      </div>
                      {selected.related_human_requests.status === "ready" &&
                      selected.related_human_requests.items.length > 0 ? (
                        <ul className="m-0 pt-1 pl-4 space-y-0.5 text-mr-ink-secondary">
                          {selected.related_human_requests.items.map((req) => (
                            <li key={req.request_ref}>
                              {humanRequestKindLabel(req.kind)}（{req.status}）
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                  </div>

                  {/* PR #364 Anti-Regression: ALL 64-hex content_hash & RG/RM receipt details strictly inside collapsed <details><summary>技术详情</summary> */}
                  <details className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/75 px-3 py-2 text-[12px]">
                    <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                      技术详情
                    </summary>
                    <dl className="mt-2 mb-0 space-y-1.5">
                      <div>
                        <dt className="text-mr-ink-muted">问题标识 / 图谱拓扑</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {selected.question_ref}（父题：{selected.parent_question_ref ?? "Quest 根问题"} · {graphLabel}）
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted">内容标识与校验值（RM）</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {selected.content_ref} · {selected.content_hash}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted">立项回执与契约（RG）</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {selected.question_receipt_ref} · {selected.schema_ref}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted">本轮绑定详情</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {cycleBindingTechnicalCopy(selected)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted">关联请求详情</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {relatedHumanRequestTechnicalCopy(selected)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted">最远已接纳结果详情</dt>
                        <dd className="m-0 font-mono text-mr-ink break-all">
                          {furthestAcceptedStageResultTechnicalCopy(selected)}
                        </dd>
                      </div>
                    </dl>
                  </details>
                </div>
              ) : null}

              {/* TAB 2: 证据与来源 */}
              {activeTab === "evidence" ? (
                <section
                  role="region"
                  aria-label="问题证据与来源"
                  data-testid="qtree-evidence-panel"
                  data-query-status={
                    inspectorQuery?.mode === "evidence"
                      ? inspectorQuery.status
                      : "loading"
                  }
                  className="space-y-3"
                >
                  {!inspectorQuery ||
                  inspectorQuery.mode !== "evidence" ||
                  inspectorQuery.status === "loading" ? (
                    <div className="flex items-center gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 p-3.5 text-[12px] text-mr-ink-secondary">
                      <Loader2
                        className={cn(
                          "h-4 w-4 text-mr-accent-fg-soft shrink-0",
                          !stillMotion && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      <span>正在读取问题证据与来源…</span>
                    </div>
                  ) : inspectorQuery.status === "error" ? (
                    <div className="rounded-[12px] border border-mr-blocker-border bg-mr-blocker-bg/60 p-3.5 space-y-2 text-[12px]">
                      <div className="font-semibold text-mr-blocker-fg">
                        问题证据与来源读取失败
                      </div>
                      <details className="rounded-[8px] border border-mr-divider bg-white px-2.5 py-1.5">
                        <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                          技术详情
                        </summary>
                        <div className="mt-1 font-mono text-mr-ink break-all">
                          {inspectorQuery.code}
                        </div>
                      </details>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void loadInspectorQuery("evidence", selected)}
                      >
                        重试读取
                      </Button>
                    </div>
                  ) : (
                    <EvidenceRegionBody value={inspectorQuery.value} />
                  )}
                </section>
              ) : null}

              {/* TAB 3: 问题历史 */}
              {activeTab === "history" ? (
                <section
                  role="region"
                  aria-label="问题历史"
                  data-testid="qtree-history-panel"
                  data-query-status={
                    inspectorQuery?.mode === "history"
                      ? inspectorQuery.status
                      : "loading"
                  }
                  className="space-y-3"
                >
                  {!inspectorQuery ||
                  inspectorQuery.mode !== "history" ||
                  inspectorQuery.status === "loading" ? (
                    <div className="flex items-center gap-2 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 p-3.5 text-[12px] text-mr-ink-secondary">
                      <Loader2
                        className={cn(
                          "h-4 w-4 text-mr-accent-fg-soft shrink-0",
                          !stillMotion && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      <span>正在读取问题历史…</span>
                    </div>
                  ) : inspectorQuery.status === "error" ? (
                    <div className="rounded-[12px] border border-mr-blocker-border bg-mr-blocker-bg/60 p-3.5 space-y-2 text-[12px]">
                      <div className="font-semibold text-mr-blocker-fg">
                        问题历史读取失败
                      </div>
                      <details className="rounded-[8px] border border-mr-divider bg-white px-2.5 py-1.5">
                        <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                          技术详情
                        </summary>
                        <div className="mt-1 font-mono text-mr-ink break-all">
                          {inspectorQuery.code}
                        </div>
                      </details>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void loadInspectorQuery("history", selected)}
                      >
                        重试读取
                      </Button>
                    </div>
                  ) : (
                    <HistoryRegionBody
                      value={inspectorQuery.value}
                      loadingMore={historyLoadingMore}
                      onLoadMore={() => void loadMoreHistory()}
                    />
                  )}
                </section>
              ) : null}
            </div>
          </aside>
        ) : null}
      </div>

      {/* ── Lifecycle Control Confirmation Dialog (Prune / Restore) ── */}
      <Dialog
        open={Boolean(controlDialog)}
        onOpenChange={(open) => {
          if (!open && !controlBusy) {
            setControlDialog(null);
            setControlError(null);
          }
        }}
      >
        <DialogContent
          data-testid="qtree-control-dialog"
          className="max-w-[min(560px,calc(100vw-2rem))]"
        >
          {controlDialog ? (
            <>
              <DialogHeader>
                <div className="flex items-center gap-2 mb-0.5">
                  <Badge
                    tone={controlDialog.action === "prune" ? "caution" : "accent"}
                  >
                    {controlDialog.action === "prune"
                      ? "分支控制 · 剪枝移出"
                      : "分支控制 · 恢复保留"}
                  </Badge>
                  <span className="font-mono text-[12px] text-mr-ink-muted">
                    {controlDialog.node.question_ref}
                  </span>
                </div>
                <DialogTitle>
                  {controlDialog.action === "prune"
                    ? "确认将此问题分支移出活跃问题树？"
                    : "确认恢复保留此问题分支？"}
                </DialogTitle>
                <DialogDescription>
                  {controlDialog.node.title ??
                    controlDialog.node.objective ??
                    controlDialog.node.question_ref}
                </DialogDescription>
              </DialogHeader>

              <div className="mt-3 space-y-3 text-[12px]">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div className="rounded-[11px] border border-mr-caution-border/75 bg-mr-caution-bg/45 p-3 space-y-1">
                    <div className="font-semibold text-mr-caution-fg">将发生什么</div>
                    <ul className="m-0 pl-4 space-y-1 text-mr-ink">
                      {controlDialog.action === "prune" ? (
                        <>
                          <li>
                            将 {affectedRefsForControl.length} 个问题节点标记为已移出（含其下属子分支）
                          </li>
                          <li>后续新轮次不再自动调度该支线</li>
                        </>
                      ) : (
                        <>
                          <li>
                            将该次剪枝涉及的 {affectedQuestionsForControl.length} 个问题节点一并恢复为活跃保留状态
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
                      <li>随时可在问题树中复查完整历史或重新恢复</li>
                    </ul>
                  </div>
                </div>

                {controlDialog.action === "restore" ? (
                  <div
                    data-testid="qtree-restore-affected-list"
                    className="rounded-[11px] border border-mr-accent-border/80 bg-mr-accent-soft/45 p-3 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-mr-ink">
                        本次恢复涉及的剪枝分支范围（共 {affectedQuestionsForControl.length} 题）
                      </span>
                      {controlDialog.rootQuestionRef ? (
                        <span className="font-mono text-[12px] text-mr-ink-muted">
                          分支根：{controlDialog.rootQuestionRef}
                        </span>
                      ) : null}
                    </div>
                    <ul className="m-0 p-0 list-none space-y-1.5 max-h-[168px] overflow-y-auto mr-pane-scroll">
                      {affectedQuestionsForControl.map((entry) => (
                        <li
                          key={entry.question_ref}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-mr-divider bg-white px-2.5 py-1.5"
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="font-medium text-mr-ink truncate">
                              {entry.title}
                            </span>
                            {entry.question_ref === controlDialog.rootQuestionRef ? (
                              <Badge tone="accent" className="py-0 shrink-0">
                                剪枝根问题
                              </Badge>
                            ) : null}
                            {entry.question_ref === controlDialog.node.question_ref &&
                            entry.question_ref !== controlDialog.rootQuestionRef ? (
                              <Badge tone="neutral" className="py-0 shrink-0">
                                当前选中
                              </Badge>
                            ) : null}
                          </div>
                          <span className="font-mono text-[12px] text-mr-ink-muted shrink-0">
                            {entry.question_ref}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                {controlError ? (
                  <div
                    role="alert"
                    className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
                  >
                    {controlError}
                  </div>
                ) : null}

                <label className="block space-y-1">
                  <span className="font-semibold text-mr-ink-secondary">
                    操作说明（写入问题生命周期历史）
                  </span>
                  <Textarea
                    rows={2}
                    value={controlReason}
                    disabled={controlBusy}
                    onChange={(e) => setControlReason(e.target.value)}
                  />
                </label>
              </div>

              <DialogFooter className="mt-4">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={controlBusy}
                  onClick={() => setControlDialog(null)}
                >
                  取消
                </Button>
                <Button
                  variant={controlDialog.action === "prune" ? "caution" : "primary"}
                  size="sm"
                  data-testid="qtree-confirm-control-btn"
                  loading={controlBusy}
                  loadingText="提交控制命令中…"
                  onClick={() => void executeLifecycleControl()}
                >
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {controlDialog.action === "prune" ? "确认剪枝移出" : "确认恢复保留"}
                  </span>
                </Button>
              </DialogFooter>
            </>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
