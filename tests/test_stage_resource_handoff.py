"""Accepted Target resources reach the existing stage MCP and reusable indexes."""
import pytest
from sqlalchemy import text

from meta_research.semantic_owner_gateway import (
    BUNDLE_ROOT_SEMANTIC_OPERATION_IDS, ROOT_AGENT_SEMANTIC_OPERATION_IDS,
    create_semantic_owner_gateway,
)
from test_dataset_effect_scope_recovery import _scope
from test_formal_run_snapshots import _scenario


def _declare_candidates(document):
    document["candidates"] = {
        "datasets": [{
            "path": "outputs/data/run1.txt",
            "summary": "Reuse the actual retained observations.",
        }],
        "environments": [{
            "path": "outputs/data/run1.txt",
            "summary": "Use the same observations as simulator fixtures.",
        }],
    }


def _bundle_channel(runtime):
    request = runtime.bundle_stage.query_current()["stage_run_request"]
    run = runtime.owners.agent_runtime.query_bundle_stage_run(request["request_ref"])
    assert run is not None
    return runtime.harnesses.issue_resident_mcp_channel(
        run_ref=run.run_ref, attempt_ref=run.attempt_ref,
        root_session_ref=run.root_session_ref, fence_ref=run.fence_ref,
        capability_binding_hash=run.runtime_binding_hash,
        operation_ids=BUNDLE_ROOT_SEMANTIC_OPERATION_IDS, root_kind="bundle",
        phase="dispatch", subject_policy="operation_tree")


def _call(runtime, channel, operation, **arguments):
    status, response, _ = runtime.harnesses.dispatch_mcp_http(
        channel.connection.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": operation, "arguments": arguments}}, mcp_session_id=None)
    assert status == 200, response
    return response["result"]


def _accepted(response):
    assert not response.get("isError"), response
    return response["structuredContent"]


def _accept(runtime, lifecycle, memory, handle, evidence, finalizer):
    frozen = finalizer.finalize(handle=handle, evidence=evidence)
    manifest = memory.query(frozen.manifest_ref)
    accepted = runtime.owners.research_graph.accept_target_commit_from_root_completion(
        completion=lifecycle.query_completion(handle.target_ref), manifest=manifest,
        result_document=manifest.result_document, idempotency_key="stage-resource-handoff")
    return manifest, accepted


def test_bundle_reads_exact_accepted_resource_candidates_with_actual_producers(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        manifest, commit = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        channel = _bundle_channel(runtime)
        facts = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read",
            target_ref=handle.target_ref))
        candidates = facts["resource_candidates"]
        assert candidates["status"] == "accepted"
        assert candidates["target_ref"] == handle.target_ref
        assert candidates["target_run_ref"] == handle.target_run_ref
        assert candidates["target_commit_ref"] == commit.target_commit_ref
        assert candidates["manifest_ref"] == manifest.manifest_ref
        assert "manifest_receipt" not in candidates
        entry = next(entry for entry in manifest.entries
                     if entry.declared_relative_path == "outputs/data/run1.txt")
        first = next(item for item in facts["items"] if item["run_key"] == "first")
        role = next(item for item in first["run_artifacts"] if item["version_ref"] == entry.binding.version_ref)
        for kind, summary in (("dataset_candidates", "Reuse the actual retained observations."),
                              ("environment_candidates", "Use the same observations as simulator fixtures.")):
            candidate, = candidates[kind]
            assert candidate["path"] == "outputs/data/run1.txt"
            assert candidate["summary"] == summary
            assert "asset_binding" not in candidate
            assert candidate["reader"]["arguments"]["version_ref"] == entry.binding.version_ref
            producer, = candidate["producers"]
            assert (producer["subject_kind"], producer["subject_ref"], producer["role"], producer["role_ref"]) == (
                "variant_run", first["variant_run_ref"], "data_asset", role["role_ref"])
    finally:
        runtime.close()


