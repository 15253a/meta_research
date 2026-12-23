from __future__ import annotations

from copy import deepcopy
import json

import pytest
from sqlalchemy import text

from meta_research.baseline_identity import resolve_baseline_method_identity
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import _baseline_operations
from meta_research.target_run_finalizer import TargetRunFinalizer

from test_public_bundle_stage import (
    _ParallelTwoTargetBundleSkill, _advance_to_rg_rejection, _bundle_runtime,
)
from test_root_formal_entities import _accept
from test_target_measurement_domain_authority import _accept_initial_graph
from test_target_root_finalizer import _EvidenceReader, _root_finalizer_fixture


_STABLE_METHOD_CONTRACT = {
    "meaning": "Audit a supplied partition for overlap",
    "inputs": {"partition": "subject-indexed assignments"},
    "outputs": {"overlap": "count of cross-partition subjects"},
}
_SHARED_RECIPE = {"procedure": "overlap-check"}
_LEGACY_FORWARD = {
    "method_key": "legacy/audit",
    "inputs": "accepted observations",
    "outputs": "audit results",
    "upstream_commit_ref": "historical-commit",
    "notes": "Historical interpretation",
}


def _stable_forward(index: int, update: dict[str, object] | None = None) -> dict[str, object]:
    forward: dict[str, object] = {
        "method_key": "audit/partition-integrity",
        "method_version": "1",
        "method_contract": deepcopy(_STABLE_METHOD_CONTRACT),
        "run_bindings": {
            "upstream_commit_ref": f"commit:{index}",
            "dataset_ref": f"dataset:{index}",
            "workspace_path": f"/tmp/audit-{index}",
        },
        "notes": f"Research interpretation {index}",
    }
    if update:
        forward.update(deepcopy(update))
    return forward


class _CorrectingReferenceSkill(_ParallelTwoTargetBundleSkill):
    missing_baseline_ref = "baseline_missing_reference"

    def __init__(self):
        self.correction_requests = []

    def _target_plan(self, request):
        document = super()._target_plan(request)
        if request.owner_feedback:
            self.correction_requests.append(request)
            return document
        candidates = document["initial_strategy_update"]["candidates"]
        candidates[0]["reference_baseline_refs"] = [self.missing_baseline_ref]
        return document


def _finalizer(runtime, lifecycle, memory, evidence) -> TargetRunFinalizer:
    return TargetRunFinalizer(
        lifecycle=lifecycle,
        memory=memory,
        workspace_resolver=runtime.target_run_authorities.agent_runtime,
        evidence_reader=_EvidenceReader(evidence),
        measurement_authority=runtime.owners.research_graph,
        graph_authority=runtime.owners.research_graph,
    )


def _baseline_ref_for_variant(runtime, variant_ref: str) -> str:
    with runtime._database.read() as connection:
        return str(
            connection.execute(
                text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
                {"ref": variant_ref},
            ).scalar_one()
        )


@pytest.mark.parametrize("reason", ["baseline_reference_not_found"])
def test_identity_rejection_is_replayed_and_delivered_to_a_correcting_bundle(tmp_path, reason):
    skill = _CorrectingReferenceSkill()
    runtime = _bundle_runtime(tmp_path, bundle_skill_provider=skill)
    try:
        request, run, rejection = _advance_to_rg_rejection(runtime)
        owner = runtime.owners.research_graph
        assert rejection.reason_code == reason
        assert "$.candidates[0].reference_baseline_refs[0]" in " ".join(rejection.feedback)
        assert owner.query_baselines()["items"] == []
        replayed = owner.decide_target_graph_submission(
            request_ref=request.request_ref, run_ref=run.run_ref, attempt_ref=rejection.attempt_ref,
            fence_ref=rejection.fence_ref, submission_ref=rejection.submission_ref,
            context_pack_ref=request.context_pack_ref, target_plan=rejection.target_plan,
            target_plan_hash=rejection.target_plan_hash, execution_payload_hash=rejection.execution_payload_hash,
            execution_receipt=rejection.execution_receipt)
        assert replayed == rejection
        for _step in range(12):
            assert runtime.bundle_stage.process_once()
            graph = owner.query_target_graph(request.request_ref)
            if graph is not None:
                break
        else:
            raise AssertionError("Bundle did not correct its rejected baseline reference")
        assert len(skill.correction_requests) == 1
        correction = skill.correction_requests[0]
        assert correction.owner_rejection_kind == "domain"
        assert correction.owner_feedback == rejection.feedback
        assert reason in " ".join(correction.owner_feedback)
        assert "$.candidates[0].reference_baseline_refs[0]" in " ".join(correction.owner_feedback)
        assert correction.owner_rejection_receipt_ref == rejection.receipt.receipt_ref
        assert graph.attempt_ref != rejection.attempt_ref
        assert owner.query_baselines()["items"] == []
        assert owner.query_target_graph_rejection(rejection.submission_ref) == rejection
    finally:
        runtime.close()


