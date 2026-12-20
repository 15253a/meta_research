from __future__ import annotations

import logging
from functools import partial

from meta_research.stage_provider_failure import settle_stage_provider_failure

from meta_research.context_presentation import literature_reference

from dataclasses import asdict, dataclass
from typing import cast

from meta_research.feed import DurableFeed
from meta_research.runtime_binding_compatibility import idea_bindings_compatible
from meta_research.idea_skill import (
    stage_provider,
    IdeaSkillDraft,
    IdeaSkillContractError,
    IdeaSkillProvider,
    IdeaSkillRequest,
    IdeaSkillUnavailable,
    RecoverableIdeaSkillCandidateError,
    review_record,
    validate_idea_skill_draft,
    validate_idea_skill_result,
)
from meta_research.idea_contract import (
    IDEA_CONTEXT_PACK_SCHEMA_V3_REF,
    IDEA_CONTEXT_PACK_SCHEMA_V4_REF,
    material_outcome_hash,
)
from meta_research.owners.advancement_engine import (
    AdvancementEngineInterface,
    StageCommit,
    StageRunRequest,
)
from meta_research.owners.agent_runtime import (
    AgentRuntimeInterface,
    AttemptExecution,
    IdeaStageRun,
)
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.human_collaboration import HumanCollaborationInterface
from meta_research.owners.research_graph import (
    AcceptedQuestion,
    IdeaOutcomeDecision,
    ResearchGraphInterface,
)
from meta_research.owners.research_memory import (
    AcceptedIdeaOutcomeContent,
    ResearchMemoryInterface,
)

LOGGER = logging.getLogger(__name__)

IDEA_CONTEXT_PACK_SCHEMA_REF = "meta-research/idea-context-pack/v2"
_CYCLE_EVENT = "advancement_engine.initial_cycle_activated"


@dataclass(frozen=True)
class _CurrentCycle:
    epoch: int
    cycle_ref: str
    question: AcceptedQuestion


@dataclass(frozen=True)
class _CycleStep:
    advanced: bool
    provider_boundary_attempted: bool = False


