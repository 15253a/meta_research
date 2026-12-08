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
        assert outcomes[target_0.target_ref].experiment_keys
        assert outcomes[target_0.target_ref].evaluation_status is None
        assert outcomes[target_1.target_ref].status == "withdrawn"
        assert outcomes[target_1.target_ref].target_commit_ref is None
        assert outcomes[target_1.target_ref].handoff_manifest_ref is None
        assert outcomes[target_1.target_ref].experiment_keys
        assert outcomes[target_1.target_ref].evaluation_status is None
        assert reopened.owners.agent_runtime.query_admitted_target_launch(target_1.target_ref) is None
    finally:
        reopened.close()


def test_bundle_report_distinguishes_run_only_and_failed_evaluation_outcomes(
    tmp_path: Path,
) -> None:
    from test_public_bundle_stage import _ParallelTwoTargetBundleSkill
    from test_slice1_batch2c_regressions import _admit_target_in_graph, _make_finalizer
    from test_target_root_finalizer import _completion_handoff, _replace_completion_evidence
    from meta_research.owners.agent_runtime_harness import TargetRootCompletionEvidence
    from meta_research.owners.research_graph import _bundle_dispatch_target_projection
    import hashlib

    class _ParallelSealingSkill(_CurrentBindingBundleSkill, _ParallelTwoTargetBundleSkill):
        def propose_target_batch(self, request):
            return BundleTargetBatchResult(
                strategy_update={
                    "schema_ref": FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
                    "revision": request.base_generation + 2,
                    "candidates": [],
                    "requires_accepted_labels": [],
                    "strategy_complete": True,
                    "notes": "Both parallel targets settled; seal strategy.",
                },
                rationale="Seal after both Run-only and Failed-eval targets commit.",
                native_session_ref=request.native_session_ref,
                adapter_kind="test_deterministic",
            )

    data_root = tmp_path / "bundle-run-only-vs-failed"
    runtime = _current_bundle_runtime(data_root, bundle_skill=_ParallelSealingSkill())
    try:
        graph, target_a, bundle_run, dispatch_a, _launch_a = _ready_launch(runtime)
        target_b = next(t for t in graph.targets if t.target_ref != target_a.target_ref)

        lc_a, mem_a, auth_a, handle_a, ws_ref_a, ws_a = _admit_target_in_graph(
            runtime, graph=graph, target=target_a, dispatch=dispatch_a, key_prefix="ro-a"
        )
        (ws_a / "implementation" / "train.py").write_text("print('run-only')\n", encoding="utf-8")
        (ws_a / "outputs").mkdir()
        (ws_a / "logs").mkdir()
        (ws_a / "logs" / "train.log").write_text("run-only log\n", encoding="utf-8")
        (ws_a / "outputs" / "final.ckpt").write_bytes(b"ckpt-ro")
        doc_a = {
            "metrics": {},
            "schema_ref": auth_a.measurement_contract.result_schema_ref,
            "baseline_forward_contract": {
                "method_key": "test/accepted-baseline-prediction",
                "method_version": "1",
                "method_contract": {
                    "schema_ref": "test/baseline-forward/v1",
                    "input_role": "accepted baseline",
                    "output_role": "frozen prediction",
                },
            },
            "variant_recipe": {
                "schema_ref": "test/variant-recipe/v1",
                "semantic_delta": "fixture-primary-run",
            },
            "formal_runs": [
                {
                    "run_key": "primary",
                    "status": "failed",
                    "artifact_paths": ["logs/train.log"],
                    "checkpoint_paths": ["outputs/final.ckpt"],
                    "evaluations": [],
                }
            ],
            "retained_artifacts": [
                {"role": "checkpoint", "relative_path": "outputs/final.ckpt"},
                {"role": "log", "relative_path": "logs/train.log"},
            ],
        }
        (ws_a / "outputs/result.json").write_text(canonical_json(doc_a), encoding="utf-8")
        ev_a = TargetRootCompletionEvidence(
            target_ref=handle_a.target_ref,
            target_run_ref=handle_a.target_run_ref,
            attempt_ref=handle_a.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_a.root_session_ref,
            native_session_ref="native-ro-a",
            fence_ref=handle_a.execution_fence_ref,
            operation_ref="op-ro-a",
            operation_generation=1,
            evidence_ref="ev-ro-a",
            evidence_sequence=10,
            workspace_ref=ws_ref_a,
            final_text="Target A run-only done.",
            final_text_sha256=hashlib.sha256(b"Target A run-only done.").hexdigest(),
            observed_at=1.0,
        )
        ev_a = _replace_completion_evidence(
            ws_a, ev_a, handoff=_completion_handoff(ws_a, ev_a)
        )
        done_a = _make_finalizer(runtime, lc_a, mem_a, ev_a).finalize(handle=handle_a, evidence=ev_a)
        assert done_a.status == "completed", done_a
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_a.target_ref,
            completion_ref=done_a.completion_ref,
            target_commit_ref=done_a.target_commit_ref,
        )

        runtime.owners.research_graph.accept_target_candidate_projection(
            target_ref=target_b.target_ref, idempotency_key="fe-b-cand-proj"
        )
        decisions_so_far = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(bundle_run.run_ref)
        inbox_b = runtime.bundle_stage._drain_bundle_inbox(bundle_run)
        dispatch_b = runtime.owners.agent_runtime.record_bundle_dispatch_decision(
            run_ref=bundle_run.run_ref,
            attempt_ref=bundle_run.attempt_ref,
            fence_ref=bundle_run.fence_ref,
            native_session_ref=bundle_run.native_session_ref or "bundle-primary-1",
            graph_ref=graph.graph_ref,
            generation=len(decisions_so_far) + 1,
            frontier=(_bundle_dispatch_target_projection(target_b),),
            action="dispatch",
            selected_target_refs=(target_b.target_ref,),
            rationale="Dispatch Target B for failed evaluation.",
            state={
                "schema_ref": "meta-research/bundle-dispatch-state/v1",
                "target_commit_refs": [done_a.target_commit_ref],
                "running_targets": [],
                "blocked_targets": [],
            },
            inbox_checkpoint=inbox_b,
            idempotency_key="dispatch-fe-b",
        )
        lc_b, mem_b, auth_b, handle_b, ws_ref_b, ws_b = _admit_target_in_graph(
            runtime, graph=graph, target=target_b, dispatch=dispatch_b, key_prefix="fe-b"
        )
        (ws_b / "implementation" / "train.py").write_text("print('failed-eval')\n", encoding="utf-8")
        (ws_b / "outputs").mkdir()
        (ws_b / "logs").mkdir()
        (ws_b / "logs" / "train.log").write_text("failed-eval log\n", encoding="utf-8")
        (ws_b / "outputs" / "final.ckpt").write_bytes(b"ckpt-fe")
        doc_b = {
            "metrics": {},
            "schema_ref": auth_b.measurement_contract.result_schema_ref,
            "baseline_forward_contract": {
                "method_key": "test/accepted-baseline-prediction",
                "method_version": "1",
                "method_contract": {
                    "schema_ref": "test/baseline-forward/v1",
                    "input_role": "accepted baseline",
                    "output_role": "frozen prediction",
                },
            },
            "variant_recipe": {
                "schema_ref": "test/variant-recipe/v1",
                "semantic_delta": "fixture-primary-run",
            },
            "formal_runs": [
                {
                    "run_key": "primary",
                    "status": "executed",
                    "artifact_paths": ["logs/train.log"],
                    "checkpoint_paths": ["outputs/final.ckpt"],
                    "evaluations": [
                        {
                            "attempt_key": "eval-failed",
                            "status": "failed",
                            "metrics": {},
                            "artifact_paths": [],
                        }
                    ],
                }
            ],
            "retained_artifacts": [
                {"role": "checkpoint", "relative_path": "outputs/final.ckpt"},
                {"role": "log", "relative_path": "logs/train.log"},
            ],
        }
        (ws_b / "outputs/result.json").write_text(canonical_json(doc_b), encoding="utf-8")
        ev_b = TargetRootCompletionEvidence(
            target_ref=handle_b.target_ref,
            target_run_ref=handle_b.target_run_ref,
            attempt_ref=handle_b.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_b.root_session_ref,
            native_session_ref="native-fe-b",
            fence_ref=handle_b.execution_fence_ref,
            operation_ref="op-fe-b",
            operation_generation=1,
            evidence_ref="ev-fe-b",
            evidence_sequence=10,
            workspace_ref=ws_ref_b,
            final_text="Target B failed evaluation done.",
            final_text_sha256=hashlib.sha256(b"Target B failed evaluation done.").hexdigest(),
            observed_at=2.0,
        )
        ev_b = _replace_completion_evidence(
            ws_b, ev_b, handoff=_completion_handoff(ws_b, ev_b)
        )
        done_b = _make_finalizer(runtime, lc_b, mem_b, ev_b).finalize(handle=handle_b, evidence=ev_b)
        assert done_b.status == "completed", done_b
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_b.target_ref,
            completion_ref=done_b.completion_ref,
            target_commit_ref=done_b.target_commit_ref,
        )

        for _step in range(16):
            runtime.bundle_stage.process_once()
            if runtime.owners.advancement_engine.query_bundle_stage_commit(bundle_run.request_ref) is not None:
                break
        else:
            raise AssertionError("Bundle did not commit after both targets completed")
    finally:
        runtime.close()

    reopened = _current_bundle_runtime(data_root, bundle_skill=_ParallelSealingSkill())
    try:
        persisted = reopened.owners.agent_runtime.query_bundle_run_report(bundle_run.run_ref)
        assert persisted is not None
        outcomes = {outcome.target_ref: outcome for outcome in persisted.report.target_outcomes}
        ro_outcome = outcomes[target_a.target_ref]
        fe_outcome = outcomes[target_b.target_ref]

        assert ro_outcome.status == "committed"
        assert ro_outcome.experiment_keys
        assert ro_outcome.execution_status == "failed"
        assert ro_outcome.evaluation_status == "not_evaluated"
        assert ro_outcome.variant_run_ref is not None
        assert ro_outcome.evaluation_attempt_ref is None
        assert ro_outcome.metric_result_ref is None

        assert fe_outcome.status == "committed"
        assert fe_outcome.experiment_keys
        assert fe_outcome.execution_status == "executed"
        assert fe_outcome.evaluation_status == "failed"
        assert fe_outcome.variant_run_ref is not None
        assert fe_outcome.evaluation_attempt_ref is not None
        assert fe_outcome.metric_result_ref is None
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


