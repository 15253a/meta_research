from __future__ import annotations

import logging

from copy import deepcopy
from meta_research.errors import ContractViolation
from meta_research.reasoning_skill import RESEARCH_TIME_BUDGET_UNKNOWN

from functools import partial

from meta_research.stage_provider_failure import settle_stage_provider_failure

from dataclasses import asdict, dataclass, replace
from typing import cast

from meta_research.idea_skill import stage_provider
from meta_research.feed import DurableFeed
from meta_research.human_guidance import GuidanceRuntimeScope, StageGuidanceOperation
from meta_research.runtime_binding_compatibility import reasoning_bindings_compatible
from meta_research.idea_stage import _public_run
from meta_research.owners.advancement_engine import (
    AdvancementEngineInterface,
    StageCommit,
    StageRunRequest,
)
from meta_research.owners.agent_runtime import (
    AgentRuntimeInterface,
    AttemptExecution,
    ReasoningRuntimeBinding,
    ReasoningStageRun,
    REASONING_ATTEMPT_EXECUTION_SCHEMA,
)
from meta_research.owners.common import AcceptanceReceipt, OwnerConflict, canonical_hash, new_ref
from meta_research.owners.research_graph import (
    AcceptedQuestion,
    ResearchGraphInterface,
)
from meta_research.owners.research_memory import (
    AcceptedReasoningContent,
    ResearchMemoryInterface,
)
from meta_research.evidence_resolution import resolve_quest_evidence_ref
from meta_research.reasoning_contract import (
    NEW_QUESTION_ENTRY_STAGES,
    NEW_QUESTION_PLACEHOLDER,
    REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF,
    REASONING_STAGE_OUTPUT_SCHEMA_REF,
    SCIENTIFIC_OUTCOME_CONTENT_FIELDS,
    ReasoningContractError,
    assemble_reasoning_authoritative_metadata,
    bind_autonomous_checkpoint_outcome_ref,
    completion_milestone_basis_refs,
    current_target_evidence_leaves,
    plan_evidence_reuse_leaves,
    validate_deepfetch_decision_wire,
)
from meta_research.reasoning_skill import (
    ReasoningAutonomousCheckpointResult,
    ReasoningSkillContractError,
    ReasoningSkillDraft,
    ReasoningSkillProvider,
    ReasoningSkillRequest,
    ReasoningSkillResult,
    ReasoningSkillUnavailable,
    RecoverableReasoningSkillCandidateError,
    validate_reasoning_autonomous_checkpoint_result,
    validate_reasoning_deepfetch_decision,
    validate_reasoning_skill_draft,
    validate_reasoning_skill_result,
)


LOGGER = logging.getLogger(__name__)
_CYCLE_EVENT = "advancement_engine.initial_cycle_activated"
_STAGE_REQUEST_EVENT = "advancement_engine.stage_run_requested"


@dataclass(frozen=True)
class _CurrentCycle:
    revision: int
    cycle_ref: str
    question: AcceptedQuestion


@dataclass(frozen=True)
class _CycleStep:
    advanced: bool
    provider_boundary_attempted: bool = False


