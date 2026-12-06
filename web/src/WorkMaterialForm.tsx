import { useEffect, useId, useRef, useState } from "react";
import { ServerMaterialPicker } from "./ServerMaterialPicker";
import {
  deliverMaterialCommand, discardMaterialCommand, encodeUploadedFiles, fetchMaterialReceiver, pendingMaterialCommand,
  stageMaterialCommand, workMaterialErrorMessage, WorkMaterialError, fetchWorkMaterialReference,
  type MaterialReceiver, type PendingMaterialCommand, type ServerMaterialSelection,
  type WorkMaterialReceipt, type WorkMaterialReference, type WorkMaterialSubmission, type WorkMaterialUpload,
} from "./workMaterialApi";

const materialSelections = new Map<string, ServerMaterialSelection[]>();
const materialUploads = new Map<string, WorkMaterialUpload[]>();

function serializeReceiver(value: string | MaterialReceiver): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

export function useWorkMaterialDraft(scope: string, receiverOrPath: string | MaterialReceiver) {
  const receiverKey = serializeReceiver(receiverOrPath);
  const staticReceiver = typeof receiverOrPath === "string" ? null : receiverOrPath;
  const [selections, setSelections] = useState<ServerMaterialSelection[]>([]);
  const [uploads, setUploads] = useState<WorkMaterialUpload[]>([]);
  const [receiver, setReceiver] = useState<MaterialReceiver | null>(staticReceiver);
  const [pending, setPending] = useState<PendingMaterialCommand | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [receipts, setReceipts] = useState<WorkMaterialReceipt[]>([]);
  const generation = useRef(0);
  const inFlight = useRef(false);
  const activeScope = useRef(scope);
  activeScope.current = scope;
  const selection = selections[0] ?? null;

  useEffect(() => {
    let active = true;
    generation.current += 1;
    const savedSelections = materialSelections.get(scope) ?? [];
    const savedUploads = materialUploads.get(scope) ?? [];
    setSelections(savedSelections); setUploads(savedUploads);
    setReceiver(staticReceiver); setPending(null);
    setError(null); setErrorCode(null); setErrorStatus(null); setReceipts([]); setBusy(true);
    void pendingMaterialCommand(scope).then(value => { if (active) setPending(value); }).catch(caught => {
      if (active) { setError(workMaterialErrorMessage(caught)); setErrorCode(caught instanceof WorkMaterialError ? caught.code : "material_pending_invalid"); }
    }).finally(() => { if (active) setBusy(false); });
    if (savedSelections.length && typeof receiverOrPath === "string") void ensureReceiver();
    return () => { active = false; };
  }, [scope, receiverKey]);

  async function ensureReceiver() {
    if (typeof receiverOrPath !== "string") {
      setReceiver(receiverOrPath);
      return;
    }
    const requestGeneration = ++generation.current;
    setBusy(true);
    try {
      const exact = await fetchMaterialReceiver(receiverOrPath);
      if (requestGeneration === generation.current) setReceiver(exact);
    } catch (caught) {
      if (requestGeneration === generation.current) setError(workMaterialErrorMessage(caught));
    } finally {
      if (requestGeneration === generation.current) setBusy(false);
    }
  }

  async function select(value: ServerMaterialSelection | null) {
    const next = value ? [value] : [];
    if (next.length) materialSelections.set(scope, next); else materialSelections.delete(scope);
    setSelections(next); setError(null); setErrorCode(null); setErrorStatus(null);
    if (!next.length) {
      setReceiver(staticReceiver);
      return;
    }
    await ensureReceiver();
  }

  async function addSelection(value: ServerMaterialSelection) {
    const existing = materialSelections.get(scope) ?? [];
    const duplicate = existing.some(item => item.kind === value.kind && item.absolute_path === value.absolute_path);
    const next = duplicate ? existing : [...existing, value];
    materialSelections.set(scope, next);
    setSelections(next); setError(null); setErrorCode(null); setErrorStatus(null);
    await ensureReceiver();
  }

  function removeSelection(index: number) {
    const existing = materialSelections.get(scope) ?? [];
    const next = existing.filter((_, idx) => idx !== index);
    if (next.length) materialSelections.set(scope, next); else materialSelections.delete(scope);
    setSelections(next);
    if (!next.length && typeof receiverOrPath === "string") setReceiver(null);
  }

  async function addFiles(files: FileList | File[]) {
    if (!files || files.length === 0) return;
    setError(null); setErrorCode(null);
    try {
      const encoded = await encodeUploadedFiles(files);
      const next = [...(materialUploads.get(scope) ?? []), ...encoded];
      materialUploads.set(scope, next);
      setUploads(next);
      if (staticReceiver) setReceiver(staticReceiver);
      else if (!receiver) await ensureReceiver();
    } catch (caught) {
      setError(workMaterialErrorMessage(caught));
    }
  }

  function removeUpload(index: number) {
    const next = (materialUploads.get(scope) ?? []).filter((_, idx) => idx !== index);
    if (next.length) materialUploads.set(scope, next); else materialUploads.delete(scope);
    setUploads(next);
  }

  function clear() {
    materialSelections.delete(scope);
    materialUploads.delete(scope);
    setSelections([]);
    setUploads([]);
    setReceiver(staticReceiver);
    setError(null);
    setErrorCode(null);
    setErrorStatus(null);
  }

  function materialCommand(options?: { visibleToAgents?: boolean }): WorkMaterialSubmission | null {
    if (!selections.length && !uploads.length) return null;
    const targetReceiver = receiver ?? staticReceiver;
    if (!targetReceiver) throw new WorkMaterialError("material_receiver_unavailable");
    const description = selections[0]?.description
      || uploads.map(item => item.relative_path).join(", ")
      || "";
    return {
      receiver: targetReceiver,
      selections,
      ...(uploads.length ? { uploads } : {}),
      ...(options?.visibleToAgents === false ? { visible_to_agents: false } : {}),
      description,
    };
  }

  async function deliver(command: PendingMaterialCommand) {
    if (inFlight.current) return null;
    inFlight.current = true; setBusy(true); setError(null); setErrorCode(null); setErrorStatus(null);
    try {
      const result = await deliverMaterialCommand(command);
      if (activeScope.current === command.scope) {
        materialSelections.delete(command.scope);
        materialUploads.delete(command.scope);
        setPending(null); setSelections([]); setUploads([]); setReceiver(staticReceiver);
        const saved = Array.isArray(result.work_materials) ? result.work_materials as WorkMaterialReceipt[]
          : Array.isArray(result.references) ? [result as unknown as WorkMaterialReceipt] : [];
        setReceipts(saved);
      }
      return result;
    } catch (caught) {
      if (activeScope.current === command.scope) {
        setError(workMaterialErrorMessage(caught));
        setErrorCode(caught instanceof WorkMaterialError ? caught.code : null);
        setErrorStatus(caught instanceof WorkMaterialError ? caught.httpStatus ?? null : null);
      }
      return null;
    } finally { inFlight.current = false; if (activeScope.current === command.scope) setBusy(false); }
  }

  async function submit(path: string, body: Record<string, unknown>) {
    try {
      const command = await stageMaterialCommand(scope, path, body);
      setPending(command);
      return await deliver(command);
    } catch (caught) { setError(workMaterialErrorMessage(caught)); return null; }
  }

  async function retry() { return pending ? deliver(pending) : null; }

  async function discard() {
    try {
      materialSelections.delete(scope);
      materialUploads.delete(scope);
      await discardMaterialCommand(scope);
      setPending(null); setReceiver(staticReceiver); setSelections([]); setUploads([]);
      setError(null); setErrorCode(null); setErrorStatus(null);
    } catch (caught) { setError(workMaterialErrorMessage(caught)); }
  }

  return {
    selection, selections, uploads, hasMaterials: selections.length > 0 || uploads.length > 0,
    receiver, pending, busy, error, errorCode, errorStatus, receipts,
    select, addSelection, removeSelection, addFiles, removeUpload, clear,
    materialCommand, submit, retry, discard,
  };
}

