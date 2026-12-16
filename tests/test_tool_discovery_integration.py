"""Discover and call tools through admitted Bundle roots and public MCP HTTP."""
from fastapi.testclient import TestClient

from meta_research.web import create_app
from test_root_human_request_lifecycle import (
    _bundle_root_channel,
    _initialized_child,
    _open_arguments,
    _runtime,
    _structured,
    _tool_call,
)


def test_bundle_review_channel_discovers_only_its_grant_and_revocation_is_live(tmp_path):
    runtime = _runtime(tmp_path / "review-discovery")
    try:
        run, _root_channel = _bundle_root_channel(runtime)
        operations = (
            "tools.catalog.page", "tools.contracts.read", "research_graph.datasets.page",
        )
        channel = runtime.harnesses.issue_resident_mcp_channel(
            run_ref=run.run_ref, attempt_ref=run.attempt_ref,
            root_session_ref=run.root_session_ref, fence_ref=run.fence_ref,
            capability_binding_hash=run.runtime_binding_hash,
            operation_ids=operations, root_kind="bundle", phase="review",
            subject_policy="review_tree",
        )
        with TestClient(create_app(runtime, base_url="http://testserver",
                                   control_key="control-key")) as client:
            headers = _initialized_child(client, channel.connection.token)

            def call(name, arguments):
                return _tool_call(client, headers, operation_id=name,
                                  arguments=arguments, request_id=10)

            # A known reader works before either discovery operation is called.
            assert call("tools.call", {"operation_id": "research_graph.datasets.page", "arguments": {}})["isError"] is False
            assert call("research_graph.datasets.page", {})["isError"] is False
            catalog = _structured(call("tools.catalog.page", {"view": "operations"}))
            assert {item["operation_id"] for item in catalog["items"]} == set(operations)
            listed = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 11, "method": "tools/list",
            })
            assert listed.status_code == 200
            tools = {tool["name"]: tool for tool in listed.json()["result"]["tools"]}
            contract = _structured(call("tools.contracts.read", {
                "operation_id": "research_graph.datasets.page",
            }))
            assert set(tools) == {"tools.catalog.page", "tools.contracts.read", "tools.call"}
            assert contract["inputSchema"]["type"] == "object"
            assert contract["outputSchema"]["type"] == "object"
            invalid = call("tools.call", {"operation_id": "research_graph.datasets.page",
                                         "arguments": {"limit": 0}})
            assert invalid["structuredContent"]["code"] == "semantic_input_schema_mismatch"
            assert call("tools.call", {"operation_id": "research_graph.datasets.page",
                                       "arguments": {"limit": 1}})["isError"] is False

            # The full root has this effect; the review channel never inherits it.
            for name, arguments in (
                ("tools.contracts.read", {"operation_id": "research_graph.datasets.register"}),
                ("research_graph.datasets.register", {}),
                ("tools.call", {"operation_id": "research_graph.datasets.register", "arguments": {}}),
            ):
                denied = call(name, arguments)
                assert denied["isError"] is True
                assert denied["structuredContent"]["code"] == "capability_unavailable"

            runtime.harnesses.revoke_resident_mcp_channel(channel)
            for name, arguments in (
                ("tools.catalog.page", {}),
                ("tools.contracts.read", {"operation_id": "research_graph.datasets.page"}),
                ("research_graph.datasets.page", {}),
                ("tools.call", {"operation_id": "research_graph.datasets.page", "arguments": {}}),
            ):
                revoked = client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                })
                assert revoked.status_code == 401
                assert revoked.json()["error"]["code"] == "mcp_channel_authentication_required"
    finally:
        runtime.close()