class ReasoningStageWorker:
    """Recoverable Reasoning loop composed only through public Owner seams.

    One pass crosses at most one durable Owner boundary (or one provider
    boundary).  The worker owns no scientific or lifecycle truth: restart
    recovery is reconstructed from the AE request/commit, AR execution, RM
    content receipt, and RG semantic decision.
    """

    def __init__(
        self,
        feed: DurableFeed,
        advancement_engine: AdvancementEngineInterface,
        agent_runtime: AgentRuntimeInterface,
        research_memory: ResearchMemoryInterface,
        research_graph: ResearchGraphInterface,
        provider: ReasoningSkillProvider,
        *,
        autonomous_creation: object | None = None,
        human_guidance: object | None = None,
    ) -> None:
        self._feed = feed
        self._advancement_engine = advancement_engine
        self._agent_runtime = agent_runtime
        self._research_memory = research_memory
        self._research_graph = research_graph
        self._provider = provider
        self._autonomous_creation = autonomous_creation
        self._human_guidance = human_guidance
        self._transient_error: str | None = None
        self._transient_error_classification: str | None = None
        self._provider_cursor_cycle_ref: str | None = None
        self._provider_boundary_attempted: bool = False

    @property
    def transient_error(self) -> str | None:
        return self._transient_error

    @property
    def transient_error_classification(self) -> str | None:
        return self._transient_error_classification

    def _clear_transient_error(self) -> None:
        self._transient_error = None
        self._transient_error_classification = None

    def _set_transient_error_from(self, error: BaseException) -> None:
        self._transient_error = getattr(error, "code", str(error))
        self._transient_error_classification = getattr(error, "upstream_classification", None)

    def configure_resident_mcp_endpoint(self, base_url: str) -> None:
        configure = getattr(self._provider, "configure_resident_mcp_endpoint", None)
        if callable(configure):
            configure(base_url)

    def process_once(self) -> bool:
        if self._agent_runtime.reconcile_pending_provider_cleanup(
            self._provider,
            unit_kinds=("reasoning_primary", "reasoning_review"),
        ):
            return True
        self._clear_transient_error()
        cycles = list(self._discover_active_cycles())
        transient_error: str | None = self._transient_error
        transient_error_classification: str | None = self._transient_error_classification
        if self._provider_cursor_cycle_ref is not None:
            cursor = next(
                (
                    index
                    for index, cycle in enumerate(cycles)
                    if cycle.cycle_ref == self._provider_cursor_cycle_ref
                ),
                None,
            )
            if cursor is not None:
                cycles = cycles[cursor + 1 :] + cycles[: cursor + 1]
        for current in cycles:
            self._clear_transient_error()
            self._provider_boundary_attempted = False
            try:
                step = self._process_cycle(current)
            except OwnerConflict as error:
                LOGGER.warning(
                    "reasoning_stage cycle isolated quest_ref=%s cycle_ref=%s error_code=%s",
                    current.question.quest_ref,
                    current.cycle_ref,
                    error.code,
                )
                transient_error = transient_error or error.code
                self._provider_cursor_cycle_ref = current.cycle_ref
                if self._provider_boundary_attempted:
                    break
                continue
            if self._transient_error is not None:
                if transient_error is None:
                    transient_error = self._transient_error
                    transient_error_classification = self._transient_error_classification
                elif transient_error_classification is None and self._transient_error_classification is not None:
                    transient_error_classification = self._transient_error_classification
            if step.provider_boundary_attempted:
                self._provider_cursor_cycle_ref = current.cycle_ref
            if step.advanced:
                self._transient_error = transient_error
                self._transient_error_classification = (
                    transient_error_classification if transient_error is not None else None
                )
                return True
            if step.provider_boundary_attempted:
                break
        self._transient_error = transient_error
        self._transient_error_classification = (
            transient_error_classification if transient_error is not None else None
        )
        return False

    def _process_cycle(self, current: _CurrentCycle) -> _CycleStep:
        foreground = self._advancement_engine.query_foreground(
            current.question.quest_ref
        )
        if not _is_current_reasoning_foreground(foreground, current.cycle_ref):
            return _CycleStep(False)
        epoch = cast(int, foreground["epoch"])
        request = self._advancement_engine.query_reasoning_stage_request(
            current.cycle_ref
        )
        if request is None:
            self._advancement_engine.ensure_reasoning_stage_request(
                cycle_ref=current.cycle_ref,
                accepted_question=current.question.as_binding(),
                idempotency_key=_operation_key(
                    "reasoning-request", current.cycle_ref, str(epoch)
                ),
            )
            return _CycleStep(True)
        self._assert_request_current(request, current, epoch)

        run = self._agent_runtime.query_reasoning_stage_run(request.request_ref)
        if run is None:
            try:
                runtime_binding = stage_provider(self._provider, quest_ref=current.question.quest_ref).runtime_binding()
            except ReasoningSkillUnavailable as error:
                self._set_transient_error_from(error)
                return _CycleStep(False, provider_boundary_attempted=True)
            self._agent_runtime.admit_reasoning_stage(
                request,
                _operation_key("reasoning-admit", request.request_ref),
                runtime_binding=runtime_binding,
            )
            return _CycleStep(True, provider_boundary_attempted=True)
        managed = self._agent_runtime.query_managed_run(run.run_ref)
        if managed is not None and managed["status"] not in {"running", "completed"}:
            return _CycleStep(False)
        if self._advancement_engine.query_reasoning_stage_commit(
            request.request_ref
        ):
            return _CycleStep(False)

        execution = run.execution
        if execution is None:
            if run.autonomous_checkpoint is not None:
                return self._process_autonomous_checkpoint(request, run)
            try:
                return self._execute_attempt(request, run)
            except (ContractViolation, ReasoningContractError) as error:
                LOGGER.warning(
                    "reasoning_stage recoverable contract error quest_ref=%s cycle_ref=%s error=%s",
                    current.question.quest_ref,
                    current.cycle_ref,
                    error,
                )
                self._clear_transient_error()
                return _CycleStep(False)

        content = self._research_memory.query_reasoning_content(
            execution.submission_ref
        )
        if content is None:
            reviewed_draft = execution.reviewed_draft
            if not isinstance(reviewed_draft, dict):
                raise OwnerConflict("reasoning_reviewed_draft_missing")
            scientific_candidate_content_receipt = None
            scientific_candidate_domain_receipt = None
            if run.autonomous_checkpoint is not None:
                candidate, scientific_decision = self._accepted_checkpoint_facts(
                    run.autonomous_checkpoint.checkpoint_ref
                )
                if candidate is not None:
                    if scientific_decision is None or scientific_decision.decision != "accepted":
                        raise OwnerConflict("reasoning_autonomous_source_acceptance_missing")
                    scientific_candidate_content_receipt = candidate.receipt
                    scientific_candidate_domain_receipt = scientific_decision.receipt
            self._research_memory.accept_reasoning_content(
                request_ref=request.request_ref,
                cycle_ref=request.cycle_ref,
                foreground_epoch=request.epoch,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                context_pack=request.context_pack,
                stage_request_receipt=request.receipt,
                run_ref=execution.run_ref,
                attempt_ref=execution.attempt_ref,
                fence_ref=execution.fence_ref,
                submission_ref=execution.submission_ref,
                outcome=execution.outcome,
                reviewed_draft=reviewed_draft,
                review=execution.review,
                execution_receipt=execution.receipt,
                scientific_candidate_content_receipt=(
                    scientific_candidate_content_receipt
                ),
                scientific_candidate_domain_receipt=(
                    scientific_candidate_domain_receipt
                ),
            )
            return _CycleStep(True)

        decision = self._research_graph.query_reasoning_outcome_decision(
            execution.submission_ref
        )
        if decision is None:
            self._research_graph.decide_reasoning_outcome(content=content)
            return _CycleStep(True)
        if decision.decision == "rejected":
            self._agent_runtime.continue_after_reasoning_rejection(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                decision_receipt=decision.receipt,
                idempotency_key=_operation_key(
                    "reasoning-revise",
                    run.run_ref,
                    run.attempt_ref,
                    decision.receipt.receipt_ref,
                ),
            )
            return _CycleStep(True)
        if decision.decision != "accepted" or decision.outcome_ref is None:
            raise OwnerConflict("reasoning_outcome_decision_invalid")

        if run.completion is None:
            self._agent_runtime.complete_reasoning_run(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                outcome_ref=decision.outcome_ref,
                decision_receipt=decision.receipt,
                idempotency_key=_operation_key(
                    "reasoning-complete",
                    run.run_ref,
                    run.attempt_ref,
                    decision.outcome_ref,
                ),
            )
            return _CycleStep(True)

        self._advancement_engine.commit_reasoning_stage(
            request_ref=request.request_ref,
            run_ref=run.run_ref,
            outcome_ref=decision.outcome_ref,
            run_completion_receipt=run.completion.receipt,
            outcome_receipt=decision.receipt,
            idempotency_key=_operation_key(
                "reasoning-commit", request.request_ref, decision.outcome_ref
            ),
        )
        return _CycleStep(True)

    def _process_autonomous_checkpoint(
        self,
        request: StageRunRequest,
        run: ReasoningStageRun,
    ) -> _CycleStep:
        checkpoint = run.autonomous_checkpoint
        if checkpoint is None:
            raise OwnerConflict("reasoning_autonomous_checkpoint_missing")
        current = None if self._autonomous_creation is None else self._autonomous_creation.query(checkpoint.checkpoint_ref)
        continuation = self._agent_runtime.query_reasoning_autonomous_decision(checkpoint.checkpoint_ref)
        if continuation is None or continuation["decision"]["action"] == "retry":
            if current is None or current.get("status") != "awaiting_reasoning_decision":
                return _CycleStep(False)
            deepfetch = current["deepfetch"]
            facts = {
                "request_ref": deepfetch["request_ref"],
                "run_ref": deepfetch["run_ref"],
                "attempt_ref": deepfetch.get("attempt_ref"),
                "attempt_generation": deepfetch.get("attempt_generation"),
                "status": deepfetch["status"],
                "snapshot_ref": deepfetch.get("literature_snapshot_ref"),
                "snapshot_hash": deepfetch.get("snapshot_hash"),
                "context_basis_hash": deepfetch.get("context_basis_hash"),
                "failure_code": deepfetch.get("failure_code"),
            }
            if (
                deepfetch["run_ref"] is None
                or deepfetch.get("retry_decision_ref") is not None
            ):
                facts["retry_decision_ref"] = deepfetch.get("retry_decision_ref")
            # A retry decision consumes this exact terminal attempt, even if
            # scheduling changes its status before the next attempt starts.
            if continuation is not None:
                if facts["attempt_ref"] is None:
                    consumed = (
                        deepfetch.get("retry_decision_ref")
                        != continuation["receipt"]["receipt_ref"]
                    )
                else:
                    consumed = (
                        continuation["facts"]["attempt_ref"] == facts["attempt_ref"]
                    )
                if consumed:
                    return _CycleStep(False)
            prior = self._agent_runtime.query_reasoning_autonomous_decision(checkpoint.checkpoint_ref, fact_hash=canonical_hash(facts))
            if prior is not None:
                return _CycleStep(False)
            return self._decide_after_deepfetch(request, run, facts)
        if continuation["decision"]["action"] == "decline":
            output = continuation["decision"]["final_output"]
            review = {"schema_ref": "meta-research/reasoning-review/v1", "reviewed_draft_hash": checkpoint.checkpoint_hash, "final_output_hash": canonical_hash(output)}
            from meta_research.owners.common import deterministic_short_ref
            self._agent_runtime.record_reasoning_attempt_execution(run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, submission_ref=deterministic_short_ref("reasoning_submission", output), native_session_ref=run.native_session_ref, runtime_binding=run.runtime_binding, outcome=output, reviewed_draft=checkpoint.checkpoint, review=review, idempotency_key=_operation_key("reasoning-declined-creation", run.run_ref, run.attempt_ref, checkpoint.checkpoint_ref))
            return _CycleStep(True)
        revised_checkpoint = continuation["decision"]["final_output"]
        decision_attempt_ref = cast(str, continuation.get("attempt_ref") or run.attempt_ref)
        decision_fence_ref = cast(str, continuation.get("fence_ref") or run.fence_ref)
        candidate, decision = self._accepted_checkpoint_facts(checkpoint.checkpoint_ref)
        if candidate is None:
            from meta_research.owners.common import deterministic_short_ref
            submission_ref = deterministic_short_ref(
                "reasoning_scientific_candidate",
                {
                    "request_ref": request.request_ref,
                    "run_ref": run.run_ref,
                    "attempt_ref": decision_attempt_ref,
                    "fence_ref": decision_fence_ref,
                    "checkpoint_ref": checkpoint.checkpoint_ref,
                    "checkpoint_hash": canonical_hash(revised_checkpoint),
                },
            )
            self._research_memory.accept_reasoning_scientific_candidate(
                request_ref=request.request_ref,
                cycle_ref=request.cycle_ref,
                foreground_epoch=request.epoch,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                context_pack=request.context_pack,
                stage_request_receipt=request.receipt,
                run_ref=run.run_ref,
                attempt_ref=decision_attempt_ref,
                fence_ref=decision_fence_ref,
                submission_ref=submission_ref,
                checkpoint_ref=checkpoint.checkpoint_ref,
                checkpoint=revised_checkpoint,
                review={"schema_ref": "meta-research/reasoning-review/v1", "reviewed_draft_hash": checkpoint.checkpoint_hash, "final_output_hash": canonical_hash(revised_checkpoint)},
                checkpoint_receipt=AcceptanceReceipt(**{key: value for key, value in continuation["receipt"].items() if key != "status"}),
            )
            return _CycleStep(True)
        if decision is None:
            self._research_graph.decide_reasoning_scientific_candidate(
                content=candidate
            )
            return _CycleStep(True)
        if decision.decision == "rejected":
            self._agent_runtime.continue_after_reasoning_rejection(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                decision_receipt=decision.receipt,
                idempotency_key=_operation_key(
                    "reasoning-checkpoint-revise",
                    run.run_ref,
                    run.attempt_ref,
                    decision.receipt.receipt_ref,
                ),
            )
            self._clear_transient_error()
            return _CycleStep(True)
        scientific_outcome = revised_checkpoint.get("scientific_outcome")
        if (
            decision.decision != "accepted"
            or not isinstance(scientific_outcome, dict)
            or decision.outcome_ref != scientific_outcome.get("outcome_ref")
        ):
            raise OwnerConflict("reasoning_scientific_candidate_decision_invalid")
        creation_result = self._ready_autonomous_creation(checkpoint.checkpoint_ref)
        if creation_result is None:
            return _CycleStep(False)
        return self._finalize_autonomous_creation_deterministically(
            request,
            run,
            checkpoint,
            continuation,
            candidate,
            creation_result,
        )

    def _decide_after_deepfetch(self, request, run, facts):
        checkpoint = run.autonomous_checkpoint
        provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
        if not reasoning_bindings_compatible(provider.runtime_binding(), run.runtime_binding):
            self._transient_error = "reasoning_runtime_binding_drift"
            return _CycleStep(False, provider_boundary_attempted=True)
        base_job_ref = "reasoning-deepfetch-decision_" + canonical_hash({"checkpoint": checkpoint.checkpoint_ref, "facts": facts})
        skill_request = self._continuation_skill_request(request, run, phase="summary-decision", base_job_ref=base_job_ref)
        job_ref = skill_request.job_ref
        unit_ref = "provider_unit_" + canonical_hash({"run_ref": run.run_ref, "job_ref": job_ref})[:64]
        self._agent_runtime.begin_provider_unit(unit_ref=unit_ref, operation_ref=job_ref, run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, unit_kind="reasoning_review")
        safe = True
        raw_decision = None
        try:
            summary = None
            if facts.get("snapshot_ref") is not None:
                snapshot = self._research_memory.read_literature_snapshot(facts["snapshot_ref"])
                if snapshot["snapshot_hash"] != facts["snapshot_hash"]:
                    raise OwnerConflict("reasoning_summary_binding_invalid")
                summary = {"kind": "LiteratureSnapshot", "source_ref": facts["snapshot_ref"], "version_ref": facts["snapshot_ref"], "summary_ref": snapshot["summary_ref"], "summary_hash": snapshot["summary_hash"], "summary": snapshot["summary"]}
            operation = self._freeze_completion_operation(
                run, job_ref, "autonomous-resume", unit_ref
            )
            self._provider_boundary_attempted = True
            raw_decision = provider.decide_after_deepfetch(skill_request, checkpoint.checkpoint, facts, summary)
            decision = _normalize_deepfetch_decision_record(
                skill_request, checkpoint.checkpoint, raw_decision, facts
            )
            validate_reasoning_deepfetch_decision(skill_request, decision, facts)
            output = decision.get("final_output")
            if isinstance(output, dict):
                from meta_research.owners.common import deterministic_short_ref
                self._bind_completion_conditions(
                    operation,
                    deterministic_short_ref("reasoning_submission", output),
                    output,
                    checkpoint.checkpoint,
                    {"schema_ref": "meta-research/reasoning-review/v1",
                     "reviewed_draft_hash": checkpoint.checkpoint_hash,
                     "final_output_hash": canonical_hash(output)},
                )
            if self._agent_runtime.park_root_provider_session_for_human_request(root_kind="reasoning", phase="autonomous-resume", run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, native_session_ref=run.native_session_ref, runtime_binding_hash=run.runtime_binding_hash):
                self._finish_provider_job(job_ref)
                self._clear_transient_error()
                return _CycleStep(True, provider_boundary_attempted=True)
            self._agent_runtime.record_reasoning_autonomous_decision(run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, native_session_ref=run.native_session_ref, checkpoint_ref=checkpoint.checkpoint_ref, facts=facts, decision=decision)
            self._finish_provider_job(job_ref)
            self._clear_transient_error()
            return _CycleStep(True, provider_boundary_attempted=True)
        except ReasoningSkillUnavailable as error:
            if self._agent_runtime.park_root_provider_session_for_human_request(root_kind="reasoning", phase="autonomous-resume", run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, native_session_ref=error.native_session_ref or run.native_session_ref, runtime_binding_hash=run.runtime_binding_hash):
                self._finish_provider_job(job_ref)
                self._clear_transient_error()
                return _CycleStep(True, provider_boundary_attempted=True)
            if error.rejected_candidate is not None:
                self._reject_completion_candidate(unit_ref=unit_ref, run=run, operation_name="autonomous-resume", native_session_ref=error.rejected_native_session_ref or run.native_session_ref, candidate=error.rejected_candidate, failure_code=error.code, detail_code=error.rejected_detail_code or error.code, feedback=error.rejected_feedback, continuation_phase="summary-decision")
                safe = False
                self._clear_transient_error()
                return _CycleStep(True, provider_boundary_attempted=True)
            if error.recovery_checkpoint is not None:
                safe = False
                self._agent_runtime.record_stage_provider_hard_ceiling(unit_ref=unit_ref, run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, failure_code=error.code, provider_exit=error.recovery_checkpoint)
            if error.code == "codex_operation_reconciliation_pending":
                safe = False
            self._set_transient_error_from(error)
            return _CycleStep(False, provider_boundary_attempted=True)
        except (ContractViolation, ReasoningContractError, ReasoningSkillContractError) as error:
            detail_msg = _contract_error_diagnostic(error)
            if raw_decision is not None:
                self._reject_completion_candidate(
                    unit_ref=unit_ref,
                    run=run,
                    operation_name="autonomous-resume",
                    native_session_ref=run.native_session_ref,
                    candidate=raw_decision if isinstance(raw_decision, dict) else {"value": raw_decision},
                    failure_code="reasoning_review_result_contract_invalid",
                    detail_code=detail_msg,
                    continuation_phase="summary-decision",
                )
                safe = False
                self._clear_transient_error()
                return _CycleStep(True, provider_boundary_attempted=True)
            self._transient_error = detail_msg
            return _CycleStep(False, provider_boundary_attempted=True)
        finally:
            if safe:
                self._agent_runtime.acknowledge_provider_safe_point(unit_ref=unit_ref, run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref)

    def _continuation_skill_request(self, request, run, *, phase: str, base_job_ref: str):
        rejected = tuple(
            item
            for item in self._agent_runtime.query_reasoning_continuation_rejections(
                run.autonomous_checkpoint.checkpoint_ref, phase
            )
            if item.get("attempt_ref") == run.attempt_ref
        )
        operation_ref = "reasoning-continuation_" + canonical_hash({"base_job_ref": base_job_ref, "phase": phase, "revision": len(rejected)})
        job_ref = self._agent_runtime.root_provider_continuation_job_ref(root_kind="reasoning", phase="autonomous-resume", run_ref=run.run_ref, root_session_ref=run.root_session_ref, base_job_ref=operation_ref)
        feedback_by_rejection = tuple(
            tuple(item.get("feedback", [
                "The previous completion was rejected: " + item["detail_code"]
                + ". Correct the full output and resubmit in this same Session."
            ])) for item in rejected
        )
        return replace(
            self._skill_request(
                request,
                run,
                job_ref=job_ref,
                replayable_continuation_attempts=(
                    run.replayable_continuation_attempts if job_ref == operation_ref else ()
                ),
            ),
            continuation_predecessor_job_ref=(None if not rejected else rejected[-1]["job_ref"]),
            continuation_feedback=tuple(
                feedback
                for rejection in feedback_by_rejection
                for feedback in rejection
            ),
            current_continuation_feedback=(() if not feedback_by_rejection else feedback_by_rejection[-1]),
        )

    def _execute_attempt(
        self,
        request: StageRunRequest,
        run: ReasoningStageRun,
    ) -> _CycleStep:
        if not isinstance(run.runtime_binding, ReasoningRuntimeBinding):
            raise OwnerConflict("reasoning_runtime_binding_invalid")
        try:
            provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
            runtime_binding = provider.runtime_binding()
        except ReasoningSkillUnavailable as error:
            self._set_transient_error_from(error)
            return _CycleStep(False, provider_boundary_attempted=True)
        if not reasoning_bindings_compatible(runtime_binding, run.runtime_binding):
            self._transient_error = "reasoning_runtime_binding_drift"
            return _CycleStep(False, provider_boundary_attempted=True)

        invocation = run.primary_invocation
        phase = "primary"
        base_job_ref = invocation.operation_ref
        job_ref = self._agent_runtime.root_provider_continuation_job_ref(
            root_kind="reasoning",
            phase=phase,
            run_ref=run.run_ref,
            root_session_ref=run.root_session_ref,
            base_job_ref=base_job_ref,
        )
        unit_ref = (
            invocation.invocation_ref
            if job_ref == base_job_ref
            else "provider_unit_"
            + canonical_hash(
                {"invocation_ref": invocation.invocation_ref, "job_ref": job_ref}
            )[:64]
        )
        skill_request = self._skill_request(
            request,
            run,
            job_ref=job_ref,
            replayable_primary_attempts=(
                run.replayable_primary_attempts if job_ref == base_job_ref else ()
            ),
        )

        if run.primary_draft is None:
            try:
                self._agent_runtime.begin_provider_unit(
                    unit_ref=unit_ref,
                    operation_ref=job_ref,
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    unit_kind="reasoning_primary",
                )
            except OwnerConflict as error:
                self._set_transient_error_from(error)
                return _CycleStep(False, provider_boundary_attempted=True)
            provider_safe = True
            draft = None
            try:
                try:
                    self._provider_boundary_attempted = True
                    draft = provider.generate_draft(skill_request)
                    draft = replace(draft, draft=_assemble_provider_document(
                        skill_request, draft.draft,
                    ))
                    draft_hash, _outcome_hash, _transition_hash = (
                        validate_reasoning_skill_draft(skill_request, draft)
                    )
                except ReasoningSkillUnavailable as error:
                    if (
                        error.native_session_ref is not None
                        and self._agent_runtime.park_root_provider_session_for_human_request(
                            root_kind="reasoning",
                            phase="primary",
                            run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref,
                            native_session_ref=error.native_session_ref,
                            runtime_binding_hash=run.runtime_binding_hash,
                        )
                    ):
                        self._finish_provider_job(job_ref)
                        self._transient_error = None
                        return _CycleStep(True, provider_boundary_attempted=True)
                    if error.rejected_candidate is not None:
                        if (
                            error.rejected_native_session_ref is None
                            or error.rejected_detail_code is None
                        ):
                            raise OwnerConflict(
                                "stage_completion_rejection_invalid"
                            )
                        self._reject_completion_candidate(
                            unit_ref=unit_ref,
                            run=run,
                            operation_name="primary",
                            native_session_ref=error.rejected_native_session_ref,
                            candidate=error.rejected_candidate,
                            failure_code=error.code,
                            detail_code=error.rejected_detail_code,
                            feedback=error.rejected_feedback,
                        )
                        provider_safe = False
                        self._clear_transient_error()
                        return _CycleStep(
                            True, provider_boundary_attempted=True
                        )
                    provider_safe = False
                    provider_safe = settle_stage_provider_failure(
                        error,
                        partial(
                            self._agent_runtime.record_stage_provider_hard_ceiling,
                            unit_ref=unit_ref,
                            run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref,
                        ),
                    )
                    self._set_transient_error_from(error)
                    return _CycleStep(False, provider_boundary_attempted=True)
                except RecoverableReasoningSkillCandidateError as error:
                    if draft is None:
                        self._transient_error = str(error)
                        return _CycleStep(
                            False, provider_boundary_attempted=True
                        )
                    if self._agent_runtime.park_root_provider_session_for_human_request(
                        root_kind="reasoning",
                        phase="primary",
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=draft.primary_session_ref,
                        runtime_binding_hash=run.runtime_binding_hash,
                    ):
                        self._finish_provider_job(job_ref)
                        self._transient_error = None
                        return _CycleStep(True, provider_boundary_attempted=True)
                    failure_code = "reasoning_primary_result_contract_invalid"
                    self._reject_completion_candidate(
                        unit_ref=unit_ref,
                        run=run,
                        operation_name="primary",
                        native_session_ref=draft.primary_session_ref,
                        candidate=asdict(draft),
                        failure_code=failure_code,
                        detail_code=error.diagnostic,
                    )
                    provider_safe = False
                    self._clear_transient_error()
                    return _CycleStep(True, provider_boundary_attempted=True)
                except (ContractViolation, ReasoningSkillContractError) as error:
                    self._transient_error = _contract_error_diagnostic(error)
                    return _CycleStep(False, provider_boundary_attempted=True)
                try:
                    checkpoint = self._agent_runtime.record_reasoning_primary_draft(
                        primary_provider_unit_ref=unit_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=draft.primary_session_ref,
                        runtime_binding=run.runtime_binding,
                        draft=draft.draft,
                        adapter_kind=draft.adapter_kind,
                        idempotency_key=_operation_key(
                            "reasoning-primary",
                            run.run_ref,
                            run.attempt_ref,
                            draft_hash,
                        ),
                    )
                except OwnerConflict as error:
                    if error.code != "runtime_run_suspended":
                        raise
                    self._finish_provider_job(job_ref)
                    self._transient_error = None
                    return _CycleStep(True, provider_boundary_attempted=True)
                if checkpoint.draft_hash != draft_hash:
                    raise OwnerConflict("reasoning_primary_draft_hash_mismatch")
                self._transient_error = None
                return _CycleStep(True, provider_boundary_attempted=True)
            finally:
                if provider_safe:
                    self._agent_runtime.acknowledge_provider_safe_point(
                        unit_ref=unit_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                    )

        checkpoint = run.primary_draft
        draft = ReasoningSkillDraft(
            draft=checkpoint.draft,
            primary_session_ref=checkpoint.native_session_ref,
            adapter_kind=checkpoint.adapter_kind,
        )
        result = None
        try:
            operation = (None if self._human_guidance is None else GuidanceRuntimeScope(
                "reasoning", run.run_ref, run.attempt_ref, run.root_session_ref,
                run.fence_ref, run.runtime_binding_hash))
            self._provider_boundary_attempted = True
            result = provider.finalize_draft(skill_request, draft)
            result = _assemble_provider_result(skill_request, result)
            if isinstance(result, ReasoningAutonomousCheckpointResult):
                (
                    checkpoint_hash,
                    _scientific_outcome_hash,
                    _autonomous_scope_hash,
                    review_hash,
                ) = validate_reasoning_autonomous_checkpoint_result(
                    skill_request, draft, result
                )
                recorded = (
                    self._agent_runtime.record_reasoning_autonomous_checkpoint(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=result.primary_session_ref,
                        runtime_binding=run.runtime_binding,
                        checkpoint=result.reviewed_checkpoint,
                        review=result.review_document(),
                        idempotency_key=_operation_key(
                            "reasoning-autonomous-checkpoint",
                            run.run_ref,
                            run.attempt_ref,
                        ),
                    )
                )
                if (
                    recorded.checkpoint_hash != checkpoint_hash
                    or recorded.review_hash != review_hash
                ):
                    raise OwnerConflict(
                        "reasoning_autonomous_checkpoint_material_mismatch"
                    )
                self._transient_error = None
                return _CycleStep(True, provider_boundary_attempted=False)
            (
                draft_hash,
                final_output_hash,
                _scientific_outcome_hash,
                _transition_hash,
                review_hash,
            ) = validate_reasoning_skill_result(skill_request, result)
        except ReasoningSkillUnavailable as error:
            if error.rejected_candidate is not None:
                if error.rejected_native_session_ref is None or error.rejected_detail_code is None:
                    raise OwnerConflict("stage_completion_rejection_invalid")
                self._reject_completion_candidate(
                    unit_ref=run.primary_invocation.invocation_ref, run=run,
                    operation_name="local", native_session_ref=error.rejected_native_session_ref,
                    candidate=error.rejected_candidate,
                    failure_code="reasoning_local_result_contract_invalid",
                    detail_code=error.rejected_detail_code,
                    feedback=error.rejected_feedback or None,
                )
                self._clear_transient_error()
                return _CycleStep(True)
            self._set_transient_error_from(error)
            return _CycleStep(False)
        except RecoverableReasoningSkillCandidateError as error:
            if result is None:
                self._transient_error = str(error)
                return _CycleStep(False, provider_boundary_attempted=False)
            failure_code = "reasoning_local_result_contract_invalid"
            self._reject_completion_candidate(
                unit_ref=unit_ref,
                run=run,
                operation_name="local",
                native_session_ref=result.primary_session_ref,
                candidate=asdict(result),
                failure_code=failure_code,
                detail_code=error.diagnostic,
            )
            self._clear_transient_error()
            return _CycleStep(True, provider_boundary_attempted=False)
        except (ContractViolation, ReasoningSkillContractError) as error:
            self._transient_error = _contract_error_diagnostic(error)
            return _CycleStep(False, provider_boundary_attempted=False)
        from meta_research.owners.common import deterministic_short_ref
        review = result.review_document()
        submission_ref = deterministic_short_ref(
            "reasoning_submission",
            {
                "request_ref": request.request_ref,
                "attempt_ref": run.attempt_ref,
                "fence_ref": run.fence_ref,
                "final_output_hash": final_output_hash,
                "review_hash": review_hash,
            },
        )
        completion_operation = self._bind_completion_conditions(
            operation, submission_ref, result.outcome_document(),
            result.reviewed_draft, review,
        )
        execution = self._agent_runtime.record_reasoning_attempt_execution(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            submission_ref=submission_ref,
            native_session_ref=result.primary_session_ref,
            runtime_binding=run.runtime_binding,
            outcome=result.outcome_document(),
            reviewed_draft=result.reviewed_draft,
            review=review,
            idempotency_key=_operation_key(
                "reasoning-execute", run.run_ref, run.attempt_ref
            ),
        )
        if canonical_hash(execution.outcome) != final_output_hash or (
            canonical_hash(execution.reviewed_draft) != draft_hash
        ):
            raise OwnerConflict("reasoning_execution_material_mismatch")
        self._transient_error = None
        finish_job = getattr(self._provider, "finish_job", None)
        if callable(finish_job):
            finish_job(completion_operation.job_ref if completion_operation is not None else job_ref)
        return _CycleStep(True, provider_boundary_attempted=False)

    def _skill_request(
        self,
        request: StageRunRequest,
        run: ReasoningStageRun,
        *,
        job_ref: str | None = None,
        replayable_primary_attempts: tuple[tuple[str, str, int], ...] = (),
        replayable_continuation_attempts: tuple[tuple[str, str, int], ...] = (),
    ) -> ReasoningSkillRequest:
        replacement_context = self._agent_runtime.query_stage_native_replacement_context(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref
        )
        (
            predecessor_candidate_ref,
            owner_rejection_receipt_ref,
            owner_rejection_kind,
            owner_feedback,
        ) = self._owner_rejection_context(
            request, run, replacement_context=replacement_context
        )
        accepted_content = self._research_memory.read_question_content(
            request.accepted_question.content_ref, request.accepted_question.content_hash
        )
        research_time_snapshot, research_time_budget_revision = (
            _live_research_time_snapshot(
                run.runtime_binding.harness_adapter_ref,
                self._advancement_engine,
                request.accepted_question.quest_ref,
            )
        )
        from meta_research.idea_skill import enrich_replacement_context_with_rg_rejection
        from meta_research.rg_overview import build_rg_overview
        from meta_research.target_result_summary import project_target_result_summaries_for_commits
        rg_overview = build_rg_overview(
            self._research_graph,
            self._research_memory,
            quest_ref=request.accepted_question.quest_ref,
            current_question_ref=request.accepted_question.question_ref,
            human_collaboration=self._human_guidance,
        )
        closure_commit_refs: list[str] = []
        for entry in request.context_pack.get("accepted_target_commit_closures", ()):
            if isinstance(entry, dict) and isinstance(entry.get("target_commit_ref"), str):
                closure_commit_refs.append(entry["target_commit_ref"])
        target_result_summaries = project_target_result_summaries_for_commits(
            self._research_graph,
            closure_commit_refs,
            quest_ref=request.accepted_question.quest_ref,
            limit=12,
        ) or None
        query_domain_decision = (
            self._research_graph.query_reasoning_scientific_decision
            if run.predecessor_autonomous_checkpoint is not None
            else self._research_graph.query_reasoning_outcome_decision
        )
        domain_decision = (
            query_domain_decision(predecessor_candidate_ref)
            if owner_rejection_kind == "domain" and predecessor_candidate_ref is not None
            else None
        )
        predecessor_completion_rejection = self._predecessor_completion_rejection(
            request
        )
        query_provider_feedback = getattr(
            self._agent_runtime, "query_stage_provider_correction_feedback", None
        )
        query_bound_idea = getattr(
            self._advancement_engine, "query_cycle_bound_idea_set_ref", None
        )
        current_cycle_idea_set_ref = (
            query_bound_idea(request.cycle_ref) if callable(query_bound_idea) else None
        )
        quest_ref = request.accepted_question.quest_ref

        def _evidence_ref_resolver(ref: str, path: str) -> object:
            return resolve_quest_evidence_ref(
                quest_ref,
                ref,
                research_graph=self._research_graph,
                research_memory=self._research_memory,
                human_collaboration=self._human_guidance,
                path=path,
            )

        return ReasoningSkillRequest(
            native_replacement_context=enrich_replacement_context_with_rg_rejection(
                replacement_context,
                decision=domain_decision,
                submission_ref=predecessor_candidate_ref,
                query_decision=query_domain_decision,
            ),
            stage_request_ref=request.request_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            cycle_ref=request.cycle_ref,
            question_ref=request.accepted_question.question_ref,
            quest_ref=request.accepted_question.quest_ref,
            goal_revision_ref=self._goal_revision_ref(request),
            foreground_epoch=request.epoch,
            context_pack_ref=request.context_pack_ref,
            context_pack_hash=request.context_pack_hash,
            context_pack=request.context_pack,
            accepted_question_content=accepted_content,
            frozen_evidence_closure=_frozen_evidence_closure(request.context_pack, revision_reader=self._research_memory.query_question_literature_revision_ref),
            root_session_ref=run.root_session_ref,
            runtime_binding=run.runtime_binding,
            historical_evidence_resolver=(
                lambda cited_ref, _quest_ref=request.accepted_question.quest_ref: (
                    self._research_graph.resolve_reasoning_historical_evidence_leaf(
                        quest_ref=_quest_ref, ref=cited_ref
                    )
                )
            ),
            native_session_ref=run.native_session_ref,
            predecessor_candidate_ref=predecessor_candidate_ref,
            owner_rejection_receipt_ref=owner_rejection_receipt_ref,
            owner_rejection_kind=owner_rejection_kind,
            owner_feedback=owner_feedback,
            predecessor_material_outcome_hash=(
                None if run.predecessor_execution is None else run.predecessor_execution.material_outcome_hash
            ),
            job_ref=job_ref,
            research_time_budget_revision=research_time_budget_revision,
            research_time_snapshot=research_time_snapshot,
            predecessor_completion_rejection=predecessor_completion_rejection,
            replayable_primary_attempts=replayable_primary_attempts,
            replayable_continuation_attempts=replayable_continuation_attempts,
            rg_overview=rg_overview,
            target_result_summaries=target_result_summaries,
            provider_feedback=(
                query_provider_feedback(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                )
                if callable(query_provider_feedback)
                else None
            ),
            current_cycle_idea_set_ref=current_cycle_idea_set_ref,
            evidence_ref_resolver=(
                _evidence_ref_resolver
                if hasattr(self._research_graph, "_database")
                else None
            ),
        )

    def _predecessor_completion_rejection(
        self, request: StageRunRequest
    ) -> dict[str, object] | None:
        if request.epoch <= 1 or self._human_guidance is None:
            return None
        query = getattr(self._human_guidance, "query_quest_completion_contexts", None)
        if not callable(query):
            return None
        contexts = query()
        if not isinstance(contexts, (list, tuple)):
            return None
        quest_ref = request.accepted_question.quest_ref
        latest: tuple[int, dict[str, object]] | None = None
        for ctx in contexts:
            if not isinstance(ctx, dict):
                continue
            source = ctx.get("source")
            human = ctx.get("human_confirmation")
            decision = human.get("decision") if isinstance(human, dict) else None
            if (
                not isinstance(source, dict)
                or not isinstance(decision, dict)
                or source.get("quest_ref") != quest_ref
                or source.get("cycle_ref") != request.cycle_ref
                or type(source.get("foreground_epoch")) is not int
                or cast(int, source["foreground_epoch"]) >= request.epoch
                or decision.get("decision") != "rejected"
            ):
                continue
            epoch = cast(int, source["foreground_epoch"])
            if latest is None or epoch >= latest[0]:
                receipt = decision.get("receipt")
                receipt_ref = (
                    receipt.get("receipt_ref")
                    if isinstance(receipt, dict)
                    else getattr(receipt, "receipt_ref", None)
                )
                latest = (
                    epoch,
                    {
                        "candidate_completion_ref": ctx.get("candidate_completion_ref"),
                        "rejected_foreground_epoch": epoch,
                        "reason": decision.get("reason"),
                        "receipt_ref": receipt_ref,
                    },
                )
        return None if latest is None else latest[1]

    def _owner_rejection_context(
        self,
        request: StageRunRequest,
        run: ReasoningStageRun,
        *,
        replacement_context: dict[str, object] | None = None,
    ) -> tuple[str | None, str | None, str | None, tuple[str, ...]]:
        predecessor = run.predecessor_execution
        rejection_receipt = run.rejection_receipt
        completion_rejection = run.completion_rejection
        predecessor_checkpoint = run.predecessor_autonomous_checkpoint
        checkpoint_rejection_receipt = run.checkpoint_rejection_receipt
        if (predecessor is None) != (rejection_receipt is None) or (
            (predecessor_checkpoint is None) != (checkpoint_rejection_receipt is None)
        ):
            raise OwnerConflict("rejection_lineage_incomplete")
        if predecessor is not None and predecessor_checkpoint is not None:
            raise OwnerConflict("rejection_lineage_invalid")
        domain_feedback: tuple[str, ...] = ()
        domain_candidate_ref: str | None = None
        domain_receipt_ref: str | None = None
        if predecessor is not None and rejection_receipt is not None:
            decision = self._research_graph.query_reasoning_outcome_decision(
                predecessor.submission_ref
            )
            if (
                decision is None
                or decision.decision != "rejected"
                or decision.receipt != rejection_receipt
                or decision.request_ref != request.request_ref
                or decision.run_ref != run.run_ref
                or decision.attempt_ref != predecessor.attempt_ref
                or decision.fence_ref != predecessor.fence_ref
                or not decision.feedback
                or (run.native_session_ref is None and replacement_context is None)
            ):
                raise OwnerConflict("rejection_lineage_invalid")
            domain_feedback = decision.feedback
            domain_candidate_ref = predecessor.submission_ref
            domain_receipt_ref = rejection_receipt.receipt_ref

        if predecessor_checkpoint is not None and checkpoint_rejection_receipt is not None:
            candidate, decision = self._accepted_checkpoint_facts(
                predecessor_checkpoint.checkpoint_ref
            )
            if (
                candidate is None
                or decision is None
                or decision.decision != "rejected"
                or decision.receipt != checkpoint_rejection_receipt
                or decision.request_ref != request.request_ref
                or decision.run_ref != run.run_ref
                or decision.attempt_ref != predecessor_checkpoint.attempt_ref
                or decision.fence_ref != predecessor_checkpoint.fence_ref
                or decision.checkpoint_ref != predecessor_checkpoint.checkpoint_ref
                or decision.submission_ref != candidate.submission_ref
                or decision.content_ref != candidate.content_ref
                or predecessor_checkpoint.request_ref != request.request_ref
                or predecessor_checkpoint.run_ref != run.run_ref
                or (
                    run.native_session_ref is not None
                    and predecessor_checkpoint.native_session_ref != run.native_session_ref
                )
                or not reasoning_bindings_compatible(
                    predecessor_checkpoint.runtime_binding, run.runtime_binding
                )
                or not decision.feedback
                or (run.native_session_ref is None and replacement_context is None)
            ):
                raise OwnerConflict("rejection_lineage_invalid")
            domain_feedback = decision.feedback
            domain_candidate_ref = candidate.submission_ref
            domain_receipt_ref = checkpoint_rejection_receipt.receipt_ref

        completion_feedback: tuple[str, ...] = ()
        if completion_rejection is not None:
            if (
                not completion_rejection.feedback
                or run.native_session_ref is None
                or completion_rejection.request_ref != request.request_ref
                or completion_rejection.run_ref != run.run_ref
                or completion_rejection.stage != "reasoning"
                or completion_rejection.successor_attempt_ref != run.attempt_ref
                or completion_rejection.root_session_ref != run.root_session_ref
                or completion_rejection.native_session_ref
                != run.native_session_ref
                or run.technical_predecessor_attempt_ref
                != completion_rejection.attempt_ref
            ):
                raise OwnerConflict("completion_rejection_lineage_invalid")
            # The Owner verifies this candidate's hash and receipt on read.
            # Oversized diagnostics use that existing durable payload instead
            # of exceeding the bounded feedback summary fields.
            completion_feedback = tuple(cast(list[str] | tuple[str, ...], completion_rejection.candidate.get(
                "diagnostic_feedback", completion_rejection.feedback
            )))
        if domain_candidate_ref is not None or completion_rejection is not None:
            return (
                (
                    completion_rejection.candidate_ref
                    if completion_rejection is not None
                    else domain_candidate_ref
                ),
                (
                    completion_rejection.receipt.receipt_ref
                    if completion_rejection is not None
                    else domain_receipt_ref
                ),
                "domain" if domain_candidate_ref is not None else "completion",
                domain_feedback + completion_feedback,
            )

        if (
            run.attempt_generation != 1
            and run.technical_predecessor_attempt_ref is None
        ) or (run.primary_draft is not None and run.native_session_ref is None):
            raise OwnerConflict("attempt_lineage_invalid")
        return None, None, None, ()

    def _finalize_autonomous_creation_deterministically(
        self,
        request: StageRunRequest,
        run: ReasoningStageRun,
        checkpoint,
        continuation: dict[str, object],
        candidate,
        creation_result: dict[str, object],
    ) -> _CycleStep:
        """Deterministically assemble final Reasoning output after DeepFetch creation (zero 3rd LLM call)."""
        anchor = creation_result.get("question_anchor")
        presence = creation_result.get("graph_presence_fact")
        research_state = creation_result.get("question_research_state_fact")
        accepted_question_ref = (
            anchor.get("question_ref") if isinstance(anchor, dict) else None
        )
        if (
            not isinstance(accepted_question_ref, str)
            or not accepted_question_ref
            or not isinstance(presence, dict)
            or presence.get("question_ref") != accepted_question_ref
            or presence.get("value") != "present"
            or presence.get("is_current") is not True
            or not isinstance(research_state, dict)
            or research_state.get("question_ref") != accepted_question_ref
            or research_state.get("value") != "open"
            or research_state.get("is_current") is not True
        ):
            raise OwnerConflict("reasoning_autonomous_resume_lineage_invalid")

        skill_request = self._skill_request(request, run)
        decision_payload = continuation.get("decision") if isinstance(continuation.get("decision"), dict) else {}
        stored_transition = decision_payload.get("transition")
        revised_checkpoint = decision_payload.get("final_output")
        if not isinstance(revised_checkpoint, dict):
            revised_checkpoint = checkpoint.checkpoint
        turn_outcome = deepcopy(
            cast(
                dict[str, object],
                getattr(candidate, "scientific_outcome", None)
                or revised_checkpoint.get("scientific_outcome"),
            )
        )
        scope = (
            revised_checkpoint.get("autonomous_scope")
            if isinstance(revised_checkpoint.get("autonomous_scope"), dict)
            else {}
        )
        if isinstance(stored_transition, dict):
            transition = deepcopy(stored_transition)
        else:
            entry_stage = scope.get("entry_stage") if scope.get("entry_stage") in NEW_QUESTION_ENTRY_STAGES else "idea"
            transition = {
                "kind": "next_cycle",
                "cycle_focus": str(
                    (scope.get("question_blueprint") or {}).get("title")
                    if isinstance(scope.get("question_blueprint"), dict)
                    else "Follow up created question"
                ),
                "entry_stage": entry_stage,
                "target_question_ref": NEW_QUESTION_PLACEHOLDER,
                "reuse_idea_set_ref": None,
            }

        target_was_new = (
            transition.get("kind") == "next_cycle"
            and transition.get("target_question_ref") == NEW_QUESTION_PLACEHOLDER
        )
        if target_was_new:
            transition["target_question_ref"] = accepted_question_ref

        final_output = _build_final_output_from_outcome_and_transition(
            skill_request,
            turn_outcome,
            transition,
            new_question=None,
            issued_outcome_ref=cast(str | None, turn_outcome.get("outcome_ref")),
            created_question_ref=accepted_question_ref,
        )
        final_output_hash = canonical_hash(final_output)
        review = {
            "schema_ref": "meta-research/reasoning-review/v1",
            "reviewed_draft_hash": checkpoint.checkpoint_hash,
            "final_output_hash": final_output_hash,
        }
        review_hash = canonical_hash(review)
        from meta_research.owners.common import deterministic_short_ref
        submission_ref = deterministic_short_ref(
            "reasoning_submission",
            {
                "request_ref": request.request_ref,
                "attempt_ref": run.attempt_ref,
                "fence_ref": run.fence_ref,
                "final_output_hash": final_output_hash,
                "review_hash": review_hash,
            },
        )
        if self._human_guidance is not None and isinstance(final_output.get("candidate_completion"), dict):
            operation = StageGuidanceOperation(
                GuidanceRuntimeScope(
                    "reasoning", run.run_ref, run.attempt_ref,
                    run.root_session_ref, run.fence_ref, run.runtime_binding_hash,
                ),
                run.primary_invocation.operation_ref + ":creation-final",
                "primary",
                run.primary_invocation.invocation_ref,
            )
            self._bind_completion_conditions(
                operation, submission_ref, final_output, checkpoint.checkpoint, review
            )
        execution = self._agent_runtime.record_reasoning_attempt_execution(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            submission_ref=submission_ref,
            native_session_ref=run.native_session_ref,
            runtime_binding=run.runtime_binding,
            outcome=final_output,
            reviewed_draft=checkpoint.checkpoint,
            review=review,
            idempotency_key=_operation_key(
                "reasoning-autonomous-finalize", run.run_ref, run.attempt_ref, accepted_question_ref
            ),
        )
        if (
            canonical_hash(execution.outcome) != final_output_hash
            or canonical_hash(execution.reviewed_draft) != checkpoint.checkpoint_hash
        ):
            raise OwnerConflict("reasoning_execution_material_mismatch")
        self._clear_transient_error()
        return _CycleStep(True, provider_boundary_attempted=False)

    def _freeze_completion_operation(self, run, job_ref, name, unit_ref):
        if self._human_guidance is None:
            return None
        operation = StageGuidanceOperation(
            GuidanceRuntimeScope(
                "reasoning", run.run_ref, run.attempt_ref,
                run.root_session_ref, run.fence_ref, run.runtime_binding_hash,
            ),
            job_ref, name, unit_ref,
        )
        self._human_guidance.freeze_operation_guidance(operation)
        return operation

    def _bind_completion_conditions(
        self, operation, submission_ref, output, reviewed_draft, review,
    ) -> StageGuidanceOperation | None:
        if operation is not None and isinstance(output.get("candidate_completion"), dict):
            return self._human_guidance.bind_reasoning_completion_conditions(
                operation=operation, submission_ref=submission_ref, output=output,
                payload_hash=canonical_hash({
                    "schema_ref": REASONING_ATTEMPT_EXECUTION_SCHEMA,
                    "outcome": output, "reviewed_draft": reviewed_draft,
                    "review": review,
                }),
            )

    def _finish_provider_job(self, job_ref: str) -> None:
        finish_job = getattr(self._provider, "finish_job", None)
        if callable(finish_job):
            finish_job(job_ref)

    def _reject_completion_candidate(
        self,
        *,
        unit_ref: str,
        run: ReasoningStageRun,
        operation_name: str,
        native_session_ref: str,
        candidate: dict[str, object],
        failure_code: str,
        detail_code: str,
        feedback: tuple[str, ...] | None = (),
        continuation_phase: str | None = None,
    ) -> None:
        from meta_research.idea_skill import _bound_feedback_item

        diagnostic = ReasoningContractError(detail_code)
        raw_feedback = tuple(
            item.strip()
            for item in (feedback or ())
            if isinstance(item, str) and item.strip()
        )
        if raw_feedback:
            correction = raw_feedback
        elif diagnostic.diagnostic != diagnostic.detail_code:
            correction = (diagnostic.diagnostic,)
        else:
            correction = (
                "Return a corrected structured completion that satisfies "
                f"{diagnostic.detail_code}, then resubmit it in this Root Session.",
            )
        if continuation_phase is not None:
            bounded_continuation = tuple(
                _bound_feedback_item(item) for item in correction[:32]
            )
            job_ref = self._agent_runtime.record_reasoning_continuation_rejection(
                checkpoint_ref=run.autonomous_checkpoint.checkpoint_ref,
                phase=continuation_phase,
                unit_ref=unit_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                native_session_ref=native_session_ref,
                candidate=candidate,
                failure_code=failure_code,
                detail_code=diagnostic.detail_code,
                feedback=bounded_continuation,
            )
            self._finish_provider_job(job_ref)
            return
        rejected_candidate: dict[str, object] = {"phase": operation_name, "result": candidate}
        if len(correction) > 32 or any(len(item) > 4096 for item in correction):
            rejected_candidate["diagnostic_feedback"] = list(correction)
            correction = tuple(
                _bound_feedback_item(item) for item in correction[:32]
            )
        reject = (self._agent_runtime.reject_stage_local_candidate
                  if operation_name == "local" else self._agent_runtime.reject_stage_completion_candidate)
        source = ({"primary_draft_hash": run.primary_draft.draft_hash}
                  if operation_name == "local" else {})
        reject(
            **source,
            unit_ref=run.primary_invocation.invocation_ref if operation_name == "local" else unit_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            native_session_ref=native_session_ref,
            candidate=rejected_candidate,
            reason_code=failure_code,
            detail_code=diagnostic.detail_code,
            feedback=correction,
        )

    def _accepted_checkpoint_facts(self, checkpoint_ref: str):
        candidate = (
            self._research_memory.query_reasoning_scientific_candidate_by_checkpoint_ref(
                checkpoint_ref
            )
        )
        if candidate is None:
            return None, None
        decision = self._research_graph.query_reasoning_scientific_decision(
            candidate.submission_ref
        )
        return candidate, decision

    def _ready_autonomous_creation(
        self, checkpoint_ref: str
    ) -> dict[str, object] | None:
        if self._autonomous_creation is None:
            return None
        query = getattr(self._autonomous_creation, "query", None)
        if not callable(query):
            raise OwnerConflict("autonomous_creation_query_unavailable")
        current = query(checkpoint_ref)
        if not isinstance(current, dict):
            return None
        checkpoint = current.get("checkpoint")
        if (
            current.get("status") != "ready_for_reasoning_resume"
            or not isinstance(checkpoint, dict)
            or checkpoint.get("ref") != checkpoint_ref
        ):
            return None
        return current

    def query_current(self) -> dict[str, object]:
        current = self._discover_projection_cycle()
        if current is None:
            return _not_eligible_projection(
                cycle_ref=None,
                question_ref=None,
                reason_code="accepted_cycle_unavailable",
            )
        request = self._advancement_engine.query_reasoning_stage_request(
            current.cycle_ref
        )
        if request is None:
            foreground = self._advancement_engine.query_foreground(
                current.question.quest_ref
            )
            if not _is_current_reasoning_foreground(
                foreground, current.cycle_ref
            ):
                return _not_eligible_projection(
                    cycle_ref=current.cycle_ref,
                    question_ref=current.question.question_ref,
                    reason_code="reasoning_route_unavailable",
                )
            return {
                "eligibility": {
                    "status": "eligible",
                    "cycle_ref": current.cycle_ref,
                    "question_ref": current.question.question_ref,
                    "reason": None,
                    "next_stage": "Reasoning",
                },
                "stage_run_request": None,
                "run": None,
                "autonomous_creation_checkpoint": None,
                "reasoning_acceptance": _not_attempted_acceptance(),
                "transition": {"status": "not_attempted"},
                "stage_commit": None,
            }
        run = self._agent_runtime.query_reasoning_stage_run(request.request_ref)
        commit = self._advancement_engine.query_reasoning_stage_commit(
            request.request_ref
        )
        execution = None if run is None else run.execution
        lineage_execution = execution
        if lineage_execution is None and run is not None:
            lineage_execution = run.predecessor_execution
        content, decision = self._accepted_facts(lineage_execution)
        autonomous_checkpoint = (
            None
            if run is None or run.autonomous_checkpoint is None
            else self._public_autonomous_checkpoint(run)
        )
        return {
            "eligibility": {
                "status": "consumed" if commit is not None else "requested",
                "cycle_ref": current.cycle_ref,
                "question_ref": current.question.question_ref,
                "reason": None,
                "next_stage": "Reasoning",
            },
            "stage_run_request": _public_request(request),
            "run": None if run is None else _public_run(run),
            "autonomous_creation_checkpoint": autonomous_checkpoint,
            "reasoning_acceptance": _public_acceptance(
                lineage_execution, content, decision
            ),
            "transition": self._public_transition_for_decision(content, decision),
            "stage_commit": (
                None
                if commit is None
                else _public_commit(commit, content=content, decision=decision)
            ),
        }

    def _public_transition_for_decision(
        self,
        content: AcceptedReasoningContent | None,
        decision,
    ) -> dict[str, object]:
        transition = _public_transition(content, decision)
        if (
            decision is not None
            and decision.decision == "accepted"
            and decision.outcome_ref is not None
        ):
            try:
                binding = self._research_graph.query_reasoning_transition_binding(
                    decision.outcome_ref,
                    decision.receipt,
                )
            except OwnerConflict:
                binding = None
            if isinstance(binding, dict) and isinstance(binding.get("transition"), dict):
                resolved = dict(cast(dict[str, object], binding["transition"]))
                resolved["status"] = transition.get("status", "proposed")
                resolved["ref"] = transition.get("ref")
                resolved["hash"] = transition.get("hash")
                return resolved
        return transition

    def _public_autonomous_checkpoint(
        self, run: ReasoningStageRun
    ) -> dict[str, object]:
        checkpoint = run.autonomous_checkpoint
        if checkpoint is None:
            raise OwnerConflict("reasoning_autonomous_checkpoint_missing")
        candidate, decision = self._accepted_checkpoint_facts(
            checkpoint.checkpoint_ref
        )
        scope_acceptance: dict[str, object] = {
            "status": "awaiting_content",
            "content": {"status": "not_attempted"},
            "domain": {"status": "not_attempted"},
        }
        status = "awaiting_content"
        if candidate is not None:
            status = "awaiting_domain"
            scope_acceptance = {
                "status": "awaiting_domain",
                "content": {
                    "status": "accepted",
                    "content_ref": candidate.content_ref,
                    "receipt": candidate.receipt.as_public_dict(),
                },
                "domain": {"status": "not_attempted"},
            }
        if decision is not None:
            if decision.decision == "accepted":
                status = "source_accepted"
                scope_acceptance["status"] = "accepted"
                scope_acceptance["domain"] = {
                    "status": "accepted",
                    "outcome_ref": decision.outcome_ref,
                    "receipt": decision.receipt.as_public_dict(),
                }
            else:
                status = "source_rejected"
                scope_acceptance["status"] = "rejected"
                scope_acceptance["domain"] = {
                    "status": "rejected",
                    "reason": {
                        "code": decision.reason_code
                        or "reasoning_scientific_candidate_requires_revision"
                    },
                    "feedback": list(decision.feedback),
                    "receipt": decision.receipt.as_public_dict(),
                }
        return {
            **checkpoint.checkpoint,
            "status": status,
            "checkpoint_ref": checkpoint.checkpoint_ref,
            "checkpoint_hash": checkpoint.checkpoint_hash,
            "review_hash": checkpoint.review_hash,
            "receipt": checkpoint.receipt.as_public_dict(),
            "scope_acceptance": scope_acceptance,
        }

    def _accepted_facts(self, execution: AttemptExecution | None):
        if execution is None:
            return None, None
        content = self._research_memory.query_reasoning_content(
            execution.submission_ref
        )
        if content is None:
            return None, None
        decision = self._research_graph.query_reasoning_outcome_decision(
            execution.submission_ref
        )
        return content, decision

    def _goal_revision_ref(self, request: StageRunRequest) -> str:
        from meta_research.owners.quest_goals import initial_goal_revision_ref

        research_context = request.context_pack.get("research_context")
        if isinstance(research_context, dict):
            frozen = research_context.get("goal_revision_ref")
            if isinstance(frozen, str) and frozen:
                return frozen
            nested_goal = research_context.get("quest_goal_revision")
            if isinstance(nested_goal, dict):
                nested_ref = nested_goal.get("goal_revision_ref")
                if isinstance(nested_ref, str) and nested_ref:
                    return nested_ref
        top_frozen = request.context_pack.get("goal_revision_ref")
        if isinstance(top_frozen, str) and top_frozen:
            return top_frozen
        frozen_goal_obj = request.context_pack.get("quest_goal_revision")
        if isinstance(frozen_goal_obj, dict):
            nested_ref = frozen_goal_obj.get("goal_revision_ref")
            if isinstance(nested_ref, str) and nested_ref:
                return nested_ref
        quest_ref = request.accepted_question.quest_ref
        query_current = getattr(self._research_graph, "query_current_quest_goal_revision", None)
        if callable(query_current):
            current = query_current(quest_ref)
            if isinstance(current, dict):
                seq = current.get("sequence", 0)
                if seq == 0 and isinstance(current.get("goal_revision_ref"), str) and current["goal_revision_ref"]:
                    return str(current["goal_revision_ref"])
                if seq != 0:
                    raise OwnerConflict("reasoning_quest_goal_unavailable")
        quest = self._research_graph.query_quest_by_ref(quest_ref)
        if quest is None:
            raise OwnerConflict("reasoning_quest_goal_unavailable")
        return initial_goal_revision_ref(quest)

    def _assert_request_current(
        self,
        request: StageRunRequest,
        current: _CurrentCycle,
        epoch: int,
    ) -> None:
        if (
            request.stage != "reasoning"
            or request.cycle_ref != current.cycle_ref
            or request.epoch != epoch
            or request.accepted_question != current.question.as_binding()
            or canonical_hash(request.context_pack) != request.context_pack_hash
        ):
            raise OwnerConflict("reasoning_stage_request_eligibility_invalid")

    def _discover_active_cycles(self) -> tuple[_CurrentCycle, ...]:
        values: list[_CurrentCycle] = []
        for foreground in self._advancement_engine.query_active_foregrounds(
            stage="reasoning"
        ):
            try:
                question = self._research_graph.query_question_by_ref(
                    cast(str, foreground["question_ref"])
                )
                if question is None or question.quest_ref != foreground["quest_ref"]:
                    raise OwnerConflict("reasoning_cycle_index_invalid")
            except OwnerConflict as error:
                LOGGER.warning(
                    "reasoning_stage discovery isolated quest_ref=%s cycle_ref=%s error_code=%s",
                    foreground.get("quest_ref"),
                    foreground.get("cycle_ref"),
                    error.code,
                )
                self._transient_error = self._transient_error or error.code
                continue
            values.append(
                _CurrentCycle(
                    cast(int, foreground["epoch"]),
                    cast(str, foreground["cycle_ref"]),
                    question,
                )
            )
        return tuple(values)

    def _discover_projection_cycle(self) -> _CurrentCycle | None:
        active = self._discover_active_cycles()
        if active:
            return active[-1]
        historical = [
            event
            for event in self._feed.read_event_type(_STAGE_REQUEST_EVENT)
            if event.payload.get("stage") == "reasoning"
        ]
        if historical:
            # Events select a display candidate; AE/RG still authenticate it.
            event = max(historical, key=lambda value: value.revision)
            cycle_ref = event.payload.get("cycle_ref")
            if not isinstance(cycle_ref, str) or not cycle_ref:
                raise OwnerConflict("reasoning_cycle_index_invalid")
            request = self._advancement_engine.query_reasoning_stage_request(
                cycle_ref
            )
            if request is None:
                raise OwnerConflict("reasoning_cycle_index_invalid")
            question = self._research_graph.query_question_by_ref(
                request.accepted_question.question_ref
            )
            if (
                question is None
                or question.as_binding() != request.accepted_question
            ):
                raise OwnerConflict("reasoning_cycle_index_invalid")
            return _CurrentCycle(event.revision, cycle_ref, question)

        # Before AE emits the Reasoning request, the initial-cycle event is a
        # routing index only; current AE/RG reads remain authoritative.
        candidates: list[_CurrentCycle] = []
        for event in self._feed.read_event_type(_CYCLE_EVENT):
            cycle_ref = event.payload.get("cycle_ref")
            question_ref = event.payload.get("question_ref")
            if not isinstance(cycle_ref, str) or not isinstance(question_ref, str):
                raise OwnerConflict("reasoning_cycle_index_invalid")
            foreground = next(
                (
                    value
                    for value in self._advancement_engine.query_active_foregrounds(
                        stage="reasoning"
                    )
                    if value.get("cycle_ref") == cycle_ref
                ),
                None,
            )
            if foreground is None:
                continue
            question = self._research_graph.query_question_by_ref(question_ref)
            if question is None or question.quest_ref != foreground["quest_ref"]:
                raise OwnerConflict("reasoning_cycle_index_invalid")
            candidates.append(_CurrentCycle(event.revision, cycle_ref, question))
        return None if not candidates else candidates[-1]


