"""Follow resource indexes to immutable, paged directory contents over MCP."""
import base64
from pathlib import Path
import shutil

import pytest

from meta_research.environment_operations import environment_operations
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.research_content import research_content_operations
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import _dataset_operations, effects_reconcile_operation
from test_dataset_effect_scope_recovery import _scope
from test_public_plan_stage import _confirm_direct_quest
from test_root_workspace import _make


def _channel(runtime, quest):
    del quest
    graph, memory, agent, human = (runtime.owners.research_graph, runtime.owners.research_memory,
                                  runtime.owners.agent_runtime, runtime.owners.human_collaboration)
    admitted = runtime.idea_stage.start("resource-nav")
    run = agent.query_idea_stage_run(admitted["stage_run_request"]["request_ref"])
    assert run is not None
    base_operations = (*_dataset_operations(graph, agent, human), *environment_operations(graph, agent, human),
        *research_content_operations(research_graph=graph, research_memory=memory,
            agent_runtime=agent, human_collaboration=human))
    operations = (
        *base_operations,
        effects_reconcile_operation(
            agent_runtime=agent,
            research_graph=graph,
            research_memory=memory,
            human_collaboration=human,
        ),
    )
    gateway = SemanticMcpGateway(operations)
    channel, _ = gateway.issue_channel(run_ref=run.run_ref, attempt_ref=run.attempt_ref,
        root_session_ref=run.root_session_ref, fence_ref=run.fence_ref,
        capability_binding_hash=run.runtime_binding_hash, root_kind="idea", phase="primary",
        operation_ids=tuple(item.semantic_operation_id for item in operations))

    def call(operation, **arguments):
        _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1,
            "method": "tools/call", "params": {"name": operation, "arguments": arguments}})
        return response["result"]
    return call


def _foreign_channel(runtime, quest):
    graph, memory, agent, human = (runtime.owners.research_graph, runtime.owners.research_memory,
                                  runtime.owners.agent_runtime, runtime.owners.human_collaboration)
    scope = _scope(runtime, quest_ref=quest, run_ref="foreign:" + quest, root_ref="foreign-root:" + quest)
    base_operations = (*_dataset_operations(graph, agent, human), *environment_operations(graph, agent, human),
        *research_content_operations(research_graph=graph, research_memory=memory,
            agent_runtime=agent, human_collaboration=human))
    operations = (
        *base_operations,
        effects_reconcile_operation(
            agent_runtime=agent,
            research_graph=graph,
            research_memory=memory,
            human_collaboration=human,
        ),
    )
    gateway = SemanticMcpGateway(operations)
    channel, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind="companion", phase="primary",
        operation_ids=tuple(item.semantic_operation_id for item in operations))

    def call(operation, **arguments):
        _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1,
            "method": "tools/call", "params": {"name": operation, "arguments": arguments}})
        return response["result"]
    return call


def _read(call, operation, **arguments):
    response = call(operation, **arguments)
    assert not response.get("isError"), response
    return response["structuredContent"]