def test_environment_snapshot_candidate_keeps_its_exact_implementing_run(tmp_path):
    def declare(document):
        document["candidates"] = {
            "environments": [{
                "path": "implementation/v1",
                "summary": "Reuse the exact first simulator implementation.",
            }]
        }
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, declare)
    try:
        manifest, _ = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        facts = _accepted(_call(runtime, _bundle_channel(runtime),
            "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        candidate, = facts["resource_candidates"]["environment_candidates"]
        entry = next(entry for entry in manifest.entries if entry.declared_relative_path == "implementation/v1")
        first = next(item for item in facts["items"] if item["run_key"] == "first")
        assert candidate["reader"]["arguments"]["version_ref"] == entry.binding.version_ref
        producer, = candidate["producers"]
        assert producer["subject_ref"] == first["variant_run_ref"]
        assert producer["subject_kind"] == "variant_run"
        assert producer["role"] == "implementation_snapshot"
        assert producer["input_binding_ref"] == first["variant_run"]["input_binding_ref"]
        assert producer["implementation_revision_ref"] == first["variant_run"]["implementation_revision_ref"]
    finally:
        runtime.close()


def test_implementation_candidate_ignores_nonexecuted_work_without_a_run_key(tmp_path):
    def declare(document):
        document["runs"].append({"status": "not_executed"})
        document["candidates"] = {
            "environments": [{
                "path": "implementation/v1",
                "summary": "Reuse the implementation of actual executed work.",
            }]
        }
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, declare)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        facts = _accepted(_call(runtime, _bundle_channel(runtime),
            "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        assert len(facts["items"]) == 2
        candidate, = facts["resource_candidates"]["environment_candidates"]
        first = next(item for item in facts["items"] if item["run_key"] == "first")
        assert candidate["producers"][0]["subject_ref"] == first["variant_run_ref"]
    finally:
        runtime.close()


def test_bundle_registers_one_original_for_dataset_and_environment_and_successor_reads_it(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        channel = _bundle_channel(runtime)
        facts = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        candidate, = facts["resource_candidates"]["dataset_candidates"]
        environment_candidate, = facts["resource_candidates"]["environment_candidates"]
        candidate_version_ref = candidate["reader"]["arguments"]["version_ref"]
        env_version_ref = environment_candidate["reader"]["arguments"]["version_ref"]
        graph = runtime.owners.research_graph.query_target_graph(
            runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])
        question_ref = runtime.owners.advancement_engine.query_bundle_stage_request(
            graph.cycle_ref).accepted_question.question_ref
        dataset = _accepted(_call(runtime, channel, "research_graph.datasets.register",
            effect_id="retained-observations", semantic_key="squared:observations",
            name="Squared observations", meaning=candidate["summary"],
            selections=[{"version_ref": candidate_version_ref, "path": candidate["selection"]["path"]}]))["result"]
        reference = _accepted(_call(runtime, channel, "research_graph.datasets.reference",
            effect_id="observation-use", dataset_ref=dataset["dataset_ref"],
            question_ref=question_ref, research_ref=handle.target_ref, purpose=candidate["summary"]))["result"]
        environment = _accepted(_call(runtime, channel, "research_graph.environments.register",
            effect_id="fixture-environment", semantic_key="squared:fixtures",
            name="Simulator fixture", meaning=environment_candidate["summary"],
            source="Retained first simulator run in " + handle.target_ref,
            selections=[{"version_ref": env_version_ref, "path": environment_candidate["selection"]["path"]}]))["result"]
        environment_reference = _accepted(_call(runtime, channel, "research_graph.environments.reference",
            effect_id="fixture-use", environment_ref=environment["environment_ref"],
            question_ref=question_ref, research_ref=candidate["producers"][0]["subject_ref"],
            purpose=environment_candidate["summary"]))["result"]
        assert _accepted(_call(runtime, channel, "effects.reconcile",
            operation_id="research_graph.datasets.register",
            effect_id="retained-observations"))["result"] == dataset
        assert _accepted(_call(runtime, channel, "effects.reconcile",
            operation_id="research_graph.environments.register",
            effect_id="fixture-environment"))["result"] == environment
        gateway = create_semantic_owner_gateway(research_graph=runtime.owners.research_graph,
            agent_runtime=runtime.owners.agent_runtime, advancement_engine=runtime.owners.advancement_engine,
            research_memory=runtime.owners.research_memory,
            human_collaboration=runtime.owners.human_collaboration,
            human_collaboration_snapshot=runtime.owners.human_collaboration.query_snapshot)
        scope = _scope(runtime, quest_ref=graph.quest_ref,
            run_ref="resource-successor", root_ref="resource-successor-root")
        successor, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
            root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
            capability_binding_hash=scope["runtime_binding_hash"], root_kind="companion", phase="primary",
                operation_ids=gateway.operation_ids)

        def read(operation, **arguments):
            _, response = gateway.dispatch(successor.token, {"jsonrpc": "2.0", "id": 1,
                "method": "tools/call", "params": {"name": operation, "arguments": arguments}})
            return _accepted(response["result"])

        assert read("research_graph.datasets.page", query="squared:observations")["items"][0]["dataset_ref"] == dataset["dataset_ref"]
        dataset_drawer = read("research_graph.datasets.read", dataset_ref=dataset["dataset_ref"])["result"]
        assert [item["selection"] for item in dataset_drawer["items"]] == [
            {"version_ref": candidate_version_ref, "path": candidate["selection"]["path"]}
        ]
        assert read("research_graph.datasets.read", dataset_reference_ref=reference["dataset_reference_ref"])["result"]["dataset_reference_ref"] == reference["dataset_reference_ref"]
        assert read("research_graph.environments.page", query="squared:fixtures")["items"][0]["environment_ref"] == environment["environment_ref"]
        assert read("research_graph.environments.read", environment_reference_ref=environment_reference["environment_reference_ref"])["result"]["environment_reference_ref"] == environment_reference["environment_reference_ref"]
        for source_ref in (dataset["dataset_ref"], environment["environment_ref"]):
            content = read("research_memory.content.read", source_ref=source_ref,
                version_ref=candidate_version_ref, offset=0, limit=1024)
            assert content["text"] == "36\n"
            assert content["selection"] == {
                "version_ref": candidate_version_ref,
                "path": candidate["selection"]["path"],
            }
            assert "asset_binding" not in content
        unchanged = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        assert unchanged["items"] == facts["items"]
        assert unchanged["resource_candidates"] == facts["resource_candidates"]
    finally:
        runtime.close()


def test_candidate_read_preserves_exact_content_and_current_corrected_producer(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        channel = _bundle_channel(runtime)
        before = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        candidate, = before["resource_candidates"]["dataset_candidates"]
        original, = candidate["producers"]
        second = next(item for item in before["items"] if item["run_key"] == "second")
        graph = runtime.owners.research_graph.query_target_graph(
            runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])
        adjustment = runtime.owners.research_graph.adjust_experiment_artifact_role(
            role_ref=original["role_ref"], to_subject_kind="variant_run",
            to_subject_ref=second["variant_run_ref"], reason="Correct attribution after checking the work record.",
            quest_ref=graph.quest_ref, idempotency_key="correct-resource-producer")
        expected_adjustment = {
            k: v for k, v in adjustment.items()
            if k not in {"payload_hash", "receipt", "receipt_hash"}
        }
        after = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        for kind in ("dataset_candidates", "environment_candidates"):
            corrected, = after["resource_candidates"][kind]
            producer, = corrected["producers"]
            assert corrected["reader"] == candidate["reader"]
            assert (producer["subject_kind"], producer["subject_ref"]) == ("variant_run", second["variant_run_ref"])
            assert (producer["accepted_subject_kind"], producer["accepted_subject_ref"]) == (
                original["subject_kind"], original["subject_ref"])
            assert producer["role_ref"] == original["role_ref"]
            assert "receipt" not in producer
            assert producer["attribution_adjustments"] == [expected_adjustment]
    finally:
        runtime.close()


@pytest.mark.parametrize("corruption", ["payload", "receipt", "chain", "endpoint"])
def test_candidate_read_rejects_unauthenticated_or_disconnected_attribution(corruption, tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        channel = _bundle_channel(runtime)
        facts = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        candidate, = facts["resource_candidates"]["dataset_candidates"]
        producer, = candidate["producers"]
        second = next(item for item in facts["items"] if item["run_key"] == "second")

        graph = runtime.owners.research_graph.query_target_graph(
            runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])

        def correct(to_ref, effect_id):
            return runtime.owners.research_graph.adjust_experiment_artifact_role(
                role_ref=producer["role_ref"], to_subject_kind="variant_run", to_subject_ref=to_ref,
                reason="Correct the retained observation attribution.",
                quest_ref=graph.quest_ref, idempotency_key=effect_id)

        first_adjustment = correct(second["variant_run_ref"], "integrity-correction-1")
        if corruption == "chain":
            second_adjustment = correct(producer["subject_ref"], "integrity-correction-2")
            third_adjustment = correct(second["variant_run_ref"], "integrity-correction-3")
        # Storage fault injection is setup at the SQLite system boundary. The
        # behavior assertion below observes only the authenticated public MCP.
        with runtime._database.write() as connection:
            if corruption in {"payload", "receipt"}:
                column = "payload_hash" if corruption == "payload" else "receipt_hash"
                connection.execute(text("UPDATE rg_experiment_asset_role_adjustments SET " + column +
                    "=:hash WHERE adjustment_ref=:ref"),
                    {"hash": "0" * 64, "ref": first_adjustment["adjustment_ref"]})
            elif corruption == "chain":
                connection.execute(text("UPDATE rg_experiment_asset_role_adjustments SET accepted_at=CASE "
                    "WHEN adjustment_ref=:second THEN :third_time ELSE :second_time END "
                    "WHERE adjustment_ref IN (:second,:third)"), {
                    "second": second_adjustment["adjustment_ref"], "third": third_adjustment["adjustment_ref"],
                    "second_time": second_adjustment["accepted_at"], "third_time": third_adjustment["accepted_at"]})
            else:
                connection.execute(text("UPDATE rg_experiment_asset_roles SET subject_ref=:subject "
                    "WHERE role_ref=:role"), {"subject": producer["subject_ref"], "role": producer["role_ref"]})
        denied = _call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref)
        assert denied.get("isError") and "target_resource_candidate_adjustment_invalid" in str(denied)
    finally:
        runtime.close()


def test_frozen_candidates_are_unavailable_until_target_commit_acceptance(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        frozen = finalizer.finalize(handle=handle, evidence=evidence)
        assert memory.query(frozen.manifest_ref) is not None
        facts = _accepted(_call(runtime, _bundle_channel(runtime),
            "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        assert facts["resource_candidates"] == {
            "status": "not_found", "target_ref": handle.target_ref, "target_run_ref": None,
            "target_commit_ref": None, "manifest_ref": None,
            "dataset_candidates": [], "environment_candidates": [], "literature_candidates": []}
    finally:
        runtime.close()


def test_empty_accepted_candidates_create_no_resource_registrations(tmp_path):
    def declare(document):
        document["candidates"] = {"datasets": [], "environments": []}
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, declare)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        channel = _bundle_channel(runtime)
        facts = _accepted(_call(runtime, channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        assert facts["resource_candidates"]["status"] == "accepted"
        assert facts["resource_candidates"]["dataset_candidates"] == []
        assert facts["resource_candidates"]["environment_candidates"] == []
        assert _accepted(_call(runtime, channel, "research_graph.datasets.page"))["total"] == 0
        assert _accepted(_call(runtime, channel, "research_graph.environments.page"))["total"] == 0
    finally:
        runtime.close()


def test_run_only_resource_handoff_does_not_manufacture_an_assessment(tmp_path):
    def declare(document):
        _declare_candidates(document)
        for run in document["runs"]:
            run["evaluations"] = []
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, declare)
    try:
        manifest, commit = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        facts = _accepted(_call(runtime, _bundle_channel(runtime),
            "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        assert len(facts["items"]) == 2
        assert all(item["evaluation_attempt"] is None and item["metric_result"] is None
                   for item in facts["items"])
        candidates = facts["resource_candidates"]
        assert candidates["target_commit_ref"] == commit.target_commit_ref
        assert candidates["manifest_ref"] == manifest.manifest_ref
        first = next(item for item in facts["items"] if item["run_key"] == "first")
        assert candidates["dataset_candidates"][0]["producers"][0]["subject_ref"] == first["variant_run_ref"]
    finally:
        runtime.close()


def test_resource_candidates_remain_quest_scoped_and_stale_root_cannot_read_them(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, _declare_candidates)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        graph = runtime.owners.research_graph.query_target_graph(
            runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])
        gateway = create_semantic_owner_gateway(research_graph=runtime.owners.research_graph,
            agent_runtime=runtime.owners.agent_runtime, advancement_engine=runtime.owners.advancement_engine,
            research_memory=runtime.owners.research_memory,
            human_collaboration=runtime.owners.human_collaboration,
            human_collaboration_snapshot=runtime.owners.human_collaboration.query_snapshot)

        def channel(scope):
            return gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
                root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
                capability_binding_hash=scope["runtime_binding_hash"], root_kind="companion", phase="primary",
                operation_ids=("research_graph.target_formal_results.read",))[0]

        def read(connection):
            _, response = gateway.dispatch(connection.token, {"jsonrpc": "2.0", "id": 1,
                "method": "tools/call", "params": {"name": "research_graph.target_formal_results.read",
                    "arguments": {"target_ref": handle.target_ref}}})
            return response["result"]

        foreign = channel(_scope(runtime, quest_ref="foreign-quest", run_ref="foreign-resource-reader",
            root_ref="foreign-resource-root"))
        denied = read(foreign)
        assert _accepted(denied) == {"status": "not_found", "result": None}
        own_scope = _scope(runtime, quest_ref=graph.quest_ref,
            run_ref="scope-resource-reader", root_ref="scope-resource-root")
        old = channel(own_scope)
        assert _accepted(read(old))["resource_candidates"]["status"] == "accepted"
        _scope(runtime, quest_ref=graph.quest_ref, run_ref="scope-resource-reader",
            root_ref="scope-resource-root", generation=2)
        stale = read(old)
        assert stale.get("isError") and "scope_stale" in str(stale)
    finally:
        runtime.close()
