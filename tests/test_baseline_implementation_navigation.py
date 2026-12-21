"""Baseline discovery must lead to the exact retained implementation bytes."""
from __future__ import annotations

import base64
import io
import shutil
import zipfile

from sqlalchemy import text

from meta_research.research_content import research_content_operations
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import _baseline_operations, effects_reconcile_operation
from test_dataset_effect_scope_recovery import _scope
from test_formal_run_snapshots import _scenario
from test_root_formal_entities import _accept
from test_target_root_finalizer import _root_finalizer_fixture


def _channel(runtime, quest):
    graph, memory, agent = (runtime.owners.research_graph,
                            runtime.owners.research_memory, runtime.owners.agent_runtime)
    scope = _scope(runtime, quest_ref=quest, run_ref="navigation:" + quest, root_ref="root:" + quest)
    base_operations = (*_baseline_operations(graph, agent), *research_content_operations(
        research_graph=graph, research_memory=memory, agent_runtime=agent,
        human_collaboration=runtime.owners.human_collaboration))
    operations = (
        *base_operations,
        effects_reconcile_operation(
            agent_runtime=agent,
            research_graph=graph,
            research_memory=memory,
            human_collaboration=runtime.owners.human_collaboration,
        ),
    )
    gateway = SemanticMcpGateway(operations)
    channel, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind="companion", phase="primary",
        operation_ids=tuple(operation.semantic_operation_id for operation in operations))

    def call(operation, **arguments):
        _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1,
            "method": "tools/call", "params": {"name": operation, "arguments": arguments}})
        return response["result"]
    return call


def _accepted(call, operation, **arguments):
    response = call(operation, **arguments)
    assert not response.get("isError"), response
    return response["structuredContent"]


def test_baseline_run_reader_exposes_readable_implementation_snapshot(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        _, manifest = _accept(runtime, lifecycle, memory, handle, evidence)
        graph = runtime.owners.research_graph
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        expected = next(entry for entry in manifest.entries if entry.role == "implementation")
        assert runtime.owners.research_memory.query_asset_version(expected.binding.version_ref)

        call = _channel(runtime, quest)
        discovered = _accepted(call, "research_graph.baselines.page", query="primary")
        baseline = discovered["items"][0]["baseline_ref"]
        facts = graph.query_target_formal_results(handle.target_ref)
        with runtime._database.read() as connection:
            committed_baseline = connection.execute(
                text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
                {"ref": facts[0]["variant_run"]["variant_ref"]},
            ).scalar_one()
        assert baseline == committed_baseline
        selected = _accepted(call, "research_graph.baselines.read", baseline_ref=baseline, section="runs")
        runs = selected["result"]["reusable_entities"]
        run = runs["items"][0]
        assert run["reader"]["operation_id"] == "research_graph.formal_results.read"
        lineage = _accepted(call, run["reader"]["operation_id"], **run["reader"]["arguments"])["result"]["items"][0]
        assert lineage["variant_run"]["implementation_revision_ref"] == manifest.implementation_revision_ref
        implementations = lineage.get("implementation_artifacts", [])
        assert [item["version_ref"] for item in implementations] == [expected.binding.version_ref], (
            "The Baseline run resolves an implementation revision, but exposes no reader "
            "for its accepted managed code snapshot."
        )
        reader = implementations[0]["reader"]
        assert reader["operation_id"] == "research_memory.content.read"
        local_implementation = (workspace / "implementation").resolve()
        assert local_implementation.is_relative_to(tmp_path.resolve())
        shutil.rmtree(local_implementation)
        content = _accepted(call, reader["operation_id"], **reader["arguments"])
        assert content["kind"] == "directory"
        assert any(entry["path"] == "train.py" for entry in content["entries"])
        file_content = _accepted(call, reader["operation_id"], **reader["arguments"], entry_path="train.py")
        assert file_content["text"] == "print('train')\n"

        foreign_call = _channel(runtime, "foreign-quest")
        absent = _accepted(foreign_call, run["reader"]["operation_id"], **run["reader"]["arguments"])
        assert absent["status"] == "not_found" and absent["result"] is None
        denied = foreign_call(reader["operation_id"], **reader["arguments"])
        assert denied.get("isError"), denied
        assert "asset_quest_scope_invalid" in str(denied), denied
    finally:
        runtime.close()


def test_each_run_exposes_only_its_selected_implementation_snapshots(tmp_path):
    def select_both(document):
        document["runs"].append({
            "run_key": "combined", "status": "executed", "summary": "Combined v1 and v2",
            "implementation_paths": ["implementation/v1", "implementation/v2"],
            "checkpoint_paths": [], "evaluations": [],
        })

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, select_both)
    try:
        frozen = finalizer.finalize(handle=handle, evidence=evidence)
        manifest = memory.query(frozen.manifest_ref)
        graph = runtime.owners.research_graph
        graph.accept_target_commit_from_root_completion(
            completion=lifecycle.query_completion(handle.target_ref), manifest=manifest,
            result_document=manifest.result_document, idempotency_key="implementation-navigation")
        authority = graph.query_target_measurement_domain_authority(handle.target_ref)
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        call = _channel(runtime, quest)
        discovered = _accepted(call, "research_graph.baselines.page", query="combined")
        baseline = discovered["items"][0]["baseline_ref"]
        selected = _accepted(call, "research_graph.baselines.read", baseline_ref=baseline, section="runs")
        runs = {item["run_key"]: item for item in selected["result"]["reusable_entities"]["items"]}
        assert set(runs) == {"first", "second", "combined"}
        entries = {entry.declared_relative_path: entry for entry in manifest.entries if entry.role == "implementation"}
        expected = {
            "first": [entries["implementation/v1"]],
            "second": [entries["implementation/v2"]],
            "combined": [entries["implementation/v1"], entries["implementation/v2"]],
        }
        revisions = {}
        for key, run in runs.items():
            lineage = _accepted(call, run["reader"]["operation_id"], **run["reader"]["arguments"])["result"]["items"][0]
            implementations = lineage.get("implementation_artifacts", [])
            assert {item["version_ref"] for item in implementations} == {
                entry.binding.version_ref for entry in expected[key]}, key
            assert len(implementations) == len(expected[key]), key
            revisions[key] = lineage["variant_run"]["implementation_revision_ref"]
            assert (lineage["evaluation_attempt"] is not None) is (key == "second")
            for item in implementations:
                assert "content_hash" not in item
                content = _accepted(call, item["reader"]["operation_id"], **item["reader"]["arguments"])
                assert any(entry["path"] == "calculate.py" for entry in content["entries"])
                file_content = _accepted(call, item["reader"]["operation_id"], **item["reader"]["arguments"], entry_path="calculate.py")
                assert file_content["text"]
        assert len(set(revisions.values())) == 3

        target = _accepted(call, "research_graph.target_formal_results.read", target_ref=handle.target_ref)
        assert {item["run_key"]: {entry["version_ref"] for entry in item["implementation_artifacts"]}
                for item in target["items"]} == {
            key: {entry.binding.version_ref for entry in entries} for key, entries in expected.items()}
        for fact in target["items"]:
            assert all(entry["reader"]["operation_id"] == "research_memory.content.read"
                       for entry in fact["implementation_artifacts"])
    finally:
        runtime.close()
