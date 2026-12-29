import type { StageKey } from "@/design-system/mr";
import type { HumanRequestKind, LibraryEntryKey, WorkbenchRoute } from "./types";

const HUMAN_REQUEST_PANEL_TO_KIND: Record<string, HumanRequestKind | "all"> = {
  "human-requests": "all",
  "human-request": "library_reconnect",
  "external-request": "external_material_api_access",
  "offline-operation": "offline_action",
  "permission-request": "capability_authorization",
  "system-operation-help": "system_operation_help",
  "research-time-extension": "research_time_extension",
};

const HUMAN_REQUEST_KIND_TO_PANEL: Record<HumanRequestKind | "all", string> = {
  all: "human-requests",
  library_reconnect: "human-request",
  external_material_api_access: "external-request",
  offline_action: "offline-operation",
  capability_authorization: "permission-request",
  system_operation_help: "system-operation-help",
  research_time_extension: "research-time-extension",
};

const VALID_STAGES = new Set<string>(["idea", "plan", "bundle", "reasoning"]);
const VALID_LIBRARY_ENTRIES = new Set<string>([
  "questions",
  "baselines",
  "datasets",
  "literature",
  "human",
  "environments",
]);

export function parseRouteFromLocation(search: string): WorkbenchRoute {
  const params = new URLSearchParams(search);
  const panel = params.get("panel") ?? "";
  const view = params.get("view") ?? "";
  const workspace = params.get("workspace");
  const companion = params.get("companion");
  const rawStage = (params.get("stage") ?? "").toLowerCase();
  const stage: StageKey | null = VALID_STAGES.has(rawStage) ? (rawStage as StageKey) : null;
  const node = params.get("node");
  const rawInspector = params.get("inspector");
  const treeInspector =
    rawInspector === "evidence" || rawInspector === "history" ? rawInspector : null;
  const questRef = params.get("quest") || null;
  const rawEntry = params.get("entry") ?? "";
  const libraryEntry: LibraryEntryKey | null = VALID_LIBRARY_ENTRIES.has(rawEntry)
    ? (rawEntry as LibraryEntryKey)
    : null;
  const librarySearch = params.get("q") || null;

  let humanRequestKind: HumanRequestKind | "all" | null = null;
  if (panel in HUMAN_REQUEST_PANEL_TO_KIND) {
    humanRequestKind = HUMAN_REQUEST_PANEL_TO_KIND[panel];
  }

  let creationMode: "current" | "new" | null = null;
  if (panel === "create-quest") creationMode = "current";
  if (panel === "new-quest") creationMode = "new";

  let manualParentRef: string | null = null;
  if (panel === "create-question") {
    manualParentRef = node || "";
  }

  let nav: WorkbenchRoute["nav"] = "home";
  if (panel === "research-assets") {
    nav = "library";
  } else if (panel === "writing") {
    nav = "writing";
  } else if (
    panel === "question-tree" ||
    panel === "create-question" ||
    view === "questions" ||
    treeInspector !== null
  ) {
    nav = "tree";
  } else if (
    workspace !== null ||
    stage !== null ||
    companion !== null ||
    humanRequestKind !== null ||
    creationMode !== null ||
    panel === "settings"
  ) {
    nav = "overview";
  }

  return {
    nav,
    questRef,
    stage,
    treeNodeRef: node || null,
    treeInspector,
    manualParentRef,
    humanRequestKind,
    creationMode,
    companionFocused: companion === "1" || companion === "true",
    settingsOpen: panel === "settings",
    settingsTab: "runtime",
    libraryEntry,
    librarySearch,
  };
}

export function buildSearchFromRoute(route: WorkbenchRoute): string {
  const params = new URLSearchParams();
  if (route.nav === "overview") {
    params.set("workspace", "1");
    if (route.stage) params.set("stage", route.stage);
  } else if (route.nav === "tree") {
    params.set("variant", "A");
    params.set("view", "questions");
    if (route.manualParentRef !== null) {
      params.set("panel", "create-question");
      if (route.manualParentRef) params.set("node", route.manualParentRef);
    } else {
      params.set("panel", "question-tree");
      if (route.treeNodeRef) params.set("node", route.treeNodeRef);
      if (route.treeInspector) params.set("inspector", route.treeInspector);
    }
  } else if (route.nav === "library") {
    params.set("workspace", "1");
    params.set("panel", "research-assets");
    if (route.libraryEntry) params.set("entry", route.libraryEntry);
    if (route.librarySearch) params.set("q", route.librarySearch);
  } else if (route.nav === "writing") {
    params.set("workspace", "1");
    params.set("panel", "writing");
  }

  if (route.questRef) {
    params.set("quest", route.questRef);
  }
  if (route.companionFocused && route.nav !== "home" && route.nav !== "writing") {
    params.set("companion", "1");
  }
  if (route.creationMode === "current") {
    params.set("panel", "create-quest");
  } else if (route.creationMode === "new") {
    params.set("panel", "new-quest");
  } else if (route.humanRequestKind) {
    params.set("panel", HUMAN_REQUEST_KIND_TO_PANEL[route.humanRequestKind]);
  } else if (route.settingsOpen && route.nav !== "library" && route.nav !== "writing" && route.nav !== "tree") {
    params.set("panel", "settings");
  }

  const query = params.toString();
  return query ? `/?${query}` : "/";
}

export function syncRouteToHistory(route: WorkbenchRoute, mode: "push" | "replace" = "replace"): void {
  const target = buildSearchFromRoute(route);
  const current = `${window.location.pathname}${window.location.search}`;
  if (current === target) return;
  if (mode === "push") {
    window.history.pushState(null, "", target);
  } else {
    window.history.replaceState(null, "", target);
  }
}
