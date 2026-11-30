import { useCallback, useEffect, useState, type ReactNode } from "react";
import type { QuestCreationView } from "./api";
import { ProposalOutput } from "./ProposalOutput";
import "./first-question-progress.css";

export function currentDeepFetch(creation: QuestCreationView) {
  const value = creation.deepfetch;
  return creation.route === "deepfetch" && value?.basis_revision === creation.quest_draft.revision
    && value.basis_hash === creation.quest_draft.hash ? value : null;
}

export function currentProposalGeneration(creation: QuestCreationView) {
  const value = creation.proposal_generation;
  return value?.basis_revision === creation.quest_draft.revision
    && value.basis_hash === creation.quest_draft.hash ? value : null;
}

export function preparationRetryBlocked(deepfetch: QuestCreationView["deepfetch"]) {
  return deepfetch?.status === "failed" && !deepfetch.run && deepfetch.preparation?.retry_permitted === false;
}

export function preparationReconciliationCopy(deepfetch: QuestCreationView["deepfetch"]) {
  if (
    deepfetch?.failure?.code === "creation_understanding_invalid" ||
    deepfetch?.failure?.code === "creation_reassessment_invalid"
  ) {
    return generationFailureCopy(deepfetch.failure.code);
  }
  return deepfetch?.preparation?.operation_state === "sealed"
    ? "资料理解已完成，研究依据仍需核对后再继续。"
    : "运行是否结束尚未确认，请等待核对后再重试。";
}

function generationFailureCopy(code: string) {
  const messages: Record<string, string> = {
    proposal_output_invalid: "系统未能完成本次准备结果的接纳，尚未形成可确认的问题草稿。",
    creation_understanding_invalid: "材料理解结果未通过结构或引用核验，系统未能接纳本轮准备，请重试生成第一问。",
    creation_reassessment_invalid: "重估变更后的材料理解结果未通过核验，请重试或检查材料后继续。",
    protected_creation_input_linked: "资料读取保护检查未通过，请先检查运行环境后再重试。",
    protected_creation_launch_failed: "资料准备环境未能启动，请检查运行环境后再重试。",
    codex_cli_unavailable: "起草服务暂时不可用，请在服务恢复后重试。",
    proposal_drafter_unavailable: "起草服务暂时不可用，请在服务恢复后重试。",
    codex_cli_failed: "本次起草调用未完成，请查看运行记录后再重试。",
  };
  return messages[code] ?? "本次准备未能完成，请根据运行记录和原因代码检查后再重试。";
}

