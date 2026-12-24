from __future__ import annotations

from functools import partial

from meta_research.stage_provider_failure import settle_stage_provider_failure

from meta_research.bundle_source_projection import target_projection, target_commit_projection
from meta_research.idea_skill import stage_provider
from meta_research.runtime_binding_compatibility import bundle_bindings_compatible
from meta_research.baseline_identity import BASELINE_METHOD_REJECTION_FEEDBACK
from meta_research.quest_research_time import research_time_work_constraint

import json
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from typing import Callable, Literal, cast

from meta_research.bundle_contract import (
    BUNDLE_CONTEXT_PACK_SCHEMA_REF,
    BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF,
    target_execution_assertion,
    target_execution_authorization_requirement,
    target_execution_help_context,
    target_execution_technical_binding,
)
from meta_research.bundle_protocol import (
    AcceptedMeasurementClosure,
    BundleReport,
    GoalWorkDisposition,
    SemanticBarrier,
    TechnicalBlocker,
    TargetFrontierEntry,
    UnlaunchedTargetCancellation,
    projection_plain_value,
)
from meta_research.bundle_skill import (
    BundleDispatchRequest,
    BundleSkillContractError,
    BundleSkillDraft,
    BundleSkillProvider,
    BundleSkillRequest,
    BundleSkillResult,
    BundleSkillUnavailable,
    BundleTargetBatchRequest,
    RecoverableBundleSkillCandidateError,
    review_record,
    validate_bundle_dispatch_result,
    validate_bundle_skill_draft,
    validate_bundle_skill_result,
    validate_bundle_target_batch_result,
)
from meta_research.bundle_target_contract import (
    BundleTargetContractError,
    normalized_completion_contract_from_dict,
    primary_metric_overlap_feedback,
)
from meta_research.target_outcome_card import (
    batch_resolve_target_statuses,
    build_bundle_summary,
)
from meta_research.database import Database
from meta_research.feed import DurableFeed
from meta_research.harness import HarnessAdmissionError, HarnessRuntime
from meta_research.idea_stage import _public_run
from meta_research.owners.advancement_engine import (
    AdvancementEngineInterface,
    StageCommit,
    StageRunRequest,
)
from meta_research.owners.agent_runtime import (
    AgentRuntimeInterface,
    BundleInboxCheckpoint,
    BundleRuntimeBinding,
    BundleStageRun,
    TargetLaunchAuthorization,
)
from meta_research.owners.common import (
    AcceptedFormalPlanBinding,
    AcceptedIdeaSetBinding,
    AcceptanceReceipt,
    OwnerConflict,
    VerifiedBundleReportReceipt,
    canonical_hash,
    canonical_json,
    accepted_idea_set_binding_from_public,
    acceptance_receipt_from_public,
)
from meta_research.owners.research_graph import (
    AcceptedQuestion,
    AcceptedTarget,
    AcceptedTargetGraph,
    FormalPlanDecision,
    ResearchGraphInterface,
    TargetCommit,
    TargetGraphRejection,
)
from meta_research.owners.human_collaboration import HumanCollaborationInterface
from meta_research.owners.research_memory import (
    AcceptedPlanDocument,
    AssetIntakeRequest,
    ResearchMemoryInterface,
)
from meta_research.semantic_mcp import ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS
from meta_research.target_commit_evidence import (
    TARGET_COMMIT_EVIDENCE_MEDIA_TYPE,
    target_commit_evidence_document,
    target_commit_metric_result,
    target_commit_evidence_provenance,
)


_CYCLE_EVENT = "advancement_engine.initial_cycle_activated"
_DISPATCH_RECHECK_SECONDS = 300
_TARGET_AUTHORIZATION_OBLIGATION = (
    "决定是否仅为这一精确高风险 Target 授予一次执行权限。"
)
_TARGET_AUTHORIZATION_PURPOSE = (
    "只恢复对应 Target；同一 DAG 中其他普通 Target 继续推进。"
)
_TARGET_AUTHORIZATION_ACCEPTANCE_CONDITIONS = (
    "Human Collaboration 保存 exact granted authorization receipt。",
    "Agent Runtime 重验 current Target/spec 与同一 waiter generation。",
)


@dataclass(frozen=True)
class BundleObservation:
    """Ephemeral worker observation; only failures affect public health."""

    kind: Literal["ready", "waiting", "failure"]
    code: str | None = None
    classification: str | None = None


@dataclass(frozen=True)
class _CurrentCycle:
    revision: int
    cycle_ref: str
    question: AcceptedQuestion


@dataclass(frozen=True)
class _EligibleBundle:
    current: _CurrentCycle
    binding: AcceptedFormalPlanBinding
    accepted_idea_set: AcceptedIdeaSetBinding | None = None

    def accepted_formal_plan(self) -> AcceptedFormalPlanBinding:
        return self.binding


