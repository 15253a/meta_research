import { useWorkMaterialDraft, WorkMaterialFields, WorkMaterialReferences } from "./WorkMaterialForm";
import { questMaterialReceiver, setWorkMaterialVisibility } from "./workMaterialApi";
import { submitDirectGuidance } from "./guidanceApi";
import { useEffect, useRef, useState } from "react";
import {
  fetchResearchContent, fetchResearchLibrary, readResearchRef, researchContentDownloadUrl, withReaderEntryPath,
  type GuidanceStrength, type ResearchContentPage, type ResearchContentReader, type ResearchLibraryEntry,
  type ResearchLibraryItem, type ResearchLibraryPage,
} from "./api";
import { useOutputLanguage } from "./OutputLanguage";

const entries: ResearchLibraryEntry[] = ["questions", "baselines", "datasets", "literature", "human", "environments"];
const labels = {
  zh: ["研究问题", "研究方法", "数据集", "文献", "人类输入", "环境与资源"],
  en: ["Questions", "Methods", "Datasets", "Literature", "Human input", "Environments"],
};
const purposes: Record<ResearchLibraryEntry, { zh: string; en: string }> = {
  questions: { zh: "查看研究问题、已做工作、当前认识、未解决事项与后续方向。", en: "Review research questions, completed work, current understanding, open issues, and next directions." },
  baselines: { zh: "沿方法、变体和真实实施，复用具体研究工作的过程、输入与结果。", en: "Follow methods, variants, and actual runs to reuse research processes, inputs, and results." },
  datasets: { zh: "查找已有或研究中产生的数据资源，按精确内容版本读取。", en: "Find existing data and data produced by research, with exact content versions." },
  literature: { zh: "复用文献原文及不同研究问题中有价值的阅读认识。", en: "Reuse literature and valuable reading insights from different research questions." },
  human: { zh: "查看协作请求、尝试、答复、主动指导和采用背景，复用人类协作经验。", en: "Review requests, attempts, responses, proactive guidance, and adoption context to reuse human collaboration experience." },
  environments: { zh: "查找交互与仿真环境、计算运行环境，以及已有设备、设施和场地；查看来源与已知使用条件。", en: "Find interaction, simulation, and computing environments, along with existing equipment, facilities, and sites; review their sources and known conditions for use." },
};
function text(value: unknown): string { return typeof value === "string" ? value : ""; }
function itemName(item: ResearchLibraryItem, fallback: string): string {
  return text(item.name) || text(item.label) || text(item.title) || text(item.display_name) || text(item.version_label) || fallback;
}
function numericCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

export type DirectoryBreadcrumb = { label: string; entryPath: string | null; isCurrent: boolean };

export function buildDirectoryBreadcrumbs(rootLabel: string, currentEntryPath: string | null | undefined): DirectoryBreadcrumb[] {
  const normalized = typeof currentEntryPath === "string" ? currentEntryPath.replace(/^\/+|\/+$/g, "") : "";
  const segments = normalized ? normalized.split("/").filter(Boolean) : [];
  const crumbs: DirectoryBreadcrumb[] = [
    { label: rootLabel || "根目录", entryPath: null, isCurrent: segments.length === 0 },
  ];
  let acc = "";
  for (let i = 0; i < segments.length; i += 1) {
    acc = acc ? `${acc}/${segments[i]}` : segments[i];
    crumbs.push({ label: segments[i], entryPath: acc, isCurrent: i === segments.length - 1 });
  }
  return crumbs;
}