export type WorkMaterialDraft = ReturnType<typeof useWorkMaterialDraft>;

export function ReceivingIdentity({ receiver }: { receiver: MaterialReceiver }) {
  return <details className="work-material-receiver"><summary>材料接收位置 · {receiver.kind === "creation" ? "Quest 创建草稿" : receiver.kind === "manual" ? "手动创建上下文" : receiver.kind === "request" ? "求助原始工作" : receiver.kind === "quest" ? "当前研究项目" : receiver.kind === "acquired" ? "Agent 自行取得资料的工作" : "当前研究工作"}</summary><pre>{JSON.stringify(receiver, null, 2)}</pre></details>;
}

function MaterialSourceDetails({ reference }: { reference: WorkMaterialReference }) {
  return <>
    <span>{reference.source.server.hostname} · {reference.source.server.platform} · 运行账户 {reference.source.server.permission_context}</span>
    <ReceivingIdentity receiver={reference.receiver} />
    <small>{reference.unexpanded ? "目录未整体展开。" : ""}读取记录不代表理解或研究采用。</small>
    {reference.read_ranges.length > 0 && <details><summary>成功读取范围</summary><ul>{reference.read_ranges.map((range, index) => <li key={index}>{range.path || reference.source.absolute_path} · 从字节 {range.offset} 起读取 {range.bytes} 字节{range.actor === "browser" ? " · 浏览器读取" : range.actor ? " · 研究工具读取" : " · 未注明读取者"}</li>)}</ul></details>}
    {reference.failures.length > 0 && <details><summary>来源访问失败记录</summary><ul>{reference.failures.map((failure, index) => <li key={index}>{failure.path} · {workMaterialErrorMessage(new WorkMaterialError(failure.error))}</li>)}</ul></details>}
  </>;
}

