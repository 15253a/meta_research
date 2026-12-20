import { useId } from "react";
import type { CreationResearchBasis } from "./api";

type CreationSource = CreationResearchBasis["sources"][number];

function sourceKind(source: CreationSource): string {
  switch (source.source?.kind) {
    case "original_file": return "原件";
    case "work_file": return "处理结果";
    case "material_reference": return "资料入口";
    default: return "资料";
  }
}

function custodyStatus(source: CreationSource): string {
  if (source.intake_state === "failed") return "正式接纳失败，尚未完成保管。";
  if (source.intake_state === "pending") return "已选择保管，正式接纳尚未完成。";
  if (source.binding?.version_ref) {
    if (source.custody === "managed") return "已由系统保管选中的精确版本。";
    if (source.custody === "linked_local") return "已建立选中版本的本地引用；来源变化会影响后续读取。";
    return "已接纳为正式资料。";
  }
  if (source.selection_reason) return "已选择保管，尚无已接纳的资料版本。";
  if (source.intake_state === "accepted") return "已接纳为正式资料。";
  if (source.source?.kind === "work_file") return "未选择正式保管，试跑副本或结果不会自动入库。";
  if (source.source?.kind === "original_file" || source.source?.kind === "material_reference") {
    return "原件保留在原路径，研究全流程只读可用。";
  }
  return "未选择正式保管。";
}

const READ_STATUS_LABELS: Record<string, string> = {
  read: "已读",
  partial: "部分已读",
  unread: "未读",
};

