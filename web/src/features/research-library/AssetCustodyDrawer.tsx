import * as React from "react";
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  ChevronRight,
  Download,
  FolderPlus,
  GitCommitHorizontal,
  HardDrive,
  Info,
  Link2,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
  Upload,
  X,
} from "lucide-react";
import {
  acceptAssetRole,
  acknowledgeAssetIntake,
  acknowledgeScopedAssetIntake,
  assessAssetRelease,
  fetchAssetHoldHistory,
  fetchAssetIntake,
  fetchAssetReleaseHistory,
  fetchAssetRoleHistory,
  fetchResearchAsset,
  fetchResearchAssets,
  handoffAssetToManaged,
  hydrateScopedAssetIntakeRecovery,
  pendingAssetIntakeJobRef,
  placeAssetHold,
  ProductError,
  releaseAssetHold,
  retireResearchAsset,
  submitAssetIntake,
  type AssetChangeRequest,
  type AssetIntakeRequest,
  type AssetLifecycle,
  type AssetReceipt,
  type ResearchAssetItem,
  type ResearchAssetsView,
  type ScopedAssetIntakeContext,
  type ScopedAssetIntakePointer,
} from "@/api";
import type { ToastHandler } from "@/app/types";
import {
  encodeUploadedFiles,
  type ServerMaterialSelection,
} from "@/workMaterialApi";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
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
import { cn } from "@/design-system/lib/cn";
import {
  ASSET_CHANGE_KIND_LABELS,
  ASSET_IMPACT_LABELS,
  ASSET_LIFECYCLE_LABELS,
  assetErrorCode,
  createEmptyAssetsView,
  describeCustodyShort,
  emptyChangeDraft,
  emptyHistoryCursor,
  formatByteSize,
  mergeHoldHistory,
  mergeProjectionHolds,
  mergeResearchAssetPages,
  mergeRows,
  type AssetChangeDraft,
  type AssetHistoryCursor,
} from "./libraryAdapters";

export type AssetCustodyDrawerProps = {
  open: boolean;
  snapshotAssets: ResearchAssetsView | null;
  questRef: string | null;
  initializationId: string | null;
  intakeWorkerReady: boolean;
  verificationWorkerReady: boolean;
  focusedVersionRef: string | null;
  triggerRef?: React.RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  onChanged: () => void;
  onToast: ToastHandler;
};

type SourceKindOption = AssetIntakeRequest["source_kind"];

type CommandReceipt = {
  versionRef: string;
  label: string;
  receipt: AssetReceipt;
};

const SOURCE_KIND_LABELS: Record<SourceKindOption, string> = {
  text: "纯文本 / Markdown",
  directory: "本地目录（外链或受管）",
  local_path: "本地文件（外链或受管）",
  file: "浏览器上传文件（受管）",
  repository: "代码仓库路径",
  link: "外部引用链接（受管）",
  system_artifact: "系统产物路径",
};