@pytest.mark.parametrize(
    "reason_text",
    [
        "Line 1: frozen baseline failed invariant.\nLine 2: requires Plan update.",
        "X" * 513,
    ],
)
def test_semantic_barrier_multiline_and_over_512_reason_flows_to_bundle_inbox(
    tmp_path: Path,
    reason_text: str,
) -> None:
    from meta_research.bundle_protocol import compact_notice_reason
    from meta_research.target_execution_contract import validate_target_result_draft_core

    draft = {
        "semantic_barrier": {
            "reason": reason_text,
            "attempted_work": "Evaluated frozen protocol prerequisite.",
            "evidence_refs": ["analysis:diag"],
            "required_changes": ["Revise boundary constraint."],
        },
        "retained_artifacts": [{"role": "log", "relative_path": "logs/train.log"}],
    }
    assert validate_target_result_draft_core(draft).issues == ()

    runtime = _current_bundle_runtime(tmp_path / "sb-long", bundle_skill=_SemanticBarrierSealingSkill())
    try:
        ready = _ready_launch(runtime)
        _graph, _t0, bundle_run, _dispatch, _launch = ready
        runtime, lifecycle, memory, _auth, handle, workspace, evidence = (
            _root_finalizer_fixture(tmp_path, runtime=runtime, ready=ready)
        )
        (workspace / "outputs/result.json").write_text(canonical_json(draft), encoding="utf-8")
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
        assert handoff.terminal.reason == reason_text
        inbox = runtime.owners.agent_runtime.read_bundle_inbox(
            run_ref=bundle_run.run_ref,
            attempt_ref=bundle_run.attempt_ref,
            fence_ref=bundle_run.fence_ref,
        )
        assert len(inbox.notices) == 1
        assert inbox.notices[0].compact_reason == compact_notice_reason(reason_text)
        assert "\n" not in inbox.notices[0].compact_reason
    finally:
        runtime.close()