function ElapsedBadge({
  active,
  preparationBlocked,
  started,
  ended,
  resetKey,
}: {
  active: boolean;
  preparationBlocked: boolean;
  started: number | null;
  ended: number | null;
  resetKey?: string;
}) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, started, resetKey]);
  const seconds = started === null ? null : Math.max(0, Math.floor((ended ?? now / 1000) - started));
  const elapsed = seconds === null ? null : `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  const label = elapsed
    ? `${active ? "已用时" : preparationBlocked ? "已记录用时" : "本轮耗时"} ${elapsed}`
    : active
      ? "准备中"
      : "";
  return <span>{label}</span>;
}

export function FirstQuestionProgress({ creation, pending, enabled, children }: {
  creation: QuestCreationView; pending: boolean; enabled: boolean; children: ReactNode;
}) {
  const generation = currentProposalGeneration(creation);
  const deepfetch = currentDeepFetch(creation);
  const outputRef = generation?.ref ?? deepfetch?.preparation?.ref ?? deepfetch?.request_ref;
  const [observation, setObservation] = useState<{ ref?: string; phase: "understanding" | "drafting" | null }>({ phase: null });
  const phase = observation.ref === outputRef ? observation.phase : null;
  const observePhase = useCallback((next: "understanding" | "drafting" | null) => {
    setObservation({ ref: outputRef, phase: next });
  }, [outputRef]);
  const basis = creation.creation_basis;
  const currentBasis = basis?.freshness === "current";
  const ready = Boolean(creation.proposal?.status === "current" && generation?.status === "succeeded");
  const failed = generation?.status === "failed" || generation?.status === "capability_unavailable" || deepfetch?.status === "failed";
  const generationFailure = generation?.status === "failed" || generation?.status === "capability_unavailable" ? generation.failure : null;
  const deepfetchFailure = !generation && deepfetch?.status === "failed" ? deepfetch.failure : null;
  const preparationBlocked = preparationRetryBlocked(deepfetch);
  const cancelled = deepfetch?.status === "cancelled" || creation.status === "cancelled";
  const currentAttempt = ["queued", "running"].includes(generation?.status ?? "")
    || deepfetch?.freshness === "current" && ["queued", "running", "accepting"].includes(deepfetch.status);
  const stale = !currentAttempt && !failed && (creation.status === "proposal_stale" || creation.proposal?.status === "stale" || basis?.freshness === "stale" || deepfetch?.freshness === "stale");
  const active = !failed && !cancelled && !ready && !stale && (pending || creation.status === "proposal_generating" || currentAttempt);
  const hasMaterials = Boolean(creation.work_materials?.length || ("material_manifest" in creation.quest_draft.value && creation.quest_draft.value.material_manifest?.entries.length) || ("literature" in creation.quest_draft.value && creation.quest_draft.value.literature.accepted_material_bindings.length));
  const direct = creation.route === "direct";
  const searchDone = deepfetch?.status === "succeeded" && Boolean(deepfetch.literature_snapshot);
  const steps = [
    { label: "理解已有资料", done: !hasMaterials || Boolean(currentBasis) || phase === "drafting", skipped: !hasMaterials },
    { label: "补充检索", done: direct || searchDone, skipped: direct },
    { label: "准备研究依据", done: ready || Boolean(currentBasis && (direct || searchDone && basis?.kind === "literature_revised")) || direct && phase === "drafting", skipped: false },
    { label: "起草第一问", done: ready, skipped: false },
  ];
  const completed = steps.filter(step => step.done).length;
  const firstGap = steps.findIndex(step => !step.done);
  const starts = [generation?.started_at, deepfetch?.preparation?.started_at, deepfetch?.run?.attempt_started_at]
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const completions = [generation?.completed_at, deepfetch?.preparation?.completed_at, deepfetch?.run?.attempt_completed_at]
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  const started = starts.length ? Math.min(...starts) : null;
  const ended = !active && completions.length ? Math.max(...completions) : null;
  const title = stale ? "研究依据已变化，需要重新准备" : failed ? "本次准备未完成" : cancelled ? "本次准备已停止" : ready ? "第一个问题准备好了" : generation?.status === "succeeded" ? "问题草稿仍需补全" : pending && !generation && !deepfetch ? "正在保存目标并准备运行" : generation?.status === "queued" ? "等待开始准备第一问" : phase === "understanding" && !deepfetch?.run ? "正在理解已有资料" : deepfetch && !searchDone ? ({ queued: "正在准备检索", running: "正在检索与阅读资料", accepting: "正在保留可用文献" } as Record<string, string>)[deepfetch.status] ?? "正在准备第一问" : hasMaterials && !currentBasis && phase !== "drafting" ? "正在理解资料并准备第一问" : direct ? "正在起草第一个研究问题" : "正在整理研究依据与起草第一问";
  const notice = preparationBlocked
    ? preparationReconciliationCopy(deepfetch)
    : failed
      ? "本次运行已结束，目标、材料和已有草稿仍保留。可以重新生成第一问。"
      : stale
        ? "保留此前的活动记录；更新依据后重新生成第一问。"
        : null;
  if (!pending && !generation && !deepfetch) return null;
  return <section className={`first-question-progress ${active ? "is-active" : ""} ${failed ? "is-failed" : ""} ${ready ? "is-ready" : ""}`}
    data-testid="first-question-progress" aria-label="第一问准备进度">
    <header>
      <h3 role="status">{title}</h3>
      <ElapsedBadge active={active} preparationBlocked={preparationBlocked} started={started} ended={ended} resetKey={generation?.ref} />
    </header>
    <div className="first-question-stage-meter" role="progressbar" aria-label="第一问流程位置" aria-valuemin={0} aria-valuemax={4}
      aria-valuenow={completed} aria-valuetext={failed || stale || cancelled ? title : ready ? "四个阶段已完成" : steps[firstGap]?.label}>
      {steps.map((step, index) => {
        const state = step.done ? (step.skipped ? "skipped" : "done") : active && index === firstGap ? "current" : "pending";
        const stopped = failed && !step.done && index === firstGap;
        return <div key={step.label} data-state={state} data-stopped={stopped ? "true" : undefined}
          aria-current={state === "current" ? "step" : undefined}
          title={step.skipped ? `${step.label}（已跳过）` : step.label}>
          <i aria-hidden="true" data-step={index + 1} />
          <b>{step.label}</b>
        </div>;
      })}
    </div>
    {notice ? <p className="first-question-notice">{notice}</p> : null}
    {generationFailure ? <div className="first-question-failure" role="alert">
      <p>{generationFailureCopy(generationFailure.code)}</p>
      <details key={`${generation?.ref}:${generationFailure.code}`}><summary>查看原因代码</summary><code>{generationFailure.code}</code></details>
    </div> : null}
    {!generationFailure && deepfetchFailure ? <div className="first-question-failure" role="alert">
      {!preparationBlocked ? <p>{generationFailureCopy(deepfetchFailure.code)}</p> : null}
      <details key={`${deepfetch?.preparation?.ref ?? deepfetch?.request_ref}:${deepfetchFailure.code}`}><summary>查看原因代码</summary><code>{deepfetchFailure.code}</code></details>
    </div> : null}
    {children}
    {generation ? <ProposalOutput key={generation.ref} initializationId={creation.initialization_id} generationRef={generation.ref}
      status={generation.status} enabled={enabled} onPhase={observePhase} /> : null}
    {!generation && deepfetch && !deepfetch.run ? <ProposalOutput key={outputRef} initializationId={creation.initialization_id}
      generationRef={deepfetch.preparation?.ref ?? deepfetch.request_ref} preparationRequestRef={deepfetch.request_ref}
      preparationNeedsReview={preparationBlocked} status={deepfetch.status} enabled={enabled} onPhase={observePhase} preparation /> : null}
  </section>;
}