def _live_research_time_snapshot(
    adapter_ref: str,
    advancement_engine: object,
    quest_ref: str,
) -> tuple[dict[str, object] | None, str | None]:
    """Capture one owner budget snapshot and revision before a live provider turn."""

    if adapter_ref.startswith("test"):
        return None, None
    reader = getattr(advancement_engine, "query_research_time", None)
    if not callable(reader):
        return None, RESEARCH_TIME_BUDGET_UNKNOWN
    try:
        snapshot = reader(quest_ref)
    except Exception:
        return None, RESEARCH_TIME_BUDGET_UNKNOWN
    if not isinstance(snapshot, dict):
        return None, RESEARCH_TIME_BUDGET_UNKNOWN
    revision = snapshot.get("budget_revision")
    if not isinstance(revision, str) or not revision:
        return None, RESEARCH_TIME_BUDGET_UNKNOWN
    return dict(snapshot), revision


def _live_research_time_budget_revision(
    adapter_ref: str,
    advancement_engine: object,
    quest_ref: str,
) -> str | None:
    """Return the owner budget revision a live provider turn must echo."""

    return _live_research_time_snapshot(
        adapter_ref, advancement_engine, quest_ref
    )[1]


def _is_current_reasoning_foreground(
    foreground: dict[str, object] | None,
    cycle_ref: str,
) -> bool:
    return bool(
        foreground is not None
        and foreground.get("cycle_ref") == cycle_ref
        and foreground.get("stage") == "reasoning"
        and foreground.get("status") == "active"
        and type(foreground.get("epoch")) is int
        and cast(int, foreground["epoch"]) >= 1
    )