def test_unregistered_legacy_contract_requires_explicit_method_identity(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        quest_ref = runtime.owners.research_graph.query_target_graph(authority.stage_request_ref).quest_ref
        with runtime._database.write() as connection:
            with pytest.raises(OwnerConflict, match="baseline_method_identity_required"):
                resolve_baseline_method_identity(
                    connection,
                    forward=deepcopy(_LEGACY_FORWARD),
                    quest_ref=quest_ref,
                    accepted_at=1.0,
                )
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        document["baseline_forward_contract"] = deepcopy(_LEGACY_FORWARD)
        path.write_text(canonical_json(document))
        finalizer = _finalizer(runtime, lifecycle, memory, evidence)
        rejected = finalizer.finalize(handle=handle, evidence=evidence)
        assert rejected.status == "revision_required"
        assert rejected.pending_code == "input.invalid"
        assert rejected.rejection_issuer == "research_memory"
        assert runtime.owners.research_graph.query_baselines()["items"] == []
        assert finalizer.finalize(handle=handle, evidence=evidence) == rejected
    finally:
        runtime.close()


def test_corrupted_historical_method_is_not_downgraded_to_a_bundle_correction(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        quest_ref = runtime.owners.research_graph.query_target_graph(authority.stage_request_ref).quest_ref
        with runtime._database.write() as connection:
            connection.execute(text(
                "INSERT INTO rg_experiment_baselines (baseline_ref, quest_ref, forward_contract_json, "
                "forward_contract_hash, accepted_at) VALUES ('baseline_corrupted', :quest, :document, :hash, 1.0)"),
                {"quest": quest_ref, "document": canonical_json({"meaning": "tampered stored bytes"}),
                 "hash": canonical_hash(_LEGACY_FORWARD)})
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        document["baseline"] = {"baseline_ref": "baseline_corrupted"}
        path.write_text(canonical_json(document))
        finalizer = _finalizer(runtime, lifecycle, memory, evidence)
        with pytest.raises(OwnerConflict, match="target_measurement_native_identity_integrity_invalid"):
            finalizer.finalize(handle=handle, evidence=evidence)
        completion = lifecycle.query_completion(handle.target_ref)
        assert completion is not None
        assert lifecycle.query_completion_rejection(completion.completion_ref) is None
    finally:
        runtime.close()


def test_explicit_method_reuses_baseline_variant_and_evaluation_across_run_bindings(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        metrics = document["runs"][0]["evaluations"][0]["metrics"]
        checkpoints = list(document["runs"][0].get("checkpoint_paths", []))
        document.pop("baseline", None)
        stable_baseline = {
            "key": "audit/partition-integrity",
            "version": "1",
            "description": "Audit a supplied partition for overlap",
        }
        document["runs"] = [
            {
                "run_key": "audit-run-0",
                "status": "executed",
                "summary": "Research interpretation 0",
                "baseline": dict(stable_baseline),
                "variant": deepcopy(_SHARED_RECIPE),
                "checkpoint_paths": checkpoints,
                "evaluations": [{"status": "executed", "metrics": metrics}],
            },
            {
                "run_key": "audit-run-1",
                "status": "executed",
                "summary": "Research interpretation 1",
                "baseline": dict(stable_baseline),
                "variant": deepcopy(_SHARED_RECIPE),
                "checkpoint_paths": checkpoints,
                "evaluations": [{"status": "executed", "metrics": metrics}],
            },
        ]
        path.write_text(canonical_json(document))
        _accept(runtime, lifecycle, memory, handle, evidence)
        owner = runtime.owners.research_graph
        facts = owner.query_target_formal_results(handle.target_ref)
        assert len(facts) == 2
        variant_ref = facts[0]["variant_run"]["variant_ref"]
        evaluation_ref = facts[0]["evaluation_attempt"]["evaluation_ref"]
        assert facts[1]["variant_run"]["variant_ref"] == variant_ref
        assert facts[1]["evaluation_attempt"]["evaluation_ref"] == evaluation_ref
        baseline_ref = _baseline_ref_for_variant(runtime, variant_ref)
        page = owner.query_baselines(query="partition-integrity")
        assert len(page["items"]) == 1
        baseline = owner.query_baseline(baseline_ref)
        assert baseline["method_key"] == "audit/partition-integrity"
        assert baseline["method_version"] == "1"
        assert "run_bindings" not in baseline["method_contract"]
        assert "notes" not in baseline["method_contract"]
        variants = owner.query_baseline_relations(baseline["baseline_ref"], section="variants")
        assert len(variants["items"]) == 1
        selected = owner.query_baseline_relations(
            baseline["baseline_ref"], section="evaluations", variant_ref=variant_ref
        )
        assert selected["items"][0]["evaluation_ref"] == evaluation_ref
        gateway = SemanticMcpGateway(_baseline_operations(owner, runtime.owners.agent_runtime))
        run = runtime.owners.agent_runtime.query_bundle_stage_run(authority.stage_request_ref)
        channel, _binding = gateway.issue_channel(run_ref=run.run_ref, attempt_ref=run.attempt_ref,
            root_session_ref=run.root_session_ref, fence_ref=run.fence_ref,
            capability_binding_hash=canonical_hash(run.runtime_binding.as_dict()),
            operation_ids=gateway.operation_ids, root_kind="bundle", phase="execute")
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "research_graph.baselines.read", "arguments": {
                "baseline_ref": baseline["baseline_ref"], "section": "variants", "variant_ref": variant_ref}}}
        assert gateway.dispatch(None, message)[0] == 401
        status, response = gateway.dispatch(channel.token, message)
        assert status == 200 and not response["result"].get("isError"), response
        assert response["result"]["structuredContent"]["result"]["reusable_entities"]["items"][0]["variant_ref"] == variant_ref
        gateway.revoke_channel(channel.token)
        assert gateway.dispatch(channel.token, message)[0] == 401
    finally:
        runtime.close()


def test_same_named_version_cannot_silently_change_method_semantics(tmp_path):
    runtime = _bundle_runtime(tmp_path, bundle_skill_provider=_ParallelTwoTargetBundleSkill())
    try:
        # T2-D1: Bundle graph admission inserts zero Baseline rows.
        _current, graph = _accept_initial_graph(runtime)
        assert runtime.owners.research_graph.query_baselines()["items"] == []
        with runtime._database.write() as connection:
            _baseline_ref, created = resolve_baseline_method_identity(
                connection,
                forward=_stable_forward(0),
                quest_ref=graph.quest_ref,
                accepted_at=1.0,
                draft=False,
            )
            assert created is True
        assert len(runtime.owners.research_graph.query_baselines()["items"]) == 1
        # Strict Target-level / non-draft resolution rejects semantic mutation with exact key path.
        conflicting = {
            "method_key": "audit/partition-integrity",
            "method_version": "1",
            "method_contract": {"inputs": "raw events", "outputs": "causal estimate"},
        }
        with runtime._database.write() as connection:
            with pytest.raises(OwnerConflict) as exc_info:
                resolve_baseline_method_identity(
                    connection,
                    forward=conflicting,
                    quest_ref=graph.quest_ref,
                    accepted_at=2.0,
                    draft=False,
                )
        assert exc_info.value.code == "baseline_method_version_content_conflict"
        assert exc_info.value.details and "method_contract" in str(exc_info.value.details.get("path", ""))
        assert len(runtime.owners.research_graph.query_baselines()["items"]) == 1
    finally:
        runtime.close()


@pytest.mark.parametrize("update", [{"version": "2"}, {"key": "audit/independent-partition-method"}])
def test_explicit_new_version_or_distinct_method_is_never_semantically_auto_merged(tmp_path, update):
    runtime, lifecycle, memory, _authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        metrics = document["runs"][0]["evaluations"][0]["metrics"]
        checkpoints = list(document["runs"][0].get("checkpoint_paths", []))
        document.pop("baseline", None)
        base_decl = {
            "key": "audit/partition-integrity",
            "version": "1",
            "description": "Audit a supplied partition for overlap",
        }
        updated_decl = {**base_decl, **update}
        document["runs"] = [
            {
                "run_key": "method-0",
                "status": "executed",
                "summary": "Method 0",
                "baseline": base_decl,
                "variant": deepcopy(_SHARED_RECIPE),
                "checkpoint_paths": checkpoints,
                "evaluations": [{"status": "executed", "metrics": metrics}],
            },
            {
                "run_key": "method-1",
                "status": "executed",
                "summary": "Method 1",
                "baseline": updated_decl,
                "variant": deepcopy(_SHARED_RECIPE),
                "checkpoint_paths": checkpoints,
                "evaluations": [{"status": "executed", "metrics": metrics}],
            },
        ]
        path.write_text(canonical_json(document))
        _accept(runtime, lifecycle, memory, handle, evidence)
        owner = runtime.owners.research_graph
        facts = {fact["run_key"]: fact for fact in owner.query_target_formal_results(handle.target_ref)}
        refs = [
            _baseline_ref_for_variant(runtime, facts["method-0"]["variant_run"]["variant_ref"]),
            _baseline_ref_for_variant(runtime, facts["method-1"]["variant_run"]["variant_ref"]),
        ]
        assert refs[0] != refs[1]
        first = owner.query_baseline(refs[0])
        second = owner.query_baseline(refs[1])
        assert first["method_contract"] == second["method_contract"]
        assert "method_contract_hash" not in first and "method_contract_hash" not in second
        page = owner.query_baselines(query="Audit a supplied partition for overlap", limit=1)
        assert page["next_offset"] == 1
        next_page = owner.query_baselines(query="Audit a supplied partition for overlap", limit=1, offset=1,
            query_revision=page["query_revision"])
        assert next_page["next_offset"] is None
        assert {page["items"][0]["baseline_ref"], next_page["items"][0]["baseline_ref"]} == set(refs)
    finally:
        runtime.close()


def test_selected_baseline_keeps_immutable_legacy_bytes_and_ignores_new_run_notes(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        owner = runtime.owners.research_graph
        quest_ref = owner.query_target_graph(authority.stage_request_ref).quest_ref
        # Restore a pre-protocol Baseline row, as a migrated database contains it.
        # Registration below must reuse these exact bytes, never mint a new row.
        legacy_ref = "baseline_historical_audit"
        with runtime._database.write() as connection:
            connection.execute(text(
                "INSERT INTO rg_experiment_baselines (baseline_ref, quest_ref, forward_contract_json, "
                "forward_contract_hash, accepted_at) VALUES (:ref, :quest, :document, :hash, 1.0)"),
                {"ref": legacy_ref, "quest": quest_ref,
                 "document": canonical_json(_LEGACY_FORWARD),
                 "hash": canonical_hash(_LEGACY_FORWARD)})
            connection.execute(text("UPDATE research_graph_state SET "
                "experiment_baseline_count = experiment_baseline_count + 1 WHERE singleton = 'owner'"))
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        document["baseline"] = {"baseline_ref": legacy_ref}
        path.write_text(canonical_json(document))
        original = owner.query_target_measurement_domain_authority(handle.target_ref)
        _accept(runtime, lifecycle, memory, handle, evidence)
        facts = owner.query_target_formal_results(handle.target_ref)
        committed_baseline_ref = _baseline_ref_for_variant(runtime, facts[0]["variant_run"]["variant_ref"])
        baseline = owner.query_baseline(committed_baseline_ref)
        assert baseline["baseline_ref"] == legacy_ref
        assert baseline["identity_kind"] == "legacy_exact_contract"
        assert len(owner.query_baselines()["items"]) == 1
        with runtime._database.write() as connection:
            row = connection.execute(text("SELECT * FROM rg_experiment_baselines WHERE baseline_ref = :ref"),
                {"ref": baseline["baseline_ref"]}).one()
            selected, created = resolve_baseline_method_identity(connection,
                forward={"baseline_ref": row.baseline_ref, "notes": "A later interpretation",
                    "run_bindings": {"upstream_commit_ref": "different-accepted-commit"}},
                quest_ref=row.quest_ref, accepted_at=1.0)
        assert selected == baseline["baseline_ref"]
        assert created is False
        assert owner.query_baseline(selected) == baseline
        assert owner.query_target_measurement_domain_authority(handle.target_ref) == original
        # A changed historical contract is a new write and needs an explicit identity.
        with runtime._database.write() as connection:
            with pytest.raises(OwnerConflict, match="baseline_method_identity_required"):
                resolve_baseline_method_identity(connection,
                    forward={**_LEGACY_FORWARD, "upstream_commit_ref": "new-upstream"},
                    quest_ref=row.quest_ref, accepted_at=2.0)
        assert len(owner.query_baselines()["items"]) == 1
    finally:
        runtime.close()
