import { useEffect, useRef, useState } from "react";
import { ProductError, type CompanionAgentProposal, type GuidanceStrength } from "./api";
import { confirmGuidanceProposal, reviseGuidanceProposal, reviewedGuidance, validGuidanceScope, type GuidanceScope, type ReviewedGuidance } from "./guidanceApi";
import { ServerMaterialPicker } from "./ServerMaterialPicker";
import { ReceivingIdentity } from "./WorkMaterialForm";
import { questMaterialReceiver, type ServerMaterialSelection } from "./workMaterialApi";
import "./guidance-confirmation.css";

type ReviewDraft = {
  proposal: CompanionAgentProposal;
  guidance: ReviewedGuidance;
  scopeRefs: { quest_ref: string; question_ref?: string; cycle_ref?: string; target_ref?: string };
  cancelled: boolean;
};
const drafts = new Map<string, ReviewDraft>();
const lines = (value: string) => value.split("\n").map(line => line.trim()).filter(Boolean);

const scopeKindLabels: Record<GuidanceScope["kind"], string> = {
  quest: "整个研究项目",
  question: "指定研究问题",
  cycle: "指定研究轮次",
  target: "指定研究工作",
};

function buildScope(
  kind: GuidanceScope["kind"],
  refs: ReviewDraft["scopeRefs"],
): GuidanceScope | null {
  if (!refs.quest_ref) return null;
  if (kind === "quest") return { kind: "quest", quest_ref: refs.quest_ref };
  if (kind === "question" && refs.question_ref) return { kind: "question", quest_ref: refs.quest_ref, question_ref: refs.question_ref };
  if (kind === "cycle" && refs.question_ref && refs.cycle_ref) return { kind: "cycle", quest_ref: refs.quest_ref, question_ref: refs.question_ref, cycle_ref: refs.cycle_ref };
  if (kind === "target" && refs.question_ref && refs.cycle_ref && refs.target_ref) return { kind: "target", quest_ref: refs.quest_ref, question_ref: refs.question_ref, cycle_ref: refs.cycle_ref, target_ref: refs.target_ref };
  return null;
}