def _contract_error_diagnostic(error: BaseException) -> str:
    if isinstance(error, ContractViolation):
        return f"{error.code}: {error.path}: {error.message}" if error.path else f"{error.code}: {error.message}"
    if isinstance(error, ReasoningContractError):
        return error.diagnostic
    return str(error)


def _wire_outcome_from_assembled(outcome: dict[str, object]) -> dict[str, object]:
    return {field: deepcopy(outcome[field]) for field in SCIENTIFIC_OUTCOME_CONTENT_FIELDS if field in outcome}


def _build_final_output_from_outcome_and_transition(
    request: ReasoningSkillRequest,
    turn_outcome: dict[str, object],
    transition: dict[str, object],
    *,
    new_question: dict[str, object] | None = None,
    issued_outcome_ref: str | None = None,
    created_question_ref: str | None = None,
) -> dict[str, object]:
    wire_payload: dict[str, object] = {
        "outcome": _wire_outcome_from_assembled(turn_outcome),
        "new_question": new_question,
        "transition": transition,
    }
    assembled = assemble_reasoning_authoritative_metadata(
        wire_payload,
        frozen_research_context=cast(dict[str, object], request.context_pack["research_context"]),
        stage_run_request_ref=request.stage_request_ref,
        foreground_epoch=request.foreground_epoch,
        completion_milestone_basis_refs=completion_milestone_basis_refs(request.context_pack),
        current_cycle_idea_set_ref=request.current_cycle_idea_set_ref,
        issued_outcome_ref=issued_outcome_ref,
    )
    if created_question_ref is not None and isinstance(assembled.get("next_cycle_proposal"), dict):
        assembled["next_cycle_proposal"]["created_question_ref"] = created_question_ref
    return assembled