export function WorkMaterialReferences({
  receipts,
  compact = false,
  onToggleVisibility,
}: {
  receipts: readonly WorkMaterialReceipt[];
  compact?: boolean;
  onToggleVisibility?: (referenceRef: string, visibleToAgents: boolean) => void | Promise<void>;
}) {
  const allReferences = receipts.flatMap(receipt => receipt.references);
  const references = compact ? [...new Map(allReferences.map(reference => [reference.reference_ref, reference])).values()] : allReferences;
  return <div className={`work-material-references${compact ? " work-material-references--compact" : ""}`}>{references.map(reference => {
    const visibleToAgents = reference.visible_to_agents !== false;
    return <article className={`server-material-picker__candidate${compact ? " work-material-reference" : ""}`} key={reference.reference_ref}>
    {compact ? <div className="work-material-reference__heading">
      <span className="work-material-reference__icon" aria-hidden="true">{reference.source.kind === "directory" ? "▤" : "▧"}</span>
      <div><b>{reference.source.absolute_path.split(/[\\/]/).filter(Boolean).at(-1) || reference.source.absolute_path}</b><small>{reference.source.kind === "directory" ? "材料目录" : "研究文件"}</small></div>
      <span className="work-material-reference__state">{reference.read_state === "read" ? "已读取" : "已保存"}{visibleToAgents ? "" : " · 对研究隐藏"}</span>
    </div> : <b>{reference.read_state === "read" ? "已读取" : "已保存"}{visibleToAgents ? "" : " · 仅人类留存（不对研究公开）"}</b>}
    <code>{reference.source.absolute_path}</code>
    {reference.source.description && <p>{reference.source.description}</p>}
    {reference.availability !== "available" && <p role="status">{workMaterialErrorMessage(new WorkMaterialError(reference.availability))}</p>}
    {onToggleVisibility ? <p><button type="button" onClick={() => void onToggleVisibility(reference.reference_ref, !visibleToAgents)}>
      {visibleToAgents ? "设为对研究隐藏" : "恢复对研究可见"}
    </button></p> : null}
    {compact ? <details className="work-material-reference__details"><summary>来源与读取记录</summary><MaterialSourceDetails reference={reference} /></details> : <MaterialSourceDetails reference={reference} />}
  </article>;
  })}</div>;
}

export function HumanRequestMaterialReferences({ responses }: { responses: readonly Record<string, unknown>[] }) {
  const [receipts, setReceipts] = useState<WorkMaterialReceipt[]>([]);
  const [error, setError] = useState<string | null>(null);
  const refs = responses.flatMap(response => {
    const delivery = response.delivery as { work_materials?: Array<{ reference_ref: string }> } | undefined;
    return delivery?.work_materials?.map(item => item.reference_ref) ?? [];
  });
  const identity = refs.join("|");
  useEffect(() => {
    let active = true;
    setError(null);
    void Promise.all(refs.map(fetchWorkMaterialReference)).then(references => {
      if (active) setReceipts(references.map(reference => ({ submission_ref: reference.submission_ref, receiver: reference.receiver, references: [reference] })));
    }).catch(caught => { if (active) setError(workMaterialErrorMessage(caught)); });
    return () => { active = false; };
  }, [identity, responses]);
  return <><WorkMaterialReferences receipts={receipts} />{error && <p role="alert">{error}</p>}</>;
}