export function CreationUnderstanding({ basis }: { basis: CreationResearchBasis }) {
  const titleId = useId();
  const materialSources: CreationSource[] = Array.isArray(basis.sources) ? basis.sources : [];
  const sources = new Map(materialSources.map((source) => [source.material_key, source.relative_path]));
  const materials = Array.isArray(basis.understanding?.materials) ? basis.understanding.materials : [];
  const keyFindings = Array.isArray(basis.understanding?.key_findings) ? basis.understanding.key_findings : [];
  const gapsAndConflicts = Array.isArray(basis.understanding?.gaps_and_conflicts) ? basis.understanding.gaps_and_conflicts : [];
  const litDecisions = Array.isArray(basis.applicability?.literature_decisions) ? basis.applicability.literature_decisions : [];
  const inheritedLit = Array.isArray(basis.inherited_literature) ? basis.inherited_literature : [];
  const corrections = Array.isArray(basis.corrections) ? basis.corrections : [];
  const searchLimitations = Array.isArray(basis.search_assessment?.limitations) ? basis.search_assessment.limitations : [];
  const hasAnyUnderstanding = materials.length > 0 || keyFindings.length > 0 || gapsAndConflicts.length > 0;

  return <section className="quest-journey-section quest-understanding" aria-labelledby={titleId}>
    <div className="quest-section-heading">
      <b id={titleId}>已有课题的理解</b>
      <small>{basis.kind === "literature_revised" ? "结合补充文献修正后" : "基于当前已关联资料"}</small>
    </div>
    <div className="quest-understanding-card">
      {basis.freshness === "stale" ? <p className="quest-understanding-stale" role="status">创建依据已经变化。下面保留当时的理解；新依据需要判断仍适用的认识并补查受影响部分，旧确认已失效。</p> : null}
      {basis.applicability ? <div className="quest-understanding-block">
        <h3>本次变化与适用范围</h3>
        <p>{basis.applicability.change_summary}</p>
        {basis.applicability.predecessor?.basis_ref ? (
          <small className="quest-understanding-meta">前驱依据：{basis.applicability.predecessor.basis_ref}</small>
        ) : null}
        {litDecisions.length ? <div className="quest-understanding-subblock">
          <h3>已有文献的留弃决定</h3>
          <ul className="quest-understanding-list">{litDecisions.map((decision) => <li key={decision.snapshot_ref}>
            <b>{decision.disposition === "retain" ? "保留已有快照" : "舍弃已有快照"}</b>
            <small>原快照：{decision.snapshot_ref}</small>
            <p>{decision.reason}</p>
          </li>)}</ul>
        </div> : null}
      </div> : null}
      {hasAnyUnderstanding ? <div className="quest-understanding-grid">
        {materials.length ? <div className="quest-understanding-item">
          <h3>材料概览</h3>
          <ul className="quest-understanding-list">{materials.map((item) => <li key={item.material_key}>
            <b>{sources.get(item.material_key) ?? item.material_key}</b> · {READ_STATUS_LABELS[item.read_status] ?? item.read_status}
            {item.summary ? <p>{item.summary}</p> : null}
            {item.unread_scope ? <small>未读范围：{item.unread_scope}</small> : null}
          </li>)}</ul>
        </div> : null}
        {keyFindings.length ? <div className="quest-understanding-item">
          <h3>关键发现</h3>
          <ul className="quest-understanding-list">{keyFindings.map((item, idx) => <li key={`finding-${idx}`}>
            <p>{item.text}</p>
            <small>{item.kind === "inferred" ? "推断" : "直接观察"}
              {(Array.isArray(item.sources) ? item.sources : []).map((citation) => {
                const sourceLabel = sources.get(citation.material_key) ?? citation.material_key;
                const location = citation.location?.trim();
                return location ? ` · ${sourceLabel} ${location}` : ` · ${sourceLabel}`;
              }).join("")}</small>
          </li>)}</ul>
        </div> : null}
        {gapsAndConflicts.length ? <div className="quest-understanding-item">
          <h3>缺口与冲突</h3>
          <ul className="quest-understanding-list">{gapsAndConflicts.map((item, idx) => <li key={`gap-${idx}`}>
            <p>{item.text}</p>
            {(Array.isArray(item.sources) && item.sources.length) ? <small>
              {item.sources.map((citation) => {
                const sourceLabel = sources.get(citation.material_key) ?? citation.material_key;
                const location = citation.location?.trim();
                return location ? `${sourceLabel} ${location}` : sourceLabel;
              }).join(" · ")}
            </small> : null}
          </li>)}</ul>
        </div> : null}
      </div> : <p className="quest-understanding-empty-note">当前尚未从挂载资料形成结构化要点。</p>}
      <details className="quest-understanding-details" open={materialSources.length > 0}><summary>阅读覆盖与资料保管</summary>
        {materialSources.length ? <ul className="quest-understanding-list">{materialSources.map((source) => {
          const readStatus = source.coverage?.read_status ?? source.coverage?.kind ?? "unread";
          const unreadScope = source.coverage?.unread_scope ?? source.coverage?.unread_description ?? "";
          return <li key={source.material_key}>
            <b>{source.relative_path}</b> · {sourceKind(source)} · {READ_STATUS_LABELS[readStatus] ?? readStatus}
            {unreadScope ? <p>{unreadScope}</p> : null}
            <p>{custodyStatus(source)}</p>
            {source.inherited_from ? <small>沿用原依据的精确资料版本：{source.inherited_from.basis_ref}。本次未重新接纳。</small> : null}
            {source.selection_reason ? <small>选择理由：{source.selection_reason}</small> : null}
            {source.binding?.version_ref ? <small>资料版本：{source.binding.version_ref}</small> : null}
          </li>;
        })}</ul> : <p className="quest-understanding-empty-note">当前未登记资料来源。</p>}
      </details>
      {inheritedLit.length ? <div className="quest-understanding-block">
        <h3>沿用的文献身份</h3>
        <p>这些快照保留原检索身份，不表示本次进行了新检索。</p>
        <ul className="quest-understanding-list">{inheritedLit.map((item) => <li key={item.snapshot.snapshot_ref}>
          <small>{item.snapshot.snapshot_ref}</small>
          {item.snapshot.binding?.run_ref ? <small>原检索：{item.snapshot.binding.run_ref}</small> : null}
          <small>原绑定依据：{item.original_basis.basis_ref}</small>
        </li>)}</ul>
      </div> : null}
      {basis.kind === "literature_revised" ? <div className="quest-understanding-block">
        <h3>文献带来的修正</h3>
        {corrections.length ? <ul className="quest-understanding-list">{corrections.map((correction, index) => <li key={`${correction.subject}-${index}`}>
          <b>{correction.subject}</b> · {correction.disposition}
          <p>{correction.explanation}</p>
          {(Array.isArray(correction.material_keys) && correction.material_keys.length) ? <small>原资料：{correction.material_keys.map((key) => sources.get(key) ?? key).join("、")}</small> : null}
          {(Array.isArray(correction.citations) && correction.citations.length) ? <small>文献：{correction.citations.map((citation) => citation.locator ? `${citation.paper_id} · ${citation.locator}` : citation.paper_id).join("；")}</small> : null}
        </li>)}</ul> : <p>本次文献结果未支持新增修正。</p>}
        {basis.search_assessment?.assessment ? <p>{basis.search_assessment.assessment}</p> : null}
        {searchLimitations.length ? <ul className="quest-understanding-list">{searchLimitations.map((limit) => <li key={limit}>{limit}</li>)}</ul> : null}
      </div> : null}
    </div>
  </section>;
}