def _normalize_deepfetch_decision_record(
    request: ReasoningSkillRequest,
    checkpoint: dict[str, object],
    raw_decision: dict[str, object],
    facts: dict[str, object],
) -> dict[str, object]:
    if not isinstance(raw_decision, dict):
        raise ReasoningContractError("reasoning_deepfetch_decision_invalid")
    if set(raw_decision) == {"action", "revised_question", "transition"}:
        normalized = validate_deepfetch_decision_wire(
            raw_decision,
            has_snapshot=facts.get("snapshot_ref") is not None,
            status=cast(str | None, facts.get("status")),
            current_question_ref=request.question_ref,
            current_cycle_idea_set_ref=request.current_cycle_idea_set_ref,
        )
        action = normalized["action"]
        if action == "retry":
            return {
                "action": "retry",
                "final_output": None,
                "revised_question": None,
                "transition": None,
            }
        turn1_outcome = cast(dict[str, object], checkpoint["scientific_outcome"])
        transition = cast(dict[str, object], normalized["transition"])
        if action == "decline":
            # Fresh outcome_ref guarantees zero collision with any candidate row.
            final_output = _build_final_output_from_outcome_and_transition(
                request,
                turn1_outcome,
                transition,
                new_question=None,
                issued_outcome_ref=new_ref("reasoning_outcome"),
            )
            return {
                "action": "decline",
                "final_output": final_output,
                "revised_question": None,
                "transition": transition,
            }
        turn1_scope = cast(dict[str, object], checkpoint["autonomous_scope"])
        effective_question = (
            normalized["revised_question"]
            if normalized["revised_question"] is not None
            else deepcopy(turn1_scope["question_blueprint"])
        )
        new_question_wire = {
            "question": effective_question,
            "why_separate": turn1_scope["why_separate"],
            "acquisition_mode": "deepfetch",
        }
        revised_checkpoint = _build_final_output_from_outcome_and_transition(
            request,
            turn1_outcome,
            transition,
            new_question=new_question_wire,
            issued_outcome_ref=cast(str | None, turn1_outcome.get("outcome_ref")),
        )
        return {
            "action": "create",
            "final_output": revised_checkpoint,
            "revised_question": effective_question,
            "transition": transition,
        }
    if isinstance(raw_decision.get("final_output"), dict):
        assembled = _assemble_provider_document(
            request, cast(dict[str, object], raw_decision["final_output"])
        )
        if raw_decision.get("action") == "create":
            assembled = bind_autonomous_checkpoint_outcome_ref(assembled, checkpoint)
        return {
            **raw_decision,
            "final_output": assembled,
        }
    return dict(raw_decision)