def test_bundle_discovery_tracks_human_wait_and_same_root_resume(tmp_path):
    runtime = _runtime(tmp_path / "waiting-discovery")
    try:
        run, channel = _bundle_root_channel(runtime)
        with TestClient(create_app(runtime, base_url="http://testserver",
                                   control_key="control-key")) as client:
            headers = _initialized_child(client, channel.connection.token)

            def call(name, arguments):
                return _tool_call(client, headers, operation_id=name,
                                  arguments=arguments, request_id=20)

            def collect_catalog_pages(**extra):
                all_items = []
                offset = 0
                catalog_hash = None
                while True:
                    args = {"view": "operations", "limit": 25, "offset": offset, **extra}
                    if catalog_hash is not None:
                        args["catalog_hash"] = catalog_hash
                    page = _structured(call("tools.catalog.page", args))
                    if catalog_hash is None:
                        catalog_hash = page["catalog_hash"]
                    all_items.extend(page["items"])
                    if page["next_offset"] is None:
                        return all_items, catalog_hash
                    offset = page["next_offset"]

            before_items, before_catalog_hash = collect_catalog_pages()
            before_ids = {item["operation_id"] for item in before_items}
            assert all(not op.endswith(".reconcile") for op in before_ids)
            before_with_reconcile_items, _ = collect_catalog_pages(include_reconcile=True)
            before_with_reconcile_ids = {item["operation_id"] for item in before_with_reconcile_items}
            first_page = _structured(call("tools.catalog.page", {"view": "operations", "limit": 1}))
            assert first_page["next_offset"] == 1
            reader = "research_graph.datasets.page"
            assert reader in before_ids
            opened = _structured(call("tools.call", {"operation_id": "human_request.open",
                "arguments": _open_arguments("wait-for-required-material", "offline_action")}))
            assert opened["operation_binding"]["task_ref"] == run.run_ref
            assert opened["condition"]["request_status"] == "open"
            assert opened["task_yield"]["status"] == "yielded"

            waiting_items, waiting_catalog_hash = collect_catalog_pages()
            waiting_ids = {item["operation_id"] for item in waiting_items}
            assert waiting_ids < before_with_reconcile_ids
            assert {"tools.catalog.page", "tools.contracts.read",
                    "effects.reconcile"} <= waiting_ids
            assert reader not in waiting_ids
            assert "human_request.open" not in waiting_ids
            assert waiting_catalog_hash != before_catalog_hash
            stale_page = call("tools.catalog.page", {
                "view": "operations",
                "offset": first_page["next_offset"], "limit": 1,
                "catalog_hash": first_page["catalog_hash"],
            })
            assert stale_page["isError"] is True
            assert stale_page["structuredContent"]["code"] == "tool_catalog_changed"
            listed = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 22, "method": "tools/list",
            })
            assert listed.status_code == 200
            assert {tool["name"] for tool in listed.json()["result"]["tools"]} == {"tools.catalog.page", "tools.contracts.read", "tools.call"}
            contract = _structured(call("tools.contracts.read", {
                "operation_id": "effects.reconcile",
            }))
            assert contract["name"] == "effects.reconcile"
            denied_contract = call("tools.contracts.read", {"operation_id": reader})
            assert denied_contract["isError"] is True
            assert denied_contract["structuredContent"]["code"] == "capability_unavailable"
            denied_reader = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 21, "method": "tools/call",
                "params": {"name": "tools.call", "arguments": {"operation_id": reader, "arguments": {}}},
            })
            assert denied_reader.status_code == 200
            assert denied_reader.json()["result"]["isError"] is True
            assert denied_reader.json()["result"]["structuredContent"]["code"] == "runtime_run_suspended"
            for invalid_identity in ([], {}, None):
                malformed = client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 23, "method": "tools/call",
                    "params": {"name": "tools.call", "arguments": {
                        "operation_id": invalid_identity, "arguments": {}}},
                })
                assert malformed.status_code == 200
                assert malformed.json()["result"]["isError"] is True
                assert malformed.json()["result"]["structuredContent"]["code"] == "runtime_run_suspended"
            reconciled = _structured(call("tools.call", {"operation_id": "effects.reconcile",
                "arguments": {"operation_id": "human_request.open", "effect_id": "wait-for-required-material"}}))
            assert reconciled["request_ref"] == opened["request_ref"]

            # A real HC response releases this exact root without inventing a new grant.
            response = runtime.owners.human_collaboration.respond_to_human_request(
                opened["request_ref"], decision="deferred",
                facts={"safe_route": "continue_independent_work"},
                note="Continue independent work while this material remains unavailable.",
                idempotency_key="resume-discovery-root",
            )
            assert response["decision"] == "deferred"
            resumed_items, _ = collect_catalog_pages()
            assert {item["operation_id"] for item in resumed_items} == before_ids
            assert call(reader, {})["isError"] is False
            assert call("tools.call", {"operation_id": reader, "arguments": {}})["isError"] is False
    finally:
        runtime.close()