class BundleStageWorker:
    """Recoverable Bundle orchestration through the four Owner Interfaces.

    The public Interface stays intentionally small: callers can advance one
    durable boundary or read the composed projection.  Target strategy,
    persistence, receipts, recovery, and execution stay behind that seam.
    """

    def __init__(
        self,
        feed: DurableFeed,
        advancement_engine: AdvancementEngineInterface,
        agent_runtime: AgentRuntimeInterface,
        research_memory: ResearchMemoryInterface,
        research_graph: ResearchGraphInterface,
        provider: BundleSkillProvider,
        human_collaboration: HumanCollaborationInterface | None = None,
        harnesses: HarnessRuntime | None = None,
        stopped_provider_checkpoint: (
            Callable[[str], dict[str, object] | None] | None
        ) = None,
        database: Database | None = None,
    ) -> None:
        self._database = database
        self._feed = feed
        self._advancement_engine = advancement_engine
        self._agent_runtime = agent_runtime
        self._research_memory = research_memory
        self._research_graph = research_graph
        self._provider = provider
        self._human_collaboration = human_collaboration
        self._harnesses = harnesses
        self._stopped_provider_checkpoint = stopped_provider_checkpoint
        self._observation = BundleObservation("ready")
        self._worker_cursor_cycle_ref: str | None = None
        self._input_error_recheck_at: dict[str, float] = {}

    @property
    def observation(self) -> BundleObservation:
        return self._observation

    def configure_resident_mcp_endpoint(self, base_url: str) -> None:
        configure = getattr(self._provider, "configure_resident_mcp_endpoint", None)
        if callable(configure):
            configure(base_url)

    def _live_quest_goal_revision(
        self, request: StageRunRequest
    ) -> dict[str, object] | None:
        query = getattr(self._research_graph, "query_current_quest_goal_revision", None)
        if callable(query):
            try:
                current = query(request.accepted_question.quest_ref)
            except OwnerConflict:
                current = None
            if isinstance(current, dict):
                return current
        fallback = request.context_pack.get("quest_goal_revision")
        return fallback if isinstance(fallback, dict) else None

    def _recover_stopped_error(
        self, error: BundleSkillUnavailable, run_ref: str
    ) -> BundleSkillUnavailable:
        if (
            error.recovery_checkpoint is not None
            or error.code not in {
                "codex_operation_failed", "codex_cli_failed", "codex_cli_stopped"
            }
            or self._stopped_provider_checkpoint is None
        ):
            return error
        checkpoint = self._stopped_provider_checkpoint(run_ref)
        if checkpoint is None:
            return error
        return BundleSkillUnavailable(
            "codex_operation_stopped",
            recovery_checkpoint=checkpoint,
            native_session_ref=error.native_session_ref,
            upstream_classification=error.upstream_classification,
        )

    def process_once(self) -> bool:
        """Advance at most one durable Bundle boundary."""

        self._observation = BundleObservation("ready")
        try:
            return self._process_boundary_once()
        except OwnerConflict as error:
            if error.code not in {
                "bundle_inbox_ack_stale", "bundle_inbox_checkpoint_stale",
            }:
                self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                raise
            # Another Owner advanced the inbox while this boundary was being
            # assembled. Yield so the next pass reads a fresh run/checkpoint;
            # this optimistic concurrency retry is not a worker health fault.
            self._observation = BundleObservation("ready")
            return False
        except Exception as error:
            self._observation = BundleObservation("failure", str(error) or type(error).__name__)
            raise

    def _process_boundary_once(self) -> bool:
        if self._agent_runtime.reconcile_pending_provider_cleanup(
            self._provider,
            unit_kinds=("bundle_primary", "bundle_review"),
        ):
            return True
        self._observation = BundleObservation("ready")
        cycles = self._discover_active_cycles()
        if not cycles:
            self._worker_cursor_cycle_ref = None
            return False
        cursor = next(
            (
                index
                for index, cycle in enumerate(cycles)
                if cycle.cycle_ref == self._worker_cursor_cycle_ref
            ),
            -1,
        )
        current = cycles[(cursor + 1) % len(cycles)]
        # Rotate even when the selected Quest is waiting or a provider fails.
        # Only one Cycle runs per pass, keeping the existing durable/provider
        # boundary budget while allowing every active Quest to make progress.
        self._worker_cursor_cycle_ref = current.cycle_ref
        foreground = self._advancement_engine.query_foreground(
            current.question.quest_ref
        )
        if (
            foreground is None
            or foreground.get("cycle_ref") != current.cycle_ref
            or foreground.get("stage") != "bundle"
            or foreground.get("status") != "active"
        ):
            return False
        # Reuse upstream proofs across both pure preflight reads. Leave the
        # snapshot before any advancement/provider effects and their checks.
        with self._database.read_snapshot() if self._database is not None else nullcontext():
            eligible, _reason, _next = self._qualify(current)
            if eligible is None:
                return False
            request = self._advancement_engine.query_bundle_stage_request(current.cycle_ref)
        if request is None:
            foreground = self._advancement_engine.query_foreground(
                current.question.quest_ref
            )
            epoch = None if foreground is None else foreground.get("epoch")
            if (
                foreground is None
                or foreground.get("cycle_ref") != current.cycle_ref
                or foreground.get("stage") != "bundle"
                or type(epoch) is not int
                or epoch < 1
            ):
                raise OwnerConflict("bundle_foreground_epoch_stale")
            accepted_formal_plan = eligible.accepted_formal_plan()
            accepted_idea_set = eligible.accepted_idea_set
            creation_bases = getattr(getattr(self, "_research_memory", None), "creation_bases", None)
            basis = (
                creation_bases.for_question(
                    current.question.question_ref, current.question.quest_ref
                )
                if creation_bases is not None
                else None
            )
            bundle_context_pack: dict[str, object] = {
                "schema_ref": (
                    BUNDLE_CONTEXT_PACK_SCHEMA_REF
                    if accepted_idea_set is None
                    else BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF
                ),
                "cycle_ref": current.cycle_ref,
                "cycle_position": self._advancement_engine.query_cycle_position(current.cycle_ref),
                "accepted_question_binding": current.question.as_binding().as_dict(),
                "accepted_formal_plan_binding": accepted_formal_plan.as_dict(),
                **(
                    {}
                    if accepted_idea_set is None
                    else {
                        "accepted_idea_set_binding": accepted_idea_set.as_dict()
                    }
                ),
            }
            if basis is not None:
                bundle_context_pack["creation_basis"] = creation_bases.reference(basis)
            self._advancement_engine.ensure_bundle_stage_request(
                cycle_ref=current.cycle_ref,
                accepted_question=current.question.as_binding(),
                accepted_formal_plan=accepted_formal_plan,
                accepted_idea_set=accepted_idea_set,
                context_pack=bundle_context_pack,
                idempotency_key=_operation_key(
                    "bundle-request", current.cycle_ref, str(epoch)
                ),
            )
            return True
        self._assert_request(request, eligible)
        accepted_formal_plan = request.accepted_formal_plan
        if accepted_formal_plan is None:
            raise OwnerConflict("bundle_formal_plan_binding_invalid")
        if accepted_formal_plan.plan_document.get("work_briefs") == []:
            if (
                self._advancement_engine.query_bundle_stage_commit(request.request_ref)
                is not None
            ):
                return False
            self._advancement_engine.skip_bundle_stage(
                request_ref=request.request_ref,
                formal_plan_ref=accepted_formal_plan.formal_plan_ref,
                formal_plan_receipt=accepted_formal_plan.formal_plan_receipt,
                idempotency_key=_operation_key("bundle-skip", request.request_ref),
            )
            return True
        run = self._agent_runtime.query_bundle_stage_run(request.request_ref)
        if run is None:
            provider = stage_provider(self._provider, quest_ref=current.question.quest_ref)
            runtime_binding = self._current_runtime_binding(provider)
            if runtime_binding is None:
                return False
            self._agent_runtime.admit_bundle_stage(
                request,
                _operation_key("bundle-admit", request.request_ref),
                runtime_binding=runtime_binding,
            )
            self._observation = BundleObservation("ready")
            return True
        managed = self._agent_runtime.query_managed_run(run.run_ref)
        if managed is not None and managed["status"] not in {"running", "completed"}:
            if managed["status"] == "suspended" and managed.get("terminal_reason") == "human_request_wait":
                self._observation = BundleObservation("waiting", "human_request_wait")
            return False
        if managed is not None and managed["status"] == "running" and managed.get("cleanup_status") in {"completed", "none"}:
            provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
            current_binding = self._current_runtime_binding(provider)
            if current_binding is not None and not bundle_bindings_compatible(run.runtime_binding, current_binding):
                from meta_research.bundle_runtime_refresh import refresh_bundle_runtime
                try:
                    refreshed = refresh_bundle_runtime(self._agent_runtime, run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, runtime_binding=current_binding,
                        harness_authority=self._harnesses)
                except OwnerConflict as error:
                    if error.code != "bundle_runtime_refresh_not_ready":
                        self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                        return False
                    refreshed = False
                if refreshed:
                    self._observation = BundleObservation("ready")
                    return True
        if run.status in {"running", "awaiting_acceptance"}:
            self._drain_bundle_inbox(run)
        graph = self._research_graph.query_target_graph(request.request_ref)
        if run.execution is None and run.completion is None:
            if graph is None:
                return self._execute_target_plan(request, run)
            if self._agent_runtime.query_stage_native_replacement_context(
                run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
            ) is None:
                if run.native_session_ref is not None:
                    return self._execute_target_plan(request, run)
                raise OwnerConflict("bundle_native_replacement_context_missing")
        if graph is None:
            execution = run.execution
            if (
                isinstance(execution.outcome, dict)
                and execution.outcome.get("action") == "close_bundle"
                and execution.outcome.get("targets") in (None, [])
            ):
                formal_plan_content = (
                    self._research_graph.query_formal_plan_content_acceptance(
                        accepted_formal_plan.formal_plan_ref
                    )
                )
                if formal_plan_content is None:
                    self._research_graph.accept_formal_plan_content(
                        formal_plan_ref=accepted_formal_plan.formal_plan_ref,
                        idempotency_key=_operation_key(
                            "bundle-formal-plan-content",
                            request.request_ref,
                            accepted_formal_plan.formal_plan_ref,
                        ),
                    )
                    return True
                accepted_report = self._agent_runtime.query_bundle_run_report(run.run_ref)
                if accepted_report is None:
                    brief_objs, closing_notes, esc_obj = self._extract_closing_report_fields(
                        execution.outcome
                    )
                    candidate = self._agent_runtime.build_bundle_report_candidate(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        disposition="closed",
                        formal_plan_content_receipt=formal_plan_content.receipt,
                        formal_plan_projection_receipt=None,
                        target_graph_ref=None,
                        target_graph_receipt=None,
                        brief_reports=brief_objs,
                        notes=closing_notes,
                        escalation=esc_obj,
                    )
                    report_hash = canonical_hash(projection_plain_value(candidate))
                    accepted_report = self._agent_runtime.accept_bundle_report(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        report=candidate,
                        formal_plan_content_receipt=formal_plan_content.receipt,
                        formal_plan_projection_receipt=None,
                        target_graph_ref=None,
                        target_graph_receipt=None,
                        idempotency_key=_operation_key(
                            "bundle-report-accept", run.run_ref, report_hash
                        ),
                    )
                    self._observation = BundleObservation("ready")
                    return True
                return self._consume_bundle_report(request, run, accepted_report)
            rejection = self._research_graph.query_target_graph_rejection(
                execution.submission_ref
            )
            if rejection is not None:
                if (
                    rejection.request_ref != request.request_ref
                    or rejection.run_ref != run.run_ref
                    or rejection.attempt_ref != run.attempt_ref
                    or rejection.fence_ref != run.fence_ref
                    or rejection.target_plan_hash
                    != execution.material_outcome_hash
                    or rejection.execution_payload_hash != execution.payload_hash
                    or rejection.execution_receipt != execution.receipt
                ):
                    raise OwnerConflict("target_graph_rejection_binding_invalid")
                self._agent_runtime.continue_after_bundle_rejection(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    decision_receipt=rejection.receipt,
                    idempotency_key=_operation_key(
                        "bundle-target-graph-rejection-successor",
                        run.run_ref,
                        run.attempt_ref,
                        rejection.rejection_ref,
                    ),
                )
                return True
            self._research_graph.decide_target_graph_submission(
                request_ref=request.request_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                submission_ref=execution.submission_ref,
                context_pack_ref=request.context_pack_ref,
                target_plan=execution.outcome,
                target_plan_hash=execution.material_outcome_hash,
                execution_payload_hash=execution.payload_hash,
                execution_receipt=execution.receipt,
            )
            return True
        formal_plan_content = (
            self._research_graph.query_formal_plan_content_acceptance(
                graph.formal_plan_ref
            )
        )
        if formal_plan_content is None:
            self._research_graph.accept_formal_plan_content(
                formal_plan_ref=graph.formal_plan_ref,
                idempotency_key=_operation_key(
                    "bundle-formal-plan-content",
                    request.request_ref,
                    graph.formal_plan_ref,
                ),
            )
            return True
        if (
            formal_plan_content.formal_plan_ref != graph.formal_plan_ref
            or formal_plan_content.plan_document_hash
            != accepted_formal_plan.plan_document_hash
        ):
            raise OwnerConflict("bundle_formal_plan_content_acceptance_invalid")
        formal_plan_projection = (
            self._research_graph.query_target_formal_plan_projection(
                graph_ref=graph.graph_ref
            )
        )
        if formal_plan_projection is None:
            self._research_graph.accept_target_formal_plan_projection(
                graph_ref=graph.graph_ref,
                idempotency_key=_operation_key(
                    "bundle-formal-plan-projection",
                    request.request_ref,
                    graph.graph_ref,
                ),
            )
            return True
        if (
            formal_plan_projection.formal_plan.formal_plan_ref
            != graph.formal_plan_ref
            or formal_plan_projection.plan_document_hash
            != formal_plan_content.plan_document_hash
            or formal_plan_projection.source_acceptance_receipt
            != formal_plan_content.receipt
        ):
            raise OwnerConflict("bundle_formal_plan_projection_invalid")
        commits = self._research_graph.query_target_commits(graph.graph_ref)
        committed_refs = {commit.target_ref for commit in commits}
        if (
            _bundle_primary_output_kind(run) == "replan_required"
            and not graph.targets
            and graph.strategy_complete
            and run.completion is None
            and run.status != "cancelled"
        ):
            decisions = self._agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
            if not decisions:
                primary_draft = run.primary_draft
                assert primary_draft is not None
                state = self._dispatch_state(graph, commits, run=run)
                state["primary_replan"] = {
                    "schema_ref": "meta-research/bundle-primary-replan-source/v1",
                    "basis": primary_draft.draft["replan_basis"],
                }
                self._agent_runtime.record_bundle_dispatch_decision(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    native_session_ref=run.native_session_ref or primary_draft.native_session_ref,
                    graph_ref=graph.graph_ref,
                    generation=1,
                    frontier=(),
                    state=state,
                    action="replan_required",
                    selected_target_refs=(),
                    rationale=cast(str, primary_draft.draft["rationale"]),
                    inbox_checkpoint=self._drain_bundle_inbox(run),
                    idempotency_key=_operation_key(
                        "bundle-primary-replan", run.run_ref, graph.graph_ref
                    ),
                )
                self._observation = BundleObservation("ready")
                return True
        evidence_catalog = self._evidence_for_commits(graph.quest_ref, commits)
        published_roots = {
            cast(str, evidence["target_commit_root_ref"])
            for evidence in evidence_catalog
        }
        for commit in commits:
            if commit.commit_ref not in published_roots:
                self._publish_target_commit_evidence(
                    quest_ref=graph.quest_ref,
                    commit=commit,
                )
                return True
        if run.completion is not None or run.status == "cancelled":
            report_progress = self._advance_bundle_report_closure(
                request=request,
                run=run,
                graph=graph,
                formal_plan_content_receipt=formal_plan_content.receipt,
                formal_plan_projection_receipt=formal_plan_projection.receipt,
            )
            assert report_progress is not None
            return report_progress
        settlement = self._batch_settlement_state(graph, committed_refs)
        all_targets_settled = bool(settlement["all_settled"])
        # An unfinished strategy first initializes its proven replacement in
        # the rolling batch/dispatch below. Report admission requires that
        # authenticated native attachment and cannot run ahead of it.
        initialize_batch = (
            run.native_session_ref is None
            and all_targets_settled
            and not graph.strategy_complete
        )
        synthesis_pending = self._replan_completion_synthesis_pending(
            run=run, graph=graph,
            formal_plan_content_receipt=formal_plan_content.receipt,
            formal_plan_projection_receipt=formal_plan_projection.receipt,
        )
        report_progress = None if initialize_batch or synthesis_pending else self._advance_bundle_report_closure(
            request=request,
            run=run,
            graph=graph,
            formal_plan_content_receipt=formal_plan_content.receipt,
            formal_plan_projection_receipt=formal_plan_projection.receipt,
        )
        if report_progress is not None:
            return report_progress
        # A complete set of settled targets is only an input to the rolling planner.
        # Stage completion is exclusively authorized by the durable report
        # path above, after AR has reread every current terminal handoff.
        coordination_after_no_action = False
        if all_targets_settled and not graph.strategy_complete:
            feedback = self._agent_runtime.query_stage_provider_correction_feedback(
                run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
            )
            # A rejected empty batch is not an accepted strategy or a research
            # conclusion. Give its exact current successor the existing root
            # decision channel instead of demanding another impossible batch.
            # The physical unit also binds the rejected graph generation: old
            # feedback must not divert later, legitimately appended work.
            coordination_after_no_action = bool(
                feedback is not None
                and feedback.get("failure_code") == "bundle_review_result_contract_invalid"
                and feedback.get("detail_code") == "strategy_update_has_no_actionable_work"
                and feedback.get("provider_unit_ref") == _rolling_provider_unit_ref(
                    operation_ref=feedback["provider_operation_ref"],
                    operation_name=f"target-batch-{graph.head_generation + 1}",
                    attempt_ref=feedback["rejected_attempt_ref"],
                )
            )
            if coordination_after_no_action:
                decisions = self._agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
                latest = decisions[-1] if decisions else None
                if (latest is not None and latest.action == "revise_strategy"
                        and latest.attempt_ref == run.attempt_ref
                        and latest.fence_ref == run.fence_ref and latest.graph_ref == graph.graph_ref):
                    # The accepted typed decision requests a new strategy proposal.
                    # It is not a Target, a dispatch, or a synthetic inbox fact.
                    coordination_after_no_action = False
                elif (latest is not None and latest.action == "wait" and not latest.frontier
                        and latest.attempt_ref == run.attempt_ref
                        and latest.fence_ref == run.fence_ref and latest.graph_ref == graph.graph_ref):
                    # A wait consumes this exact research input, not the right to
                    # propose later work. Fresh inbox facts reopen the normal
                    # batch path; unchanged inputs retain the durable wait.
                    checkpoint = self._drain_bundle_inbox(run)
                    coordination_after_no_action = self._operation_uses_inbox_checkpoint(
                        operation_kind="dispatch", operation_ref=latest.decision_ref,
                        checkpoint=checkpoint,
                    )
        if all_targets_settled and (not graph.strategy_complete or synthesis_pending) and not coordination_after_no_action:
            inbox_checkpoint = self._drain_bundle_inbox(run)
            proposals = self._agent_runtime.query_bundle_target_proposals(
                run.run_ref
            )
            pending = next(
                (
                    proposal
                    for proposal in reversed(proposals)
                    if proposal.graph_ref == graph.graph_ref
                    and proposal.base_generation == graph.head_generation
                    and proposal.base_head_receipt == graph.head_receipt
                    and self._operation_uses_inbox_checkpoint(
                        operation_kind="target_proposal",
                        operation_ref=proposal.proposal_ref,
                        checkpoint=inbox_checkpoint,
                    )
                ),
                None,
            )
            batch_current_targets = tuple(
                self._target_projection(target) for target in graph.targets
            )
            batch_target_commits = tuple(
                self._target_commit_projection(commit, research_graph=self._research_graph) for commit in commits
            )
            batch_operation_ref = run.primary_invocation.operation_ref
            batch_unit_ref = _rolling_provider_unit_ref(
                operation_ref=batch_operation_ref,
                operation_name=f"target-batch-{graph.head_generation + 1}",
                attempt_ref=run.attempt_ref,
            )
            if pending is None:
                replacement_context = self._rolling_replacement_context(request, run, graph, commits)
                replayable_continuation_attempts = run.replayable_continuation_attempts
                replayable_inbox_checkpoints = (
                    self._agent_runtime.query_bundle_inbox_checkpoints_for_attempts(
                        run_ref=run.run_ref, attempts=replayable_continuation_attempts,
                    )
                    if replayable_continuation_attempts
                    else ()
                )
                batch_request = BundleTargetBatchRequest(
                    stage_request_ref=request.request_ref,
                    cycle_ref=request.cycle_ref,
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    graph_ref=graph.graph_ref,
                    formal_plan_ref=graph.formal_plan_ref,
                    context_pack_ref=graph.context_pack_ref,
                    context_pack_hash=graph.context_pack_hash,
                    plan_document=accepted_formal_plan.plan_document,
                    initial_target_plan=graph.target_plan,
                    base_generation=graph.head_generation,
                    base_head_receipt=graph.head_receipt.as_public_dict(),
                    current_targets=batch_current_targets,
                    target_commits=batch_target_commits,
                    root_session_ref=run.root_session_ref,
                    native_session_ref=run.native_session_ref,
                    runtime_binding=cast(
                        BundleRuntimeBinding, run.runtime_binding
                    ),
                    inbox_checkpoint=inbox_checkpoint.as_public_dict(),
                    cycle_position=request.context_pack["cycle_position"],
                    native_replacement_context=replacement_context,
                    quest_goal_revision=self._live_quest_goal_revision(request),
                    job_ref=batch_operation_ref,
                    provider_feedback=self._agent_runtime.query_stage_provider_correction_feedback(
                        run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
                    ),
                    replayable_continuation_attempts=replayable_continuation_attempts,
                    replayable_inbox_checkpoints=replayable_inbox_checkpoints,
                    rg_overview=(
                        self._build_rg_overview(request)
                        if run.native_session_ref is None
                        else None
                    ),
                    executed_brief_keys=self._executed_brief_keys(graph, commits),
                )
                if not self._runtime_binding_is_current(run):
                    return False
                try:
                    self._agent_runtime.begin_provider_unit(
                        unit_ref=batch_unit_ref,
                        operation_ref=batch_operation_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        unit_kind="bundle_review",
                    )
                except OwnerConflict as error:
                    self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                    return False
                provider_safe = True
                result = None
                try:
                    try:
                        provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
                        result = provider.propose_target_batch(batch_request)
                        validate_bundle_target_batch_result(batch_request, result)
                        self._validate_replan_remaining_work(graph, result.action)
                        if result.action in {"propose_targets", "close_bundle", "complete_bundle"} and synthesis_pending:
                            notes = result.strategy_update.get("notes")
                            if not isinstance(notes, str) or not notes.strip():
                                raise BundleSkillContractError("bundle_completion_synthesis_missing")
                    except BundleSkillUnavailable as error:
                        error = self._recover_stopped_error(error, run.run_ref)
                        if error.code == "codex_operation_reconciliation_pending":
                            provider_safe = False
                        elif error.recovery_checkpoint is not None:
                            provider_safe = False
                            if self._rolling_identity_unresolved(run, error.recovery_checkpoint, error.code):
                                self._observation = BundleObservation("failure", "codex_operation_reconciliation_pending", classification=getattr(error, "upstream_classification", None))
                                return False
                            self._agent_runtime.record_stage_provider_hard_ceiling(
                                unit_ref=batch_unit_ref,
                                run_ref=run.run_ref,
                                attempt_ref=run.attempt_ref,
                                fence_ref=run.fence_ref,
                                failure_code=error.code,
                                provider_exit=error.recovery_checkpoint,
                            )
                        self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                        return False
                    except BundleSkillContractError as error:
                        if result is None:
                            self._observation = BundleObservation("failure", str(error))
                            return False
                        failure_code = "bundle_review_result_contract_invalid"
                        detail_code, detail_path, diagnostic, _ = (
                            self._extract_bundle_error_diagnostics(error)
                        )
                        try:
                            terminal = self._record_terminal_contract_failure(
                                unit_ref=batch_unit_ref,
                                run=run,
                                job_ref=batch_operation_ref,
                                operation_name=(
                                    f"target-batch-{graph.head_generation + 1}"
                                ),
                                native_session_ref=result.native_session_ref,
                                failure_code=failure_code,
                                detail_code=detail_code,
                                detail_path=detail_path,
                                diagnostic=diagnostic,
                            )
                        except BundleSkillUnavailable as checkpoint_error:
                            provider_safe = False
                            self._observation = BundleObservation("failure", checkpoint_error.code, classification=getattr(checkpoint_error, "upstream_classification", None))
                            return False
                        if terminal:
                            provider_safe = False
                        self._observation = BundleObservation("failure", failure_code)
                        return False
                    self._bind_rolling_replacement(run, graph, batch_unit_ref,
                        result.native_session_ref, replacement_context)
                    if result.action == "replan_required":
                        # A genuine root decision, not an empty/invalid strategy
                        # and not a Target. Settle the exact batch before AR
                        # accepts its synthesis under the current root fence.
                        self._agent_runtime.acknowledge_provider_safe_point(
                            unit_ref=batch_unit_ref, run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
                        )
                        decisions = self._agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
                        state = self._dispatch_state(graph, commits, run=run)
                        state["batch_replan"] = {
                            "schema_ref": "meta-research/bundle-batch-replan-source/v1",
                            "basis": result.replan_basis,
                            "provider_operation_ref": batch_operation_ref,
                            "provider_unit_ref": batch_unit_ref,
                            "operation_name": f"target-batch-{graph.head_generation + 1}",
                            "base_generation": graph.head_generation,
                            "base_head_receipt": batch_request.base_head_receipt,
                            "result_hash": validate_bundle_target_batch_result(batch_request, result),
                        }
                        self._agent_runtime.record_bundle_dispatch_decision(
                            run_ref=run.run_ref, attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref, native_session_ref=result.native_session_ref,
                            graph_ref=graph.graph_ref, generation=len(decisions) + 1,
                            frontier=(), state=state, action="replan_required",
                            selected_target_refs=(), rationale=result.rationale,
                            inbox_checkpoint=inbox_checkpoint,
                            idempotency_key=_operation_key("bundle-batch-replan", run.run_ref,
                                batch_operation_ref, batch_unit_ref),
                        )
                        self._observation = BundleObservation("ready")
                        return True
                    self._agent_runtime.record_bundle_target_proposal(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=result.native_session_ref,
                        graph_ref=graph.graph_ref,
                        base_generation=graph.head_generation,
                        base_head_receipt=graph.head_receipt,
                        strategy_update=result.strategy_update,
                        inbox_checkpoint=inbox_checkpoint,
                        idempotency_key=_operation_key(
                            "bundle-target-batch",
                            run.run_ref,
                            graph.head_receipt.receipt_ref,
                            inbox_checkpoint.checkpoint_ref,
                            inbox_checkpoint.checkpoint_hash,
                        ),
                    )
                    self._observation = BundleObservation("ready")
                    return True
                finally:
                    if provider_safe:
                        self._agent_runtime.acknowledge_provider_safe_point(
                            unit_ref=batch_unit_ref,
                            run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref,
                        )
            self._acknowledge_rolling_provider_boundary(
                run,
                unit_ref=batch_unit_ref,
            )
            try:
                self._research_graph.append_target_batch(
                    graph_ref=graph.graph_ref,
                    proposal_ref=pending.proposal_ref,
                    proposal=pending.proposal,
                    proposal_hash=pending.proposal_hash,
                    proposal_receipt=pending.receipt,
                )
            except OwnerConflict as error:
                if (
                    error.code in BASELINE_METHOD_REJECTION_FEEDBACK
                    or error.code
                    in {
                        "target_candidate_implementation_revision_unverified",
                        "baseline_reference_invalid",
                        "baseline_reference_not_found",
                    }
                ):
                    detail_path, diagnostic = self._owner_conflict_diagnostic(error)
                    return self._correct_rolling_result(
                        run=run, unit_ref=batch_unit_ref, job_ref=batch_operation_ref,
                        operation_name=f"target-batch-{graph.head_generation + 1}",
                        native_session_ref=pending.native_session_ref, detail_code=error.code,
                        detail_path=detail_path,
                        diagnostic=diagnostic,
                    )
                raise
            self._observation = BundleObservation("ready")
            return True
        # RG's dependency frontier includes admitted/running Targets until
        # their result is committed.  It is not a list of new launches.  Once
        # AR has accepted a launch (or owns a recoverable runtime frontier),
        # Target's own lifecycle carries the existing execution authority;
        # a new Bundle Attempt must not request that authorization again.
        # Restart-safe cascade: ensure any unlaunched Target whose ancestor
        # already has a non-commit terminal notice receives dependency_cancelled.
        for candidate_target in graph.targets:
            if candidate_target.target_ref in committed_refs:
                continue
            existing_notice = self._agent_runtime.query_target_work_notice(
                candidate_target.target_ref
            )
            if existing_notice is not None and existing_notice.kind in {
                "authorization_declined",
                "dependency_cancelled",
                "goal_cancelled",
                "technical_blocker",
                "semantic_barrier",
            }:
                self._cancel_unlaunched_dependents(graph, candidate_target.target_ref)
        frontier = tuple(
            target
            for target in self._research_graph.query_target_frontier(graph.graph_ref)
            if target.target_ref not in committed_refs
            and self._agent_runtime.query_target_frontier_entry(target.target_ref)
            is None
            and self._agent_runtime.query_admitted_target_launch(target.target_ref)
            is None
            and self._agent_runtime.query_target_work_notice(target.target_ref)
            is None
        )
        authorizations: dict[str, TargetLaunchAuthorization] = {}
        for target in frontier:
            if target.spec.get("risk_class") != "high":
                continue
            authorization, changed = self._advance_target_authorization(
                graph=graph,
                target=target,
                run=run,
            )
            if changed:
                return True
            if authorization is not None:
                authorizations[target.target_ref] = authorization
        launchable = tuple(
            target
            for target in frontier
            if target.spec.get("risk_class") != "high"
            or target.target_ref in authorizations
        )
        human_requests: dict[str, dict[str, object] | None] = {}
        for target in frontier:
            if target.spec.get("risk_class") != "high":
                continue
            projection = self._research_graph.query_target_candidate_projection(
                target_ref=target.target_ref
            )
            if projection is None:
                raise OwnerConflict("target_candidate_projection_missing")
            assertion = _target_authorization_assertion(
                graph,
                target,
                target_spec_hash=projection.projection_digest,
            )
            requirement = _target_authorization_requirement(
                graph,
                target,
                target_spec_hash=projection.projection_digest,
            )
            human_requests[target.target_ref] = self._target_human_request(
                graph.quest_ref,
                assertion,
                requirement=requirement,
                run=run,
            )
        dispatch_frontier = tuple(
            self._dispatch_target(
                graph=graph,
                target=target,
                run=run,
                authorization=authorizations.get(target.target_ref),
                human_request=human_requests.get(target.target_ref),
            )
            for target in frontier
        )
        dispatch_state = self._dispatch_state(graph, commits, run=run)
        live_goal = self._live_quest_goal_revision(request)
        frozen_goal_ref = request.context_pack.get("goal_revision_ref")
        if not isinstance(frozen_goal_ref, str) or not frozen_goal_ref:
            frozen_goal_obj = request.context_pack.get("quest_goal_revision")
            if isinstance(frozen_goal_obj, dict) and isinstance(
                frozen_goal_obj.get("goal_revision_ref"), str
            ):
                frozen_goal_ref = frozen_goal_obj["goal_revision_ref"]
        if (
            isinstance(live_goal, dict)
            and isinstance(live_goal.get("goal_revision_ref"), str)
            and live_goal.get("goal_revision_ref") != frozen_goal_ref
        ):
            dispatch_state["goal_revision_ref"] = live_goal["goal_revision_ref"]
        inbox_checkpoint = self._drain_bundle_inbox(run)
        decisions = self._agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
        latest = decisions[-1] if decisions else None
        # Preparation is observed at decision time. Polling the same research
        # state must not re-verify every candidate's input assets.
        previous_state = dict(latest.state) if latest is not None else {}
        previous_errors = previous_state.pop("launch_input_errors", None)
        root_human_request_needed = any(
            request is None for request in human_requests.values()
        )
        same_authority = latest is not None and (
            latest.attempt_ref == run.attempt_ref
            and latest.fence_ref == run.fence_ref
            and latest.graph_ref == graph.graph_ref
            and latest.native_session_ref == run.native_session_ref
            and self._operation_uses_inbox_checkpoint(
                operation_kind="dispatch",
                operation_ref=latest.decision_ref,
                checkpoint=inbox_checkpoint,
            )
        )
        pending_dispatch = (
            latest
            if same_authority
            and latest.action == "dispatch"
            and {target.target_ref for target in frontier}.intersection(latest.selected_target_refs)
            else None
        )
        same_input = same_authority and (
            latest.frontier == dispatch_frontier
            and previous_state == dispatch_state
            and (latest.action != "dispatch" or pending_dispatch is not None)
        )
        coordination_needed = bool(frontier) or coordination_after_no_action
        dispatch_generation = (
            pending_dispatch.generation
            if pending_dispatch is not None
            else len(decisions) + 1
        )
        dispatch_operation_ref = run.primary_invocation.operation_ref
        dispatch_unit_ref = _rolling_provider_unit_ref(
            operation_ref=dispatch_operation_ref,
            operation_name=f"dispatch-{dispatch_generation}",
            attempt_ref=run.attempt_ref,
        )
        if (
            pending_dispatch is None
            and coordination_needed
            and (
                not same_input or root_human_request_needed
                or _research_wait_recheck_due(latest, dispatch_frontier)
            )
        ):
            if not self._runtime_binding_is_current(run):
                return False
            if (
                same_input and not root_human_request_needed
                and time.monotonic() < self._input_error_recheck_at.get(run.run_ref, 0)
            ):
                return False
            # The root can read the launch envelope while choosing. Materialize
            # its prerequisites here; only a recorded dispatch permits admission.
            # r9 Ticket #09: permanently unavailable/unselected pre-launch inputs
            # cancel immediately into unlaunched terminal state (OV-DV-09) rather
            # than spinning in waiting.
            _permanent_input_errors = {
                "target_input_asset_unavailable",
                "target_input_asset_not_selected",
                "target_input_asset_version_not_selected",
                "target_input_evidence_not_selected",
                "target_input_selection_not_selected",
            }
            input_errors: dict[str, str] = {}
            cancelled_any_input = False
            for target in launchable:
                try:
                    if self._prepare_launch_inputs(target):
                        return True
                except OwnerConflict as error:
                    if error.code in _permanent_input_errors:
                        self._agent_runtime.publish_unlaunched_target_cancellation(
                            target.target_ref,
                            barrier_kind="technical_blocker",
                            reason=f"Pre-launch input failure: {error.code}",
                            idempotency_key=_operation_key(
                                "target-prelaunch-input-cancel", target.target_ref, error.code
                            ),
                        )
                        self._cancel_unlaunched_dependents(graph, target.target_ref)
                        cancelled_any_input = True
                    else:
                        input_errors[target.target_ref] = error.code
            if cancelled_any_input:
                self._observation = BundleObservation("ready", "target_prelaunch_input_cancelled")
                return True
            self._input_error_recheck_at.pop(run.run_ref, None)
            if (
                launchable
                and not input_errors
                and not root_human_request_needed
                and not coordination_after_no_action
                and run.native_session_ref is not None
            ):
                # r9 Ticket #09: deterministically auto-launch ready normal
                # (and already-authorized high-risk) frontier without invoking
                # provider.schedule_targets.
                self._agent_runtime.record_bundle_dispatch_decision(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    native_session_ref=run.native_session_ref,
                    graph_ref=graph.graph_ref,
                    generation=dispatch_generation,
                    frontier=dispatch_frontier,
                    state=dispatch_state,
                    action="dispatch",
                    selected_target_refs=tuple(target.target_ref for target in launchable),
                    rationale="Auto-launch ready frontier targets.",
                    inbox_checkpoint=inbox_checkpoint,
                    idempotency_key=_operation_key(
                        "bundle-auto-dispatch", run.run_ref, str(dispatch_generation)
                    ),
                )
                self._observation = BundleObservation("ready")
                return True
            if input_errors:
                dispatch_state["launch_input_errors"] = input_errors
                if (
                    same_input and latest.action == "wait" and not root_human_request_needed
                    and len(input_errors) == len(launchable) and input_errors == previous_errors
                ):
                    # The root already saw these errors. Check the Owner again
                    # later; new inbox or frontier facts can wake the root sooner.
                    self._input_error_recheck_at[run.run_ref] = time.monotonic() + _DISPATCH_RECHECK_SECONDS
                    self._observation = BundleObservation("failure", next(iter(input_errors.values())))
                    return False
            replacement_context = self._rolling_replacement_context(request, run, graph, commits)
            replayable_continuation_attempts = run.replayable_continuation_attempts
            replayable_inbox_checkpoints = (
                self._agent_runtime.query_bundle_inbox_checkpoints_for_attempts(
                    run_ref=run.run_ref, attempts=replayable_continuation_attempts,
                )
                if replayable_continuation_attempts
                else ()
            )
            dispatch_request = BundleDispatchRequest(
                stage_request_ref=request.request_ref,
                cycle_ref=request.cycle_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                graph_ref=graph.graph_ref,
                generation=dispatch_generation,
                frontier=dispatch_frontier,
                state=dispatch_state,
                root_session_ref=run.root_session_ref,
                native_session_ref=run.native_session_ref,
                runtime_binding=cast(BundleRuntimeBinding, run.runtime_binding),
                inbox_checkpoint=inbox_checkpoint.as_public_dict(),
                cycle_position=request.context_pack["cycle_position"],
                native_replacement_context=replacement_context,
                quest_goal_revision=live_goal,
                job_ref=dispatch_operation_ref,
                provider_feedback=self._agent_runtime.query_stage_provider_correction_feedback(
                    run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
                ),
                replayable_continuation_attempts=replayable_continuation_attempts,
                replayable_inbox_checkpoints=replayable_inbox_checkpoints,
                rg_overview=(
                    self._build_rg_overview(request)
                    if run.native_session_ref is None
                    else None
                ),
            )
            try:
                self._agent_runtime.begin_provider_unit(
                    unit_ref=dispatch_unit_ref,
                    operation_ref=dispatch_operation_ref,
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    unit_kind="bundle_review",
                )
            except OwnerConflict as error:
                self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                return False
            provider_safe = True
            result = None
            try:
                try:
                    provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
                    result = provider.schedule_targets(dispatch_request)
                    validate_bundle_dispatch_result(dispatch_request, result)
                    self._validate_replan_remaining_work(graph, result.action)
                except BundleSkillUnavailable as error:
                    error = self._recover_stopped_error(error, run.run_ref)
                    if error.code == "codex_operation_reconciliation_pending":
                        provider_safe = False
                    elif error.recovery_checkpoint is not None:
                        provider_safe = False
                        if self._rolling_identity_unresolved(run, error.recovery_checkpoint, error.code):
                            self._observation = BundleObservation("failure", "codex_operation_reconciliation_pending", classification=getattr(error, "upstream_classification", None))
                            return False
                        self._agent_runtime.record_stage_provider_hard_ceiling(
                            unit_ref=dispatch_unit_ref,
                            run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref,
                            failure_code=error.code,
                            provider_exit=error.recovery_checkpoint,
                        )
                    self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                    return False
                except BundleSkillContractError as error:
                    if result is None:
                        self._observation = BundleObservation("failure", str(error))
                        return False
                    failure_code = "bundle_review_result_contract_invalid"
                    detail_code, detail_path, diagnostic, _ = (
                        self._extract_bundle_error_diagnostics(error)
                    )
                    try:
                        terminal = self._record_terminal_contract_failure(
                            unit_ref=dispatch_unit_ref,
                            run=run,
                            job_ref=dispatch_operation_ref,
                            operation_name=f"dispatch-{dispatch_generation}",
                            native_session_ref=result.native_session_ref,
                            failure_code=failure_code,
                            detail_code=detail_code,
                            detail_path=detail_path,
                            diagnostic=diagnostic,
                        )
                    except BundleSkillUnavailable as checkpoint_error:
                        provider_safe = False
                        self._observation = BundleObservation("failure", checkpoint_error.code, classification=getattr(checkpoint_error, "upstream_classification", None))
                        return False
                    if terminal:
                        provider_safe = False
                    self._observation = BundleObservation("failure", failure_code)
                    return False
                self._bind_rolling_replacement(run, graph, dispatch_unit_ref,
                    result.native_session_ref, replacement_context)
                if result.action == "replan_required" and result.replan_basis is not None:
                    self._agent_runtime.acknowledge_provider_safe_point(
                        unit_ref=dispatch_unit_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                    )
                    provider_safe = False
                    dispatch_state["batch_replan"] = {
                        "schema_ref": "meta-research/bundle-batch-replan-source/v1",
                        "basis": result.replan_basis,
                        "provider_operation_ref": dispatch_operation_ref,
                        "provider_unit_ref": dispatch_unit_ref,
                        "operation_name": f"dispatch-{dispatch_request.generation}",
                        "base_generation": graph.head_generation,
                        "base_head_receipt": graph.head_receipt.as_public_dict(),
                        "result_hash": validate_bundle_dispatch_result(dispatch_request, result),
                    }
                self._agent_runtime.record_bundle_dispatch_decision(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    native_session_ref=result.native_session_ref,
                    graph_ref=graph.graph_ref,
                    generation=dispatch_request.generation,
                    frontier=dispatch_frontier,
                    state=dispatch_state,
                    action=result.action,
                    selected_target_refs=result.selected_target_refs,
                    rationale=result.rationale,
                    inbox_checkpoint=inbox_checkpoint,
                    idempotency_key=_operation_key(
                        "bundle-dispatch", run.run_ref, str(len(decisions) + 1)
                    ),
                )
                self._observation = (BundleObservation("ready") if result.action in {"dispatch", "revise_strategy"} else BundleObservation("waiting", "bundle_replan_required" if result.action == "replan_required" else "bundle_root_waiting"))
                return True
            finally:
                if provider_safe:
                    self._agent_runtime.acknowledge_provider_safe_point(
                        unit_ref=dispatch_unit_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                    )
        if pending_dispatch is not None:
            self._acknowledge_rolling_provider_boundary(
                run,
                unit_ref=dispatch_unit_ref,
            )
            launch_checkpoint = self._drain_bundle_inbox(run)
            if not self._operation_uses_inbox_checkpoint(
                operation_kind="dispatch",
                operation_ref=pending_dispatch.decision_ref,
                checkpoint=launch_checkpoint,
            ):
                self._observation = BundleObservation("ready")
                return True
            try:
                admitted_now = self._agent_runtime.settle_bundle_dispatch_launches(
                    pending_dispatch.decision_ref, authorizations=authorizations,
                )
            except OwnerConflict as error:
                _permanent_input_codes = {
                    "target_input_asset_unavailable",
                    "target_input_asset_not_selected",
                    "target_input_asset_version_not_selected",
                    "target_input_evidence_not_selected",
                    "target_input_selection_not_selected",
                }
                if error.code in _permanent_input_codes:
                    for failed_ref in pending_dispatch.selected_target_refs:
                        self._agent_runtime.publish_unlaunched_target_cancellation(
                            failed_ref,
                            barrier_kind="technical_blocker",
                            reason=f"Pre-launch input failure: {error.code}",
                            idempotency_key=_operation_key(
                                "target-prelaunch-input-cancel", failed_ref, error.code
                            ),
                        )
                        self._cancel_unlaunched_dependents(graph, failed_ref)
                    self._observation = BundleObservation("ready", "target_prelaunch_input_cancelled")
                    return True
                if error.code not in {
                    "capability_authorization_receipt_invalid",
                    "target_launch_authorization_invalid",
                    "target_launch_frontier_invalid",
                    "target_candidate_projection_required",
                }:
                    raise
                self._observation = BundleObservation("waiting", error.code)
                return False
            if admitted_now:
                self._observation = BundleObservation("waiting", "target_launch_admitted")
                return True
            self._observation = BundleObservation("ready")
            return True
        if not frontier and dispatch_state["running_targets"]:
            self._observation = BundleObservation("waiting", "target_root_running"
                if any(
                    self._agent_runtime.query_target_frontier_entry(
                        cast(str, item["target_ref"])
                    ) is not None
                    for item in cast(
                        list[dict[str, object]], dispatch_state["running_targets"]
                    )
                )
                else "target_launch_pending")
        return False

    def _validate_replan_remaining_work(self, graph: AcceptedTargetGraph, action: str) -> None:
        del graph, action
        return None

    def _batch_settlement_state(
        self,
        graph: AcceptedTargetGraph,
        committed_refs: set[str] | frozenset[str],
        *,
        check_admitted_launches: bool = True,
    ) -> dict[str, object]:
        barrier_roots: set[str] = set()
        blocker_roots: set[str] = set()
        in_flight_refs: set[str] = set()
        unlaunched_refs: set[str] = set()
        terminals: list[object] = []
        for target in graph.targets:
            tref = target.target_ref
            if tref in committed_refs:
                continue
            frontier = self._agent_runtime.query_target_frontier_entry(tref)
            notice = self._agent_runtime.query_target_work_notice(tref)
            if frontier is None:
                if notice is not None:
                    if notice.target_ref != tref:
                        raise OwnerConflict("bundle_report_handoff_invalid")
                    handoff = self._agent_runtime.read_target_run_handoff(
                        notice.handoff_manifest_ref
                    )
                    if (
                        type(handoff.terminal) is UnlaunchedTargetCancellation
                        or (
                            type(handoff.terminal) is GoalWorkDisposition
                            and handoff.terminal.disposition == "not_started"
                        )
                    ):
                        barrier_roots.add(tref)
                        terminals.append(handoff.terminal)
                        continue
                    raise OwnerConflict("bundle_report_handoff_invalid")
                if check_admitted_launches and self._agent_runtime.query_admitted_target_launch(tref) is not None:
                    in_flight_refs.add(tref)
                else:
                    unlaunched_refs.add(tref)
                continue
            if (
                frontier.state != "terminal"
                or frontier.currentness_known is not True
                or frontier.current is not True
            ):
                in_flight_refs.add(tref)
                continue
            if notice is None:
                raise OwnerConflict("bundle_report_handoff_missing")
            if notice.target_ref != tref:
                raise OwnerConflict("bundle_report_handoff_invalid")
            handoff = self._agent_runtime.read_target_run_handoff(
                notice.handoff_manifest_ref
            )
            terminals.append(handoff.terminal)
            if type(handoff.terminal) is TechnicalBlocker:
                blocker_roots.add(tref)
                barrier_roots.add(tref)
            elif type(handoff.terminal) in {SemanticBarrier, GoalWorkDisposition}:
                barrier_roots.add(tref)
            elif type(handoff.terminal) is AcceptedMeasurementClosure:
                in_flight_refs.add(tref)
            else:
                raise OwnerConflict("bundle_report_handoff_invalid")

        by_ref = {target.target_ref: target for target in graph.targets}

        def _has_barrier_ancestor(
            tref: str, visiting: frozenset[str] = frozenset()
        ) -> bool:
            if tref in barrier_roots:
                return True
            if tref in visiting:
                return False
            node = by_ref.get(tref)
            if node is None:
                return False
            return any(
                _has_barrier_ancestor(dep, visiting | {tref})
                for dep in node.dependency_refs
            )

        withdrawn_refs = {
            tref for tref in unlaunched_refs if _has_barrier_ancestor(tref)
        }
        remaining_unlaunched = unlaunched_refs - withdrawn_refs
        settled_refs = set(committed_refs) | barrier_roots | withdrawn_refs
        all_settled = (
            bool(graph.targets)
            and not in_flight_refs
            and not remaining_unlaunched
            and settled_refs == set(by_ref)
        )
        return {
            "barrier_roots": barrier_roots,
            "blocker_roots": blocker_roots,
            "withdrawn_refs": withdrawn_refs,
            "remaining_unlaunched": remaining_unlaunched,
            "in_flight_refs": in_flight_refs,
            "terminals": tuple(terminals),
            "all_settled": all_settled,
        }

    def _replan_completion_synthesis_pending(
        self, *, run: BundleStageRun, graph: AcceptedTargetGraph,
        formal_plan_content_receipt: AcceptanceReceipt,
        formal_plan_projection_receipt: AcceptanceReceipt,
    ) -> bool:
        # Historical strategies could be sealed before their last Target
        # completed. A correction must reach the Root even in that case; the
        # old seal cannot stand in for the requested updated synthesis.
        if not graph.strategy_complete or run.completion is not None or run.status == "cancelled":
            return False
        if not self._agent_runtime.bundle_replan_synthesis_pending(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
            notes_source_ref=None,
        ):
            return False
        contract = self._research_graph.query_bundle_report_contract(
            request_ref=run.request_ref, run_ref=run.run_ref, graph_ref=graph.graph_ref,
            head_receipt=graph.head_receipt,
            formal_plan_content_receipt=formal_plan_content_receipt,
            formal_plan_projection_receipt=formal_plan_projection_receipt,
        )
        return self._agent_runtime.bundle_replan_synthesis_pending(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
            notes_source_ref=contract.get("notes_source_ref"),
        )

    def _prepare_launch_inputs(self, target: AcceptedTarget) -> bool:
        graph = self._research_graph
        if graph.query_target_candidate_projection(target_ref=target.target_ref) is None:
            graph.accept_target_candidate_projection(
                target_ref=target.target_ref,
                idempotency_key=_operation_key("target-candidate-projection", target.target_ref),
            )
            return True
        return bool(target.spec["candidate"]["direct_accepted_input_asset_refs"]) and (
            graph.prepare_target_input_assets(target.target_ref)
        )

    def _advance_bundle_report_closure(
        self,
        *,
        request: StageRunRequest,
        run: BundleStageRun,
        graph: AcceptedTargetGraph,
        formal_plan_content_receipt: AcceptanceReceipt,
        formal_plan_projection_receipt: AcceptanceReceipt,
    ) -> bool | None:
        """Advance one report boundary, or return ``None`` while work is open."""

        # A completed or retired Run can no longer build another candidate.
        # Reconcile its already accepted report instead.
        if run.completion is not None or run.status == "cancelled":
            accepted = self._agent_runtime.query_bundle_run_report(run.run_ref)
            if accepted is None:
                raise OwnerConflict("bundle_report_terminal_run_missing")
            return self._consume_bundle_report(request, run, accepted)

        disposition = self._bundle_report_disposition_hint(graph)
        decisions = self._agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
        replan = decisions[-1] if decisions else None
        if (replan is not None and replan.action == "replan_required"
            and replan.graph_ref == graph.graph_ref):
            lineage_checker = getattr(
                self._agent_runtime, "bundle_dispatch_lineage_is_current", None
            )
            if (
                (replan.attempt_ref == run.attempt_ref and replan.fence_ref == run.fence_ref)
                or (callable(lineage_checker) and lineage_checker(run_ref=run.run_ref, dispatch=replan))
            ):
                # Stop expanding research while admitted work reaches its real
                # terminal handoff.  Unlaunched Targets remain pending in the report.
                for target in graph.targets:
                    frontier = self._agent_runtime.query_target_frontier_entry(target.target_ref)
                    if frontier is not None:
                        if (frontier.state != "terminal"
                            or frontier.currentness_known is not True
                            or frontier.current is not True):
                            self._observation = BundleObservation("waiting", "bundle_replan_waiting_for_target_terminal")
                            return False
                        continue
                    notice = self._agent_runtime.query_target_work_notice(
                        target.target_ref
                    )
                    if notice is not None:
                        handoff = self._agent_runtime.read_target_run_handoff(
                            notice.handoff_manifest_ref
                        )
                        if (
                            type(handoff.terminal) is GoalWorkDisposition
                            and handoff.terminal.disposition == "not_started"
                        ):
                            continue
                        raise OwnerConflict("bundle_report_handoff_invalid")
                    if self._agent_runtime.query_target_launch_ack(target.target_ref) is not None:
                        self._observation = BundleObservation("waiting", "bundle_replan_waiting_for_target_terminal")
                        return False
                if disposition not in {"blocked", "closed"}:
                    disposition = "replan_required"
        elif (
            disposition == "replan_required"
            and getattr(graph, "strategy_complete", True) is True
            and replan is not None
            and replan.graph_ref == graph.graph_ref
            and replan.action != "replan_required"
            and any(
                (frontier := self._agent_runtime.query_target_frontier_entry(target.target_ref)) is not None
                and frontier.state == "terminal"
                and frontier.currentness_known is True
                and frontier.current is True
                for target in graph.targets
            )
        ):
            disposition = "realized"
        if disposition is None:
            return None
        closing_proposals = self._agent_runtime.query_bundle_target_proposals(run.run_ref)
        closing_proposal = next(
            (
                proposal
                for proposal in reversed(closing_proposals)
                if proposal.graph_ref == graph.graph_ref
                and isinstance(proposal.strategy_update, dict)
                and proposal.strategy_update.get("strategy_complete") is True
            ),
            None,
        )
        brief_objs, closing_notes, esc_obj = self._extract_closing_report_fields(
            closing_proposal.strategy_update if closing_proposal is not None else None
        )
        try:
            candidate = self._agent_runtime.build_bundle_report_candidate(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                disposition=disposition,
                formal_plan_content_receipt=formal_plan_content_receipt,
                formal_plan_projection_receipt=formal_plan_projection_receipt,
                target_graph_ref=graph.graph_ref,
                target_graph_receipt=graph.head_receipt,
                brief_reports=brief_objs,
                notes=closing_notes,
                escalation=esc_obj,
            )
        except OwnerConflict as error:
            if error.code in {
                "bundle_report_realized_incomplete",
                "bundle_report_blocked_incomplete",
                "bundle_report_replan_incomplete",
                "bundle_report_replan_not_closed",
            }:
                return None
            raise

        latest = self._agent_runtime.query_bundle_run_report(run.run_ref)
        if latest is None or latest.report != candidate:
            report_hash = canonical_hash(projection_plain_value(candidate))
            self._agent_runtime.accept_bundle_report(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                report=candidate,
                formal_plan_content_receipt=formal_plan_content_receipt,
                formal_plan_projection_receipt=formal_plan_projection_receipt,
                target_graph_ref=graph.graph_ref,
                target_graph_receipt=graph.head_receipt,
                idempotency_key=_operation_key(
                    "bundle-report-accept", run.run_ref, report_hash
                ),
            )
            self._observation = BundleObservation("ready")
            return True
        return self._consume_bundle_report(request, run, latest)

    def _bundle_report_disposition_hint(
        self,
        graph: AcceptedTargetGraph,
    ) -> str | None:
        """Read current AR terminal projections without inventing completion."""

        if not graph.targets:
            return None
        barrier_roots: set[str] = set()
        unlaunched_refs: set[str] = set()
        handoff_manifest_refs: list[tuple[str, str]] = []
        for target in graph.targets:
            frontier = self._agent_runtime.query_target_frontier_entry(
                target.target_ref
            )
            notice = self._agent_runtime.query_target_work_notice(target.target_ref)
            if frontier is None:
                if notice is not None:
                    if notice.target_ref != target.target_ref:
                        raise OwnerConflict("bundle_report_handoff_invalid")
                    handoff = self._agent_runtime.read_target_run_handoff(
                        notice.handoff_manifest_ref
                    )
                    if (
                        type(handoff.terminal) is UnlaunchedTargetCancellation
                        or (
                            type(handoff.terminal) is GoalWorkDisposition
                            and handoff.terminal.disposition == "not_started"
                        )
                    ):
                        handoff_manifest_refs.append(
                            (target.target_ref, notice.handoff_manifest_ref)
                        )
                        barrier_roots.add(target.target_ref)
                        continue
                    raise OwnerConflict("bundle_report_handoff_invalid")
                unlaunched_refs.add(target.target_ref)
                continue
            if (
                frontier.state != "terminal"
                or frontier.currentness_known is not True
                or frontier.current is not True
            ):
                return None
            if notice is None:
                raise OwnerConflict("bundle_report_handoff_missing")
            if notice.target_ref != target.target_ref:
                raise OwnerConflict("bundle_report_handoff_invalid")
            handoff_manifest_refs.append((target.target_ref, notice.handoff_manifest_ref))

        terminals: list[object] = []
        for tref, manifest_ref in handoff_manifest_refs:
            handoff = self._agent_runtime.read_target_run_handoff(manifest_ref)
            terminals.append(handoff.terminal)
            if type(handoff.terminal) in {
                TechnicalBlocker,
                SemanticBarrier,
                GoalWorkDisposition,
                UnlaunchedTargetCancellation,
            }:
                barrier_roots.add(tref)

        by_ref = {target.target_ref: target for target in graph.targets}

        def _has_barrier_ancestor(
            tref: str, visiting: frozenset[str] = frozenset()
        ) -> bool:
            if tref in barrier_roots:
                return True
            if tref in visiting:
                return False
            node = by_ref.get(tref)
            if node is None:
                return False
            return any(
                _has_barrier_ancestor(dep, visiting | {tref})
                for dep in getattr(node, "dependency_refs", ())
            )

        non_withdrawn_unlaunched = any(
            not _has_barrier_ancestor(tref) for tref in unlaunched_refs
        )
        if non_withdrawn_unlaunched:
            return None
        if not getattr(graph, "strategy_complete", True):
            return None
        if any(
            type(terminal) in {TechnicalBlocker, UnlaunchedTargetCancellation}
            for terminal in terminals
        ):
            return "closed"
        if any(type(terminal) is SemanticBarrier for terminal in terminals):
            return "replan_required"
        if any(type(terminal) is GoalWorkDisposition for terminal in terminals):
            return "replan_required"
        if terminals and not unlaunched_refs and all(
            type(terminal) is AcceptedMeasurementClosure for terminal in terminals
        ):
            return "realized"
        return "closed"

    @staticmethod
    def _extract_closing_report_fields(
        payload: dict[str, object] | None,
    ) -> tuple[tuple[object, ...], str, object | None]:
        if not isinstance(payload, dict):
            return (), "", None
        from meta_research.bundle_protocol import BundleBriefReport, BundleEscalation

        raw_briefs = payload.get("brief_reports") or ()
        brief_objs = tuple(
            BundleBriefReport(
                brief_key=str(item["brief_key"]),
                execution=str(item["execution"]),
                note=str(item.get("note") or ""),
            )
            for item in raw_briefs
            if isinstance(item, dict)
            and isinstance(item.get("brief_key"), str)
            and isinstance(item.get("execution"), str)
        )
        raw_esc = payload.get("escalation")
        esc_obj = (
            BundleEscalation(
                kind=str(raw_esc["kind"]),
                reason=str(raw_esc["reason"]),
                details=str(raw_esc.get("details") or ""),
            )
            if isinstance(raw_esc, dict)
            and isinstance(raw_esc.get("kind"), str)
            and isinstance(raw_esc.get("reason"), str)
            else None
        )
        closing_notes = str(payload.get("notes") or "")
        return brief_objs, closing_notes, esc_obj

    def _executed_brief_keys(
        self,
        graph: AcceptedTargetGraph,
        commits: tuple[object, ...],
    ) -> tuple[str, ...]:
        committed_target_refs = {
            getattr(commit, "target_ref", None) for commit in commits
        }
        executed: set[str] = set()
        for target in graph.targets:
            notice = self._agent_runtime.query_target_work_notice(target.target_ref)
            unlaunched = False
            if notice is not None:
                handoff = self._agent_runtime.read_target_run_handoff(
                    notice.handoff_manifest_ref
                )
                if (
                    type(handoff.terminal) is UnlaunchedTargetCancellation
                    or (
                        type(handoff.terminal) is GoalWorkDisposition
                        and handoff.terminal.disposition == "not_started"
                    )
                ):
                    unlaunched = True
            if unlaunched:
                continue
            was_launched = (
                target.target_ref in committed_target_refs
                or self._agent_runtime.query_target_frontier_entry(target.target_ref) is not None
                or self._agent_runtime.query_target_launch_ack(target.target_ref) is not None
            )
            if not was_launched:
                continue
            spec = target.spec if isinstance(target.spec, dict) else {}
            keys = (
                spec.get("brief_keys")
                or (spec.get("candidate") or {}).get("experiment_keys")
                or ()
            )
            for key in keys:
                if isinstance(key, str) and key:
                    executed.add(key)
        return tuple(sorted(executed))

    def _consume_bundle_report(
        self,
        request: StageRunRequest,
        run: BundleStageRun,
        accepted: VerifiedBundleReportReceipt,
    ) -> bool:
        """Mechanically map one accepted report to its next Owner boundary."""

        disposition = accepted.report.disposition
        if disposition in {"closed", "realized", "replan_required"}:
            # A semantic barrier closes this Bundle with its unmet frozen
            # obligations intact.  Reasoning decides the successor Cycle.
            completion = run.completion
            if completion is None:
                self._agent_runtime.complete_bundle_run(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    report_ref=accepted.report_ref,
                    decision_receipt=accepted.receipt,
                    idempotency_key=_operation_key(
                        "bundle-report-complete", run.run_ref, accepted.report_ref
                    ),
                )
                self._observation = BundleObservation("ready")
                return True
            if (
                completion.outcome_ref != accepted.report_ref
                or completion.decision_receipt != accepted.receipt
            ):
                raise OwnerConflict("bundle_report_completion_invalid")
            if (
                self._advancement_engine.query_bundle_stage_commit(
                    request.request_ref
                )
                is None
            ):
                self._advancement_engine.commit_bundle_stage(
                    request_ref=request.request_ref,
                    run_ref=run.run_ref,
                    bundle_report_ref=accepted.report_ref,
                    run_completion_receipt=completion.receipt,
                    bundle_report_receipt=accepted.receipt,
                    idempotency_key=_operation_key(
                        "bundle-report-commit",
                        request.request_ref,
                        accepted.report_ref,
                    ),
                )
                self._finish_bundle_jobs(run)
                self._observation = BundleObservation("ready")
                return True
            self._finish_bundle_jobs(run)
            self._observation = BundleObservation("ready")
            return False

        recorded = self._advancement_engine.query_bundle_report_disposition(
            accepted.report_ref
        )
        if recorded is None:
            self._advancement_engine.record_bundle_report_disposition(
                request_ref=request.request_ref,
                run_ref=run.run_ref,
                bundle_report_ref=accepted.report_ref,
                bundle_report_receipt=accepted.receipt,
                idempotency_key=_operation_key(
                    "bundle-report-disposition",
                    request.request_ref,
                    accepted.report_ref,
                ),
            )
            self._observation = BundleObservation("ready")
            return True
        if (
            recorded.request_ref != request.request_ref
            or recorded.run_ref != run.run_ref
            or recorded.report_ref != accepted.report_ref
            or recorded.report_hash != accepted.report_hash
            or recorded.disposition != disposition
            or recorded.report_receipt != accepted.receipt
        ):
            raise OwnerConflict("bundle_report_disposition_invalid")
        if disposition == "blocked":
            self._observation = BundleObservation("waiting", "bundle_report_blocked")
            return False
        raise OwnerConflict("bundle_report_disposition_invalid")

    def _advance_target_authorization(
        self,
        *,
        graph: AcceptedTargetGraph,
        target: AcceptedTarget,
        run: BundleStageRun,
    ) -> tuple[TargetLaunchAuthorization | None, bool]:
        projection = self._research_graph.query_target_candidate_projection(
            target_ref=target.target_ref
        )
        if projection is None:
            self._research_graph.accept_target_candidate_projection(
                target_ref=target.target_ref,
                idempotency_key=_operation_key(
                    "target-candidate-projection", target.target_ref
                ),
            )
            self._observation = BundleObservation("ready")
            return None, True
        if projection.source_spec_hash != target.spec_hash:
            raise OwnerConflict("target_candidate_projection_source_invalid")
        assertion = _target_authorization_assertion(
            graph,
            target,
            target_spec_hash=projection.projection_digest,
        )
        requirement = _target_authorization_requirement(
            graph,
            target,
            target_spec_hash=projection.projection_digest,
        )
        request = self._target_human_request(
            graph.quest_ref,
            assertion,
            requirement=requirement,
            run=run,
        )
        if request is None:
            # The durable frontier below carries the exact command to the
            # current Bundle root Agent.  A daemon/provider path must never
            # impersonate that root by opening the formal request itself.
            self._observation = BundleObservation("waiting", "target_high_risk_authorization_required")
            return None, False
        responses = cast(list[dict[str, object]], request.get("responses", []))
        declined = tuple(
            cast(str, response["response_ref"])
            for response in responses
            if response.get("decision") == "declined"
            and isinstance(response.get("response_ref"), str)
        )
        deferred = tuple(
            cast(str, response["response_ref"])
            for response in responses
            if response.get("decision") == "deferred"
            and isinstance(response.get("response_ref"), str)
        )
        disposition_obj = request.get("disposition")
        disposition_reason = (
            disposition_obj.get("reason_code")
            if isinstance(disposition_obj, dict)
            else request.get("reason_code")
        )
        is_declined = bool(
            declined
            or request.get("status") == "declined"
            or disposition_reason in {"human_declined_exact_obligation", "target_authorization_declined"}
        )
        is_deferred = bool(
            not is_declined
            and (
                deferred
                or disposition_reason == "human_deferred_exact_obligation"
            )
        )
        if is_declined:
            decline_note = next(
                (
                    str(response.get("note") or "").strip()
                    for response in responses
                    if (not declined or response.get("response_ref") in declined)
                    and isinstance(response.get("note"), str)
                    and str(response.get("note")).strip()
                ),
                "High-risk authorization declined by human.",
            )
            if request.get("status") == "open" and declined:
                self._agent_runtime.evaluate_human_request(
                    cast(str, request["request_ref"]),
                    response_refs=declined,
                    decision="declined",
                    reason_code="target_authorization_declined",
                    accepted_evidence_refs=(),
                    idempotency_key=_operation_key(
                        "target-human-decline", target.target_ref
                    ),
                )
            # Q3-slim 1A: idempotently cancel ONLY this declined target_ref into Bundle Inbox
            # (no ar_target_launches row fabricated), and settle dependent unlaunched targets.
            self._agent_runtime.publish_unlaunched_target_cancellation(
                target.target_ref,
                barrier_kind="authorization_declined",
                reason=decline_note,
                idempotency_key=_operation_key(
                    "target-auth-declined-cancel", target.target_ref
                ),
            )
            self._cancel_unlaunched_dependents(graph, target.target_ref)
            self._observation = BundleObservation("ready", "target_high_risk_authorization_declined")
            return None, True
        if is_deferred:
            self._observation = BundleObservation("waiting", "target_high_risk_authorization_deferred")
            return None, False
        if request.get("status") == "open":
            authorization_ref = self._target_authorization_receipt(
                request, requirement
            )
            provided = tuple(
                cast(str, response["response_ref"])
                for response in responses
                if response.get("decision") == "provided"
                and isinstance(response.get("response_ref"), str)
                and isinstance(response.get("facts"), dict)
                and (
                    cast(dict[str, object], response["facts"]).get(
                        "authorization_receipt_ref"
                    )
                    == authorization_ref
                    or (
                        self._is_legacy_target_authorization_request(request)
                        and "authorization_receipt_ref"
                        not in cast(dict[str, object], response["facts"])
                    )
                )
            )
            if provided and authorization_ref is not None:
                self._agent_runtime.evaluate_human_request(
                    cast(str, request["request_ref"]),
                    response_refs=provided,
                    decision="satisfied",
                    reason_code="target_authorization_verified",
                    accepted_evidence_refs=(authorization_ref,),
                    idempotency_key=_operation_key(
                        "target-human-satisfy", target.target_ref
                    ),
                )
                return None, True
            self._observation = BundleObservation("waiting", "target_high_risk_authorization_required")
            return None, False
        if request.get("status") == "declined":
            self._observation = BundleObservation("waiting", "target_high_risk_authorization_declined")
            return None, False
        if request.get("status") != "satisfied":
            self._observation = BundleObservation("waiting", "target_high_risk_authorization_required")
            return None, False
        current_waiter = self._target_human_waiter(
            request,
            target=target,
            assertion=assertion,
            run=run,
        )
        authorization_ref = self._target_authorization_receipt(
            request, requirement
        )
        if current_waiter is None or authorization_ref is None:
            self._observation = BundleObservation("failure", "target_high_risk_authorization_stale")
            return None, False
        if current_waiter.get("status") == "blocked":
            validation = self._agent_runtime.validate_human_request_waiter(
                cast(str, request["request_ref"]),
                waiter_ref=cast(str, current_waiter["waiter_ref"]),
                generation=cast(int, current_waiter["generation"]),
                target_assertion=cast(
                    dict[str, object], current_waiter["target_assertion"]
                ),
                other_blockers=(),
                authorization_receipt_ref=authorization_ref,
                idempotency_key=_operation_key(
                    "target-human-resume", target.target_ref
                ),
            )
            if validation.get("status") == "released":
                return None, True
            reason = validation.get("reason")
            self._observation = BundleObservation("failure", cast(str, reason["code"])
                if isinstance(reason, dict) and isinstance(reason.get("code"), str)
                else "target_high_risk_authorization_stale")
            return None, False
        if current_waiter.get("status") not in {"released", "consumed"}:
            self._observation = BundleObservation("failure", "target_high_risk_authorization_stale")
            return None, False
        self._observation = BundleObservation("ready")
        return (
            TargetLaunchAuthorization(
                request_ref=cast(str, request["request_ref"]),
                waiter_ref=cast(str, current_waiter["waiter_ref"]),
                generation=cast(int, current_waiter["generation"]),
                authorization_receipt_ref=authorization_ref,
            ),
            False,
        )

    def _target_human_request(
        self,
        quest_ref: str,
        assertion: dict[str, object],
        *,
        requirement: dict[str, object],
        run: BundleStageRun | None,
    ) -> dict[str, object] | None:
        target_condition = (
            assertion.get("condition")
            if isinstance(assertion.get("condition"), dict)
            else assertion
        )
        expected_target_ref = target_condition.get("target_ref")
        expected_spec_hash = target_condition.get("target_spec_hash")
        matches = []
        for request in self._agent_runtime.query_human_requests(
            quest_ref=quest_ref, include_history=True
        ):
            if (
                request.get("kind") != "capability_authorization"
                or request.get("issuer") != "agent_runtime"
                or request.get("current") is not True
            ):
                continue
            req_auth = request.get("required_authorization")
            req_scope = req_auth.get("scope") if isinstance(req_auth, dict) else None
            if (
                isinstance(req_scope, dict)
                and req_scope.get("authorization_mode") == "single_target"
                and req_scope.get("quest_ref") == quest_ref
                and req_scope.get("target_ref") == expected_target_ref
                and req_scope.get("target_spec_hash") == expected_spec_hash
            ):
                # Logical business key match (quest_ref, target_ref, target_spec_hash):
                # intentionally decouples volatile attempt_ref/fence_ref/waiter_generation
                # so technical rotations inherit valid approvals without re-prompting.
                matches.append(request)
                continue
            if (
                request.get("required_authorization") == requirement
                and request.get("obligation") == _TARGET_AUTHORIZATION_OBLIGATION
                and request.get("business_purpose") == _TARGET_AUTHORIZATION_PURPOSE
                and request.get("acceptance_conditions")
                == list(_TARGET_AUTHORIZATION_ACCEPTANCE_CONDITIONS)
            ):
                raw_target = request.get("target_assertion")
                bound = (
                    target_execution_technical_binding(cast(dict[str, object], raw_target))
                    if isinstance(raw_target, dict)
                    else raw_target
                )
                if bound == assertion:
                    matches.append(request)
        if len(matches) > 1:
            raise OwnerConflict("target_human_request_conflict")
        return matches[0] if matches else None

    @staticmethod
    def _target_human_waiter(
        request: dict[str, object],
        *,
        target: AcceptedTarget,
        assertion: dict[str, object],
        run: BundleStageRun,
    ) -> dict[str, object] | None:
        waiters_value = request.get("direct_waiters")
        if not isinstance(waiters_value, list) or any(
            not isinstance(item, dict) for item in waiters_value
        ):
            return None
        waiters = cast(list[dict[str, object]], waiters_value)
        req_auth = request.get("required_authorization")
        req_scope = req_auth.get("scope") if isinstance(req_auth, dict) else None
        is_logical_target_auth = (
            isinstance(req_scope, dict)
            and req_scope.get("authorization_mode") == "single_target"
            and req_scope.get("target_ref") == target.target_ref
        )
        matching = []
        for item in waiters:
            if item.get("wait_scope") != "local" or item.get("other_blockers") != []:
                continue
            if is_logical_target_auth and item.get("waiter_ref") in {
                target.target_ref,
                f"root_run:{run.run_ref}",
            }:
                matching.append(item)
                continue
            request_assertion = request.get("target_assertion")
            if request_assertion == assertion and item.get("waiter_ref") == target.target_ref and item.get("generation") == 1:
                matching.append(item)
            elif (
                isinstance(request_assertion, dict)
                and target_execution_technical_binding(request_assertion)
                == _root_target_authorization_assertion(run, assertion)
                and item.get("waiter_ref") == f"root_run:{run.run_ref}"
                and item.get("generation") == run.attempt_generation
            ):
                matching.append(item)
        if len(matching) > 1:
            raise OwnerConflict("target_human_waiter_conflict")
        return matching[0] if matching else None

    def _cancel_unlaunched_dependents(
        self, graph: AcceptedTargetGraph, root_target_ref: str
    ) -> None:
        """Cascade 1A dependency_cancelled to unlaunched descendants without ar_target_launches."""
        queue = [root_target_ref]
        visited: set[str] = {root_target_ref}
        while queue:
            current = queue.pop(0)
            for candidate in graph.targets:
                if candidate.target_ref in visited:
                    continue
                if current not in getattr(candidate, "dependency_refs", ()):
                    continue
                visited.add(candidate.target_ref)
                if (
                    self._agent_runtime.query_target_frontier_entry(candidate.target_ref) is None
                    and self._agent_runtime.query_admitted_target_launch(candidate.target_ref) is None
                    and self._agent_runtime.query_target_work_notice(candidate.target_ref) is None
                ):
                    self._agent_runtime.publish_unlaunched_target_cancellation(
                        candidate.target_ref,
                        barrier_kind="dependency_cancelled",
                        reason=f"Cancelled because upstream Target {current} did not start.",
                        idempotency_key=_operation_key(
                            "target-dep-cancel", candidate.target_ref, current
                        ),
                    )
                    queue.append(candidate.target_ref)

    def _target_authorization_receipt(
        self, request: dict[str, object], requirement: dict[str, object]
    ) -> str | None:
        if self._human_collaboration is None:
            return None
        request_ref = request.get("request_ref")
        if not isinstance(request_ref, str) or not request_ref:
            raise OwnerConflict("target_human_request_invalid")
        responses = request.get("responses")
        if not isinstance(responses, list):
            return None
        status = request.get("status")
        selected_responses: list[dict[str, object]]
        if status == "satisfied":
            evaluation = request.get("evaluation")
            if not isinstance(evaluation, dict):
                return None
            evaluated_response_refs = evaluation.get("response_refs")
            evidence_refs = evaluation.get("accepted_evidence_refs")
            if (
                evaluation.get("decision") != "satisfied"
                or not isinstance(evaluated_response_refs, list)
                or not isinstance(evidence_refs, list)
                or len(evidence_refs) != 1
                or not isinstance(evidence_refs[0], str)
            ):
                return None
            receipt_ref = cast(str, evidence_refs[0])
            selected_responses = [
                response
                for response in responses
                if isinstance(response, dict)
                and response.get("decision") == "provided"
                and response.get("response_ref") in evaluated_response_refs
            ]
            if not selected_responses:
                return None
        elif status == "open":
            if not responses or not isinstance(responses[-1], dict):
                return None
            latest_response = cast(dict[str, object], responses[-1])
            if (
                latest_response.get("decision") != "provided"
                or not isinstance(latest_response.get("response_ref"), str)
            ):
                return None
            selected_responses = [latest_response]
            latest_facts = latest_response.get("facts")
            receipt_ref = (
                None
                if not isinstance(latest_facts, dict)
                else latest_facts.get("authorization_receipt_ref")
            )
            if receipt_ref is not None and not isinstance(receipt_ref, str):
                return None
        else:
            return None

        selected_receipt_refs = {
            cast(str, cast(dict[str, object], response["facts"])[
                "authorization_receipt_ref"
            ])
            for response in selected_responses
            if isinstance(response.get("facts"), dict)
            and isinstance(
                cast(dict[str, object], response["facts"]).get(
                    "authorization_receipt_ref"
                ),
                str,
            )
        }
        if selected_receipt_refs:
            if len(selected_receipt_refs) != 1:
                raise OwnerConflict("target_authorization_conflict")
            selected_receipt_ref = next(iter(selected_receipt_refs))
            if status == "satisfied" and selected_receipt_ref != receipt_ref:
                return None
            receipt_ref = selected_receipt_ref
        else:
            legacy_receipt_ref = self._legacy_target_authorization_receipt(
                request, requirement
            )
            if legacy_receipt_ref is None:
                return None
            if status == "satisfied" and legacy_receipt_ref != receipt_ref:
                return None
            receipt_ref = legacy_receipt_ref

        waiters = request.get("direct_waiters")
        if not isinstance(waiters, list):
            return None
        validations = [
            waiter.get("resume_validation")
            for waiter in waiters
            if isinstance(waiter, dict)
            and isinstance(waiter.get("resume_validation"), dict)
        ]
        if any(
            cast(dict[str, object], validation).get(
                "authorization_receipt_ref"
            )
            != receipt_ref
            for validation in validations
        ):
            return None
        try:
            self._human_collaboration.verify_capability_authorization(
                requirement=requirement,
                receipt_ref=receipt_ref,
            )
        except OwnerConflict:
            return None
        return receipt_ref

    def _legacy_target_authorization_receipt(
        self, request: dict[str, object], requirement: dict[str, object]
    ) -> str | None:
        """Resolve only persisted pre-Root request/Quest authorization pairs."""

        if (
            self._human_collaboration is None
            or not self._is_legacy_target_authorization_request(request)
        ):
            return None
        assertion = request.get("target_assertion")
        quest_ref = request.get("quest_ref")
        if (
            not isinstance(assertion, dict)
            or not isinstance(quest_ref, str)
            or assertion.get("quest_ref") != quest_ref
        ):
            return None
        projection = self._human_collaboration.query_collaboration_projection(
            (f"quest:{quest_ref}",)
        )
        matches = [
            authorization
            for authorization in projection.get("authorizations", [])
            if authorization.get("authorization_kind") == "capability"
            and authorization.get("status") == "granted"
            and authorization.get("is_current") is True
            and authorization.get("requirement") == requirement
            and isinstance(authorization.get("receipt_ref"), str)
        ]
        if len(matches) > 1:
            raise OwnerConflict("target_authorization_conflict")
        return None if not matches else cast(str, matches[0]["receipt_ref"])

    @staticmethod
    def _is_legacy_target_authorization_request(
        request: dict[str, object],
    ) -> bool:
        assertion = request.get("target_assertion")
        return bool(
            request.get("open_effect") is None
            and isinstance(assertion, dict)
            and assertion.get("schema_ref")
            == "meta-research/target-execution-assertion/v1"
        )

    def _dispatch_state(
        self,
        graph: AcceptedTargetGraph,
        commits: tuple[TargetCommit, ...],
        *,
        run: BundleStageRun,
    ) -> dict[str, object]:
        committed = {commit.target_ref: commit for commit in commits}
        settlement = self._batch_settlement_state(
            graph, committed, check_admitted_launches=False
        )
        settled_non_commit = (
            cast(set[str], settlement["barrier_roots"])
            | cast(set[str], settlement["withdrawn_refs"])
        )
        blocked: list[dict[str, object]] = []
        running: list[dict[str, object]] = []
        for target in graph.targets:
            if target.target_ref in committed or target.target_ref in settled_non_commit:
                continue
            frontier = self._agent_runtime.query_target_frontier_entry(
                target.target_ref
            )
            notice = self._agent_runtime.query_target_work_notice(
                target.target_ref
            )
            # Existing execution is already authenticated by its frontier.
            # The independent Target may commit after the earlier commits read;
            # rechecking first-launch eligibility here would reject that success.
            launch = (
                self._agent_runtime.query_admitted_target_launch(target.target_ref)
                if frontier is None
                else None
            )
            if notice is not None and notice.kind == "coordination_required":
                blocked.append(
                    {
                        "target_ref": target.target_ref,
                        "reason": {
                            "code": "target_" + notice.kind,
                            "compact_reason": notice.compact_reason,
                            "pending_obligation_refs": list(
                                notice.pending_obligation_refs
                            ),
                        },
                    }
                )
                continue
            if frontier is not None or launch is not None:
                running.append(
                    {
                        "target_ref": target.target_ref,
                        "target_run_ref": (
                            frontier.current_handle.target_run_ref
                            if frontier is not None
                            else launch.target_run_ref
                        ),
                    }
                )
                continue
            if target.spec.get("risk_class") == "high":
                projection = (
                    self._research_graph.query_target_candidate_projection(
                        target_ref=target.target_ref
                    )
                )
                request = (
                    None
                    if projection is None
                    else self._target_human_request(
                        graph.quest_ref,
                        _target_authorization_assertion(
                            graph,
                            target,
                            target_spec_hash=projection.projection_digest,
                        ),
                        requirement=_target_authorization_requirement(
                            graph,
                            target,
                            target_spec_hash=projection.projection_digest,
                        ),
                        run=run,
                    )
                )
                if request is None or request.get("status") != "satisfied":
                    blocked.append(
                        {
                            "target_ref": target.target_ref,
                            "reason": {
                                "code": (
                                    "target_high_risk_authorization_declined"
                                    if request is not None
                                    and request.get("status") == "declined"
                                    else "target_high_risk_authorization_required"
                                )
                            },
                        }
                    )
        return {
            "schema_ref": "meta-research/bundle-dispatch-state/v1",
            "research_time_constraint": research_time_work_constraint(
                self._advancement_engine.query_research_time(graph.quest_ref)),
            "target_commit_refs": [commit.commit_ref for commit in commits],
            "running_targets": running,
            "blocked_targets": blocked,
            "strategy_revision_available": (
                not graph.strategy_complete
                and bool(settlement["all_settled"])
                and not running
                and not blocked
            ),
        }

    def _dispatch_target(
        self,
        *,
        graph: AcceptedTargetGraph,
        target: AcceptedTarget,
        run: BundleStageRun,
        authorization: TargetLaunchAuthorization | None,
        human_request: dict[str, object] | None,
    ) -> dict[str, object]:
        value = self._target_projection(target)
        risk_class = target.spec.get("risk_class")
        if risk_class != "high":
            return value
        projection = self._research_graph.query_target_candidate_projection(
            target_ref=target.target_ref
        )
        if projection is None or projection.source_spec_hash != target.spec_hash:
            raise OwnerConflict("target_candidate_projection_source_invalid")
        assertion = _target_authorization_assertion(
            graph,
            target,
            target_spec_hash=projection.projection_digest,
        )
        requirement = _target_authorization_requirement(
            graph,
            target,
            target_spec_hash=projection.projection_digest,
        )
        value["dispatch_allowed"] = authorization is not None
        value["human_request_ref"] = (
            None if human_request is None else human_request.get("request_ref")
        )
        value["human_request_status"] = (
            "not_open" if human_request is None else human_request.get("status")
        )
        if authorization is None:
            value["human_request_command"] = _target_authorization_command(
                target=target,
                run=run,
                assertion=assertion,
                requirement=requirement,
                human_request=human_request,
            )
        return value

    def _build_rg_overview(self, request: BundleStageRequest) -> dict[str, object]:
        from meta_research.rg_overview import build_rg_overview

        return build_rg_overview(
            self._research_graph,
            self._research_memory,
            quest_ref=request.accepted_question.quest_ref,
            current_question_ref=request.accepted_question.question_ref,
            human_collaboration=self._human_collaboration,
        )

    def _rolling_replacement_context(self, request, run, graph, commits):
        del request
        if run.native_session_ref is not None:
            return None
        basis = self._agent_runtime.query_stage_native_replacement_context(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref)
        if basis is None:
            raise OwnerConflict("bundle_native_replacement_context_missing")
        return {
            "isolation_basis": basis,
            "accepted_target_graph": {
                "graph_ref": graph.graph_ref,
                "generation": graph.head_generation,
                "head_receipt": graph.head_receipt.as_public_dict(),
                "targets": [
                    {
                        "target_ref": target.target_ref,
                        "target_key": target.target_key,
                        "dependency_refs": list(target.dependency_refs),
                    }
                    for target in graph.targets
                ],
                "target_commits": [
                    {
                        "commit_ref": commit.commit_ref,
                        "target_ref": commit.target_ref,
                        "closure_hash": commit.closure_hash,
                    }
                    for commit in commits
                ],
            },
        }

    def _bind_rolling_replacement(self, run, graph, unit_ref, native_session_ref, context):
        if context is None:
            return
        self._agent_runtime.bind_bundle_rolling_replacement_session(
            unit_ref=unit_ref, run_ref=run.run_ref, attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref, graph_ref=graph.graph_ref,
            graph_receipt=graph.receipt, native_session_ref=native_session_ref,
            proof=context["isolation_basis"])

    _target_projection = staticmethod(target_projection)
    _target_commit_projection = staticmethod(target_commit_projection)

    def _evidence_for_commits(self, quest_ref: str, commits) -> tuple[dict[str, object], ...]:
        """Read this graph's exact published roots even outside the Plan page."""
        evidence: list[dict[str, object]] = []
        refs = tuple(commit.commit_ref for commit in commits)
        for offset in range(0, len(refs), 256):
            _revision, batch = self._research_graph.query_plan_evidence_catalog(
                quest_ref=quest_ref, target_commit_refs=refs[offset:offset + 256],
                current_only=False,
            )
            evidence.extend(batch)
        return tuple(evidence)

    def _publish_target_commit_evidence(
        self,
        *,
        quest_ref: str,
        commit: TargetCommit,
    ) -> None:
        document = target_commit_evidence_document(commit)
        intake = self._research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name=f"{commit.commit_ref}-evidence.json",
                media_type=TARGET_COMMIT_EVIDENCE_MEDIA_TYPE,
                content=canonical_json(document).encode("utf-8"),
                provenance=target_commit_evidence_provenance(commit),
            ),
            idempotency_key=_operation_key("target-evidence-intake", commit.commit_ref),
        )
        if intake.status != "accepted" or intake.asset is None:
            raise OwnerConflict("target_commit_evidence_not_accepted")
        self._research_graph.accept_asset_role(
            binding=intake.asset.as_binding(),
            role="evidence",
            quest_ref=quest_ref,
            idempotency_key=_operation_key("target-evidence-role", commit.commit_ref),
        )

    def _current_target_execution(
        self, frontier: TargetFrontierEntry | None,
    ) -> dict[str, object] | None:
        """Observe the exact current root independently of research acceptance.

        A launched Target can still await a scientific result after its native
        turn or mechanical lifecycle has ended. Neither fact changes the graph.
        """
        if frontier is None:
            return None
        handle = frontier.current_handle
        execution: dict[str, object] = {
            "target_ref": handle.target_ref,
            "target_run_ref": handle.target_run_ref,
            "root_session_ref": handle.root_session_ref,
            "attempt_ref": handle.execution_attempt_ref,
            "attempt_generation": None,
            "fence_ref": handle.execution_fence_ref,
            "status": "stopped" if frontier.state == "terminal" else "unavailable",
            "observation_only": True,
        }
        if frontier.state == "terminal" or self._harnesses is None:
            return execution
        try:
            observed = self._harnesses.query_target_root_observations(
                handle.target_ref, limit=1,
            )
        except HarnessAdmissionError:
            return execution
        if (
            observed.target_ref, observed.target_run_ref, observed.root_session_ref,
            observed.attempt_ref, observed.fence_ref,
        ) != (
            handle.target_ref, handle.target_run_ref, handle.root_session_ref,
            handle.execution_attempt_ref, handle.execution_fence_ref,
        ):
            return execution
        execution["attempt_generation"] = observed.attempt_generation
        execution["status"] = {
            "connecting": "pending", "live": "running",
            "turn_complete": "completed", "terminal": "failed",
            "replaced": "stopped",
        }.get(observed.status, "unavailable")
        return execution

    def query_current(self) -> dict[str, object]:
        current = self._discover_current_cycle()
        if current is None:
            return _not_eligible_projection(
                cycle_ref=None,
                question_ref=None,
                reason_code="accepted_cycle_unavailable",
                next_stage=None,
            )
        eligible, reason_code, next_stage = self._qualify(current)
        if eligible is None:
            return _not_eligible_projection(
                cycle_ref=current.cycle_ref,
                question_ref=current.question.question_ref,
                reason_code=reason_code or "accepted_formal_plan_unavailable",
                next_stage=next_stage,
            )
        request = self._advancement_engine.query_bundle_stage_request(current.cycle_ref)
        if request is not None:
            self._assert_request(request, eligible)
        run = (
            None
            if request is None
            else self._agent_runtime.query_bundle_stage_run(request.request_ref)
        )
        graph = (
            None
            if request is None
            else self._research_graph.query_target_graph(request.request_ref)
        )
        stage_commit = (
            None
            if request is None
            else self._advancement_engine.query_bundle_stage_commit(request.request_ref)
        )
        bundle_report = (
            None
            if run is None
            else self._agent_runtime.query_bundle_run_report(run.run_ref)
        )
        report_disposition = (
            None
            if bundle_report is None
            else self._advancement_engine.query_bundle_report_disposition(
                bundle_report.report_ref
            )
        )
        graph_projection = {
            "status": "not_attempted",
            "targets": [],
            "frontier": [],
        }
        graph_rejection = None
        if run is not None and graph is None:
            lineage_execution = run.execution or run.predecessor_execution
            if lineage_execution is not None:
                graph_rejection = (
                    self._research_graph.query_target_graph_rejection(
                        lineage_execution.submission_ref
                    )
                )
                if graph_rejection is not None and (
                    graph_rejection.request_ref != request.request_ref
                    or graph_rejection.run_ref != run.run_ref
                    or graph_rejection.attempt_ref
                    != lineage_execution.attempt_ref
                    or graph_rejection.fence_ref != lineage_execution.fence_ref
                    or graph_rejection.target_plan_hash
                    != lineage_execution.material_outcome_hash
                    or graph_rejection.execution_payload_hash
                    != lineage_execution.payload_hash
                    or graph_rejection.execution_receipt
                    != lineage_execution.receipt
                    or (
                        run.predecessor_execution is lineage_execution
                        and run.rejection_receipt != graph_rejection.receipt
                    )
                ):
                    raise OwnerConflict("target_graph_rejection_binding_invalid")
        if graph_rejection is not None:
            graph_projection = _public_target_graph_rejection(graph_rejection)
        target_commit_projection: list[dict[str, object]] = []
        baseline_pool: list[dict[str, object]] = []
        if graph is not None:
            frontier = self._research_graph.query_target_frontier(graph.graph_ref)
            frontier_refs = {target.target_ref for target in frontier}
            commits = self._research_graph.query_target_commits(graph.graph_ref)
            commit_by_target = {commit.target_ref: commit for commit in commits}
            frontier_by_target = {}
            observation_errors = {}
            for target in graph.targets:
                if target.target_ref in commit_by_target or (
                    run is not None and (run.completion is not None or run.status == "cancelled")
                ):
                    # Accepted results (and settled terminal runs) no longer
                    # need an active execution frontier.
                    frontier_by_target[target.target_ref] = None
                    continue
                try:
                    frontier_by_target[target.target_ref] = (
                        self._agent_runtime.query_target_frontier_entry(target.target_ref)
                    )
                except OwnerConflict as error:
                    # A failed current-execution check must not hide accepted
                    # research artifacts. Execution paths keep their strict read.
                    frontier_by_target[target.target_ref] = None
                    observation_errors[target.target_ref] = error.code
            notice_by_target = {
                target.target_ref: self._agent_runtime.query_target_work_notice(
                    target.target_ref
                )
                for target in graph.targets
            }
            # A verified frontier already carries the displayed TargetRun identity.
            # Only missing or failed frontier reads need the original launch fallback.
            launch_by_target = {
                target.target_ref: self._agent_runtime.query_admitted_target_launch(
                    target.target_ref
                )
                for target in graph.targets
                if target.target_ref not in commit_by_target
                and frontier_by_target[target.target_ref] is None
            }
            canonical_statuses: dict[str, str] = {}
            if self._database is not None:
                with self._database.read() as connection:
                    canonical_statuses = batch_resolve_target_statuses(
                        connection,
                        [target.target_ref for target in graph.targets],
                        quest_ref=graph.quest_ref,
                    )
            target_rows: list[dict[str, object]] = []
            for target in graph.targets:
                target_frontier = frontier_by_target[target.target_ref]
                target_notice = notice_by_target[target.target_ref]
                target_launch = launch_by_target.get(target.target_ref)
                blocker = None
                if target.target_ref in observation_errors:
                    status = "blocked"
                    blocker = {"code": observation_errors[target.target_ref]}
                elif target.target_ref in commit_by_target:
                    status = "committed"
                elif target_notice is not None and target_notice.kind in {
                    "coordination_required",
                    "semantic_change_required",
                }:
                    status = "blocked"
                    blocker = {
                        "code": "target_" + target_notice.kind,
                        "compact_reason": target_notice.compact_reason,
                        "pending_obligation_refs": list(
                            target_notice.pending_obligation_refs
                        ),
                    }
                elif target_frontier is not None or target_launch is not None:
                    status = "running"
                elif (
                    target.spec.get("risk_class") == "high"
                    and target.target_ref in frontier_refs
                ):
                    projection = (
                        self._research_graph.query_target_candidate_projection(
                            target_ref=target.target_ref
                        )
                    )
                    human_request = (
                        None
                        if projection is None
                        else self._target_human_request(
                            graph.quest_ref,
                            _target_authorization_assertion(
                                graph,
                                target,
                                target_spec_hash=projection.projection_digest,
                            ),
                            requirement=_target_authorization_requirement(
                                graph,
                                target,
                                target_spec_hash=projection.projection_digest,
                            ),
                            run=run,
                        )
                    )
                    waiter = (
                        None
                        if human_request is None or run is None
                        else self._target_human_waiter(
                            human_request,
                            target=target,
                            assertion=_target_authorization_assertion(
                                graph,
                                target,
                                target_spec_hash=projection.projection_digest,
                            ),
                            run=run,
                        )
                    )
                    if (
                        human_request is not None
                        and human_request.get("status") == "satisfied"
                        and waiter is not None
                        and waiter.get("status") in {"released", "consumed"}
                        and target.target_ref in frontier_refs
                    ):
                        status = "ready"
                    else:
                        status = "blocked"
                        blocker = {
                            "code": (
                                "target_high_risk_authorization_declined"
                                if human_request is not None
                                and human_request.get("status") == "declined"
                                else "target_high_risk_authorization_required"
                            )
                        }
                elif target.target_ref in frontier_refs:
                    status = "ready"
                else:
                    status = "blocked_by_dependency"
                canonical_status = canonical_statuses.get(target.target_ref)
                if canonical_status is None:
                    if target.target_ref in commit_by_target:
                        canonical_status = "committed"
                    elif target_frontier is not None or target_launch is not None:
                        canonical_status = "running"
                    else:
                        canonical_status = "pending"
                target_rows.append(
                    {
                        "target_ref": target.target_ref,
                        "target_key": target.target_key,
                        "spec_hash": target.spec_hash,
                        "dependency_refs": list(target.dependency_refs),
                        "target_run_ref": (
                            commit_by_target[target.target_ref].target_run_ref
                            if target.target_ref in commit_by_target
                            else (
                                target_frontier.current_handle.target_run_ref
                                if target_frontier is not None
                                else (
                                    None
                                    if target_launch is None
                                    else target_launch.target_run_ref
                                )
                            )
                        ),
                        "status": status,
                        "canonical_status": canonical_status,
                        "current_execution": self._current_target_execution(target_frontier),
                        "blocker": blocker,
                        "receipt": target.receipt.as_public_dict(),
                    }
                )
            graph_projection = {
                "status": "accepted",
                "graph_ref": graph.graph_ref,
                "formal_plan_ref": graph.formal_plan_ref,
                "target_plan_hash": graph.target_plan_hash,
                "head_generation": graph.head_generation,
                "strategy_complete": graph.strategy_complete,
                "target_set_hash": graph.target_set_hash,
                "coverage_hash": graph.coverage_hash,
                "root_receipt": graph.receipt.as_public_dict(),
                "head_receipt": graph.head_receipt.as_public_dict(),
                "receipt": graph.head_receipt.as_public_dict(),
                "targets": target_rows,
                "observation_errors": [
                    {"target_ref": ref, "code": code}
                    for ref, code in observation_errors.items()
                ],
                "frontier": [target.target_ref for target in frontier],
            }
            target_commit_projection = [
                {
                    "status": "realized",
                    "commit_ref": commit.commit_ref,
                    "target_ref": commit.target_ref,
                    "target_run_ref": commit.target_run_ref,
                    "evaluation_attempt_ref": commit.evaluation_attempt_ref,
                    "target_spec_hash": commit.target_spec_hash,
                    "closure_hash": commit.closure_hash,
                    "closure": commit.closure,
                    "receipt": commit.receipt.as_public_dict(),
                }
                for commit in commits
            ]
            evidence_catalog = self._evidence_for_commits(graph.quest_ref, commits)
            evidence_by_commit = {
                cast(str, evidence["target_commit_root_ref"]): evidence
                for evidence in evidence_catalog
            }
            baseline_pool = [
                {
                    "target_commit_ref": commit.commit_ref,
                    "target_ref": commit.target_ref,
                    "metric_result": target_commit_metric_result(commit),
                    "receipt": commit.receipt.as_public_dict(),
                    "evidence_ref": evidence["evidence_ref"],
                    "asset_version_ref": evidence["asset_version_ref"],
                    "content_hash": evidence["content_hash"],
                    "role_ref": evidence["role_ref"],
                    "role_receipt": evidence["role_receipt"],
                }
                for commit in commits
                if (evidence := evidence_by_commit.get(commit.commit_ref)) is not None
            ]
        report_projection = (
            None
            if bundle_report is None
            else {
                "status": "accepted",
                "report_ref": bundle_report.report_ref,
                "report_hash": bundle_report.report_hash,
                "disposition": bundle_report.report.disposition,
                "formal_plan_ref": bundle_report.formal_plan_ref,
                "plan_document_hash": bundle_report.plan_document_hash,
                "formal_plan_content_receipt": (
                    bundle_report.formal_plan_content_receipt.as_public_dict()
                ),
                "formal_plan_projection_digest": (
                    bundle_report.formal_plan_projection_digest
                ),
                "formal_plan_projection_receipt": (
                    None
                    if bundle_report.formal_plan_projection_receipt is None
                    else bundle_report.formal_plan_projection_receipt.as_public_dict()
                ),
                "target_graph_ref": bundle_report.target_graph_ref,
                "target_graph_generation": (
                    bundle_report.target_graph_generation
                ),
                "report": projection_plain_value(bundle_report.report),
                "receipt": bundle_report.receipt.as_public_dict(),
            }
        )
        disposition: dict[str, object] = {"status": "not_attempted"}
        if bundle_report is not None:
            if stage_commit is not None:
                report_status = "completed"
            elif report_disposition is None:
                report_status = "report_accepted"
            else:
                report_status = report_disposition.status
            disposition = {
                "status": report_status,
                "report_ref": bundle_report.report_ref,
                "report_hash": bundle_report.report_hash,
                "report_disposition": bundle_report.report.disposition,
                "disposition_ref": (
                    None
                    if report_disposition is None
                    else report_disposition.disposition_ref
                ),
                "disposition_receipt": (
                    None
                    if report_disposition is None
                    else report_disposition.receipt.as_public_dict()
                ),
            }
        elif graph is not None:
            blocked_targets = [
                target
                for target in cast(list[dict[str, object]], graph_projection["targets"])
                if target["status"] == "blocked"
            ]
            disposition = {
                "status": (
                    "completed"
                    if stage_commit is not None
                    else "partial_blocked"
                    if blocked_targets
                    else "running"
                ),
                "target_count": len(graph.targets),
                "target_commit_count": len(target_commit_projection),
                **(
                    {
                        "blocked_targets": [
                            {
                                "target_ref": target["target_ref"],
                                "reason": target["blocker"],
                            }
                            for target in blocked_targets
                        ]
                    }
                    if blocked_targets
                    else {}
                ),
            }
        elif stage_commit is not None and stage_commit.disposition == "skipped":
            disposition = {
                "status": "skipped",
                "reason": {"code": "no_bundle_run_required"},
            }
        bundle_summary: dict[str, object] | None = None
        if (
            graph is not None
            or bundle_report is not None
            or (stage_commit is not None and stage_commit.disposition == "skipped")
        ):
            canonical_list = (
                [
                    str(row.get("canonical_status") or "pending")
                    for row in cast(list[dict[str, object]], graph_projection["targets"])
                ]
                if graph is not None
                else []
            )
            bundle_summary = build_bundle_summary(
                statuses=canonical_list,
                report_accepted=bundle_report is not None,
                skipped=(
                    stage_commit is not None and stage_commit.disposition == "skipped"
                ),
                escalation=(
                    None
                    if bundle_report is None
                    else projection_plain_value(bundle_report.report.escalation)
                ),
                notes=None if bundle_report is None else bundle_report.report.notes,
            )
        return {
            "eligibility": {
                "status": "eligible",
                "cycle_ref": current.cycle_ref,
                "question_ref": current.question.question_ref,
                "formal_plan_ref": eligible.binding.formal_plan_ref,
                "reason": None,
                "next_stage": "Bundle",
            },
            "stage_run_request": None if request is None else _public_request(request),
            "run": None if run is None else _public_run(run),
            "target_graph": graph_projection,
            "target_commits": target_commit_projection,
            "baseline_pool": baseline_pool,
            "bundle_report": report_projection,
            **({"bundle_summary": bundle_summary} if bundle_summary is not None else {}),
            "disposition": disposition,
            "stage_commit": (
                None if stage_commit is None else _public_commit(stage_commit)
            ),
        }

    def _qualify(
        self, current: _CurrentCycle
    ) -> tuple[_EligibleBundle | None, str | None, str | None]:
        # Qualifying reads share a proof cut; advancement/provider effects
        # happen only after it exits and keep their own currentness checks.
        with self._database.read_snapshot() if self._database is not None else nullcontext():
            return self._qualify_from_current(current)

    def _qualify_from_current(
        self, current: _CurrentCycle
    ) -> tuple[_EligibleBundle | None, str | None, str | None]:
        successor = self._advancement_engine.query_reasoning_successor_context(
            current.cycle_ref
        )
        if successor is not None and successor.get("entry_stage") == "bundle":
            raw_idea_binding = successor.get("accepted_idea_set_binding")
            raw_binding = successor.get("accepted_formal_plan_binding")
            if not isinstance(raw_idea_binding, dict) or not isinstance(
                raw_binding, dict
            ):
                raise OwnerConflict("accepted_formal_plan_lineage_invalid")
            idea_binding = accepted_idea_set_binding_from_public(raw_idea_binding)
            binding = _accepted_formal_plan_binding_from_public(raw_binding)
            answer_contract = binding.plan_document.get("answer_contract")
            if (
                not isinstance(answer_contract, dict)
                or answer_contract.get("source_question_ref")
                != current.question.question_ref
                or answer_contract.get("source_idea_set_ref")
                != idea_binding.outcome_ref
            ):
                raise OwnerConflict("accepted_formal_plan_lineage_invalid")
            self._research_graph.verify_accepted_idea_set_binding(
                idea_binding, quest_ref=current.question.quest_ref
            )
            self._research_graph.verify_accepted_formal_plan_binding(binding)
            return _EligibleBundle(current, binding, idea_binding), None, "Bundle"

        basis_cycle_ref = current.cycle_ref
        request = self._advancement_engine.query_plan_stage_request(basis_cycle_ref)
        if request is None:
            return None, "accepted_formal_plan_unavailable", "Plan"
        commit = self._advancement_engine.query_plan_stage_commit(request.request_ref)
        if commit is None:
            return None, "accepted_formal_plan_unavailable", "Plan"
        run = self._agent_runtime.query_plan_stage_run(request.request_ref)
        if (
            request.stage != "plan"
            or commit.stage != "plan"
            or commit.cycle_ref != basis_cycle_ref
            or commit.request_ref != request.request_ref
            or commit.outcome_kind != "formal_plan"
            or commit.disposition != "completed"
            or run is None
            or run.execution is None
            or run.completion is None
            or run.completion.outcome_ref != commit.outcome_ref
            or run.completion.receipt != commit.run_completion_receipt
        ):
            raise OwnerConflict("accepted_formal_plan_lineage_invalid")
        content = self._research_memory.query_plan_document(
            run.execution.submission_ref
        )
        decision = self._research_graph.query_formal_plan_decision(
            run.execution.submission_ref
        )
        if (
            content is None
            or decision is None
            or decision.decision != "accepted"
            or decision.formal_plan_ref != commit.outcome_ref
            or decision.receipt != commit.outcome_receipt
            or decision.plan_document_hash != content.plan_document_hash
            or content.execution_receipt != run.execution.receipt
        ):
            raise OwnerConflict("accepted_formal_plan_lineage_invalid")
        eligible = _EligibleBundle(
            current,
            AcceptedFormalPlanBinding(
                formal_plan_ref=cast(str, decision.formal_plan_ref),
                content_ref=content.content_ref,
                plan_document_hash=content.plan_document_hash,
                answer_contract_hash=content.answer_contract_hash,
                content_receipt=content.receipt,
                formal_plan_receipt=decision.receipt,
                stage_commit_ref=commit.commit_ref,
                stage_commit_receipt=commit.receipt,
                plan_document=content.plan_document,
            ),
        )
        return eligible, None, "Bundle"

    def _assert_request(
        self, request: StageRunRequest, eligible: _EligibleBundle
    ) -> None:
        if (
            request.stage != "bundle"
            or request.cycle_ref != eligible.current.cycle_ref
            or request.accepted_question != eligible.current.question.as_binding()
            or request.accepted_idea_set != eligible.accepted_idea_set
            or request.accepted_formal_plan != eligible.accepted_formal_plan()
        ):
            raise OwnerConflict("bundle_stage_request_lineage_invalid")

    def _execute_target_plan(
        self, request: StageRunRequest, run: BundleStageRun
    ) -> bool:
        inbox_checkpoint = self._drain_bundle_inbox(run)
        accepted_formal_plan = request.accepted_formal_plan
        if accepted_formal_plan is None or not isinstance(
            run.runtime_binding, BundleRuntimeBinding
        ):
            raise OwnerConflict("bundle_runtime_binding_invalid")
        provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
        runtime_binding = self._current_runtime_binding(provider)
        if runtime_binding is None:
            return False
        if not bundle_bindings_compatible(runtime_binding, run.runtime_binding):
            self._observation = BundleObservation("failure", "bundle_runtime_binding_drift")
            return False
        invocation = run.primary_invocation
        phase = "primary"
        base_job_ref = invocation.operation_ref
        job_ref = self._agent_runtime.root_provider_continuation_job_ref(
            root_kind="bundle",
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
        (
            predecessor_candidate_ref,
            owner_rejection_receipt_ref,
            owner_rejection_kind,
            owner_feedback,
        ) = self._owner_rejection_context(request, run)
        accepted_question_content = self._research_memory.read_question_content(
            request.accepted_question.content_ref, request.accepted_question.content_hash
        )
        replayable_primary_attempts = (
            run.replayable_primary_attempts if job_ref == base_job_ref else ()
        )
        replayable_inbox_checkpoints = (
            self._agent_runtime.query_bundle_inbox_checkpoints_for_attempts(
                run_ref=run.run_ref, attempts=replayable_primary_attempts,
            )
            if replayable_primary_attempts
            else ()
        )
        from meta_research.idea_skill import enrich_replacement_context_with_rg_rejection
        rg_overview = self._build_rg_overview(request)
        skill_request = BundleSkillRequest(
            native_replacement_context=enrich_replacement_context_with_rg_rejection(
                self._agent_runtime.query_stage_native_replacement_context(
                    run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref
                ),
                decision=(
                    None
                    if run.predecessor_execution is None
                    else self._research_graph.query_target_graph_rejection(
                        run.predecessor_execution.submission_ref
                    )
                ),
                submission_ref=(
                    None
                    if run.predecessor_execution is None
                    else run.predecessor_execution.submission_ref
                ),
                query_decision=self._research_graph.query_target_graph_rejection,
            ),
            stage_request_ref=request.request_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            cycle_ref=request.cycle_ref,
            question_ref=request.accepted_question.question_ref,
            formal_plan_ref=accepted_formal_plan.formal_plan_ref,
            context_pack_ref=request.context_pack_ref,
            context_pack_hash=request.context_pack_hash,
            context_pack=request.context_pack,
            accepted_question_content=accepted_question_content,
            plan_document=accepted_formal_plan.plan_document,
            root_session_ref=run.root_session_ref,
            runtime_binding=run.runtime_binding,
            inbox_checkpoint=inbox_checkpoint.as_public_dict(),
            native_session_ref=run.native_session_ref,
            job_ref=job_ref,
            predecessor_candidate_ref=predecessor_candidate_ref,
            owner_rejection_receipt_ref=owner_rejection_receipt_ref,
            owner_rejection_kind=owner_rejection_kind,
            owner_feedback=owner_feedback,
            provider_feedback=self._agent_runtime.query_stage_provider_correction_feedback(
                run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
            ),
            replayable_primary_attempts=replayable_primary_attempts,
            replayable_inbox_checkpoints=replayable_inbox_checkpoints,
            rg_overview=rg_overview,
        )
        if run.primary_draft is None:
            try:
                self._agent_runtime.begin_provider_unit(
                    unit_ref=unit_ref,
                    operation_ref=job_ref,
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    unit_kind="bundle_primary",
                )
            except OwnerConflict as error:
                self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                return False
            provider_safe = True
            draft = None
            try:
                try:
                    draft = provider.generate_draft(skill_request)
                    draft_hash = validate_bundle_skill_draft(skill_request, draft)
                except BundleSkillUnavailable as error:
                    error = self._recover_stopped_error(error, run.run_ref)
                    if (
                        error.native_session_ref is not None
                        and self._agent_runtime.park_root_provider_session_for_human_request(
                            root_kind="bundle",
                            phase="primary",
                            run_ref=run.run_ref,
                            attempt_ref=run.attempt_ref,
                            fence_ref=run.fence_ref,
                            native_session_ref=error.native_session_ref,
                            runtime_binding_hash=run.runtime_binding_hash,
                        )
                    ):
                        self._finish_provider_job(job_ref)
                        self._observation = BundleObservation("ready")
                        return True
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
                            feedback=error.rejected_feedback or None,
                        )
                        provider_safe = False
                        self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                        return True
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
                    self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
                    return False
                except RecoverableBundleSkillCandidateError as error:
                    if draft is None:
                        self._observation = BundleObservation("failure", str(error))
                        return False
                    if self._agent_runtime.park_root_provider_session_for_human_request(
                        root_kind="bundle",
                        phase="primary",
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=draft.primary_session_ref,
                        runtime_binding_hash=run.runtime_binding_hash,
                    ):
                        self._finish_provider_job(job_ref)
                        self._observation = BundleObservation("ready")
                        return True
                    failure_code = "bundle_primary_result_contract_invalid"
                    detail_code, _detail_path, _diagnostic, extracted_feedback = (
                        self._extract_bundle_error_diagnostics(error)
                    )
                    self._reject_completion_candidate(
                        unit_ref=unit_ref,
                        run=run,
                        operation_name="primary",
                        native_session_ref=draft.primary_session_ref,
                        candidate=asdict(draft),
                        failure_code=failure_code,
                        detail_code=detail_code,
                        feedback=extracted_feedback,
                    )
                    provider_safe = False
                    self._observation = BundleObservation("failure", failure_code)
                    return True
                except BundleSkillContractError as error:
                    self._observation = BundleObservation("failure", str(error))
                    return False
                try:
                    checkpoint = self._agent_runtime.record_bundle_primary_draft(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        native_session_ref=draft.primary_session_ref,
                        runtime_binding=run.runtime_binding,
                        draft=draft.draft,
                        adapter_kind=draft.adapter_kind,
                        idempotency_key=_operation_key(
                            "bundle-primary", run.run_ref, run.attempt_ref, draft_hash
                        ),
                    )
                except OwnerConflict as error:
                    if error.code != "runtime_run_suspended":
                        raise
                    self._finish_provider_job(job_ref)
                    self._observation = BundleObservation("ready")
                    return True
                if checkpoint.draft_hash != draft_hash:
                    raise OwnerConflict("bundle_primary_draft_hash_mismatch")
                self._observation = BundleObservation("ready")
                return True
            finally:
                if provider_safe:
                    self._agent_runtime.acknowledge_provider_safe_point(
                        unit_ref=unit_ref,
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                    )
        draft = BundleSkillDraft(
            draft=run.primary_draft.draft,
            primary_session_ref=run.primary_draft.native_session_ref,
            adapter_kind=run.primary_draft.adapter_kind,
            output_kind=cast(str, _bundle_primary_output_kind(run)),
        )
        if draft.output_kind not in {"target_plan", "replan_required", "close_bundle"}:
            self._observation = BundleObservation("failure", "bundle_skill_output_kind_invalid")
            return False
        result = None
        try:
            result = provider.finalize_draft(skill_request, draft)
            if not isinstance(result, BundleSkillResult):
                raise BundleSkillContractError(
                    "bundle_skill_result_invalid"
                )
            draft_hash, target_plan_hash, _review_hash = (
                validate_bundle_skill_result(skill_request, result)
            )
        except BundleSkillUnavailable as error:
            self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
            return False
        except RecoverableBundleSkillCandidateError as error:
            detail_code, _detail_path, _diagnostic, extracted_feedback = (
                self._extract_bundle_error_diagnostics(error)
            )
            if result is not None:
                self._reject_completion_candidate(
                    unit_ref=run.primary_invocation.invocation_ref, run=run,
                    operation_name="local", native_session_ref=result.primary_session_ref,
                    candidate=asdict(result), failure_code="bundle_local_result_contract_invalid",
                    detail_code=detail_code,
                    feedback=extracted_feedback,
                )
            self._observation = BundleObservation("failure", detail_code)
            return result is not None
        except BundleSkillContractError as error:
            self._observation = BundleObservation("failure", str(error))
            return False
        if draft.output_kind == "replan_required":
            from meta_research.bundle_contract import BundleContractError, validate_target_plan
            from meta_research.bundle_output_assembly import assemble_bundle_primary
            from meta_research.bundle_target_contract import BundleTargetContractError
            try:
                assembled_anchor = assemble_bundle_primary(
                    {
                        "target_plan": {
                            "initial_strategy_update": {
                                "candidates": [],
                                "requires_accepted_labels": [],
                                "strategy_complete": True,
                                "notes": cast(str, result.final_target_plan["rationale"]),
                            }
                        }
                    },
                    accepted_formal_plan.plan_document,
                    formal_plan_ref=accepted_formal_plan.formal_plan_ref,
                    context_pack_ref=request.context_pack_ref,
                    context_pack_hash=request.context_pack_hash,
                )
                persisted_target_plan = cast(
                    dict[str, object], assembled_anchor["target_plan"]
                )
                persisted_hash = validate_target_plan(
                    persisted_target_plan,
                    formal_plan_ref=accepted_formal_plan.formal_plan_ref,
                    context_pack_ref=request.context_pack_ref,
                    context_pack_hash=request.context_pack_hash,
                    plan_document=accepted_formal_plan.plan_document,
                )
            except (BundleContractError, BundleTargetContractError) as error:
                self._observation = BundleObservation("failure", str(error))
                return False
            persisted_result = replace(result, final_target_plan=persisted_target_plan)
            review = review_record(
                persisted_result,
                draft_hash=draft_hash,
                final_target_plan_hash=persisted_hash,
            )
        else:
            persisted_target_plan = result.final_target_plan
            persisted_hash = target_plan_hash
            review = review_record(
                result,
                draft_hash=draft_hash,
                final_target_plan_hash=target_plan_hash,
            )
        from meta_research.owners.common import deterministic_short_ref
        submission_ref = deterministic_short_ref(
            "bundle_submission",
            {
                "request_ref": request.request_ref,
                "attempt_ref": run.attempt_ref,
                "fence_ref": run.fence_ref,
                "target_plan_hash": persisted_hash,
            },
        )
        self._agent_runtime.record_bundle_attempt_execution(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            submission_ref=submission_ref,
            native_session_ref=result.primary_session_ref,
            runtime_binding=run.runtime_binding,
            target_plan=persisted_target_plan,
            reviewed_draft=result.reviewed_draft,
            review=review,
            idempotency_key=_operation_key(
                "bundle-execute", run.run_ref, run.attempt_ref
            ),
        )
        self._observation = BundleObservation("ready")
        return True

    def _owner_rejection_context(
        self,
        request: StageRunRequest,
        run: BundleStageRun,
    ) -> tuple[str | None, str | None, str | None, tuple[str, ...]]:
        predecessor = run.predecessor_execution
        rejection_receipt = run.rejection_receipt
        completion_rejection = run.completion_rejection
        if (predecessor is None) != (rejection_receipt is None):
            raise OwnerConflict("rejection_lineage_incomplete")
        domain_feedback: tuple[str, ...] = ()
        if predecessor is not None and rejection_receipt is not None:
            rejection = self._research_graph.query_target_graph_rejection(
                predecessor.submission_ref
            )
            if (
                rejection is None
                or rejection.receipt != rejection_receipt
                or rejection.request_ref != request.request_ref
                or rejection.run_ref != run.run_ref
                or rejection.attempt_ref != predecessor.attempt_ref
                or rejection.fence_ref != predecessor.fence_ref
                or rejection.target_plan_hash
                != predecessor.material_outcome_hash
                or rejection.execution_payload_hash != predecessor.payload_hash
                or rejection.execution_receipt != predecessor.receipt
                or not rejection.feedback
                or (
                    run.native_session_ref is None
                    and self._agent_runtime.query_stage_native_replacement_context(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                    )
                    is None
                )
            ):
                raise OwnerConflict("rejection_lineage_invalid")
            domain_feedback = rejection.feedback

        if completion_rejection is not None:
            if (
                not completion_rejection.feedback
                or run.native_session_ref is None
                or completion_rejection.request_ref != request.request_ref
                or completion_rejection.run_ref != run.run_ref
                or completion_rejection.stage != "bundle"
                or completion_rejection.successor_attempt_ref != run.attempt_ref
                or completion_rejection.root_session_ref != run.root_session_ref
                or completion_rejection.native_session_ref
                != run.native_session_ref
                or run.technical_predecessor_attempt_ref
                != completion_rejection.attempt_ref
            ):
                raise OwnerConflict("completion_rejection_lineage_invalid")
        if predecessor is not None or completion_rejection is not None:
            return (
                (
                    completion_rejection.candidate_ref
                    if completion_rejection is not None
                    else predecessor.submission_ref
                ),
                (
                    completion_rejection.receipt.receipt_ref
                    if completion_rejection is not None
                    else rejection_receipt.receipt_ref
                ),
                "domain" if predecessor is not None else "completion",
                domain_feedback
                + (
                    ()
                    if completion_rejection is None
                    else completion_rejection.feedback
                ),
            )

        if (
            run.attempt_generation != 1
            and run.technical_predecessor_attempt_ref is None
        ) or (run.primary_draft is not None and run.native_session_ref is None):
            raise OwnerConflict("attempt_lineage_invalid")
        return None, None, None, ()

    @staticmethod
    def _extract_bundle_error_diagnostics(
        error: BaseException,
    ) -> tuple[str, str | None, str | None, tuple[str, ...]]:
        from meta_research.idea_skill import _bound_feedback_item

        detail_code = str(error)
        detail_path: str | None = None
        diagnostic: str | None = None
        feedback_items: list[str] = []
        seen: set[int] = set()
        current: BaseException | None = error
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            cur_code = getattr(current, "code", None)
            if (
                isinstance(cur_code, str)
                and cur_code
                and (
                    detail_code in {"", "bundle_result_contract_invalid"}
                    or current is error
                )
            ):
                detail_code = cur_code
            if detail_path is None:
                cur_path = getattr(current, "detail_path", None)
                if isinstance(cur_path, str) and cur_path.strip():
                    detail_path = cur_path.strip()
            if diagnostic is None:
                cur_diag = getattr(current, "diagnostic", None)
                if isinstance(cur_diag, str) and cur_diag.strip():
                    diagnostic = cur_diag.strip()
            cur_feedback = getattr(current, "feedback", None)
            if isinstance(cur_feedback, str) and cur_feedback.strip():
                bounded = _bound_feedback_item(cur_feedback)
                if bounded not in feedback_items:
                    feedback_items.append(bounded)
            elif isinstance(cur_feedback, (tuple, list)):
                for item in cur_feedback:
                    if isinstance(item, str) and item.strip():
                        bounded = _bound_feedback_item(item)
                        if bounded not in feedback_items:
                            feedback_items.append(bounded)
            current = current.__cause__

        if detail_code == "protocol_metric_sets_overlap" or str(error) == "protocol_metric_sets_overlap":
            overlap_fb = primary_metric_overlap_feedback(error)
            if overlap_fb:
                bounded = _bound_feedback_item(overlap_fb)
                if bounded not in feedback_items:
                    feedback_items.insert(0, bounded)
        elif diagnostic is not None:
            formatted = (
                diagnostic
                if (detail_path is None or diagnostic.startswith(detail_path))
                else f"{detail_path}: {diagnostic}"
            )
            bounded = _bound_feedback_item(formatted)
            if bounded not in feedback_items:
                feedback_items.append(bounded)
        return detail_code, detail_path, diagnostic, tuple(feedback_items[:32])

    @staticmethod
    def _owner_conflict_diagnostic(
        error: OwnerConflict,
    ) -> tuple[str | None, str | None]:
        details = error.details if isinstance(error.details, dict) else {}
        raw_path = details.get("path")
        detail_path = (
            raw_path.strip()
            if isinstance(raw_path, str) and raw_path.strip()
            else None
        )
        prefix = f"{detail_path}: " if detail_path else ""
        if error.code == "target_candidate_implementation_revision_unverified":
            impl_ref = details.get("implementation_revision_ref")
            if isinstance(impl_ref, str) and impl_ref.strip():
                diag = (
                    f"{prefix}implementation_revision_ref={impl_ref!r} is not a verified "
                    "accepted Quest or ResearchMemory asset_version_* revision. Omit "
                    "implementation_revision_ref (or set it to null) or reference an "
                    "accepted revision from this Quest."
                )
            else:
                diag = (
                    f"{prefix}implementation_revision_ref is not a verified accepted revision "
                    "in this Quest. Omit implementation_revision_ref (or set it to null) or "
                    "reference an accepted asset_version_* from this Quest."
                )
            return detail_path, diag
        if error.code in {"baseline_reference_invalid", "baseline_reference_not_found"}:
            ref = details.get("baseline_ref") or details.get("reference_baseline_ref")
            msg = details.get("message")
            if isinstance(msg, str) and msg.strip():
                return detail_path, f"{prefix}{msg.strip()}"
            if isinstance(ref, str) and ref.strip():
                return (
                    detail_path,
                    f"{prefix}{error.code}: baseline_ref={ref!r} is not an accepted baseline "
                    "in this Quest; query research_graph.baselines.page for valid baseline refs "
                    "or omit the reference.",
                )
            return detail_path, f"{prefix}{error.code}: invalid or unknown baseline reference."
        msg = details.get("message") or details.get("diagnostic")
        if isinstance(msg, str) and msg.strip():
            return detail_path, f"{prefix}{msg.strip()}"
        summary_parts: list[str] = []
        for key in ("local_label", "method_key", "method_version", "baseline_ref"):
            val = details.get(key)
            if isinstance(val, str) and val.strip():
                summary_parts.append(f"{key}={val!r}")
        if summary_parts:
            return detail_path, f"{prefix}{error.code} ({', '.join(summary_parts)})"
        return detail_path, None

    def _reject_completion_candidate(
        self,
        *,
        unit_ref: str,
        run: BundleStageRun,
        operation_name: str,
        native_session_ref: str,
        candidate: dict[str, object],
        failure_code: str,
        detail_code: str,
        feedback: tuple[str, ...] | None = (),
    ) -> None:
        from meta_research.idea_skill import _bound_feedback_item

        reject = (self._agent_runtime.reject_stage_local_candidate
                  if operation_name == "local" else self._agent_runtime.reject_stage_completion_candidate)
        source = ({"primary_draft_hash": run.primary_draft.draft_hash}
                  if operation_name == "local" else {})
        bounded_feedback = tuple(
            _bound_feedback_item(item)
            for item in (feedback or ())
            if isinstance(item, str) and item.strip()
        )[:32]
        reject(
            **source,
            unit_ref=unit_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            native_session_ref=native_session_ref,
            candidate={"phase": operation_name, "result": candidate},
            reason_code=failure_code,
            detail_code=detail_code,
            feedback=bounded_feedback or (
                _bound_feedback_item(
                    "Return a corrected structured completion that satisfies "
                    f"{detail_code}, then resubmit it in this Root Session."
                ),
            ),
        )

    def _correct_rolling_result(
        self, *, run, unit_ref, job_ref, operation_name, native_session_ref, detail_code,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ) -> bool:
        """Correct a retained rolling output through its original Root Session."""
        self._agent_runtime.begin_provider_unit(
            unit_ref=unit_ref, operation_ref=job_ref, run_ref=run.run_ref,
            attempt_ref=run.attempt_ref, fence_ref=run.fence_ref, unit_kind="bundle_review",
        )
        corrected = False
        try:
            corrected = self._record_terminal_contract_failure(
                unit_ref=unit_ref, run=run, job_ref=job_ref, operation_name=operation_name,
                native_session_ref=native_session_ref,
                failure_code="bundle_review_result_contract_invalid", detail_code=detail_code,
                detail_path=detail_path,
                diagnostic=diagnostic,
            )
            self._observation = BundleObservation("ready") if corrected else BundleObservation("failure", detail_code)
            return corrected
        except BundleSkillUnavailable as error:
            self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
            return False
        finally:
            if not corrected:
                self._agent_runtime.acknowledge_provider_safe_point(
                    unit_ref=unit_ref, run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
                )

    def _record_terminal_contract_failure(
        self,
        *,
        unit_ref: str,
        run: BundleStageRun,
        job_ref: str,
        operation_name: str,
        native_session_ref: str,
        failure_code: str,
        detail_code: str,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ) -> bool:
        """Preserve the non-completion rolling-operation failure path."""

        checkpoint_factory = getattr(
            self._provider,
            "terminal_contract_failure_checkpoint",
            None,
        )
        if not callable(checkpoint_factory):
            if run.native_session_ref is None:
                raise BundleSkillUnavailable("codex_operation_reconciliation_pending")
            return False
        checkpoint_kwargs: dict[str, object] = {
            "job_ref": job_ref,
            "operation_name": operation_name,
            "native_session_ref": native_session_ref,
            "failure_code": failure_code,
            "detail_code": detail_code,
        }
        if detail_path is not None or diagnostic is not None:
            import inspect

            try:
                params = inspect.signature(checkpoint_factory).parameters
            except (TypeError, ValueError):
                params = {}
            accepts_kwargs = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            if detail_path is not None and ("detail_path" in params or accepts_kwargs):
                checkpoint_kwargs["detail_path"] = detail_path
            if diagnostic is not None and ("diagnostic" in params or accepts_kwargs):
                checkpoint_kwargs["diagnostic"] = diagnostic
        checkpoint = checkpoint_factory(**checkpoint_kwargs)
        if not isinstance(checkpoint, dict):
            raise BundleSkillUnavailable(
                "codex_contract_failure_checkpoint_invalid"
            )
        if self._rolling_identity_unresolved(run, checkpoint, failure_code):
            raise BundleSkillUnavailable("codex_operation_reconciliation_pending")
        self._agent_runtime.record_stage_provider_hard_ceiling(
            unit_ref=unit_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            failure_code=failure_code,
            provider_exit=checkpoint,
        )
        return True

    @staticmethod
    def _rolling_identity_unresolved(run, checkpoint, failure_code):
        return (run.native_session_ref is None
            and (checkpoint.get("schema_ref") == "meta-research/provider-terminal-contract-failure/v1"
                or (checkpoint.get("schema_ref") == "meta-research/provider-hard-ceiling/v1"
                    and failure_code == "codex_operation_failed"
                    and checkpoint.get("termination_reason") in {"completed", "launch_failed"})))

    def _drain_bundle_inbox(
        self, run: BundleStageRun
    ) -> BundleInboxCheckpoint:
        """Read, validate, then CAS-ack one complete run-scoped notice prefix."""

        batch = self._agent_runtime.read_bundle_inbox(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
        )
        checkpoint = self._agent_runtime.acknowledge_bundle_inbox(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            batch=batch,
            idempotency_key=_operation_key(
                "bundle-inbox-ack",
                run.run_ref,
                run.attempt_ref,
                run.fence_ref,
                str(batch.after_cursor),
                str(batch.next_cursor),
                str(batch.generation),
                canonical_hash(projection_plain_value(batch)),
            ),
        )
        self._agent_runtime.verify_bundle_inbox_checkpoint(
            checkpoint=checkpoint,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            require_current=True,
        )
        return checkpoint

    def _operation_uses_inbox_checkpoint(
        self,
        *,
        operation_kind: str,
        operation_ref: str,
        checkpoint: BundleInboxCheckpoint,
    ) -> bool:
        bound = self._agent_runtime.query_bundle_inbox_operation_checkpoint(
            operation_kind=operation_kind,
            operation_ref=operation_ref,
        )
        return bound == checkpoint

    def _acknowledge_rolling_provider_boundary(
        self,
        run: BundleStageRun,
        *,
        unit_ref: str,
    ) -> None:
        try:
            self._agent_runtime.acknowledge_provider_safe_point(
                unit_ref=unit_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
            )
        except OwnerConflict as error:
            # Decisions created before rolling operations became managed units
            # have no unit to settle. New decisions must replay their verified
            # Owner boundary before any downstream launch or append.
            if error.code != "runtime_provider_unit_not_found":
                raise

    def provider_transition(self, *, request_ref: str, model_ref: str,
                            authorization_receipt_ref: str | None = None) -> dict[str, object]:
        from meta_research.bundle_runtime_refresh import refresh_bundle_runtime
        from meta_research.codex_runtime import SUPPORTED_CODEX_MODEL_REFS
        run = self._agent_runtime.query_bundle_stage_run(request_ref)
        if run is None or model_ref not in SUPPORTED_CODEX_MODEL_REFS:
            raise OwnerConflict("bundle_provider_transition_not_ready")
        provider = stage_provider(self._provider, model_ref=model_ref)
        binding = self._current_runtime_binding(provider)
        if binding is None or binding.model_ref != model_ref:
            raise OwnerConflict("bundle_runtime_refresh_current_contract_invalid")
        return refresh_bundle_runtime(self._agent_runtime, run_ref=run.run_ref, attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref, runtime_binding=binding, harness_authority=self._harnesses,
            provider_transition_preview=authorization_receipt_ref is None,
            authorization_receipt_ref=authorization_receipt_ref)

    def _current_runtime_binding(self, provider) -> BundleRuntimeBinding | None:
        if self._harnesses is None:
            self._observation = BundleObservation("failure", "bundle_harness_operation_binding_unavailable")
            return None
        try:
            runtime_binding = provider.runtime_binding()
        except (BundleSkillUnavailable, HarnessAdmissionError) as error:
            self._observation = BundleObservation("failure", error.code, classification=getattr(error, "upstream_classification", None))
            return None
        return runtime_binding

    def _runtime_binding_is_current(self, run: BundleStageRun) -> bool:
        if not isinstance(run.runtime_binding, BundleRuntimeBinding):
            raise OwnerConflict("bundle_runtime_binding_invalid")
        provider = stage_provider(self._provider, model_ref=run.runtime_binding.model_ref)
        current = self._current_runtime_binding(provider)
        if current is None:
            return False
        if not bundle_bindings_compatible(current, run.runtime_binding):
            self._observation = BundleObservation("failure", "bundle_runtime_binding_drift")
            return False
        return True

    def _finish_provider_job(self, job_ref: str) -> None:
        finish_job = getattr(self._provider, "finish_job", None)
        if callable(finish_job):
            finish_job(job_ref)

    def _finish_bundle_jobs(self, run: BundleStageRun) -> None:
        for job_ref in {
            run.primary_invocation.operation_ref,
        }:
            self._finish_provider_job(job_ref)

    def _discover_current_cycle(self) -> _CurrentCycle | None:
        active = self._discover_active_cycle()
        if active is not None:
            return active

        candidates: dict[str, _CurrentCycle] = {}
        for event in self._feed.read_event_type(_CYCLE_EVENT):
            payload = event.payload
            initialization_id = payload.get("initialization_id")
            cycle_ref = payload.get("cycle_ref")
            question_ref = payload.get("question_ref")
            if not all(
                isinstance(value, str) and value
                for value in (initialization_id, cycle_ref, question_ref)
            ):
                raise OwnerConflict("bundle_cycle_index_invalid")
            initialization_id = cast(str, initialization_id)
            cycle_ref = cast(str, cycle_ref)
            question_ref = cast(str, question_ref)
            question = self._research_graph.query_question(initialization_id)
            cycle = self._advancement_engine.query_initial_cycle(initialization_id)
            if (
                question is None
                or cycle is None
                or question.question_ref != question_ref
                or cycle.cycle_ref != cycle_ref
            ):
                raise OwnerConflict("bundle_cycle_index_invalid")
            candidates[cycle_ref] = _CurrentCycle(event.revision, cycle_ref, question)
        if not candidates:
            return None
        return max(candidates.values(), key=lambda item: item.revision)

    def _discover_active_cycle(self) -> _CurrentCycle | None:
        return max(
            self._discover_active_cycles(),
            key=lambda item: (item.revision, item.cycle_ref),
            default=None,
        )

    def _discover_active_cycles(self) -> tuple[_CurrentCycle, ...]:
        active: list[_CurrentCycle] = []
        for foreground in self._advancement_engine.query_active_foregrounds(
            stage="bundle"
        ):
            question = self._research_graph.query_question_by_ref(
                cast(str, foreground["question_ref"])
            )
            if question is None or question.quest_ref != foreground.get("quest_ref"):
                raise OwnerConflict("bundle_cycle_index_invalid")
            active.append(
                _CurrentCycle(
                    cast(int, foreground["epoch"]),
                    cast(str, foreground["cycle_ref"]),
                    question,
                )
            )
        return tuple(active)