def _assemble_provider_document(
    request: ReasoningSkillRequest, output: dict[str, object],
) -> dict[str, object]:
    if (
        isinstance(output, dict)
        and output.get("schema_ref")
        in {REASONING_STAGE_OUTPUT_SCHEMA_REF, REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF}
        and isinstance(output.get("scientific_outcome"), dict)
    ):
        return output
    try:
        return assemble_reasoning_authoritative_metadata(
            output,
            frozen_research_context=cast(dict[str, object], request.context_pack["research_context"]),
            stage_run_request_ref=request.stage_request_ref,
            foreground_epoch=request.foreground_epoch,
            completion_milestone_basis_refs=completion_milestone_basis_refs(
                request.context_pack
            ),
            current_cycle_idea_set_ref=request.current_cycle_idea_set_ref,
        )
    except (ContractViolation, ReasoningContractError) as error:
        raise RecoverableReasoningSkillCandidateError(_contract_error_diagnostic(error)) from error


def _assemble_provider_result(
    request: ReasoningSkillRequest,
    result: ReasoningSkillResult | ReasoningAutonomousCheckpointResult,
) -> ReasoningSkillResult | ReasoningAutonomousCheckpointResult:
    if isinstance(result, ReasoningAutonomousCheckpointResult):
        return replace(result,
            primary_draft=_assemble_provider_document(request, result.primary_draft),
            reviewed_checkpoint=_assemble_provider_document(request, result.reviewed_checkpoint),
        )
    output = _assemble_provider_document(request, result.outcome_document())
    return replace(result,
        reviewed_draft=_assemble_provider_document(request, result.reviewed_draft),
        scientific_outcome=cast(dict[str, object], output["scientific_outcome"]),
        next_cycle_proposal=cast(dict[str, object] | None, output.get("next_cycle_proposal")),
        candidate_completion=cast(dict[str, object] | None, output.get("candidate_completion")),
    )


