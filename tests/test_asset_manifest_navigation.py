"""Accepted Target content stays discoverable through the shared asset directory."""
from types import SimpleNamespace

import pytest

from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.research_content import read_content, research_content_operations
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import effects_reconcile_operation
from meta_research.target_run_finalizer import TargetRunFinalizer
from test_dataset_effect_scope_recovery import _scope
from test_root_formal_entities import _accept
from test_target_root_finalizer import _EvidenceReader, _root_finalizer_fixture


def _channel(runtime, question):
    graph, memory, agent = (
        runtime.owners.research_graph,
        runtime.owners.research_memory,
        runtime.owners.agent_runtime,
    )
    scope = _scope(runtime, quest_ref=question.quest_ref, run_ref="assets:" + question.quest_ref,
                   root_ref=question.question_ref)
    base_operations = research_content_operations(
        research_graph=graph,
        research_memory=memory,
        agent_runtime=agent,
        human_collaboration=runtime.owners.human_collaboration,
    )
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
    channel_conn, _ = gateway.issue_channel(
        run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind="companion", phase="primary",
        operation_ids=tuple(operation.semantic_operation_id for operation in operations),
    )

    def call(operation, **arguments):
        _, response = gateway.dispatch(
            channel_conn.token,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": operation, "arguments": arguments}},
        )
        return response["result"]

    return None, call


def test_asset_directory_finds_exact_accepted_target_implementation(tmp_path):
    runtime, lifecycle, memory, authority, handle, _, evidence = _root_finalizer_fixture(tmp_path)
    try:
        graph = runtime.owners.research_graph
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        _, call = _channel(runtime, SimpleNamespace(quest_ref=quest, question_ref="asset-directory-root"))
        TargetRunFinalizer(lifecycle=lifecycle, memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence), measurement_authority=graph).finalize(
                handle=handle, evidence=evidence)
        pending = call("research_memory.assets.page", query="target-root-artifact-0000")
        assert not pending.get("isError"), pending
        assert pending["structuredContent"]["items"] == []
        _, manifest = _accept(runtime, lifecycle, memory, handle, evidence)
        implementation = next(entry for entry in manifest.entries if entry.role == "implementation")
        binding = implementation.binding
        content = read_content(graph, runtime.owners.research_memory, quest_ref=quest,
                               source_ref=binding.version_ref, version_ref=binding.version_ref)
        assert content["version_ref"] == binding.version_ref and "content_hash" not in content
        response = call("research_memory.assets.page", query="target-root-artifact-0000", limit=25)
        assert not response.get("isError"), response
        page = response["structuredContent"]
        assert page["next_offset"] is None
        assert binding.version_ref in [item["asset"]["version_ref"] for item in page["items"]], (
            "The exact accepted Target code is readable in this Quest but absent from its asset directory."
        )
        selected = page["items"][0]
        reader = selected["reader"]
        exact = call(reader["operation_id"], **reader["arguments"])
        assert not exact.get("isError"), exact
        assert exact["structuredContent"]["version_ref"] == binding.version_ref
        assert "content_hash" not in exact["structuredContent"]

        # Only the original version belongs to this accepted Target. A newer
        # version in the same RM family must not replace it in discovery.
        asset_memory = runtime.owners.research_memory
        status = asset_memory.query_asset_status(binding.asset_ref)
        newer = asset_memory.submit_asset_intake(AssetIntakeRequest(
            source_kind="text", custody_mode="managed", display_name="unshared-updated-code.txt",
            content=b"A later version outside the Target's accepted snapshot.", asset_ref=binding.asset_ref,
            change={"kind": "supplement", "predecessor_version_ref": binding.version_ref,
                    "expected_revision": status["revision"], "explanation": "A separate later revision."}),
            idempotency_key="unshared-code-version")
        assert newer.asset is not None, newer
        with pytest.raises(OwnerConflict, match="asset_quest_scope_invalid"):
            graph.verify_asset_quest_scope(newer.asset.version_ref, quest_ref=quest)
        response = call("research_memory.assets.page", query="target-root-artifact-0000", limit=1)
        assert not response.get("isError"), response
        selected = response["structuredContent"]["items"][0]
        assert selected["asset"]["version_ref"] == binding.version_ref
        assert selected["lifecycle"]["version_ref"] == binding.version_ref
        assert selected["lifecycle"]["state"] == "superseded"
        hidden = call("research_memory.assets.page", query="unshared-updated-code")
        assert not hidden.get("isError"), hidden
        assert hidden["structuredContent"]["items"] == []

        refs, offset = [], 0
        while True:
            response = call("research_memory.assets.page", offset=offset, limit=1)
            assert not response.get("isError"), response
            page = response["structuredContent"]
            refs.extend(item["asset"]["asset_ref"] for item in page["items"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        assert binding.asset_ref in refs and len(refs) == len(set(refs))
        _, foreign = _channel(runtime, SimpleNamespace(quest_ref="foreign-asset-quest", question_ref="foreign-root"))
        assert foreign("research_memory.assets.page")["structuredContent"]["items"] == []

        # A separately accepted family role deliberately grants the existing
        # broader family scope. Its directory entry remains unique and current.
        graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest,
                                idempotency_key="explicit-code-family")
        response = call("research_memory.assets.page", query="unshared-updated-code")
        assert not response.get("isError"), response
        entries = response["structuredContent"]["items"]
        assert len(entries) == 1
        assert entries[0]["asset"]["version_ref"] == newer.asset.version_ref
    finally:
        runtime.close()
