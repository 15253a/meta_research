import * as React from "react";
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  BookOpen,
  Cpu,
  Database,
  Eye,
  EyeOff,
  FileSearch,
  FileText,
  Folder,
  FolderPlus,
  HardDrive,
  Info,
  Loader2,
  Microscope,
  RefreshCw,
  Search,
  Send,
  Trash2,
  Upload,
  UserCheck,
  X,
} from "lucide-react";
import {
  fetchResearchLibrary,
  readResearchRef,
  type GuidanceStrength,
  type ResearchContentReader as ResearchContentReaderRef,
  type ResearchLibraryEntry,
  type ResearchLibraryItem,
  type ResearchLibraryPage,
} from "@/api";
import { submitDirectGuidance } from "@/guidanceApi";
import {
  encodeUploadedFiles,
  questMaterialReceiver,
  setWorkMaterialVisibility,
  type ServerMaterialSelection,
  type WorkMaterialReference,
  type WorkMaterialSubmission,
  type WorkMaterialUpload,
} from "@/workMaterialApi";
import type { LibraryEntryKey, ResearchLibraryWorkspaceProps } from "@/app/types";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import { Badge, Button, Checkbox, Input, Textarea } from "@/design-system/ui";
import { GUIDANCE_STRENGTH_META } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { AssetCustodyDrawer } from "./AssetCustodyDrawer";
import {
  ResearchContentReader,
  type ReaderSelection,
} from "./ResearchContentReader";
import {
  describeCustody,
  describeSummarySource,
  humanDomainLabel,
  itemDisplayName,
  LIBRARY_ENTRIES,
  LIBRARY_ENTRY_META,
  numericCount,
  readerBaseSignature,
  readText,
  stripReaderEntryPath,
} from "./libraryAdapters";

type ScopeBreadcrumb = {
  name: string;
  filters: Record<string, string>;
};

const ENTRY_ICONS: Record<
  ResearchLibraryEntry,
  React.ComponentType<{ className?: string }>
> = {
  questions: FileSearch,
  baselines: Microscope,
  datasets: Database,
  literature: BookOpen,
  human: UserCheck,
  environments: Cpu,
};

const SEARCH_DEBOUNCE_MS = 350;

