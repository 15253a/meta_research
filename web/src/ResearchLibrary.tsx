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
  questions: { zh: "查看问题关系、已做工作、当前认识、未解决事项与后续方向。", en: "Review question relationships, completed work, current understanding, open issues, and next directions." },
  baselines: { zh: "沿方法、变体和真实实施，复用具体研究工作的过程、输入与结果。", en: "Follow methods, variants, and actual runs to reuse research processes, inputs, and results." },
  datasets: { zh: "查找已有或研究中产生的数据资源，按精确内容版本读取。", en: "Find existing data and data produced by research, with exact content versions." },
  literature: { zh: "复用文献原文及不同研究问题中有价值的阅读认识。", en: "Reuse literature and valuable reading insights from different research questions." },
  human: { zh: "查看协作请求、尝试、答复、主动指导和采用背景，复用人类协作经验。", en: "Review requests, attempts, responses, proactive guidance, and adoption context to reuse human collaboration experience." },
  environments: { zh: "查找交互与仿真环境、计算运行环境，以及已有设备、设施和场地；查看来源与已知使用条件。", en: "Find interaction, simulation, and computing environments, along with existing equipment, facilities, and sites; review their sources and known conditions for use." },
};
function text(value: unknown): string { return typeof value === "string" ? value : ""; }
function itemName(item: ResearchLibraryItem, fallback: string): string {
  return text(item.name) || text(item.title) || text(item.display_name) || text(item.version_label) || fallback;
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
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<{ name: string; reader: ResearchContentReader } | null>(null);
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
  const [inputSaved, setInputSaved] = useState(false);
  const [inputError, setInputError] = useState<string | null>(null);
  const [visibilityError, setVisibilityError] = useState<string | null>(null);
  const history = offsets[entry] ?? [0];
  const offset = history[history.length - 1];
  const pageNext = page?.next_offset ?? null;
  const query = queries[entry] ?? "";
  const scope = scopes[entry] ?? [];
  const filters = scope[scope.length - 1]?.filters;
  const queryRevisions = useRef(new Map<string, string>());
  function expand(name: string, filters: Record<string, string>) {
    setScopes(value => ({ ...value, [entry]: [...scope, { name, filters }] }));
    setOffsets(value => ({ ...value, [entry]: [0] }));
  }
  useEffect(() => {
    setPage(null); setSelected(null); setBody(""); setBodyMeta(null); bodyRequest.current?.abort(); requestPage.current?.abort(); guidancePage.current?.abort(); setRequestBusy(false); setRequestError(null); setGuidanceBusy(false); setGuidanceError(null);
    if (!questRef) return;
    const controller = new AbortController(); setBusy(true); setError(null);
    const queryKey = JSON.stringify([entry, questRef, query, filters]);
    const queryRevision = offset ? queryRevisions.current.get(queryKey) : undefined;
    fetchResearchLibrary(entry, questRef, query, offset, controller.signal,
      { ...filters, ...(queryRevision ? { query_revision: queryRevision } : {}) }).then(value => {
      if (!Array.isArray(value.items)) throw new Error("research_library_response_invalid");
      if (!controller.signal.aborted) {
        if (value.query_revision) queryRevisions.current.set(queryKey, value.query_revision);
        setPage(value);
      }
    }).catch(caught => {
      if (!controller.signal.aborted) setError(String(caught instanceof Error ? caught.message : caught));
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(false);
    });
    return () => controller.abort();
  }, [entry, questRef, query, offset, revision, filters]);
  useEffect(() => () => { bodyRequest.current?.abort(); requestPage.current?.abort(); guidancePage.current?.abort(); }, []);
  async function moreGuidance() {
    if (!questRef || page?.guidance_next_offset == null || !page.guidance_query_revision) return;
    guidancePage.current?.abort();
    const controller = new AbortController(); guidancePage.current = controller;
    setGuidanceBusy(true); setGuidanceError(null);
    try {
      const next = await fetchResearchLibrary("human", questRef, query, 0, controller.signal, {
        guidance_offset: String(page.guidance_next_offset), guidance_query_revision: page.guidance_query_revision,
      });
      if (!controller.signal.aborted) setPage(prior => prior ? { ...prior, items: [...prior.items, ...next.items], guidance_next_offset: next.guidance_next_offset, guidance_query_revision: next.guidance_query_revision } : prior);
    } catch (caught) {
      if (!controller.signal.aborted) setGuidanceError(String(caught instanceof Error ? caught.message : caught));
    } finally { if (!controller.signal.aborted) setGuidanceBusy(false); }
  }
  async function moreRequests() {
    if (!questRef || !page?.request_next_cursor) return;
    requestPage.current?.abort();
    const controller = new AbortController(); requestPage.current = controller;
    setRequestBusy(true); setRequestError(null);
    try {
      const next = await fetchResearchLibrary("human", questRef, query, 0, controller.signal, { request_cursor: page.request_next_cursor });
      if (!controller.signal.aborted) setPage(prior => prior ? { ...prior, items: [...prior.items, ...next.items], request_next_cursor: next.request_next_cursor } : prior);
    } catch (caught) {
      if (!controller.signal.aborted) setRequestError(String(caught instanceof Error ? caught.message : caught));
    } finally { if (!controller.signal.aborted) setRequestBusy(false); }
  }
  async function read(reader: ResearchContentReader, name: string, next = 0) {
    if (!questRef) return;
    bodyRequest.current?.abort();
    const controller = new AbortController(); bodyRequest.current = controller;
    setBodyBusy(true); setBodyError(null);
    if (next === 0) { setSelected({ name, reader }); setBody(""); setBodyNext(null); setBodyMeta(null); }
    try {
      const value = await fetchResearchContent(questRef, reader, next, controller.signal);
      if (controller.signal.aborted) return;
      if (next > 0 && bodyMeta?.content_hash && value.content_hash !== bodyMeta.content_hash) {
        setBodyNext(null);
        throw new Error("content_drifted");
      }
      const part = text(value.text) || text(value.content);
      setBody(prior => next === 0 ? part : prior + part);
      setBodyNext(value.complete === true ? null : value.next_offset ?? null);
      setBodyMeta(prior => (value.kind === "directory" || value.kind === "selections") && next > 0
        ? { ...value, items: [...(Array.isArray(prior?.items) ? prior.items : []), ...(Array.isArray(value.items) ? value.items : [])], entries: [...(Array.isArray(prior?.entries) ? prior.entries : []), ...(Array.isArray(value.entries) ? value.entries : [])] }
        : value);
      if (!part && value.text !== null && value.kind !== "directory" && value.kind !== "selections" && value.complete !== true) setBodyError(text(value.status) || "content_unavailable");
    } catch (caught) {
      if (!controller.signal.aborted) setBodyError(String(caught instanceof Error ? caught.message : caught));
    } finally { if (!controller.signal.aborted) setBodyBusy(false); }
  }
  async function saveInput() {
    if (!questRef || (!guidance.trim() && !materials.hasMaterials)) return;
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
    finally { setInputBusy(false); }
  }
  async function toggleMaterialVisibility(referenceRef: string, visibleToAgents: boolean) {
    setVisibilityError(null);
    try {
      await setWorkMaterialVisibility(referenceRef, visibleToAgents);
      setRevision(value => value + 1);
    } catch (caught) {
      setVisibilityError(String(caught instanceof Error ? caught.message : caught));
    }
  }
  return <section className="research-library" aria-label={t("六大研究入口", "Research library")}>
    <div className="library-intro"><h3>{t("找到材料，继续研究", "Find material and continue research")}</h3>
      <p>{t("在当前研究项目内查看研究进展，发现可复用的方法、材料、指导与环境资源。", "Review research progress and discover reusable methods, material, guidance, and environments in this project.")}</p>
      <small>{t("语言设置用于新生成的内容；已保存的原文保持原貌。", "The language setting applies to new content. Saved originals remain unchanged.")}</small></div>
    {!questRef ? <p role="status">{t("先创建或选择研究项目，再浏览项目的研究积累。下方仍可保存资料。", "Create or select a research project to browse its knowledge. You can still save files below.")}</p> : <>
      <div className="library-tabs" role="tablist" aria-label={t("研究入口", "Research entries")}>
        {entries.map((key, index) => <button type="button" role="tab" key={key} aria-selected={entry === key} onClick={() => { setEntry(key); setQueryDraft(queries[key] ?? ""); }}>{labels[language][index]}</button>)}
      </div>
      <p>{purposes[entry][language]}</p>
      <form className="library-search" onSubmit={event => { event.preventDefault(); setQueries(value => ({ ...value, [entry]: queryDraft.trim() })); setOffsets(value => ({ ...value, [entry]: [0] })); setScopes(value => ({ ...value, [entry]: [] })); setRevision(value => value + 1); }}>
        <input aria-label={t("查找研究材料", "Find research material")} value={queryDraft} onChange={event => setQueryDraft(event.target.value)} placeholder={t("输入问题、名称或研究线索", "A question, name, or research clue")} />
        <button disabled={busy} type="submit">{t("查找", "Search")}</button>
      </form>
      {scope.length ? <nav className="library-breadcrumb" aria-label={t("材料层级", "Material hierarchy")}><button onClick={() => { setScopes(value => ({ ...value, [entry]: scope.slice(0, -1) })); setOffsets(value => ({ ...value, [entry]: [0] })); }}>{t("返回上一级", "Back")}</button><span>{scope.map(value => value.name).join(" / ")}</span></nav> : null}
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
        {visibilityError ? <p role="alert">{visibilityError}</p> : null}
        <WorkMaterialReferences
          receipts={page.work_materials.map(ref => ({ submission_ref: ref.submission_ref, receiver: ref.receiver, references: [ref] }))}
          onToggleVisibility={toggleMaterialVisibility}
        />
      </section> : null}
      <div className="library-columns">
        <div className="library-results" aria-busy={busy}>
          {busy ? <p role="status">{t("正在查找材料…", "Finding material…")}</p> : null}
          {error ? <div role="alert"><p>{t("暂时无法读取此入口。请重新查找。", "This entry could not be loaded. Please restart the search.")}</p><button onClick={() => { setOffsets(value => ({ ...value, [entry]: [0] })); setRevision(value => value + 1); }}>{t("重新查找", "Restart search")}</button><details><summary>{t("技术详情", "Technical details")}</summary><code>{error}</code></details></div> : null}
          {entry === "questions" && readResearchRef(page?.creation_basis_reader).source_ref ? <p><button type="button" onClick={() => void read(page!.creation_basis_reader!, t("问题创建依据", "Question creation basis"))}>{t("阅读问题创建依据", "Read question creation basis")}</button></p> : null}
          {page && page.items.length === 0 ? <p>{page.next_offset != null ? t("还有记录尚未查完，请继续翻页。", "More records remain to be checked. Continue to the next page.") : query ? t("没有找到匹配材料。试试其他线索或入口。", "No matching material. Try another clue or entry.") : t("此入口尚无已保存记录。", "No saved records in this entry yet.")}</p> : null}
          {page?.items.map((item, index) => {
            const isEnvironmentReference = entry === "environments" && Boolean(item.environment_reference_ref);
            const isDatasetReference = entry === "datasets" && Boolean(item.dataset_reference_ref);
            const isResourceReference = isEnvironmentReference || isDatasetReference;
            const name = item.treatment_ref ? humanLabel(text(item.root_kind), language) : itemName(item, isResourceReference ? t("研究采用记录", "Research use") : item.variant_ref ? t("方法变体", "Method variant") : t("研究记录", "Research record"));
            const reader = item.reader;
            const readerFields = readResearchRef(reader);
            const historyQuestionRef = readResearchRef(item.history_reader).question_ref;
            const creationBasisFields = readResearchRef(item.creation_basis_reader);
            const judgments = Array.isArray(item.judgments) ? item.judgments as ResearchLibraryItem[] : [];
            return <article className="library-card" key={text(item.ref) || text(item.question_ref) || text(item.record_ref) || String(index)}>
              <h4>{name}</h4>
              {entry === "questions" && item.stage ? <p className="library-muted">{[humanLabel(text(item.stage), language), text(item.disposition) ? humanLabel(text(item.disposition), language) : ""].filter(Boolean).join(" · ")}</p> : null}
              {entry === "questions" && item.relation_kind ? <p className="library-muted">{humanLabel(text(item.relation_kind), language)} · {text(item.left_question_ref)} → {text(item.right_question_ref)}</p> : null}
              {text(item.summary) ? <p>{text(item.summary)}</p> : null}
              {item.treatment_ref ? <p>{t("处理结果：", "Treatment: ")}{[text(item.disposition) ? humanLabel(text(item.disposition), language) : "", text(item.goal_impact) ? humanLabel(text(item.goal_impact), language) : ""].filter(Boolean).join(" · ")}</p> : null}
              {entry === "human" && item.request_ref && typeof item.response_count === "number" ? (
                item.response_count > 0
                  ? <button type="button" onClick={() => expand(name, { request_ref: item.request_ref! })}>{t("查看全部回复", "View all responses")} ({item.response_count})</button>
                  : <p className="library-muted">{t("尚无回复。", "No responses yet.")}</p>
              ) : null}
              {entry === "environments" ? <>
                {isEnvironmentReference ? <>
                  <p><b>{t("研究问题：", "Question: ")}</b>{text(item.question_ref)}</p>
                  {text(item.research_ref) ? <p><b>{t("相关研究工作：", "Related research work: ")}</b>{text(item.research_ref)}</p> : null}
                </> : <p><b>{t("位置与来源：", "Location and source: ")}</b>{text(item.source)}</p>}
                {text(item.notes) ? <p>{text(item.notes)}</p> : null}
                {item.metadata && typeof item.metadata === "object" && Object.keys(item.metadata).length > 0 ? <details><summary>{t("能力与已知使用条件", "Capabilities and known conditions")}</summary><pre>{JSON.stringify(item.metadata, null, 2)}</pre></details> : null}
                {!isEnvironmentReference ? <button onClick={() => expand(name, { environment_ref: text(item.environment_ref) })}>{t("查看用途与研究关联", "View uses and related research")}</button> : null}
              </> : null}
              {entry === "datasets" ? <>
                {isDatasetReference ? <>
                  <p><b>{t("研究问题：", "Question: ")}</b>{text(item.question_ref)}</p>
                  {text(item.research_ref) ? <p><b>{t("相关研究工作：", "Related research work: ")}</b>{text(item.research_ref)}</p> : null}
                </> : text(item.source) ? <p><b>{t("位置与来源：", "Location and source: ")}</b>{text(item.source)}</p> : null}
                {text(item.notes) ? <p>{text(item.notes)}</p> : null}
                {item.metadata && typeof item.metadata === "object" && Object.keys(item.metadata).length > 0 ? <details><summary>{t("元数据与说明", "Metadata and notes")}</summary><pre>{JSON.stringify(item.metadata, null, 2)}</pre></details> : null}
                {!isDatasetReference && item.dataset_ref ? <button onClick={() => expand(name, { dataset_ref: text(item.dataset_ref) })}>{t("查看用途与研究关联", "View uses and related research")}</button> : null}
              </> : null}
              {entry === "baselines" && item.baseline_ref && !item.variant_ref ? <button onClick={() => expand(name, { baseline_ref: text(item.baseline_ref) })}>{t("查看方法变体", "View method variants")}</button> : null}
              {entry === "baselines" && item.variant_ref && item.baseline_ref && !item.variant_run_ref && !item.evaluation_ref && !Array.isArray(item.runs) ? <button onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref) })}>{t("查看实施与评价", "View runs and evaluations")}</button> : null}
              {entry === "baselines" && item.variant_run_ref && !Array.isArray(item.runs) ? <button type="button" onClick={() => expand(itemName(item, t("实施产物", "Run artifacts")), { formal_ref: text(item.variant_run_ref) })}>{t("查看实施产物", "View run artifacts")}</button> : null}
              {reader && readerFields.source_ref ? <button type="button" onClick={() => void read(reader, name)}>{entry === "environments" ? t("阅读说明或材料", "Read documentation or material") : t("阅读原文", "Read original")}</button> : isResourceReference ? null : <p className="library-muted">{entry === "environments" ? t("这是资源信息，未关联数字材料。可根据位置、来源与使用条件采用。", "This is resource information without attached digital material. Refer to its location, source, and conditions for use.") : t("展开详情查看快照与关联。", "Expand details for snapshots and relationships.")}</p>}
              {historyQuestionRef ? <button onClick={() => expand(name, { question_ref: historyQuestionRef })}>{t("阅读研究历史", "Read research history")}</button> : null}
              {entry === "questions" && item.question_ref && !item.stage && !item.relation_kind ? <button type="button" onClick={() => expand(name, { question_ref: text(item.question_ref), view: "relations" })}>{typeof item.relation_count === "number" && item.relation_count > 0 ? `${t("查看问题关系", "View question relations")} (${item.relation_count})` : t("查看问题关系", "View question relations")}</button> : null}
              {creationBasisFields.source_ref ? <button type="button" onClick={() => void read(item.creation_basis_reader!, `${name} · ${t("创建依据", "Creation basis")}`)}>{t("阅读创建依据", "Read creation basis")}</button> : null}
              {Array.isArray(item.readers) && item.readers.length > 1 ? <details><summary>{entry === "environments" ? t("此环境关联的所有材料", "All material for this environment") : t("此快照的所有材料", "All material in this snapshot")}</summary>{(item.readers as ResearchContentReader[]).map((value, idx) => {
                const subFields = readResearchRef(value);
                return <button key={idx} type="button" onClick={() => void read(value, subFields.selection_path ? `${name} · ${subFields.selection_path}` : name)}>{t("读取材料", "Read material")} {idx + 1}{subFields.selection_path ? ` (${subFields.selection_path})` : ""}</button>;
              })}</details> : null}
              {Array.isArray(item.runs) ? <section className="library-runs"><h5>{t("实际实施", "Runs")}</h5>{(item.runs as ResearchLibraryItem[]).map((run, idx) => {
                const runReaderFields = readResearchRef(run.reader);
                return <div key={idx}><b>{itemName(run, t("实施", "Run") + " " + (idx + 1))}</b>{text(run.summary) ? <p>{text(run.summary)}</p> : null}{run.reader && runReaderFields.source_ref ? <button onClick={() => void read(run.reader!, name)}>{t("阅读实施记录", "Read run")}</button> : runReaderFields.ref ? <button onClick={() => expand(itemName(run, t("实施产物", "Run artifacts")), { formal_ref: runReaderFields.ref! })}>{t("查看实施产物", "View run artifacts")}</button> : null}<details><summary>{t("实施与产物详情", "Run and artifact details")}</summary><pre>{JSON.stringify(run, null, 2)}</pre></details></div>;
              })}{item.runs_next_offset != null ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref), relation: "runs" })}>{t("查看全部实施", "View all runs")}</button> : null}</section> : null}
              {Array.isArray(item.evaluations) && item.evaluations.length > 0 ? <section className="library-runs"><h5>{t("研究评估", "Evaluations")}</h5>{(item.evaluations as ResearchLibraryItem[]).map((evaluation, idx) => <div key={idx}><b>{itemName(evaluation, t("评估", "Evaluation") + " " + (idx + 1))}</b>{text(evaluation.summary) ? <p>{text(evaluation.summary)}</p> : null}<details><summary>{t("评估详情", "Evaluation details")}</summary><pre>{JSON.stringify(evaluation, null, 2)}</pre></details></div>)}{item.evaluations_next_offset != null ? <button type="button" onClick={() => expand(name, { baseline_ref: text(item.baseline_ref), variant_ref: text(item.variant_ref), relation: "evaluations" })}>{t("查看全部评价", "View all evaluations")}</button> : null}</section> : null}
              {judgments.length ? <details><summary>{t("不同问题的阅读判断", "Readings for different questions")} ({judgments.length})</summary>{judgments.map((judgment, idx) => {
                const jReaderFields = readResearchRef(judgment.reader);
                return <div key={idx}><p>{text(judgment.summary) || text(judgment.purpose)}</p>{judgment.reader && jReaderFields.source_ref ? <button type="button" onClick={() => void read(judgment.reader!, name)}>{t("阅读完整判断", "Read full judgment")}</button> : null}{Array.isArray(judgment.readers) ? (judgment.readers as ResearchContentReader[]).map((noteReader, nIdx) => {
                  const noteFields = readResearchRef(noteReader);
                  return noteFields.source_ref ? <button key={nIdx} type="button" onClick={() => void read(noteReader, `${name} · ${t("阅读笔记", "Reading note")}`)}>{t("阅读笔记材料", "Read note material")}{judgment.readers && (judgment.readers as ResearchContentReader[]).length > 1 ? ` ${nIdx + 1}` : ""}</button> : null;
                }) : null}</div>;
              })}</details> : null}
              <details><summary>{isResourceReference ? t("用途与研究关联详情", "Use and research relationship details") : entry === "environments" ? t("资源与关联详情", "Resource and relationship details") : t("快照与关联详情", "Snapshot and relationship details")}</summary><pre>{JSON.stringify(item, null, 2)}</pre></details>
            </article>;
          })}
          {entry === "human" && page?.request_next_cursor ? <button disabled={requestBusy || busy} onClick={() => void moreRequests()}>{requestBusy ? t("正在读取回复…", "Reading responses…") : t("更多请求回复", "More request responses")}</button> : null}
          {entry === "human" && page?.guidance_next_offset != null ? <button disabled={guidanceBusy || busy} onClick={() => void moreGuidance()}>{guidanceBusy ? t("正在读取指导…", "Reading guidance…") : t("更多正式指导", "More formal guidance")}</button> : null}
          {guidanceError ? <div role="alert">{t("指导列表已变化或暂时不可读。请重新查找。", "The guidance list changed or is unavailable. Restart the search.")}<button onClick={() => { setOffsets(value => ({ ...value, [entry]: [0] })); setRevision(value => value + 1); }}>{t("重新查找", "Restart search")}</button><details><summary>{t("技术详情", "Technical details")}</summary><code>{guidanceError}</code></details></div> : null}
          {requestError ? <div role="alert">{t("无法读取更多回复，请重试。", "Could not read more responses. Please retry.")}<details><summary>{t("技术详情", "Technical details")}</summary><code>{requestError}</code></details></div> : null}
          <nav className="library-pagination" aria-label={t("结果分页", "Result pages")}>
            <button disabled={busy || history.length < 2} onClick={() => setOffsets(value => ({ ...value, [entry]: history.slice(0, -1) }))}>{t("上一页", "Previous")}</button>
            <button disabled={busy || pageNext == null} onClick={() => { if (pageNext != null) setOffsets(value => ({ ...value, [entry]: [...history, pageNext] })); }}>{t("下一页", "Next")}</button>
          </nav>
        </div>
        <section className="library-original" aria-live="polite">
          <h4>{selected?.name ?? t("精确原文", "Exact original")}</h4>
          {!selected ? <p className="library-muted">{t("选择一份材料，阅读保留的原始内容。", "Choose material to read its preserved content.")}</p> : <>
            {bodyMeta?.kind === "directory" ? <div><p>{t("这是一个资料目录，选择文件读取原文。", "This material is a directory. Choose a file to read.")}</p>{(Array.isArray(bodyMeta.entries) ? bodyMeta.entries as { path: string; size?: number; reader?: ResearchContentReader }[] : []).map(value => <p key={value.path}><button onClick={() => void read(value.reader ?? withReaderEntryPath(selected.reader, value.path), value.path)}>{value.path}</button></p>)}</div> : null}
            {bodyMeta?.kind === "selections" ? <div><p>{t("此版本包含多个材料范围，选择一个范围读取原文。", "This version contains multiple selected scopes. Choose one to read.")}</p>{(Array.isArray(bodyMeta.items) ? bodyMeta.items as { selection_ref?: string; selection?: { path?: string | null }; reader?: ResearchContentReader }[] : []).map((entry, idx) => {
              const scopeLabel = entry.selection?.path || t("整个资产", "Entire asset");
              return readResearchRef(entry.reader).source_ref ? <p key={entry.selection_ref || `${scopeLabel}-${idx}`}><button type="button" onClick={() => void read(entry.reader!, `${selected.name} · ${scopeLabel}`)}>{scopeLabel}</button></p> : null;
            })}</div> : null}
            {bodyMeta?.text === null ? <p>{t("这是二进制材料，不支持按文本展开，可原位读取只读路径或直接下载原件。", "This binary material cannot be expanded as text; read the read-only path in place or download the original.")}{typeof bodyMeta.hint === "string" && bodyMeta.hint ? <><br /><small>{bodyMeta.hint}</small></> : null}{typeof bodyMeta.access_path === "string" && bodyMeta.access_path ? <><br /><code>{bodyMeta.access_path}</code></> : null}<br /><a href={researchContentDownloadUrl(questRef, selected.reader, typeof bodyMeta.entry_path === "string" ? bodyMeta.entry_path : undefined)}>{t("下载原件", "Download original")}</a></p> : body ? <ReadableOriginal body={body} language={language} onTreatments={(constraintRef) => expand(selected.name, { constraint_ref: constraintRef })} /> : null}
            {!body && bodyMeta?.text !== null && bodyMeta?.complete === true && bodyMeta?.kind !== "directory" && bodyMeta?.kind !== "selections" ? <p>{t("此原文为空。", "This original is empty.")}</p> : null}
            {bodyBusy ? <p role="status">{t("正在读取…", "Reading…")}</p> : null}
            {bodyError ? <div role="alert"><p>{bodyError === "content_drifted" ? t("读取期间记录已变化。请从头重读，避免混合不同版本。", "This record changed while reading. Restart to avoid mixing versions.") : t("原文暂时不可读。已读内容保留，可重试。", "The original is temporarily unavailable. Previously read content is retained.")}</p><button onClick={() => void read(selected.reader, selected.name, bodyNext ?? 0)}>{t("重试读取", "Retry reading")}</button><details><summary>{t("技术详情", "Technical details")}</summary><code>{bodyError}</code></details></div> : null}
            {bodyNext != null ? <button disabled={bodyBusy} onClick={() => void read(selected.reader, selected.name, bodyNext)}>{t("继续读取", "Read more")}</button> : null}
            <details><summary>{t("精确引用", "Exact reference")}</summary><pre>{JSON.stringify(selected.reader, null, 2)}</pre></details>
          </>}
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
    related: ["相关", "Related"], overlaps: ["重叠", "Overlaps"], competes: ["竞争", "Competes"],
    depends_on: ["前置依赖", "Depends on"], subquestion_of: ["子问题", "Subquestion of"],
    refines: ["细化", "Refines"], supersedes: ["替代", "Supersedes"],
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