const RETIREMENT_CHECK_ITEMS = [
  { key: "low_value", label: "已确认该版本内容复用价值低（low_value）" },
  { key: "obsolete", label: "已确认该版本已过时或被替代（obsolete）" },
  { key: "incorrect", label: "已确认该版本内容存在错误（incorrect）" },
  { key: "impact_understood", label: "已核清退役对相关工作的影响（impact_understood）" },
  {
    key: "no_explanation_value",
    label: "已确认无须继续保留的历史解释价值（has_explanation_value = false）",
  },
] as const;

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function AssetCustodyDrawer({
  open,
  snapshotAssets,
  questRef,
  initializationId,
  intakeWorkerReady,
  verificationWorkerReady,
  focusedVersionRef,
  triggerRef,
  onClose,
  onChanged,
  onToast,
}: AssetCustodyDrawerProps) {
  const initialView = snapshotAssets ?? createEmptyAssetsView();
  const [view, setView] = React.useState<ResearchAssetsView>(initialView);
  const [selectedRef, setSelectedRef] = React.useState<string | null>(
    focusedVersionRef ?? initialView.items[0]?.memory_ref ?? null,
  );
  const [localFilter, setLocalFilter] = React.useState("");
  const [showIntakePanel, setShowIntakePanel] = React.useState(false);
  const [serverPickerOpen, setServerPickerOpen] = React.useState(false);
  const [dangerZoneOpen, setDangerZoneOpen] = React.useState(false);

  // Intake form state
  const [sourceKind, setSourceKind] = React.useState<SourceKindOption>("directory");
  const [serverSelection, setServerSelection] =
    React.useState<ServerMaterialSelection | null>(null);
  const [custodyMode, setCustodyMode] = React.useState<"managed" | "linked_local">(
    "linked_local",
  );
  const [displayName, setDisplayName] = React.useState("");
  const [mediaType, setMediaType] = React.useState("application/x-directory");
  const [textContent, setTextContent] = React.useState("");
  const [uploadBase64, setUploadBase64] = React.useState("");
  const [sourceLocator, setSourceLocator] = React.useState("");
  const [asynchronous, setAsynchronous] = React.useState(false);
  const [createNextVersion, setCreateNextVersion] = React.useState(false);
  const [changeDraft, setChangeDraft] = React.useState<AssetChangeDraft>(() =>
    emptyChangeDraft(selectedRef),
  );

  // Lifecycle, operations & recovery states
  const [lifecycleDetail, setLifecycleDetail] = React.useState<{
    versionRef: string;
    lifecycle: AssetLifecycle;
    referenceRevision: number;
  } | null>(null);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [lifecycleQueryTick, setLifecycleQueryTick] = React.useState(0);
  const [retirementFailure, setRetirementFailure] = React.useState<ProductError | null>(
    null,
  );
  const [busy, setBusy] = React.useState<string | null>(() =>
    pendingAssetIntakeJobRef() ? "intake" : null,
  );
  const [pendingJobRef, setPendingJobRef] = React.useState<string | null>(() =>
    pendingAssetIntakeJobRef(),
  );
  const [scopedRecoveries, setScopedRecoveries] = React.useState<
    ScopedAssetIntakePointer[]
  >([]);
  const [scopedRecoveryError, setScopedRecoveryError] = React.useState<string | null>(
    null,
  );
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState(
    "原件按精确版本保留，只读浏览不会修改任何底层资产。",
  );

  // Role, Hold, ReleaseEligibility, Retirement states
  const [roleQuestInput, setRoleQuestInput] = React.useState(questRef ?? "");
  const [roleChoice, setRoleChoice] = React.useState<
    "evidence" | "quest_source_material"
  >("quest_source_material");
  const [holdReason, setHoldReason] = React.useState("审稿与复核期间保底留存");
  const [retireExplanation, setRetireExplanation] = React.useState("");
  const [retireChecks, setRetireChecks] = React.useState<Record<string, boolean>>({});
  const [commandReceipt, setCommandReceipt] = React.useState<CommandReceipt | null>(null);
  const [releaseResult, setReleaseResult] = React.useState<{
    versionRef: string;
    referenceRevision: number;
    eligible: boolean;
    reasons: string[];
  } | null>(null);
  const [historyCursor, setHistoryCursor] = React.useState<AssetHistoryCursor>(() =>
    emptyHistoryCursor(selectedRef),
  );
  const [nextOffset, setNextOffset] = React.useState(
    initialView.offset + initialView.items.length,
  );

  const closeButtonRef = React.useRef<HTMLButtonElement | null>(null);
  const openerFocusRef = React.useRef<HTMLElement | null>(null);
  const intakeControllerRef = React.useRef<AbortController | null>(null);
  const projectionRevisionRef = React.useRef(initialView.revision);
  const inventoryRevisionRef = React.useRef(initialView.inventory_revision);
  const referenceRevisionRef = React.useRef(initialView.reference_revision);
  const selectedRefRef = React.useRef<string | null>(selectedRef);
  const viewRef = React.useRef<ResearchAssetsView>(view);
  viewRef.current = view;

  React.useEffect(() => {
    selectedRefRef.current = selectedRef;
  }, [selectedRef]);

  React.useEffect(() => {
    if (questRef) setRoleQuestInput(questRef);
  }, [questRef]);

  // Restore focus cleanly on close; capture trigger & focus close button on open.
  const handleClose = React.useCallback(() => {
    intakeControllerRef.current?.abort();
    intakeControllerRef.current = null;
    const opener = openerFocusRef.current ?? triggerRef?.current ?? null;
    openerFocusRef.current = null;
    onClose();
    if (opener?.isConnected) {
      window.requestAnimationFrame(() => {
        if (opener.isConnected) opener.focus({ preventScroll: true });
      });
    }
  }, [onClose, triggerRef]);

  React.useEffect(() => {
    if (!open) return;
    openerFocusRef.current =
      triggerRef?.current ??
      (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    const frame = window.requestAnimationFrame(() => {
      closeButtonRef.current?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, triggerRef]);

  // Escape key closes drawer cleanly (unless nested ServerMaterialPickerModal is open).
  React.useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (serverPickerOpen) return;
      event.preventDefault();
      event.stopPropagation();
      handleClose();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, serverPickerOpen, handleClose]);

  // Sync incoming snapshot research_assets with revision monotonicity guards.
  React.useEffect(() => {
    if (!snapshotAssets) return;
    if (snapshotAssets.revision < projectionRevisionRef.current) return;
    projectionRevisionRef.current = snapshotAssets.revision;
    inventoryRevisionRef.current = snapshotAssets.inventory_revision;
    referenceRevisionRef.current = snapshotAssets.reference_revision;

    const current = viewRef.current;
    const currentSelectedRef = selectedRefRef.current;
    const inventoryStable =
      current.inventory_revision === snapshotAssets.inventory_revision;
    const selectedCarry = currentSelectedRef
      ? (current.items.find((item) => item.memory_ref === currentSelectedRef) ?? null)
      : null;

    const nextView = inventoryStable
      ? mergeResearchAssetPages(current, snapshotAssets)
      : selectedCarry &&
          !snapshotAssets.items.some(
            (item) => item.memory_ref === selectedCarry.memory_ref,
          )
        ? {
            ...snapshotAssets,
            items: [...snapshotAssets.items, selectedCarry],
            custodies: mergeRows(
              snapshotAssets.custodies,
              current.custodies.filter(
                (item) => item.version_ref === selectedCarry.memory_ref,
              ),
              (item) => item.custody_ref,
            ),
            roles: mergeRows(
              snapshotAssets.roles,
              current.roles.filter(
                (item) => item.version_ref === selectedCarry.memory_ref,
              ),
              (item) => item.role_ref,
            ),
            holds: mergeRows(
              snapshotAssets.holds,
              current.holds.filter(
                (item) => item.version_ref === selectedCarry.memory_ref,
              ),
              (item) => item.hold_ref,
            ),
            release_assessments: mergeRows(
              snapshotAssets.release_assessments,
              current.release_assessments.filter(
                (item) => item.version_ref === selectedCarry.memory_ref,
              ),
              (item) => item.assessment_ref,
            ),
          }
        : snapshotAssets;

    setView(nextView);
    const initialPageEnd = snapshotAssets.offset + snapshotAssets.items.length;
    setNextOffset((prevOffset) =>
      inventoryStable ? Math.max(prevOffset, initialPageEnd) : initialPageEnd,
    );
    setReleaseResult((currRelease) => {
      if (!currRelease || currRelease.referenceRevision !== nextView.reference_revision) {
        return null;
      }
      const matchedItem = nextView.items.find(
        (candidate) => candidate.memory_ref === currRelease.versionRef,
      );
      if (!matchedItem) return null;
      if (
        currRelease.eligible &&
        (matchedItem.integrity !== "verified" ||
          matchedItem.availability !== "available" ||
          nextView.holds.some(
            (hold) => hold.version_ref === currRelease.versionRef && hold.active,
          ))
      ) {
        return null;
      }
      return currRelease;
    });
    const nextSelected =
      currentSelectedRef ?? nextView.items[0]?.memory_ref ?? null;
    if (
      nextSelected !== currentSelectedRef ||
      current.inventory_revision !== snapshotAssets.inventory_revision
    ) {
      setHistoryCursor(emptyHistoryCursor(nextSelected));
    }
    if (nextSelected !== currentSelectedRef) {
      setSelectedRef(nextSelected);
    }
  }, [snapshotAssets]);

  React.useEffect(() => {
    if (!open) return;
    if (focusedVersionRef) {
      setSelectedRef(focusedVersionRef);
      setShowIntakePanel(false);
    }
  }, [open, focusedVersionRef]);

  React.useEffect(() => {
    if (sourceKind === "text" || sourceKind === "link" || sourceKind === "file") {
      setCustodyMode("managed");
    }
  }, [sourceKind]);

  React.useEffect(() => {
    if (!intakeWorkerReady) setAsynchronous(false);
  }, [intakeWorkerReady]);

  React.useEffect(() => {
    setCreateNextVersion(false);
    setChangeDraft(emptyChangeDraft(selectedRef));
    setRetirementFailure(null);
    setReleaseResult(null);
    setRetireChecks({});
    setRetireExplanation("");
    setHistoryCursor(emptyHistoryCursor(selectedRef));
  }, [selectedRef]);

  const refresh = React.useCallback(async (preferredRef?: string) => {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      let next = await fetchResearchAssets();
      if (next.revision < projectionRevisionRef.current) continue;
      const contiguousOffset = next.offset + next.items.length;
      if (
        preferredRef &&
        !next.items.some((item) => item.memory_ref === preferredRef)
      ) {
        const detail = await fetchResearchAsset(preferredRef);
        if (
          detail.revision < next.revision ||
          detail.revision < projectionRevisionRef.current ||
          detail.inventory_revision !== next.inventory_revision ||
          detail.reference_revision !== next.reference_revision
        ) {
          continue;
        }
        next = {
          ...next,
          revision: detail.revision,
          items: [...next.items, detail],
          custodies: mergeRows(next.custodies, detail.custodies, (item) => item.custody_ref),
          roles: mergeRows(next.roles, detail.roles, (item) => item.role_ref),
          holds: mergeProjectionHolds(
            next.holds,
            detail.holds,
            new Set([detail.memory_ref]),
          ),
          release_assessments: mergeRows(
            next.release_assessments,
            detail.release_assessments,
            (item) => item.assessment_ref,
          ),
          reference_revision: detail.reference_revision,
        };
      }
      if (next.revision < projectionRevisionRef.current) continue;
      projectionRevisionRef.current = next.revision;
      inventoryRevisionRef.current = next.inventory_revision;
      referenceRevisionRef.current = next.reference_revision;
      setNextOffset(contiguousOffset);
      setReleaseResult(null);
      setView({ ...next, loaded: true });
      const currentSelected = selectedRefRef.current;
      const nextSelected =
        preferredRef && next.items.some((item) => item.memory_ref === preferredRef)
          ? preferredRef
          : currentSelected &&
              next.items.some((item) => item.memory_ref === currentSelected)
            ? currentSelected
            : (next.items[0]?.memory_ref ?? null);
      setHistoryCursor(emptyHistoryCursor(nextSelected));
      setSelectedRef(nextSelected);
      setLifecycleQueryTick((tick) => tick + 1);
      return next;
    }
    throw new ProductError("research_asset_projection_stale");
  }, []);

  // Hydrate full inventory page on drawer open when snapshot only carried count or wasn't loaded.
  React.useEffect(() => {
    if (!open) return;
    if (view.loaded && (view.items.length > 0 || view.total_count === 0)) return;
    let active = true;
    setBusy((prev) => prev ?? "hydrate");
    void refresh(focusedVersionRef ?? undefined)
      .catch((caught) => {
        if (active) setError(assetErrorCode(caught));
      })
      .finally(() => {
        if (active) setBusy((prev) => (prev === "hydrate" ? null : prev));
      });
    return () => {
      active = false;
    };
  }, [open, view.loaded, view.items.length, view.total_count, focusedVersionRef, refresh]);

  // Hydrate scoped asset intake recovery banner whenever drawer opens with an initialization context.
  React.useEffect(() => {
    if (!open || !initializationId) {
      setScopedRecoveries([]);
      setScopedRecoveryError(null);
      return;
    }
    let active = true;
    const context: ScopedAssetIntakeContext = {
      kind: "quest_creation",
      ref: initializationId,
    };
    void hydrateScopedAssetIntakeRecovery(context)
      .then((pointers) => {
        if (active) {
          setScopedRecoveries(pointers);
          setScopedRecoveryError(null);
        }
      })
      .catch((caught) => {
        if (active) setScopedRecoveryError(assetErrorCode(caught));
      });
    return () => {
      active = false;
    };
  }, [open, initializationId]);

  // Fetch selected asset detail & lifecycle whenever selectedRef changes while drawer is open.
  React.useEffect(() => {
    if (!open || !selectedRef) {
      setDetailLoading(false);
      return;
    }
    const controller = new AbortController();
    setLifecycleDetail(null);
    setDetailLoading(true);
    void fetchResearchAsset(selectedRef, controller.signal)
      .then((detail) => {
        if (controller.signal.aborted) return;
        const revisionDrifted =
          detail.revision < projectionRevisionRef.current ||
          (inventoryRevisionRef.current > 0 &&
            detail.inventory_revision !== inventoryRevisionRef.current) ||
          (referenceRevisionRef.current > 0 &&
            detail.reference_revision !== referenceRevisionRef.current);
        if (revisionDrifted) {
          const missingFromList = !viewRef.current.items.some(
            (item) => item.memory_ref === selectedRef,
          );
          if (missingFromList) {
            void refresh(selectedRef)
              .catch((caught) => {
                if (!controller.signal.aborted) setError(assetErrorCode(caught));
              })
              .finally(() => {
                if (!controller.signal.aborted) setDetailLoading(false);
              });
            return;
          }
          setDetailLoading(false);
          return;
        }
        setLifecycleDetail({
          versionRef: selectedRef,
          lifecycle: detail.lifecycle,
          referenceRevision: detail.reference_revision,
        });
        projectionRevisionRef.current = detail.revision;
        inventoryRevisionRef.current = detail.inventory_revision;
        referenceRevisionRef.current = detail.reference_revision;
        setView((current) => ({
          ...current,
          loaded: true,
          revision: Math.max(current.revision, detail.revision),
          inventory_revision: detail.inventory_revision,
          items: current.items.some((item) => item.memory_ref === detail.memory_ref)
            ? current.items.map((item) =>
                item.memory_ref === detail.memory_ref ? detail : item,
              )
            : [...current.items, detail],
          custodies: mergeRows(current.custodies, detail.custodies, (item) => item.custody_ref),
          roles: mergeRows(current.roles, detail.roles, (item) => item.role_ref),
          holds: mergeProjectionHolds(
            current.holds,
            detail.holds,
            new Set([detail.memory_ref]),
          ),
          release_assessments: mergeRows(
            current.release_assessments,
            detail.release_assessments,
            (item) => item.assessment_ref,
          ),
          reference_revision: detail.reference_revision,
        }));
        setDetailLoading(false);
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(assetErrorCode(caught));
          setDetailLoading(false);
        }
      });
    return () => controller.abort();
  }, [open, lifecycleQueryTick, selectedRef, refresh]);

  const waitForIntake = React.useCallback(
    async (jobRef: string, signal?: AbortSignal) => {
      let retryCount = 0;
      for (;;) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        try {
          const result = await fetchAssetIntake(jobRef, signal);
          setNotice(`资产接纳状态：${result.status} · ${result.job_ref}`);
          if (!["queued", "processing"].includes(result.status)) return result;
        } catch (caught) {
          if (signal?.aborted) throw caught;
          const code = assetErrorCode(caught);
          const clientFailure = /^request_failed:(4\d\d)$/.exec(code);
          if (clientFailure && !["401", "403"].includes(clientFailure[1])) {
            acknowledgeAssetIntake(jobRef);
            setPendingJobRef(null);
            throw caught;
          }
          if (/^request_failed:4\d\d$/.test(code)) {
            setNotice(`资产接纳恢复需要重新登录；持久化任务指针已保留 · ${jobRef}`);
            throw caught;
          }
          retryCount += 1;
          setNotice(`正在恢复持久化资产接纳任务 · ${jobRef}`);
        }
        await delay(Math.min(4_000, 250 * 2 ** Math.min(retryCount, 4)));
      }
    },
    [],
  );

  const finishIntake = React.useCallback(
    async (result: Awaited<ReturnType<typeof fetchAssetIntake>>) => {
      if (result.status === "failed") {
        const failCode = result.failure?.code ?? "asset_intake_failed";
        setError(failCode);
        setNotice(`资产接纳未成功 · ${result.job_ref}`);
        acknowledgeAssetIntake(result.job_ref);
        setPendingJobRef(null);
        return;
      }
      if (result.status !== "accepted" || !result.asset) {
        throw new ProductError("asset_intake_status_invalid");
      }
      setSelectedRef(result.asset.memory_ref);
      setCommandReceipt({
        versionRef: result.asset.memory_ref,
        label: "资产已接纳",
        receipt: result.asset.receipt,
      });
      try {
        await refresh(result.asset.memory_ref);
      } catch (caught) {
        setNotice(
          `资产已接纳并形成回执；列表刷新待恢复 · ${assetErrorCode(caught)}`,
        );
        return;
      }
      setNotice(`已接纳精确版本 ${result.asset.memory_ref}`);
      onToast(`已正式登记研究资产「${result.asset.display_name}」。`, "committed");
      onChanged();
      acknowledgeAssetIntake(result.job_ref);
      setPendingJobRef(null);
      setShowIntakePanel(false);
    },
    [onChanged, onToast, refresh],
  );

  // Resume pending global asset intake when drawer opens.
  React.useEffect(() => {
    if (!open) return;
    const jobRef = pendingAssetIntakeJobRef();
    if (!jobRef) return;
    const controller = new AbortController();
    intakeControllerRef.current?.abort();
    intakeControllerRef.current = controller;
    setPendingJobRef(jobRef);
    setBusy("intake");
    setError(null);
    setNotice(`正在恢复持久化资产接纳任务 · ${jobRef}`);
    void waitForIntake(jobRef, controller.signal)
      .then((result) => finishIntake(result))
      .catch((caught) => {
        if (!controller.signal.aborted) setError(assetErrorCode(caught));
      })
      .finally(() => {
        if (intakeControllerRef.current === controller) {
          intakeControllerRef.current = null;
        }
        if (!controller.signal.aborted) setBusy(null);
      });
    return () => {
      controller.abort();
      if (intakeControllerRef.current === controller) {
        intakeControllerRef.current = null;
      }
    };
  }, [open, finishIntake, waitForIntake]);

  const handleResumeScopedIntake = async (pointer: ScopedAssetIntakePointer) => {
    if (busy !== null) return;
    const controller = new AbortController();
    intakeControllerRef.current?.abort();
    intakeControllerRef.current = controller;
    setBusy("scoped-recovery");
    setError(null);
    try {
      const result = await waitForIntake(pointer.job_ref, controller.signal);
      if (result.status === "accepted" && result.asset) {
        acknowledgeScopedAssetIntake(pointer.context, pointer.job_ref);
        setScopedRecoveries((prev) =>
          prev.filter((item) => item.job_ref !== pointer.job_ref),
        );
        await refresh(result.asset.memory_ref);
        onChanged();
        onToast(`已恢复并接纳资产「${result.asset.display_name}」。`, "committed");
      } else if (result.status === "failed") {
        acknowledgeScopedAssetIntake(pointer.context, pointer.job_ref);
        setScopedRecoveries((prev) =>
          prev.filter((item) => item.job_ref !== pointer.job_ref),
        );
        setError(result.failure?.code ?? "asset_intake_failed");
      }
    } catch (caught) {
      if (!controller.signal.aborted) setError(assetErrorCode(caught));
    } finally {
      if (intakeControllerRef.current === controller) {
        intakeControllerRef.current = null;
      }
      setBusy(null);
    }
  };

  const handleDismissScopedIntake = (pointer: ScopedAssetIntakePointer) => {
    acknowledgeScopedAssetIntake(pointer.context, pointer.job_ref);
    setScopedRecoveries((prev) =>
      prev.filter((item) => item.job_ref !== pointer.job_ref),
    );
    onToast(`已清除待恢复记录「${pointer.display_name}」。`, "neutral");
  };

  const refreshAfterAcceptedCommand = async (
    acceptedNotice: string,
    versionRef: string,
  ) => {
    try {
      const next = await refresh(versionRef);
      onChanged();
      return next;
    } catch (caught) {
      setNotice(
        `${acceptedNotice} 回执已形成；视图刷新待恢复 · ${assetErrorCode(caught)}`,
      );
      return null;
    }
  };

  const runCommand = async (
    versionRef: string,
    name: string,
    command: () => Promise<{ receipt?: AssetReceipt }>,
    message: string,
  ) => {
    if (!versionRef) return;
    setBusy(name);
    setError(null);
    setReleaseResult(null);
    try {
      const result = await command();
      if (result.receipt) {
        setCommandReceipt({
          versionRef,
          label: message,
          receipt: result.receipt,
        });
      }
      setNotice(message);
      onToast(message, "committed");
      await refreshAfterAcceptedCommand(message, versionRef);
    } catch (caught) {
      const code = assetErrorCode(caught);
      setError(code);
      onToast(`操作未完成（${code}）。`, "blocker");
    } finally {
      setBusy(null);
    }
  };

  const loadMoreInventory = async () => {
    if (!view.has_more || busy !== null) return;
    setBusy("load-more");
    setError(null);
    try {
      const next = await fetchResearchAssets(undefined, nextOffset, view.limit);
      if (
        next.revision < projectionRevisionRef.current ||
        next.inventory_revision !== inventoryRevisionRef.current ||
        next.reference_revision !== referenceRevisionRef.current
      ) {
        setNotice("盘点在翻页期间已更新；请刷新后重新加载后续版本。");
        return;
      }
      projectionRevisionRef.current = next.revision;
      setView((current) => mergeResearchAssetPages(current, next));
      setNextOffset(next.offset + next.items.length);
      setNotice(
        `已读取 ${Math.min(view.items.length + next.items.length, next.total_count)} / ${next.total_count} 个精确版本。`,
      );
    } catch (caught) {
      setError(assetErrorCode(caught));
    } finally {
      setBusy(null);
    }
  };

  const loadReceiptHistory = async () => {
    if (
      !selectedRef ||
      busy !== null ||
      !(
        historyCursor.rolesMore ||
        historyCursor.holdsMore ||
        historyCursor.assessmentsMore
      )
    ) {
      return;
    }
    setBusy("history");
    setError(null);
    const requestedVersionRef = selectedRef;
    const requestedProjectionRevision = projectionRevisionRef.current;
    const requestedInventoryRevision = inventoryRevisionRef.current;
    const requestedReferenceRevision = referenceRevisionRef.current;
    try {
      const [roles, holds, assessments] = await Promise.all([
        historyCursor.rolesMore
          ? fetchAssetRoleHistory(selectedRef, historyCursor.roles)
          : Promise.resolve(null),
        historyCursor.holdsMore
          ? fetchAssetHoldHistory(selectedRef, historyCursor.holds)
          : Promise.resolve(null),
        historyCursor.assessmentsMore
          ? fetchAssetReleaseHistory(selectedRef, historyCursor.assessments)
          : Promise.resolve(null),
      ]);
      if (
        selectedRefRef.current !== requestedVersionRef ||
        projectionRevisionRef.current !== requestedProjectionRevision ||
        inventoryRevisionRef.current !== requestedInventoryRevision ||
        referenceRevisionRef.current !== requestedReferenceRevision
      ) {
        setNotice("回执历史读取期间视图已更新；已忽略旧页，请重试。");
        return;
      }
      setView((current) => ({
        ...current,
        roles: mergeRows(current.roles, roles?.items ?? [], (item) => item.role_ref),
        holds: mergeHoldHistory(current.holds, holds?.items ?? []),
        release_assessments: mergeRows(
          current.release_assessments,
          assessments?.items ?? [],
          (item) => item.assessment_ref,
        ),
      }));
      setHistoryCursor((current) =>
        current.versionRef !== selectedRef
          ? current
          : {
              ...current,
              roles: roles?.next_cursor ?? null,
              holds: holds?.next_cursor ?? null,
              assessments: assessments?.next_cursor ?? null,
              rolesMore: roles?.has_more ?? false,
              holdsMore: holds?.has_more ?? false,
              assessmentsMore: assessments?.has_more ?? false,
            },
      );
      setNotice("已加载更多历史回执记录。");
    } catch (caught) {
      setError(assetErrorCode(caught));
    } finally {
      setBusy(null);
    }
  };

  if (!open) return null;

  const filteredItems = view.items.filter((item) => {
    const q = localFilter.trim().toLowerCase();
    if (!q) return true;
    return (
      item.display_name.toLowerCase().includes(q) ||
      item.memory_ref.toLowerCase().includes(q) ||
      item.asset_ref.toLowerCase().includes(q) ||
      item.source_kind.toLowerCase().includes(q)
    );
  });

  const selected =
    selectedRef !== null
      ? (view.items.find((item) => item.memory_ref === selectedRef) ?? null)
      : (filteredItems[0] ?? null);

  const selectedRoles = view.roles
    .filter((item) => item.version_ref === selected?.memory_ref)
    .sort(
      (left, right) =>
        right.accepted_at - left.accepted_at ||
        right.role_ref.localeCompare(left.role_ref),
    );
  const selectedCustodies = view.custodies.filter(
    (item) => item.version_ref === selected?.memory_ref,
  );
  const selectedHolds = view.holds
    .filter((item) => item.version_ref === selected?.memory_ref)
    .sort(
      (left, right) =>
        right.placed_at - left.placed_at ||
        right.hold_ref.localeCompare(left.hold_ref),
    );
  const selectedAssessments = view.release_assessments
    .filter((item) => item.version_ref === selected?.memory_ref)
    .sort(
      (left, right) =>
        right.assessed_at - left.assessed_at ||
        right.assessment_ref.localeCompare(left.assessment_ref),
    );
  const activeHolds = selectedHolds.filter((item) => item.active);
  const lifecycle =
    selected && lifecycleDetail && lifecycleDetail.versionRef === selected.memory_ref
      ? lifecycleDetail.lifecycle
      : null;
  const selectedLifecycle =
    selected && lifecycle
      ? lifecycle.versions.find((item) => item.version_ref === selected.memory_ref)
      : undefined;
  const canChangeSelected = Boolean(
    selected &&
      lifecycle &&
      selectedLifecycle &&
      selectedLifecycle.state !== "retired" &&
      (lifecycle.current_version_ref === null ||
        lifecycle.current_version_ref === selected.memory_ref),
  );

  const changeBasisHint = !selected
    ? null
    : !lifecycle
      ? "正在读取所选版本的状态。"
      : selectedLifecycle?.state === "retired"
        ? "所选版本已退役。请切换到当前版本，或登记为全新资产。"
        : lifecycle.current_version_ref !== null &&
            lifecycle.current_version_ref !== selected.memory_ref
          ? "当前复用入口已指向其他版本，请先打开当前版本。"
          : lifecycle.current_version_ref === null
            ? "当前复用入口为空，提交变更后将由新版本作为当前可复用版本。"
            : null;

  const allFiveRetirementChecked = RETIREMENT_CHECK_ITEMS.every((item) =>
    Boolean(retireChecks[item.key]),
  );

  const handleFileUploadSelect = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    try {
      const encoded = await encodeUploadedFiles([files[0]]);
      const first = encoded[0];
      if (!first) return;
      setSourceKind("file");
      setCustodyMode("managed");
      setDisplayName(first.relative_path);
      setMediaType(first.media_type);
      setUploadBase64(first.content_base64);
      setServerSelection(null);
      setSourceLocator("");
    } catch (caught) {
      setError(assetErrorCode(caught));
    }
  };

  const handleSubmitIntake = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy !== null || pendingJobRef !== null) return;
    const controller = new AbortController();
    intakeControllerRef.current?.abort();
    intakeControllerRef.current = controller;
    setBusy("intake");
    setError(null);
    setReleaseResult(null);
    try {
      const request: AssetIntakeRequest = {
        source_kind: sourceKind,
        custody_mode: custodyMode,
        display_name: displayName.trim(),
        media_type: mediaType.trim() || "application/octet-stream",
        asynchronous: asynchronous && intakeWorkerReady,
        provenance: { submitted_via: "lumen_research_asset_custody_drawer" },
      };
      if (
        serverSelection &&
        sourceLocator === serverSelection.absolute_path &&
        sourceKind === (serverSelection.kind === "directory" ? "directory" : "local_path")
      ) {
        request.provenance!.server_material_selection = serverSelection;
      }
      if (createNextVersion && selected) {
        if (!lifecycle || !canChangeSelected) {
          throw new ProductError("asset_current_version_required");
        }
        const basis = {
          predecessor_version_ref: selected.memory_ref,
          expected_revision: lifecycle.revision,
          explanation: changeDraft.explanation.trim(),
        };
        let change: AssetChangeRequest;
        if (changeDraft.kind === "correction") {
          if (
            !changeDraft.impact.length &&
            !changeDraft.noAffectedWorkExplanation.trim()
          ) {
            throw new ProductError("asset_change_no_affected_work_explanation_required");
          }
          const evidence = changeDraft.evidenceRefs.map((ref) =>
            view.items.find((item) => item.memory_ref === ref),
          );
          if (
            !changeDraft.error.trim() ||
            !changeDraft.scope.trim() ||
            !evidence.length ||
            evidence.some((item) => !item) ||
            changeDraft.impact.some(
              (item) => !item.work_ref.trim() || !item.explanation.trim(),
            )
          ) {
            throw new ProductError("asset_correction_basis_required");
          }
          change = {
            ...basis,
            kind: "correction",
            error: changeDraft.error.trim(),
            scope: changeDraft.scope.trim(),
            evidence_bindings: evidence.flatMap((item) =>
              item
                ? [
                    {
                      asset_ref: item.asset_ref,
                      version_ref: item.memory_ref,
                      content_hash: item.content_hash,
                      manifest_hash: item.manifest_hash,
                      receipt: item.receipt,
                    },
                  ]
                : [],
            ),
            impact: changeDraft.impact.map((item) => ({
              ...item,
              work_ref: item.work_ref.trim(),
              explanation: item.explanation.trim(),
            })),
            ...(!changeDraft.impact.length
              ? {
                  no_affected_work_explanation:
                    changeDraft.noAffectedWorkExplanation.trim(),
                }
              : {}),
          };
        } else {
          change = { ...basis, kind: changeDraft.kind };
        }
        request.asset_ref = selected.asset_ref;
        request.change = change;
      }

      if (sourceKind === "text") {
        request.text = textContent;
      } else if (sourceKind === "file") {
        if (!uploadBase64) throw new ProductError("asset_upload_file_required");
        request.content_base64 = uploadBase64;
      } else {
        request.source_locator = sourceLocator.trim();
      }

      let result = await submitAssetIntake(request);
      if (controller.signal.aborted) return;
      setPendingJobRef(result.job_ref);
      setNotice(`资产接纳状态：${result.status} · ${result.job_ref}`);
      if (["queued", "processing"].includes(result.status)) {
        result = await waitForIntake(result.job_ref, controller.signal);
      }
      await finishIntake(result);
    } catch (caught) {
      if (!controller.signal.aborted) {
        const code = assetErrorCode(caught);
        setError(code);
        onToast(`资产登记未完成（${code}）。`, "blocker");
      }
    } finally {
      if (intakeControllerRef.current === controller) {
        intakeControllerRef.current = null;
      }
      setBusy(null);
    }
  };

  const handlePlaceHold = async () => {
    if (!selected || !holdReason.trim() || busy !== null) return;
    setBusy("hold");
    setError(null);
    setReleaseResult(null);
    try {
      const result = await placeAssetHold(selected.memory_ref, holdReason.trim());
      setCommandReceipt({
        versionRef: selected.memory_ref,
        label: "已放置保留冻结",
        receipt: result.placement_receipt,
      });
      const msg = "已放置保留冻结（Hold），释放资格核查将保持安全拦截。";
      setNotice(msg);
      onToast(msg, "committed");
      await refreshAfterAcceptedCommand(msg, selected.memory_ref);
    } catch (caught) {
      setError(assetErrorCode(caught));
    } finally {
      setBusy(null);
    }
  };

  const handleReleaseHold = async (holdRef: string) => {
    if (!selected || busy !== null) return;
    setBusy("release-hold");
    setError(null);
    setReleaseResult(null);
    try {
      const result = await releaseAssetHold(holdRef);
      if (result.release_receipt) {
        setCommandReceipt({
          versionRef: selected.memory_ref,
          label: "已释放保留冻结",
          receipt: result.release_receipt,
        });
      }
      const msg = "已释放该条保留冻结（Hold）；原件字节保持完整。";
      setNotice(msg);
      onToast(msg, "committed");
      await refreshAfterAcceptedCommand(msg, selected.memory_ref);
    } catch (caught) {
      setError(assetErrorCode(caught));
    } finally {
      setBusy(null);
    }
  };

  const handleAssessRelease = async () => {
    if (!selected || busy !== null) return;
    setBusy("release");
    setError(null);
    setReleaseResult(null);
    try {
      const result = await assessAssetRelease(
        selected.memory_ref,
        view.reference_revision,
      );
      setCommandReceipt({
        versionRef: selected.memory_ref,
        label: "释放资格核查",
        receipt: result.receipt,
      });
      const acceptedNotice = result.eligible
        ? "核查结果：具备可释放资格（仅签收评估，绝不会自动删除任何文件）。"
        : `核查结果：未通过（fail closed · ${result.reason_codes.join(" · ")}）`;
      setNotice(acceptedNotice);
      const next = await refreshAfterAcceptedCommand(acceptedNotice, selected.memory_ref);
      if (next === null) return;
      const refreshedItem = next.items.find(
        (item) => item.memory_ref === selected.memory_ref,
      );
      const refreshedHold = next.holds.some(
        (item) => item.version_ref === selected.memory_ref && item.active,
      );
      if (
        result.expected_reference_revision === view.reference_revision &&
        result.observed_reference_revision === next.reference_revision &&
        (!result.eligible ||
          (refreshedItem?.integrity === "verified" &&
            refreshedItem.availability === "available" &&
            !refreshedHold))
      ) {
        setReleaseResult({
          versionRef: selected.memory_ref,
          referenceRevision: result.observed_reference_revision,
          eligible: result.eligible,
          reasons: result.reason_codes,
        });
      } else {
        setNotice("释放资格核查回执已保留，但刷新后状态已变化，请重新核查。");
      }
    } catch (caught) {
      setError(assetErrorCode(caught));
    } finally {
      setBusy(null);
    }
  };

  const handleRetireVersion = async () => {
    if (
      !selected ||
      !lifecycle ||
      !lifecycleDetail ||
      !allFiveRetirementChecked ||
      !retireExplanation.trim() ||
      busy !== null
    ) {
      return;
    }
    const versionRef = selected.memory_ref;
    setBusy("retirement");
    setError(null);
    setRetirementFailure(null);
    try {
      const result = await retireResearchAsset(versionRef, {
        expected_revision: lifecycle.revision,
        expected_reference_revision: lifecycleDetail.referenceRevision,
        explanation: retireExplanation.trim(),
        low_value: true,
        obsolete: true,
        incorrect: true,
        impact_understood: true,
        has_explanation_value: false,
      });
      setCommandReceipt({
        versionRef,
        label: "版本退役已接纳",
        receipt: result.receipt,
      });
      const msg = "退役已接纳，该版本不再参与新复用，精确历史与原件仍可查阅。";
      setNotice(msg);
      onToast(msg, "committed");
      await refreshAfterAcceptedCommand(msg, versionRef);
    } catch (caught) {
      const failure =
        caught instanceof ProductError ? caught : new ProductError(assetErrorCode(caught));
      setRetirementFailure(failure);
      setError(failure.code);
      setLifecycleQueryTick((tick) => tick + 1);
    } finally {
      setBusy(null);
    }
  };

  const failureStrings = (key: string): string[] => {
    const value = retirementFailure?.details?.[key];
    return Array.isArray(value)
      ? value.filter((entry): entry is string => typeof entry === "string")
      : [];
  };

  const intakeBlocker =
    busy !== null
      ? "正在处理当前操作，请稍候。"
      : pendingJobRef !== null
        ? "上次资产接纳仍在恢复中，请等待结果。"
        : !displayName.trim()
          ? "请填写资产显示名称。"
          : sourceKind === "text" && !textContent.trim()
            ? "请填写要登记的文本内容。"
            : sourceKind === "file" && !uploadBase64
              ? "请先选择要上传的本地文件。"
              : sourceKind !== "text" && sourceKind !== "file" && !sourceLocator.trim()
                ? "请输入服务器路径或外部链接。"
                : createNextVersion && !canChangeSelected
                  ? (changeBasisHint ?? "所选版本目前不能作为变更基础。")
                  : createNextVersion && !changeDraft.explanation.trim()
                    ? "请填写版本变更说明。"
                    : createNextVersion &&
                        changeDraft.kind === "correction" &&
                        (!changeDraft.error.trim() ||
                          !changeDraft.scope.trim() ||
                          !changeDraft.evidenceRefs.length ||
                          changeDraft.impact.some(
                            (item) => !item.work_ref.trim() || !item.explanation.trim(),
                          ))
                      ? "请补全错误描述、更正范围、精确依据及受影响工作说明。"
                      : createNextVersion &&
                          changeDraft.kind === "correction" &&
                          !changeDraft.impact.length &&
                          !changeDraft.noAffectedWorkExplanation.trim()
                        ? "请填写无受影响工作的核查说明。"
                        : null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="底层资产保管与生命周期（高级）"
      data-testid="p3-custody-drawer"
      className="fixed inset-0 z-40 flex justify-end bg-[#172033]/35 backdrop-blur-[3px] p-2 sm:p-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) handleClose();
      }}
    >
      <section className="flex h-full w-full max-w-[min(1120px,calc(100vw-1rem))] flex-col overflow-hidden rounded-[20px] border border-mr-border bg-white shadow-mr-dialog">
        {/* Top Drawer Header */}
        <header className="mr-lumen-dialog-header shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-mr-border px-4 py-3">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Button
              ref={closeButtonRef}
              variant="outline"
              size="sm"
              data-testid="p3-custody-close-btn"
              onClick={handleClose}
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              <span>返回研究资料</span>
            </Button>
            <span className="inline-flex items-center gap-1.5 text-[15px] font-semibold text-mr-ink">
              <Archive className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <span>底层资产保管（高级）</span>
            </span>
            <Badge tone="neutral" className="mr-tabular">
              已保存内容版本：{view.total_count}
            </Badge>
            <Badge tone={verificationWorkerReady ? "committed" : "caution"}>
              {verificationWorkerReady ? "校验服务就绪" : "校验服务暂不可用"}
            </Badge>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <Button
              variant="outline"
              size="sm"
              disabled={busy !== null}
              onClick={() =>
                void refresh(selectedRef ?? undefined).catch((caught) =>
                  setError(assetErrorCode(caught)),
                )
              }
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新盘点</span>
            </Button>
            <Button
              variant={showIntakePanel ? "secondary" : "primary"}
              size="sm"
              data-testid="p3-custody-new-intake-btn"
              onClick={() => {
                setCreateNextVersion(false);
                setShowIntakePanel((prev) => !prev);
              }}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{showIntakePanel ? "收起登记表单" : "登记新资产 / 外链目录"}</span>
            </Button>
          </div>
        </header>

        {/* Recovery Banners (Global durable intake + Scoped quest_creation intake recovery) */}
        {pendingJobRef ? (
          <div
            role="status"
            data-testid="p3-custody-intake-recovery-banner"
            className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-mr-accent-border bg-mr-accent-soft/55 px-4 py-2 text-[12px] text-mr-accent-fg-soft"
          >
            <span className="inline-flex items-center gap-2 font-medium">
              <Loader2 className="h-3.5 w-3.5 animate-spin mr-spin" aria-hidden="true" />
              <span>正在恢复未完成的资产登记任务：{pendingJobRef}</span>
            </span>
          </div>
        ) : null}

        {scopedRecoveries.length > 0 || scopedRecoveryError ? (
          <div
            role="status"
            data-testid="p3-custody-scoped-recovery-banner"
            className="shrink-0 border-b border-mr-caution-border bg-mr-caution-bg px-4 py-2.5 text-[12px] text-mr-caution-fg space-y-2"
          >
            <div className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>检测到课题创建期间留存的待恢复资产登记任务</span>
            </div>
            {scopedRecoveryError ? (
              <p className="m-0 font-mono">恢复索引读取异常：{scopedRecoveryError}</p>
            ) : null}
            <div className="space-y-1.5">
              {scopedRecoveries.map((pointer) => (
                <div
                  key={pointer.job_ref}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-mr-caution-border/80 bg-white px-3 py-1.5 text-mr-ink"
                >
                  <div className="min-w-0">
                    <span className="font-semibold">{pointer.display_name}</span>
                    <span className="ml-2 font-mono text-mr-ink-muted">
                      {pointer.job_ref}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busy !== null}
                      onClick={() => void handleResumeScopedIntake(pointer)}
                    >
                      恢复查询
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy !== null}
                      onClick={() => handleDismissScopedIntake(pointer)}
                    >
                      确认清除
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {/* Honest Scope Notice */}
        <div className="shrink-0 flex items-center gap-2 border-b border-mr-divider bg-mr-surface-subtle/60 px-4 py-2 text-[12px] text-mr-ink-secondary">
          <Info className="h-3.5 w-3.5 shrink-0 text-mr-ink-muted" aria-hidden="true" />
          <span>
            此处展示跨项目底层不可变对象库；登记不会移动或删除原件，日常给当前项目补充材料也可在「人类指导与资料」直接提交。
          </span>
        </div>

        {/* Main Split Body */}
        <div className="flex flex-1 min-h-0 flex-col md:flex-row overflow-hidden">
          {/* Left Compact Version Inventory */}
          <aside className="w-full md:w-[290px] max-h-[240px] md:max-h-none shrink-0 border-b md:border-b-0 md:border-r border-mr-divider bg-mr-surface-subtle/35 flex flex-col min-h-0">
            <div className="shrink-0 p-2.5 border-b border-mr-divider space-y-1">
              <Input
                value={localFilter}
                onChange={(e) => setLocalFilter(e.target.value)}
                placeholder="筛选当前已加载版本…"
                aria-label="筛选当前已加载的底层资产"
                className="h-8 text-[12px] bg-white"
              />
              <div className="text-[12px] text-mr-ink-muted mr-tabular">
                已加载 {view.items.length} / 共 {view.total_count} 项
              </div>
            </div>

            <div
              role="list"
              aria-label="资产版本清单"
              className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-2 space-y-1.5"
            >
              {filteredItems.length === 0 ? (
                <p className="m-0 px-2 py-4 text-[12px] text-mr-ink-muted text-center">
                  {view.items.length === 0
                    ? "尚无已登记的资产版本。"
                    : "当前已加载列表中无匹配项。"}
                </p>
              ) : (
                filteredItems.map((item) => {
                  const isSelected =
                    selected?.memory_ref === item.memory_ref && !showIntakePanel;
                  const hasActiveHold = view.holds.some(
                    (h) => h.version_ref === item.memory_ref && h.active,
                  );
                  return (
                    <button
                      key={item.memory_ref}
                      type="button"
                      role="listitem"
                      disabled={busy !== null}
                      data-testid={`custody-item-${item.memory_ref}`}
                      onClick={() => {
                        setSelectedRef(item.memory_ref);
                        setShowIntakePanel(false);
                      }}
                      className={cn(
                        "w-full rounded-[12px] border p-2.5 text-left transition-colors cursor-pointer space-y-1 disabled:opacity-60",
                        isSelected
                          ? "border-mr-accent bg-mr-accent-soft/45 shadow-xs"
                          : "border-mr-divider bg-white hover:border-mr-accent-border",
                      )}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-[13px] font-semibold text-mr-ink truncate">
                          {item.display_name}
                        </span>
                        <Badge tone="neutral" className="py-0 shrink-0 font-mono">
                          v{item.version_number}
                        </Badge>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-mr-ink-muted mr-tabular">
                        <span>
                          {item.custody_modes.map(describeCustodyShort).join(" + ") ||
                            item.source_kind}
                        </span>
                        <span>·</span>
                        <span>{formatByteSize(item.byte_count)}</span>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                        <Badge
                          tone={item.integrity === "verified" ? "committed" : "caution"}
                          className="py-0"
                        >
                          完整性：{item.integrity}
                        </Badge>
                        <Badge
                          tone={item.availability === "available" ? "committed" : "blocker"}
                          className="py-0"
                        >
                          可用：{item.availability}
                        </Badge>
                      </div>
                      {hasActiveHold ? (
                        <div className="inline-flex items-center gap-1 text-[12px] font-medium text-mr-caution-fg">
                          <Lock className="h-3 w-3" aria-hidden="true" />
                          <span>已冻结保留</span>
                        </div>
                      ) : null}
                    </button>
                  );
                })
              )}

              {view.has_more ? (
                <Button
                  variant="outline"
                  size="sm"
                  className="w-full"
                  disabled={busy !== null}
                  onClick={() => void loadMoreInventory()}
                >
                  {busy === "load-more"
                    ? "正在读取下一页…"
                    : `加载更多（已显示 ${view.items.length} / ${view.total_count}）`}
                </Button>
              ) : null}
            </div>
          </aside>

          {/* Right Detail / Intake Workspace */}
          <div className="flex-1 min-w-0 min-h-0 overflow-y-auto mr-pane-scroll p-4 space-y-4">
            {showIntakePanel ? (
              <form
                onSubmit={(e) => void handleSubmitIntake(e)}
                data-testid="p3-custody-intake-form"
                className="rounded-[14px] border border-mr-border bg-white p-4 space-y-3.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider pb-2.5">
                  <div>
                    <h4 className="m-0 text-[15px] font-semibold text-mr-ink">
                      {createNextVersion && selected
                        ? `为「${selected.display_name}」登记下一版本`
                        : "登记新研究资产 / 挂载本地外链目录"}
                    </h4>
                    <p className="m-0 text-[12px] text-mr-ink-secondary">
                      本地外链（linked_local）原位只读挂载不复制原件；受管副本（managed）按精确字节入库校验。
                    </p>
                  </div>
                  {selected ? (
                    <label className="inline-flex items-center gap-2 text-[12px] font-medium text-mr-ink cursor-pointer">
                      <Checkbox
                        checked={createNextVersion}
                        disabled={busy !== null || !canChangeSelected}
                        onCheckedChange={(v) => setCreateNextVersion(Boolean(v))}
                      />
                      <span>作为当前选中资产的下一版本</span>
                    </label>
                  ) : null}
                </div>

                {changeBasisHint ? (
                  <p className="m-0 text-[12px] text-mr-ink-muted">{changeBasisHint}</p>
                ) : null}

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                  <label className="space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">来源类型</span>
                    <select
                      aria-label="资产来源类型"
                      value={sourceKind}
                      disabled={busy !== null}
                      onChange={(e) => {
                        const nextKind = e.target.value as SourceKindOption;
                        setSourceKind(nextKind);
                        if (nextKind === "text") {
                          setMediaType("text/markdown; charset=utf-8");
                        } else if (nextKind === "directory") {
                          setMediaType("application/x-directory");
                        } else if (nextKind === "link") {
                          setMediaType("text/uri-list");
                        } else {
                          setMediaType("application/octet-stream");
                        }
                      }}
                      className="h-9 w-full rounded-[10px] border border-mr-border bg-white px-3 text-[13px] text-mr-ink"
                    >
                      {(Object.keys(SOURCE_KIND_LABELS) as SourceKindOption[]).map(
                        (kind) => (
                          <option key={kind} value={kind}>
                            {SOURCE_KIND_LABELS[kind]}
                          </option>
                        ),
                      )}
                    </select>
                  </label>

                  <label className="space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">保管方式</span>
                    <select
                      aria-label="资产保管方式"
                      value={custodyMode}
                      disabled={
                        busy !== null ||
                        sourceKind === "text" ||
                        sourceKind === "file" ||
                        sourceKind === "link"
                      }
                      onChange={(e) =>
                        setCustodyMode(e.target.value as "managed" | "linked_local")
                      }
                      className="h-9 w-full rounded-[10px] border border-mr-border bg-white px-3 text-[13px] text-mr-ink disabled:opacity-60"
                    >
                      <option value="linked_local">
                        本地外链（linked_local · 不复制原件）
                      </option>
                      <option value="managed">
                        受管副本（managed · 完整校验入库）
                      </option>
                    </select>
                  </label>
                </div>

                {sourceKind !== "text" && sourceKind !== "link" && sourceKind !== "file" ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busy !== null}
                      onClick={() => setServerPickerOpen(true)}
                    >
                      <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>浏览服务器文件或目录</span>
                    </Button>
                    <span className="text-[12px] text-mr-ink-muted">
                      选择仅核对来源元数据，点击下方“确认登记资产”才会正式入库。
                    </span>
                  </div>
                ) : null}

                {sourceKind === "file" ? (
                  <div className="space-y-1 text-[12px]">
                    <span className="font-semibold text-mr-ink-secondary">
                      选择本地文件上传
                    </span>
                    <label className="inline-flex items-center gap-2 rounded-[10px] border border-mr-border bg-mr-surface-subtle px-3 py-2 cursor-pointer hover:bg-white">
                      <Upload className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                      <span className="text-[13px] text-mr-ink">
                        {uploadBase64 ? `已选择：${displayName}` : "点击选择本地文件…"}
                      </span>
                      <input
                        type="file"
                        className="sr-only"
                        disabled={busy !== null}
                        onChange={(e) => void handleFileUploadSelect(e.target.files)}
                      />
                    </label>
                  </div>
                ) : null}

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                  <label className="space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">显示名称 *</span>
                    <Input
                      required
                      value={displayName}
                      disabled={busy !== null}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="例如：cohort-dataset-v1"
                      className="h-9 text-[13px]"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="font-semibold text-mr-ink-secondary">媒体类型 *</span>
                    <Input
                      required
                      value={mediaType}
                      disabled={busy !== null}
                      onChange={(e) => setMediaType(e.target.value)}
                      className="h-9 font-mono text-[12px]"
                    />
                  </label>
                </div>

                {sourceKind === "text" ? (
                  <label className="block space-y-1 text-[12px]">
                    <span className="font-semibold text-mr-ink-secondary">原始文本 *</span>
                    <Textarea
                      rows={5}
                      required
                      value={textContent}
                      disabled={busy !== null}
                      onChange={(e) => setTextContent(e.target.value)}
                      placeholder="输入 Markdown 或纯文本内容…"
                    />
                  </label>
                ) : sourceKind !== "file" ? (
                  <label className="block space-y-1 text-[12px]">
                    <span className="font-semibold text-mr-ink-secondary">
                      {sourceKind === "link" ? "外部链接 URL *" : "服务器绝对路径 *"}
                    </span>
                    <Input
                      required
                      type={sourceKind === "link" ? "url" : "text"}
                      value={sourceLocator}
                      disabled={busy !== null}
                      onChange={(e) => setSourceLocator(e.target.value)}
                      placeholder={sourceKind === "link" ? "https://..." : "/data/..."}
                      className="h-9 font-mono text-[12px]"
                    />
                  </label>
                ) : null}

                {createNextVersion && selected && lifecycle ? (
                  <div className="rounded-[12px] border border-mr-accent-border bg-mr-accent-soft/25 p-3.5 space-y-3 text-[12px]">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-mr-accent-fg-soft">
                        版本变更说明（基于 {selected.memory_ref} · r{lifecycle.revision}）
                      </span>
                      <select
                        aria-label="版本变更类型"
                        value={changeDraft.kind}
                        disabled={busy !== null}
                        onChange={(e) =>
                          setChangeDraft((prev) => ({
                            ...prev,
                            kind: e.target.value as AssetChangeDraft["kind"],
                          }))
                        }
                        className="h-8 rounded-[8px] border border-mr-border bg-white px-2.5 text-[12px]"
                      >
                        <option value="supplement">补充（supplement）</option>
                        <option value="substantive_change">
                          实质变更（substantive_change）
                        </option>
                        <option value="correction">更正（correction）</option>
                      </select>
                    </div>

                    <label className="block space-y-1">
                      <span className="font-semibold text-mr-ink-secondary">
                        变更说明与影响 *
                      </span>
                      <Textarea
                        rows={2}
                        required
                        value={changeDraft.explanation}
                        disabled={busy !== null}
                        onChange={(e) =>
                          setChangeDraft((prev) => ({
                            ...prev,
                            explanation: e.target.value,
                          }))
                        }
                      />
                    </label>

                    {changeDraft.kind === "correction" ? (
                      <div className="space-y-2.5">
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                          <label className="space-y-1">
                            <span className="font-semibold text-mr-ink-secondary">
                              发现的错误 *
                            </span>
                            <Input
                              required
                              value={changeDraft.error}
                              disabled={busy !== null}
                              onChange={(e) =>
                                setChangeDraft((prev) => ({
                                  ...prev,
                                  error: e.target.value,
                                }))
                              }
                              className="h-8 text-[12px] bg-white"
                            />
                          </label>
                          <label className="space-y-1">
                            <span className="font-semibold text-mr-ink-secondary">
                              更正范围 *
                            </span>
                            <Input
                              required
                              value={changeDraft.scope}
                              disabled={busy !== null}
                              onChange={(e) =>
                                setChangeDraft((prev) => ({
                                  ...prev,
                                  scope: e.target.value,
                                }))
                              }
                              className="h-8 text-[12px] bg-white"
                            />
                          </label>
                        </div>

                        <div className="space-y-1">
                          <span className="font-semibold text-mr-ink-secondary">
                            更正依据的精确版本 *
                          </span>
                          <div className="max-h-28 overflow-y-auto rounded-[9px] border border-mr-divider bg-white p-2 space-y-1">
                            {view.items.map((item) => (
                              <label
                                key={item.memory_ref}
                                className="flex items-center gap-2 cursor-pointer"
                              >
                                <Checkbox
                                  checked={changeDraft.evidenceRefs.includes(
                                    item.memory_ref,
                                  )}
                                  onCheckedChange={(checked) =>
                                    setChangeDraft((prev) => ({
                                      ...prev,
                                      evidenceRefs: checked
                                        ? [...prev.evidenceRefs, item.memory_ref]
                                        : prev.evidenceRefs.filter(
                                            (r) => r !== item.memory_ref,
                                          ),
                                    }))
                                  }
                                />
                                <span>
                                  {item.display_name} · v{item.version_number}
                                </span>
                              </label>
                            ))}
                          </div>
                        </div>

                        {changeDraft.impact.length === 0 ? (
                          <label className="block space-y-1">
                            <span className="font-semibold text-mr-ink-secondary">
                              无受影响工作核查说明 *
                            </span>
                            <Textarea
                              rows={2}
                              required
                              value={changeDraft.noAffectedWorkExplanation}
                              disabled={busy !== null}
                              onChange={(e) =>
                                setChangeDraft((prev) => ({
                                  ...prev,
                                  noAffectedWorkExplanation: e.target.value,
                                }))
                              }
                              placeholder="写明已核查的工作范围，以及判断无受影响工作的理由"
                            />
                          </label>
                        ) : null}

                        {changeDraft.impact.map((row, idx) => (
                          <div
                            key={idx}
                            className="rounded-[10px] border border-mr-divider bg-white p-2.5 space-y-2"
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-mr-ink">
                                受影响工作 {idx + 1}
                              </span>
                              <button
                                type="button"
                                onClick={() =>
                                  setChangeDraft((prev) => ({
                                    ...prev,
                                    impact: prev.impact.filter((_, i) => i !== idx),
                                  }))
                                }
                                className="text-mr-blocker-fg hover:underline cursor-pointer"
                              >
                                移除
                              </button>
                            </div>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                              <Input
                                value={row.work_ref}
                                placeholder="工作引用"
                                onChange={(e) =>
                                  setChangeDraft((prev) => ({
                                    ...prev,
                                    impact: prev.impact.map((entry, i) =>
                                      i === idx
                                        ? { ...entry, work_ref: e.target.value }
                                        : entry,
                                    ),
                                  }))
                                }
                                className="h-8 text-[12px]"
                              />
                              <select
                                value={row.judgment}
                                onChange={(e) =>
                                  setChangeDraft((prev) => ({
                                    ...prev,
                                    impact: prev.impact.map((entry, i) =>
                                      i === idx
                                        ? {
                                            ...entry,
                                            judgment: e.target
                                              .value as AssetChangeDraft["impact"][number]["judgment"],
                                          }
                                        : entry,
                                    ),
                                  }))
                                }
                                className="h-8 rounded-[8px] border border-mr-border bg-white px-2 text-[12px]"
                              >
                                <option value="unknown">待核实</option>
                                <option value="unaffected">不受影响</option>
                                <option value="recheck">需要复核</option>
                                <option value="redo">需要重做</option>
                              </select>
                            </div>
                            <Input
                              value={row.explanation}
                              placeholder="影响判断理由"
                              onChange={(e) =>
                                setChangeDraft((prev) => ({
                                  ...prev,
                                  impact: prev.impact.map((entry, i) =>
                                    i === idx
                                      ? { ...entry, explanation: e.target.value }
                                      : entry,
                                  ),
                                }))
                              }
                              className="h-8 text-[12px]"
                            />
                          </div>
                        ))}

                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            setChangeDraft((prev) => ({
                              ...prev,
                              impact: [
                                ...prev.impact,
                                { work_ref: "", judgment: "unknown", explanation: "" },
                              ],
                            }))
                          }
                        >
                          添加受影响工作
                        </Button>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                <label className="inline-flex items-center gap-2 text-[12px] text-mr-ink-secondary cursor-pointer">
                  <Checkbox
                    checked={asynchronous}
                    disabled={busy !== null || !intakeWorkerReady}
                    onCheckedChange={(v) => setAsynchronous(Boolean(v))}
                  />
                  <span>
                    {intakeWorkerReady
                      ? "异步接纳（中断后自动由后台持久化任务恢复）"
                      : "异步接纳服务暂不可用（同步接纳仍可正常使用）"}
                  </span>
                </label>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <span role="status" className="text-[12px] text-mr-ink-muted">
                    {intakeBlocker ?? "准备就绪，可提交登记。"}
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowIntakePanel(false)}
                    >
                      取消
                    </Button>
                    <Button
                      type="submit"
                      variant="primary"
                      size="sm"
                      disabled={intakeBlocker !== null}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {busy === "intake"
                          ? "正在登记…"
                          : createNextVersion
                            ? "确认登记新版本"
                            : "确认登记资产"}
                      </span>
                    </Button>
                  </div>
                </div>
              </form>
            ) : selected ? (
              <>
                {/* Selected Asset Summary Card */}
                <div className="rounded-[14px] border border-mr-border bg-mr-surface-subtle/45 p-4 space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <h4 className="m-0 text-[16px] font-semibold text-mr-ink">
                          {selected.display_name}
                        </h4>
                        <Badge
                          tone={
                            selectedLifecycle?.state === "retired"
                              ? "cancelled"
                              : selectedLifecycle?.state === "superseded"
                                ? "neutral"
                                : "committed"
                          }
                        >
                          {selectedLifecycle
                            ? `${ASSET_LIFECYCLE_LABELS[selectedLifecycle.state]} · v${selected.version_number}`
                            : `v${selected.version_number}`}
                        </Badge>
                        {selected.custody_modes.map((mode) => (
                          <Badge
                            key={mode}
                            tone={mode === "linked_local" ? "pending" : "neutral"}
                          >
                            {describeCustodyShort(mode)}
                          </Badge>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-mr-ink-muted mr-tabular">
                        <span>大小：{formatByteSize(selected.byte_count)}</span>
                        <span>·</span>
                        <span>完整性：{selected.integrity}</span>
                        <span>·</span>
                        <span>可用性：{selected.availability}</span>
                        <span>·</span>
                        <span>
                          核验：
                          {selected.verification_observed_at === null
                            ? "待核验"
                            : new Date(
                                selected.verification_observed_at * 1000,
                              ).toLocaleString("zh-CN")}
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      <a
                        href={`/api/v1/research-assets/${encodeURIComponent(selected.memory_ref)}/content`}
                        className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-mr-border bg-white px-3 text-[12px] font-medium text-mr-ink hover:bg-mr-accent-soft/55 hover:border-mr-accent-border hover:text-mr-accent-fg-soft transition-colors"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>只读下载</span>
                      </a>
                      {selectedLifecycle?.state !== "retired" ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null || !canChangeSelected}
                          onClick={() => {
                            setCreateNextVersion(true);
                            setDisplayName(selected.display_name);
                            setMediaType(selected.media_type);
                            setShowIntakePanel(true);
                          }}
                        >
                          <GitCommitHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>升版 / 更正</span>
                        </Button>
                      ) : null}
                    </div>
                  </div>

                  {/* Managed Custody Handoff */}
                  {!selected.custody_modes.includes("managed") ||
                  (selected.integrity === "failed" &&
                    selected.availability === "available") ? (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2 text-[12px]">
                      <span className="inline-flex items-center gap-1.5 text-mr-ink-secondary">
                        <HardDrive
                          className="h-3.5 w-3.5 text-mr-pending-fg shrink-0"
                          aria-hidden="true"
                        />
                        <span>
                          {selected.custody_modes.includes("managed")
                            ? "检测到受管副本校验异常，可从可用原件重新校验并修复受管副本。"
                            : "当前仅本地外链保存；如需长期固化为系统只读副本，可移交至受管托管（原件不删除）。"}
                        </span>
                      </span>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        data-testid="p3-custody-handoff-btn"
                        onClick={() =>
                          void runCommand(
                            selected.memory_ref,
                            "handoff",
                            () => handoffAssetToManaged(selected.memory_ref),
                            "已接纳受管副本移交命令，原件保持不动。",
                          )
                        }
                      >
                        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>
                          {selected.custody_modes.includes("managed")
                            ? "修复受管副本"
                            : "移交至受管副本"}
                        </span>
                      </Button>
                    </div>
                  ) : null}
                </div>

                {/* Quest Semantic Role Assignment */}
                <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5 text-[12px]">
                  <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-mr-ink">
                    <Link2 className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
                    <span>研究项目角色归属（{selectedRoles.length}）</span>
                  </div>
                  {selectedRoles.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {selectedRoles.map((r) => (
                        <Badge key={r.role_ref} tone="neutral">
                          {r.role === "evidence" ? "研究证据" : "项目源材料"} ·{" "}
                          {r.quest_ref}
                        </Badge>
                      ))}
                    </div>
                  ) : (
                    <p className="m-0 text-mr-ink-muted">
                      尚未绑定到具体研究项目角色；赋予角色不会修改资产本身。
                    </p>
                  )}

                  {selectedLifecycle?.state !== "retired" ? (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <Input
                        value={roleQuestInput}
                        disabled={busy !== null}
                        onChange={(e) => setRoleQuestInput(e.target.value)}
                        placeholder="Quest 编号"
                        aria-label="目标研究项目编号"
                        className="h-8 w-[180px] font-mono text-[12px]"
                      />
                      <select
                        value={roleChoice}
                        disabled={busy !== null}
                        onChange={(e) =>
                          setRoleChoice(
                            e.target.value as "quest_source_material" | "evidence",
                          )
                        }
                        aria-label="资产角色类型"
                        className="h-8 rounded-[8px] border border-mr-border bg-white px-2.5 text-[12px]"
                      >
                        <option value="quest_source_material">
                          项目源材料（quest_source_material）
                        </option>
                        <option value="evidence">研究证据（evidence）</option>
                      </select>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null || !roleQuestInput.trim()}
                        onClick={() =>
                          void runCommand(
                            selected.memory_ref,
                            "role",
                            () =>
                              acceptAssetRole(
                                selected.memory_ref,
                                roleChoice,
                                roleQuestInput.trim(),
                              ),
                            `已赋予${roleChoice === "evidence" ? "研究证据" : "项目源材料"}角色。`,
                          )
                        }
                      >
                        赋予角色
                      </Button>
                    </div>
                  ) : null}
                </div>

                {/* Version Lineage & Lifecycle History */}
                <div className="rounded-[14px] border border-mr-border bg-white p-4 space-y-2.5 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[13px] font-semibold text-mr-ink">
                      版本沿革与保留历史
                      {lifecycle ? `（r${lifecycle.revision} · ${lifecycle.versions.length} 个版本）` : ""}
                    </span>
                    {lifecycle?.current_version_ref &&
                    lifecycle.current_version_ref !== selected.memory_ref ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() => setSelectedRef(lifecycle.current_version_ref)}
                      >
                        打开当前可复用版本
                      </Button>
                    ) : null}
                  </div>

                  {!lifecycle ? (
                    <p className="m-0 text-mr-ink-muted">正在读取版本生命周期…</p>
                  ) : (
                    <div className="space-y-2">
                      {lifecycle.versions.map((ver) => (
                        <div
                          key={ver.version_ref}
                          className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/45 p-2.5 space-y-1.5"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <button
                              type="button"
                              disabled={busy !== null}
                              onClick={() => setSelectedRef(ver.version_ref)}
                              className="font-mono font-semibold text-mr-accent-fg-soft hover:underline cursor-pointer"
                            >
                              {ver.version_ref}
                            </button>
                            <Badge
                              tone={
                                ver.state === "retired"
                                  ? "cancelled"
                                  : ver.state === "current"
                                    ? "committed"
                                    : "neutral"
                              }
                            >
                              {ASSET_LIFECYCLE_LABELS[ver.state]}
                            </Badge>
                          </div>
                          {ver.changes.map((chg) => (
                            <div
                              key={chg.change_ref}
                              className="border-t border-mr-divider pt-1.5 space-y-0.5 text-mr-ink-secondary"
                            >
                              <div className="font-semibold text-mr-ink">
                                {ASSET_CHANGE_KIND_LABELS[chg.kind]}
                              </div>
                              <p className="m-0 text-[13px] text-mr-ink">{chg.explanation}</p>
                              {chg.error ? <p className="m-0">错误：{chg.error}</p> : null}
                              {chg.scope ? <p className="m-0">范围：{chg.scope}</p> : null}
                              {chg.no_affected_work_explanation ? (
                                <p className="m-0">
                                  无受影响工作核查：{chg.no_affected_work_explanation}
                                </p>
                              ) : null}
                              {chg.impact?.map((imp) => (
                                <p key={imp.work_ref} className="m-0">
                                  {imp.work_ref} · {ASSET_IMPACT_LABELS[imp.judgment]} ·{" "}
                                  {imp.explanation}
                                </p>
                              ))}
                            </div>
                          ))}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Folded Governance Zone: Holds, ReleaseEligibility, Cautious Retirement */}
                <Collapsible open={dangerZoneOpen} onOpenChange={setDangerZoneOpen}>
                  <CollapsibleTrigger
                    type="button"
                    data-testid="p3-custody-danger-toggle"
                    className="flex w-full items-center justify-between gap-2 rounded-[14px] border border-mr-caution-border/80 bg-mr-caution-bg/35 px-4 py-2.5 text-[13px] font-semibold text-mr-caution-fg hover:bg-mr-caution-bg/60 cursor-pointer transition-colors"
                  >
                    <span className="inline-flex items-center gap-2">
                      <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                      <span>冻结（Hold）、释放资格核查与审慎退役</span>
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
                        1. 保留冻结（Hold · 活跃 {activeHolds.length} 条）
                      </div>
                      {activeHolds.map((hold) => (
                        <div
                          key={hold.hold_ref}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/45 px-3 py-2"
                        >
                          <div>
                            <div className="font-medium text-mr-ink">{hold.reason}</div>
                            <div className="font-mono text-mr-ink-muted">{hold.hold_ref}</div>
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busy !== null}
                            onClick={() => void handleReleaseHold(hold.hold_ref)}
                          >
                            <Unlock className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>释放此 Hold</span>
                          </Button>
                        </div>
                      ))}
                      <div className="flex flex-wrap items-center gap-2">
                        <Input
                          value={holdReason}
                          disabled={busy !== null}
                          onChange={(e) => setHoldReason(e.target.value)}
                          placeholder="输入冻结保留原因…"
                          className="h-8 flex-1 min-w-[200px] text-[12px]"
                        />
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null || !holdReason.trim()}
                          onClick={() => void handlePlaceHold()}
                        >
                          <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>放置 Hold</span>
                        </Button>
                      </div>
                    </div>

                    {/* 2. ReleaseEligibility */}
                    <div className="space-y-2 pb-3 border-b border-mr-divider">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="font-semibold text-[13px] text-mr-ink">
                            2. 释放资格系统核查（引用代次 r{view.reference_revision}）
                          </div>
                          <div className="text-mr-ink-muted">
                            只做客观引用与冻结核查并形成回执，绝不会自动删除任何字节。
                          </div>
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null}
                          data-testid="p3-custody-assess-release-btn"
                          onClick={() => void handleAssessRelease()}
                        >
                          <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>执行资格核查</span>
                        </Button>
                      </div>
                      {releaseResult?.versionRef === selected.memory_ref &&
                      releaseResult.referenceRevision === view.reference_revision ? (
                        <div
                          data-release-eligible={String(releaseResult.eligible)}
                          className={cn(
                            "rounded-[10px] px-3 py-2 border font-medium",
                            releaseResult.eligible
                              ? "border-mr-committed-border bg-mr-committed-bg/45 text-mr-committed-fg"
                              : "border-mr-caution-border bg-mr-caution-bg/45 text-mr-caution-fg",
                          )}
                        >
                          {releaseResult.eligible
                            ? `核查结果：eligible（r${releaseResult.referenceRevision} · 不是删除授权）`
                            : `核查结果：fail closed（${releaseResult.reasons.join(" · ")}）`}
                        </div>
                      ) : null}
                    </div>

                    {/* 3. Cautious Retirement */}
                    {selectedLifecycle && selectedLifecycle.state !== "retired" ? (
                      <div className="space-y-2.5">
                        <div className="font-semibold text-[13px] text-mr-ink">
                          3. 审慎退役所选版本（须全部确认 5 项语义判断）
                        </div>
                        <p className="m-0 text-mr-ink-secondary">
                          失败、负结果或目标变化本身不构成退役理由。退役仅阻止新复用，历史内容仍保留。
                        </p>
                        <div className="space-y-1.5">
                          {RETIREMENT_CHECK_ITEMS.map((item) => (
                            <label
                              key={item.key}
                              className="flex items-start gap-2 cursor-pointer text-mr-ink-secondary hover:text-mr-ink"
                            >
                              <Checkbox
                                disabled={busy !== null}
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
                          disabled={busy !== null}
                          onChange={(e) => setRetireExplanation(e.target.value)}
                          placeholder="填写退役理由与核查范围…"
                          className="text-[12px]"
                        />
                        {retirementFailure ? (
                          <div
                            role="alert"
                            data-testid="p3-custody-retire-blocked"
                            className="rounded-[10px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg space-y-1"
                          >
                            <div className="font-semibold">
                              退役未接纳 · {retirementFailure.code}
                            </div>
                            {failureStrings("reasons").map((r) => (
                              <div key={r}>{r}</div>
                            ))}
                            {failureStrings("active_reference_refs").map((ref) => (
                              <div key={ref} className="font-mono">
                                仍在引用：{ref}
                              </div>
                            ))}
                            {failureStrings("active_hold_refs").map((ref) => (
                              <div key={ref} className="font-mono">
                                仍有保留冻结：{ref}
                              </div>
                            ))}
                          </div>
                        ) : null}
                        <Button
                          size="sm"
                          variant="caution"
                          data-testid="p3-custody-retire-btn"
                          disabled={
                            busy !== null ||
                            !allFiveRetirementChecked ||
                            !retireExplanation.trim()
                          }
                          onClick={() => void handleRetireVersion()}
                        >
                          提交版本退役
                        </Button>
                      </div>
                    ) : (
                      <p className="m-0 text-mr-ink-muted">
                        该版本已退役或尚未读取到可退役状态。
                      </p>
                    )}
                  </CollapsibleContent>
                </Collapsible>

                {/* Folded Technical Details & Audit Receipts (All raw hashes strictly folded) */}
                <details className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/60 px-3.5 py-2.5 text-[12px] text-mr-ink-secondary">
                  <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
                    技术详情 · 审计回执与存储记录
                  </summary>
                  <div className="mt-2.5 space-y-2.5">
                    <dl className="m-0 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1 font-mono text-[12px]">
                      <div>
                        <dt className="text-mr-ink-muted font-sans">version_ref</dt>
                        <dd className="m-0 break-all text-mr-ink">{selected.memory_ref}</dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted font-sans">asset_ref</dt>
                        <dd className="m-0 break-all text-mr-ink">{selected.asset_ref}</dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted font-sans">接纳回执</dt>
                        <dd className="m-0 break-all text-mr-ink">
                          {selected.receipt.receipt_ref}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-mr-ink-muted font-sans">保管记录</dt>
                        <dd className="m-0 break-all text-mr-ink">
                          {selectedCustodies
                            .map((c) => `${c.custody_mode} (${c.source_locator ?? "managed"})`)
                            .join("；") || "—"}
                        </dd>
                      </div>
                    </dl>

                    {historyCursor.versionRef === selected.memory_ref &&
                    (historyCursor.rolesMore ||
                      historyCursor.holdsMore ||
                      historyCursor.assessmentsMore) ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() => void loadReceiptHistory()}
                      >
                        {busy === "history" ? "正在读取回执历史…" : "加载更多回执历史"}
                      </Button>
                    ) : null}

                    <pre className="m-0 max-h-56 overflow-auto rounded-[8px] bg-white border border-mr-divider p-2.5 font-mono text-[12px] leading-[1.5] text-mr-ink">
                      {JSON.stringify(
                        {
                          receipt: selected.receipt,
                          custodies: selectedCustodies,
                          roles: selectedRoles,
                          holds: selectedHolds,
                          release_assessments: selectedAssessments,
                          last_command_receipt:
                            commandReceipt?.versionRef === selected.memory_ref
                              ? commandReceipt
                              : null,
                        },
                        null,
                        2,
                      )}
                    </pre>
                  </div>
                </details>
              </>
            ) : selectedRef !== null ? (
              <div
                role="status"
                data-testid="p3-custody-focused-loading"
                className="flex h-full min-h-[240px] flex-col items-center justify-center gap-3 p-6 text-center"
              >
                {detailLoading || busy === "hydrate" ? (
                  <>
                    <Loader2
                      className="h-5 w-5 animate-spin mr-spin text-mr-accent-fg-soft"
                      aria-hidden="true"
                    />
                    <div className="space-y-1">
                      <div className="text-[14px] font-semibold text-mr-ink">
                        正在加载目标资产版本…
                      </div>
                      <div className="font-mono text-[12px] text-mr-ink-muted">
                        {selectedRef}
                      </div>
                    </div>
                  </>
                ) : (
                  <>
                    <AlertTriangle
                      className="h-5 w-5 text-mr-caution-fg"
                      aria-hidden="true"
                    />
                    <div className="space-y-1 max-w-[380px]">
                      <div className="text-[14px] font-semibold text-mr-ink">
                        尚未读取到目标资产版本
                      </div>
                      <div className="font-mono text-[12px] text-mr-ink-muted break-all">
                        {selectedRef}
                      </div>
                      {error ? (
                        <div className="font-mono text-[12px] text-mr-blocker-fg break-all">
                          {error}
                        </div>
                      ) : null}
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy !== null}
                      data-testid="p3-custody-focused-retry-btn"
                      onClick={() => {
                        setError(null);
                        setBusy("hydrate");
                        void refresh(selectedRef)
                          .catch((caught) => setError(assetErrorCode(caught)))
                          .finally(() =>
                            setBusy((prev) => (prev === "hydrate" ? null : prev)),
                          );
                      }}
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>重新加载该版本</span>
                    </Button>
                  </>
                )}
              </div>
            ) : (
              <div className="flex h-full items-center justify-center text-[13px] text-mr-ink-muted">
                选择左侧资产版本查看详情，或点击右上角登记新资产。
              </div>
            )}
          </div>
        </div>

        {/* Status Footer */}
        <footer className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-mr-divider bg-mr-surface-subtle/80 px-4 py-2.5 text-[12px]">
          <div aria-live="polite" className="min-w-0">
            <span className={cn("font-semibold mr-2", error ? "text-mr-blocker-fg" : "text-mr-ink")}>
              {error ? "操作未完成" : "保管状态"}
            </span>
            <span className={error ? "text-mr-blocker-fg font-mono" : "text-mr-ink-secondary"}>
              {error ?? notice}
            </span>
          </div>
          <Button variant="primary" size="sm" onClick={handleClose}>
            完成
          </Button>
        </footer>
      </section>

      <ServerMaterialPickerModal
        open={serverPickerOpen}
        onOpenChange={setServerPickerOpen}
        onConfirmSelection={(selection) => {
          setServerSelection(selection);
          setSourceKind(selection.kind === "directory" ? "directory" : "local_path");
          setCustodyMode("linked_local");
          setSourceLocator(selection.absolute_path);
          setDisplayName(selection.absolute_path.split("/").at(-1) || selection.absolute_path);
          setMediaType(
            selection.kind === "directory"
              ? "application/x-directory"
              : "application/octet-stream",
          );
          onToast(`已选择服务器路径元数据：${selection.absolute_path}`, "committed");
        }}
      />
    </div>
  );
}