def test_semantic_barrier_nul_byte_rejected_at_draft_core_with_revision_required(
    tmp_path: Path,
) -> None:
    from meta_research.target_execution_contract import validate_target_result_draft_core

    nul_draft = {
        "semantic_barrier": {
            "reason": "Channel Cz\x00 malformed name in header.",
            "attempted_work": "Checked header\x00bytes.",
            "evidence_refs": ["analysis:diag\x001"],
            "required_changes": ["Sanitize channel\x00name."],
        },
        "retained_artifacts": [{"role": "log", "relative_path": "logs/train.log"}],
    }
    draft_check = validate_target_result_draft_core(nul_draft)
    assert {issue.path for issue in draft_check.issues} == {
        "$.semantic_barrier.reason",
        "$.semantic_barrier.attempted_work",
        "$.semantic_barrier.evidence_refs",
        "$.semantic_barrier.required_changes",
    }
    oversized_refs_check = validate_target_result_draft_core({
        "semantic_barrier": {
            "reason": "Too many refs.",
            "attempted_work": "Checked.",
            "evidence_refs": [f"ref:{idx}" for idx in range(1025)],
        }
    })
    assert any(
        issue.path == "$.semantic_barrier.evidence_refs"
        for issue in oversized_refs_check.issues
    )

    runtime = _current_bundle_runtime(tmp_path / "sb-nul", bundle_skill=_SemanticBarrierSealingSkill())
    try:
        ready = _ready_launch(runtime)
        runtime, lifecycle, memory, _auth, handle, workspace, evidence = (
            _root_finalizer_fixture(tmp_path / "sb-nul-fin", runtime=runtime, ready=ready)
        )
        (workspace / "outputs/result.json").write_text(canonical_json(nul_draft), encoding="utf-8")
        finalized = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert finalized.status == "revision_required"
        assert finalized.pending_code == "target_root_declaration_invalid"
    finally:
        runtime.close()
