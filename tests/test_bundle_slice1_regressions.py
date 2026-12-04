"""Slice 1 regressions for primary 0-target replan, SemanticBarrier unlock, and impl ref verification."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from meta_research.bundle_contract import BundleContractError, validate_target_plan
from meta_research.bundle_reuse_owner_proofs import (
    BundleTargetCandidateOwnerProofVerifier,
)
from meta_research.bundle_skill import BundleTargetBatchResult
from meta_research.bundle_target_contract import (
    FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
    BundleTargetContractError,
)
from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.target_run_finalizer import TargetRunFinalizer
from test_public_bundle_stage import (
    _DeterministicBundleSkill,
    _ReplanBundleSkill,
    _TwoTargetBundleSkill,
    _bundle_runtime,
    _confirm_direct_quest,
    _finish_idea_stage,
    _finish_plan_stage,
)
from test_stage_hard_ceiling import _signed_contract_failure_evidence
from test_target_launch_admission import _ready_launch
from test_target_root_finalizer import (
    _CurrentBindingBundleSkill,
    _EvidenceReader,
    _current_bundle_runtime,
    _root_finalizer_fixture,
)


class _SemanticBarrierSealingSkill(_CurrentBindingBundleSkill, _TwoTargetBundleSkill):
    """Two-target DAG where target-2 depends on target-1; seals with empty batch."""

    def propose_target_batch(self, request):
        return BundleTargetBatchResult(
            strategy_update={
                "schema_ref": FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
                "revision": request.base_generation + 2,
                "candidates": [],
                "requires_accepted_labels": [],
                "strategy_complete": True,
                "notes": "Target-1 hit a semantic barrier; sealing strategy without launching dependent.",
            },
            rationale="Seal the strategy so the semantic barrier closes the Bundle.",
            native_session_ref=request.native_session_ref,
            adapter_kind="test_deterministic",
        )


class _UnverifiedImplBundleSkill(_DeterministicBundleSkill):
    """Primary plan referencing an unverified implementation_revision_ref."""

    def _target_plan(self, request):
        plan = super()._target_plan(request)
        candidate = plan["initial_strategy_update"]["candidates"][0]["candidate"]
        candidate["code_changed"] = False
        candidate["implementation_revision_ref"] = "implementation:unverified-missing"
        return plan


class _RollingUnverifiedImplSkill(_CurrentBindingBundleSkill):
    """Initial empty-ish open strategy followed by a rolling candidate with unverified impl ref."""

    def __init__(self) -> None:
        super().__init__()
        self.batch_feedbacks: list[dict[str, object] | None] = []

    def terminal_contract_failure_checkpoint(self, **values):
        return _signed_contract_failure_evidence(
            values["failure_code"], values["detail_code"]
        )

    def propose_target_batch(self, request):
        self.batch_feedbacks.append(request.provider_feedback)
        if request.provider_feedback is not None:
            return BundleTargetBatchResult(
                strategy_update={
                    "schema_ref": FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
                    "revision": request.base_generation + 2,
                    "candidates": [],
                    "requires_accepted_labels": [],
                    "strategy_complete": True,
                    "notes": "Corrected after unverified implementation_revision_ref rejection.",
                },
                rationale="Seal after unverified implementation revision feedback.",
                native_session_ref=request.native_session_ref,
                adapter_kind="test_deterministic",
            )
        plan = super()._target_plan(request)
        spec = plan["initial_strategy_update"]["candidates"][0]
        spec["candidate"]["local_label"] = "rolling-unverified"
        spec["candidate"]["code_changed"] = False
        spec["candidate"]["implementation_revision_ref"] = "implementation:rolling-unverified"
        spec["candidate"]["routes"] = [
            {"route_ref": "route:rolling-unverified", "known_external_operation_refs": []}
        ]
        spec["measurement_contract"]["measurement_unit_key"] = "cell:rolling-unverified"
        spec["candidate"]["measurement_unit_keys"] = ["cell:rolling-unverified"]
        return BundleTargetBatchResult(
            strategy_update={
                "schema_ref": FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
                "revision": request.base_generation + 2,
                "candidates": [spec],
                "requires_accepted_labels": [],
                "strategy_complete": True,
            },
            rationale="Propose rolling candidate referencing unverified implementation.",
            native_session_ref=request.native_session_ref,
            adapter_kind="test_deterministic",
        )


def test_zero_target_primary_replan_required_allowed_and_realized_forbidden(
    tmp_path: Path,
) -> None:
    runtime = _bundle_runtime(
        tmp_path / "zero-target-primary-replan",
        bundle_skill_provider=_ReplanBundleSkill(),
    )
    try:
        quest = _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)
        assert runtime.bundle_stage.process_once()
        current = runtime.bundle_stage.query_current()
        request_ref = current["stage_run_request"]["request_ref"]
        graph = None
        projection = None
        for _step in range(16):
            runtime.bundle_stage.process_once()
            graph = runtime.owners.research_graph.query_target_graph(request_ref)
            if graph is not None:
                projection = runtime.owners.research_graph.query_target_formal_plan_projection(
                    graph_ref=graph.graph_ref
                )
            if graph is not None and projection is not None:
                break
        else:
            raise AssertionError("Zero-target primary replan_required did not materialize TargetGraph/projection")

        assert graph.targets == ()
        assert graph.strategy_complete is True
        run = runtime.owners.agent_runtime.query_bundle_stage_run(request_ref)
        assert run is not None
        content = runtime.owners.research_graph.query_formal_plan_content_acceptance(
            graph.formal_plan_ref
        )
        assert content is not None

        # A 0-target BundleReport cannot claim disposition="realized".
        with pytest.raises(OwnerConflict, match="bundle_report_realized_incomplete"):
            runtime.owners.agent_runtime.build_bundle_report_candidate(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                disposition="realized",
                formal_plan_content_receipt=content.receipt,
                formal_plan_projection_receipt=projection.receipt,
                target_graph_ref=graph.graph_ref,
                target_graph_receipt=graph.head_receipt,
            )

        for _step in range(16):
            runtime.bundle_stage.process_once()
            if runtime.owners.advancement_engine.query_bundle_stage_commit(request_ref) is not None:
                break
        else:
            raise AssertionError("Zero-target primary replan_required did not reach StageCommit")

        accepted = runtime.owners.agent_runtime.query_bundle_run_report(run.run_ref)
        assert accepted is not None
        assert accepted.report.disposition == "replan_required"
        assert accepted.report.target_outcomes == ()
        assert accepted.report.accepted_target_commit_refs == ()
        assert accepted.report.replan_synthesis is not None
        assert runtime.owners.advancement_engine.query_foreground(quest["quest_ref"])["stage"] == "reasoning"

        # A 0-candidate TargetPlan with strategy_complete=False is also forbidden.
        request = runtime.owners.advancement_engine.query_bundle_stage_request(
            current["stage_run_request"]["cycle_ref"]
        )
        assert request is not None
        bad_zero_target_plan = {
            **graph.target_plan,
            "initial_strategy_update": {
                **graph.target_plan["initial_strategy_update"],
                "candidates": [],
                "strategy_complete": False,
            },
        }
        with pytest.raises(BundleContractError, match="initial_strategy_update_invalid"):
            validate_target_plan(
                bad_zero_target_plan,
                formal_plan_ref=graph.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                plan_document=request.accepted_formal_plan.plan_document,
            )
    finally:
        runtime.close()


def test_semantic_barrier_unlocks_on_strategy_complete_and_persists_withdrawn_targets(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "semantic-barrier-unlock"
    skill = _SemanticBarrierSealingSkill()
    runtime = _current_bundle_runtime(data_root, bundle_skill=skill)
    try:
        ready = _ready_launch(runtime)
        graph, target_0, bundle_run, _dispatch, _launch = ready
        assert len(graph.targets) == 2
        assert not graph.strategy_complete
        target_1 = graph.targets[1]
        assert target_1.dependency_refs == (target_0.target_ref,)

        runtime, lifecycle, memory, _authority, handle, workspace, evidence = (
            _root_finalizer_fixture(tmp_path, runtime=runtime, ready=ready)
        )
        barrier_result = {
            "semantic_barrier": {
                "reason": "Frozen baseline assumption falsified by observed data.",
                "attempted_work": "Ran diagnostic validation against frozen dataset.",
                "evidence_refs": ["analysis:diagnostic-log"],
                "required_changes": ["Update BoundaryConstraints in successor Plan."],
            },
            "retained_artifacts": [
                {"role": "log", "relative_path": "logs/train.log"},
            ],
        }
        (workspace / "outputs/result.json").write_text(
            canonical_json(barrier_result), encoding="utf-8"
        )
        finalized = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert finalized.status == "semantic_barrier"
        assert finalized.manifest_ref is not None

        handoff = runtime.owners.agent_runtime.publish_target_root_semantic_barrier(
            target_ref=handle.target_ref,
            completion_ref=finalized.completion_ref,
            manifest_ref=finalized.manifest_ref,
        )
        assert handoff.terminal.asset_manifest_ref == finalized.manifest_ref
        assert runtime.owners.agent_runtime.query_admitted_target_launch(target_1.target_ref) is None

        # While strategy_complete=False, hint stays None and report closure refuses to seal.
        assert runtime.bundle_stage._bundle_report_disposition_hint(graph) is None
        content = runtime.owners.research_graph.accept_formal_plan_content(
            formal_plan_ref=graph.formal_plan_ref,
            idempotency_key="sb-plan-content",
        )
        projection = runtime.owners.research_graph.accept_target_formal_plan_projection(
            graph_ref=graph.graph_ref,
            idempotency_key="sb-plan-projection",
        )
        for disposition, expected_error in (
            ("replan_required", "bundle_report_replan_not_closed"),
            ("realized", "bundle_report_realized_incomplete"),
        ):
            with pytest.raises(OwnerConflict, match=expected_error):
                runtime.owners.agent_runtime.build_bundle_report_candidate(
                    run_ref=bundle_run.run_ref,
                    attempt_ref=bundle_run.attempt_ref,
                    fence_ref=bundle_run.fence_ref,
                    disposition=disposition,
                    formal_plan_content_receipt=content.receipt,
                    formal_plan_projection_receipt=projection.receipt,
                    target_graph_ref=graph.graph_ref,
                    target_graph_receipt=graph.head_receipt,
                )

        # Sealing strategy_complete=True unlocks the SemanticBarrier disposition and persists withdrawn target-1.
        sealed_graph = None
        for _step in range(16):
            runtime.bundle_stage.process_once()
            candidate_graph = runtime.owners.research_graph.query_target_graph(bundle_run.request_ref)
            if (
                candidate_graph is not None
                and candidate_graph.strategy_complete
                and runtime.owners.agent_runtime.query_bundle_run_report(bundle_run.run_ref) is None
            ):
                sealed_graph = candidate_graph
                break
        else:
            raise AssertionError("SemanticBarrier bundle did not seal strategy_complete=True")

        assert sealed_graph.strategy_complete is True
        assert runtime.bundle_stage._bundle_report_disposition_hint(sealed_graph) == "replan_required"
        replan_candidate = runtime.owners.agent_runtime.build_bundle_report_candidate(
            run_ref=bundle_run.run_ref,
            attempt_ref=bundle_run.attempt_ref,
            fence_ref=bundle_run.fence_ref,
            disposition="replan_required",
            formal_plan_content_receipt=content.receipt,
            formal_plan_projection_receipt=projection.receipt,
            target_graph_ref=sealed_graph.graph_ref,
            target_graph_receipt=sealed_graph.head_receipt,
        )
        assert [(o.target_ref, o.status) for o in replan_candidate.target_outcomes] == [
            (target_0.target_ref, "semantic_barrier"),
            (target_1.target_ref, "withdrawn"),
        ]

        for _step in range(16):
            runtime.bundle_stage.process_once()
            if runtime.owners.advancement_engine.query_bundle_stage_commit(bundle_run.request_ref) is not None:
                break
        else:
            raise AssertionError("SemanticBarrier bundle did not reach StageCommit after strategy_complete=True")
    finally:
        runtime.close()

    reopened = _current_bundle_runtime(data_root, bundle_skill=_SemanticBarrierSealingSkill())
    try:
        persisted = reopened.owners.agent_runtime.query_bundle_run_report(bundle_run.run_ref)
        assert persisted is not None
        outcomes = {outcome.target_ref: outcome for outcome in persisted.report.target_outcomes}
        assert outcomes[target_0.target_ref].status == "semantic_barrier"
        assert outcomes[target_0.target_ref].target_commit_ref is None
        assert outcomes[target_0.target_ref].handoff_manifest_ref is not None
        assert outcomes[target_1.target_ref].status == "withdrawn"
        assert outcomes[target_1.target_ref].target_commit_ref is None
        assert outcomes[target_1.target_ref].handoff_manifest_ref is None
        assert reopened.owners.agent_runtime.query_admitted_target_launch(target_1.target_ref) is None
    finally:
        reopened.close()


def test_target_candidate_implementation_revision_unverified_rejected(
    tmp_path: Path,
) -> None:
    # 1. Primary TargetPlan rejection in RG when implementation_revision_ref is unverified.
    runtime = _bundle_runtime(
        tmp_path / "primary-unverified-impl",
        bundle_skill_provider=_UnverifiedImplBundleSkill(),
        verify_target_candidate_proofs=False,
    )
    try:
        runtime.owners.research_graph.bind_target_candidate_proof_verifier(
            BundleTargetCandidateOwnerProofVerifier(
                runtime.owners.research_memory,
                runtime.owners.research_graph,
            )
        )
        quest = _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)

        rejection = None
        for _step in range(8):
            runtime.bundle_stage.process_once()
            run_data = runtime.bundle_stage.query_current().get("run")
            submission_ref = None if run_data is None else run_data.get("submission_ref")
            if isinstance(submission_ref, str):
                rejection = runtime.owners.research_graph.query_target_graph_rejection(submission_ref)
                if rejection is not None:
                    break
        assert rejection is not None
        assert rejection.reason_code == "target_candidate_owner_proof_unverified"
        assert "target_candidate_implementation_revision_unverified" in rejection.feedback[0]
        assert "implementation:unverified-missing" in rejection.feedback[0]
        assert "code_changed=true" in rejection.feedback[0]
        with runtime._database.read() as connection:
            assert connection.execute(text("SELECT COUNT(*) FROM rg_targets")).scalar_one() == 0

        # Accepted RM implementation_revision_ref passes verification.
        runtime.owners.research_memory.accept_implementation_content(
            source_ref="source:verified-impl",
            exact_version_ref="source-version:verified-impl",
            implementation_revision_ref="implementation:verified-ok",
            verification_evidence_ref="source-pin:verified-ok",
            idempotency_key="accept-verified-impl",
        )
        verifier = BundleTargetCandidateOwnerProofVerifier(
            runtime.owners.research_memory,
            runtime.owners.research_graph,
        )
        verifier.verify_implementation_revision_ref(
            quest_ref=quest["quest_ref"],
            implementation_revision_ref="implementation:verified-ok",
        )
        with pytest.raises(OwnerConflict, match="target_candidate_implementation_revision_unverified"):
            verifier.verify_implementation_revision_ref(
                quest_ref=quest["quest_ref"],
                implementation_revision_ref="implementation:still-missing",
            )
    finally:
        runtime.close()

    # 2. Rolling batch append triggers provider correction with detail_code="target_candidate_implementation_revision_unverified".
    rolling_skill = _RollingUnverifiedImplSkill()
    rolling = _current_bundle_runtime(tmp_path / "rolling-unverified-impl", bundle_skill=rolling_skill)
    try:
        ready = _ready_launch(rolling)
        graph, _target, bundle_run, _dispatch, _launch = ready
        rolling, lifecycle, memory, _authority, handle, _workspace, evidence = (
            _root_finalizer_fixture(tmp_path, runtime=rolling, ready=ready)
        )
        completed = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=rolling.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=rolling.owners.research_graph,
            graph_authority=rolling.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert completed.status == "completed"
        rolling.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=completed.completion_ref,
            target_commit_ref=completed.target_commit_ref,
        )
        lifecycle.mark_completed(target_ref=handle.target_ref, completion_ref=completed.completion_ref)

        # Bind the real implementation-revision verifier before the rolling batch executes.
        rolling.owners.research_graph._target_candidate_proof_verifier = (
            BundleTargetCandidateOwnerProofVerifier(
                rolling.owners.research_memory,
                rolling.owners.research_graph,
            )
        )
        for _step in range(16):
            rolling.bundle_stage.process_once()
            if len(rolling_skill.batch_feedbacks) >= 2:
                break
        assert len(rolling_skill.batch_feedbacks) >= 2
        assert rolling_skill.batch_feedbacks[0] is None
        assert rolling_skill.batch_feedbacks[1] is not None
        assert rolling_skill.batch_feedbacks[1]["detail_code"] == (
            "target_candidate_implementation_revision_unverified"
        )
    finally:
        rolling.close()