@pytest.mark.parametrize("resource", ["datasets", "environments"])
def test_index_keeps_two_directory_versions_readable_entry_by_entry(tmp_path, resource):
    runtime = _make(tmp_path / "runtime")
    try:
        confirmed = _confirm_direct_quest(runtime)
        quest, question = confirmed["quest_ref"], confirmed["question_ref"]
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        call = _channel(runtime, quest)
        prefix = "research_graph." + resource
        directory = tmp_path / "original"
        directory.mkdir()
        (directory / "nested").mkdir()
        (directory / "nested" / "binary.bin").write_bytes(b"\x00\xff\x01\x80\x02")
        expected = {}
        asset = None
        dataset = (_read(call, prefix + ".register", effect_id="identity", semantic_key="navigation:directory",
            name="Nested observations", meaning="Two exact collections") ["result"] if resource == "datasets" else None)
        for ordinal in (1, 2):
            note = f"retained collection {ordinal}\n".encode()
            (directory / "notes.txt").write_bytes(note)
            change = None if asset is None else {
                "kind": "substantive_change", "expected_revision": memory.query_asset_lifecycle(asset.asset_ref)["revision"],
                "predecessor_version_ref": asset.version_ref, "explanation": "A new collection changes the notes."}
            accepted = memory.submit_asset_intake(AssetIntakeRequest(source_kind="directory", custody_mode="managed",
                source_locator=str(directory), display_name="nested-collection", asset_ref=None if asset is None else asset.asset_ref,
                change=change), idempotency_key=f"directory-{ordinal}")
            asset = accepted.asset
            assert asset is not None
            binding = asset.as_binding()
            graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest, idempotency_key=f"scope-{ordinal}")
            if resource == "datasets":
                indexed = _read(call, prefix + ".register_version", effect_id=f"version-{ordinal}",
                    dataset_ref=dataset["dataset_ref"], version_label=str(ordinal), meaning=f"Collection {ordinal}",
                    selections=[{"asset_binding": binding.as_dict(), "path": None}])["result"]
                _read(call, prefix + ".reference", effect_id=f"use-{ordinal}", question_ref=question,
                    dataset_version_ref=indexed["dataset_version_ref"])
                ref = indexed["dataset_version_ref"]
            else:
                indexed = _read(call, prefix + ".register", effect_id=f"snapshot-{ordinal}",
                    semantic_key="navigation:directory", name="Nested simulator resources", meaning=f"Snapshot {ordinal}",
                    source="Managed original directory", selections=[{"asset_binding": binding.as_dict(), "path": None}])["result"]
                ref = indexed["environment_ref"]
            expected[ref] = (asset.version_ref, note)

        assert directory.resolve().is_relative_to(tmp_path.resolve())
        shutil.rmtree(directory)
        identity = _read(call, prefix + ".page", query="navigation:directory")
        if resource == "datasets":
            assert [item["dataset_ref"] for item in identity["items"]] == [dataset["dataset_ref"]]
            versions = _read(call, prefix + ".page", dataset_ref=identity["items"][0]["dataset_ref"])["items"]
            ref_field = "dataset_version_ref"
        else:
            versions = identity["items"]
            ref_field = "environment_ref"
        assert {item[ref_field] for item in versions} == set(expected)
        for version in versions:
            ref = version[ref_field]
            exact = _read(call, prefix + ".read", **{ref_field: ref})["result"]
            if resource == "datasets":
                item, = exact["selection_readers"]
                args = item["reader"]["arguments"]
                assert {k: v for k, v in args.items() if k != "selection_path"} == {"source_ref": ref, "version_ref": expected[ref][0]}
                assert args.get("selection_path") is None
            else:
                # The Environment page contract documents this exact binding route.
                args = {"source_ref": exact["environment_ref"], "version_ref": exact["asset_bindings"][0]["version_ref"]}
                assert args == {"source_ref": ref, "version_ref": expected[ref][0]}
            paths = []
            pending_dirs = [None]
            while pending_dirs:
                current_dir = pending_dirs.pop(0)
                offset = 0
                while True:
                    page_args = {**args, "offset": offset, "limit": 1}
                    if current_dir is not None:
                        page_args["entry_path"] = current_dir
                    page = _read(call, "research_memory.content.read", **page_args)
                    assert page["kind"] == "directory" and page["offset_unit"] == "entries"
                    for item in page["entries"]:
                        if item["kind"] == "directory":
                            pending_dirs.append(item["path"])
                        else:
                            paths.append(item["path"])
                    if page["next_offset"] is None:
                        break
                    offset = page["next_offset"]
            assert set(paths) == {"notes.txt", "nested/binary.bin"}
            for path in paths:
                data = b""
                offset = 0
                while True:
                    page = _read(call, "research_memory.content.read", **args, entry_path=path, offset=offset, limit=3)
                    if page["text"] is None:
                        data = Path(page["access_path"]).read_bytes()
                        assert page["complete"] is True and page["next_offset"] is None
                        break
                    data += page["text"].encode()
                    if page["complete"]:
                        break
                    offset = page["next_offset"]
                assert data == (expected[ref][1] if path == "notes.txt" else b"\x00\xff\x01\x80\x02")
            foreign = _foreign_channel(runtime, "foreign-resources-quest")
            assert _read(foreign, prefix + ".read", **{ref_field: ref})["status"] == "not_found"
            assert foreign("research_memory.content.read", **args)["isError"]
    finally:
        runtime.close()