def _frozen_evidence_closure(
    context_pack: dict[str, object], *, revision_reader=None,
) -> tuple[dict[str, object], ...]:
    from meta_research.reasoning_literature import reasoning_literature_leaves
    # The complete four-field membership index is transient validation input;
    # it is neither a Provider prompt nor a copy in the frozen ContextPack.
    values = reasoning_literature_leaves(context_pack, revision_reader=revision_reader)
    lit_refs = {
        leaf["ref"] for leaf in values
        if isinstance(leaf, dict) and leaf.get("kind") == "LiteratureRecord" and isinstance(leaf.get("ref"), str)
    }

    try:
        for leaf in plan_evidence_reuse_leaves(context_pack):
            if isinstance(leaf, dict) and leaf.get("kind") == "paper" and leaf.get("ref") in lit_refs:
                continue
            values.append(leaf)
    except ReasoningContractError as error:
        raise OwnerConflict(str(error)) from error

    try:
        for leaf in current_target_evidence_leaves(context_pack):
            if isinstance(leaf, dict) and leaf.get("kind") == "paper" and leaf.get("ref") in lit_refs:
                continue
            values.append(leaf)
    except ReasoningContractError as error:
        raise OwnerConflict(str(error)) from error
    return tuple(values)


def _operation_key(prefix: str, *values: str) -> str:
    return f"{prefix}:{canonical_hash(list(values))}"