export function formatByteSize(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function describeSummarySource(source: string | null | undefined, language: "zh" | "en"): string {
  if (source === "reasoning") return language === "zh" ? "摘要来源：研究判断" : "Source: Research synthesis";
  if (source === "objective") return language === "zh" ? "摘要来源：问题目标" : "Source: Question objective";
  return "";
}

export function describeCustody(custody: string | null | undefined, language: "zh" | "en"): string {
  if (custody === "linked_local") return language === "zh" ? "本地外链目录（linked_local）" : "Linked local directory (linked_local)";
  if (custody === "managed") return language === "zh" ? "受管只读副本（managed）" : "Managed read-only copy (managed)";
  return custody ? String(custody) : "";
}

export function describeAccessPathOmittedReason(reason: string | null | undefined, language: "zh" | "en"): string {
  if (!reason) return "";
  if (reason === "subtree_exceeds_limit") {
    return language === "zh"
      ? "当前目录体量超过整目录直接挂载上限，未展开整目录本地路径；请点入下方子目录查看并读取所需文件。"
      : "This directory exceeds the direct mount limit, so its root local path is omitted; drill into a subdirectory to inspect files.";
  }
  return language === "zh"
    ? `当前未直接展开整目录本地路径（${reason}），可继续点入子目录浏览。`
    : `Local root path omitted (${reason}); drill into subdirectories to inspect files.`;
}

function stripReaderEntryPath(reader: ResearchContentReader): ResearchContentReader {
  if ("arguments" in reader && reader.arguments && typeof reader.arguments === "object") {
    const rest = { ...reader.arguments };
    delete rest.entry_path;
    return { operation_id: reader.operation_id, arguments: rest };
  }
  const rest = { ...(reader as Record<string, unknown>) };
  delete rest.entry_path;
  return rest as ResearchContentReader;
}

function readerBaseSignature(reader: ResearchContentReader | null | undefined): string {
  const fields = readResearchRef(reader);
  return JSON.stringify([fields.source_ref ?? "", fields.version_ref ?? "", fields.selection_path ?? ""]);
}

export function ResearchLibrary({ questRef, questionRef, refreshRevision = 0 }: { questRef: string | null; questionRef: string | null; refreshRevision?: number }) {
  const { language } = useOutputLanguage();
  const t = (zh: string, en: string) => language === "zh" ? zh : en;
  const [entry, setEntry] = useState<ResearchLibraryEntry>("questions");
  const [queries, setQueries] = useState<Record<string, string>>({});
  const [queryDraft, setQueryDraft] = useState("");
  const [offsets, setOffsets] = useState<Record<string, number[]>>({});
  const [scopes, setScopes] = useState<Record<string, { name: string; filters: Record<string, string> }[]>>({});
  const [bodyMeta, setBodyMeta] = useState<ResearchContentPage | null>(null);
  const [page, setPage] = useState<ResearchLibraryPage | null>(null);
  const [requestBusy, setRequestBusy] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const requestPage = useRef<AbortController | null>(null);
  const [guidanceBusy, setGuidanceBusy] = useState(false);
  const [guidanceError, setGuidanceError] = useState<string | null>(null);
  const guidancePage = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [softRefreshing, setSoftRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<{ name: string; reader: ResearchContentReader } | null>(null);
  const [readerRoot, setReaderRoot] = useState<{ name: string; reader: ResearchContentReader } | null>(null);
  const [body, setBody] = useState("");
  const [bodyNext, setBodyNext] = useState<number | null>(null);
  const [bodyBusy, setBodyBusy] = useState(false);
  const [bodyError, setBodyError] = useState<string | null>(null);
  const bodyRequest = useRef<AbortController | null>(null);
  const [guidance, setGuidance] = useState("");
  const [guidanceStrength, setGuidanceStrength] = useState<GuidanceStrength>(3);
  const [questionScope, setQuestionScope] = useState(false);
  const [hideNewFromAgents, setHideNewFromAgents] = useState(false);
  const materials = useWorkMaterialDraft(`input:${questRef ?? "none"}`, questMaterialReceiver(questRef ?? ""));
  const [inputBusy, setInputBusy] = useState(false);
  const inputBusyRef = useRef(false);
  const [inputSaved, setInputSaved] = useState(false);
  const [inputError, setInputError] = useState<string | null>(null);
  const [visibilityBusyRef, setVisibilityBusyRef] = useState<string | null>(null);
  const [visibilityError, setVisibilityError] = useState<string | null>(null);
  const history = offsets[entry] ?? [0];
  const offset = history[history.length - 1];
  const pageNext = page?.next_offset ?? null;
  const query = queries[entry] ?? "";
  const scope = scopes[entry] ?? [];
  const filters = scope[scope.length - 1]?.filters;
  const queryRevisions = useRef(new Map<string, string>());
  const lastHardScopeRef = useRef<string | null>(null);
  const lastLocalRevisionRef = useRef(revision);
  const listVersionRef = useRef(0);
  const humanExpandedRef = useRef(false);
  const originalHeadingRef = useRef<HTMLHeadingElement>(null);
  function expand(name: string, filters: Record<string, string>) {
    setScopes(value => ({ ...value, [entry]: [...scope, { name, filters }] }));
    setOffsets(value => ({ ...value, [entry]: [0] }));
  }
  useEffect(() => {
    const hardScopeKey = JSON.stringify([entry, questRef, query, offset, filters]);
    const isHardChange = lastHardScopeRef.current !== hardScopeKey;
    const isLocalRevisionChange = lastLocalRevisionRef.current !== revision;
    lastHardScopeRef.current = hardScopeKey;
    lastLocalRevisionRef.current = revision;
    // Preserve already-expanded human pagination against background snapshot refresh ticks.
    if (!isHardChange && !isLocalRevisionChange && entry === "human" && humanExpandedRef.current) {
      return;
    }
    listVersionRef.current += 1;
    requestPage.current?.abort();
    guidancePage.current?.abort();
    setRequestBusy(false);
    setGuidanceBusy(false);
    if (isHardChange || isLocalRevisionChange) {
      humanExpandedRef.current = false;
    }
    if (isHardChange) {
      setPage(null); setSelected(null); setReaderRoot(null); setBody(""); setBodyMeta(null); bodyRequest.current?.abort(); setRequestError(null); setGuidanceError(null);
    }
    if (!questRef) return;
    const controller = new AbortController();
    const expectedVersion = listVersionRef.current;
    if (isHardChange) setBusy(true); else setSoftRefreshing(true);
    setError(null);
    const queryKey = JSON.stringify([entry, questRef, query, filters]);
    const queryRevision = offset ? queryRevisions.current.get(queryKey) : undefined;
    fetchResearchLibrary(entry, questRef, query, offset, controller.signal,
      { ...filters, ...(queryRevision ? { query_revision: queryRevision } : {}) }).then(value => {
      if (!Array.isArray(value.items)) throw new Error("research_library_response_invalid");
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        if (value.query_revision) queryRevisions.current.set(queryKey, value.query_revision);
        setPage(value);
      }
    }).catch(caught => {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setError(String(caught instanceof Error ? caught.message : caught));
      }
    }).finally(() => {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setBusy(false); setSoftRefreshing(false);
      }
    });
    return () => controller.abort();
  }, [entry, questRef, query, offset, revision, refreshRevision, filters]);
  useEffect(() => () => { bodyRequest.current?.abort(); requestPage.current?.abort(); guidancePage.current?.abort(); }, []);
  async function moreGuidance() {
    if (!questRef || page?.guidance_next_offset == null || !page.guidance_query_revision) return;
    guidancePage.current?.abort();
    const controller = new AbortController(); guidancePage.current = controller;
    const expectedVersion = listVersionRef.current;
    setGuidanceBusy(true); setGuidanceError(null);
    try {
      const next = await fetchResearchLibrary("human", questRef, query, 0, controller.signal, {
        guidance_offset: String(page.guidance_next_offset), guidance_query_revision: page.guidance_query_revision,
      });
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        humanExpandedRef.current = true;
        setPage(prior => prior ? { ...prior, items: [...prior.items, ...next.items], guidance_next_offset: next.guidance_next_offset, guidance_query_revision: next.guidance_query_revision } : prior);
      }
    } catch (caught) {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setGuidanceError(String(caught instanceof Error ? caught.message : caught));
      }
    } finally {
      if (guidancePage.current === controller) setGuidanceBusy(false);
    }
  }
  async function moreRequests() {
    if (!questRef || !page?.request_next_cursor) return;
    requestPage.current?.abort();
    const controller = new AbortController(); requestPage.current = controller;
    const expectedVersion = listVersionRef.current;
    setRequestBusy(true); setRequestError(null);
    try {
      const next = await fetchResearchLibrary("human", questRef, query, 0, controller.signal, { request_cursor: page.request_next_cursor });
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        humanExpandedRef.current = true;
        setPage(prior => prior ? { ...prior, items: [...prior.items, ...next.items], request_next_cursor: next.request_next_cursor } : prior);
      }
    } catch (caught) {
      if (!controller.signal.aborted && listVersionRef.current === expectedVersion) {
        setRequestError(String(caught instanceof Error ? caught.message : caught));
      }
    } finally {
      if (requestPage.current === controller) setRequestBusy(false);
    }
  }
  async function read(reader: ResearchContentReader, name: string, next = 0) {
    if (!questRef) return;
    bodyRequest.current?.abort();
    const controller = new AbortController(); bodyRequest.current = controller;
    setBodyBusy(true); setBodyError(null);
    if (next === 0) {
      setSelected({ name, reader });
      setReaderRoot(prior => {
        if (prior && readerBaseSignature(prior.reader) === readerBaseSignature(reader)) {
          return prior;
        }
        return { name, reader: stripReaderEntryPath(reader) };
      });
      setBody(""); setBodyNext(null); setBodyMeta(null);
    }
    try {
      const value = await fetchResearchContent(questRef, reader, next, controller.signal);
      if (controller.signal.aborted) return;
      const part = text(value.text) || text(value.content);
      setBody(prior => next === 0 ? part : prior + part);
      setBodyNext(value.complete === true ? null : value.next_offset ?? null);
      setBodyMeta(prior => (value.kind === "directory" || value.kind === "selections") && next > 0
        ? { ...value, items: [...(Array.isArray(prior?.items) ? prior.items : []), ...(Array.isArray(value.items) ? value.items : [])] }
        : value);
      if (!part && value.text !== null && value.kind !== "directory" && value.kind !== "selections" && value.complete !== true) setBodyError(text(value.status) || "content_unavailable");
    } catch (caught) {
      if (!controller.signal.aborted) setBodyError(String(caught instanceof Error ? caught.message : caught));
    } finally { if (!controller.signal.aborted) setBodyBusy(false); }
  }
  async function saveInput() {
    if (!questRef || inputBusyRef.current || (!guidance.trim() && !materials.hasMaterials)) return;
    inputBusyRef.current = true;
    setInputBusy(true); setInputError(null); setInputSaved(false);
    try {
      const workMaterials = materials.materialCommand(hideNewFromAgents ? { visibleToAgents: false } : undefined);
      await submitDirectGuidance({
        scope_ref: `quest:${questRef}`,
        text: guidance.trim() || workMaterials?.description || "补充研究材料",
        strength: guidanceStrength,
        semantic_scope: questionScope && questionRef
          ? { kind: "question", quest_ref: questRef, question_ref: questionRef }
          : { kind: "quest", quest_ref: questRef },
        work_materials: workMaterials,
      });
      materials.clear();
      setGuidance(""); setHideNewFromAgents(false); setInputSaved(true); setRevision(value => value + 1);
    } catch (caught) { setInputError(String(caught instanceof Error ? caught.message : caught)); }
    finally { inputBusyRef.current = false; setInputBusy(false); }
  }
  async function toggleMaterialVisibility(referenceRef: string, visibleToAgents: boolean) {
    if (visibilityBusyRef === referenceRef) return;
    setVisibilityBusyRef(referenceRef);
    setVisibilityError(null);
    try {
      await setWorkMaterialVisibility(referenceRef, visibleToAgents);
      setRevision(value => value + 1);
    } catch (caught) {
      setVisibilityError(String(caught instanceof Error ? caught.message : caught));
    } finally {
      setVisibilityBusyRef(null);
    }
  }
  return <section className="research-library" aria-label={t("六大研究入口", "Research library")}>
    <div className="library-intro"><h3>{t("找到材料，继续研究", "Find material and continue research")}</h3>
      <p>{t("在当前研究项目内查看研究进展，发现可复用的方法、材料、指导与环境资源。", "Review research progress and discover reusable methods, material, guidance, and environments in this project.")}</p>
      <small>{t("语言设置用于新生成的内容；已保存的原文保持原貌。", "The language setting applies to new content. Saved originals remain unchanged.")}</small></div>
    {!questRef ? <p role="status">{t("先创建或选择研究项目，再浏览项目的研究积累。下方仍可保存资料。", "Create or select a research project to browse its knowledge. You can still save files below.")}</p> : <>
      <div className="library-tabs" role="tablist" aria-label={t("研究入口", "Research entries")}>
        {entries.map((key, index) => <button type="button" role="tab" id={`library-tab-${key}`} aria-controls="library-tabpanel" key={key} aria-selected={entry === key} onClick={() => { setEntry(key); setQueryDraft(queries[key] ?? ""); }}>{labels[language][index]}</button>)}
      </div>
      <div className="library-purpose-row">
        <p className="library-purpose">{purposes[entry][language]}</p>
        {softRefreshing ? <span className="library-sync-pill" role="status">{t("正在同步最新资料…", "Syncing latest…")}</span> : null}
      </div>
      <form className="library-search" onSubmit={event => { event.preventDefault(); setQueries(value => ({ ...value, [entry]: queryDraft.trim() })); setOffsets(value => ({ ...value, [entry]: [0] })); setScopes(value => ({ ...value, [entry]: [] })); setRevision(value => value + 1); }}>
        <input aria-label={t("查找研究材料", "Find research material")} value={queryDraft} onChange={event => setQueryDraft(event.target.value)} placeholder={t("输入问题、名称或研究线索", "A question, name, or research clue")} />
        <button disabled={busy} type="submit">{busy ? t("查找中…", "Searching…") : t("查找", "Search")}</button>
      </form>
      {scope.length ? <nav className="library-breadcrumb" aria-label={t("材料层级", "Material hierarchy")}><button type="button" onClick={() => { setScopes(value => ({ ...value, [entry]: scope.slice(0, -1) })); setOffsets(value => ({ ...value, [entry]: [0] })); }}>{t("返回上一级", "Back")}</button><span>{scope.map(value => value.name).join(" / ")}</span></nav> : null}
      {entry === "human" ? <form className="library-guidance" onSubmit={event => { event.preventDefault(); void saveInput(); }}>
        <h4>{t("发送指导与材料", "Send guidance and materials")}</h4>
        <p>{t("直接向研究下发指导与材料（可附文件或服务器路径，可选作用范围与力度 1–5）。普通聊天消息不会自动附加路径或进入这里。", "Send guidance and materials directly to research (with uploaded files or server paths, scope, and strength 1–5). Ordinary chat messages do not attach paths automatically.")}</p>
        <label>{t("研究指导", "Research guidance")}<textarea rows={3} value={guidance} onChange={event => { setGuidance(event.target.value); setInputSaved(false); }} /></label>
        <label>{t("指导力度", "Strength")}
          <select value={guidanceStrength} disabled={inputBusy} onChange={event => setGuidanceStrength(Number(event.target.value) as GuidanceStrength)}>
            <option value={1}>1 · {t("供参考", "Reference")}</option>
            <option value={2}>2 · {t("有所倾向", "Preference")}</option>
            <option value={3}>3 · {t("优先考虑", "Prioritize")}</option>
            <option value={4}>4 · {t("强烈要求", "Strong request")}</option>
            <option value={5}>5 · {t("按我设定", "Strict")}</option>
          </select>
        </label>
        {questionRef ? <label className="library-scope"><input type="checkbox" checked={questionScope} onChange={event => setQuestionScope(event.target.checked)} />{t("仅适用于当前问题", "Applies only to the current question")}</label> : null}
        <WorkMaterialFields draft={materials} disabled={inputBusy} allowUpload multiSelect showReceipts={false} />
        {materials.hasMaterials ? <label className="library-scope"><input type="checkbox" checked={hideNewFromAgents} onChange={event => setHideNewFromAgents(event.target.checked)} />{t("暂对研究隐藏新附材料（仅人类留存）", "Hide newly attached materials from agents initially")}</label> : null}
        <button disabled={inputBusy || materials.busy || !!materials.pending || (!guidance.trim() && !materials.hasMaterials)}>{inputBusy ? t("正在发送…", "Sending…") : t("确认并发送给研究", "Confirm and send to research")}</button>
        {inputSaved ? <p role="status">{t("已保存，后续研究可以发现这条指导与材料。", "Saved. Future research can discover this guidance and material.")}</p> : null}
        {inputError ? <div role="alert">{t("未能保存。请重试。", "Could not save. Please retry.")}<details><summary>{t("技术详情", "Technical details")}</summary><code>{inputError}</code></details></div> : null}
      </form> : null}
      {entry === "human" && Array.isArray(page?.work_materials) && page.work_materials.length > 0 ? <section className="library-work-materials" aria-label={t("已登记的工作材料", "Registered work materials")}>
        <h4>{t("工作材料可见性管理", "Work material visibility")}</h4>
        {visibilityError ? <div role="alert" className="library-inline-alert"><span>{t("未能更新材料可见性，请重试。", "Could not update material visibility. Please retry.")}</span><details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><code>{visibilityError}</code></details></div> : null}
        <WorkMaterialReferences
          receipts={page.work_materials.map(ref => ({ submission_ref: ref.submission_ref, receiver: ref.receiver, references: [ref] }))}
          onToggleVisibility={toggleMaterialVisibility}
        />
      </section> : null}
      <div id="library-tabpanel" role="tabpanel" aria-labelledby={`library-tab-${entry}`} className="library-columns">
        <div className="library-results" aria-busy={busy || softRefreshing}>
          {busy && !page ? <p className="library-status-note" role="status">{t("正在查找材料…", "Finding material…")}</p> : null}
          {error ? <div className="library-inline-alert" role="alert"><p>{t("暂时无法读取此入口。请重新查找。", "This entry could not be loaded. Please restart the search.")}</p><button type="button" onClick={() => { setOffsets(value => ({ ...value, [entry]: [0] })); setRevision(value => value + 1); }}>{t("重新查找", "Restart search")}</button><details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><code>{error}</code></details></div> : null}
          {entry === "questions" && readResearchRef(page?.creation_basis_reader).source_ref ? <p><button type="button" onClick={() => void read(page!.creation_basis_reader!, t("问题创建依据", "Question creation basis"))}>{t("阅读问题创建依据", "Read question creation basis")}</button></p> : null}
          {page?.counts && Object.keys(page.counts).length > 0 ? (
            <div className="library-drawer-counts tabular-nums" data-testid="library-drawer-counts">
              {typeof page.source_count === "number" ? <span>{t("来源", "Sources")} <b>{page.source_count}</b></span> : null}
              {typeof page.counts.selections === "number" ? <span>{t("选区", "Selections")} <b>{page.counts.selections}</b></span> : null}
              {typeof page.counts.references === "number" ? <span>{t("引用", "References")} <b>{page.counts.references}</b></span> : null}
              {typeof page.counts.derived === "number" ? <span>{t("派生", "Derived")} <b>{page.counts.derived}</b></span> : null}
            </div>
          ) : null}
          {page && page.items.length === 0 ? <p className="library-empty-note">{page.next_offset != null ? t("还有记录尚未查完，请继续翻页。", "More records remain to be checked. Continue to the next page.") : query ? t("没有找到匹配材料。试试其他线索或入口。", "No matching material. Try another clue or entry.") : t("此入口尚无已保存记录。", "No saved records in this entry yet.")}</p> : null}
          {page?.items.map((item, index) => {
            const isEnvironmentReference = entry === "environments" && Boolean(item.environment_reference_ref);
            const isDatasetReference = entry === "datasets" && Boolean(item.dataset_reference_ref);
            const isResourceReference = isEnvironmentReference || isDatasetReference;
            const isSelectionDrawerItem = Boolean(item.selection_ref);
            const name = item.treatment_ref ? humanLabel(text(item.root_kind), language) : itemName(item, isResourceReference ? t("研究采用记录", "Research use") : item.variant_ref ? t("方法变体", "Method variant") : t("研究记录", "Research record"));
            const reader = item.reader;
            const readerFields = readResearchRef(reader);
            const historyQuestionRef = readResearchRef(item.history_reader).question_ref;
            const creationBasisFields = readResearchRef(item.creation_basis_reader);
            const summarySourceLabel = entry === "questions" ? describeSummarySource(text(item.summary_source), language) : "";
            const srcCount = numericCount(item.source_count);
            const drvCount = numericCount(item.derived_count);
            const refCount = numericCount(item.reference_count);
            const hasRouteBCounts = (entry === "datasets" || entry === "environments") && !isResourceReference && !isSelectionDrawerItem
              && (srcCount !== null || drvCount !== null || refCount !== null);
            const itemCustodyLabel = describeCustody(text(item.custody), language);
            return <article className="library-card" key={text(item.ref) || text(item.question_ref) || text(item.paper_id) || String(index)}>
              <div className="library-card-head">
                <h4>{name}</h4>
                {summarySourceLabel ? <span className="library-badge" data-summary-source={text(item.summary_source)}>{summarySourceLabel}</span> : null}
                {itemCustodyLabel ? <span className="library-badge" data-custody={text(item.custody)}>{itemCustodyLabel}</span> : null}
              </div>
              {entry === "questions" && item.stage ? <p className="library-muted">{[humanLabel(text(item.stage), language), text(item.disposition) ? humanLabel(text(item.disposition), language) : ""].filter(Boolean).join(" · ")}</p> : null}
              {text(item.summary) ? <p>{text(item.summary)}</p> : null}
              {hasRouteBCounts ? (
                <div className="library-topology-counts tabular-nums" data-testid="library-route-b-counts">
                  {srcCount !== null ? <span className="library-count-pill">{t("来源", "Sources")} <b>{srcCount}</b></span> : null}
                  {drvCount !== null ? <span className="library-count-pill">{t("派生", "Derived")} <b>{drvCount}</b></span> : null}
                  {refCount !== null ? <span className="library-count-pill">{t("引用", "References")} <b>{refCount}</b></span> : null}
                </div>
              ) : null}
              {item.treatment_ref ? <p>{t("处理结果：", "Treatment: ")}{[text(item.disposition) ? humanLabel(text(item.disposition), language) : "", text(item.goal_impact) ? humanLabel(text(item.goal_impact), language) : ""].filter(Boolean).join(" · ")}</p> : null}
              {entry === "human" && item.request_ref && typeof item.response_count === "number" ? (
                item.response_count > 0
                  ? <button type="button" onClick={() => expand(name, { request_ref: item.request_ref! })}>{t("查看全部回复", "View all responses")} ({item.response_count})</button>
                  : <p className="library-muted">{t("尚无回复。", "No responses yet.")}</p>
              ) : null}
              {entry === "environments" ? <>
                {isEnvironmentReference ? <>
                  {text(item.purpose) || text(item.notes) ? <p>{text(item.purpose) || text(item.notes)}</p> : null}
                </> : text(item.source) ? <p><b>{t("位置与来源：", "Location and source: ")}</b>{text(item.source)}</p> : null}
                {!isEnvironmentReference && text(item.notes) ? <p>{text(item.notes)}</p> : null}
                {item.metadata && typeof item.metadata === "object" && Object.keys(item.metadata).length > 0 ? <details className="tech-details-fold"><summary>{t("能力与已知使用条件", "Capabilities and known conditions")}</summary><pre>{JSON.stringify(item.metadata, null, 2)}</pre></details> : null}
                {!isEnvironmentReference && !isSelectionDrawerItem && item.environment_ref ? <div className="library-drawers">
                  <button type="button" onClick={() => expand(`${name} · ${t("材料选区", "Selections")}`, { environment_ref: text(item.environment_ref), section: "selections" })}>{t("查看材料选区", "View selections")}</button>
                  <button type="button" onClick={() => expand(`${name} · ${t("用途与研究关联", "References")}`, { environment_ref: text(item.environment_ref), section: "references" })}>{t("查看用途与研究关联", "View references")}{refCount !== null ? ` (${refCount})` : ""}</button>
                  <button type="button" onClick={() => expand(`${name} · ${t("派生快照", "Derived")}`, { environment_ref: text(item.environment_ref), section: "derived" })}>{t("查看派生快照", "View derived")}{drvCount !== null ? ` (${drvCount})` : ""}</button>
                </div> : null}
              </> : null}
              {entry === "datasets" ? <>
                {isDatasetReference ? <>
                  {text(item.purpose) || text(item.notes) ? <p>{text(item.purpose) || text(item.notes)}</p> : null}
                </> : text(item.source) ? <p><b>{t("位置与来源：", "Location and source: ")}</b>{text(item.source)}</p> : null}
                {!isDatasetReference && text(item.notes) ? <p>{text(item.notes)}</p> : null}
                {item.metadata && typeof item.metadata === "object" && Object.keys(item.metadata).length > 0 ? <details className="tech-details-fold"><summary>{t("元数据与说明", "Metadata and notes")}</summary><pre>{JSON.stringify(item.metadata, null, 2)}</pre></details> : null}
                {!isDatasetReference && !isSelectionDrawerItem && item.dataset_ref ? <div className="library-drawers">
                  <button type="button" onClick={() => expand(`${name} · ${t("材料选区", "Selections")}`, { dataset_ref: text(item.dataset_ref), section: "selections" })}>{t("查看材料选区", "View selections")}</button>
                  <button type="button" onClick={() => expand(`${name} · ${t("用途与研究关联", "References")}`, { dataset_ref: text(item.dataset_ref), section: "references" })}>{t("查看用途与研究关联", "View references")}{refCount !== null ? ` (${refCount})` : ""}</button>
                  <button type="button" onClick={() => expand(`${name} · ${t("派生快照", "Derived")}`, { dataset_ref: text(item.dataset_ref), section: "derived" })}>{t("查看派生快照", "View derived")}{drvCount !== null ? ` (${drvCount})` : ""}</button>
                </div> : null}
              </> : null}
              {entry === "literature" && item.paper_id && !filters?.paper_id ? <div className="library-drawers">
                <button type="button" onClick={() => expand(`${name} · ${t("全文选区", "Selections")}`, { paper_id: text(item.paper_id), section: "selections" })}>{t("查看全文选区", "View selections")}</button>
                <button type="button" onClick={() => expand(`${name} · ${t("阅读判断", "Judgments")}`, { paper_id: text(item.paper_id), section: "judgments" })}>{t("查看阅读判断", "View judgments")}</button>
                <button type="button" onClick={() => expand(`${name} · ${t("阅读笔记", "Notes")}`, { paper_id: text(item.paper_id), section: "notes" })}>{t("查看阅读笔记", "View notes")}</button>
              </div> : null}
              <div className="library-card-actions">
                {entry === "baselines" && item.baseline_ref && !item.variant_ref ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref) })}>{t("查看方法变体", "View method variants")}</button> : null}
                {entry === "baselines" && item.variant_ref && item.baseline_ref && !item.variant_run_ref && !item.evaluation_ref && !Array.isArray(item.runs) ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref) })}>{t("查看实施与评价", "View runs and evaluations")}</button> : null}
                {entry === "baselines" && item.variant_run_ref && !Array.isArray(item.runs) ? <button type="button" onClick={() => expand(itemName(item, t("实施产物", "Run artifacts")), { formal_ref: text(item.variant_run_ref) })}>{t("查看实施产物", "View run artifacts")}</button> : null}
                {reader && readerFields.source_ref ? <button type="button" className="library-primary-action" onClick={() => void read(reader, name)}>{entry === "environments" ? t("阅读说明或材料", "Read documentation or material") : t("阅读原文", "Read original")}</button> : isResourceReference ? null : <p className="library-muted">{entry === "environments" ? t("展开上方抽屉查看材料选区、关联与派生；无数字材料时可参考位置与来源。", "Expand drawers above for selections, references, and derived snapshots; refer to location and source when no digital material is attached.") : t("展开上方入口或技术详情查看完整信息。", "Expand entries above or technical details for full records.")}</p>}
                {historyQuestionRef ? <button type="button" onClick={() => expand(name, { question_ref: historyQuestionRef })}>{t("阅读研究历史", "Read research history")}</button> : null}
                {creationBasisFields.source_ref ? <button type="button" onClick={() => void read(item.creation_basis_reader!, `${name} · ${t("创建依据", "Creation basis")}`)}>{t("阅读创建依据", "Read creation basis")}</button> : null}
              </div>
              {Array.isArray(item.readers) && item.readers.length > 1 ? <details className="tech-details-fold"><summary>{entry === "environments" ? t("此环境关联的所有材料", "All material for this environment") : t("此快照的所有材料", "All material in this snapshot")}</summary>{(item.readers as ResearchContentReader[]).map((value, idx) => {
                const subFields = readResearchRef(value);
                return <button key={idx} type="button" onClick={() => void read(value, subFields.selection_path ? `${name} · ${subFields.selection_path}` : name)}>{t("读取材料", "Read material")} {idx + 1}{subFields.selection_path ? ` (${subFields.selection_path})` : ""}</button>;
              })}</details> : null}
              {Array.isArray(item.runs) ? <section className="library-runs"><h5>{t("实际实施", "Runs")}</h5>{(item.runs as ResearchLibraryItem[]).map((run, idx) => {
                const runReaderFields = readResearchRef(run.reader);
                return <div key={idx}><b>{itemName(run, t("实施", "Run") + " " + (idx + 1))}</b>{text(run.summary) ? <p>{text(run.summary)}</p> : null}{run.reader && runReaderFields.source_ref ? <button type="button" onClick={() => void read(run.reader!, name)}>{t("阅读实施记录", "Read run")}</button> : runReaderFields.ref ? <button type="button" onClick={() => expand(itemName(run, t("实施产物", "Run artifacts")), { formal_ref: runReaderFields.ref! })}>{t("查看实施产物", "View run artifacts")}</button> : null}<details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><pre>{JSON.stringify(run, null, 2)}</pre></details></div>;
              })}{item.runs_next_offset != null ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref), section: "runs" })}>{t("查看全部实施", "View all runs")}</button> : null}</section> : null}
              {Array.isArray(item.evaluations) && item.evaluations.length > 0 ? <section className="library-runs"><h5>{t("研究评估", "Evaluations")}</h5>{(item.evaluations as ResearchLibraryItem[]).map((evaluation, idx) => <div key={idx}><b>{itemName(evaluation, t("评估", "Evaluation") + " " + (idx + 1))}</b>{text(evaluation.summary) ? <p>{text(evaluation.summary)}</p> : null}<details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><pre>{JSON.stringify(evaluation, null, 2)}</pre></details></div>)}{item.evaluations_next_offset != null ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref), section: "evaluations" })}>{t("查看全部评价", "View all evaluations")}</button> : null}</section> : null}
              <details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><pre>{JSON.stringify(item, null, 2)}</pre></details>
            </article>;
          })}
          {entry === "human" && page?.request_next_cursor ? <button type="button" disabled={requestBusy || busy} onClick={() => void moreRequests()}>{requestBusy ? t("正在读取回复…", "Reading responses…") : t("更多请求回复", "More request responses")}</button> : null}
          {entry === "human" && page?.guidance_next_offset != null ? <button type="button" disabled={guidanceBusy || busy} onClick={() => void moreGuidance()}>{guidanceBusy ? t("正在读取指导…", "Reading guidance…") : t("更多正式指导", "More formal guidance")}</button> : null}
          {guidanceError ? <div className="library-inline-alert" role="alert">{t("指导列表已变化或暂时不可读。请重新查找。", "The guidance list changed or is unavailable. Restart the search.")}<button type="button" onClick={() => { setOffsets(value => ({ ...value, [entry]: [0] })); setRevision(value => value + 1); }}>{t("重新查找", "Restart search")}</button><details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><code>{guidanceError}</code></details></div> : null}
          {requestError ? <div className="library-inline-alert" role="alert">{t("无法读取更多回复，请重试。", "Could not read more responses. Please retry.")}<details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><code>{requestError}</code></details></div> : null}
          <nav className="library-pagination" aria-label={t("结果分页", "Result pages")}>
            <button type="button" disabled={busy || history.length < 2} onClick={() => setOffsets(value => ({ ...value, [entry]: history.slice(0, -1) }))}>{t("上一页", "Previous")}</button>
            <button type="button" disabled={busy || pageNext == null} onClick={() => { if (pageNext != null) setOffsets(value => ({ ...value, [entry]: [...history, pageNext] })); }}>{t("下一页", "Next")}</button>
          </nav>
        </div>
        <section className="library-original" aria-live="polite">
          <h4 ref={originalHeadingRef} tabIndex={-1}>{selected?.name ?? t("精确原文", "Exact original")}</h4>
          {!selected ? <p className="library-muted">{t("选择一份材料，阅读保留的原始内容。", "Choose material to read its preserved content.")}</p> : (() => {
            const activeEntryPath = (typeof bodyMeta?.entry_path === "string" && bodyMeta.entry_path)
              ? bodyMeta.entry_path
              : readResearchRef(selected.reader).entry_path ?? null;
            const rootInfo = readerRoot ?? { name: selected.name, reader: stripReaderEntryPath(selected.reader) };
            const dirCrumbs = buildDirectoryBreadcrumbs(rootInfo.name, activeEntryPath);
            const parentCrumb = dirCrumbs.length > 1 ? dirCrumbs[dirCrumbs.length - 2] : null;
            const focusOriginalHeading = () => {
              requestAnimationFrame(() => originalHeadingRef.current?.focus({ preventScroll: true }));
            };
            const navigateToCrumb = (crumb: DirectoryBreadcrumb) => {
              const targetReader = crumb.entryPath
                ? withReaderEntryPath(rootInfo.reader, crumb.entryPath)
                : rootInfo.reader;
              void read(targetReader, crumb.entryPath ?? rootInfo.name, 0);
              focusOriginalHeading();
            };
            const custodyLabel = describeCustody(typeof bodyMeta?.custody === "string" ? bodyMeta.custody : null, language);
            const subtreeSizeLabel = typeof bodyMeta?.subtree_bytes === "number" ? formatByteSize(bodyMeta.subtree_bytes) : "";
            const totalBytesLabel = typeof bodyMeta?.total_bytes === "number" ? formatByteSize(bodyMeta.total_bytes) : "";
            const omittedReasonLabel = describeAccessPathOmittedReason(typeof bodyMeta?.access_path_omitted_reason === "string" ? bodyMeta.access_path_omitted_reason : null, language);
            const accessPath = typeof bodyMeta?.access_path === "string" && bodyMeta.access_path ? bodyMeta.access_path : null;
            return <>
              {dirCrumbs.length > 1 ? (
                <nav className="library-dir-breadcrumb" aria-label={t("目录层级", "Directory breadcrumb")} data-testid="library-dir-breadcrumb">
                  {parentCrumb ? (
                    <button type="button" className="library-dir-up" disabled={bodyBusy} onClick={() => navigateToCrumb(parentCrumb)}>
                      ← {t("返回上一级目录", "Up one level")}
                    </button>
                  ) : null}
                  <ol className="library-dir-crumb-list">
                    {dirCrumbs.map((crumb, idx) => (
                      <li key={crumb.entryPath ?? "__root__"}>
                        {idx > 0 ? <span className="library-dir-sep" aria-hidden="true">/</span> : null}
                        {crumb.isCurrent ? (
                          <span aria-current="location" className="library-dir-current">{crumb.label}</span>
                        ) : (
                          <button type="button" className="library-dir-crumb-btn" disabled={bodyBusy} onClick={() => navigateToCrumb(crumb)}>{crumb.label}</button>
                        )}
                      </li>
                    ))}
                  </ol>
                </nav>
              ) : null}
              {(custodyLabel || subtreeSizeLabel || totalBytesLabel || typeof bodyMeta?.total === "number" || accessPath || omittedReasonLabel) ? (
                <div className="library-meta-strip" data-testid="library-content-meta">
                  <div className="library-meta-pills tabular-nums">
                    {custodyLabel ? <span className="library-badge" data-custody={String(bodyMeta?.custody ?? "")}>{custodyLabel}</span> : null}
                    {subtreeSizeLabel ? <span className="library-meta-stat">{t("目录体量", "Subtree size")} <b>{subtreeSizeLabel}</b></span> : null}
                    {!subtreeSizeLabel && totalBytesLabel ? <span className="library-meta-stat">{t("文件大小", "File size")} <b>{totalBytesLabel}</b></span> : null}
                    {typeof bodyMeta?.total === "number" ? <span className="library-meta-stat">{t("当前层条目", "Items")} <b>{bodyMeta.total}</b></span> : null}
                  </div>
                  {accessPath ? <div className="library-access-path"><span>{t("本地只读路径", "Local read-only path")}</span><code>{accessPath}</code></div> : null}
                  {omittedReasonLabel ? <p className="library-omitted-note" role="note" data-testid="library-access-path-omitted">{omittedReasonLabel}</p> : null}
                </div>
              ) : null}
              {bodyMeta?.kind === "directory" ? <div className="library-directory-view">
                <p className="library-muted">{t("这是一个资料目录，选择文件或子目录继续读取。", "This material is a directory. Choose a file or subdirectory to read.")}</p>
                <ul className="library-dir-list">
                  {(Array.isArray(bodyMeta.items) ? bodyMeta.items as { path: string; kind?: string; size?: number; reader?: ResearchContentReader }[] : []).map(value => (
                    <li key={value.path} className="library-dir-row">
                      <button type="button" className="library-dir-item-btn" onClick={() => { void read(value.reader ?? withReaderEntryPath(selected.reader, value.path), value.path); focusOriginalHeading(); }}>
                        <span className="library-dir-item-kind" aria-hidden="true">{value.kind === "directory" ? "▸" : "·"}</span>
                        <span className="library-dir-item-name">{value.kind === "directory" ? `${value.path}/` : value.path}</span>
                      </button>
                      {typeof value.size === "number" ? <span className="library-dir-item-size tabular-nums">{formatByteSize(value.size)}</span> : null}
                    </li>
                  ))}
                </ul>
              </div> : null}
              {bodyMeta?.kind === "selections" ? <div><p className="library-muted">{t("此版本包含多个材料范围，选择一个范围读取原文。", "This version contains multiple selected scopes. Choose one to read.")}</p>{(Array.isArray(bodyMeta.items) ? bodyMeta.items as { selection_ref?: string; selection?: { path?: string | null }; reader?: ResearchContentReader }[] : []).map((entry, idx) => {
                const scopeLabel = entry.selection?.path || t("整个资产", "Entire asset");
                return readResearchRef(entry.reader).source_ref ? <p key={entry.selection_ref || `${scopeLabel}-${idx}`}><button type="button" onClick={() => void read(entry.reader!, `${selected.name} · ${scopeLabel}`)}>{scopeLabel}</button></p> : null;
              })}</div> : null}
              {bodyMeta?.text === null ? <div className="library-binary-box"><p>{t("这是二进制材料，不支持按文本展开，可原位读取只读路径或直接下载原件。", "This binary material cannot be expanded as text; read the read-only path in place or download the original.")}</p>{typeof bodyMeta.hint === "string" && bodyMeta.hint ? <p className="library-muted">{bodyMeta.hint}</p> : null}<a className="library-download-link" href={researchContentDownloadUrl(questRef, selected.reader, typeof bodyMeta.entry_path === "string" ? bodyMeta.entry_path : undefined)}>{t("下载原件", "Download original")}</a></div> : body ? <ReadableOriginal body={body} language={language} onTreatments={(constraintRef) => expand(selected.name, { constraint_ref: constraintRef })} /> : null}
              {!body && bodyMeta?.text !== null && bodyMeta?.complete === true && bodyMeta?.kind !== "directory" && bodyMeta?.kind !== "selections" ? <p className="library-muted">{t("此原文为空。", "This original is empty.")}</p> : null}
              {bodyBusy ? <p className="library-status-note" role="status">{t("正在读取…", "Reading…")}</p> : null}
              {bodyError ? <div className="library-inline-alert" role="alert"><p>{t("原文暂时不可读。已读内容保留，可重试。", "The original is temporarily unavailable. Previously read content is retained.")}</p><button type="button" onClick={() => void read(selected.reader, selected.name, bodyNext ?? 0)}>{t("重试读取", "Retry reading")}</button><details className="tech-details-fold"><summary>{t("技术详情", "Technical details")}</summary><code>{bodyError}</code></details></div> : null}
              {bodyNext != null ? <button type="button" disabled={bodyBusy} onClick={() => void read(selected.reader, selected.name, bodyNext)}>{bodyBusy ? t("正在读取…", "Reading…") : t("继续读取", "Read more")}</button> : null}
              <details className="tech-details-fold"><summary>{t("技术详情 · 精确引用", "Technical details · Exact reference")}</summary><pre>{JSON.stringify(selected.reader, null, 2)}</pre></details>
            </>;
          })()}
        </section>
      </div>
    </>}
  </section>;
}