class IdeaStageWorker:
    """Stateless application worker for the Idea slice, never a State Owner.

    Every ``process_once`` pass issues at most one Owner command per Cycle. All
    routing decisions are rebuilt from verified Owner queries, so a fresh
    worker can safely resume after any durable boundary and one correcting Run
    cannot starve another Quest.
    """

    def __init__(
        self,
        feed: DurableFeed,
        advancement_engine: AdvancementEngineInterface,
        agent_runtime: AgentRuntimeInterface,
        research_memory: ResearchMemoryInterface,
        research_graph: ResearchGraphInterface,
        provider: IdeaSkillProvider,
        human_collaboration: HumanCollaborationInterface | None = None,
    ) -> None:
        self._feed = feed
        self._advancement_engine = advancement_engine
        self._agent_runtime = agent_runtime
        self._research_memory = research_memory
        self._research_graph = research_graph
        self._provider = provider
        self._human_collaboration = human_collaboration
        self._transient_error: str | None = None
        self._transient_error_classification: str | None = None
        self._provider_cursor_cycle_ref: str | None = None
        self._provider_boundary_attempted: bool = False

    @property
    def transient_error(self) -> str | None:
        """Return the last adapter failure for daemon health, never as truth."""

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

    def start(self, idempotency_key: str) -> dict[str, object]:
        """Freeze the current Question into an AE request and admit its Run."""

        if not idempotency_key or len(idempotency_key) > 128:
            raise OwnerConflict("idempotency_key_invalid")
        current = self._discover_current_cycle()
        if current is None:
            raise OwnerConflict("idea_stage_not_eligible")
        request = self._advancement_engine.query_idea_stage_request(
            current.cycle_ref
        )
        if request is None:
            request = self._advancement_engine.ensure_idea_stage_request(
                cycle_ref=current.cycle_ref,
                accepted_question=current.question.as_binding(),
                context_pack=self._context_pack(current),
                idempotency_key=_operation_key(
                    "idea-request",
                    current.cycle_ref,
                    idempotency_key,
                ),
            )
        run = self._agent_runtime.query_idea_stage_run(request.request_ref)
        if run is None:
            try:
                runtime_binding = stage_provider(self._provider, quest_ref=current.question.quest_ref).runtime_binding()
            except IdeaSkillUnavailable as error:
                self._set_transient_error_from(error)
                return self.query_current()
            self._agent_runtime.admit_idea_stage(
                request,
                _operation_key("idea-admit", request.request_ref),
                runtime_binding=runtime_binding,
            )
        return self.query_current()

    def process_once(self) -> bool:
        """Cross one durable boundary without abandoning an older Quest.

        A provider failure for one cycle must not hide another recoverable
        cycle.  Discovery is only an index; every candidate is revalidated at
        RG and AE before a command is issued.
        """

        if self._agent_runtime.reconcile_pending_provider_cleanup(
            self._provider,
            unit_kinds=("idea_primary",),
        ):
            return True
        advanced = False
        self._clear_transient_error()
        cycles = list(self._discover_cycles())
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
                    "idea_stage cycle isolated quest_ref=%s cycle_ref=%s error_code=%s",
                    current.question.quest_ref,
                    current.cycle_ref,
                    error.code,
                )
                transient_error = transient_error or error.code
                self._provider_cursor_cycle_ref = current.cycle_ref
                if self._provider_boundary_attempted:
                    break
                continue
            if step.advanced:
                advanced = True
            if self._transient_error is not None:
                if transient_error is None:
                    transient_error = self._transient_error
                    transient_error_classification = self._transient_error_classification
                elif transient_error_classification is None and self._transient_error_classification is not None:
                    transient_error_classification = self._transient_error_classification
            # One provider boundary can legitimately consume the full provider
            # deadline. Later provider work belongs to the next daemon pass so
            # the watchdog does not scale with the number of active Cycles.
            if step.provider_boundary_attempted:
                self._provider_cursor_cycle_ref = current.cycle_ref
                break
        self._transient_error = transient_error
        self._transient_error_classification = (
            transient_error_classification if transient_error is not None else None
        )
        return advanced

    def _process_cycle(self, current: _CurrentCycle) -> _CycleStep:
        """Cross at most one Owner boundary for one revalidated cycle."""

        request = self._advancement_engine.query_idea_stage_request(
            current.cycle_ref
        )
        if request is None:
            foreground = self._advancement_engine.query_foreground(
                current.question.quest_ref
            )
            epoch = None if foreground is None else foreground.get("epoch")
            if (
                foreground is None
                or foreground.get("cycle_ref") != current.cycle_ref
                or foreground.get("question_ref") != current.question.question_ref
                or foreground.get("stage") != "idea"
                or foreground.get("status") != "active"
                or type(epoch) is not int
                or epoch != current.epoch
            ):
                return _CycleStep(False)
            self._advancement_engine.ensure_idea_stage_request(
                cycle_ref=current.cycle_ref,
                accepted_question=current.question.as_binding(),
                context_pack=self._context_pack(current),
                idempotency_key=_operation_key(
                    "idea-request",
                    current.cycle_ref,
                    str(epoch),
                    "worker",
                ),
            )
            return _CycleStep(True)
        run = self._agent_runtime.query_idea_stage_run(request.request_ref)
        if run is None:
            try:
                runtime_binding = stage_provider(self._provider, quest_ref=current.question.quest_ref).runtime_binding()
            except IdeaSkillUnavailable as error:
                self._set_transient_error_from(error)
                return _CycleStep(False, provider_boundary_attempted=True)
            self._agent_runtime.admit_idea_stage(
                request,
                _operation_key("idea-admit", request.request_ref),
                runtime_binding=runtime_binding,
            )
            return _CycleStep(True, provider_boundary_attempted=True)
        managed = self._agent_runtime.query_managed_run(run.run_ref)
        if managed is not None and managed["status"] not in {"running", "completed"}:
            return _CycleStep(False)
        if self._advancement_engine.query_idea_stage_commit(request.request_ref):
            return _CycleStep(False)

        execution = run.execution
        if execution is None:
            return self._execute_attempt(current, request, run)

        content = self._research_memory.query_idea_outcome_content(
            execution.submission_ref
        )
        if content is None:
            self._research_memory.accept_idea_outcome_content(
                request_ref=request.request_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                submission_ref=execution.submission_ref,
                outcome=execution.outcome,
                reviewed_draft=execution.reviewed_draft,
                review=execution.review,
                execution_receipt=execution.receipt,
            )
            return _CycleStep(True)

        decision = self._research_graph.query_idea_outcome_decision(
            execution.submission_ref
        )
        if decision is None:
            question_content = self._accepted_question_content(
                request.accepted_question
            )
            self._research_graph.decide_idea_outcome(
                accepted_question=request.accepted_question,
                question_content=question_content,
                content=content,
                execution_receipt=execution.receipt,
            )
            return _CycleStep(True)

        if decision.decision == "rejected":
            self._agent_runtime.continue_after_idea_rejection(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                decision_receipt=decision.receipt,
                idempotency_key=_operation_key(
                    "idea-revise",
                    run.run_ref,
                    run.attempt_ref,
                    decision.receipt.receipt_ref,
                ),
            )
            return _CycleStep(True)
        if decision.decision != "accepted" or decision.outcome_ref is None:
            raise OwnerConflict("idea_outcome_decision_invalid")

        if run.completion is None:
            self._agent_runtime.complete_idea_run(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                outcome_ref=decision.outcome_ref,
                decision_receipt=decision.receipt,
                idempotency_key=_operation_key(
                    "idea-complete",
                    run.run_ref,
                    run.attempt_ref,
                    decision.outcome_ref,
                ),
            )
            return _CycleStep(True)

        if decision.outcome_kind not in {"idea_set", "no_viable_candidate"}:
            raise OwnerConflict("idea_outcome_kind_invalid")

        self._advancement_engine.commit_idea_stage(
            request_ref=request.request_ref,
            run_ref=run.run_ref,
            outcome_ref=decision.outcome_ref,
            outcome_kind=decision.outcome_kind,
            run_completion_receipt=run.completion.receipt,
            outcome_receipt=decision.receipt,
            idempotency_key=_operation_key(
                "idea-commit", request.request_ref, decision.outcome_ref
            ),
        )
        return _CycleStep(True)

    def query_current(self) -> dict[str, object]:
        """Compose the fixed five-slot public Idea Stage projection."""

        current = self._discover_current_cycle()
        if current is None:
            return {
                "eligibility": {
                    "status": "not_eligible",
                    "cycle_ref": None,
                    "reason": {"code": "accepted_cycle_unavailable"},
                },
                "stage_run_request": None,
                "run": None,
                "outcome_acceptance": _not_attempted_acceptance(),
                "stage_commit": None,
            }
        request = self._advancement_engine.query_idea_stage_request(
            current.cycle_ref
        )
        if request is None:
            return {
                "eligibility": {
                    "status": "eligible",
                    "cycle_ref": current.cycle_ref,
                    "reason": None,
                },
                "stage_run_request": None,
                "run": None,
                "outcome_acceptance": _not_attempted_acceptance(),
                "stage_commit": None,
            }
        run = self._agent_runtime.query_idea_stage_run(request.request_ref)
        commit = self._advancement_engine.query_idea_stage_commit(
            request.request_ref
        )
        execution = None if run is None else run.execution
        lineage_execution = execution
        if lineage_execution is None and run is not None:
            lineage_execution = run.predecessor_execution
        content, decision = self._accepted_facts(lineage_execution)
        return {
            "eligibility": {
                "status": "consumed" if commit is not None else "requested",
                "cycle_ref": current.cycle_ref,
                "reason": None,
            },
            "stage_run_request": _public_request(request),
            "run": None if run is None else _public_run(run),
            "outcome_acceptance": _public_acceptance(
                lineage_execution, content, decision
            ),
            "stage_commit": (
                None
                if commit is None
                else _public_commit(commit)
            ),
        }

    def query_current_question(self) -> dict[str, object] | None:
        """Read the current accepted Question through RG and RM seams."""

        current = self._discover_current_cycle()
        if current is None:
            return None
        content = self._accepted_question_content(current.question.as_binding())
        summary: dict[str, object] = {
            "quest_ref": current.question.quest_ref,
            "question_ref": current.question.question_ref,
            "graph_revision": self._research_graph.query_snapshot().revision,
        }
        for field in (
            "title",
            "objective",
            "completion_criteria",
            "background",
            "scope_and_constraints",
        ):
            value = content.get(field)
            if isinstance(value, str):
                summary[field] = value
        return summary

    def _execute_attempt(
        self,
        current: _CurrentCycle,
        request: StageRunRequest,
        run: IdeaStageRun,
    ) -> _CycleStep:
        predecessor = run.predecessor_execution
        rejection = run.rejection_receipt
        completion_rejection = run.completion_rejection
        decision: IdeaOutcomeDecision | None = None
        predecessor_hash: str | None = None
        from meta_research.idea_skill import enrich_replacement_context_with_rg_rejection
        replacement_context = self._agent_runtime.query_stage_native_replacement_context(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref
        )
        if (predecessor is None) != (rejection is None):
            raise OwnerConflict("rejection_lineage_incomplete")
        if predecessor is not None and rejection is not None:
            decision = self._research_graph.query_idea_outcome_decision(
                predecessor.submission_ref
            )
            if (
                decision is None
                or decision.decision != "rejected"
                or decision.receipt != rejection
                or decision.request_ref != request.request_ref
                or decision.run_ref != run.run_ref
                or decision.attempt_ref != predecessor.attempt_ref
                or decision.fence_ref != predecessor.fence_ref
                or not decision.feedback
                or (run.native_session_ref is None and replacement_context is None)
            ):
                raise OwnerConflict("rejection_lineage_invalid")
            predecessor_hash = material_outcome_hash(predecessor.outcome)
        if completion_rejection is not None:
            if (
                run.technical_predecessor_attempt_ref
                != completion_rejection.attempt_ref
                or completion_rejection.run_ref != run.run_ref
                or completion_rejection.root_session_ref != run.root_session_ref
                or completion_rejection.successor_attempt_ref != run.attempt_ref
                or completion_rejection.native_session_ref
                != run.native_session_ref
            ):
                raise OwnerConflict("rejection_lineage_invalid")
        if (
            predecessor is None
            and completion_rejection is None
            and (
                (
                    run.attempt_generation != 1
                    and run.technical_predecessor_attempt_ref is None
                )
                or (
                    run.primary_draft is not None
                    and run.native_session_ref is None
                )
            )
        ):
            raise OwnerConflict("attempt_lineage_invalid")

        accepted_content = self._accepted_question_content(
            request.accepted_question
        )
        try:
            provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
            runtime_binding = provider.runtime_binding()
        except IdeaSkillUnavailable as error:
            self._set_transient_error_from(error)
            return _CycleStep(False, provider_boundary_attempted=True)
        if not idea_bindings_compatible(runtime_binding, run.runtime_binding):
            self._transient_error = "idea_runtime_binding_drift"
            return _CycleStep(False, provider_boundary_attempted=True)
        invocation = run.primary_invocation
        phase = "primary"
        base_job_ref = invocation.operation_ref
        job_ref = self._agent_runtime.root_provider_continuation_job_ref(
            root_kind="idea",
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
        creation_understanding = None
        creation_binding = request.context_pack.get("creation_basis")
        creation_bases = getattr(self._research_memory, "creation_bases", None)
        if isinstance(creation_binding, dict) and creation_bases is not None:
            basis = creation_bases.for_question(
                current.question.question_ref, current.question.quest_ref
            )
            if basis is not None and creation_bases.reference(basis) == creation_binding:
                creation_understanding = creation_bases.understanding_view(basis)
        from meta_research.rg_overview import build_rg_overview
        rg_overview = build_rg_overview(
            self._research_graph,
            self._research_memory,
            quest_ref=current.question.quest_ref,
            current_question_ref=current.question.question_ref,
            human_collaboration=self._human_collaboration,
        )
        query_provider_feedback = getattr(
            self._agent_runtime, "query_stage_provider_correction_feedback", None
        )
        skill_request = IdeaSkillRequest(
            native_replacement_context=enrich_replacement_context_with_rg_rejection(
                replacement_context,
                decision=decision,
                submission_ref=None if predecessor is None else predecessor.submission_ref,
                query_decision=self._research_graph.query_idea_outcome_decision,
            ),
            stage_request_ref=request.request_ref,
            question_ref=current.question.question_ref,
            context_pack_ref=request.context_pack_ref,
            context_pack_hash=request.context_pack_hash,
            context_pack=request.context_pack,
            accepted_question_content=accepted_content,
            root_session_ref=run.root_session_ref,
            submission_revision=run.attempt_generation,
            runtime_binding=run.runtime_binding,
            native_session_ref=run.native_session_ref,
            predecessor_submission_ref=(
                completion_rejection.candidate_ref
                if completion_rejection is not None
                else (
                    None if predecessor is None else predecessor.submission_ref
                )
            ),
            owner_rejection_receipt_ref=(
                completion_rejection.receipt.receipt_ref
                if completion_rejection is not None
                else (None if rejection is None else rejection.receipt_ref)
            ),
            owner_rejection_kind=(
                "domain"
                if decision is not None
                else ("completion" if completion_rejection is not None else None)
            ),
            owner_feedback=(
                (() if decision is None else decision.feedback)
                + (
                    ()
                    if completion_rejection is None
                    else completion_rejection.feedback
                )
            ),
            job_ref=job_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            replayable_primary_attempts=(
                run.replayable_primary_attempts if job_ref == base_job_ref else ()
            ),
            creation_understanding=creation_understanding,
            rg_overview=rg_overview,
            provider_feedback=(
                query_provider_feedback(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                )
                if callable(query_provider_feedback)
                else None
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
                    unit_kind="idea_primary",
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
                    draft_hash = validate_idea_skill_draft(skill_request, draft)
                except IdeaSkillUnavailable as error:
                    if (
                        error.native_session_ref is not None
                        and self._agent_runtime.park_root_provider_session_for_human_request(
                            root_kind="idea",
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
                            diagnostic=error.diagnostic,
                        )
                        provider_safe = False
                        self._set_transient_error_from(error)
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
                except RecoverableIdeaSkillCandidateError as error:
                    if draft is None:
                        self._transient_error = str(error)
                        return _CycleStep(
                            False, provider_boundary_attempted=True
                        )
                    if self._agent_runtime.park_root_provider_session_for_human_request(
                        root_kind="idea",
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
                    failure_code = "idea_primary_result_contract_invalid"
                    self._reject_completion_candidate(
                        unit_ref=unit_ref,
                        run=run,
                        operation_name="primary",
                        native_session_ref=draft.primary_session_ref,
                        candidate=asdict(draft),
                        failure_code=failure_code,
                        detail_code=str(error),
                        diagnostic=error.diagnostic,
                    )
                    provider_safe = False
                    self._transient_error = failure_code
                    return _CycleStep(True, provider_boundary_attempted=True)
                except IdeaSkillContractError as error:
                    self._transient_error = str(error)
                    return _CycleStep(False, provider_boundary_attempted=True)
                try:
                    checkpoint = self._agent_runtime.record_idea_primary_draft(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=draft.primary_session_ref,
                        runtime_binding=run.runtime_binding,
                        draft=draft.draft,
                        adapter_kind=draft.adapter_kind,
                        idempotency_key=_operation_key(
                            "idea-primary", run.run_ref, run.attempt_ref, draft_hash
                        ),
                    )
                except OwnerConflict as error:
                    if error.code != "runtime_run_suspended":
                        raise
                    self._finish_provider_job(job_ref)
                    self._transient_error = None
                    return _CycleStep(True, provider_boundary_attempted=True)
                if checkpoint.draft_hash != draft_hash:
                    raise OwnerConflict("idea_primary_draft_hash_mismatch")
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
        draft = IdeaSkillDraft(
            draft=checkpoint.draft,
            primary_session_ref=checkpoint.native_session_ref,
            adapter_kind=checkpoint.adapter_kind,
        )
        result = None
        try:
            self._provider_boundary_attempted = True
            result = provider.finalize_draft(skill_request, draft)
            draft_hash, outcome_hash, _review_hash = validate_idea_skill_result(
                skill_request,
                result,
                predecessor_material_outcome_hash=predecessor_hash,
            )
        except IdeaSkillUnavailable as error:
            if error.rejected_candidate is not None:
                if error.rejected_native_session_ref is None or error.rejected_detail_code is None:
                    raise OwnerConflict("stage_completion_rejection_invalid")
                self._reject_completion_candidate(
                    unit_ref=run.primary_invocation.invocation_ref, run=run,
                    operation_name="local", native_session_ref=error.rejected_native_session_ref,
                    candidate=error.rejected_candidate,
                    failure_code="idea_local_result_contract_invalid",
                    detail_code=error.rejected_detail_code,
                    feedback=error.rejected_feedback,
                    diagnostic=error.diagnostic,
                )
                self._transient_error = "idea_local_result_contract_invalid"
                return _CycleStep(True)
            self._set_transient_error_from(error)
            return _CycleStep(False)
        except RecoverableIdeaSkillCandidateError as error:
            if result is None:
                self._transient_error = str(error)
                return _CycleStep(False, provider_boundary_attempted=False)
            failure_code = "idea_local_result_contract_invalid"
            self._reject_completion_candidate(
                unit_ref=unit_ref,
                run=run,
                operation_name="local",
                native_session_ref=result.primary_session_ref,
                candidate=asdict(result),
                failure_code=failure_code,
                detail_code=str(error),
                diagnostic=error.diagnostic,
            )
            self._transient_error = failure_code
            return _CycleStep(True, provider_boundary_attempted=False)
        except IdeaSkillContractError as error:
            self._transient_error = str(error)
            return _CycleStep(False, provider_boundary_attempted=False)
        review = review_record(
            result,
            draft_hash=draft_hash,
            outcome_hash=outcome_hash,
        )
        from meta_research.owners.common import deterministic_short_ref
        submission_ref = deterministic_short_ref(
            "idea_submission",
            {
                "request_ref": request.request_ref,
                "attempt_ref": run.attempt_ref,
                "fence_ref": run.fence_ref,
                "outcome_hash": outcome_hash,
                "review_hash": canonical_hash(review),
            },
        )
        self._agent_runtime.record_idea_attempt_execution(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            submission_ref=submission_ref,
            native_session_ref=result.primary_session_ref,
            runtime_binding=run.runtime_binding,
            outcome=result.final_outcome,
            reviewed_draft=result.reviewed_draft,
            review=review,
            idempotency_key=_operation_key(
                "idea-execute", run.run_ref, run.attempt_ref
            ),
        )
        self._transient_error = None
        finish_job = getattr(self._provider, "finish_job", None)
        if callable(finish_job):
            finish_job(job_ref)
        return _CycleStep(True, provider_boundary_attempted=False)

    def _finish_provider_job(self, job_ref: str) -> None:
        finish_job = getattr(self._provider, "finish_job", None)
        if callable(finish_job):
            finish_job(job_ref)

    def _reject_completion_candidate(
        self,
        *,
        unit_ref: str,
        run: IdeaStageRun,
        operation_name: str,
        native_session_ref: str,
        candidate: dict[str, object],
        failure_code: str,
        detail_code: str,
        feedback: tuple[str, ...] = (),
        diagnostic: str | None = None,
    ) -> None:
        from meta_research.idea_skill import _bound_feedback_item

        reject = (self._agent_runtime.reject_stage_local_candidate
                  if operation_name == "local" else self._agent_runtime.reject_stage_completion_candidate)
        source = ({"primary_draft_hash": run.primary_draft.draft_hash}
                  if operation_name == "local" else {})
        feedback_items: list[str] = []
        for item in feedback:
            if isinstance(item, str) and item.strip():
                bounded = _bound_feedback_item(item)
                if bounded not in feedback_items:
                    feedback_items.append(bounded)
        if isinstance(diagnostic, str) and diagnostic.strip():
            bounded = _bound_feedback_item(diagnostic)
            if bounded not in feedback_items:
                feedback_items.append(bounded)
        if not feedback_items:
            feedback_items.append(
                _bound_feedback_item(
                    "Return a corrected structured completion that satisfies "
                    f"{detail_code}, then resubmit it in this Root Session."
                )
            )
        reject(
            **source,
            unit_ref=run.primary_invocation.invocation_ref if operation_name == "local" else unit_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            native_session_ref=native_session_ref,
            candidate={"phase": operation_name, "result": candidate},
            reason_code=failure_code,
            detail_code=detail_code,
            feedback=tuple(feedback_items[:32]),
        )

    def _accepted_facts(
        self, execution: AttemptExecution | None
    ) -> tuple[AcceptedIdeaOutcomeContent | None, IdeaOutcomeDecision | None]:
        if execution is None:
            return None, None
        content = self._research_memory.query_idea_outcome_content(
            execution.submission_ref
        )
        if content is None:
            return None, None
        return content, self._research_graph.query_idea_outcome_decision(
            execution.submission_ref
        )

    def _accepted_question_content(self, binding) -> dict[str, object]:
        content = self._research_memory.read_question_content(
            binding.content_ref, binding.content_hash
        )
        if canonical_hash(content) != binding.content_hash:
            raise OwnerConflict("accepted_question_content_mismatch")
        return content

    def _context_pack(self, current: _CurrentCycle) -> dict[str, object]:
        guidance: list[dict[str, object]] = []
        if self._human_collaboration is not None:
            guidance = self._human_collaboration.query_active_guidance_bindings(
                f"quest:{current.question.quest_ref}"
            )
            for binding in guidance:
                self._human_collaboration.verify_guidance_binding(binding)
            guidance.sort(
                key=lambda item: (
                    str(item["scope_ref"]),
                    str(item["constraint_ref"]),
                    int(cast(int, item["revision"])),
                )
            )
        creation_bases = getattr(self._research_memory, "creation_bases", None)
        basis = (
            creation_bases.for_question(
                current.question.question_ref, current.question.quest_ref
            )
            if creation_bases is not None
            else None
        )
        creation_basis = (
            None if basis is None else creation_bases.reference(basis)
        )
        successor_query=getattr(self._advancement_engine,"query_reasoning_successor_context",None)
        successor=successor_query(current.cycle_ref) if callable(successor_query) else None
        if successor is not None:
            frozen=successor.get("idea_context_pack")
            if successor.get("cycle_ref")!=current.cycle_ref or successor.get("target_question_ref")!=current.question.question_ref or successor.get("entry_stage")!="idea" or not isinstance(frozen,dict):
                raise OwnerConflict("reasoning_successor_context_invalid")
            # The successor carries prior scientific inputs, while the new
            # Stage admission must rebind mutable Quest Goal and active guidance
            # heads (and re-attach creation_basis for v4 packs when present).
            pack = {
                key: value
                for key, value in frozen.items()
                if key not in {"goal_revision_ref", "quest_goal_revision"}
            }
            if self._human_collaboration is not None:
                pack["active_guidance_bindings"] = guidance
            if (
                pack.get("schema_ref") == IDEA_CONTEXT_PACK_SCHEMA_V4_REF
                and creation_basis is not None
            ):
                pack["creation_basis"] = creation_basis
            return pack
        position = self._advancement_engine.query_cycle_position(current.cycle_ref)
        page, refs = None, ()
        literature=self._research_memory.query_current_question_literature_revision(current.question.question_ref)
        return {"schema_ref":IDEA_CONTEXT_PACK_SCHEMA_V4_REF,"cycle_ref":current.cycle_ref,
            "accepted_question_binding":current.question.as_binding().as_dict(),
            "cycle_position": position,
            "accepted_evidence_refs":list(refs),"evidence_reference_revision":0,
            "evidence_page":page,"literature_binding":literature_reference(literature),
            "creation_basis": creation_basis,
            "prior_accepted_bindings":[],"active_guidance_bindings":guidance}


    def _discover_current_cycle(self) -> _CurrentCycle | None:
        """Return the newest revalidated cycle for the public foreground view."""

        candidates = self._discover_cycles()
        if candidates:
            return candidates[-1]
        # The public Idea projection remains inspectable after AE advances the
        # same Cycle to Plan.  Worker discovery below is still current-stage
        # only, so this historical fallback cannot derive new Idea work.
        historical: list[_CurrentCycle] = []
        for foreground in self._advancement_engine.query_active_foregrounds():
            cycle_ref = cast(str, foreground["cycle_ref"])
            request = self._advancement_engine.query_idea_stage_request(cycle_ref)
            if request is None or self._advancement_engine.query_idea_stage_commit(
                request.request_ref
            ) is None:
                continue
            question = self._research_graph.query_question_by_ref(
                cast(str, foreground["question_ref"])
            )
            if question is None or question.quest_ref != foreground["quest_ref"]:
                raise OwnerConflict("idea_cycle_index_invalid")
            historical.append(
                _CurrentCycle(cast(int, foreground["epoch"]), cycle_ref, question)
            )
        return None if not historical else historical[-1]

    def _discover_cycles(self) -> tuple[_CurrentCycle, ...]:
        """Read current Grants; historical activation events are only an audit log."""

        values: list[_CurrentCycle] = []
        for foreground in self._advancement_engine.query_active_foregrounds(
            stage="idea"
        ):
            try:
                question = self._research_graph.query_question_by_ref(
                    cast(str, foreground["question_ref"])
                )
                if question is None or question.quest_ref != foreground["quest_ref"]:
                    raise OwnerConflict("idea_cycle_index_invalid")
            except OwnerConflict as error:
                LOGGER.warning(
                    "idea_stage discovery isolated quest_ref=%s cycle_ref=%s error_code=%s",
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


def _operation_key(prefix: str, *values: str) -> str:
    return f"{prefix}:{canonical_hash(list(values))}"


def _not_attempted_acceptance() -> dict[str, object]:
    return {
        "status": "not_attempted",
        "content": {"status": "not_attempted"},
        "domain": {"status": "not_attempted"},
    }


def _public_request(request: StageRunRequest) -> dict[str, object]:
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "cycle_ref": request.cycle_ref,
        "stage": "Idea",
        "epoch": request.epoch,
        "accepted_question_binding": request.accepted_question.as_dict(),
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "receipt": request.receipt.as_public_dict(),
    }


def _public_run(run: IdeaStageRun) -> dict[str, object]:
    execution = run.execution
    status = run.status
    if status == "running":
        status = "admitted"
    fence_status = "current"
    if status in {"terminated", "suspended_fenced", "reconciliation_required"}:
        fence_status = "revoked"
    elif run.completion is not None:
        fence_status = "completed"
    elif execution is not None:
        fence_status = "submitted"
    review = None
    if execution is not None:
        # Current review envelopes bind draft/final bytes. They do not record
        # child identity, findings or an approval form.
        review = {"status": "completed", "review_mode": "advisory_unobserved"}
    return {
        "status": status,
        "run_ref": run.run_ref,
        "attempt_ref": run.attempt_ref,
        "attempt_generation": run.attempt_generation,
        "root_session_ref": run.root_session_ref,
        "native_session_ref": run.native_session_ref,
        "provider_operations": {
            "primary": {
                "invocation_ref": run.primary_invocation.invocation_ref,
                "status": run.primary_invocation.status,
                "request_hash": run.primary_invocation.request_hash,
                "response_hash": run.primary_invocation.response_hash,
            },
        },
        "primary_draft_checkpoint": (
            None
            if run.primary_draft is None
            else {
                "status": "recorded",
                "draft_hash": run.primary_draft.draft_hash,
                "adapter_kind": run.primary_draft.adapter_kind,
            }
        ),
        "runtime_binding_hash": run.runtime_binding_hash,
        "runtime_binding": run.runtime_binding.as_dict(),
        "fence_ref": run.fence_ref,
        "fence_status": fence_status,
        "blocker": (
            None
            if run.failure_code is None
            else {
                "status": "durable",
                "reason": {"code": run.failure_code},
            }
        ),
        "recovery_checkpoint": run.recovery_checkpoint,
        "completion_rejection": (
            None
            if run.completion_rejection is None
            else run.completion_rejection.as_public_dict()
        ),
        "submission_ref": None if execution is None else execution.submission_ref,
        "attempt_execution_receipt": (
            None if execution is None else execution.receipt.as_public_dict()
        ),
        "completion_receipt": (
            None if run.completion is None else run.completion.receipt.as_public_dict()
        ),
        "review": review,
    }


def _public_acceptance(
    execution: AttemptExecution | None,
    content: AcceptedIdeaOutcomeContent | None,
    decision: IdeaOutcomeDecision | None,
) -> dict[str, object]:
    if execution is None:
        return _not_attempted_acceptance()
    result: dict[str, object] = {
        "status": "awaiting_content",
        "outcome_kind": execution.outcome.get("kind"),
        "content": {"status": "not_attempted"},
        "domain": {"status": "not_attempted"},
    }
    if content is None:
        return result
    result["status"] = "awaiting_domain"
    result["outcome_kind"] = execution.outcome.get("kind")
    result["content"] = {
        "status": "accepted",
        "content_ref": content.content_ref,
        "receipt": content.receipt.as_public_dict(),
    }
    if decision is None:
        return result
    result["outcome_ref"] = decision.outcome_ref
    if decision.decision == "accepted":
        result["status"] = "accepted"
        result["domain"] = {
            "status": "accepted",
            "receipt": decision.receipt.as_public_dict(),
        }
    else:
        reason = {"code": decision.reason_code or "idea_outcome_requires_revision"}
        result["status"] = "rejected"
        result["rejection"] = {
            "code": "idea_outcome_requires_revision",
            "feedback": list(decision.feedback),
        }
        result["domain"] = {
            "status": "rejected",
            "reason": reason,
            "receipt": decision.receipt.as_public_dict(),
        }
    return result


def _public_commit(commit: StageCommit) -> dict[str, object]:
    outcome_contract = {
        "idea_set": ("IdeaSet", "Plan"),
        "no_viable_candidate": ("NoViableCandidate", "Reasoning"),
    }
    if (
        commit.outcome_kind not in outcome_contract
        or commit.disposition != "completed"
    ):
        raise OwnerConflict("stage_commit_disposition_invalid")
    public_outcome_kind, next_stage = outcome_contract[commit.outcome_kind]
    return {
        "status": commit.disposition.title(),
        "commit_ref": commit.commit_ref,
        "stage_commit_ref": commit.commit_ref,
        "request_ref": commit.request_ref,
        "cycle_ref": commit.cycle_ref,
        "stage": "Idea",
        "epoch": commit.epoch,
        "run_ref": commit.run_ref,
        "outcome_ref": commit.outcome_ref,
        "outcome_kind": public_outcome_kind,
        "run_completion_receipt": commit.run_completion_receipt.as_public_dict(),
        "outcome_receipt": commit.outcome_receipt.as_public_dict(),
        "receipt": commit.receipt.as_public_dict(),
        "next_stage": next_stage,
    }