def _not_eligible_projection(
    *,
    cycle_ref: str | None,
    question_ref: str | None,
    reason_code: str,
    next_stage: str | None,
) -> dict[str, object]:
    return {
        "eligibility": {
            "status": "not_eligible",
            "cycle_ref": cycle_ref,
            "question_ref": question_ref,
            "formal_plan_ref": None,
            "reason": {"code": reason_code},
            "next_stage": next_stage,
        },
        "stage_run_request": None,
        "run": None,
        "target_graph": {
            "status": "not_attempted",
            "targets": [],
            "frontier": [],
        },
        "target_commits": [],
        "baseline_pool": [],
        "disposition": {"status": "not_attempted"},
        "stage_commit": None,
    }


def _bundle_primary_output_kind(run: BundleStageRun) -> str | None:
    checkpoint = run.primary_draft
    if checkpoint is None:
        return None
    if checkpoint.draft.get("action") == "close_bundle":
        return "close_bundle"
    if set(checkpoint.draft) == {"rationale", "replan_basis"} and isinstance(
        checkpoint.draft.get("replan_basis"), dict
    ):
        return "replan_required"
    return "target_plan"


def _public_request(request: StageRunRequest) -> dict[str, object]:
    if request.stage != "bundle" or request.accepted_formal_plan is None:
        raise OwnerConflict("bundle_stage_request_invalid")
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "cycle_ref": request.cycle_ref,
        "stage": "Bundle",
        "epoch": request.epoch,
        "accepted_question_binding": request.accepted_question.as_dict(),
        "accepted_formal_plan_binding": request.accepted_formal_plan.as_dict(),
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "receipt": request.receipt.as_public_dict(),
    }