function humanLabel(value: string, language: "zh" | "en"): string {
  const labels: Record<string, [string, string]> = {
    applied: ["已采纳", "Applied"], considered: ["已考虑", "Considered"], deferred: ["暂缓处理", "Deferred"],
    goal_alignment_pending: ["目标调整待处理", "Goal alignment pending"],
    none: ["未提出目标变化", "No goal change proposed"], undetermined: ["目标影响尚未确定", "Goal impact undetermined"],
    requires_evolution: ["提出目标演化", "Goal evolution proposed"],
    quest: ["整个研究项目", "This research project"], question: ["指定研究问题", "Selected question"],
    cycle: ["指定研究轮次", "Selected cycle"], target: ["指定研究工作", "Selected work"],
    active: ["有效", "Active"], withdrawn: ["已撤回", "Withdrawn"],
    idea: ["研究构想", "Research ideas"], plan: ["研究计划", "Research planning"],
    bundle: ["研究组织", "Research coordination"], reasoning: ["研究综合", "Research synthesis"],
    companion: ["研究助手", "Research assistant"],
    completed: ["已完成", "Completed"], skipped: ["已跳过", "Skipped"],
    requested: ["已请求（进行中）", "Requested (in progress)"],
    next_cycle: ["建议进入下一轮", "Propose next cycle"],
    complete_quest: ["建议结题确认", "Propose quest completion"],
    direct: ["直达路线", "Direct route"],
    deepfetch: ["文献深检索", "DeepFetch"],
  };
  return labels[value]?.[language === "zh" ? 0 : 1] ?? value;
}
function ReadableOriginal({ body, language, onTreatments }: { body: string; language: "zh" | "en"; onTreatments: (constraintRef: string) => void }) {
  let parsed: unknown;
  try { parsed = JSON.parse(body); } catch { return <pre className="library-prose">{body}</pre>; }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return <pre className="library-prose">{body}</pre>;
  const record = parsed as Record<string, unknown>;
  const t = (zh: string, en: string) => language === "zh" ? zh : en;
  const guidance = record.guidance && typeof record.guidance === "object" ? record.guidance as Record<string, unknown> : null;
  const isGuidance = record.meaning === "formally_submitted_guidance";
  const isTreatment = typeof record.disposition === "string" && Boolean(record.guide_ref);
  const scope = guidance?.semantic_scope && typeof guidance.semantic_scope === "object" ? guidance.semantic_scope as Record<string, unknown> : null;
  const binding = record.binding && typeof record.binding === "object" ? record.binding as Record<string, unknown> : null;
  const identity = binding?.identity && typeof binding.identity === "object" ? binding.identity as Record<string, unknown> : null;
  const incomplete = isGuidance ? !text(guidance?.text) || typeof record.treatment_count !== "number"
    : isTreatment && ["understanding", "reasons", "changes", "continuing_work", "goal_impact"].some(key => !text(record[key]));
  const fields: [string, string, string][] = [
    ["title","标题","Title"],["name","名称","Name"],["text","原文","Original"],["summary","摘要","Summary"],
    ["purpose","研究用途","Purpose"],["reading_summary","阅读摘要","Reading summary"],
    ["source","来源","Source"],["fulltext_status","全文状态","Full-text status"],
    ["record_ref","文献标识","Record ref"],["notes","备注","Notes"],
    ["note","说明","Note"],["body","正文","Body"],["markdown","正文","Body"],
    ["objective","核心目标","Objective"],["completion_criteria","完成标准","Completion criteria"],
    ["background","背景","Background"],["scope_and_constraints","范围与约束","Scope and constraints"],
    ["essence","核心判断","Core judgment"],["big_picture","全局理解","Big picture"],["reframing","认知重构","Reframing"],
    ["support_scope","证据支持范围","Supported scope"],
    ["obligation","求助事项","Request"],["business_purpose","研究背景","Research context"],
    ["understanding","对指导的理解","Understanding"],["reasons","处理理由","Reasons"],
    ["changes","研究变化","Research changes"],["continuing_work","后续工作","Continuing work"],
  ];
  const visible = fields.filter(([key]) => typeof record[key] === "string");
  const keyFindings = Array.isArray(record.key_findings) ? record.key_findings.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
  const cruxes = Array.isArray(record.cruxes) ? record.cruxes.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
  const questionImpacts = Array.isArray(record.question_impacts) ? record.question_impacts.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
  return <div>
    {incomplete ? <p role="alert">{t("记录缺少必要内容，无法确认完整的处理与影响。请重新读取或查看完整原文。", "Required content is missing. The complete treatment and impact cannot be confirmed. Read again or inspect the complete original.")}</p> : null}
    {isGuidance && guidance ? <section><h5>{t("正式指导原文", "Confirmed guidance")}</h5><pre className="library-prose">{text(guidance.text)}</pre>
      <p>{t("当前状态：", "Current status: ")}{humanLabel(text(record.status), language) || t("未记录", "Not recorded")}</p>
      <p>{t("约束力度：", "Strength: ")}{[t("供参考", "For reference"), t("有所倾向", "Some preference"), t("优先考虑", "Prioritize"), t("强烈要求", "Strong request"), t("按我设定", "Follow as specified")][Number(guidance.strength) - 1] ?? t("未记录", "Not recorded")}</p>
      <p>{t("作用范围：", "Scope: ")}{scope ? humanLabel(text(scope.kind), language) : t("原记录未单独指定，请查看完整原文。", "Not separately specified in this record; inspect the complete original.")}</p>
      {record.treatment_count === 0 ? <p>{t("尚无处理记录。", "No treatment recorded yet.")}</p> : typeof record.treatment_count === "number" && text(record.constraint_ref) ? <button onClick={() => onTreatments(text(record.constraint_ref))}>{t("查看处理记录", "View treatments")} ({record.treatment_count})</button> : null}
    </section> : null}
    {isTreatment ? <section><h5>{t("处理结果与目标影响", "Treatment and goal impact")}</h5><p>{humanLabel(text(record.disposition), language)}</p><p>{humanLabel(text(record.goal_impact), language)}</p>
      <p>{t("处理来源：", "Handled by: ")}{humanLabel(text(identity?.root_kind), language)}</p>
      {record.goal_impact === "requires_evolution" ? <p>{t("这是处理者提出的目标影响判断，不等于目标已修改。", "This is the handler’s assessment; it does not establish that the goal has changed.")}</p> : null}
    </section> : null}
    {visible.map(([key, zh, en]) => <section key={key}><h5>{language === "zh" ? zh : en}</h5><pre className="library-prose">{String(record[key])}</pre></section>)}
    {keyFindings.length ? <section><h5>{t("关键发现", "Key findings")}</h5><ul>{keyFindings.map((item, idx) => <li key={idx}><p className="library-prose">{text(item.statement)}</p>{Array.isArray(item.evidence_refs) && item.evidence_refs.length > 0 ? <small>{t("依据：", "Evidence: ")}{item.evidence_refs.map(String).join(" · ")}</small> : null}</li>)}</ul></section> : null}
    {cruxes.length ? <section><h5>{t("核心症结", "Cruxes")}</h5><ul>{cruxes.map((item, idx) => <li key={idx}>{text(item.problem) ? <b>{text(item.problem)}</b> : null}{text(item.why_critical) ? <p className="library-prose">{text(item.why_critical)}</p> : null}</li>)}</ul></section> : null}
    {questionImpacts.length ? <section><h5>{t("问题影响", "Question impacts")}</h5><ul>{questionImpacts.map((item, idx) => <li key={idx}>{text(item.question_ref) ? <b>{text(item.question_ref)}</b> : null}{text(item.statement) ? <p className="library-prose">{text(item.statement)}</p> : null}</li>)}</ul></section> : null}
    {!visible.length && !keyFindings.length && !cruxes.length && !questionImpacts.length && !isGuidance ? <p>{language === "zh" ? "此来源保留了结构化研究记录，展开完整原文查看。" : "This source preserves a structured research record. Expand the complete original to inspect it."}</p> : null}
    <details><summary>{language === "zh" ? "完整原文与技术字段" : "Complete original and technical fields"}</summary><pre>{body}</pre></details>
  </div>;
}