export function ResearchLibraryView({
  data,
  initialEntry = null,
  initialSearch = null,
  onClose,
  onToast,
}: ResearchLibraryWorkspaceProps) {
  const questRef = data.activeQuestRef;
  const questionRef =
    data.status?.foreground?.question_ref ??
    data.snapshot?.research_space?.current_question?.question_ref ??
    null;
  const refreshRevision = data.refreshRevision;

  const startEntry: ResearchLibraryEntry = initialEntry ?? "questions";
  const [entry, setEntry] = React.useState<ResearchLibraryEntry>(startEntry);
  const [queries, setQueries] = React.useState<Record<string, string>>(() =>
    initialSearch ? { [startEntry]: initialSearch.trim() } : {},
  );
  const [queryDraft, setQueryDraft] = React.useState<string>(initialSearch ?? "");
  const [offsets, setOffsets] = React.useState<Record<string, number[]>>({});
  const [scopes, setScopes] = React.useState<Record<string, ScopeBreadcrumb[]>>({});
  const [page, setPage] = React.useState<ResearchLibraryPage | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [softRefreshing, setSoftRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [revision, setRevision] = React.useState(0);

  // Human independent pagination states
  const [requestBusy, setRequestBusy] = React.useState(false);
  const [requestError, setRequestError] = React.useState<string | null>(null);
  const requestPageAbortRef = React.useRef<AbortController | null>(null);
  const [guidanceBusy, setGuidanceBusy] = React.useState(false);
  const [guidanceError, setGuidanceError] = React.useState<string | null>(null);
  const guidancePageAbortRef = React.useRef<AbortController | null>(null);
  const softRefreshAbortRef = React.useRef<AbortController | null>(null);

  // Right-pane / overlay content reader state
  const [selected, setSelected] = React.useState<ReaderSelection | null>(null);
  const [readerRoot, setReaderRoot] = React.useState<ReaderSelection | null>(null);
  const [readerLayoutMode, setReaderLayoutMode] = React.useState<"overlay" | "split">(
    "split",
  );
  const stageRef = React.useRef<HTMLDivElement | null>(null);
  const [stageWidth, setStageWidth] = React.useState<number>(1120);

  // Corner Asset Custody Drawer state
  const [custodyOpen, setCustodyOpen] = React.useState(false);
  const [custodyFocusVersionRef, setCustodyFocusVersionRef] = React.useState<
    string | null
  >(null);
  const custodyTriggerRef = React.useRef<HTMLButtonElement | null>(null);

  // Human direct guidance & work-material composer state
  const [guidanceOpen, setGuidanceOpen] = React.useState(false);
  const [guidanceText, setGuidanceText] = React.useState("");
  const [guidanceStrength, setGuidanceStrength] = React.useState<GuidanceStrength>(3);
  const [questionScope, setQuestionScope] = React.useState(false);
  const [hideNewFromAgents, setHideNewFromAgents] = React.useState(false);
  const [serverSelections, setServerSelections] = React.useState<
    ServerMaterialSelection[]
  >([]);
  const [uploadedFiles, setUploadedFiles] = React.useState<WorkMaterialUpload[]>([]);
  const [materialDesc, setMaterialDesc] = React.useState("");
  const [serverPickerOpen, setServerPickerOpen] = React.useState(false);
  const [encodingUpload, setEncodingUpload] = React.useState(false);
  const encodingUploadRef = React.useRef(false);
  const [inputBusy, setInputBusy] = React.useState(false);
  const inputBusyRef = React.useRef(false);
  const [inputSaved, setInputSaved] = React.useState(false);
  const [inputError, setInputError] = React.useState<string | null>(null);

  // Work material visibility synchronous anti-double-submit lock (PR #364 anti-regression)
  const visibilityBusyRef = React.useRef<Set<string>>(new Set());
  const [visibilityBusyKey, setVisibilityBusyKey] = React.useState<string | null>(null);
  const [visibilityError, setVisibilityError] = React.useState<string | null>(null);

  // PR #364 anti-regression refs
  const queryRevisionsRef = React.useRef(new Map<string, string>());
  const lastHardScopeRef = React.useRef<string | null>(null);
  const lastLocalRevisionRef = React.useRef(revision);
  const listVersionRef = React.useRef(0);
  const humanExpandedRef = React.useRef(false);
  const searchInputRef = React.useRef<HTMLInputElement | null>(null);
  const debounceTimerRef = React.useRef<number | null>(null);

  // Sync external route props when navigating into Research Library with initialEntry / initialSearch
  const prevInitialEntryRef = React.useRef<LibraryEntryKey | null | undefined>(
    initialEntry,
  );
  const prevInitialSearchRef = React.useRef<string | null | undefined>(initialSearch);
  React.useEffect(() => {
    const entryChanged =
      initialEntry && initialEntry !== prevInitialEntryRef.current;
    const searchChanged =
      initialSearch !== undefined &&
      initialSearch !== null &&
      initialSearch !== prevInitialSearchRef.current;
    prevInitialEntryRef.current = initialEntry;
    prevInitialSearchRef.current = initialSearch;
    if (entryChanged && initialEntry) {
      setEntry(initialEntry);
      const nextDraft = searchChanged ? initialSearch : (queries[initialEntry] ?? "");
      setQueryDraft(nextDraft);
      if (searchChanged) {
        setQueries((prev) => ({ ...prev, [initialEntry]: initialSearch.trim() }));
        setOffsets((prev) => ({ ...prev, [initialEntry]: [0] }));
        setScopes((prev) => ({ ...prev, [initialEntry]: [] }));
      }
    } else if (searchChanged) {
      setQueryDraft(initialSearch);
      setQueries((prev) => ({ ...prev, [entry]: initialSearch.trim() }));
      setOffsets((prev) => ({ ...prev, [entry]: [0] }));
      setScopes((prev) => ({ ...prev, [entry]: [] }));
    }
  }, [initialEntry, initialSearch, entry, queries]);

  // Measure workspace stage width for responsive split vs overlay reader layout
  React.useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (typeof width === "number" && width > 0) {
        setStageWidth(width);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const canToggleSplit = stageWidth >= 1024;
  const effectiveReaderMode: "overlay" | "split" = canToggleSplit
    ? readerLayoutMode
    : "overlay";

  const history = offsets[entry] ?? [0];
  const offset = history[history.length - 1] ?? 0;
  const pageNext = page?.next_offset ?? null;
  const query = queries[entry] ?? "";
  const scope = scopes[entry] ?? [];
  const filters = scope[scope.length - 1]?.filters;

  // Debounced server-side lexical search (never steals focus from searchInputRef)
  React.useEffect(() => {
    const trimmed = queryDraft.trim();
    if (trimmed === query) return;
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = window.setTimeout(() => {
      debounceTimerRef.current = null;
      setQueries((prev) => ({ ...prev, [entry]: trimmed }));
      setOffsets((prev) => ({ ...prev, [entry]: [0] }));
      setScopes((prev) => ({ ...prev, [entry]: [] }));
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      if (debounceTimerRef.current !== null) {
        window.clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
    };
  }, [queryDraft, query, entry]);

  // Main server-side list fetch effect with PR #364 anti-regression guards
  React.useEffect(() => {
    const hardScopeKey = JSON.stringify([entry, questRef, query, offset, filters]);
    const isHardChange = lastHardScopeRef.current !== hardScopeKey;
    const isLocalRevisionChange = lastLocalRevisionRef.current !== revision;
    lastHardScopeRef.current = hardScopeKey;
    lastLocalRevisionRef.current = revision;

    // Preserve already-expanded (or in-flight load-more) human pagination against background snapshot refresh ticks.
    if (
      !isHardChange &&
      !isLocalRevisionChange &&
      entry === "human" &&
      (humanExpandedRef.current ||
        guidancePageAbortRef.current !== null ||
        requestPageAbortRef.current !== null)
    ) {
      return;
    }

    listVersionRef.current += 1;
    requestPageAbortRef.current?.abort();
    requestPageAbortRef.current = null;
    guidancePageAbortRef.current?.abort();
    guidancePageAbortRef.current = null;
    setRequestBusy(false);
    setGuidanceBusy(false);

    if (isHardChange || isLocalRevisionChange) {
      humanExpandedRef.current = false;
    }
    if (isHardChange) {
      setPage(null);
      setSelected(null);
      setReaderRoot(null);
      setRequestError(null);
      setGuidanceError(null);
    }

    if (!questRef) {
      softRefreshAbortRef.current?.abort();
      softRefreshAbortRef.current = null;
      setBusy(false);
      setSoftRefreshing(false);
      return;
    }

    const controller = new AbortController();
    const expectedVersion = listVersionRef.current;
    const isBackgroundSoftRefresh = !isHardChange && !isLocalRevisionChange;
    if (isBackgroundSoftRefresh) {
      softRefreshAbortRef.current = controller;
    } else {
      softRefreshAbortRef.current = null;
    }
    if (isHardChange) {
      setBusy(true);
      setSoftRefreshing(false);
    } else {
      setSoftRefreshing(true);
    }
    setError(null);

    const queryKey = JSON.stringify([entry, questRef, query, filters]);
    const queryRevision = offset ? queryRevisionsRef.current.get(queryKey) : undefined;
    const requestScope: Record<string, string> = {
      ...(filters ?? {}),
      ...(queryRevision ? { query_revision: queryRevision } : {}),
    };

    fetchResearchLibrary(
      entry,
      questRef,
      query,
      offset,
      controller.signal,
      requestScope,
    )
      .then((value) => {
        if (!Array.isArray(value.items)) {
          throw new Error("research_library_response_invalid");
        }
        if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
          if (value.query_revision) {
            queryRevisionsRef.current.set(queryKey, value.query_revision);
          }
          setPage(value);
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
          setError(String(caught instanceof Error ? caught.message : caught));
        }
      })
      .finally(() => {
        if (softRefreshAbortRef.current === controller) {
          softRefreshAbortRef.current = null;
        }
        if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
          setBusy(false);
          setSoftRefreshing(false);
        }
      });

    return () => {
      if (softRefreshAbortRef.current === controller) {
        softRefreshAbortRef.current = null;
      }
      controller.abort();
    };
  }, [entry, questRef, query, offset, revision, refreshRevision, filters]);

  // Abort auxiliary fetches on unmount
  React.useEffect(
    () => () => {
      softRefreshAbortRef.current?.abort();
      softRefreshAbortRef.current = null;
      requestPageAbortRef.current?.abort();
      requestPageAbortRef.current = null;
      guidancePageAbortRef.current?.abort();
      guidancePageAbortRef.current = null;
      if (debounceTimerRef.current !== null) {
        window.clearTimeout(debounceTimerRef.current);
      }
    },
    [],
  );

  // Escape key cleanly closes reader / steps back drilldown / invokes onClose
  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      // Let nested modal or custody drawer handle Escape first
      if (custodyOpen || serverPickerOpen) return;
      if (selected) {
        event.preventDefault();
        setSelected(null);
        setReaderRoot(null);
        return;
      }
      if (scope.length > 0) {
        event.preventDefault();
        setScopes((prev) => ({ ...prev, [entry]: scope.slice(0, -1) }));
        setOffsets((prev) => ({ ...prev, [entry]: [0] }));
        return;
      }
      const targetTag =
        event.target instanceof HTMLElement ? event.target.tagName.toLowerCase() : "";
      if (targetTag === "textarea" || targetTag === "select") return;
      if (onClose) {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [custodyOpen, serverPickerOpen, selected, scope, entry, onClose]);

  const switchEntry = (nextEntry: ResearchLibraryEntry) => {
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    setEntry(nextEntry);
    setQueryDraft(queries[nextEntry] ?? "");
  };

  const handleSubmitSearch = (event: React.FormEvent) => {
    event.preventDefault();
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const trimmed = queryDraft.trim();
    setQueries((prev) => ({ ...prev, [entry]: trimmed }));
    setOffsets((prev) => ({ ...prev, [entry]: [0] }));
    setScopes((prev) => ({ ...prev, [entry]: [] }));
    setRevision((v) => v + 1);
  };

  const clearSearch = () => {
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    setQueryDraft("");
    setQueries((prev) => ({ ...prev, [entry]: "" }));
    setOffsets((prev) => ({ ...prev, [entry]: [0] }));
    setScopes((prev) => ({ ...prev, [entry]: [] }));
    searchInputRef.current?.focus({ preventScroll: true });
  };

  const expand = (name: string, nextFilters: Record<string, string>) => {
    setScopes((prev) => ({
      ...prev,
      [entry]: [...scope, { name, filters: nextFilters }],
    }));
    setOffsets((prev) => ({ ...prev, [entry]: [0] }));
  };

  const openReader = (reader: ResearchContentReaderRef, name: string) => {
    setSelected({ name, reader });
    setReaderRoot((prior) => {
      if (prior && readerBaseSignature(prior.reader) === readerBaseSignature(reader)) {
        return prior;
      }
      return { name, reader: stripReaderEntryPath(reader) };
    });
  };

  const openCustodyAt = (versionRef: string | null) => {
    setCustodyFocusVersionRef(versionRef);
    setCustodyOpen(true);
  };

  const moreGuidance = async () => {
    if (!questRef || page?.guidance_next_offset == null || !page.guidance_query_revision) {
      return;
    }
    if (softRefreshAbortRef.current) {
      softRefreshAbortRef.current.abort();
      softRefreshAbortRef.current = null;
      setSoftRefreshing(false);
    }
    guidancePageAbortRef.current?.abort();
    const controller = new AbortController();
    guidancePageAbortRef.current = controller;
    const expectedVersion = listVersionRef.current;
    setGuidanceBusy(true);
    setGuidanceError(null);
    try {
      const next = await fetchResearchLibrary(
        "human",
        questRef,
        query,
        0,
        controller.signal,
        {
          guidance_offset: String(page.guidance_next_offset),
          guidance_query_revision: page.guidance_query_revision,
        },
      );
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        humanExpandedRef.current = true;
        setPage((prior) =>
          prior
            ? {
                ...prior,
                items: [...prior.items, ...next.items],
                guidance_next_offset: next.guidance_next_offset,
                guidance_query_revision: next.guidance_query_revision,
              }
            : prior,
        );
      }
    } catch (caught) {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setGuidanceError(String(caught instanceof Error ? caught.message : caught));
      }
    } finally {
      if (guidancePageAbortRef.current === controller) {
        guidancePageAbortRef.current = null;
        setGuidanceBusy(false);
      }
    }
  };

  const moreRequests = async () => {
    if (!questRef || !page?.request_next_cursor) return;
    if (softRefreshAbortRef.current) {
      softRefreshAbortRef.current.abort();
      softRefreshAbortRef.current = null;
      setSoftRefreshing(false);
    }
    requestPageAbortRef.current?.abort();
    const controller = new AbortController();
    requestPageAbortRef.current = controller;
    const expectedVersion = listVersionRef.current;
    setRequestBusy(true);
    setRequestError(null);
    try {
      const next = await fetchResearchLibrary(
        "human",
        questRef,
        query,
        0,
        controller.signal,
        { request_cursor: page.request_next_cursor },
      );
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        humanExpandedRef.current = true;
        setPage((prior) =>
          prior
            ? {
                ...prior,
                items: [...prior.items, ...next.items],
                request_next_cursor: next.request_next_cursor,
              }
            : prior,
        );
      }
    } catch (caught) {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setRequestError(String(caught instanceof Error ? caught.message : caught));
      }
    } finally {
      if (requestPageAbortRef.current === controller) {
        requestPageAbortRef.current = null;
        setRequestBusy(false);
      }
    }
  };

  const hasAttachedMaterials =
    serverSelections.length > 0 || uploadedFiles.length > 0;

  const handleAttachLocalFiles = async (
    event: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const input = event.target;
    const files = input.files ? Array.from(input.files) : [];
    input.value = "";
    if (files.length === 0 || encodingUploadRef.current || inputBusyRef.current) {
      return;
    }
    encodingUploadRef.current = true;
    setEncodingUpload(true);
    setInputError(null);
    setInputSaved(false);
    try {
      const encoded = await encodeUploadedFiles(files);
      setUploadedFiles((prev) => [...prev, ...encoded]);
      setInputSaved(false);
    } catch (caught) {
      setInputError(String(caught instanceof Error ? caught.message : caught));
    } finally {
      encodingUploadRef.current = false;
      setEncodingUpload(false);
    }
  };

  const handleSaveGuidance = async (event: React.FormEvent) => {
    event.preventDefault();
    if (
      !questRef ||
      inputBusyRef.current ||
      encodingUploadRef.current ||
      (!guidanceText.trim() && !hasAttachedMaterials)
    ) {
      return;
    }
    inputBusyRef.current = true;
    setInputBusy(true);
    setInputError(null);
    setInputSaved(false);
    try {
      const trimmedGuidance = guidanceText.trim();
      const hiddenMaterialOnly = hasAttachedMaterials && hideNewFromAgents;
      const workMaterials: WorkMaterialSubmission | null = hasAttachedMaterials
        ? {
            receiver: questMaterialReceiver(questRef),
            selections: serverSelections,
            description:
              materialDesc.trim() || trimmedGuidance || "补充研究材料",
            ...(uploadedFiles.length > 0 ? { uploads: uploadedFiles } : {}),
            ...(hideNewFromAgents ? { visible_to_agents: false } : {}),
          }
        : null;
      await submitDirectGuidance({
        scope_ref: `quest:${questRef}`,
        text: trimmedGuidance
          ? trimmedGuidance
          : hiddenMaterialOnly
            ? "人类留存材料（暂对研究隐藏）"
            : materialDesc.trim() || "补充研究材料",
        strength: guidanceStrength,
        semantic_scope:
          questionScope && questionRef
            ? { kind: "question", quest_ref: questRef, question_ref: questionRef }
            : { kind: "quest", quest_ref: questRef },
        work_materials: workMaterials,
      });
      setGuidanceText("");
      setMaterialDesc("");
      setServerSelections([]);
      setUploadedFiles([]);
      setHideNewFromAgents(false);
      setInputSaved(true);
      setRevision((v) => v + 1);
      onToast(
        hiddenMaterialOnly && !trimmedGuidance
          ? "已保存仅人类留存材料（暂对研究隐藏）。"
          : "已发送指导与研究材料，后续研究将可检索与采纳。",
        "committed",
      );
    } catch (caught) {
      setInputError(String(caught instanceof Error ? caught.message : caught));
    } finally {
      inputBusyRef.current = false;
      setInputBusy(false);
    }
  };

  const toggleMaterialVisibility = async (
    referenceRef: string,
    nextVisible: boolean,
  ) => {
    if (visibilityBusyRef.current.has(referenceRef)) return;
    visibilityBusyRef.current.add(referenceRef);
    setVisibilityBusyKey(referenceRef);
    setVisibilityError(null);
    try {
      await setWorkMaterialVisibility(referenceRef, nextVisible);
      setRevision((v) => v + 1);
      onToast(
        nextVisible ? "已恢复该材料对研究可见。" : "已设为仅人类留存（对研究隐藏）。",
        "committed",
      );
    } catch (caught) {
      setVisibilityError(String(caught instanceof Error ? caught.message : caught));
    } finally {
      visibilityBusyRef.current.delete(referenceRef);
      setVisibilityBusyKey((curr) => (curr === referenceRef ? null : curr));
    }
  };

  const totalStoredAssets = data.snapshot?.research_assets?.total_count ?? 0;
  const intakeWorkerReady =
    data.snapshot?.readiness?.checks?.find(
      (check) => check.name === "research_asset_intake_worker",
    )?.status === "ready";
  const verificationWorkerReady =
    data.snapshot?.readiness?.checks?.find(
      (check) => check.name === "research_asset_verification_worker",
    )?.status === "ready";

  const currentEntryMeta = LIBRARY_ENTRY_META[entry];

  return (
    <div
      ref={stageRef}
      data-testid="research-library-workspace"
      className="mx-auto flex h-full min-h-[calc(100vh-54px)] w-full max-w-[1480px] flex-col gap-3 p-3 sm:p-4"
    >
      {/* Top Workspace Header: Title, 6 Canonical Tabs, Lexical Search & Corner Custody Trigger */}
      <header className="shrink-0 rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card space-y-3">
        {/* Row 1: Title + Status + Corner Asset Custody Trigger */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <BookOpen className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
            <h2 className="m-0 text-[16px] font-semibold text-mr-ink">研究资料</h2>
            {questRef ? (
              <Badge tone="neutral" className="font-mono">
                {questRef}
              </Badge>
            ) : (
              <Badge tone="neutral">未选定研究项目</Badge>
            )}
            {softRefreshing ? (
              <span
                role="status"
                data-testid="library-sync-pill"
                className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-mr-accent-soft px-2.5 py-0.5 text-[12px] font-medium text-mr-accent-fg-soft"
              >
                <RefreshCw className="h-3 w-3 animate-spin mr-spin" aria-hidden="true" />
                <span>正在同步最新资料…</span>
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              ref={custodyTriggerRef}
              variant="outline"
              size="sm"
              data-testid="p3-open-custody-btn"
              onClick={() => openCustodyAt(null)}
            >
              <Archive className="h-3.5 w-3.5" aria-hidden="true" />
              <span>底层资产保管（高级）</span>
              <span className="rounded-full bg-mr-surface-muted px-1.5 py-0 font-mono text-[12px] text-mr-ink-secondary mr-tabular">
                {totalStoredAssets}
              </span>
            </Button>
          </div>
        </div>

        {/* Row 2: 6 Canonical Human+Agent Co-Source Tabs */}
        {questRef ? (
          <>
            <div
              role="tablist"
              aria-label="六大研究资料入口"
              className="flex flex-wrap items-center gap-1.5"
            >
              {LIBRARY_ENTRIES.map((key) => {
                const Icon = ENTRY_ICONS[key];
                const active = entry === key;
                return (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    id={`library-tab-${key}`}
                    aria-controls="library-tabpanel"
                    aria-selected={active}
                    data-testid={`p3-tab-${key}`}
                    onClick={() => switchEntry(key)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-[10px] px-3 py-1.5 text-[13px] font-medium cursor-pointer transition-colors whitespace-nowrap",
                      active
                        ? "bg-mr-navy text-white font-semibold shadow-xs"
                        : "border border-mr-border bg-mr-surface-subtle/75 text-mr-ink-secondary hover:bg-white hover:text-mr-ink",
                    )}
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>{LIBRARY_ENTRY_META[key].label}</span>
                  </button>
                );
              })}
            </div>

            {/* Row 3: Server-Side Lexical Search Bar & Entry Purpose */}
            <div className="space-y-1.5">
              <form
                onSubmit={handleSubmitSearch}
                className="flex flex-wrap items-center gap-2"
              >
                <div className="relative flex-1 min-w-[220px]">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                    aria-hidden="true"
                  />
                  <Input
                    ref={searchInputRef}
                    value={queryDraft}
                    onChange={(e) => setQueryDraft(e.target.value)}
                    aria-label="查找研究材料"
                    data-testid="p3-search-input"
                    placeholder={currentEntryMeta.searchPlaceholder}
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
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  disabled={busy}
                  data-testid="p3-search-submit"
                >
                  {busy ? "查找中…" : "查找"}
                </Button>
              </form>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                <span>{currentEntryMeta.description}</span>
                <span className="shrink-0">
                  服务端词法检索（非语义联想）· 已保存原文保持原貌
                </span>
              </div>
            </div>
          </>
        ) : null}
      </header>

      {/* No Active Quest Empty State (Corner Custody Drawer remains available!) */}
      {!questRef ? (
        <div
          data-testid="p3-library-no-quest"
          className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-white/85 p-8 text-center"
        >
          <div className="max-w-[460px] space-y-3">
            <BookOpen className="mx-auto h-8 w-8 text-mr-ink-muted" aria-hidden="true" />
            <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
              先创建或选择研究项目，再浏览项目内的研究资料
            </h3>
            <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
              六大研究资料入口严格按当前研究项目隔离，避免不同课题的文献、方法与数据混杂。你仍可点击右上角「底层资产保管（高级）」预先登记或管理全局资产。
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
              {onClose ? (
                <Button variant="primary" size="sm" onClick={onClose}>
                  返回研究总览
                </Button>
              ) : null}
              <Button variant="outline" size="sm" onClick={() => openCustodyAt(null)}>
                <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                <span>打开底层资产保管</span>
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <>
          {/* Nested Drilldown Breadcrumb */}
          {scope.length > 0 ? (
            <nav
              aria-label="材料层级"
              data-testid="p3-drilldown-breadcrumb"
              className="shrink-0 flex flex-wrap items-center gap-2 rounded-[12px] border border-mr-accent-border/75 bg-mr-accent-soft/35 px-3 py-1.5 text-[12px]"
            >
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setScopes((prev) => ({ ...prev, [entry]: scope.slice(0, -1) }));
                  setOffsets((prev) => ({ ...prev, [entry]: [0] }));
                }}
                className="h-7 px-2.5 text-[12px]"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回上一级</span>
              </Button>
              <span className="font-medium text-mr-ink truncate">
                {currentEntryMeta.label} / {scope.map((s) => s.name).join(" / ")}
              </span>
            </nav>
          ) : null}

          {/* Main Tabpanel: Left Results Column + Right Split/Overlay Content Reader */}
          <div
            id="library-tabpanel"
            role="tabpanel"
            aria-labelledby={`library-tab-${entry}`}
            className="relative flex flex-1 min-h-0 gap-3"
          >
            {/* Left Results Column */}
            <div
              aria-busy={busy || softRefreshing}
              className={cn(
                "flex min-h-0 flex-col gap-2.5",
                selected && effectiveReaderMode === "split"
                  ? "w-[48%] shrink-0"
                  : "flex-1 min-w-0",
              )}
            >
              {/* Human Tab: Direct Guidance + Material Composer & Registered Work Materials */}
              {entry === "human" && scope.length === 0 ? (
                <div className="space-y-2.5">
                  <section className="rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="space-y-0.5">
                        <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                          发送指导与研究材料
                        </h3>
                        <p className="m-0 text-[12px] text-mr-ink-secondary">
                          直接下发正式指导或挂载服务器目录/本地文件，支持设定力度（1–5）与作用范围。
                        </p>
                      </div>
                      <Button
                        size="sm"
                        variant={guidanceOpen ? "secondary" : "primary"}
                        onClick={() => setGuidanceOpen((prev) => !prev)}
                      >
                        {guidanceOpen ? "收起发送表单" : "下发指导 / 补充材料"}
                      </Button>
                    </div>

                    {guidanceOpen ? (
                      <form
                        onSubmit={(e) => void handleSaveGuidance(e)}
                        className="space-y-3 border-t border-mr-divider pt-3 text-[12px]"
                      >
                        <label className="block space-y-1">
                          <span className="font-semibold text-mr-ink-secondary">研究指导</span>
                          <Textarea
                            rows={3}
                            aria-label="研究指导"
                            value={guidanceText}
                            disabled={inputBusy}
                            onChange={(e) => {
                              setGuidanceText(e.target.value);
                              setInputSaved(false);
                            }}
                            placeholder="说明希望后续研究优先关注的方法、约束或补充材料用途…"
                          />
                        </label>

                        <div className="flex flex-wrap items-center gap-3">
                          <label className="inline-flex items-center gap-2">
                            <span className="font-semibold text-mr-ink-secondary">指导力度</span>
                            <select
                              aria-label="指导力度"
                              value={guidanceStrength}
                              disabled={inputBusy}
                              onChange={(e) =>
                                setGuidanceStrength(
                                  Number(e.target.value) as GuidanceStrength,
                                )
                              }
                              className="h-8 rounded-[8px] border border-mr-border bg-white px-2.5 text-[12px] text-mr-ink"
                            >
                              {([1, 2, 3, 4, 5] as const).map((lvl) => (
                                <option key={lvl} value={lvl}>
                                  {lvl} · {GUIDANCE_STRENGTH_META[lvl].label}
                                </option>
                              ))}
                            </select>
                          </label>

                          {questionRef ? (
                            <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                              <Checkbox
                                checked={questionScope}
                                disabled={inputBusy}
                                onCheckedChange={(v) => setQuestionScope(Boolean(v))}
                              />
                              <span>仅适用于当前问题</span>
                            </label>
                          ) : null}
                        </div>

                        {/* Attach server path or upload file */}
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={inputBusy}
                            onClick={() => setServerPickerOpen(true)}
                          >
                            <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>添加服务器文件/目录</span>
                          </Button>
                          <label
                            className={cn(
                              "inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-mr-border bg-white px-3 text-[12px] font-medium text-mr-ink transition-colors",
                              inputBusy || encodingUpload
                                ? "opacity-60 cursor-not-allowed pointer-events-none"
                                : "hover:bg-mr-accent-soft/55 hover:border-mr-accent-border cursor-pointer",
                            )}
                          >
                            {encodingUpload ? (
                              <Loader2
                                className="h-3.5 w-3.5 animate-spin mr-spin"
                                aria-hidden="true"
                              />
                            ) : (
                              <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            <span>{encodingUpload ? "正在编码附件…" : "上传本地文件"}</span>
                            <input
                              type="file"
                              multiple
                              className="sr-only"
                              disabled={inputBusy || encodingUpload}
                              onChange={(e) => void handleAttachLocalFiles(e)}
                            />
                          </label>
                        </div>

                        {hasAttachedMaterials ? (
                          <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-2.5 space-y-2">
                            <div className="space-y-1">
                              {serverSelections.map((sel) => (
                                <div
                                  key={sel.absolute_path}
                                  className="flex items-center justify-between gap-2 rounded-[8px] bg-white px-2.5 py-1.5 border border-mr-divider"
                                >
                                  <span className="inline-flex items-center gap-1.5 min-w-0 font-mono text-mr-ink">
                                    {sel.kind === "directory" ? (
                                      <Folder className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0" />
                                    ) : (
                                      <FileText className="h-3.5 w-3.5 text-mr-ink-secondary shrink-0" />
                                    )}
                                    <span className="truncate">{sel.absolute_path}</span>
                                  </span>
                                  <button
                                    type="button"
                                    aria-label={`移除 ${sel.absolute_path}`}
                                    onClick={() =>
                                      setServerSelections((prev) =>
                                        prev.filter(
                                          (item) => item.absolute_path !== sel.absolute_path,
                                        ),
                                      )
                                    }
                                    className="text-mr-ink-muted hover:text-mr-blocker-fg cursor-pointer"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  </button>
                                </div>
                              ))}
                              {uploadedFiles.map((file, idx) => (
                                <div
                                  key={`${file.relative_path}-${idx}`}
                                  className="flex items-center justify-between gap-2 rounded-[8px] bg-white px-2.5 py-1.5 border border-mr-divider"
                                >
                                  <span className="inline-flex items-center gap-1.5 min-w-0 font-mono text-mr-ink">
                                    <Upload className="h-3.5 w-3.5 text-mr-stage-plan shrink-0" />
                                    <span className="truncate">{file.relative_path}</span>
                                  </span>
                                  <button
                                    type="button"
                                    aria-label={`移除 ${file.relative_path}`}
                                    onClick={() =>
                                      setUploadedFiles((prev) =>
                                        prev.filter((_, i) => i !== idx),
                                      )
                                    }
                                    className="text-mr-ink-muted hover:text-mr-blocker-fg cursor-pointer"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  </button>
                                </div>
                              ))}
                            </div>
                            <Input
                              value={materialDesc}
                              disabled={inputBusy}
                              onChange={(e) => setMaterialDesc(e.target.value)}
                              placeholder="补充材料说明（可选）"
                              className="h-8 text-[12px] bg-white"
                            />
                            <label className="inline-flex items-center gap-1.5 cursor-pointer text-mr-ink-secondary">
                              <Checkbox
                                checked={hideNewFromAgents}
                                disabled={inputBusy}
                                onCheckedChange={(v) => setHideNewFromAgents(Boolean(v))}
                              />
                              <span>暂对研究隐藏新附材料（仅人类留存）</span>
                            </label>
                          </div>
                        ) : null}

                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            {encodingUpload ? (
                              <span
                                role="status"
                                data-testid="library-upload-encoding-status"
                                className="inline-flex items-center gap-1.5 text-mr-accent-fg-soft font-medium"
                              >
                                <Loader2
                                  className="h-3.5 w-3.5 animate-spin mr-spin"
                                  aria-hidden="true"
                                />
                                <span>正在编码附件…</span>
                              </span>
                            ) : null}
                            {!encodingUpload && inputSaved ? (
                              <span role="status" className="text-mr-committed-fg font-medium">
                                已保存，后续研究可以发现这条指导与材料。
                              </span>
                            ) : null}
                            {inputError ? (
                              <span role="alert" className="text-mr-blocker-fg font-medium">
                                未能保存（{inputError}），请重试。
                              </span>
                            ) : null}
                          </div>
                          <Button
                            type="submit"
                            variant="primary"
                            size="sm"
                            disabled={
                              inputBusy ||
                              encodingUpload ||
                              (!guidanceText.trim() && !hasAttachedMaterials)
                            }
                          >
                            <Send className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>
                              {inputBusy
                                ? "正在发送…"
                                : encodingUpload
                                  ? "正在编码附件…"
                                  : "确认并发送给研究"}
                            </span>
                          </Button>
                        </div>
                      </form>
                    ) : null}
                  </section>

                  {/* Registered Work Materials Visibility Panel */}
                  {Array.isArray(page?.work_materials) && page.work_materials.length > 0 ? (
                    <section
                      aria-label="已登记的工作材料"
                      data-testid="library-work-materials"
                      className="rounded-[16px] border border-mr-border bg-white px-4 py-3 shadow-mr-card space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="m-0 text-[14px] font-semibold text-mr-ink">
                          工作材料可见性管理（{page.work_materials.length}）
                        </h3>
                      </div>
                      {visibilityError ? (
                        <div
                          role="alert"
                          className="rounded-[10px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2 text-[12px] text-mr-blocker-fg space-y-1"
                        >
                          <div>未能更新材料可见性，请重试。</div>
                          <details>
                            <summary className="cursor-pointer font-medium select-none">
                              技术详情
                            </summary>
                            <code className="font-mono">{visibilityError}</code>
                          </details>
                        </div>
                      ) : null}
                      <div className="space-y-2">
                        {page.work_materials.map((ref) => (
                          <WorkMaterialVisibilityCard
                            key={ref.reference_ref}
                            item={ref}
                            busy={visibilityBusyKey === ref.reference_ref}
                            onToggleVisibility={(nextVisible) =>
                              void toggleMaterialVisibility(ref.reference_ref, nextVisible)
                            }
                          />
                        ))}
                      </div>
                    </section>
                  ) : null}
                </div>
              ) : null}

              {/* Loading / Error / Top Creation Basis / Drawer Counts */}
              {busy && !page ? (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded-[14px] border border-mr-border bg-white px-4 py-5 text-[13px] text-mr-ink-secondary"
                >
                  <Loader2 className="h-4 w-4 animate-spin mr-spin" aria-hidden="true" />
                  <span>正在查找材料…</span>
                </div>
              ) : null}

              {error ? (
                <div
                  role="alert"
                  className="rounded-[14px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-4 py-3 text-[12px] text-mr-blocker-fg space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>暂时无法读取此入口。请重新查找。</span>
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setOffsets((prev) => ({ ...prev, [entry]: [0] }));
                        setRevision((v) => v + 1);
                      }}
                    >
                      重新查找
                    </Button>
                  </div>
                  <details>
                    <summary className="cursor-pointer font-medium select-none">技术详情</summary>
                    <code className="mt-1 block break-all font-mono">{error}</code>
                  </details>
                </div>
              ) : null}

              {entry === "questions" &&
              readResearchRef(page?.creation_basis_reader).source_ref ? (
                <div>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => openReader(page!.creation_basis_reader!, "问题创建依据")}
                  >
                    阅读问题创建依据
                  </Button>
                </div>
              ) : null}

              {page?.counts && Object.keys(page.counts).length > 0 ? (
                <div
                  data-testid="library-drawer-counts"
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[12px] border border-mr-divider bg-white px-3.5 py-2 text-[12px] text-mr-ink-secondary mr-tabular"
                >
                  {typeof page.source_count === "number" ? (
                    <span>
                      来源 <strong className="font-mono text-mr-ink">{page.source_count}</strong>
                    </span>
                  ) : null}
                  {typeof page.counts.selections === "number" ? (
                    <span>
                      选区{" "}
                      <strong className="font-mono text-mr-ink">
                        {page.counts.selections}
                      </strong>
                    </span>
                  ) : null}
                  {typeof page.counts.references === "number" ? (
                    <span>
                      引用{" "}
                      <strong className="font-mono text-mr-ink">
                        {page.counts.references}
                      </strong>
                    </span>
                  ) : null}
                  {typeof page.counts.derived === "number" ? (
                    <span>
                      派生{" "}
                      <strong className="font-mono text-mr-ink">{page.counts.derived}</strong>
                    </span>
                  ) : null}
                </div>
              ) : null}

              {/* Empty state */}
              {page && page.items.length === 0 ? (
                <div className="rounded-[16px] border border-dashed border-mr-border bg-white/85 px-6 py-8 text-center text-[13px] text-mr-ink-secondary">
                  {page.next_offset != null
                    ? "还有记录尚未查完，请继续翻页。"
                    : query
                      ? "没有找到匹配材料。试试其他线索或入口。"
                      : "此入口尚无已保存记录。"}
                </div>
              ) : null}

              {/* Result Cards */}
              <div className="space-y-2.5">
                {page?.items.map((item, index) => (
                  <LibraryResultCard
                    key={
                      readText(item.ref) ||
                      readText(item.question_ref) ||
                      readText(item.paper_id) ||
                      readText(item.dataset_ref) ||
                      readText(item.environment_ref) ||
                      readText(item.baseline_ref) ||
                      String(index)
                    }
                    entry={entry}
                    item={item}
                    filters={filters}
                    onExpand={expand}
                    onRead={openReader}
                  />
                ))}
              </div>

              {/* Human Independent Pagination (Request Responses & Formal Guidance) */}
              {entry === "human" &&
              (page?.request_next_cursor || page?.guidance_next_offset != null) ? (
                <div className="flex flex-wrap items-center gap-2">
                  {page.request_next_cursor ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={requestBusy || busy || softRefreshing}
                      onClick={() => void moreRequests()}
                    >
                      {requestBusy ? "正在读取回复…" : "更多请求回复"}
                    </Button>
                  ) : null}
                  {page.guidance_next_offset != null ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={guidanceBusy || busy || softRefreshing}
                      onClick={() => void moreGuidance()}
                    >
                      {guidanceBusy ? "正在读取指导…" : "更多正式指导"}
                    </Button>
                  ) : null}
                </div>
              ) : null}

              {guidanceError ? (
                <div
                  role="alert"
                  className="rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg space-y-1.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>指导列表已变化或暂时不可读。请重新查找。</span>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setOffsets((prev) => ({ ...prev, [entry]: [0] }));
                        setRevision((v) => v + 1);
                      }}
                    >
                      重新查找
                    </Button>
                  </div>
                  <details>
                    <summary className="cursor-pointer font-medium select-none">技术详情</summary>
                    <code className="font-mono">{guidanceError}</code>
                  </details>
                </div>
              ) : null}

              {requestError ? (
                <div
                  role="alert"
                  className="rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg space-y-1"
                >
                  <div>无法读取更多回复，请重试。</div>
                  <details>
                    <summary className="cursor-pointer font-medium select-none">技术详情</summary>
                    <code className="font-mono">{requestError}</code>
                  </details>
                </div>
              ) : null}

              {/* Result Pagination Bar */}
              <nav
                aria-label="结果分页"
                data-testid="p3-pagination-bar"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-mr-border bg-white px-3.5 py-2 text-[12px] shadow-xs mr-tabular"
              >
                <span className="text-mr-ink-secondary">
                  第 <strong className="font-mono text-mr-ink">{history.length}</strong> 页
                  {typeof page?.total === "number" ? (
                    <>
                      {" "}
                      · 共 <strong className="font-mono text-mr-ink">{page.total}</strong> 项
                    </>
                  ) : null}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || history.length < 2}
                    data-testid="p3-page-prev"
                    onClick={() =>
                      setOffsets((prev) => ({
                        ...prev,
                        [entry]: history.slice(0, -1),
                      }))
                    }
                  >
                    上一页
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || pageNext == null}
                    data-testid="p3-page-next"
                    onClick={() => {
                      if (pageNext != null) {
                        setOffsets((prev) => ({
                          ...prev,
                          [entry]: [...history, pageNext],
                        }));
                      }
                    }}
                  >
                    下一页
                  </Button>
                </div>
              </nav>
            </div>

            {/* Right Pane / Overlay Content Reader */}
            {selected ? (
              effectiveReaderMode === "split" ? (
                <div className="flex-1 min-w-0 sticky top-[66px] self-start max-h-[calc(100vh-82px)] flex flex-col">
                  <ResearchContentReader
                    questRef={questRef}
                    selected={selected}
                    readerRoot={readerRoot}
                    layoutMode="split"
                    canToggleSplit={canToggleSplit}
                    onToggleLayoutMode={() => setReaderLayoutMode("overlay")}
                    onNavigateReader={(nextReader, nextName) =>
                      openReader(nextReader, nextName)
                    }
                    onClose={() => {
                      setSelected(null);
                      setReaderRoot(null);
                    }}
                    onOpenTreatments={(constraintRef, label) => {
                      expand(label, { constraint_ref: constraintRef });
                    }}
                    onOpenCustodyVersion={(versionRef) => openCustodyAt(versionRef)}
                    onToast={onToast}
                  />
                </div>
              ) : (
                <div
                  data-testid="p3-reader-overlay-shell"
                  className="fixed inset-0 z-30 flex bg-[#172033]/25 p-2 sm:p-4 backdrop-blur-[2px]"
                  onClick={(event) => {
                    if (event.target === event.currentTarget) {
                      setSelected(null);
                      setReaderRoot(null);
                    }
                  }}
                >
                  <div className="mx-auto flex h-full w-full max-w-[980px] flex-col">
                    <ResearchContentReader
                      questRef={questRef}
                      selected={selected}
                      readerRoot={readerRoot}
                      layoutMode="overlay"
                      canToggleSplit={canToggleSplit}
                      onToggleLayoutMode={() => setReaderLayoutMode("split")}
                      onNavigateReader={(nextReader, nextName) =>
                        openReader(nextReader, nextName)
                      }
                      onClose={() => {
                        setSelected(null);
                        setReaderRoot(null);
                      }}
                      onOpenTreatments={(constraintRef, label) => {
                        setSelected(null);
                        setReaderRoot(null);
                        expand(label, { constraint_ref: constraintRef });
                      }}
                      onOpenCustodyVersion={(versionRef) => openCustodyAt(versionRef)}
                      onToast={onToast}
                    />
                  </div>
                </div>
              )
            ) : canToggleSplit ? (
              <div className="w-[40%] shrink-0 sticky top-[66px] self-start">
                <ResearchContentReader
                  questRef={questRef}
                  selected={null}
                  readerRoot={null}
                  layoutMode="split"
                  canToggleSplit={canToggleSplit}
                  onToggleLayoutMode={() => setReaderLayoutMode("overlay")}
                  onNavigateReader={(nextReader, nextName) =>
                    openReader(nextReader, nextName)
                  }
                  onClose={() => {
                    setSelected(null);
                    setReaderRoot(null);
                  }}
                  onToast={onToast}
                />
              </div>
            ) : null}
          </div>
        </>
      )}

      {/* Corner Low-Frequency Asset Custody Drawer */}
      <AssetCustodyDrawer
        open={custodyOpen}
        snapshotAssets={data.snapshot?.research_assets ?? null}
        questRef={questRef}
        initializationId={
          data.snapshot?.quest_creation?.current?.initialization_id ?? null
        }
        intakeWorkerReady={Boolean(intakeWorkerReady)}
        verificationWorkerReady={Boolean(verificationWorkerReady)}
        focusedVersionRef={custodyFocusVersionRef}
        triggerRef={custodyTriggerRef}
        onClose={() => setCustodyOpen(false)}
        onChanged={() => {
          setRevision((v) => v + 1);
          void data.reloadSnapshot();
        }}
        onToast={onToast}
      />

      {/* Server Material Picker for Human Direct Guidance */}
      <ServerMaterialPickerModal
        open={serverPickerOpen}
        onOpenChange={setServerPickerOpen}
        onConfirmSelection={(selection) => {
          setServerSelections((prev) =>
            prev.some((item) => item.absolute_path === selection.absolute_path)
              ? prev
              : [...prev, selection],
          );
          if (selection.description && !materialDesc.trim()) {
            setMaterialDesc(selection.description);
          }
          setInputSaved(false);
          onToast(`已附选服务器路径：${selection.absolute_path}`, "committed");
        }}
      />
    </div>
  );
}