def _not_attempted_acceptance() -> dict[str, object]:
    return {
        "status": "not_attempted",
        "content": {"status": "not_attempted"},
        "domain": {"status": "not_attempted"},
    }


def _not_eligible_projection(
    *,
    cycle_ref: str | None,
    question_ref: str | None,
    reason_code: str,
) -> dict[str, object]:
    return {
        "eligibility": {
            "status": "not_eligible",
            "cycle_ref": cycle_ref,
            "question_ref": question_ref,
            "reason": {"code": reason_code},
            "next_stage": None,
        },
        "stage_run_request": None,
        "run": None,
        "autonomous_creation_checkpoint": None,
        "reasoning_acceptance": _not_attempted_acceptance(),
        "transition": {"status": "not_attempted"},
        "stage_commit": None,
    }


def _public_request(request: StageRunRequest) -> dict[str, object]:
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "cycle_ref": request.cycle_ref,
        "stage": "Reasoning",
        "epoch": request.epoch,
        "accepted_question_binding": request.accepted_question.as_dict(),
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "context_pack": request.context_pack,
        "receipt": request.receipt.as_public_dict(),
    }


def _public_acceptance(
    execution: AttemptExecution | None,
    content: AcceptedReasoningContent | None,
    decision,
) -> dict[str, object]:
    if execution is None:
        return _not_attempted_acceptance()
    result: dict[str, object] = {
        "status": "awaiting_content",
        "content": {"status": "not_attempted"},
        "domain": {"status": "not_attempted"},
    }
    if content is None:
        return result
    result["status"] = "awaiting_domain"
    result["content"] = {
        "status": "accepted",
        "content_ref": content.content_ref,
        "receipt": content.receipt.as_public_dict(),
    }
    if decision is None:
        return result
    if decision.decision == "accepted":
        result["status"] = "accepted"
        result["outcome_ref"] = decision.outcome_ref
        result["domain"] = {
            "status": "accepted",
            "outcome_ref": decision.outcome_ref,
            "receipt": decision.receipt.as_public_dict(),
        }
    else:
        reason_code = (
            decision.reason_code or "reasoning_outcome_requires_revision"
        )
        result["status"] = "rejected"
        result["rejection"] = {
            "code": reason_code,
            "feedback": list(decision.feedback),
        }
        result["domain"] = {
            "status": "rejected",
            "reason": {"code": reason_code},
            "receipt": decision.receipt.as_public_dict(),
        }
    return result


def _public_transition(
    content: AcceptedReasoningContent | None,
    decision,
) -> dict[str, object]:
    if content is None or decision is None or decision.decision != "accepted":
        return {"status": "not_attempted"}
    transition = dict(content.transition)
    transition["status"] = "proposed"
    transition["ref"] = content.transition_ref
    transition["hash"] = content.transition_hash
    return transition


def _public_commit(
    commit: StageCommit,
    *,
    content: AcceptedReasoningContent | None,
    decision,
) -> dict[str, object]:
    disposition = commit.disposition
    if (
        commit.stage != "reasoning"
        or commit.outcome_kind != "reasoning_outcome"
        or commit.disposition != "completed"
        or content is None
        or decision is None
        or decision.decision != "accepted"
        or decision.outcome_ref != commit.outcome_ref
    ):
        raise OwnerConflict("reasoning_stage_commit_disposition_invalid")
    return {
        "status": "Completed",
        "commit_ref": commit.commit_ref,
        "stage_commit_ref": commit.commit_ref,
        "request_ref": commit.request_ref,
        "cycle_ref": commit.cycle_ref,
        "stage": "Reasoning",
        "epoch": commit.epoch,
        "run_ref": commit.run_ref,
        "outcome_ref": commit.outcome_ref,
        "outcome_kind": "ScientificOutcome",
        "disposition": disposition,
        "run_completion_receipt": commit.run_completion_receipt.as_public_dict(),
        "outcome_receipt": commit.outcome_receipt.as_public_dict(),
        "receipt": commit.receipt.as_public_dict(),
        "transition_kind": content.transition.get("kind"),
        "transition_ref": content.transition_ref,
    }
