import * as React from "react";
import {
  AlertTriangle,
  Archive,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  Download,
  FolderPlus,
  GitCommitHorizontal,
  HardDrive,
  Info,
  Link2,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
  X,
} from "lucide-react";
import {
  Badge,
  Button,
  Checkbox,
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
  Input,
  Textarea,
} from "@/design-system/ui";
import {
  TechnicalDetailsFold,
  describeCustodyShort,
  formatByteSize,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { ServerMaterialPickerModal } from "./CreationSharedParts";
import type { PreviewCustodyAssetVersion } from "../libraryFixtures";

export type AssetCustodyDrawerProps = {
  open: boolean;
  questRef: string | null;
  assets: readonly PreviewCustodyAssetVersion[];
  referenceRevision: number;
  focusedVersionRef: string | null;
  onClose: () => void;
  onOpenReader?: (readerId: string) => void;
  onUpdateAssets: (updater: (prev: PreviewCustodyAssetVersion[]) => PreviewCustodyAssetVersion[]) => void;
  onToast: (message: string) => void;
};

type SourceKindOption = PreviewCustodyAssetVersion["sourceKind"];

const SOURCE_KIND_LABELS: Record<SourceKindOption, string> = {
  directory: "本地目录（外链或受管）",
  local_path: "本地文件（外链或受管）",
  text: "纯文本 / Markdown",
  file: "上传文件（受管）",
  repository: "代码仓库路径",
  link: "外部引用链接（受管）",
  system_artifact: "系统产物路径",
};

const RETIREMENT_CHECK_ITEMS = [
  { key: "low_value", label: "确认该版本不再具备后续研究复用价值（low_value）" },
  { key: "obsolete", label: "确认已被替代或不再适用于当前研究方向（obsolete）" },
  { key: "incorrect", label: "确认内容存在缺陷或不再应被引用（incorrect）" },
  { key: "impact_understood", label: "确认已充分评估退役对已有与后续工作的影响（impact_understood）" },
  { key: "no_explanation_value", label: "确认不具备历史解释或审稿追溯价值（has_explanation_value = false）" },
] as const;

export function AssetCustodyDrawer({
  open,
  questRef,
  assets,
  referenceRevision,
  focusedVersionRef,
  onClose,
  onOpenReader,
  onUpdateAssets,
  onToast,
}: AssetCustodyDrawerProps) {
  const [selectedRef, setSelectedRef] = React.useState<string | null>(
    focusedVersionRef ?? assets[0]?.versionRef ?? null,
  );
  const [localFilter, setLocalFilter] = React.useState("");
  const [showIntakePanel, setShowIntakePanel] = React.useState(false);
  const [serverPickerOpen, setServerPickerOpen] = React.useState(false);
  const [dangerZoneOpen, setDangerZoneOpen] = React.useState(false);

  // Manual Asset Intake / Version Bump Form
  const [isNextVersion, setIsNextVersion] = React.useState(false);
  const [sourceKind, setSourceKind] = React.useState<SourceKindOption>("directory");
  const [custodyMode, setCustodyMode] = React.useState<"linked_local" | "managed">("linked_local");
  const [displayName, setDisplayName] = React.useState("");
  const [sourceLocator, setSourceLocator] = React.useState("");
  const [textBody, setTextBody] = React.useState("");
  const [changeKind, setChangeKind] = React.useState<"supplement" | "substantive_change" | "correction">("supplement");
  const [changeExplanation, setChangeExplanation] = React.useState("");
  const [correctionError, setCorrectionError] = React.useState("");
  const [correctionScope, setCorrectionScope] = React.useState("");
  const [noAffectedWorkNote, setNoAffectedWorkNote] = React.useState("");

  // Role & Hold & Retirement states
  const [roleChoice, setRoleChoice] = React.useState<"quest_source_material" | "evidence">("evidence");
  const [roleQuestInput, setRoleQuestInput] = React.useState(questRef ?? "quest_01j9k0");
  const [holdReason, setHoldReason] = React.useState("审稿与复核期间保底留存");
  const [retireExplanation, setRetireExplanation] = React.useState("");
  const [retireChecks, setRetireChecks] = React.useState<Record<string, boolean>>({});
  const [retireBlockNotice, setRetireBlockNotice] = React.useState<{
    reasons: string[];
    activeReferenceRefs: string[];
    activeHoldRefs: string[];
  } | null>(null);

  React.useEffect(() => {
    if (focusedVersionRef && assets.some((a) => a.versionRef === focusedVersionRef)) {
      setSelectedRef(focusedVersionRef);
      setShowIntakePanel(false);
    } else if (!selectedRef && assets[0]) {
      setSelectedRef(assets[0].versionRef);
    }
  }, [focusedVersionRef, assets, selectedRef]);

  React.useEffect(() => {
    if (questRef) setRoleQuestInput(questRef);
  }, [questRef]);

  React.useEffect(() => {
    setRetireBlockNotice(null);
    setRetireChecks({});
    setRetireExplanation("");
  }, [selectedRef]);

  if (!open) return null;

  const filteredAssets = assets.filter((item) => {
    const q = localFilter.trim().toLowerCase();
    if (!q) return true;
    return (
      item.displayName.toLowerCase().includes(q) ||
      item.versionRef.toLowerCase().includes(q) ||
      item.assetRef.toLowerCase().includes(q) ||
      (item.sourceLocator ?? "").toLowerCase().includes(q)
    );
  });

  const selected =
    assets.find((item) => item.versionRef === selectedRef) ??
    filteredAssets[0] ??
    null;
  const activeHolds = selected ? selected.holds.filter((h) => h.active) : [];

  const handleSubmitIntake = (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedName = displayName.trim();
    if (!cleanedName) return;
    if (isNextVersion && selected && !changeExplanation.trim()) return;
    if (
      isNextVersion &&
      changeKind === "correction" &&
      (!correctionError.trim() || !correctionScope.trim() || !noAffectedWorkNote.trim())
    ) {
      return;
    }

    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    const newVerRef = `ver_${Date.now().toString(36).slice(-7)}`;
    const newAssetRef =
      isNextVersion && selected ? selected.assetRef : `ast_${Date.now().toString(36).slice(-7)}`;
    const nextVersionNumber = isNextVersion && selected ? selected.versionNumber + 1 : 1;
    const nextRevision = isNextVersion && selected ? selected.lifecycleRevision + 1 : 1;
    const effectiveCustody: "linked_local" | "managed" =
      sourceKind === "text" || sourceKind === "file" || sourceKind === "link"
        ? "managed"
        : custodyMode;

    const newVersion: PreviewCustodyAssetVersion = {
      assetRef: newAssetRef,
      versionRef: newVerRef,
      memoryRef: newVerRef,
      versionNumber: nextVersionNumber,
      lifecycleRevision: nextRevision,
      state: "current",
      predecessorVersionRef: isNextVersion && selected ? selected.versionRef : null,
      successorVersionRefs: [],
      sourceKind,
      displayName: cleanedName,
      mediaType:
        sourceKind === "directory"
          ? "inode/directory"
          : sourceKind === "text"
            ? "text/markdown; charset=utf-8"
            : "application/octet-stream",
      byteCount:
        sourceKind === "text" ? new Blob([textBody]).size || 128 : 4_194_304,
      custodyModes: [effectiveCustody],
      sourceLocator:
        sourceKind === "text" || sourceKind === "file"
          ? null
          : sourceLocator.trim() || `/data/${cleanedName}`,
      integrity: "verified",
      availability: "available",
      acceptedAt: `今天 ${nowLabel}`,
      activeReferenceRefs: [],
      roles: [],
      holds: [],
      changes: [
        ...(isNextVersion && selected ? selected.changes : []),
        {
          changeRef: `chg_${Date.now().toString(36).slice(-6)}`,
          kind: isNextVersion ? changeKind : "initial",
          versionRef: newVerRef,
          predecessorVersionRef: isNextVersion && selected ? selected.versionRef : null,
          explanation: isNextVersion
            ? changeExplanation.trim()
            : `手动登记${effectiveCustody === "linked_local" ? "本地外链" : "受管副本"}资产。`,
          ...(isNextVersion && changeKind === "correction"
            ? {
                error: correctionError.trim(),
                scope: correctionScope.trim(),
                noAffectedWorkExplanation: noAffectedWorkNote.trim(),
              }
            : {}),
          acceptedAt: `今天 ${nowLabel}`,
          receiptRef: `rcpt_rm_${Date.now().toString(36).slice(-5)}`,
        },
      ],
      receiptRef: `rcpt_rm_${newVerRef}`,
      contentHashPreview: "accepted-immutable-version",
    };

    onUpdateAssets((prev) => {
      const updated = prev.map((item) => {
        if (isNextVersion && selected && item.versionRef === selected.versionRef) {
          return {
            ...item,
            state: "superseded" as const,
            lifecycleRevision: nextRevision,
            successorVersionRefs: [...item.successorVersionRefs, newVerRef],
          };
        }
        return item;
      });
      return [newVersion, ...updated];
    });

    setSelectedRef(newVerRef);
    setShowIntakePanel(false);
    setIsNextVersion(false);
    setDisplayName("");
    setSourceLocator("");
    setTextBody("");
    setChangeExplanation("");
    setCorrectionError("");
    setCorrectionScope("");
    setNoAffectedWorkNote("");
    onToast(
      isNextVersion
        ? `已生成新版本 v${nextVersionNumber}（${newVerRef}），前驱版本自动标记为已被替代。`
        : `已正式登记研究资产「${cleanedName}」（${effectiveCustody === "linked_local" ? "本地外链" : "受管副本"}）。`,
    );
  };

  const handleHandoffManaged = () => {
    if (!selected) return;
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              custodyModes: item.custodyModes.includes("managed")
                ? item.custodyModes
                : [...item.custodyModes, "managed"],
              integrity: "verified",
            }
          : item,
      ),
    );
    onToast(`已完成受管托管移交：「${selected.displayName}」现已拥有受管只读副本。`);
  };

  const handleAcceptRole = () => {
    if (!selected || !roleQuestInput.trim() || selected.state === "retired") return;
    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    const newRoleRef = `role_${Date.now().toString(36).slice(-6)}`;
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              activeReferenceRefs: [...new Set([...item.activeReferenceRefs, newRoleRef])],
              roles: [
                {
                  roleRef: newRoleRef,
                  role: roleChoice,
                  questRef: roleQuestInput.trim(),
                  acceptedAt: `今天 ${nowLabel}`,
                  receiptRef: `rcpt_rg_${newRoleRef}`,
                },
                ...item.roles,
              ],
            }
          : item,
      ),
    );
    onToast(
      `已赋予角色：${roleChoice === "evidence" ? "研究证据" : "项目源材料"}（${roleQuestInput.trim()}）。`,
    );
  };

  const handlePlaceHold = () => {
    if (!selected || !holdReason.trim()) return;
    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    const holdRef = `hold_${Date.now().toString(36).slice(-6)}`;
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              holds: [
                {
                  holdRef,
                  reason: holdReason.trim(),
                  active: true,
                  placedAt: `今天 ${nowLabel}`,
                  releasedAt: null,
                  placementReceiptRef: `rcpt_rm_${holdRef}`,
                  releaseReceiptRef: null,
                },
                ...item.holds,
              ],
            }
          : item,
      ),
    );
    onToast(`已放置保留冻结（Hold）：${holdReason.trim()}`);
  };

  const handleReleaseHold = (holdRef: string) => {
    if (!selected) return;
    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              holds: item.holds.map((h) =>
                h.holdRef === holdRef
                  ? {
                      ...h,
                      active: false,
                      releasedAt: `今天 ${nowLabel}`,
                      releaseReceiptRef: `rcpt_rel_${holdRef}`,
                    }
                  : h,
              ),
            }
          : item,
      ),
    );
    onToast("已释放该条保留冻结（Hold）。");
  };

  const handleAssessReleaseEligibility = () => {
    if (!selected) return;
    const reasons: string[] = [];
    if (selected.activeReferenceRefs.length > 0) reasons.push("semantic_reference_active");
    if (selected.holds.some((h) => h.active)) reasons.push("active_hold");
    if (selected.availability !== "available") reasons.push("asset_availability_unavailable");
    const eligible = reasons.length === 0;
    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              lastReleaseAssessment: {
                assessmentRef: `assess_${Date.now().toString(36).slice(-6)}`,
                eligible,
                reasonCodes: reasons,
                assessedAt: `今天 ${nowLabel}`,
                referenceRevision,
              },
            }
          : item,
      ),
    );
    onToast(
      eligible
        ? "系统核查通过：当前无活跃引用与冻结，具备可释放资格（绝不会自动删除文件）。"
        : `系统核查未通过（fail closed）：存在 ${reasons.join("、")}。`,
    );
  };

  const handleRetireVersion = () => {
    if (!selected) return;
    const allFiveChecked = RETIREMENT_CHECK_ITEMS.every((c) => Boolean(retireChecks[c.key]));
    const reasons: string[] = [];
    if (!allFiveChecked || !retireExplanation.trim()) {
      reasons.push("retirement_basis_insufficient");
    }
    if (selected.activeReferenceRefs.length > 0) {
      reasons.push("active_references");
    }
    const activeHoldRefs = selected.holds.filter((h) => h.active).map((h) => h.holdRef);
    if (activeHoldRefs.length > 0) {
      reasons.push("active_holds");
    }
    if (reasons.length > 0) {
      setRetireBlockNotice({
        reasons,
        activeReferenceRefs: selected.activeReferenceRefs,
        activeHoldRefs,
      });
      return;
    }

    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    onUpdateAssets((prev) =>
      prev.map((item) =>
        item.versionRef === selected.versionRef
          ? {
              ...item,
              state: "retired",
              lifecycleRevision: item.lifecycleRevision + 1,
              changes: [
                ...item.changes,
                {
                  changeRef: `chg_ret_${Date.now().toString(36).slice(-5)}`,
                  kind: "retirement",
                  versionRef: item.versionRef,
                  predecessorVersionRef: item.versionRef,
                  explanation: retireExplanation.trim(),
                  acceptedAt: `今天 ${nowLabel}`,
                  receiptRef: `rcpt_ret_${Date.now().toString(36).slice(-5)}`,
                },
              ],
            }
          : item,
      ),
    );
    setRetireBlockNotice(null);
    onToast(`已完成审慎退役：「${selected.displayName}」不再作为可复用版本。`);
  };

  const allFiveRetirementChecked = RETIREMENT_CHECK_ITEMS.every((c) =>
    Boolean(retireChecks[c.key]),
  );

  return (
    <section
      aria-label="底层资产保管与生命周期（高级）"
      data-testid="p3-custody-drawer"
      className="flex h-full min-h-0 flex-col rounded-[16px] border border-mr-border bg-white shadow-mr-card overflow-hidden min-w-0"
    >
      {/* Top Drawer Header */}
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider bg-mr-surface-subtle/80 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <Button variant="outline" size="sm" onClick={onClose}>
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>返回研究资料</span>
          </Button>
          <span className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-mr-ink">
            <Archive className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
            <span>底层资产保管（高级）</span>
          </span>
          <Badge tone="neutral" className="mr-tabular">
            全局对象库 · 已加载 {assets.length} 项
          </Badge>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <Button
            variant={showIntakePanel ? "secondary" : "primary"}
            size="sm"
            data-testid="p3-custody-new-intake-btn"
            onClick={() => {
              setIsNextVersion(false);
              setShowIntakePanel((prev) => !prev);
            }}
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{showIntakePanel ? "收起登记表单" : "登记新资产 / 外链目录"}</span>
          </Button>
        </div>
      </header>

      {/* Honest Scope Notice */}
      <div className="shrink-0 flex items-center gap-2 border-b border-mr-divider bg-[#FAFBFE] px-4 py-1.5 text-[12px] text-mr-ink-secondary">
        <Info className="h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
        <span>
          此处展示底层不可变对象库（按时间分页，跨项目全局视图）；日常给当前研究补材料仍建议走右侧「指导与材料」。
        </span>
      </div>

      {/* Main Split: Compact Version List | Detail & Governance */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Left Compact Version List */}
        <aside className="w-[270px] shrink-0 border-r border-mr-divider bg-mr-surface-subtle/35 flex flex-col min-h-0">
          <div className="shrink-0 p-2.5 border-b border-mr-divider space-y-1">
            <Input
              value={localFilter}
              onChange={(e) => setLocalFilter(e.target.value)}
              placeholder="快筛当前已加载条目…"
              aria-label="筛选当前已加载的底层资产"
              className="h-8 text-[12px] bg-white"
            />
            <div className="text-[12px] text-mr-ink-muted mr-tabular">
              仅筛选当前已加载的 {filteredAssets.length} / 共 {assets.length} 项
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-2 space-y-1.5">
            {filteredAssets.map((item) => {
              const isSelected = selected?.versionRef === item.versionRef && !showIntakePanel;
              return (
                <button
                  key={item.versionRef}
                  type="button"
                  data-testid={`custody-item-${item.versionRef}`}
                  onClick={() => {
                    setSelectedRef(item.versionRef);
                    setShowIntakePanel(false);
                  }}
                  className={cn(
                    "w-full rounded-[12px] border p-2.5 text-left transition-colors cursor-pointer space-y-1",
                    isSelected
                      ? "border-mr-accent bg-mr-accent-soft/45 shadow-xs"
                      : "border-mr-divider bg-white hover:border-mr-accent-border",
                  )}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-[13px] font-semibold text-mr-ink truncate">
                      {item.displayName}
                    </span>
                    <Badge
                      tone={
                        item.state === "retired"
                          ? "cancelled"
                          : item.state === "superseded"
                            ? "neutral"
                            : "committed"
                      }
                      className="py-0 shrink-0"
                    >
                      v{item.versionNumber}
                    </Badge>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-mr-ink-muted mr-tabular">
                    <span>{item.custodyModes.map(describeCustodyShort).join(" + ")}</span>
                    <span>·</span>
                    <span>{formatByteSize(item.byteCount)}</span>
                  </div>
                  {item.holds.some((h) => h.active) ? (
                    <div className="inline-flex items-center gap-1 text-[12px] font-medium text-mr-caution-fg">
                      <Lock className="h-3 w-3" aria-hidden="true" />
                      <span>已冻结保留</span>
                    </div>
                  ) : null}
                </button>
              );
            })}
          </div>
        </aside>

        {/* Right Workspace: Intake Form OR Selected Version Detail */}
        <div className="flex-1 min-w-0 min-h-0 overflow-y-auto mr-pane-scroll p-4 space-y-4">
          {showIntakePanel ? (
            <form
              onSubmit={handleSubmitIntake}
              data-testid="p3-custody-intake-form"
              className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider pb-2.5">
                <div>
                  <h4 className="m-0 text-[15px] font-semibold text-mr-ink">
                    {isNextVersion && selected
                      ? `为「${selected.displayName}」登记下一版本（v${selected.versionNumber + 1}）`
                      : "登记新底层资产 / 挂载本地外链目录"}
                  </h4>
                  <p className="m-0 text-[12px] text-mr-ink-secondary">
                    外链目录（linked_local）按原位只读挂载、不复制大文件；受管复制上限 64 MiB / 10,000 文件。
                  </p>
                </div>
                {selected && selected.state !== "retired" ? (
                  <label className="inline-flex items-center gap-2 text-[12px] font-medium text-mr-ink cursor-pointer">
                    <Checkbox
                      checked={isNextVersion}
                      onCheckedChange={(v) => setIsNextVersion(Boolean(v))}
                    />
                    <span>作为当前选中资产的下一版本</span>
                  </label>
                ) : null}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                <label className="space-y-1">
                  <span className="font-semibold text-mr-ink-secondary">来源类型</span>
                  <select
                    value={sourceKind}
                    onChange={(e) => {
                      const next = e.target.value as SourceKindOption;
                      setSourceKind(next);
                      if (next === "text" || next === "file" || next === "link") {
                        setCustodyMode("managed");
                      }
                    }}
                    className="h-9 w-full rounded-[10px] border border-mr-border bg-white px-3 text-[13px] text-mr-ink"
                  >
                    {(Object.keys(SOURCE_KIND_LABELS) as SourceKindOption[]).map((k) => (
                      <option key={k} value={k}>
                        {SOURCE_KIND_LABELS[k]}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="font-semibold text-mr-ink-secondary">托管方式</span>
                  <select
                    value={custodyMode}
                    disabled={sourceKind === "text" || sourceKind === "file" || sourceKind === "link"}
                    onChange={(e) =>
                      setCustodyMode(e.target.value as "linked_local" | "managed")
                    }
                    className="h-9 w-full rounded-[10px] border border-mr-border bg-white px-3 text-[13px] text-mr-ink disabled:opacity-60"
                  >
                    <option value="linked_local">本地外链（linked_local · 不复制原件）</option>
                    <option value="managed">受管副本（managed · 写入对象库）</option>
                  </select>
                </label>
              </div>

              {sourceKind !== "text" && sourceKind !== "link" ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => setServerPickerOpen(true)}
                  >
                    <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>浏览服务器文件或目录</span>
                  </Button>
                  <span className="text-[12px] text-mr-ink-muted">
                    选择仅核对来源元数据，点击下方确认提交后才正式登记。
                  </span>
                </div>
              ) : null}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                <label className="space-y-1">
                  <span className="font-semibold text-mr-ink-secondary">显示名称 *</span>
                  <Input
                    required
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="例如：hospital-b-125hz-cohort"
                    className="h-9 text-[13px]"
                  />
                </label>

                {sourceKind !== "text" ? (
                  <label className="space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">
                      {sourceKind === "link" ? "外部链接 URL *" : "服务器绝对路径 *"}
                    </span>
                    <Input
                      required
                      value={sourceLocator}
                      onChange={(e) => setSourceLocator(e.target.value)}
                      placeholder={
                        sourceKind === "link"
                          ? "https://..."
                          : "/data/hospital-b-125hz"
                      }
                      className="h-9 font-mono text-[12px]"
                    />
                  </label>
                ) : null}
              </div>

              {sourceKind === "text" ? (
                <label className="block space-y-1 text-[12px]">
                  <span className="font-semibold text-mr-ink-secondary">文本内容</span>
                  <Textarea
                    rows={4}
                    value={textBody}
                    onChange={(e) => setTextBody(e.target.value)}
                    placeholder="输入 Markdown 或纯文本内容…"
                  />
                </label>
              ) : null}

              {/* Version Bump / Correction Fields */}
              {isNextVersion && selected ? (
                <div className="rounded-[12px] border border-mr-accent-border bg-mr-accent-soft/25 p-3.5 space-y-3 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-mr-accent-fg-soft">
                      版本变更说明（基于 {selected.versionRef} · r{selected.lifecycleRevision}）
                    </span>
                    <select
                      value={changeKind}
                      onChange={(e) =>
                        setChangeKind(
                          e.target.value as "supplement" | "substantive_change" | "correction",
                        )
                      }
                      className="h-8 rounded-[8px] border border-mr-border bg-white px-2.5 text-[12px]"
                    >
                      <option value="supplement">补充内容（supplement）</option>
                      <option value="substantive_change">实质变更（substantive_change）</option>
                      <option value="correction">纠错修订（correction）</option>
                    </select>
                  </div>

                  <label className="block space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">变更说明 *</span>
                    <Textarea
                      rows={2}
                      required
                      value={changeExplanation}
                      onChange={(e) => setChangeExplanation(e.target.value)}
                      placeholder="说明本次升版补充或修改了什么…"
                    />
                  </label>

                  {changeKind === "correction" ? (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                      <label className="space-y-1">
                        <span className="font-semibold text-mr-ink-secondary">原错误描述 *</span>
                        <Input
                          required
                          value={correctionError}
                          onChange={(e) => setCorrectionError(e.target.value)}
                          placeholder="指出旧版本中的具体错误"
                          className="h-8 text-[12px] bg-white"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="font-semibold text-mr-ink-secondary">影响范围 *</span>
                        <Input
                          required
                          value={correctionScope}
                          onChange={(e) => setCorrectionScope(e.target.value)}
                          placeholder="涉及哪些字段或样本"
                          className="h-8 text-[12px] bg-white"
                        />
                      </label>
                      <label className="md:col-span-2 space-y-1">
                        <span className="font-semibold text-mr-ink-secondary">
                          对已有工作的影响说明 *
                        </span>
                        <Input
                          required
                          value={noAffectedWorkNote}
                          onChange={(e) => setNoAffectedWorkNote(e.target.value)}
                          placeholder="说明受影响工作及判定（unaffected/recheck/redo/unknown）或无受影响工作说明"
                          className="h-8 text-[12px] bg-white"
                        />
                      </label>
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div className="flex items-center justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowIntakePanel(false)}
                >
                  取消
                </Button>
                <Button type="submit" variant="primary" size="sm">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{isNextVersion ? "确认登记新版本" : "确认登记资产"}</span>
                </Button>
              </div>
            </form>
          ) : selected ? (
            <>
              {/* Selected Asset Summary Header */}
              <div className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/45 p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h4 className="m-0 text-[16px] font-semibold text-mr-ink">
                        {selected.displayName}
                      </h4>
                      <Badge
                        tone={
                          selected.state === "retired"
                            ? "cancelled"
                            : selected.state === "superseded"
                              ? "neutral"
                              : "committed"
                        }
                      >
                        {selected.state === "current"
                          ? `当前可复用 · v${selected.versionNumber}`
                          : selected.state === "superseded"
                            ? `已被替代 · v${selected.versionNumber}`
                            : `已退役 · v${selected.versionNumber}`}
                      </Badge>
                      {selected.custodyModes.map((m) => (
                        <Badge key={m} tone={m === "linked_local" ? "pending" : "neutral"}>
                          {describeCustodyShort(m)}
                        </Badge>
                      ))}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-mr-ink-muted mr-tabular">
                      <span>大小：{formatByteSize(selected.byteCount)}</span>
                      <span>·</span>
                      <span>完整性：{selected.integrity === "verified" ? "已核验" : selected.integrity}</span>
                      <span>·</span>
                      <span>可用性：{selected.availability === "available" ? "可用" : "不可用"}</span>
                      <span>·</span>
                      <span>登记于 {selected.acceptedAt}</span>
                    </div>
                    {selected.sourceLocator ? (
                      <div className="text-[12px] text-mr-ink-secondary break-all">
                        原始位置：<code className="font-mono text-mr-ink">{selected.sourceLocator}</code>
                      </div>
                    ) : null}
                  </div>

                  {/* Everyday Custody Actions */}
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {selected.readerId && onOpenReader ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          onClose();
                          onOpenReader(selected.readerId!);
                        }}
                      >
                        <span>打开原文阅读</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    ) : null}
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        onToast(`已触发底层只读下载：${selected.displayName}（${selected.versionRef}）`)
                      }
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>只读下载</span>
                    </Button>
                    {selected.state !== "retired" ? (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          setIsNextVersion(true);
                          setDisplayName(selected.displayName);
                          setSourceKind(selected.sourceKind);
                          setSourceLocator(selected.sourceLocator ?? "");
                          setShowIntakePanel(true);
                        }}
                      >
                        <GitCommitHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>升版 / 纠错</span>
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* Custody Handoff (linked_local -> managed) */}
                {!selected.custodyModes.includes("managed") ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2 text-[12px]">
                    <span className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                      <HardDrive className="h-3.5 w-3.5 text-mr-pending-fg shrink-0" aria-hidden="true" />
                      <span>当前仅本地外链保存；如需长期固化为系统只读副本，可一键移交受管托管。</span>
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      data-testid="p3-custody-handoff-btn"
                      onClick={handleHandoffManaged}
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>移交至受管副本</span>
                    </Button>
                  </div>
                ) : null}
              </div>

              {/* Quest Semantic Role Assignment */}
              <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
                    <Link2 className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                    <span>研究项目角色归属（{selected.roles.length}）</span>
                  </span>
                </div>
                {selected.roles.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {selected.roles.map((r) => (
                      <Badge key={r.roleRef} tone="neutral">
                        {r.role === "evidence" ? "研究证据" : "项目源材料"} · {r.questRef}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <p className="m-0 text-mr-ink-muted">尚未绑定到具体研究项目角色。</p>
                )}

                {selected.state !== "retired" ? (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <Input
                      value={roleQuestInput}
                      onChange={(e) => setRoleQuestInput(e.target.value)}
                      placeholder="Quest 编号"
                      aria-label="目标研究项目编号"
                      className="h-8 w-[160px] font-mono text-[12px]"
                    />
                    <select
                      value={roleChoice}
                      onChange={(e) =>
                        setRoleChoice(e.target.value as "quest_source_material" | "evidence")
                      }
                      aria-label="资产角色类型"
                      className="h-8 rounded-[8px] border border-mr-border bg-white px-2.5 text-[12px]"
                    >
                      <option value="evidence">研究证据（evidence）</option>
                      <option value="quest_source_material">项目源材料（quest_source_material）</option>
                    </select>
                    <Button size="sm" variant="outline" onClick={handleAcceptRole}>
                      赋予角色
                    </Button>
                  </div>
                ) : null}
              </div>

              {/* Version Lineage & Changes History */}
              <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5 text-[12px]">
                <div className="text-[13px] font-semibold text-mr-ink">
                  版本沿革与变更记录（生命周期 r{selected.lifecycleRevision}）
                </div>
                <ol className="m-0 pl-4 space-y-2 text-mr-ink-secondary">
                  {selected.changes.map((chg) => (
                    <li key={chg.changeRef} className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone="neutral">{chg.kind}</Badge>
                        <span className="font-mono text-mr-ink">{chg.versionRef}</span>
                        <span className="text-mr-ink-muted">{chg.acceptedAt}</span>
                      </div>
                      <p className="m-0 text-[13px] text-mr-ink">{chg.explanation}</p>
                    </li>
                  ))}
                </ol>
              </div>

              {/* Secondary Folded Danger & Audit Zone (Hold / ReleaseEligibility / 5-check Retirement) */}
              <Collapsible open={dangerZoneOpen} onOpenChange={setDangerZoneOpen}>
                <CollapsibleTrigger
                  type="button"
                  data-testid="p3-custody-danger-toggle"
                  className="flex w-full items-center justify-between gap-2 rounded-[14px] border border-mr-caution-border/80 bg-mr-caution-bg/35 px-4 py-2.5 text-[13px] font-semibold text-mr-caution-fg hover:bg-mr-caution-bg/60 cursor-pointer transition-colors"
                >
                  <span className="inline-flex items-center gap-2">
                    <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                    <span>冻结（Hold）、释放资格评估与审慎退役（低频治理）</span>
                  </span>
                  <ChevronRight
                    className={cn(
                      "h-4 w-4 transition-transform duration-150",
                      dangerZoneOpen && "rotate-90",
                    )}
                    aria-hidden="true"
                  />
                </CollapsibleTrigger>

                <CollapsibleContent className="mt-2.5 space-y-3 rounded-[14px] border border-mr-border bg-white p-4 text-[12px]">
                  {/* 1. Holds */}
                  <div className="space-y-2 pb-3 border-b border-mr-divider">
                    <div className="font-semibold text-[13px] text-mr-ink">
                      1. 审计冻结（Hold · 活跃 {activeHolds.length} 条）
                    </div>
                    {activeHolds.map((h) => (
                      <div
                        key={h.holdRef}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/45 px-3 py-2"
                      >
                        <div>
                          <div className="font-medium text-mr-ink">{h.reason}</div>
                          <div className="text-mr-ink-muted font-mono">
                            {h.holdRef} · {h.placedAt}
                          </div>
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => handleReleaseHold(h.holdRef)}
                        >
                          <Unlock className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>释放此 Hold</span>
                        </Button>
                      </div>
                    ))}
                    <div className="flex flex-wrap items-center gap-2">
                      <Input
                        value={holdReason}
                        onChange={(e) => setHoldReason(e.target.value)}
                        placeholder="输入冻结保留原因…"
                        className="h-8 flex-1 min-w-[200px] text-[12px]"
                      />
                      <Button size="sm" variant="outline" onClick={handlePlaceHold}>
                        <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>放置 Hold</span>
                      </Button>
                    </div>
                  </div>

                  {/* 2. ReleaseEligibility Assessment */}
                  <div className="space-y-2 pb-3 border-b border-mr-divider">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="font-semibold text-[13px] text-mr-ink">
                          2. 释放资格系统核查（ReleaseEligibility · RG r{referenceRevision}）
                        </div>
                        <div className="text-mr-ink-muted">
                          只做客观引用与冻结核查，绝不会自动删除任何字节。
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid="p3-custody-assess-release-btn"
                        onClick={handleAssessReleaseEligibility}
                      >
                        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>执行资格核查</span>
                      </Button>
                    </div>
                    {selected.lastReleaseAssessment ? (
                      <div
                        className={cn(
                          "rounded-[10px] px-3 py-2 border",
                          selected.lastReleaseAssessment.eligible
                            ? "border-mr-committed-border bg-mr-committed-bg/45 text-mr-committed-fg"
                            : "border-mr-caution-border bg-mr-caution-bg/45 text-mr-caution-fg",
                        )}
                      >
                        <div className="font-semibold">
                          {selected.lastReleaseAssessment.eligible
                            ? "核查结果：eligible（0 活跃引用 · 0 活跃 Hold）"
                            : `核查结果：fail closed（阻塞项：${selected.lastReleaseAssessment.reasonCodes.join("、")}）`}
                        </div>
                        <div className="text-mr-ink-muted font-mono">
                          {selected.lastReleaseAssessment.assessmentRef} · {selected.lastReleaseAssessment.assessedAt}
                        </div>
                      </div>
                    ) : null}
                  </div>

                  {/* 3. Cautious Version Retirement (Strictly backend 5 judgments, zero extra modal) */}
                  {selected.state !== "retired" ? (
                    <div className="space-y-2.5">
                      <div className="font-semibold text-[13px] text-mr-ink">
                        3. 审慎退役（人类承担 5 项语义判断 · 系统硬核查 0 引用与 0 Hold）
                      </div>
                      <div className="space-y-1.5">
                        {RETIREMENT_CHECK_ITEMS.map((item) => (
                          <label
                            key={item.key}
                            className="flex items-start gap-2 cursor-pointer text-mr-ink-secondary hover:text-mr-ink"
                          >
                            <Checkbox
                              checked={Boolean(retireChecks[item.key])}
                              onCheckedChange={(v) =>
                                setRetireChecks((prev) => ({
                                  ...prev,
                                  [item.key]: Boolean(v),
                                }))
                              }
                            />
                            <span className="leading-[1.45]">{item.label}</span>
                          </label>
                        ))}
                      </div>
                      <Textarea
                        rows={2}
                        value={retireExplanation}
                        onChange={(e) => setRetireExplanation(e.target.value)}
                        placeholder="填写退役理由（记入不可变生命周期账本）…"
                        className="text-[12px]"
                      />
                      {retireBlockNotice ? (
                        <div
                          role="alert"
                          data-testid="p3-custody-retire-blocked"
                          className="rounded-[10px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg space-y-1"
                        >
                          <div className="flex items-center gap-1.5 font-semibold">
                            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                            <span>系统已拦截退役（{retireBlockNotice.reasons.join("、")}）</span>
                          </div>
                          {retireBlockNotice.activeReferenceRefs.length > 0 ? (
                            <div className="font-mono">
                              活跃引用：{retireBlockNotice.activeReferenceRefs.join("、")}
                            </div>
                          ) : null}
                          {retireBlockNotice.activeHoldRefs.length > 0 ? (
                            <div className="font-mono">
                              活跃冻结：{retireBlockNotice.activeHoldRefs.join("、")}
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                      <div>
                        <Button
                          size="sm"
                          variant="caution"
                          data-testid="p3-custody-retire-btn"
                          disabled={!allFiveRetirementChecked || !retireExplanation.trim()}
                          onClick={handleRetireVersion}
                        >
                          提交审慎退役
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <p className="m-0 text-mr-ink-muted">
                      该版本已处于退役态（retired），不再作为可复用版本。
                    </p>
                  )}
                </CollapsibleContent>
              </Collapsible>

              {/* Audit Receipt Fold (formerly noisy Receipt Rail) */}
              <TechnicalDetailsFold
                label="审计回执与版本标识（Receipt Rail）"
                fields={[
                  { label: "asset_ref", value: selected.assetRef },
                  { label: "version_ref", value: selected.versionRef },
                  { label: "接纳回执", value: selected.receiptRef },
                  { label: "引用代次", value: `RG r${referenceRevision}` },
                ]}
                payload={{
                  receipt_ref: selected.receiptRef,
                  roles: selected.roles.map((r) => ({ role: r.role, quest_ref: r.questRef, receipt_ref: r.receiptRef })),
                  holds: selected.holds.map((h) => ({ hold_ref: h.holdRef, active: h.active, receipt_ref: h.placementReceiptRef })),
                }}
              />
            </>
          ) : (
            <div className="flex h-full items-center justify-center text-[13px] text-mr-ink-muted">
              请选择左侧底层资产版本，或点击右上角登记新资产。
            </div>
          )}
        </div>
      </div>

      {/* Reusable Server Material Picker Modal */}
      <ServerMaterialPickerModal
        open={serverPickerOpen}
        onOpenChange={setServerPickerOpen}
        onConfirmSelection={(picked) => {
          setSourceKind(picked.kind === "directory" ? "directory" : "local_path");
          setCustodyMode("linked_local");
          setDisplayName(picked.displayName);
          setSourceLocator(picked.absolutePath);
          onToast(`已选中服务器路径元数据：${picked.absolutePath}（提交后生效）`);
        }}
      />
    </section>
  );
}