/* ── Sub-Components ─────────────────────────────────────────────────── */

function WorkMaterialVisibilityCard({
  item,
  busy,
  onToggleVisibility,
}: {
  item: WorkMaterialReference;
  busy: boolean;
  onToggleVisibility: (nextVisible: boolean) => void;
}) {
  const visible = item.visible_to_agents !== false;
  const displayName =
    item.source.absolute_path.split("/").filter(Boolean).at(-1) ||
    item.source.absolute_path;

  return (
    <div
      data-testid={`work-material-${item.reference_ref}`}
      className={cn(
        "rounded-[12px] border px-3.5 py-2.5 text-[12px] space-y-1.5 transition-colors",
        visible
          ? "border-mr-divider bg-mr-surface-subtle/35"
          : "border-dashed border-mr-border-strong bg-mr-surface-subtle/85",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {item.source.kind === "directory" ? (
            <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
          ) : (
            <FileText className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
          )}
          <span className="text-[13px] font-semibold text-mr-ink truncate">
            {displayName}
          </span>
          <Badge tone={item.read_state === "read" ? "committed" : "pending"}>
            {item.read_state === "read" ? "已读取" : "已保存"}
          </Badge>
          {!visible ? <Badge tone="cancelled">仅人类留存 · 对研究隐藏</Badge> : null}
        </div>

        <Button
          size="sm"
          variant={visible ? "ghost" : "secondary"}
          disabled={busy}
          onClick={() => onToggleVisibility(!visible)}
          className="h-7 px-2.5 text-[12px] shrink-0"
        >
          {visible ? (
            <>
              <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{busy ? "更新中…" : "设为对研究隐藏"}</span>
            </>
          ) : (
            <>
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{busy ? "更新中…" : "恢复对研究可见"}</span>
            </>
          )}
        </Button>
      </div>

      <div className="font-mono text-mr-ink-muted break-all">
        {item.source.absolute_path}
      </div>
      {item.description ? (
        <p className="m-0 text-mr-ink-secondary">{item.description}</p>
      ) : null}

      <details className="text-mr-ink-muted">
        <summary className="cursor-pointer font-medium hover:text-mr-ink select-none">
          技术详情
        </summary>
        <div className="mt-1.5 rounded-[8px] border border-mr-divider bg-white p-2 space-y-1">
          <div className="font-mono">
            reference_ref：{item.reference_ref} · 宿主机：{item.source.server.hostname}
          </div>
          {item.read_ranges.length > 0 ? (
            <div className="font-mono">
              已读区段：{item.read_ranges.length} 段（读取记录不代表研究采纳）
            </div>
          ) : null}
        </div>
      </details>
    </div>
  );
}

function LibraryResultCard({
  entry,
  item,
  filters,
  onExpand,
  onRead,
}: {
  entry: ResearchLibraryEntry;
  item: ResearchLibraryItem;
  filters?: Record<string, string>;
  onExpand: (name: string, nextFilters: Record<string, string>) => void;
  onRead: (reader: ResearchContentReaderRef, name: string) => void;
}) {
  const isEnvironmentReference =
    entry === "environments" && Boolean(item.environment_reference_ref);
  const isDatasetReference =
    entry === "datasets" && Boolean(item.dataset_reference_ref);
  const isResourceReference = isEnvironmentReference || isDatasetReference;
  const isSelectionDrawerItem = Boolean(item.selection_ref);

  const name = item.treatment_ref
    ? humanDomainLabel(readText(item.root_kind))
    : itemDisplayName(
        item,
        isResourceReference
          ? "研究采用记录"
          : item.variant_ref
            ? "方法变体"
            : "研究记录",
      );

  const reader = item.reader ?? null;
  const readerFields = readResearchRef(reader);
  const historyQuestionRef = readResearchRef(item.history_reader).question_ref;
  const creationBasisFields = readResearchRef(item.creation_basis_reader);

  const summarySourceRaw = readText(item.summary_source);
  const summarySourceLabel =
    entry === "questions" ? describeSummarySource(summarySourceRaw) : "";

  const srcCount = numericCount(item.source_count);
  const drvCount = numericCount(item.derived_count);
  const refCount = numericCount(item.reference_count);
  const hasRouteBCounts =
    (entry === "datasets" || entry === "environments") &&
    !isResourceReference &&
    !isSelectionDrawerItem &&
    (srcCount !== null || drvCount !== null || refCount !== null);

  const custodyRaw = readText(item.custody);
  const itemCustodyLabel = describeCustody(custodyRaw);

  const metadataObj =
    item.metadata && typeof item.metadata === "object" && !Array.isArray(item.metadata)
      ? (item.metadata as Record<string, unknown>)
      : null;

  const variantBaselineRef =
    readText(item.baseline_ref) || readText(filters?.baseline_ref);
  const isBaselineAttemptItem =
    entry === "baselines" &&
    (filters?.section === "attempts" || item.kind === "EvaluationAttempt");
  const isBaselineMetricItem =
    entry === "baselines" &&
    !isBaselineAttemptItem &&
    (filters?.section === "metrics" ||
      item.kind === "MetricResult" ||
      Boolean(item.metric_result_ref));
  const isBaselineArtifactItem =
    entry === "baselines" &&
    (filters?.section === "artifacts" ||
      item.kind === "Artifact" ||
      Boolean(item.role_ref));
  const isBaselineRunItem =
    entry === "baselines" &&
    !isBaselineAttemptItem &&
    !isBaselineMetricItem &&
    !isBaselineArtifactItem &&
    !Array.isArray(item.runs) &&
    (filters?.section === "runs" ||
      item.kind === "VariantRun" ||
      Boolean(item.variant_run_ref));
  const isBaselineVariantCard =
    entry === "baselines" &&
    Boolean(readText(item.variant_ref)) &&
    Boolean(variantBaselineRef) &&
    !isBaselineRunItem &&
    !isBaselineAttemptItem &&
    !isBaselineMetricItem &&
    !isBaselineArtifactItem &&
    !item.evaluation_ref;

  const artifactReader =
    item.artifact_reader &&
    typeof item.artifact_reader === "object" &&
    !Array.isArray(item.artifact_reader)
      ? (item.artifact_reader as ResearchContentReaderRef)
      : null;
  const artifactReaderFields = readResearchRef(artifactReader);
  const artifactPath = readText(item.artifact_path);

  const exactMetricEntries: Array<[string, string]> | null =
    item.metrics &&
    typeof item.metrics === "object" &&
    !Array.isArray(item.metrics)
      ? Object.entries(item.metrics as Record<string, unknown>).map(([k, v]) => [
          k,
          typeof v === "string" ? v : v === null || v === undefined ? "" : String(v),
        ])
      : null;
  const metricsTotal = numericCount(item.metrics_total);
  const metricsTruncated =
    item.metrics_truncated === true ||
    (metricsTotal !== null &&
      exactMetricEntries !== null &&
      metricsTotal > exactMetricEntries.length);

  const formalExpandRef =
    entry === "baselines" && !readerFields.source_ref
      ? isBaselineRunItem
        ? readText(item.variant_run_ref) || readText(readerFields.ref)
        : isBaselineAttemptItem || isBaselineMetricItem
          ? readText(readerFields.ref) ||
            readText(item.evaluation_attempt_ref) ||
            readText(item.metric_result_ref)
          : ""
      : "";

  const hasDirectAction = Boolean(
    (reader && readerFields.source_ref) ||
      (artifactReader && artifactReaderFields.source_ref) ||
      formalExpandRef,
  );

  return (
    <article
      data-library-entry={entry}
      className="library-card rounded-[16px] border border-mr-border bg-white px-4 py-3.5 shadow-mr-card hover:shadow-mr-card-hover transition-shadow space-y-2.5"
    >
      {/* Header Row: Title + Summary Source / Custody Badges */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h4 className="m-0 text-[15px] leading-[1.45] font-semibold text-mr-ink min-w-0 flex-1">
          {name}
        </h4>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {summarySourceLabel ? (
            <Badge
              tone={summarySourceRaw === "reasoning" ? "committed" : "neutral"}
              data-summary-source={summarySourceRaw}
            >
              {summarySourceLabel}
            </Badge>
          ) : null}
          {itemCustodyLabel ? (
            <Badge
              tone={custodyRaw === "linked_local" ? "pending" : "neutral"}
              data-custody={custodyRaw}
              className="gap-1"
            >
              <HardDrive className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>{itemCustodyLabel}</span>
            </Badge>
          ) : null}
        </div>
      </div>

      {/* Stage / Disposition Subtitle on Questions */}
      {entry === "questions" && readText(item.stage) ? (
        <p className="m-0 text-[12px] text-mr-ink-muted">
          {[
            humanDomainLabel(readText(item.stage)),
            readText(item.disposition)
              ? humanDomainLabel(readText(item.disposition))
              : "",
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      ) : null}

      {/* Summary Body */}
      {readText(item.summary) ? (
        <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
          {readText(item.summary)}
        </p>
      ) : null}

      {/* Route-B Topology 3 Counts */}
      {hasRouteBCounts ? (
        <div
          data-testid="library-route-b-counts"
          className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-mr-ink-secondary mr-tabular"
        >
          {srcCount !== null ? (
            <span>
              来源 <strong className="font-mono text-mr-ink">{srcCount}</strong>
            </span>
          ) : null}
          {srcCount !== null && (drvCount !== null || refCount !== null) ? (
            <span aria-hidden="true" className="text-mr-ink-muted">
              ·
            </span>
          ) : null}
          {drvCount !== null ? (
            <span>
              派生 <strong className="font-mono text-mr-ink">{drvCount}</strong>
            </span>
          ) : null}
          {drvCount !== null && refCount !== null ? (
            <span aria-hidden="true" className="text-mr-ink-muted">
              ·
            </span>
          ) : null}
          {refCount !== null ? (
            <span>
              引用 <strong className="font-mono text-mr-ink">{refCount}</strong>
            </span>
          ) : null}
        </div>
      ) : null}

      {/* Treatment result line */}
      {item.treatment_ref ? (
        <p className="m-0 text-[12px] text-mr-ink-secondary">
          处理结果：
          {[
            readText(item.disposition)
              ? humanDomainLabel(readText(item.disposition))
              : "",
            readText(item.goal_impact)
              ? humanDomainLabel(readText(item.goal_impact))
              : "",
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      ) : null}

      {/* Human request reply drilldown */}
      {entry === "human" &&
      item.request_ref &&
      typeof item.response_count === "number" ? (
        item.response_count > 0 ? (
          <div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => onExpand(name, { request_ref: item.request_ref! })}
            >
              查看全部回复 ({item.response_count})
            </Button>
          </div>
        ) : (
          <p className="m-0 text-[12px] text-mr-ink-muted">尚无回复。</p>
        )
      ) : null}

      {/* Environments & Datasets specifics */}
      {entry === "environments" ? (
        <div className="space-y-2">
          {isEnvironmentReference ? (
            readText(item.purpose) || readText(item.notes) ? (
              <p className="m-0 text-[13px] text-mr-ink-secondary">
                {readText(item.purpose) || readText(item.notes)}
              </p>
            ) : null
          ) : readText(item.source) ? (
            <p className="m-0 text-[12px] text-mr-ink-secondary break-all">
              <strong className="text-mr-ink">位置与来源：</strong>
              <span className="font-mono">{readText(item.source)}</span>
            </p>
          ) : null}
          {!isEnvironmentReference && readText(item.notes) ? (
            <p className="m-0 text-[12.5px] text-mr-ink-secondary">
              {readText(item.notes)}
            </p>
          ) : null}
          {metadataObj && Object.keys(metadataObj).length > 0 ? (
            <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-1.5 text-[12px]">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                能力与已知使用条件
              </summary>
              <pre className="mt-1.5 mb-0 max-h-48 overflow-auto font-mono text-[12px] text-mr-ink">
                {JSON.stringify(metadataObj, null, 2)}
              </pre>
            </details>
          ) : null}
          {!isEnvironmentReference &&
          !isSelectionDrawerItem &&
          readText(item.environment_ref) ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 材料选区`, {
                    environment_ref: readText(item.environment_ref),
                    section: "selections",
                  })
                }
              >
                查看材料选区
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 用途与研究关联`, {
                    environment_ref: readText(item.environment_ref),
                    section: "references",
                  })
                }
              >
                查看用途与研究关联{refCount !== null ? ` (${refCount})` : ""}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 派生快照`, {
                    environment_ref: readText(item.environment_ref),
                    section: "derived",
                  })
                }
              >
                查看派生快照{drvCount !== null ? ` (${drvCount})` : ""}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {entry === "datasets" ? (
        <div className="space-y-2">
          {isDatasetReference ? (
            readText(item.purpose) || readText(item.notes) ? (
              <p className="m-0 text-[13px] text-mr-ink-secondary">
                {readText(item.purpose) || readText(item.notes)}
              </p>
            ) : null
          ) : readText(item.source) ? (
            <p className="m-0 text-[12px] text-mr-ink-secondary break-all">
              <strong className="text-mr-ink">位置与来源：</strong>
              <span className="font-mono">{readText(item.source)}</span>
            </p>
          ) : null}
          {!isDatasetReference && readText(item.notes) ? (
            <p className="m-0 text-[12.5px] text-mr-ink-secondary">
              {readText(item.notes)}
            </p>
          ) : null}
          {metadataObj && Object.keys(metadataObj).length > 0 ? (
            <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-1.5 text-[12px]">
              <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                元数据与说明
              </summary>
              <pre className="mt-1.5 mb-0 max-h-48 overflow-auto font-mono text-[12px] text-mr-ink">
                {JSON.stringify(metadataObj, null, 2)}
              </pre>
            </details>
          ) : null}
          {!isDatasetReference &&
          !isSelectionDrawerItem &&
          readText(item.dataset_ref) ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 材料选区`, {
                    dataset_ref: readText(item.dataset_ref),
                    section: "selections",
                  })
                }
              >
                查看材料选区
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 用途与研究关联`, {
                    dataset_ref: readText(item.dataset_ref),
                    section: "references",
                  })
                }
              >
                查看用途与研究关联{refCount !== null ? ` (${refCount})` : ""}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onExpand(`${name} · 派生快照`, {
                    dataset_ref: readText(item.dataset_ref),
                    section: "derived",
                  })
                }
              >
                查看派生快照{drvCount !== null ? ` (${drvCount})` : ""}
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Literature 3 Drawers */}
      {entry === "literature" && readText(item.paper_id) && !filters?.paper_id ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onExpand(`${name} · 阅读判断`, {
                paper_id: readText(item.paper_id),
                section: "judgments",
              })
            }
          >
            查看阅读判断
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onExpand(`${name} · 阅读笔记`, {
                paper_id: readText(item.paper_id),
                section: "notes",
              })
            }
          >
            查看阅读笔记
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onExpand(`${name} · 全文选区`, {
                paper_id: readText(item.paper_id),
                section: "selections",
              })
            }
          >
            查看全文选区
          </Button>
        </div>
      ) : null}

      {/* Baseline Variant 5 Drill-Down Sections */}
      {isBaselineVariantCard ? (
        <div
          data-testid="baseline-variant-sections"
          className="flex flex-wrap items-center gap-1.5"
        >
          {(
            [
              { section: "runs", label: "运行记录" },
              { section: "evaluations", label: "评估结论" },
              { section: "attempts", label: "评估尝试" },
              { section: "metrics", label: "精确指标" },
              { section: "artifacts", label: "关联产物" },
            ] as const
          ).map(({ section, label }) => (
            <Button
              key={section}
              size="sm"
              variant="ghost"
              data-baseline-section={section}
              onClick={() =>
                onExpand(`${name} · ${label}`, {
                  baseline_ref: variantBaselineRef,
                  variant_ref: readText(item.variant_ref),
                  section,
                })
              }
            >
              {label}
            </Button>
          ))}
        </div>
      ) : null}

      {/* Baseline Drilled-Down Attempt / Metrics / Artifact Details */}
      {isBaselineAttemptItem || isBaselineMetricItem ? (
        <div
          data-testid={
            isBaselineAttemptItem
              ? "baseline-attempt-details"
              : "baseline-metrics-details"
          }
          className="space-y-2 text-[12px]"
        >
          {isBaselineAttemptItem ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {readText(item.status) ? (
                <Badge
                  tone={
                    readText(item.status) === "failed"
                      ? "blocker"
                      : readText(item.status) === "executed"
                        ? "committed"
                        : "neutral"
                  }
                >
                  {readText(item.status) === "failed"
                    ? "评估失败"
                    : readText(item.status) === "executed"
                      ? "已执行"
                      : readText(item.status)}
                </Badge>
              ) : null}
              {readText(item.verdict) ? (
                <Badge tone="accent">{readText(item.verdict)}</Badge>
              ) : null}
              {artifactPath ? (
                <span className="font-mono text-mr-ink-muted break-all">
                  产物：{artifactPath}
                </span>
              ) : null}
            </div>
          ) : null}

          {exactMetricEntries && exactMetricEntries.length > 0 ? (
            <div
              data-testid="baseline-exact-metrics-table"
              className="overflow-x-auto rounded-[10px] border border-mr-divider bg-white"
            >
              <table className="w-full border-collapse text-[12.5px] leading-[1.45] mr-tabular">
                <thead>
                  <tr className="border-b border-mr-divider bg-mr-surface-subtle text-[12px] font-semibold text-mr-ink-secondary">
                    <th scope="col" className="px-3 py-1.5 text-left">
                      指标名称
                    </th>
                    <th scope="col" className="px-3 py-1.5 text-right">
                      精确读数
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-mr-divider">
                  {exactMetricEntries.map(([metricKey, valueText]) => (
                    <tr key={metricKey}>
                      <td className="px-3 py-1.5 font-mono text-mr-ink-secondary">
                        {metricKey}
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono font-medium text-mr-ink whitespace-nowrap">
                        <code data-metric-value={valueText}>{valueText}</code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : isBaselineAttemptItem && item.metrics === null ? (
            <p className="m-0 text-mr-ink-muted">评估尝试未成功，无指标读数。</p>
          ) : isBaselineAttemptItem ? (
            <p className="m-0 text-mr-ink-muted">定性评估或无数值指标。</p>
          ) : null}

          {metricsTruncated ? (
            <p
              role="note"
              data-testid="baseline-metrics-truncated"
              className="m-0 border-l-2 border-mr-border-strong pl-2.5 text-[12px] leading-[1.5] text-mr-ink-muted mr-tabular"
            >
              {metricsTotal !== null && exactMetricEntries !== null
                ? `已展示前 ${exactMetricEntries.length} / 共 ${metricsTotal} 项精确指标（后端已截断）；完整指标请展开对应正式结果或技术详情核查。`
                : "已展示部分精确指标（后端已截断）；完整指标请展开对应正式结果或技术详情核查。"}
            </p>
          ) : null}
        </div>
      ) : null}

      {isBaselineArtifactItem ? (
        <div
          data-testid="baseline-artifact-details"
          className="flex flex-wrap items-center gap-1.5 text-[12px] text-mr-ink-secondary"
        >
          {readText(item.role) ? (
            <Badge tone="neutral">{readText(item.role)}</Badge>
          ) : null}
          {readText(item.selection_path) ? (
            <span className="font-mono text-mr-ink break-all">
              选区：{readText(item.selection_path)}
            </span>
          ) : null}
          {readText(item.subject_kind) && readText(item.subject_ref) ? (
            <span className="font-mono text-mr-ink-muted">
              {readText(item.subject_kind)}:{readText(item.subject_ref)}
            </span>
          ) : null}
        </div>
      ) : null}

      {/* Primary Actions Row */}
      <div className="flex flex-wrap items-center gap-1.5 border-t border-mr-divider pt-2.5">
        {entry === "baselines" &&
        readText(item.baseline_ref) &&
        !item.variant_ref &&
        !isBaselineRunItem &&
        !isBaselineAttemptItem &&
        !isBaselineMetricItem &&
        !isBaselineArtifactItem ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              onExpand(name, { baseline_ref: readText(item.baseline_ref) })
            }
          >
            查看方法变体
          </Button>
        ) : null}
        {isBaselineVariantCard && !Array.isArray(item.runs) ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              onExpand(name, {
                baseline_ref: variantBaselineRef,
                variant_ref: readText(item.variant_ref),
              })
            }
          >
            查看实施与评价
          </Button>
        ) : null}
        {formalExpandRef ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              onExpand(
                itemDisplayName(
                  item,
                  isBaselineRunItem ? "实施产物" : "关联正式产物",
                ),
                { formal_ref: formalExpandRef },
              )
            }
          >
            {isBaselineRunItem ? "查看实施产物" : "查看关联正式产物"}
          </Button>
        ) : null}

        {artifactReader && artifactReaderFields.source_ref ? (
          <Button
            size="sm"
            variant="primary"
            data-testid="baseline-artifact-reader-btn"
            onClick={() =>
              onRead(
                artifactReader,
                artifactPath ? `${name} · ${artifactPath}` : `${name} · 评估产物`,
              )
            }
          >
            阅读评估产物
          </Button>
        ) : null}

        {reader && readerFields.source_ref ? (
          <Button
            size="sm"
            variant="primary"
            onClick={() => onRead(reader, name)}
          >
            {entry === "environments" ? "阅读说明或材料" : "阅读原文"}
          </Button>
        ) : isResourceReference || hasDirectAction ? null : (
          <span className="inline-flex items-center gap-1 text-[12px] text-mr-ink-muted">
            <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              {entry === "environments"
                ? "无数字材料时可结合位置、来源与上方抽屉查看使用条件。"
                : "展开上方入口或下方技术详情查看完整信息。"}
            </span>
          </span>
        )}

        {historyQuestionRef ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => onExpand(name, { question_ref: historyQuestionRef })}
          >
            阅读研究历史
          </Button>
        ) : null}

        {creationBasisFields.source_ref ? (
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onRead(item.creation_basis_reader!, `${name} · 创建依据`)
            }
          >
            阅读创建依据
          </Button>
        ) : null}
      </div>

      {/* Multi-reader list when item exposes > 1 reader */}
      {Array.isArray(item.readers) && item.readers.length > 1 ? (
        <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/60 px-3 py-1.5 text-[12px]">
          <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
            {entry === "environments" ? "此环境关联的所有材料" : "此快照的所有材料"}
          </summary>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {(item.readers as ResearchContentReaderRef[]).map((subReader, idx) => {
              const subFields = readResearchRef(subReader);
              return (
                <Button
                  key={idx}
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    onRead(
                      subReader,
                      subFields.selection_path
                        ? `${name} · ${subFields.selection_path}`
                        : name,
                    )
                  }
                >
                  读取材料 {idx + 1}
                  {subFields.selection_path ? ` (${subFields.selection_path})` : ""}
                </Button>
              );
            })}
          </div>
        </details>
      ) : null}

      {/* Inline Runs & Evaluations for Baseline Variant cards */}
      {Array.isArray(item.runs) ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 p-3 space-y-2 text-[12px]">
          <h5 className="m-0 text-[12px] font-semibold text-mr-ink">实际实施</h5>
          {(item.runs as ResearchLibraryItem[]).map((run, idx) => {
            const runReaderFields = readResearchRef(run.reader);
            return (
              <div
                key={idx}
                className="rounded-[9px] border border-mr-divider bg-white p-2.5 space-y-1.5"
              >
                <div className="font-semibold text-[13px] text-mr-ink">
                  {itemDisplayName(run, `实施 ${idx + 1}`)}
                </div>
                {readText(run.summary) ? (
                  <p className="m-0 text-mr-ink-secondary">{readText(run.summary)}</p>
                ) : null}
                <div className="flex flex-wrap items-center gap-1.5">
                  {run.reader && runReaderFields.source_ref ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => onRead(run.reader!, name)}
                    >
                      阅读实施记录
                    </Button>
                  ) : runReaderFields.ref ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        onExpand(itemDisplayName(run, "实施产物"), {
                          formal_ref: runReaderFields.ref!,
                        })
                      }
                    >
                      查看实施产物
                    </Button>
                  ) : null}
                </div>
                <details>
                  <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
                    技术详情
                  </summary>
                  <pre className="mt-1.5 mb-0 max-h-48 overflow-auto font-mono text-[12px] text-mr-ink">
                    {JSON.stringify(run, null, 2)}
                  </pre>
                </details>
              </div>
            );
          })}
          {item.runs_next_offset != null ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                onExpand(name, {
                  baseline_ref: readText(item.baseline_ref),
                  variant_ref: readText(item.variant_ref),
                  section: "runs",
                })
              }
            >
              查看全部实施
            </Button>
          ) : null}
        </section>
      ) : null}

      {Array.isArray(item.evaluations) && item.evaluations.length > 0 ? (
        <section className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/45 p-3 space-y-2 text-[12px]">
          <h5 className="m-0 text-[12px] font-semibold text-mr-ink">研究评估</h5>
          {(item.evaluations as ResearchLibraryItem[]).map((evaluation, idx) => (
            <div
              key={idx}
              className="rounded-[9px] border border-mr-divider bg-white p-2.5 space-y-1.5"
            >
              <div className="font-semibold text-[13px] text-mr-ink">
                {itemDisplayName(evaluation, `评估 ${idx + 1}`)}
              </div>
              {readText(evaluation.summary) ? (
                <p className="m-0 text-mr-ink-secondary">
                  {readText(evaluation.summary)}
                </p>
              ) : null}
              <details>
                <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
                  技术详情
                </summary>
                <pre className="mt-1.5 mb-0 max-h-48 overflow-auto font-mono text-[12px] text-mr-ink">
                  {JSON.stringify(evaluation, null, 2)}
                </pre>
              </details>
            </div>
          ))}
          {item.evaluations_next_offset != null ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                onExpand(name, {
                  baseline_ref: readText(item.baseline_ref),
                  variant_ref: readText(item.variant_ref),
                  section: "evaluations",
                })
              }
            >
              查看全部评价
            </Button>
          ) : null}
        </section>
      ) : null}

      {/* Strictly Collapsed Raw Item JSON Fold */}
      <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/55 px-3 py-1.5 text-[12px] text-mr-ink-secondary">
        <summary className="cursor-pointer font-medium text-mr-ink-muted hover:text-mr-ink select-none">
          技术详情
        </summary>
        <pre className="mt-2 mb-0 max-h-60 overflow-auto rounded-[8px] bg-white border border-mr-divider p-2.5 font-mono text-[12px] leading-[1.55] text-mr-ink">
          {JSON.stringify(item, null, 2)}
        </pre>
      </details>
    </article>
  );
}