def _public_target_graph_rejection(
    rejection: TargetGraphRejection,
) -> dict[str, object]:
    return {
        "status": "rejected",
        "targets": [],
        "frontier": [],
        "submission_ref": rejection.submission_ref,
        "target_plan_hash": rejection.target_plan_hash,
        "rejection": {
            "code": rejection.reason_code,
            "feedback": list(rejection.feedback),
            "receipt": rejection.receipt.as_public_dict(),
        },
    }


def _public_commit(commit: StageCommit) -> dict[str, object]:
    if commit.stage != "bundle" or commit.closure is None:
        raise OwnerConflict("bundle_stage_commit_invalid")
    if commit.outcome_kind == "bundle_report":
        if commit.closure.get("zero_dispatch") is True:
            target_commit_refs = []
        else:
            report = commit.closure.get("bundle_report")
            if not isinstance(report, dict):
                raise OwnerConflict("bundle_stage_commit_invalid")
            target_commit_refs = report.get("accepted_target_commit_refs")
    else:
        target_commit_refs = commit.closure.get("target_commit_refs")
    if not isinstance(target_commit_refs, list):
        raise OwnerConflict("bundle_stage_commit_invalid")
    if commit.outcome_kind == "bundle_skip":
        public_outcome_kind = "BundleSkip"
    elif commit.outcome_kind == "bundle_report":
        public_outcome_kind = "BundleReport"
    else:
        public_outcome_kind = "TargetGraph"
    return {
        "status": "Skipped" if commit.disposition == "skipped" else "Completed",
        "commit_ref": commit.commit_ref,
        "stage_commit_ref": commit.commit_ref,
        "request_ref": commit.request_ref,
        "cycle_ref": commit.cycle_ref,
        "stage": "Bundle",
        "epoch": commit.epoch,
        "run_ref": commit.run_ref,
        "outcome_ref": commit.outcome_ref,
        "outcome_kind": public_outcome_kind,
        "disposition": commit.disposition,
        "target_commit_refs": target_commit_refs,
        "run_completion_receipt": (
            None
            if commit.run_completion_receipt is None
            else commit.run_completion_receipt.as_public_dict()
        ),
        "outcome_receipt": (
            None
            if commit.outcome_receipt is None
            else commit.outcome_receipt.as_public_dict()
        ),
        "basis_kind": commit.basis_kind,
        "basis_ref": commit.basis_ref,
        "basis_receipt": (
            None
            if commit.basis_receipt is None
            else commit.basis_receipt.as_public_dict()
        ),
        "closure_hash": (
            None if commit.closure is None else canonical_hash(commit.closure)
        ),
        "receipt": commit.receipt.as_public_dict(),
        "next_stage": "Reasoning",
    }