export function GuidanceConfirmation({ proposal, onChanged }: { proposal: CompanionAgentProposal; onChanged: () => void }) {
  const initial = reviewedGuidance(proposal.proposal);
  const identity = `${proposal.scope_ref}:${proposal.proposal_ref}:${proposal.proposal_hash}`;
  const [review, setReview] = useState<ReviewDraft | null>(() => drafts.get(identity) ?? (initial ? {
    proposal,
    guidance: initial,
    scopeRefs: {
      quest_ref: initial.semantic_scope.quest_ref,
      question_ref: initial.semantic_scope.question_ref,
      cycle_ref: initial.semantic_scope.cycle_ref,
      target_ref: initial.semantic_scope.target_ref,
    },
    cancelled: false,
  } : null));
  const [pending, setPending] = useState(false);
  const pendingRef = useRef(false);
  const [confirmed, setConfirmed] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  useEffect(() => { if (review) drafts.set(identity, review); }, [identity, review]);
  const current = reviewedGuidance(review?.proposal.proposal);
  const scope = review && validGuidanceScope(review.guidance.semantic_scope) ? review.guidance.semantic_scope : null;
  const content = review && scope ? { ...review.guidance, semantic_scope: scope } : null;
  const dirty = !content || JSON.stringify(content) !== JSON.stringify(current);
  const materialScopeMatches = !content?.work_materials || (
    content.work_materials.receiver.quest_ref === scope?.quest_ref
    && (content.work_materials.receiver.kind !== "current" || !scope?.question_ref || content.work_materials.receiver.question_ref === scope.question_ref)
  );
  const valid = Boolean(content?.text.trim() && content.assistant_understanding.trim() && content.applies_to.length && materialScopeMatches);
  const proposed = review?.proposal.proposal_ref !== proposal.proposal_ref
    ? review?.proposal.status === "proposed" : proposal.status === "proposed";
  const change = (patch: Partial<ReviewedGuidance>) => { setError(null); setReview(value => value ? { ...value, guidance: { ...value.guidance, ...patch } } : value); };
  const availableScopeKinds = review
    ? (["quest", "question", "cycle", "target"] as const).filter(kind => Boolean(buildScope(kind, review.scopeRefs)))
    : [];
  const confirmAndDeliver = async () => {
    if (pendingRef.current || !content || !valid || !review) return;
    pendingRef.current = true; setPending(true); setError(null);
    try {
      let targetProposal = review.proposal;
      if (dirty) {
        const revised = await reviseGuidanceProposal(review.proposal, content);
        const guidance = reviewedGuidance(revised.proposal);
        if (!guidance) throw new ProductError("guidance_confirmation_required");
        targetProposal = revised;
        if (active.current) {
          setReview({
            proposal: revised,
            guidance,
            scopeRefs: review.scopeRefs,
            cancelled: false,
          });
        }
      }
      await confirmGuidanceProposal(targetProposal, content.strength);
      if (active.current) setConfirmed(true);
      drafts.delete(identity);
      onChanged();
    } catch (caught) { if (active.current) setError(caught instanceof ProductError ? caught.code : "guidance_confirmation_failed"); }
    finally { pendingRef.current = false; if (active.current) setPending(false); }
  };
  const selectMaterial = (selection: ServerMaterialSelection | null) => {
    if (!selection) { change({ work_materials: null }); return; }
    if (!scope) { setError("请先核对有效的作用范围，再选择材料。"); return; }
    change({ work_materials: { receiver: questMaterialReceiver(scope.quest_ref), selections: [selection], description: selection.description } });
  };
  if (!review) {
    const legacyText = String(proposal.proposal?.text ?? proposal.content ?? "");
    return <article className="lumen-proposal guidance-confirmation">
      <details className="assistant-fold" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
        <summary className="assistant-fold-summary">
          <span className="assistant-fold-head">
            <small>理解预览 · 待补充</small>
            <b>指导需要补充理解与作用范围</b>
          </span>
          {legacyText ? <span className="assistant-fold-preview">{legacyText}</span> : null}
        </summary>
        <div className="assistant-fold-body">
          {legacyText ? <p>{legacyText}</p> : null}
          <p>这份旧建议缺少完整确认依据。请向研究助手澄清，再审阅新的建议。</p>
        </div>
      </details>
    </article>;
  }
  if (review.cancelled) return <article className="lumen-proposal guidance-confirmation">
    <details className="assistant-fold" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary className="assistant-fold-summary">
        <span className="assistant-fold-head">
          <small>理解预览 · 已取消审阅</small>
          <b>{proposal.title ?? "确认研究指导"}</b>
        </span>
        <span className="assistant-fold-preview">已取消本次审阅；没有交给研究。</span>
      </summary>
      <div className="assistant-fold-body">
        <p>已取消本次审阅；没有交给研究。</p>
        <button type="button" onClick={() => { setExpanded(true); setReview({ ...review, cancelled: false }); }}>继续审阅指导</button>
      </div>
    </details>
  </article>;
  const previewText = proposal.summary || review.guidance.assistant_understanding || review.guidance.text;
  const statusLabel = confirmed ? "已确认" : proposed ? "尚未交给研究" : "已处理";
  return <article className="lumen-proposal guidance-confirmation" aria-label="确认研究指导">
    <details className="assistant-fold" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary className="assistant-fold-summary">
        <span className="assistant-fold-head">
          <small>理解预览 · {statusLabel}</small>
          <b>{proposal.title ?? "确认研究指导"}</b>
        </span>
        {previewText ? <span className="assistant-fold-preview">{previewText}</span> : null}
      </summary>
      <div className="assistant-fold-body">
        {proposal.summary ? <p>{proposal.summary}</p> : null}
        <label>指导原文<textarea aria-label="指导原文" value={review.guidance.text} rows={3} disabled={pending || confirmed || !proposed} onChange={event => change({ text: event.target.value })} /></label>
        <label>助手理解<textarea aria-label="助手理解" value={review.guidance.assistant_understanding} rows={3} disabled={pending || confirmed || !proposed} onChange={event => change({ assistant_understanding: event.target.value })} /></label>
        <label>拟作用范围<textarea aria-label="拟作用范围" value={review.guidance.applies_to.join("\n")} rows={2} disabled={pending || confirmed || !proposed} onChange={event => change({ applies_to: lines(event.target.value) })} /></label>
        <label>作用范围层级
          <select
            aria-label="作用范围层级"
            value={review.guidance.semantic_scope.kind}
            disabled={pending || confirmed || !proposed}
            onChange={event => {
              const nextScope = buildScope(event.target.value as GuidanceScope["kind"], review.scopeRefs);
              if (nextScope) change({ semantic_scope: nextScope });
            }}
          >
            {availableScopeKinds.map(kind => <option key={kind} value={kind}>{scopeKindLabels[kind]}</option>)}
          </select>
        </label>
        {!scope ? <p role="alert">范围身份无效，请核对。</p> : null}
        <label>确认指导力度<select aria-label="确认指导力度" value={review.guidance.strength} disabled={pending || confirmed || !proposed} onChange={event => change({ strength: Number(event.target.value) as GuidanceStrength })}>{["供参考", "有所倾向", "优先考虑", "强烈要求", "按我设定"].map((label, index) => <option key={index} value={index + 1}>{index + 1} · {label}</option>)}</select></label>
        <label>保留限制<textarea aria-label="保留限制" value={review.guidance.preserve_conditions.join("\n")} rows={2} disabled={pending || confirmed || !proposed} onChange={event => change({ preserve_conditions: lines(event.target.value) })} /></label>
        <details><summary>{review.guidance.work_materials ? "已附材料" : "添加材料（可选）"}</summary><ServerMaterialPicker value={review.guidance.work_materials?.selections[0] ?? null} onSelect={selection => selectMaterial(selection)} disabled={pending || confirmed || !proposed} /></details>
        {review.guidance.work_materials ? <ReceivingIdentity receiver={review.guidance.work_materials.receiver} /> : null}
        {!materialScopeMatches ? <p role="alert">作用范围已变化，请重新选择材料以核对其精确接收位置。</p> : null}
        {confirmed ? <p role="status">已确认保存。等待适用研究工作接续；送达、读取和实际影响以研究回执为准。</p> : proposed ? <div className="guidance-confirmation-actions">
          <button type="button" disabled={pending || !valid} onClick={() => void confirmAndDeliver()}>{pending ? "正在确认下发…" : "按以上内容确认并下发"}</button>
          <button type="button" disabled={pending} onClick={() => setReview({ ...review, cancelled: true })}>取消审阅</button>
        </div> : <p role="status">这份建议已失效或已转换，请查看当前指导及回执。</p>}
        {error ? <div role="alert" className="authoritative-block-error"><span>确认下发未能完成，当前内容已保留供核对，可直接重试。</span><details className="tech-details-fold"><summary>技术详情</summary><code>{error}</code></details></div> : null}
      </div>
    </details>
  </article>;
}