export function WorkMaterialFields({
  draft,
  disabled = false,
  onRetried,
  showReceipts = true,
  allowUpload = false,
  multiSelect = false,
}: {
  draft: WorkMaterialDraft;
  disabled?: boolean;
  onRetried?: (result: Record<string, unknown>) => void;
  showReceipts?: boolean;
  allowUpload?: boolean;
  multiSelect?: boolean;
}) {
  const uploadId = useId();
  const command = draft.pending?.body.work_materials as WorkMaterialSubmission | undefined;
  const explicit = draft.pending?.body.receiver as MaterialReceiver | undefined;
  const pickerDisabled = disabled || draft.busy || !!draft.pending || draft.errorCode === "material_pending_invalid";
  return <div className="work-material-fields">
    <ServerMaterialPicker
      value={multiSelect ? null : draft.selection}
      onSelect={value => void (multiSelect ? (value ? draft.addSelection(value) : Promise.resolve()) : draft.select(value))}
      disabled={pickerDisabled}
    />
    {allowUpload ? <label className="work-material-upload" htmlFor={uploadId}>
      上传本地文件
      <input
        id={uploadId}
        type="file"
        multiple
        disabled={pickerDisabled}
        onChange={event => {
          if (event.currentTarget.files?.length) void draft.addFiles(event.currentTarget.files);
          event.currentTarget.value = "";
        }}
      />
    </label> : null}
    {(multiSelect && draft.selections.length > 0) ? <ul className="work-material-selected-list">
      {draft.selections.map((item, idx) => <li key={`${item.kind}:${item.absolute_path}`}>
        <span>{item.kind === "directory" ? "目录" : "文件"} · {item.absolute_path}</span>
        <button type="button" disabled={disabled} onClick={() => draft.removeSelection(idx)}>移除</button>
      </li>)}
    </ul> : null}
    {draft.uploads.length > 0 ? <ul className="work-material-upload-list">
      {draft.uploads.map((item, idx) => <li key={`${item.relative_path}:${idx}`}>
        <span>上传 · {item.relative_path}</span>
        <button type="button" disabled={disabled} onClick={() => draft.removeUpload(idx)}>移除</button>
      </li>)}
    </ul> : null}
    {draft.receiver && !multiSelect && !allowUpload && <ReceivingIdentity receiver={draft.receiver} />}
    {draft.pending && <div role="status" className="server-material-picker__candidate">
      <b>待重试的封存提交</b><p>重试保留原始正文、材料及接收位置。</p>
      {(command?.receiver ?? explicit) && <ReceivingIdentity receiver={(command?.receiver ?? explicit)!} />}
      <details><summary>封存提交原文</summary><pre>{JSON.stringify(draft.pending.body, null, 2)}</pre></details>
      <button type="button" disabled={disabled || draft.busy} onClick={() => void draft.retry().then(result => { if (result) onRetried?.(result); })}>重试封存提交</button>
      {draft.errorStatus === 409 && draft.errorCode && ["material_receiver_stale", "material_receiver_closed", "material_source_changed", "material_missing", "material_not_readable", "material_path_invalid", "material_safe_reader_unavailable", "material_selection_invalid", "material_unsafe"].includes(draft.errorCode) && <button type="button" disabled={draft.busy} onClick={draft.discard}>放弃未接受的命令，重新选择</button>}
    </div>}
    {draft.error && <p role="alert" className="server-material-picker__error">{draft.error}</p>}
    {draft.errorCode === "material_pending_invalid" && <button type="button" disabled={draft.busy} onClick={() => void draft.discard()}>明确放弃损坏的本地封存记录</button>}
    {showReceipts ? <WorkMaterialReferences receipts={draft.receipts} /> : null}
  </div>;
}