def _target_authorization_assertion(
    graph: AcceptedTargetGraph,
    target: AcceptedTarget,
    *,
    target_spec_hash: str,
) -> dict[str, object]:
    return target_execution_assertion(
        quest_ref=graph.quest_ref,
        stage_request_ref=graph.request_ref,
        graph_ref=graph.graph_ref,
        target_ref=target.target_ref,
        target_spec_hash=target_spec_hash,
        risk_class=cast(str, target.spec["risk_class"]),
    )


def _target_authorization_requirement(
    graph: AcceptedTargetGraph,
    target: AcceptedTarget,
    *,
    target_spec_hash: str,
) -> dict[str, object]:
    return target_execution_authorization_requirement(
        quest_ref=graph.quest_ref,
        stage_request_ref=graph.request_ref,
        graph_ref=graph.graph_ref,
        target_ref=target.target_ref,
        target_spec_hash=target_spec_hash,
    )


def _root_target_authorization_assertion(
    run: BundleStageRun,
    condition: dict[str, object],
) -> dict[str, object]:
    if run.stage != "bundle" or run.attempt_generation < 1:
        raise OwnerConflict("bundle_root_human_request_scope_invalid")
    return {
        "schema_ref": "meta-research/root-agent-human-request-target/v1",
        "root": {
            "run_kind": "bundle_stage",
            "run_ref": run.run_ref,
            "attempt_ref": run.attempt_ref,
            "root_session_ref": run.root_session_ref,
            "fence_ref": run.fence_ref,
            "waiter_generation": run.attempt_generation,
        },
        "condition": condition,
    }


