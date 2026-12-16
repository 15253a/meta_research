"""Slice 1 Batch 2C end-to-end and contract regression tests.

Covers the Batch 2C contracts across:
1. Run-only / failed Evaluation (metrics: {}) / qualitative Evaluation (summary/verdict).
2. A3 bug fixes (formal_runs: null, skipped-run run_key filtering, wrong-quest variant
   TargetContentIssue), singular "evaluation" typo guard, and single-key
   evaluation_attempt_ref reuse hydration.
3. Logical manifest_selection_entries checkpoint_refs dedup, B3 formal_results.read
   multi-commit (no LIMIT 1), and Plan assembly metric_result_ref dedup.
4. Target real SemanticBarrier E2E -> Bundle realized / replan_required, plus
   --check-result CLI exit codes 0, 1, and 2.
5. P0-4 completion_committed optimistic lock, HC rejection epoch+1 reason propagation,
   and acknowledge_pending_guidance confirmation.
6. B2 delta quest_goal.evolve (EvolutionSubmission), constraint_ref/revision supersession,
   and true display states (superseded / obsolete).
7. D14 3 breakpoints (run=None, snapshot-fail retry, declined).
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from meta_research.bundle_skill import BundleTargetBatchResult
from meta_research.bundle_target_contract import FORMAL_STRATEGY_UPDATE_SCHEMA_REF
from meta_research.formal_entities import (
    _declared_work,
    has_variant_declaration,
    register_root_entities,
    root_work_items,
    verify_formal_variant_scope,
)
from meta_research.formal_run_bindings import (
    SELECTION_MANIFEST_SCHEMA,
    implementation_binding,
    resolve_local_inputs,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.research_graph import (
    _bundle_dispatch_target_projection,
    _manifest_checkpoint_version_refs,
)
from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings
from meta_research.quest_goal import EvolutionSubmission, parse_evolution_submission
from meta_research.run_only_registration import _unassessed_inventory
from meta_research.target_content_issue import TargetContentIssue
from meta_research.target_execution_contract import main as check_result_main, target_execution_context
from meta_research.target_run_finalizer import TargetRunFinalizer
from meta_research.web import create_app

from test_bundle_batch_replan import _BatchReplan
from test_formal_cross_baseline import NEW_METHOD_FORWARD, NEW_RECIPE, _register_method
from test_harness_target_root_recovery import _signed_fixture_receipt
from test_human_guidance_providers import _submit, _tool
from test_public_autonomous_creation import (
    _AutonomousReasoningSkill,
    _reach_autonomous_checkpoint,
)
from test_public_bundle_stage import _formal_target_plan
from test_public_quest_completion import _accepted_candidate, _completion_runtime, _finish_reasoning_stage
from test_public_reasoning_stage import _reasoning_runtime
from test_target_launch_admission import _ready_launch
from test_target_root_finalizer import (
    _CurrentBindingBundleSkill,
    _EvidenceReader,
    _admit_independent_target_root,
    _completion_handoff,
    _current_bundle_runtime,
    _replace_completion_evidence,
    _root_finalizer_fixture,
)


def _make_finalizer(runtime, lifecycle, memory, evidence):
    return TargetRunFinalizer(
        lifecycle=lifecycle,
        memory=memory,
        workspace_resolver=runtime.target_run_authorities.agent_runtime,
        evidence_reader=_EvidenceReader(evidence),
        measurement_authority=runtime.owners.research_graph,
        graph_authority=runtime.owners.research_graph,
    )


def _two_independent_target_runtime(tmp_path: Path):
    """Build a Bundle runtime with two independent dispatchable Targets in one Quest."""

    class _TwoTargetBundleSkill(_CurrentBindingBundleSkill):
        def _target_plan(self, request):
            briefs = request.plan_document["experiment_briefs"]
            first_key = briefs[0]["experiment_key"]
            cells = {
                brief["experiment_key"]: (f"cell-a:{brief['experiment_key']}", f"cell-b:{brief['experiment_key']}")
                for brief in briefs
            }
            plan = _formal_target_plan(
                request,
                cells_by_experiment=cells,
                candidates=(
                    ("target-alpha", first_key, cells[first_key][0], (), "normal"),
                    ("target-beta", first_key, cells[first_key][1], (), "normal"),
                ),
            )
            for spec in plan["initial_strategy_update"]["candidates"]:
                protocol = spec["measurement_contract"]["protocol_version"]
                protocol["internal_part_keys"] = []
                protocol["aggregation"] = None
            return plan

    runtime = _current_bundle_runtime(tmp_path, bundle_skill=_TwoTargetBundleSkill())
    return runtime


def _admit_target_in_graph(runtime, *, graph, target, dispatch, key_prefix: str):
    """Admit, reserve workspace, and activate lifecycle for one Target in a TargetGraph."""
    from meta_research.bundle_protocol import TargetWorkHandle
    from meta_research.feed import DurableFeed
    from meta_research.owners.target_root_lifecycle import SQLiteTargetRootLifecycleAuthority
    from meta_research.owners.target_run_runtime import canonical_target_scope_binding
    from meta_research.target_run_finalizer import SQLiteTargetRootCompletionMemoryAuthority

    rg = runtime.owners.research_graph
    if rg.query_formal_plan_content_acceptance(graph.formal_plan_ref) is None:
        rg.accept_formal_plan_content(
            formal_plan_ref=graph.formal_plan_ref,
            idempotency_key=f"{key_prefix}-plan-content",
        )
    if rg.query_target_formal_plan_projection(graph_ref=graph.graph_ref) is None:
        rg.accept_target_formal_plan_projection(
            graph_ref=graph.graph_ref,
            idempotency_key=f"{key_prefix}-plan-proj",
        )
    formal_plan_projection = rg.query_target_formal_plan_projection(graph_ref=graph.graph_ref)
    if rg.query_target_candidate_projection(target_ref=target.target_ref) is None:
        rg.accept_target_candidate_projection(
            target_ref=target.target_ref,
            idempotency_key=f"{key_prefix}-cand-proj",
        )
    candidate_projection = rg.query_target_candidate_projection(target_ref=target.target_ref)
    launch_request = rg.query_target_launch_request(target.target_ref)
    runtime.owners.agent_runtime.admit_target_launch(
        launch_request,
        dispatch_decision_ref=dispatch.decision_ref,
        idempotency_key=f"{key_prefix}-launch",
    )
    with runtime._database.read() as connection:
        launch_row = connection.execute(
            text("SELECT launch_ref, target_run_ref FROM ar_target_launches WHERE target_ref = :ref"),
            {"ref": target.target_ref},
        ).one()
    input_refs = tuple(
        sorted((*launch_request.accepted_input_target_commit_refs, *launch_request.accepted_input_asset_refs))
    )
    input_proofs = tuple(
        runtime.target_run_authorities.research_graph.query_bundle_input_asset_proof(
            target_ref=target.target_ref, asset_ref=ref
        )
        for ref in launch_request.accepted_input_asset_refs
    )
    scope = canonical_target_scope_binding(
        target_ref=target.target_ref,
        target_run_ref=launch_row.target_run_ref,
        target_spec_hash=launch_request.target_spec_binding.content_hash_ref,
        candidate=candidate_projection.candidate,
        formal_plan=formal_plan_projection.formal_plan,
        accepted_input_refs=input_refs,
    )
    admission = runtime.harnesses.admit_target_run(
        target_ref=target.target_ref,
        target_run_ref=launch_row.target_run_ref,
        harness_family="codex",
        model_ref="gpt-target-run",
        auth_profile_ref="harness-profile:codex-default",
        target_scope_binding=scope,
    )
    accepted_input = runtime.target_run_authorities.research_graph.accept_execution_input_binding(
        target_ref=target.target_ref,
        target_run_ref=admission.run.run_ref,
        target_attempt_ref=admission.run.attempt_ref,
        target_fence_ref=admission.run.fence_ref,
        target_spec_hash=launch_request.target_spec_binding.content_hash_ref,
        target_scope_binding_hash=canonical_hash(scope),
        input_refs=input_refs,
        idempotency_key=f"{key_prefix}-input-binding",
    )
    handle = TargetWorkHandle(
        target_ref=target.target_ref,
        target_run_ref=admission.run.run_ref,
        root_session_ref=admission.run.root_session_ref,
        execution_attempt_ref=admission.run.attempt_ref,
        execution_fence_ref=admission.run.fence_ref,
        execution_input_binding_ref=accepted_input.proof.binding_ref,
        execution_input_binding_receipt=accepted_input.proof.acceptance_receipt,
        accepted_input_target_commit_refs=launch_request.accepted_input_target_commit_refs,
        accepted_input_asset_proofs=input_proofs,
        recoverable=True,
    )
    runtime.target_run_authorities.agent_runtime.reserve_target_workspace(
        handle=handle,
        idempotency_key=f"{key_prefix}-workspace",
    )
    workspace_ref, workspace = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
        target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref,
        root_session_ref=handle.root_session_ref,
        attempt_ref=handle.execution_attempt_ref,
        fence_ref=handle.execution_fence_ref,
    )
    feed = DurableFeed(runtime._database)
    lifecycle = SQLiteTargetRootLifecycleAuthority(
        runtime._database, feed, runtime.target_run_authorities.agent_runtime
    )
    lifecycle.activate(
        launch_ref=launch_row.launch_ref,
        handle=handle,
        candidate=candidate_projection.candidate,
        formal_plan=formal_plan_projection.formal_plan,
        idempotency_key=f"{key_prefix}-activate",
    )
    memory = SQLiteTargetRootCompletionMemoryAuthority(
        runtime._database, feed, runtime.owners.research_memory, lifecycle
    )
    authority = rg.query_target_measurement_domain_authority(target.target_ref)
    assert authority is not None
    return lifecycle, memory, authority, handle, workspace_ref, workspace


# ---------------------------------------------------------------------------
# 1. Run-only, Failed Evaluation (metrics: {}), and Qualitative Evaluation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["run_only", "failed_eval"])
def test_failed_evaluation_and_run_only_commit_and_transition_parity(
    tmp_path: Path, mode: str
) -> None:
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path / mode
    )
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        checkpoints = [
            item.relative_path
            for item in _completion_handoff(workspace, evidence).artifacts
            if item.role == "checkpoint"
        ]
        document["metrics"] = {}
        document["formal_runs"] = [
            {
                "run_key": "primary",
                "status": "executed",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": checkpoints,
                "evaluations": (
                    []
                    if mode == "run_only"
                    else [
                        {
                            "attempt_key": "eval-failed",
                            "status": "failed",
                            "metrics": {},
                            "artifact_paths": [],
                        }
                    ]
                ),
            }
        ]
        path.write_text(canonical_json(document), encoding="utf-8")

        completed = _make_finalizer(runtime, lifecycle, memory, evidence).finalize(
            handle=handle, evidence=evidence
        )
        assert completed.status == "completed"
        assert completed.target_commit_ref is not None

        published = runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=completed.completion_ref,
            target_commit_ref=completed.target_commit_ref,
        )
        terminal = published.terminal
        assert terminal.metric_result_ref is None
        assert terminal.formal_measurement_accepted is False
        assert terminal.rg_formal_measurement_receipt is None
        if mode == "run_only":
            assert terminal.evaluation_ref is None
            assert terminal.evaluation_attempt_ref is None
            assert terminal.evaluation_attempt_input_binding is None
        else:
            assert terminal.evaluation_ref is not None
            assert terminal.evaluation_attempt_ref is not None
            assert terminal.evaluation_attempt_input_binding is not None

        graph = runtime.owners.research_graph
        transition = graph.query_target_root_commit_transition(handle.target_ref)
        assert transition is not None
        assert transition.canonical_terminal == terminal

        facts = graph.query_target_formal_results(handle.target_ref)
        assert len(facts) == 1
        assert facts[0]["metric_result"] is None
        if mode == "run_only":
            assert facts[0]["evaluation_attempt"] is None
        else:
            with runtime._database.read() as connection:
                expected_evaluation_ref = connection.execute(
                    text(
                        "SELECT evaluation_ref FROM rg_evaluations "
                        "WHERE variant_ref = :variant AND protocol_version_ref = :protocol"
                    ),
                    {
                        "variant": facts[0]["variant_run"]["variant_ref"],
                        "protocol": authority.identities.protocol_version_ref,
                    },
                ).scalar_one()
            assert terminal.evaluation_ref == expected_evaluation_ref
            assert facts[0]["evaluation_attempt"]["status"] == "failed"
            assert facts[0]["evaluation_attempt"]["evaluation_ref"] == expected_evaluation_ref
    finally:
        runtime.close()


def test_qualitative_evaluation_projects_summary_verdict_without_new_tables(
    tmp_path: Path,
) -> None:
    class _QualitativeBundleSkill(_CurrentBindingBundleSkill):
        def _target_plan(self, request):
            plan = super()._target_plan(request)
            for spec in plan["initial_strategy_update"]["candidates"]:
                spec["measurement_contract"]["protocol_version"]["required_metrics"] = []
            return plan

    qual_runtime = _current_bundle_runtime(tmp_path / "qual", bundle_skill=_QualitativeBundleSkill())
    ready = _ready_launch(qual_runtime)
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path, runtime=qual_runtime, ready=ready
    )
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        checkpoints = [
            item.relative_path
            for item in _completion_handoff(workspace, evidence).artifacts
            if item.role == "checkpoint"
        ]
        document["metrics"] = {}
        document["formal_runs"] = [
            {
                "run_key": "primary",
                "status": "executed",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": checkpoints,
                "evaluations": [
                    {
                        "attempt_key": "qual-check",
                        "status": "executed",
                        "metrics": {},
                        "artifact_paths": [],
                    }
                ],
            }
        ]
        path.write_text(canonical_json(document), encoding="utf-8")

        finalizer = _make_finalizer(runtime, lifecycle, memory, evidence)
        rejected = finalizer.finalize(handle=handle, evidence=evidence)
        assert rejected.status == "revision_required"
        assert rejected.pending_code == "target_root_commit_domain_invalid"
        assert "summary" in (rejected.rejection_feedback or "")

        document["formal_runs"][0]["evaluations"][0]["summary"] = (
            "Qualitative check confirms clean convergence and stable logs."
        )
        document["formal_runs"][0]["evaluations"][0]["verdict"] = "supported"
        path.write_text(canonical_json(document), encoding="utf-8")

        successor_evidence = _replace_completion_evidence(
            workspace,
            evidence,
            handoff=_completion_handoff(workspace, evidence),
            operation_ref="harness_target_root_qualitative_turn",
            operation_generation=evidence.operation_generation + 1,
            evidence_ref="harness_evidence_target_root_qualitative_turn",
            evidence_sequence=evidence.evidence_sequence + 10,
            observed_at=evidence.observed_at + 1.0,
        )
        accepted = _make_finalizer(runtime, lifecycle, memory, successor_evidence).finalize(
            handle=handle, evidence=successor_evidence
        )
        assert accepted.status == "completed", accepted
        assert accepted.target_commit_ref is not None

        graph = runtime.owners.research_graph
        facts = graph.query_target_formal_results(handle.target_ref)
        assert len(facts) == 1
        assert facts[0]["summary"] == "Qualitative check confirms clean convergence and stable logs."
        assert facts[0]["verdict"] == "supported"
        assert facts[0]["evaluation_attempt"]["summary"] == facts[0]["summary"]
        assert facts[0]["evaluation_attempt"]["verdict"] == "supported"
        assert facts[0]["metric_result"]["metrics"] == {}

        quest_ref = runtime.owners.agent_runtime.query_admitted_target_launch(
            handle.target_ref
        ).quest_ref
        handoff = graph.query_target_result_handoff(handle.target_ref, quest_ref=quest_ref)
        assert handoff["items"][0]["summary"] == facts[0]["summary"]
        assert handoff["items"][0]["verdict"] == "supported"

        by_ref = graph.query_formal_result_by_ref(
            facts[0]["metric_result_ref"], quest_ref=quest_ref
        )
        assert by_ref is not None
        assert by_ref["items"][0]["evaluation_attempt"]["summary"] == facts[0]["summary"]
        assert by_ref["items"][0]["evaluation_attempt"]["verdict"] == "supported"
        assert graph.query_target_root_commit_transition(handle.target_ref) is not None
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 2. A3 Bug Fixes, Singular "evaluation" Typo Guard, and Single-Key Reuse
# ---------------------------------------------------------------------------


def test_a3_formal_runs_null_skipped_run_key_and_singular_evaluation_guard() -> None:
    with pytest.raises(TargetContentIssue, match="target_formal_work_inventory_invalid"):
        root_work_items(
            payload={
                "measurement_ref": "m",
                "variant_run_ref": "run-1",
                "evaluation_attempt_ref": "attempt-1",
                "metric_result_ref": "metric-1",
            },
            identities={"variant_ref": "var-1", "evaluation_ref": "eval-1"},
            result_document={"formal_runs": None, "metrics": {"effect": 1.0}},
        )
    assert _unassessed_inventory({"formal_runs": None}) is None
    assert resolve_local_inputs({"formal_runs": None}, [], {"run_key": "r1"}) == ([], [])

    entries = [
        {
            "role": "implementation",
            "declared_relative_path": "implementation",
            "artifact_kind": "directory",
            "path": None,
            "tree_hash": "a" * 64,
            "selection_protocol": SELECTION_MANIFEST_SCHEMA,
        }
    ]
    implementation_binding(entries, declared_runs=None, run_key="r1")

    dup_doc = {
        "metrics": {},
        "formal_runs": [
            {"run_key": "shared", "status": "cancelled", "variant_ref": "var-skipped"},
            {
                "run_key": "shared",
                "status": "executed",
                "implementation_revision_ref": "wrong-rev",
                "evaluations": [],
            },
        ],
    }
    work = _declared_work(dup_doc)
    assert len(work) == 1 and work[0][0]["status"] == "executed"
    assert not has_variant_declaration(dup_doc, "shared")
    assert resolve_local_inputs(dup_doc, [], dup_doc["formal_runs"][1]) == ([], [])
    with pytest.raises(TargetContentIssue) as mismatch:
        implementation_binding(
            entries,
            asserted_revision="wrong-rev",
            declared_runs=dup_doc["formal_runs"],
            run_key="shared",
        )
    assert "$.formal_runs[1].implementation_revision_ref" in mismatch.value.feedback

    typo_doc = {
        "metrics": {},
        "formal_runs": [{"run_key": "r1", "evaluation": {"attempt_key": "a1", "metrics": {"m": 1}}}],
    }
    with pytest.raises(TargetContentIssue, match="target_formal_work_inventory_invalid") as typo_err:
        _declared_work(typo_doc)
    assert "singular key" in typo_err.value.feedback
    with pytest.raises(TargetContentIssue, match="target_formal_work_inventory_invalid"):
        _unassessed_inventory(typo_doc)


def test_a3_wrong_quest_variant_raises_target_content_issue_in_finalizer(tmp_path: Path) -> None:
    rt_b, lc_b, mem_b, _auth_b, handle_b, ws_b, ev_b = _root_finalizer_fixture(tmp_path / "quest-b")
    try:
        with rt_b._database.write() as conn_b:
            # Seed a separate foreign Quest row and foreign Variant in rt_b's DB.
            conn_b.execute(
                text(
                    "INSERT INTO rg_quests (quest_ref, initialization_id, draft_revision, draft_hash, "
                    "proposal_ref, proposal_hash, preview_ref, preview_hash, confirmation_ref, confirmation_hash, "
                    "goal_json, receipt_ref, receipt_hash, accepted_at) "
                    "SELECT 'quest-foreign', 'init-foreign', draft_revision, draft_hash, "
                    "proposal_ref, proposal_hash, preview_ref, preview_hash, confirmation_ref, confirmation_hash, "
                    "goal_json, 'rcpt-q-foreign', receipt_hash, accepted_at FROM rg_quests LIMIT 1"
                )
            )
            from meta_research.baseline_identity import resolve_baseline_method_identity
            from meta_research.owners.research_graph import _get_or_create_target_measurement_identity

            foreign_baseline, _ = resolve_baseline_method_identity(
                conn_b, forward=NEW_METHOD_FORWARD, quest_ref="quest-foreign", accepted_at=2.0
            )
            foreign_variant, _ = _get_or_create_target_measurement_identity(
                conn_b,
                table="rg_experiment_variants",
                ref_column="variant_ref",
                ref_prefix="variant",
                natural={"baseline_ref": foreign_baseline, "recipe_hash": canonical_hash(NEW_RECIPE)},
                immutable={"recipe_json": canonical_json(NEW_RECIPE)},
                insert_only={"accepted_at": 2.0},
            )
            with pytest.raises(TargetContentIssue, match="target_formal_variant_scope_invalid"):
                verify_formal_variant_scope(
                    conn_b, target_ref=handle_b.target_ref, variant_refs=[foreign_variant]
                )

        result_path = ws_b / "outputs/result.json"
        doc = json.loads(result_path.read_text(encoding="utf-8"))
        doc["formal_runs"][0]["variant_ref"] = foreign_variant
        result_path.write_text(canonical_json(doc), encoding="utf-8")

        rejected = _make_finalizer(rt_b, lc_b, mem_b, ev_b).finalize(handle=handle_b, evidence=ev_b)
        assert rejected.status == "revision_required"
        assert rejected.pending_code == "target_formal_variant_scope_invalid"
        assert foreign_variant in (rejected.rejection_feedback or "")
    finally:
        rt_b.close()


def _run_two_target_reuse_scenario(tmp_path: Path):
    """Run Target 1 (measured) and Target 2 (single-key evaluation_attempt_ref reuse)."""
    runtime = _two_independent_target_runtime(tmp_path)
    ready = _ready_launch(runtime)
    graph, target_a, run_b, dispatch_a, _launch_req_a = ready
    target_b = next(t for t in graph.targets if t.target_ref != target_a.target_ref)

    lc_a, mem_a, auth_a, handle_a, ws_ref_a, ws_a = _admit_target_in_graph(
        runtime, graph=graph, target=target_a, dispatch=dispatch_a, key_prefix="t-a"
    )
    (ws_a / "implementation" / "train.py").write_text("print('a')\n", encoding="utf-8")
    (ws_a / "outputs").mkdir()
    (ws_a / "logs").mkdir()
    (ws_a / "logs" / "train.log").write_text("run a\n", encoding="utf-8")
    (ws_a / "outputs" / "final.ckpt").write_bytes(b"ckpt-a")
    metrics = {k: 2.5 for k in auth_a.measurement_contract.protocol_version.required_metric_keys}
    doc_a = {
        "metrics": metrics,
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
                "run_key": "run-a",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": ["outputs/final.ckpt"],
                "evaluations": [{"attempt_key": "eval-a", "metrics": metrics, "artifact_paths": []}],
            }
        ],
        "retained_artifacts": [
            {"role": "checkpoint", "relative_path": "outputs/final.ckpt"},
            {"role": "log", "relative_path": "logs/train.log"},
        ],
    }
    (ws_a / "outputs/result.json").write_text(canonical_json(doc_a), encoding="utf-8")
    text_a = "Target A completed."
    from meta_research.owners.agent_runtime_harness import TargetRootCompletionEvidence

    ev_a = TargetRootCompletionEvidence(
        target_ref=handle_a.target_ref,
        target_run_ref=handle_a.target_run_ref,
        attempt_ref=handle_a.execution_attempt_ref,
        attempt_generation=1,
        root_session_ref=handle_a.root_session_ref,
        native_session_ref="native-a",
        fence_ref=handle_a.execution_fence_ref,
        operation_ref="op-a",
        operation_generation=1,
        evidence_ref="ev-a",
        evidence_sequence=10,
        workspace_ref=ws_ref_a,
        final_text=text_a,
        final_text_sha256=hashlib.sha256(text_a.encode()).hexdigest(),
        observed_at=1.0,
    )
    done_a = _make_finalizer(runtime, lc_a, mem_a, ev_a).finalize(handle=handle_a, evidence=ev_a)
    assert done_a.status == "completed", done_a
    runtime.owners.agent_runtime.publish_target_root_completion(
        target_ref=handle_a.target_ref,
        completion_ref=done_a.completion_ref,
        target_commit_ref=done_a.target_commit_ref,
    )
    facts_a = runtime.owners.research_graph.query_target_formal_results(handle_a.target_ref)
    attempt_a = facts_a[0]["evaluation_attempt_ref"]
    metric_a = facts_a[0]["metric_result_ref"]
    assert attempt_a and metric_a

    # Dispatch Target B in the same Bundle run & graph.
    runtime.owners.research_graph.accept_target_candidate_projection(
        target_ref=target_b.target_ref, idempotency_key="t-b-cand-proj-pre"
    )
    decisions_so_far = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(run_b.run_ref)
    inbox_b = runtime.bundle_stage._drain_bundle_inbox(run_b)
    dispatch_b = runtime.owners.agent_runtime.record_bundle_dispatch_decision(
        run_ref=run_b.run_ref,
        attempt_ref=run_b.attempt_ref,
        fence_ref=run_b.fence_ref,
        native_session_ref=run_b.native_session_ref or "bundle-primary-1",
        graph_ref=graph.graph_ref,
        generation=len(decisions_so_far) + 1,
        frontier=(_bundle_dispatch_target_projection(target_b),),
        action="dispatch",
        selected_target_refs=(target_b.target_ref,),
        rationale="Dispatch Target B to reuse Target A's evaluation.",
        state={
            "schema_ref": "meta-research/bundle-dispatch-state/v1",
            "target_commit_refs": [done_a.target_commit_ref],
            "running_targets": [],
            "blocked_targets": [],
        },
        inbox_checkpoint=inbox_b,
        idempotency_key="dispatch-target-b",
    )
    lc_b, mem_b, auth_b, handle_b, ws_ref_b, ws_b = _admit_target_in_graph(
        runtime, graph=graph, target=target_b, dispatch=dispatch_b, key_prefix="t-b"
    )
    (ws_b / "implementation" / "train.py").write_text("print('b')\n", encoding="utf-8")
    (ws_b / "outputs").mkdir()
    doc_b = {
        "metrics": metrics,
        "schema_ref": auth_b.measurement_contract.result_schema_ref,
        "formal_runs": [
            {
                "run_key": "reused-primary",
                "evaluations": [{"attempt_key": "reused-eval", "evaluation_attempt_ref": attempt_a}],
            }
        ],
        "retained_artifacts": [],
    }
    (ws_b / "outputs/result.json").write_text(canonical_json(doc_b), encoding="utf-8")
    text_b = "Target B reused Target A's evaluation."
    ev_b = TargetRootCompletionEvidence(
        target_ref=handle_b.target_ref,
        target_run_ref=handle_b.target_run_ref,
        attempt_ref=handle_b.execution_attempt_ref,
        attempt_generation=1,
        root_session_ref=handle_b.root_session_ref,
        native_session_ref="native-b",
        fence_ref=handle_b.execution_fence_ref,
        operation_ref="op-b",
        operation_generation=1,
        evidence_ref="ev-b",
        evidence_sequence=10,
        workspace_ref=ws_ref_b,
        final_text=text_b,
        final_text_sha256=hashlib.sha256(text_b.encode()).hexdigest(),
        observed_at=2.0,
    )
    done_b = _make_finalizer(runtime, lc_b, mem_b, ev_b).finalize(handle=handle_b, evidence=ev_b)
    assert done_b.status == "completed", done_b
    runtime.owners.agent_runtime.publish_target_root_completion(
        target_ref=handle_b.target_ref,
        completion_ref=done_b.completion_ref,
        target_commit_ref=done_b.target_commit_ref,
    )
    return runtime, graph, handle_a, handle_b, done_a, done_b, facts_a[0]


def test_single_key_evaluation_attempt_ref_reuse_hydrates_from_db(tmp_path: Path) -> None:
    runtime, _graph, _handle_a, handle_b, _done_a, _done_b, fact_a = _run_two_target_reuse_scenario(
        tmp_path
    )
    try:
        facts_b = runtime.owners.research_graph.query_target_formal_results(handle_b.target_ref)
        assert len(facts_b) == 1
        fact_b = facts_b[0]
        assert fact_b["variant_run_ref"] == fact_a["variant_run_ref"]
        assert fact_b["evaluation_attempt_ref"] == fact_a["evaluation_attempt_ref"]
        assert fact_b["metric_result_ref"] == fact_a["metric_result_ref"]
        assert fact_b["metric_result"]["metrics"] == fact_a["metric_result"]["metrics"]
        assert (
            runtime.owners.research_graph.query_target_root_commit_transition(handle_b.target_ref)
            is not None
        )
    finally:
        runtime.close()


def test_reused_qualitative_evaluation_attempt_reads_original_summary_and_verdict(
    tmp_path: Path,
) -> None:
    from meta_research.owners.agent_runtime_harness import TargetRootCompletionEvidence

    class _QualTwoTargetBundleSkill(_CurrentBindingBundleSkill):
        def _target_plan(self, request):
            briefs = request.plan_document["experiment_briefs"]
            first_key = briefs[0]["experiment_key"]
            cells = {
                brief["experiment_key"]: (f"cell-a:{brief['experiment_key']}", f"cell-b:{brief['experiment_key']}")
                for brief in briefs
            }
            plan = _formal_target_plan(
                request,
                cells_by_experiment=cells,
                candidates=(
                    ("target-alpha", first_key, cells[first_key][0], (), "normal"),
                    ("target-beta", first_key, cells[first_key][1], (), "normal"),
                ),
            )
            for spec in plan["initial_strategy_update"]["candidates"]:
                protocol = spec["measurement_contract"]["protocol_version"]
                protocol["required_metrics"] = []
                protocol["internal_part_keys"] = []
                protocol["aggregation"] = None
            return plan

    runtime = _current_bundle_runtime(tmp_path / "qual-reuse", bundle_skill=_QualTwoTargetBundleSkill())
    try:
        graph, target_a, run_b, dispatch_a, _launch_req_a = _ready_launch(runtime)
        target_b = next(t for t in graph.targets if t.target_ref != target_a.target_ref)

        lc_a, mem_a, auth_a, handle_a, ws_ref_a, ws_a = _admit_target_in_graph(
            runtime, graph=graph, target=target_a, dispatch=dispatch_a, key_prefix="qual-a"
        )
        (ws_a / "implementation" / "train.py").write_text("print('qual-a')\n", encoding="utf-8")
        (ws_a / "outputs").mkdir()
        (ws_a / "logs").mkdir()
        (ws_a / "logs" / "train.log").write_text("qual run a\n", encoding="utf-8")
        (ws_a / "outputs" / "final.ckpt").write_bytes(b"ckpt-qual-a")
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
                    "run_key": "qual-run-a",
                    "artifact_paths": ["logs/train.log"],
                    "checkpoint_paths": ["outputs/final.ckpt"],
                    "evaluations": [
                        {
                            "attempt_key": "qual-eval-a",
                            "metrics": {},
                            "summary": "Original qualitative evaluation confirms convergence.",
                            "verdict": "supported",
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
        (ws_a / "outputs/result.json").write_text(canonical_json(doc_a), encoding="utf-8")
        text_a = "Target A qualitative completed."
        ev_a = TargetRootCompletionEvidence(
            target_ref=handle_a.target_ref,
            target_run_ref=handle_a.target_run_ref,
            attempt_ref=handle_a.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_a.root_session_ref,
            native_session_ref="native-qual-a",
            fence_ref=handle_a.execution_fence_ref,
            operation_ref="op-qual-a",
            operation_generation=1,
            evidence_ref="ev-qual-a",
            evidence_sequence=10,
            workspace_ref=ws_ref_a,
            final_text=text_a,
            final_text_sha256=hashlib.sha256(text_a.encode()).hexdigest(),
            observed_at=1.0,
        )
        done_a = _make_finalizer(runtime, lc_a, mem_a, ev_a).finalize(handle=handle_a, evidence=ev_a)
        assert done_a.status == "completed", done_a
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_a.target_ref,
            completion_ref=done_a.completion_ref,
            target_commit_ref=done_a.target_commit_ref,
        )
        rg = runtime.owners.research_graph
        facts_a = rg.query_target_formal_results(handle_a.target_ref)
        attempt_a = facts_a[0]["evaluation_attempt_ref"]
        assert facts_a[0]["summary"] == "Original qualitative evaluation confirms convergence."
        assert facts_a[0]["verdict"] == "supported"

        rg.accept_target_candidate_projection(
            target_ref=target_b.target_ref, idempotency_key="qual-b-cand-proj"
        )
        decisions_so_far = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(run_b.run_ref)
        inbox_b = runtime.bundle_stage._drain_bundle_inbox(run_b)
        dispatch_b = runtime.owners.agent_runtime.record_bundle_dispatch_decision(
            run_ref=run_b.run_ref,
            attempt_ref=run_b.attempt_ref,
            fence_ref=run_b.fence_ref,
            native_session_ref=run_b.native_session_ref or "bundle-primary-1",
            graph_ref=graph.graph_ref,
            generation=len(decisions_so_far) + 1,
            frontier=(_bundle_dispatch_target_projection(target_b),),
            action="dispatch",
            selected_target_refs=(target_b.target_ref,),
            rationale="Dispatch Target B to reuse Target A's qualitative evaluation.",
            state={
                "schema_ref": "meta-research/bundle-dispatch-state/v1",
                "target_commit_refs": [done_a.target_commit_ref],
                "running_targets": [],
                "blocked_targets": [],
            },
            inbox_checkpoint=inbox_b,
            idempotency_key="dispatch-qual-b",
        )
        lc_b, mem_b, auth_b, handle_b, ws_ref_b, ws_b = _admit_target_in_graph(
            runtime, graph=graph, target=target_b, dispatch=dispatch_b, key_prefix="qual-b"
        )
        (ws_b / "implementation" / "train.py").write_text("print('qual-b')\n", encoding="utf-8")
        (ws_b / "outputs").mkdir()
        doc_b = {
            "metrics": {},
            "schema_ref": auth_b.measurement_contract.result_schema_ref,
            "formal_runs": [
                {
                    "run_key": "reused-qual-run",
                    "evaluations": [
                        {
                            "attempt_key": "reused-qual-eval",
                            "evaluation_attempt_ref": attempt_a,
                            "summary": "Conflicting summary from reusing target",
                            "verdict": "refuted",
                        }
                    ],
                }
            ],
            "retained_artifacts": [],
        }
        (ws_b / "outputs/result.json").write_text(canonical_json(doc_b), encoding="utf-8")
        text_b = "Target B reused qualitative evaluation."
        ev_b = TargetRootCompletionEvidence(
            target_ref=handle_b.target_ref,
            target_run_ref=handle_b.target_run_ref,
            attempt_ref=handle_b.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_b.root_session_ref,
            native_session_ref="native-qual-b",
            fence_ref=handle_b.execution_fence_ref,
            operation_ref="op-qual-b",
            operation_generation=1,
            evidence_ref="ev-qual-b",
            evidence_sequence=10,
            workspace_ref=ws_ref_b,
            final_text=text_b,
            final_text_sha256=hashlib.sha256(text_b.encode()).hexdigest(),
            observed_at=2.0,
        )
        done_b = _make_finalizer(runtime, lc_b, mem_b, ev_b).finalize(handle=handle_b, evidence=ev_b)
        assert done_b.status == "completed", done_b
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_b.target_ref,
            completion_ref=done_b.completion_ref,
            target_commit_ref=done_b.target_commit_ref,
        )

        facts_b = rg.query_target_formal_results(handle_b.target_ref)
        assert len(facts_b) == 1
        assert facts_b[0]["evaluation_attempt_ref"] == attempt_a
        assert facts_b[0]["summary"] == facts_a[0]["summary"]
        assert facts_b[0]["verdict"] == "supported"
        assert facts_b[0]["evaluation_attempt"]["summary"] == facts_a[0]["summary"]
        assert facts_b[0]["evaluation_attempt"]["verdict"] == "supported"

        handoff_b = rg.query_target_result_handoff(handle_b.target_ref, quest_ref=graph.quest_ref)
        assert handoff_b["items"][0]["summary"] == facts_a[0]["summary"]
        assert handoff_b["items"][0]["verdict"] == "supported"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3. Logical checkpoint_refs Dedup, B3 Multi-Commit, Plan Metric Dedup
# ---------------------------------------------------------------------------


def test_logical_manifest_checkpoint_refs_dedup_write_and_readback(tmp_path: Path) -> None:
    fake_manifest = SimpleNamespace(
        schema_ref=SELECTION_MANIFEST_SCHEMA,
        entries=[
            SimpleNamespace(
                as_dict=lambda: {
                    "role": "checkpoint",
                    "declared_relative_path": "outputs/ckpt_dir",
                    "asset_binding": {"version_ref": "ver-shared", "content_hash": "a" * 64},
                }
            ),
            SimpleNamespace(
                as_dict=lambda: {
                    "role": "checkpoint",
                    "declared_relative_path": "outputs/ckpt_unused",
                    "asset_binding": {"version_ref": "ver-physical-only", "content_hash": "b" * 64},
                }
            ),
        ],
        selections=(
            {
                "role": "checkpoint",
                "declared_relative_path": "outputs/ckpt_dir",
                "path": "step1",
                "asset_binding": {"version_ref": "ver-shared", "content_hash": "a" * 64},
            },
            {
                "role": "checkpoint",
                "declared_relative_path": "outputs/ckpt_dir",
                "path": "step2",
                "asset_binding": {"version_ref": "ver-shared", "content_hash": "a" * 64},
            },
            {
                "role": "checkpoint",
                "declared_relative_path": "outputs/ckpt_extra",
                "path": None,
                "asset_binding": {"version_ref": "ver-extra", "content_hash": "c" * 64},
            },
        ),
    )
    assert _manifest_checkpoint_version_refs(fake_manifest) == ("ver-shared", "ver-extra")

    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path
    )
    try:
        (workspace / "outputs/ckpt_a.pt").write_bytes(b"ckpt-bytes-a")
        (workspace / "outputs/ckpt_b.pt").write_bytes(b"ckpt-bytes-b")
        doc_path = workspace / "outputs/result.json"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        metrics = doc["metrics"]
        doc["formal_runs"] = [
            {
                "run_key": "primary",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": ["outputs/ckpt_a.pt", "outputs/ckpt_b.pt"],
                "evaluations": [{"attempt_key": "primary", "metrics": metrics, "artifact_paths": []}],
            }
        ]
        doc["retained_artifacts"] = [
            {"role": "checkpoint", "relative_path": "outputs/ckpt_a.pt"},
            {"role": "checkpoint", "relative_path": "outputs/ckpt_b.pt"},
            {"role": "log", "relative_path": "logs/train.log"},
        ]
        doc_path.write_text(canonical_json(doc), encoding="utf-8")
        ev2 = _replace_completion_evidence(
            workspace,
            evidence,
            handoff=_completion_handoff(workspace, evidence),
        )
        accepted = _make_finalizer(runtime, lifecycle, memory, ev2).finalize(handle=handle, evidence=ev2)
        assert accepted.status == "completed", accepted
        manifest = memory.query(accepted.manifest_ref)
        expected_ckpts = _manifest_checkpoint_version_refs(manifest)
        assert len(expected_ckpts) == 2
        with runtime._database.read() as connection:
            stored = json.loads(
                connection.execute(
                    text("SELECT checkpoint_refs_json FROM rg_target_root_measurements WHERE target_ref=:t"),
                    {"t": handle.target_ref},
                ).scalar_one()
            )
        assert stored == list(expected_ckpts)
        transition = runtime.owners.research_graph.query_target_root_commit_transition(handle.target_ref)
        assert transition is not None
        assert transition.canonical_terminal.checkpoint_artifact_refs == expected_ckpts
    finally:
        runtime.close()


def test_b3_formal_results_read_multi_commit_and_plan_assembly_metric_dedup(
    tmp_path: Path,
) -> None:
    runtime, graph, _handle_a, _handle_b, done_a, done_b, fact_a = _run_two_target_reuse_scenario(
        tmp_path
    )
    try:
        rg = runtime.owners.research_graph
        quest_ref = graph.quest_ref
        by_ref = rg.query_formal_result_by_ref(fact_a["metric_result_ref"], quest_ref=quest_ref)
        assert by_ref is not None
        assert by_ref["target_commit_refs"] == [done_a.target_commit_ref, done_b.target_commit_ref]
        assert by_ref["target_commit_ref"] == done_a.target_commit_ref
        assert len(by_ref["items"]) == 2
        assert [item["target_commit_ref"] for item in by_ref["items"]] == [
            done_a.target_commit_ref,
            done_b.target_commit_ref,
        ]

        for _ in range(4):
            _rev, catalog = rg.query_plan_evidence_catalog(
                quest_ref=quest_ref,
                target_commit_refs=(done_a.target_commit_ref, done_b.target_commit_ref),
                current_only=True,
            )
            if len(catalog) >= 2:
                break
            runtime.bundle_stage.process_once()
        else:
            raise AssertionError("BundleStage did not publish both TargetCommit evidences")
        by_tc = {item["target_commit_root_ref"]: item for item in catalog}
        ev_a = by_tc[done_a.target_commit_ref]["evidence_ref"]
        ev_b = by_tc[done_b.target_commit_ref]["evidence_ref"]
        assert ev_a != ev_b

        plan_input = {
            "selected_evidence_bindings": [{"evidence_ref": ev_a}, {"evidence_ref": ev_b}],
            "coverage": [
                {
                    "obligation_ref": "ob-1",
                    "evidence_uses": [
                        {"evidence_ref": ev_a, "role": "baseline_comparison"},
                        {"evidence_ref": ev_b, "role": "baseline_comparison"},
                    ],
                }
            ],
            "evidence_reuse_set": [
                {"evidence_ref": ev_a, "role": "baseline_comparison"},
                {"evidence_ref": ev_b, "role": "baseline_comparison"},
            ],
            "experiment_briefs": [
                {"experiment_key": "exp-1", "reuse_material_refs": [ev_a, ev_b]}
            ],
            "evidence_accounting": [
                {"evidence_ref": ev_a, "status": "adopted", "reason": "keep"},
                {"evidence_ref": ev_b, "status": "adopted", "reason": "dup"},
            ],
        }
        assembled = assemble_plan_selected_evidence_bindings(
            plan_input,
            frozen_catalog=catalog,
            research_graph=rg,
            quest_ref=quest_ref,
        )
        assert [b["evidence_ref"] for b in assembled["selected_evidence_bindings"]] == [ev_a]
        assert [u["evidence_ref"] for u in assembled["coverage"][0]["evidence_uses"]] == [ev_a]
        assert [u["evidence_ref"] for u in assembled["evidence_reuse_set"]] == [ev_a]
        assert assembled["experiment_briefs"][0]["reuse_material_refs"] == [ev_a]
        assert len(assembled["evidence_accounting"]) == 1
        assert assembled["evidence_accounting"][0]["evidence_ref"] == ev_a
        assert assembled["evidence_accounting"][0]["target_commit_ref"] == done_a.target_commit_ref
    finally:
        runtime.close()


def test_gateway_formal_results_read_attaches_readers_to_all_shared_run_items(
    tmp_path: Path,
) -> None:
    from meta_research.owners.agent_runtime_harness import TargetRootCompletionEvidence
    from test_root_workspace import _accepted as ws_accepted, _bundle_context, _call as ws_call, _channel

    runtime = _two_independent_target_runtime(tmp_path / "shared-run-gateway-readers")
    try:
        graph, target_a, run_b, dispatch_a, _launch_req_a = _ready_launch(runtime)
        target_b = next(t for t in graph.targets if t.target_ref != target_a.target_ref)

        lc_a, mem_a, auth_a, handle_a, ws_ref_a, ws_a = _admit_target_in_graph(
            runtime, graph=graph, target=target_a, dispatch=dispatch_a, key_prefix="sr-a"
        )
        (ws_a / "implementation" / "train.py").write_text("print('sr-a')\n", encoding="utf-8")
        (ws_a / "outputs").mkdir()
        (ws_a / "logs").mkdir()
        (ws_a / "logs" / "train.log").write_text("shared run log\n", encoding="utf-8")
        (ws_a / "outputs" / "final.ckpt").write_bytes(b"ckpt-sr-a")
        (ws_a / "outputs" / "eval_a.md").write_text("Evaluation A analysis report.", encoding="utf-8")
        metrics_a = {k: 1.25 for k in auth_a.measurement_contract.protocol_version.required_metric_keys}
        doc_a = {
            "metrics": metrics_a,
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
                    "run_key": "shared-run",
                    "artifact_paths": ["logs/train.log"],
                    "checkpoint_paths": ["outputs/final.ckpt"],
                    "evaluations": [
                        {
                            "attempt_key": "eval-a",
                            "metrics": metrics_a,
                            "artifact_paths": ["outputs/eval_a.md"],
                        }
                    ],
                }
            ],
            "retained_artifacts": [
                {"role": "checkpoint", "relative_path": "outputs/final.ckpt"},
                {"role": "log", "relative_path": "logs/train.log"},
                {"role": "analysis", "relative_path": "outputs/eval_a.md"},
            ],
        }
        (ws_a / "outputs/result.json").write_text(canonical_json(doc_a), encoding="utf-8")
        text_a = "Shared run Target A completed."
        ev_a = TargetRootCompletionEvidence(
            target_ref=handle_a.target_ref,
            target_run_ref=handle_a.target_run_ref,
            attempt_ref=handle_a.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_a.root_session_ref,
            native_session_ref="native-sr-a",
            fence_ref=handle_a.execution_fence_ref,
            operation_ref="op-sr-a",
            operation_generation=1,
            evidence_ref="ev-sr-a",
            evidence_sequence=10,
            workspace_ref=ws_ref_a,
            final_text=text_a,
            final_text_sha256=hashlib.sha256(text_a.encode()).hexdigest(),
            observed_at=1.0,
        )
        done_a = _make_finalizer(runtime, lc_a, mem_a, ev_a).finalize(handle=handle_a, evidence=ev_a)
        assert done_a.status == "completed", done_a
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_a.target_ref,
            completion_ref=done_a.completion_ref,
            target_commit_ref=done_a.target_commit_ref,
        )
        shared_run_ref = runtime.owners.research_graph.query_target_formal_results(
            handle_a.target_ref
        )[0]["variant_run_ref"]

        runtime.owners.research_graph.accept_target_candidate_projection(
            target_ref=target_b.target_ref, idempotency_key="sr-b-cand-proj"
        )
        decisions_so_far = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(run_b.run_ref)
        inbox_b = runtime.bundle_stage._drain_bundle_inbox(run_b)
        dispatch_b = runtime.owners.agent_runtime.record_bundle_dispatch_decision(
            run_ref=run_b.run_ref,
            attempt_ref=run_b.attempt_ref,
            fence_ref=run_b.fence_ref,
            native_session_ref=run_b.native_session_ref or "bundle-primary-1",
            graph_ref=graph.graph_ref,
            generation=len(decisions_so_far) + 1,
            frontier=(_bundle_dispatch_target_projection(target_b),),
            action="dispatch",
            selected_target_refs=(target_b.target_ref,),
            rationale="Dispatch Target B sharing Run R with a second evaluation and unique analysis file.",
            state={
                "schema_ref": "meta-research/bundle-dispatch-state/v1",
                "target_commit_refs": [done_a.target_commit_ref],
                "running_targets": [],
                "blocked_targets": [],
            },
            inbox_checkpoint=inbox_b,
            idempotency_key="dispatch-sr-b",
        )
        lc_b, mem_b, auth_b, handle_b, ws_ref_b, ws_b = _admit_target_in_graph(
            runtime, graph=graph, target=target_b, dispatch=dispatch_b, key_prefix="sr-b"
        )
        (ws_b / "implementation" / "train.py").write_text("print('sr-b')\n", encoding="utf-8")
        (ws_b / "outputs").mkdir()
        (ws_b / "outputs" / "eval_b.md").write_text("Unique Evaluation B analysis report.", encoding="utf-8")
        metrics_b = {k: 3.75 for k in auth_b.measurement_contract.protocol_version.required_metric_keys}
        doc_b = {
            "metrics": metrics_b,
            "schema_ref": auth_b.measurement_contract.result_schema_ref,
            "formal_runs": [
                {
                    "run_key": "shared-run-b",
                    "variant_run_ref": shared_run_ref,
                    "evaluations": [
                        {
                            "attempt_key": "eval-b",
                            "metrics": metrics_b,
                            "artifact_paths": ["outputs/eval_b.md"],
                        }
                    ],
                }
            ],
            "retained_artifacts": [
                {"role": "analysis", "relative_path": "outputs/eval_b.md"},
            ],
        }
        (ws_b / "outputs/result.json").write_text(canonical_json(doc_b), encoding="utf-8")
        text_b = "Shared run Target B second evaluation completed."
        ev_b = TargetRootCompletionEvidence(
            target_ref=handle_b.target_ref,
            target_run_ref=handle_b.target_run_ref,
            attempt_ref=handle_b.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle_b.root_session_ref,
            native_session_ref="native-sr-b",
            fence_ref=handle_b.execution_fence_ref,
            operation_ref="op-sr-b",
            operation_generation=1,
            evidence_ref="ev-sr-b",
            evidence_sequence=10,
            workspace_ref=ws_ref_b,
            final_text=text_b,
            final_text_sha256=hashlib.sha256(text_b.encode()).hexdigest(),
            observed_at=2.0,
        )
        done_b = _make_finalizer(runtime, lc_b, mem_b, ev_b).finalize(handle=handle_b, evidence=ev_b)
        assert done_b.status == "completed", done_b
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle_b.target_ref,
            completion_ref=done_b.completion_ref,
            target_commit_ref=done_b.target_commit_ref,
        )

        bundle_ctx = _bundle_context(runtime)
        channel = _channel(runtime, bundle_ctx)
        exact = ws_accepted(
            ws_call(
                runtime,
                channel,
                "research_graph.formal_results.read",
                ref=shared_run_ref,
            )
        )
        assert exact["status"] == "accepted"
        items = exact["result"]["items"]
        assert len(items) == 2
        assert all(
            entry["reader"]["operation_id"] == "research_memory.content.read"
            for row in items
            for entry in row["evaluation_artifacts"]
        )
        second_reader = items[1]["evaluation_artifacts"][0]["reader"]
        second_content = ws_accepted(
            ws_call(runtime, channel, second_reader["operation_id"], **second_reader["arguments"])
        )
        assert second_content["text"] == "Unique Evaluation B analysis report."
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 4. Target Real SemanticBarrier E2E -> Bundle realized / replan_required, CLI 0/1/2
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bundle_choice", ["replan_required", "realized"])
def test_target_real_semantic_barrier_to_bundle_replan_and_realized(
    tmp_path: Path, bundle_choice: str
) -> None:
    class _BarrierConsumerBundle(_BatchReplan):
        def propose_target_batch(self, request):
            self.batches.append(request)
            if bundle_choice == "replan_required":
                return super().propose_target_batch(request)
            return BundleTargetBatchResult(
                action="propose_targets",
                strategy_update={
                    "schema_ref": FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
                    "revision": request.base_generation + 2,
                    "candidates": [],
                    "requires_accepted_labels": [],
                    "strategy_complete": True,
                    "notes": "Accepted SemanticBarrier concludes the remaining obligations.",
                },
                replan_basis=None,
                rationale="Strategy is complete despite the Target semantic barrier.",
                native_session_ref=request.native_session_ref,
                adapter_kind="test_deterministic",
            )

    provider = _BarrierConsumerBundle()
    runtime = _current_bundle_runtime(tmp_path / bundle_choice, bundle_skill=provider)
    try:
        ready = _ready_launch(runtime)
        graph, target, bundle_run, dispatch, _launch_req = ready
        lifecycle, memory, _auth, handle, ws_ref, ws = _admit_target_in_graph(
            runtime, graph=graph, target=target, dispatch=dispatch, key_prefix="barrier"
        )
        (ws / "outputs").mkdir()
        (ws / "logs").mkdir()
        (ws / "logs" / "diag.log").write_text("diverged NaN loss\n", encoding="utf-8")
        barrier_doc = {
            "semantic_barrier": {
                "reason": "Frozen baseline diverges numerically under the required split.",
                "attempted_work": "Ran two diagnostic seeds with bounded learning rate.",
                "evidence_refs": ["logs/diag.log"],
                "required_changes": ["Adjust preprocessing normalization in next Plan."],
            },
            "retained_artifacts": [{"role": "log", "relative_path": "logs/diag.log"}],
        }
        (ws / "outputs/result.json").write_text(canonical_json(barrier_doc), encoding="utf-8")
        from meta_research.owners.agent_runtime_harness import TargetRootCompletionEvidence

        final_text = "Stopped at semantic barrier."
        evidence = TargetRootCompletionEvidence(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            attempt_ref=handle.execution_attempt_ref,
            attempt_generation=1,
            root_session_ref=handle.root_session_ref,
            native_session_ref="native-barrier",
            fence_ref=handle.execution_fence_ref,
            operation_ref="op-barrier",
            operation_generation=1,
            evidence_ref="ev-barrier",
            evidence_sequence=10,
            workspace_ref=ws_ref,
            final_text=final_text,
            final_text_sha256=hashlib.sha256(final_text.encode()).hexdigest(),
            observed_at=1.0,
        )
        finalized = _make_finalizer(runtime, lifecycle, memory, evidence).finalize(
            handle=handle, evidence=evidence
        )
        assert finalized.status == "semantic_barrier"
        assert finalized.target_commit_ref is None
        assert finalized.manifest_ref is not None

        handoff = runtime.owners.agent_runtime.publish_target_root_semantic_barrier(
            target_ref=handle.target_ref,
            completion_ref=finalized.completion_ref,
            manifest_ref=finalized.manifest_ref,
        )
        assert handoff.terminal.asset_manifest_ref == finalized.manifest_ref
        assert lifecycle.query(handle.target_ref).status == "completed"

        for _ in range(16):
            runtime.bundle_stage.process_once()
            if runtime.owners.advancement_engine.query_bundle_stage_commit(bundle_run.request_ref) is not None:
                break
        report = runtime.owners.agent_runtime.query_bundle_run_report(bundle_run.run_ref)
        assert report is not None
        assert report.report.disposition == bundle_choice
        assert runtime.owners.advancement_engine.query_bundle_stage_commit(bundle_run.request_ref) is not None
    finally:
        runtime.close()


def test_target_check_result_cli_exit_codes_0_1_2_and_manifest_argv(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from test_target_root_runtime import SOURCE_SPEC_HASH, _measurement_authority
    from test_target_run_owner import _records

    _cand, _plan, handle, _pre, request = _records()
    launch = SimpleNamespace(graph_ref="graph-a", stage_request_ref="sr:target", request=request)
    authority = _measurement_authority(handle.target_ref, launch)
    authority.identities = SimpleNamespace(protocol_version_ref="protocol-a", evaluation_ref="eval-a")
    authority.measurement_contract = replace(
        authority.measurement_contract,
        protocol_version=replace(
            authority.measurement_contract.protocol_version,
            required_metrics=(),
        ),
    )
    ctx = target_execution_context(
        authority=authority,
        target_ref=handle.target_ref,
        graph_ref=launch.graph_ref,
        target_spec_hash=SOURCE_SPEC_HASH,
        workspace_directory=tmp_path,
    )
    assert "read_frozen_manifest_argv" in ctx
    assert str(tmp_path / "inputs" / "manifest.json") in ctx["read_frozen_manifest_argv"]
    argv = ctx["result_draft_check"]["argv"][3:]
    protocol_cfg = json.loads(argv[-1])
    assert protocol_cfg["evaluation_ref"] == authority.identities.evaluation_ref

    monkeypatch.chdir(tmp_path)
    # Exit 2: unreadable / missing result.json
    assert check_result_main(argv) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "draft_unreadable"

    (tmp_path / "implementation").mkdir(exist_ok=True)
    draft = tmp_path / "outputs/result.json"
    draft.parent.mkdir()
    base_attr = {
        "baseline_forward_contract": {
            "method_key": "test/cli-exit-codes",
            "method_version": "1",
            "method_contract": {"scope": "unit-test"},
        },
        "variant_recipe": {"variant": "primary"},
    }

    # Exit 0: semantic_barrier
    draft.write_text(
        canonical_json({"semantic_barrier": {"reason": "r", "attempted_work": "a"}}),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "semantic_barrier"

    # Exit 0: qualitative evaluation with summary
    draft.write_text(
        canonical_json(
            {
                **base_attr,
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [{"attempt_key": "a1", "metrics": {}, "summary": "Good qual"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "keys_match"

    # Exit 0: failed evaluation with metrics: {}
    draft.write_text(
        canonical_json(
            {
                **base_attr,
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [{"attempt_key": "a1", "status": "failed", "metrics": {}}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "no_completed_assessment"

    # Exit 0: run-only without evaluations
    draft.write_text(
        canonical_json({**base_attr, "formal_runs": [{"run_key": "r1", "evaluations": []}]}),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "no_completed_assessment"

    # Exit 1: metric key mismatch
    draft.write_text(
        canonical_json(
            {
                **base_attr,
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [{"attempt_key": "a1", "metrics": {"wrong_key": 1.0}}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "metric_key_mismatch"

    # Exit 1: empty metrics: {} without summary or artifact
    draft.write_text(
        canonical_json(
            {
                **base_attr,
                "formal_runs": [
                    {"run_key": "r1", "evaluations": [{"attempt_key": "a1", "metrics": {}}]}
                ],
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 1
    out_missing_report = json.loads(capsys.readouterr().out)
    assert out_missing_report["status"] == "declaration_invalid"
    assert out_missing_report["code"] == "target_formal_evaluation_report_required"

    # Exit 1: singular "evaluation" typo
    draft.write_text(
        canonical_json(
            {**base_attr, "formal_runs": [{"run_key": "r1", "evaluation": {"attempt_key": "a1", "metrics": {"effect": 1.0}}}]}
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "declaration_invalid"

    # Exit 2: external evaluation_ref differing from frozen evaluation_ref
    draft.write_text(
        canonical_json(
            {
                **base_attr,
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [
                            {
                                "attempt_key": "a1",
                                "evaluation_ref": "external-eval-other",
                                "metrics": {"other_metric": 1.0},
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 2
    ext_out = json.loads(capsys.readouterr().out)
    assert ext_out["status"] == "requires_owner_verification"
    assert ext_out["reason"] == "unverified_external_protocol"

    # Exit 2: external evaluation_ref WITH historical evaluation_attempt_ref must still require Owner verification
    draft.write_text(
        canonical_json(
            {
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [
                            {
                                "attempt_key": "a1",
                                "evaluation_ref": "external-eval-other",
                                "evaluation_attempt_ref": "attempt:hist-1",
                                "metrics": {"other_metric": 1.0},
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 2
    ext_reused_out = json.loads(capsys.readouterr().out)
    assert ext_reused_out["status"] == "requires_owner_verification"
    assert ext_reused_out["reason"] == "unverified_external_protocol"

    # Exit 1: reused historical attempt with invalid metric value (exceeding depth limit) fails locally
    deep_value: object = 1
    for _ in range(70):
        deep_value = [deep_value]
    draft.write_text(
        canonical_json(
            {
                "formal_runs": [
                    {
                        "run_key": "r1",
                        "evaluations": [
                            {
                                "attempt_key": "a1",
                                "evaluation_ref": "external-eval-other",
                                "evaluation_attempt_ref": "attempt:hist-1",
                                "metrics": {"other_metric": deep_value},
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert check_result_main(argv) == 1
    assert json.loads(capsys.readouterr().out)["status"] in {
        "declaration_invalid",
        "metric_value_invalid",
    }


# ---------------------------------------------------------------------------
# 5. P0-4 completion_committed Lock, HC Rejection Epoch+1, acknowledge_pending_guidance
# ---------------------------------------------------------------------------


def _web_client(runtime):
    base_url = "http://127.0.0.1:8999"
    client = TestClient(create_app(runtime, base_url=base_url, control_key="control-secret"), base_url=base_url)
    boot = client.post(
        "/auth/bootstrap",
        headers={"Origin": base_url},
        json={"token": runtime.authentication.issue_bootstrap_token()},
    )
    assert boot.status_code == 200, boot.text
    client.headers.update({"Origin": base_url, "X-CSRF-Token": boot.json()["csrf_token"]})
    return client


def test_p04_completion_committed_lock_and_stale_epoch_mutual_exclusion(tmp_path: Path) -> None:
    runtime = _completion_runtime(tmp_path / "committed-lock")
    try:
        quest, _accepted, decision, binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        started = runtime.quest_completion.start(
            source_outcome_ref=str(decision.outcome_ref),
            candidate_completion_ref=str(binding["transition_ref"]),
            idempotency_key="p04-start",
        )
        assert runtime.quest_completion.process_once()
        preview = runtime.quest_completion.query_current()["human_confirmation"]["preview"]
        runtime.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview["ref"]),
            preview_hash=str(preview["hash"]),
            decision="confirmed",
            idempotency_key="p04-confirm",
        )
        assert runtime.quest_completion.process_once()
        assert runtime.quest_completion.query_current()["status"] == "domain_accepted"

        # Now RG is completion_committed; AE goal reassessment MUST fail closed.
        goal_rev = runtime.owners.research_graph.query_current_quest_goal_revision(quest_ref)
        with pytest.raises(OwnerConflict, match="quest_completion_already_committed"):
            runtime.owners.advancement_engine.ensure_goal_reasoning_reassessment(
                quest_ref=quest_ref,
                goal_revision_ref=str(goal_rev["goal_revision_ref"]),
                idempotency_key="late-goal-reassess",
            )
    finally:
        runtime.close()

    # Verify RG accept_quest_completion also fails closed if AE foreground epoch already advanced.
    rt_stale = _completion_runtime(tmp_path / "stale-epoch")
    try:
        quest_s, _acc_s, dec_s, bind_s = _accepted_candidate(rt_stale)
        quest_ref_s = str(quest_s["quest_ref"])
        started_s = rt_stale.quest_completion.start(
            source_outcome_ref=str(dec_s.outcome_ref),
            candidate_completion_ref=str(bind_s["transition_ref"]),
            idempotency_key="stale-start",
        )
        assert rt_stale.quest_completion.process_once()
        preview_s = rt_stale.quest_completion.query_current()["human_confirmation"]["preview"]
        confirmed_s = rt_stale.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview_s["ref"]),
            preview_hash=str(preview_s["hash"]),
            decision="confirmed",
            idempotency_key="stale-confirm",
        )
        with rt_stale._database.write() as conn:
            conn.execute(
                text("UPDATE ae_foreground_heads SET epoch = epoch + 1 WHERE quest_ref = :q"),
                {"q": quest_ref_s},
            )
        with pytest.raises(OwnerConflict, match="quest_completion_foreground_stale"):
            rt_stale.owners.research_graph.accept_quest_completion(
                context_ref=str(started_s["context_ref"]),
                source_outcome_ref=str(dec_s.outcome_ref),
                candidate_completion_ref=str(bind_s["transition_ref"]),
                candidate_completion_hash=str(bind_s["transition_hash"]),
                goal_revision=dict(started_s["goal_revision"]),
                human_confirmation=dict(confirmed_s),
                idempotency_key="stale-rg-accept",
            )
    finally:
        rt_stale.close()


def test_hc_rejection_advances_reasoning_epoch_and_propagates_reason(tmp_path: Path) -> None:
    runtime = _completion_runtime(tmp_path / "hc-rejection-epoch")
    try:
        quest, accepted, decision, binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        old_epoch = int(accepted["stage_run_request"]["epoch"])
        started = runtime.quest_completion.start(
            source_outcome_ref=str(decision.outcome_ref),
            candidate_completion_ref=str(binding["transition_ref"]),
            idempotency_key="hc-reject-start",
        )
        assert runtime.quest_completion.process_once()
        preview = runtime.quest_completion.query_current()["human_confirmation"]["preview"]

        client = _web_client(runtime)
        resp = client.post(
            f"/api/v1/quest-completions/{started['context_ref']}/decision",
            headers={"Idempotency-Key": "hc-reject-decision"},
            json={
                "preview_ref": preview["ref"],
                "preview_hash": preview["hash"],
                "decision": "rejected",
                "reason": "Add ablation on dataset B.",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["human_confirmation"]["decision"]["reason"] == "Add ablation on dataset B."

        assert runtime.quest_completion.process_once()
        assert runtime.quest_completion.query_current()["domain_acceptance"] == {
            "status": "not_attempted"
        }
        fg = runtime.owners.advancement_engine.query_foreground(quest_ref)
        assert fg is not None
        assert fg["stage"] == "reasoning"
        assert fg["cycle_ref"] == accepted["stage_run_request"]["cycle_ref"]
        assert int(fg["epoch"]) == old_epoch + 1
        assert fg["status"] == "active"

        # Rejected confirmation can never be accepted as domain completion in RG.
        with pytest.raises(OwnerConflict, match="quest_completion_confirmation_invalid"):
            runtime.owners.research_graph.accept_quest_completion(
                context_ref=str(started["context_ref"]),
                source_outcome_ref=str(decision.outcome_ref),
                candidate_completion_ref=str(binding["transition_ref"]),
                candidate_completion_hash=str(binding["transition_hash"]),
                goal_revision=dict(started["goal_revision"]),
                human_confirmation=body["human_confirmation"]["decision"],
                idempotency_key="rejected-rg-accept",
            )

        # Drive Reasoning worker to admit new run & inspect predecessor_completion_rejection.
        for _ in range(4):
            runtime.reasoning_stage.process_once()
            current = runtime.reasoning_stage.query_current()
            if current["run"] is not None and int(current["stage_run_request"]["epoch"]) == old_epoch + 1:
                break
        req_obj = runtime.owners.advancement_engine.query_reasoning_stage_request(str(fg["cycle_ref"]))
        run_obj = runtime.owners.agent_runtime.query_reasoning_stage_run(req_obj.request_ref)
        assert run_obj is not None
        skill_req = runtime.reasoning_stage._skill_request(req_obj, run_obj)
        assert skill_req.predecessor_completion_rejection is not None
        assert skill_req.predecessor_completion_rejection["reason"] == "Add ablation on dataset B."
        assert skill_req.predecessor_completion_rejection["rejected_foreground_epoch"] == old_epoch
        assert skill_req.predecessor_completion_rejection["candidate_completion_ref"] == str(
            binding["transition_ref"]
        )
    finally:
        runtime.close()


def test_acknowledge_pending_guidance_via_web_and_rg_gate(tmp_path: Path) -> None:
    # Part 1: Without acknowledge_pending_guidance, RG rejects with quest_completion_goal_alignment_pending.
    rt1 = _completion_runtime(tmp_path / "ack-negative")
    try:
        quest1, _acc1, dec1, bind1 = _accepted_candidate(rt1)
        quest_ref1 = str(quest1["quest_ref"])
        started1 = rt1.quest_completion.start(
            source_outcome_ref=str(dec1.outcome_ref),
            candidate_completion_ref=str(bind1["transition_ref"]),
            idempotency_key="ack-neg-start",
        )
        assert rt1.quest_completion.process_once()
        preview1 = rt1.quest_completion.query_current()["human_confirmation"]["preview"]
        rt1.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref1,
            original_text="New strong guidance during approval.",
            strength=5,
            idempotency_key="pending-guide-neg",
        )
        client1 = _web_client(rt1)
        bad_web = client1.post(
            f"/api/v1/quest-completions/{started1['context_ref']}/decision",
            headers={"Idempotency-Key": "ack-neg-reject"},
            json={
                "preview_ref": preview1["ref"],
                "preview_hash": preview1["hash"],
                "decision": "rejected",
                "acknowledge_pending_guidance": True,
            },
        )
        assert bad_web.status_code == 422

        rt1.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview1["ref"]),
            preview_hash=str(preview1["hash"]),
            decision="confirmed",
            acknowledge_pending_guidance=False,
            idempotency_key="ack-neg-confirm",
        )
        assert not rt1.quest_completion.process_once()
        assert rt1.quest_completion.query_current()["status"] == "human_confirmed"
        assert rt1.quest_completion.transient_error == "quest_completion_goal_alignment_pending"
    finally:
        rt1.close()

    # Part 2: With acknowledge_pending_guidance=True via Web, RG commits and Quest ends cleanly.
    rt2 = _completion_runtime(tmp_path / "ack-positive")
    try:
        quest2, _acc2, dec2, bind2 = _accepted_candidate(rt2)
        quest_ref2 = str(quest2["quest_ref"])
        started2 = rt2.quest_completion.start(
            source_outcome_ref=str(dec2.outcome_ref),
            candidate_completion_ref=str(bind2["transition_ref"]),
            idempotency_key="ack-pos-start",
        )
        assert rt2.quest_completion.process_once()
        preview2 = rt2.quest_completion.query_current()["human_confirmation"]["preview"]
        rt2.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref2,
            original_text="New strong guidance acknowledged by human.",
            strength=5,
            idempotency_key="pending-guide-pos",
        )
        client2 = _web_client(rt2)
        ok_web = client2.post(
            f"/api/v1/quest-completions/{started2['context_ref']}/decision",
            headers={"Idempotency-Key": "ack-pos-confirm"},
            json={
                "preview_ref": preview2["ref"],
                "preview_hash": preview2["hash"],
                "decision": "confirmed",
                "acknowledge_pending_guidance": True,
            },
        )
        assert ok_web.status_code == 200, ok_web.text
        assert ok_web.json()["human_confirmation"]["decision"]["acknowledge_pending_guidance"] is True

        assert rt2.quest_completion.process_once()
        assert rt2.quest_completion.query_current()["status"] == "domain_accepted"
        _finish_reasoning_stage(rt2)
        assert rt2.quest_completion.process_once()
        assert rt2.quest_completion.query_current()["status"] == "ended"
    finally:
        rt2.close()


# ---------------------------------------------------------------------------
# 6. B2 Delta quest_goal.evolve, constraint_ref/revision Supersession, Display States
# ---------------------------------------------------------------------------


def _setup_goal_evolve_target_runtime(tmp_path: Path):
    runtime = _current_bundle_runtime(tmp_path)
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    target, candidate, formal_plan, admission, handle = _admit_independent_target_root(runtime)
    launch = runtime.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
    runtime.target_root_lifecycle.activate(
        launch_ref=launch.launch_ref,
        handle=handle,
        candidate=candidate,
        formal_plan=formal_plan,
        idempotency_key="activate-b2-target",
    )
    return runtime, launch.quest_ref, target, admission, handle


def test_b2_delta_evolution_submission_preserves_conditions_and_unmentioned_work(
    tmp_path: Path,
) -> None:
    runtime, quest_ref, _target, admission, _handle = _setup_goal_evolve_target_runtime(
        tmp_path / "b2-delta"
    )
    try:
        g1 = _submit(runtime, quest_ref, key="g1", strength=5)
        g2 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Keep runtime metrics clean too.",
            strength=5,
            idempotency_key="g2",
        )
        adapter = runtime.harnesses._adapters["codex"]
        orig_invoke = adapter.invoke
        step = {"n": 0}

        def run_delta(invocation):
            if invocation.root_kind != "target":
                return orig_invoke(invocation)
            inbox = _tool(runtime, invocation.mcp_token, "human_guidance.read")
            d_by_c = {d["constraint_ref"]: d for d in inbox["deliveries"]}
            cut = _tool(runtime, invocation.mcp_token, "research_graph.quest_goal.read")[
                "operation_basis"
            ]
            if step["n"] == 0:
                step["n"] = 1
                d1 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g1["constraint_ref"]]["delivery_ref"],
                    effect_id="read-g1",
                )
                sub1 = {
                    "expected_revision": cut["goal"]["goal_revision_ref"],
                    "cause": {"kind": "human_guidance", "delivery_ref": d1["delivery_ref"]},
                    "replacement": {
                        "goal": "Goal v1 with C1.",
                        "completion_criteria": "Criteria v1.",
                    },
                    "criteria_review": "Add C1.",
                    "judgment": d1["original_text"],
                    "conditions": {
                        "assessments": [],
                        "newly_identified": [
                            {
                                "delivery_ref": d1["delivery_ref"],
                                "start": 0,
                                "end": len(d1["original_text"]),
                                "text": d1["original_text"],
                                "meaning": "Audit condition C1.",
                            }
                        ],
                    },
                    "arrangements": {"decisions": []},
                    "following_direction": "Proceed with C1.",
                }
                assert isinstance(parse_evolution_submission(sub1), EvolutionSubmission)
                _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="evolve-delta-1",
                    decision=sub1,
                )
            else:
                step["n"] = 2
                d2 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g2["constraint_ref"]]["delivery_ref"],
                    effect_id="read-g2",
                )
                sub2 = {
                    "expected_revision": cut["goal"]["goal_revision_ref"],
                    "cause": {"kind": "human_guidance", "delivery_ref": d2["delivery_ref"]},
                    "replacement": {
                        "goal": "Goal v2 delta.",
                        "completion_criteria": "Criteria v2.",
                    },
                    "criteria_review": "Add C2 while omitting C1 and work_ref.",
                    "judgment": d2["original_text"],
                    "conditions": {
                        "assessments": [],
                        "newly_identified": [
                            {
                                "delivery_ref": d2["delivery_ref"],
                                "start": 0,
                                "end": len(d2["original_text"]),
                                "text": d2["original_text"],
                                "meaning": "Metric condition C2.",
                            }
                        ],
                    },
                    "following_direction": "Proceed with C1 and C2.",
                }
                _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="evolve-delta-2",
                    decision=sub2,
                )
            ev = orig_invoke(invocation)
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return ev

        adapter.invoke = run_delta
        assert runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref, prompt="Turn 1", mcp_base_url="http://127.0.0.1:8999"
        ).status == "executed"
        assert runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref, prompt="Turn 2", mcp_base_url="http://127.0.0.1:8999"
        ).status == "executed"

        view = runtime.owners.research_graph.query_quest_goal_view(quest_ref)
        assert len(view["conditions"]["enduring"]) == 2
        assert {c["meaning"] for c in view["conditions"]["enduring"]} == {
            "Audit condition C1.",
            "Metric condition C2.",
        }
        assert any(
            item["revision_ref"] == view["current"]["goal_revision_ref"]
            and item["decision"]["kind"] == "continue"
            and item["decision"]["work"]["target_ref"] == _target.target_ref
            for item in view["work"]["intents"]
        )
        history = runtime.owners.research_graph.query_quest_goal_history(quest_ref)
        assert len(history["items"]) == 3
        latest = history["items"][-1]
        assert any(a["disposition"] == "preserved" for a in latest["conditions_review"]["assessments"])
    finally:
        runtime.close()


def test_b2_constraint_ref_revision_supersession_blocks_redelivery_and_older_constraint(
    tmp_path: Path,
) -> None:
    runtime, quest_ref, _target, admission, _handle = _setup_goal_evolve_target_runtime(
        tmp_path / "b2-supersession"
    )
    try:
        # Older guidance G0 submitted BEFORE G1, G2 submitted AFTER G1.
        g0 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Older guidance G0.",
            strength=5,
            idempotency_key="g0-older",
        )
        g1 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Baseline condition G1.",
            strength=5,
            idempotency_key="g1-base",
        )
        g2 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Newer superseding G2.",
            strength=5,
            idempotency_key="g2-newer",
        )
        with runtime._database.write() as conn:
            conn.execute(
                text("UPDATE hc_soft_constraints SET created_at = 10.0 WHERE constraint_ref = :c"),
                {"c": g0["constraint_ref"]},
            )
            conn.execute(
                text("UPDATE hc_soft_constraints SET created_at = 20.0 WHERE constraint_ref = :c"),
                {"c": g1["constraint_ref"]},
            )
            conn.execute(
                text("UPDATE hc_soft_constraints SET created_at = 30.0 WHERE constraint_ref = :c"),
                {"c": g2["constraint_ref"]},
            )

        adapter = runtime.harnesses._adapters["codex"]
        orig_invoke = adapter.invoke
        captured: dict[str, object] = {}
        turn = {"n": 0}

        def exercise_supersession(invocation):
            if invocation.root_kind != "target":
                return orig_invoke(invocation)
            inbox = _tool(runtime, invocation.mcp_token, "human_guidance.read")
            d_by_c = {d["constraint_ref"]: d for d in inbox["deliveries"]}
            if turn["n"] == 0:
                turn["n"] = 1
                d1 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g1["constraint_ref"]]["delivery_ref"],
                    effect_id="read-d1-t1",
                )
                cut0 = _tool(runtime, invocation.mcp_token, "research_graph.quest_goal.read")[
                    "operation_basis"
                ]
                _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="create-c1",
                    decision={
                        "expected_revision": cut0["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": d1["delivery_ref"]},
                        "replacement": {"goal": "Goal C1.", "completion_criteria": "Crit C1."},
                        "criteria_review": "Add C1.",
                        "judgment": d1["original_text"],
                        "conditions": {
                            "assessments": [],
                            "newly_identified": [
                                {
                                    "delivery_ref": d1["delivery_ref"],
                                    "start": 0,
                                    "end": len(d1["original_text"]),
                                    "text": d1["original_text"],
                                    "meaning": "Condition C1",
                                }
                            ],
                        },
                        "following_direction": "Continue.",
                    },
                )
                view1 = _tool(runtime, invocation.mcp_token, "research_graph.quest_goal.read")
                captured["c1_ref"] = view1["conditions"]["enduring"][0]["condition_ref"]
                captured["d1_t1"] = d1
            else:
                turn["n"] = 2
                # Real second-turn deliveries create genuine hc_guidance_snapshots + hc_guidance_deliveries rows.
                captured["d0_t2"] = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g0["constraint_ref"]]["delivery_ref"],
                    effect_id="read-d0-t2",
                )
                captured["d1_t2"] = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g1["constraint_ref"]]["delivery_ref"],
                    effect_id="read-d1-t2",
                )
                captured["d2_t2"] = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g2["constraint_ref"]]["delivery_ref"],
                    effect_id="read-d2-t2",
                )
                captured["turn2_op_ref"] = invocation.provider_operation_ref
                captured["cut1"] = _tool(
                    runtime, invocation.mcp_token, "research_graph.quest_goal.read"
                )["operation_basis"]
            ev = orig_invoke(invocation)
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return ev

        adapter.invoke = exercise_supersession
        assert runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref, prompt="Setup C1", mcp_base_url="http://127.0.0.1:8999"
        ).status == "executed"
        assert runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref, prompt="Read turn 2 deliveries", mcp_base_url="http://127.0.0.1:8999"
        ).status == "executed"

        redelivery_ref = captured["d1_t2"]["delivery_ref"]
        assert redelivery_ref != captured["d1_t1"]["delivery_ref"]

        rg = runtime.owners.research_graph
        from meta_research.quest_goal import ResearchRoot

        research_author = ResearchRoot(
            kind="target",
            run_ref=admission.run.run_ref,
            attempt_ref=admission.run.attempt_ref,
            root_session_ref=admission.run.root_session_ref,
            fence_ref=admission.run.fence_ref,
            runtime_binding_hash=admission.run.capability_binding_hash,
            operation_ref=str(captured["turn2_op_ref"]),
        )
        cut1 = captured["cut1"]

        # 1. Re-delivery of the same constraint/revision CANNOT supersede C1.
        with pytest.raises(OwnerConflict, match="goal_condition_supersession_invalid"):
            rg.evolve_quest_goal(
                author=research_author,
                quest_ref=quest_ref,
                direction_cut=cut1,
                effect_id="reject-redelivery",
                decision=parse_evolution_submission(
                    {
                        "expected_revision": cut1["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": redelivery_ref},
                        "replacement": {"goal": "G", "completion_criteria": "C"},
                        "criteria_review": "R",
                        "judgment": "J",
                        "conditions": {
                            "assessments": [
                                {
                                    "condition_ref": captured["c1_ref"],
                                    "disposition": "human_superseded",
                                    "superseding_delivery_ref": redelivery_ref,
                                    "explanation": "Should fail",
                                }
                            ]
                        },
                        "following_direction": "F",
                    }
                ),
            )

        # 2. Older constraint G0 (even with newer Turn-2 delivery created_at) CANNOT supersede C1.
        with pytest.raises(OwnerConflict, match="goal_condition_supersession_invalid"):
            rg.evolve_quest_goal(
                author=research_author,
                quest_ref=quest_ref,
                direction_cut=cut1,
                effect_id="reject-older-constraint",
                decision=parse_evolution_submission(
                    {
                        "expected_revision": cut1["goal"]["goal_revision_ref"],
                        "cause": {
                            "kind": "human_guidance",
                            "delivery_ref": captured["d0_t2"]["delivery_ref"],
                        },
                        "replacement": {"goal": "G", "completion_criteria": "C"},
                        "criteria_review": "R",
                        "judgment": "J",
                        "conditions": {
                            "assessments": [
                                {
                                    "condition_ref": captured["c1_ref"],
                                    "disposition": "human_superseded",
                                    "superseding_delivery_ref": captured["d0_t2"]["delivery_ref"],
                                    "explanation": "Should fail",
                                }
                            ]
                        },
                        "following_direction": "F",
                    }
                ),
            )

        # 3. Re-delivering G1 into newly_identified triggers goal_condition_duplicate (keyed by guide_ref, not delivery_ref).
        with pytest.raises(OwnerConflict, match="goal_condition_duplicate"):
            rg.evolve_quest_goal(
                author=research_author,
                quest_ref=quest_ref,
                direction_cut=cut1,
                effect_id="reject-dup-redelivery",
                decision=parse_evolution_submission(
                    {
                        "expected_revision": cut1["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": redelivery_ref},
                        "replacement": {"goal": "G", "completion_criteria": "C"},
                        "criteria_review": "R",
                        "judgment": "J",
                        "conditions": {
                            "newly_identified": [
                                {
                                    "delivery_ref": redelivery_ref,
                                    "start": 0,
                                    "end": len(captured["d1_t2"]["original_text"]),
                                    "text": captured["d1_t2"]["original_text"],
                                    "meaning": "Duplicate",
                                }
                            ]
                        },
                        "following_direction": "F",
                    }
                ),
            )

        # 4. Newer constraint G2 (created_at=30.0 > 20.0) cleanly supersedes C1!
        ok = rg.evolve_quest_goal(
            author=research_author,
            quest_ref=quest_ref,
            direction_cut=cut1,
            effect_id="accept-newer-g2",
            decision=parse_evolution_submission(
                {
                    "expected_revision": cut1["goal"]["goal_revision_ref"],
                    "cause": {
                        "kind": "human_guidance",
                        "delivery_ref": captured["d2_t2"]["delivery_ref"],
                    },
                    "replacement": {"goal": "Goal G2", "completion_criteria": "Crit G2"},
                    "criteria_review": "Superseded by G2.",
                    "judgment": "G2",
                    "conditions": {
                        "assessments": [
                            {
                                "condition_ref": captured["c1_ref"],
                                "disposition": "human_superseded",
                                "superseding_delivery_ref": captured["d2_t2"]["delivery_ref"],
                                "explanation": "Superseded by newer constraint G2.",
                            }
                        ]
                    },
                    "following_direction": "Continue.",
                }
            ),
        )
        assert ok["goal"]["goal"]["goal"] == "Goal G2"
        view = rg.query_quest_goal_view(quest_ref)
        assert view["conditions"]["enduring"] == []
    finally:
        runtime.close()


def test_b2_goal_work_intent_display_states_superseded_and_obsolete(tmp_path: Path) -> None:
    runtime, quest_ref, target, admission, _handle = _setup_goal_evolve_target_runtime(
        tmp_path / "b2-display-states"
    )
    try:
        _submit(runtime, quest_ref, key="g-disp-1", strength=5)
        g_disp_2 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Second guidance for revision 2.",
            strength=5,
            idempotency_key="g-disp-2",
        )
        g_disp_3 = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Third guidance for revision 3.",
            strength=5,
            idempotency_key="g-disp-3",
        )
        adapter = runtime.harnesses._adapters["codex"]
        orig_invoke = adapter.invoke
        revs: dict[str, object] = {}
        turn = {"n": 0}

        def create_three_revisions(invocation):
            if invocation.root_kind != "target":
                return orig_invoke(invocation)
            inbox = _tool(runtime, invocation.mcp_token, "human_guidance.read")
            d_by_c = {d["constraint_ref"]: d for d in inbox["deliveries"]}
            cut = _tool(runtime, invocation.mcp_token, "research_graph.quest_goal.read")[
                "operation_basis"
            ]
            if turn["n"] == 0:
                turn["n"] = 1
                d1 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=next(
                        d["delivery_ref"]
                        for d in inbox["deliveries"]
                        if d["constraint_ref"] not in {g_disp_2["constraint_ref"], g_disp_3["constraint_ref"]}
                    ),
                    effect_id="disp-read-1",
                )
                # Revision 1: real stop intent on running Target.
                e1 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="disp-evolve-1",
                    decision={
                        "expected_revision": cut["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": d1["delivery_ref"]},
                        "replacement": {"goal": "Goal r1", "completion_criteria": "Crit r1"},
                        "criteria_review": "Stop target in r1.",
                        "judgment": d1["original_text"],
                        "conditions": {"assessments": [], "newly_identified": []},
                        "arrangements": {
                            "decisions": [
                                {
                                    "kind": "stop",
                                    "work_ref": f"target:{target.target_ref}",
                                    "reason": "Stop in r1",
                                    "retention": {"kind": "pending", "remaining_review": "todo"},
                                }
                            ]
                        },
                        "following_direction": "Hold",
                    },
                )
                revs["r1"] = e1["goal"]["goal_revision_ref"]
                revs["stop_r1_intent_ref"] = e1["work"]["intents"][0]["intent_ref"]
            elif turn["n"] == 1:
                turn["n"] = 2
                d2 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g_disp_2["constraint_ref"]]["delivery_ref"],
                    effect_id="disp-read-2",
                )
                # Revision 2: supersede r1 stop with continue.
                e2 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="disp-evolve-2",
                    decision={
                        "expected_revision": cut["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": d2["delivery_ref"]},
                        "replacement": {"goal": "Goal r2", "completion_criteria": "Crit r2"},
                        "criteria_review": "Resume target in r2.",
                        "judgment": d2["original_text"],
                        "conditions": {"assessments": [], "newly_identified": []},
                        "arrangements": {
                            "decisions": [
                                {
                                    "kind": "continue",
                                    "work_ref": f"target:{target.target_ref}",
                                    "reason": "Continue in r2",
                                }
                            ]
                        },
                        "following_direction": "Continue",
                    },
                )
                revs["r2"] = e2["goal"]["goal_revision_ref"]
            else:
                turn["n"] = 3
                d3 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "human_guidance.read",
                    delivery_ref=d_by_c[g_disp_3["constraint_ref"]]["delivery_ref"],
                    effect_id="disp-read-3",
                )
                # Revision 3: current head revision.
                e3 = _tool(
                    runtime,
                    invocation.mcp_token,
                    "research_graph.quest_goal.evolve",
                    effect_id="disp-evolve-3",
                    decision={
                        "expected_revision": cut["goal"]["goal_revision_ref"],
                        "cause": {"kind": "human_guidance", "delivery_ref": d3["delivery_ref"]},
                        "replacement": {"goal": "Goal r3", "completion_criteria": "Crit r3"},
                        "criteria_review": "Keep target in r3.",
                        "judgment": d3["original_text"],
                        "conditions": {"assessments": [], "newly_identified": []},
                        "arrangements": {"decisions": []},
                        "following_direction": "Continue",
                    },
                )
                revs["r3"] = e3["goal"]["goal_revision_ref"]
            ev = orig_invoke(invocation)
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return ev

        adapter.invoke = create_three_revisions
        for label in ("Create r1", "Create r2", "Create r3"):
            assert runtime.harnesses.run_or_resume_target_root(
                admission.run.request_ref, prompt=label, mcp_base_url="http://127.0.0.1:8999"
            ).status == "executed"

        rg = runtime.owners.research_graph
        with runtime._database.write() as conn:
            lc = conn.execute(
                text("SELECT target_run_ref, target_attempt_ref FROM ar_target_root_lifecycles WHERE target_ref = :t"),
                {"t": target.target_ref},
            ).one()
            gen = conn.execute(
                text("SELECT MAX(ordinal) FROM ar_target_run_handles WHERE target_ref = :t"),
                {"t": target.target_ref},
            ).scalar_one()

            def insert_intent(intent_ref: str, rev_ref: str, kind: str, t_ref: str, work_gen: int | None):
                work_doc = {
                    "work_ref": f"target:{t_ref}",
                    "kind": "target",
                    "cycle_ref": "cycle-1",
                    "run_ref": lc.target_run_ref,
                    "attempt_ref": lc.target_attempt_ref,
                    "lifecycle_generation": work_gen,
                    "state_revision": 0,
                    "frozen_contract_ref": "a" * 64,
                    "state": "running" if kind == "stop" else "queued",
                    "target_ref": t_ref,
                    "workspace_ref": None,
                }
                dec = {
                    "kind": kind,
                    "work": work_doc,
                    "reason": "Test intent display state.",
                    **({"retention": {"kind": "pending", "workspace_ref": "ws-1", "remaining_review": "todo"}} if kind == "stop" else {}),
                }
                conn.execute(
                    text(
                        "INSERT INTO rg_goal_work_intents "
                        "(intent_ref, revision_ref, work_ref, decision_kind, work_json, work_hash, "
                        "decision_json, decision_hash, created_at) "
                        "VALUES (:intent_ref, :rev_ref, :w, :kind, :wjson, :whash, :djson, :dhash, 10.0)"
                    ),
                    {
                        "intent_ref": intent_ref,
                        "rev_ref": rev_ref,
                        "w": work_doc["work_ref"],
                        "kind": kind,
                        "wjson": canonical_json(work_doc),
                        "whash": canonical_hash(work_doc),
                        "djson": canonical_json(dec),
                        "dhash": canonical_hash(dec),
                    },
                )

            # Replace continue placeholders on r2/r3 to keep (revision_ref, work_ref) unique.
            conn.execute(
                text(
                    "DELETE FROM rg_goal_work_intents WHERE revision_ref IN (:r2, :r3) AND work_ref = :w"
                ),
                {"r2": str(revs["r2"]), "r3": str(revs["r3"]), "w": f"target:{target.target_ref}"},
            )
            # 2. stop on r2 for real target with wrong generation -> "obsolete"
            insert_intent(
                "intent-stop-obsolete",
                str(revs["r2"]),
                "stop",
                target.target_ref,
                (0 if gen is None else int(gen)) + 99,
            )
            # 3. do_not_start on current r3 when target already has lifecycle -> "obsolete"
            insert_intent("intent-dns-obsolete", str(revs["r3"]), "do_not_start", target.target_ref, None)
            # 4. do_not_start on stale r1 with unstarted synthetic target -> "superseded"
            insert_intent("intent-dns-superseded", str(revs["r1"]), "do_not_start", "target-unstarted-x", None)

        view = rg.query_quest_goal_view(quest_ref)
        by_ref = {item["intent_ref"]: item["actual_status"] for item in view["work"]["intents"]}
        # 1. real stop intent on stale r1 -> "superseded"
        assert by_ref[str(revs["stop_r1_intent_ref"])] == "superseded"
        assert by_ref["intent-stop-obsolete"] == "obsolete"
        assert by_ref["intent-dns-obsolete"] == "obsolete"
        assert by_ref["intent-dns-superseded"] == "superseded"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 7. D14 3 Breakpoints (run=None, snapshot-fail retry, declined)
# ---------------------------------------------------------------------------


def _decline_output(checkpoint: dict[str, object]) -> dict[str, object]:
    outcome = deepcopy(checkpoint["scientific_outcome"])
    return {
        "schema_ref": "meta-research/reasoning-stage-output/v1",
        "scientific_outcome": outcome,
        "next_cycle_proposal": {
            "schema_ref": "meta-research/next-cycle-proposal/v1",
            "kind": "NextCycleProposal",
            "cycle_focus": "Proceed without autonomous question creation.",
            "source_quest_ref": outcome["quest_ref"],
            "source_cycle_ref": outcome["cycle_ref"],
            "source_reasoning_stage_run_request_ref": outcome["stage_run_request_ref"],
            "source_scientific_outcome_ref": outcome["outcome_ref"],
            "source_question_ref": outcome["question_ref"],
            "source_foreground_epoch": outcome["foreground_epoch"],
            "target_question_ref": outcome["question_ref"],
            "target_question_anchor_ref": outcome["question_ref"],
            "entry_stage": "idea",
            "typed_skip_basis_refs_by_stage": {},
            "is_authoritative": False,
        },
        "candidate_completion": None,
    }


def test_d14_request_failure_run_none_consecutive_retries_not_wedged(tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []

    class _RetryOnRunNoneSkill(_AutonomousReasoningSkill):
        def decide_after_deepfetch(self, request, checkpoint, facts, summary):
            calls.append(dict(facts))
            assert summary is None
            assert facts["status"] == "failed"
            assert facts["run_ref"] is None
            return {"action": "retry", "final_output": None}

    skill = _RetryOnRunNoneSkill(require_source_literature=False)
    runtime = _reasoning_runtime(tmp_path / "d14-run-none", reasoning_skill=skill)
    try:
        _quest, _view, checkpoint = _reach_autonomous_checkpoint(runtime)
        checkpoint_ref = str(checkpoint["checkpoint_ref"])
        runtime.autonomous_creation.start(
            reasoning_checkpoint_ref=checkpoint_ref,
            source_scientific_outcome_ref=str(checkpoint["scientific_outcome"]["outcome_ref"]),
            idempotency_key="d14-run-none-start",
        )
        # Queue AE deepfetch request.
        assert runtime.autonomous_creation.process_once()
        req = runtime.autonomous_creation.query(checkpoint_ref)["deepfetch"]
        request_ref = str(req["request_ref"])

        # Failure 1 with run=None.
        runtime.owners.advancement_engine.record_autonomous_deepfetch_failed(
            request_ref=request_ref, failure_code="deepfetch_queue_timeout", run_ref=None
        )
        proj1 = runtime.autonomous_creation.query(checkpoint_ref)
        assert proj1["deepfetch"]["status"] == "failed"
        assert proj1["deepfetch"]["run_ref"] is None
        assert proj1["deepfetch"]["failure_code"] == "deepfetch_queue_timeout"
        assert proj1["status"] == "awaiting_reasoning_decision"

        assert runtime.reasoning_stage.process_once()
        assert len(calls) == 1
        assert runtime.autonomous_creation.process_once()
        after_retry = runtime.autonomous_creation.query(checkpoint_ref)
        assert after_retry["deepfetch"]["status"] == "queued"
        assert after_retry["deepfetch"]["retry_decision_ref"] is not None

        # Failure 2 ALSO with run=None -> must NOT be wedged by attempt_ref=None == None!
        runtime.owners.advancement_engine.record_autonomous_deepfetch_failed(
            request_ref=request_ref, failure_code="deepfetch_queue_timeout_2", run_ref=None
        )
        proj2 = runtime.autonomous_creation.query(checkpoint_ref)
        assert proj2["deepfetch"]["status"] == "failed"
        assert proj2["status"] == "awaiting_reasoning_decision"
        assert runtime.reasoning_stage.process_once()
        assert len(calls) == 2
        assert calls[1]["failure_code"] == "deepfetch_queue_timeout_2"
    finally:
        runtime.close()


def test_d14_snapshot_failure_retry_resets_ar_run_and_ae_request(tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []

    class _RetryOnSnapshotFailSkill(_AutonomousReasoningSkill):
        def decide_after_deepfetch(self, request, checkpoint, facts, summary):
            calls.append(dict(facts))
            assert summary is None
            assert facts["status"] == "failed"
            assert facts["run_ref"] is not None
            return {"action": "retry", "final_output": None}

    skill = _RetryOnSnapshotFailSkill(require_source_literature=False)
    runtime = _reasoning_runtime(tmp_path / "d14-snap-fail", reasoning_skill=skill)
    try:
        _quest, _view, checkpoint = _reach_autonomous_checkpoint(runtime)
        checkpoint_ref = str(checkpoint["checkpoint_ref"])
        runtime.autonomous_creation.start(
            reasoning_checkpoint_ref=checkpoint_ref,
            source_scientific_outcome_ref=str(checkpoint["scientific_outcome"]["outcome_ref"]),
            idempotency_key="d14-snap-start",
        )
        assert runtime.autonomous_creation.process_once()
        req = runtime.autonomous_creation.query(checkpoint_ref)["deepfetch"]
        request_ref = str(req["request_ref"])

        # Execute real DeepFetch run, then fail RM snapshot acceptance so ar_deepfetch_runs stays 'executed' with no RM snapshot.
        orig_accept_snapshot = runtime.owners.research_memory.accept_literature_snapshot

        def fail_snapshot(_request, _run):
            raise OwnerConflict("deepfetch_snapshot_failed")

        runtime.owners.research_memory.accept_literature_snapshot = fail_snapshot
        try:
            assert runtime.deepfetch.process_once()
        finally:
            runtime.owners.research_memory.accept_literature_snapshot = orig_accept_snapshot

        proj = runtime.autonomous_creation.query(checkpoint_ref)
        df_run_ref = str(proj["deepfetch"]["run_ref"])
        assert proj["deepfetch"]["status"] == "failed"
        assert proj["deepfetch"]["failure_code"] == "deepfetch_snapshot_failed"
        assert proj["status"] == "awaiting_reasoning_decision"

        assert runtime.reasoning_stage.process_once()
        assert len(calls) == 1
        assert runtime.autonomous_creation.process_once()
        assert runtime.autonomous_creation.process_once()

        with runtime._database.read() as conn:
            df_run = conn.execute(
                text(
                    "SELECT status, provider_operation_retry_permitted "
                    "FROM ar_deepfetch_runs WHERE run_ref = :run_ref"
                ),
                {"run_ref": df_run_ref},
            ).one()
            ae_req = conn.execute(
                text("SELECT status, run_ref, retry_decision_ref FROM ae_autonomous_deepfetch_requests WHERE request_ref=:r"),
                {"r": request_ref},
            ).one()
        assert df_run.status == "failed"
        assert int(df_run.provider_operation_retry_permitted) == 1
        assert ae_req.status == "queued"
        assert ae_req.run_ref is None
        assert ae_req.retry_decision_ref is not None
    finally:
        runtime.close()


def test_d14_create_rebinds_checkpoint_outcome_ref_and_decline_projects_declined(
    tmp_path: Path,
) -> None:
    # Part A: action="create" rebinds mutated outcome_ref back to checkpoint outcome_ref before sealing.
    class _MutatingOutcomeRefSkill(_AutonomousReasoningSkill):
        def decide_after_deepfetch(self, request, checkpoint, facts, summary):
            mutated = deepcopy(checkpoint)
            mutated["scientific_outcome"]["outcome_ref"] = "invented-mutated-outcome-ref"
            mutated["autonomous_scope"]["source_scientific_outcome_ref"] = "invented-mutated-outcome-ref"
            return {"action": "create", "final_output": mutated}

    rt_create = _reasoning_runtime(
        tmp_path / "d14-create-rebind",
        reasoning_skill=_MutatingOutcomeRefSkill(require_source_literature=False),
    )
    try:
        _q, _v, checkpoint = _reach_autonomous_checkpoint(rt_create)
        checkpoint_ref = str(checkpoint["checkpoint_ref"])
        expected_outcome_ref = str(checkpoint["scientific_outcome"]["outcome_ref"])
        rt_create.autonomous_creation.start(
            reasoning_checkpoint_ref=checkpoint_ref,
            source_scientific_outcome_ref=expected_outcome_ref,
            idempotency_key="d14-create-rebind-start",
        )
        for _ in range(16):
            view = rt_create.autonomous_creation.query(checkpoint_ref)
            if view["status"] == "awaiting_reasoning_decision":
                break
            if view["deepfetch"]["status"] == "queued":
                rt_create.deepfetch.process_once()
            else:
                rt_create.autonomous_creation.process_once()
        assert rt_create.autonomous_creation.query(checkpoint_ref)["status"] == "awaiting_reasoning_decision"
        assert rt_create.reasoning_stage.process_once()
        sealed = rt_create.owners.agent_runtime.query_reasoning_autonomous_decision(checkpoint_ref)
        assert sealed is not None
        assert sealed["decision"]["action"] == "create"
        assert (
            sealed["decision"]["final_output"]["scientific_outcome"]["outcome_ref"]
            == expected_outcome_ref
        )
        # HC proposal succeeds without autonomous_creation_source_invalid.
        for _ in range(12):
            view = rt_create.autonomous_creation.query(checkpoint_ref)
            if view["proposal"] is not None:
                break
            if not rt_create.autonomous_creation.process_once():
                assert rt_create.reasoning_stage.process_once()
        assert rt_create.autonomous_creation.query(checkpoint_ref)["proposal"] is not None
    finally:
        rt_create.close()

    # Part B: action="decline" projects status=="declined" and reasoning_stage completes cleanly.
    class _DeclineSkill(_AutonomousReasoningSkill):
        def decide_after_deepfetch(self, request, checkpoint, facts, summary):
            return {"action": "decline", "final_output": _decline_output(checkpoint)}

    rt_decline = _reasoning_runtime(
        tmp_path / "d14-decline",
        reasoning_skill=_DeclineSkill(require_source_literature=False),
    )
    try:
        _q2, _v2, checkpoint2 = _reach_autonomous_checkpoint(rt_decline)
        cp_ref2 = str(checkpoint2["checkpoint_ref"])
        rt_decline.autonomous_creation.start(
            reasoning_checkpoint_ref=cp_ref2,
            source_scientific_outcome_ref=str(checkpoint2["scientific_outcome"]["outcome_ref"]),
            idempotency_key="d14-decline-start",
        )
        assert rt_decline.autonomous_creation.process_once()
        req2 = rt_decline.autonomous_creation.query(cp_ref2)["deepfetch"]["request_ref"]
        rt_decline.owners.advancement_engine.record_autonomous_deepfetch_failed(
            request_ref=str(req2), failure_code="deepfetch_unavailable", run_ref=None
        )
        assert rt_decline.reasoning_stage.process_once()
        declined_view = rt_decline.autonomous_creation.query(cp_ref2)
        assert declined_view["status"] == "declined"
        assert declined_view["reasoning_decision"]["action"] == "decline"
        assert not rt_decline.autonomous_creation.process_once()
        # Next tick records declined execution into AR stage attempt.
        assert rt_decline.reasoning_stage.process_once()
        rs_current = rt_decline.reasoning_stage.query_current()
        assert rs_current["run"]["attempt_execution_receipt"] is not None
    finally:
        rt_decline.close()