def _target_authorization_command(
    *,
    target: AcceptedTarget,
    run: BundleStageRun,
    assertion: dict[str, object],
    requirement: dict[str, object],
    human_request: dict[str, object] | None,
) -> dict[str, object]:
    del run, assertion, requirement, human_request
    return {
        "semantic_operation_id": ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
        "reconciliation_operation_id": "effects.reconcile",
        "arguments": {
            "request_kind": "capability_authorization",
            "target_ref": target.target_ref,
        },
    }


def _rolling_provider_unit_ref(
    *,
    operation_ref: str,
    operation_name: str,
    attempt_ref: str,
) -> str:
    """Name one physical rolling turn without aliasing its logical job."""

    return "provider_unit_" + canonical_hash(
        {
            "operation_ref": operation_ref,
            "operation_name": operation_name,
            "attempt_ref": attempt_ref,
        }
    )[:64]


def _operation_key(*parts: str) -> str:
    prefix, *values = parts
    return f"{prefix}:{canonical_hash(values)}"


def _accepted_formal_plan_binding_from_public(
    value: dict[str, object],
) -> AcceptedFormalPlanBinding:
    expected_fields = {
        "formal_plan_ref",
        "content_ref",
        "plan_document_hash",
        "answer_contract_hash",
        "content_receipt",
        "formal_plan_receipt",
        "stage_commit_ref",
        "stage_commit_receipt",
        "plan_document",
    }
    try:
        plan_document = value["plan_document"]
        if set(value) != expected_fields or not isinstance(plan_document, dict):
            raise TypeError("accepted_formal_plan")
        refs = {
            field: value[field]
            for field in (
                "formal_plan_ref",
                "content_ref",
                "plan_document_hash",
                "stage_commit_ref",
            )
        }
        ach = value.get("answer_contract_hash")
        if any(not isinstance(item, str) or not item for item in refs.values()) or (
            ach is not None and (not isinstance(ach, str) or not ach)
        ):
            raise TypeError("accepted_formal_plan")
        binding = AcceptedFormalPlanBinding(
            formal_plan_ref=cast(str, refs["formal_plan_ref"]),
            content_ref=cast(str, refs["content_ref"]),
            plan_document_hash=cast(str, refs["plan_document_hash"]),
            answer_contract_hash=cast(str | None, ach),
            content_receipt=acceptance_receipt_from_public(
                value["content_receipt"]
            ),
            formal_plan_receipt=acceptance_receipt_from_public(
                value["formal_plan_receipt"]
            ),
            stage_commit_ref=cast(str, refs["stage_commit_ref"]),
            stage_commit_receipt=acceptance_receipt_from_public(
                value["stage_commit_receipt"]
            ),
            plan_document=plan_document,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise OwnerConflict("accepted_formal_plan_lineage_invalid") from error
    if binding.as_dict() != value:
        raise OwnerConflict("accepted_formal_plan_lineage_invalid")
    return binding


def _research_wait_recheck_due(decision, frontier, *, now: float | None = None) -> bool:
    """Revisit an autonomous deferral without spinning on unchanged evidence."""
    return (
        decision is not None
        and decision.action == "wait"
        and any(item.get("dispatch_allowed", True) is True for item in frontier)
        and (time.time() if now is None else now) - decision.created_at >= _DISPATCH_RECHECK_SECONDS
    )
