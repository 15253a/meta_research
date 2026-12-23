"""Wave 2 PR-2B regression tests: Tool-Surface Convergence without weakening security."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from meta_research.composition import build_production_runtime
from meta_research.errors import DomainRejected
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.paths import prepare_data_root
from meta_research.power_inhibitors import OperatorAttestedPowerInhibitor
from meta_research.semantic_mcp import SemanticMcpGateway, SemanticOperation
from meta_research.semantic_owner_gateway import ROOT_AGENT_SEMANTIC_OPERATION_IDS
from meta_research.tool_navigation import operation_summary


def _dispatch(gateway, token: str, method: str, params: dict | None = None):
    msg = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        msg["params"] = params
    status, response = gateway.dispatch(token, msg)
    assert status == 200, response
    return response["result"]


def _call(gateway, token: str, name: str, arguments: dict | None = None):
    return _dispatch(gateway, token, "tools/call", {"name": name, "arguments": arguments or {}})


def _accepted(result: dict) -> dict:
    assert result["isError"] is False, result
    return result["structuredContent"]


# ---------------------------------------------------------------------------
# 1. Reader Format 4-in-1 (canonical + 3 legacy forms) & canonical nav readers
# ---------------------------------------------------------------------------


def test_1_reader_format_4in1_and_canonical_navigation_readers():
    from meta_research.tool_navigation import normalize_reader_call

    op = SemanticOperation(
        "sample.echo.read",
        "sample",
        "Echo exact arguments for testing.",
        lambda ctx, args: {"op": ctx.operation_id, "ref": args["ref"], "n": args.get("n", 0)},
        {
            "type": "object",
            "required": ["ref"],
            "additionalProperties": False,
            "properties": {
                "ref": {"type": "string", "minLength": 1},
                "n": {"type": "integer", "minimum": 0, "default": 0},
            },
        },
        {"type": "object"},
    )
    gateway = SemanticMcpGateway((op,))
    conn, _ = gateway.issue_channel(
        run_ref="r1",
        attempt_ref="a1",
        root_session_ref="s1",
        fence_ref="f1",
        capability_binding_hash="a" * 64,
        operation_ids=gateway.operation_ids,
        root_kind="idea",
        phase="primary",
    )

    # All 4 reader formats work seamlessly through tools.call AND normalize_reader_call.
    formats = [
        {"operation_id": "sample.echo.read", "arguments": {"ref": "doc-1", "n": 1}},
        {"operation": "sample.echo.read", "arguments": {"ref": "doc-1", "n": 2}},
        {"operation": "sample.echo.read", "args": {"ref": "doc-1", "n": 3}},
        {"operation": "sample.echo.read", "ref": "doc-1", "n": 4},
        {"operation_id": "sample.echo.read", "ref": "doc-1", "n": 5},
    ]
    for idx, payload in enumerate(formats, start=1):
        norm = normalize_reader_call(payload)
        assert norm == {"operation_id": "sample.echo.read", "arguments": {"ref": "doc-1", "n": idx}}
        res = _accepted(_call(gateway, conn.token, "tools.call", payload))
        assert res == {"op": "sample.echo.read", "ref": "doc-1", "n": idx}

    # Conflicting / malformed descriptors still fail closed with semantic_input_schema_mismatch.
    for bad in (
        {},
        {"operation_id": "sample.echo.read", "operation": "sample.echo.read", "arguments": {"ref": "x"}},
        {"operation_id": "sample.echo.read", "arguments": {"ref": "x"}, "args": {"ref": "x"}},
        {"operation_id": "sample.echo.read", "arguments": "not-an-object"},
        {"operation_id": "sample.echo.read", "arguments": {"ref": "x"}, "stray": 1},
    ):
        err = _call(gateway, conn.token, "tools.call", bad)
        assert err["isError"] is True, bad
        assert err["structuredContent"]["code"] == "semantic_input_schema_mismatch"

    # Generated readers from tool_navigation & tools.catalog.page use canonical {operation_id, arguments}.
    overview = _accepted(_call(gateway, conn.token, "tools.catalog.page", {}))
    for purpose_entry in overview["purposes"]:
        assert set(purpose_entry["reader"]) == {"operation_id", "arguments"}
        assert purpose_entry["reader"]["operation_id"] == "tools.catalog.page"
    ops_page = _accepted(_call(gateway, conn.token, "tools.catalog.page", {"purpose": "Other"}))
    for item in ops_page["items"]:
        assert set(item["contract_reader"]) == {"operation_id", "arguments"}
        assert item["contract_reader"]["operation_id"] == "tools.contracts.read"
        # Follow contract_reader directly via tools.call!
        contract = _accepted(_call(gateway, conn.token, "tools.call", item["contract_reader"]))
        assert contract["operation_id"] == item["operation_id"]
    for topic_entry in ops_page["topics"]:
        assert set(topic_entry["reader"]) == {"operation_id", "arguments"}
        assert topic_entry["reader"]["operation_id"] == "tools.catalog.page"


# ---------------------------------------------------------------------------
# 2A. tools.catalog.page(detail=True) inline compact schema + catalog_hash
# ---------------------------------------------------------------------------


def test_2a_catalog_page_detail_inline_compact_schema_and_hash():
    op = SemanticOperation(
        "research_graph.sample.page",
        "research_graph",
        "Search sample items with filters.",
        lambda _ctx, _args: {"items": []},
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["mode"],
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["fast", "exact"],
                    "description": "Very verbose prose explanation that should be stripped in compact detail.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 12,
                    "description": "Verbose description of limit parameter.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "description": "Tag label prose."},
                },
            },
        },
        {"type": "object"},
        return_description="Returns paginated items with next_offset and exact readers.",
    )
    gateway = SemanticMcpGateway((op,))
    conn, _ = gateway.issue_channel(
        run_ref="r1",
        attempt_ref="a1",
        root_session_ref="s1",
        fence_ref="f1",
        capability_binding_hash="b" * 64,
        operation_ids=gateway.operation_ids,
        root_kind="idea",
        phase="primary",
    )

    brief = _accepted(_call(gateway, conn.token, "tools.catalog.page", {"view": "operations", "limit": 10}))
    detailed = _accepted(
        _call(gateway, conn.token, "tools.catalog.page", {"view": "operations", "limit": 10, "detail": True})
    )
    assert brief["catalog_hash"] != detailed["catalog_hash"]

    brief_item = next(i for i in brief["items"] if i["operation_id"] == "research_graph.sample.page")
    detail_item = next(i for i in detailed["items"] if i["operation_id"] == "research_graph.sample.page")
    assert "input_schema" not in brief_item
    assert "returns" not in brief_item

    schema = detail_item["input_schema"]
    assert schema["required"] == ["mode"]
    assert schema["properties"]["mode"] == {"type": "string", "enum": ["fast", "exact"]}
    assert schema["properties"]["limit"]["type"] == "integer"
    assert schema["properties"]["limit"]["default"] == 12
    assert schema["properties"]["limit"]["minimum"] == 1
    assert schema["properties"]["limit"]["maximum"] == 50
    assert "description" not in schema["properties"]["mode"]
    assert "description" not in schema["properties"]["limit"]
    assert detail_item["returns"] == "Returns paginated items with next_offset and exact readers"


# ---------------------------------------------------------------------------
# 2B. research_pagination.bind_page cursor & optional query_revision
# ---------------------------------------------------------------------------


def test_2b_pagination_cursor_and_optional_query_revision_with_strict_mismatch_check():
    from meta_research.research_pagination import bind_page, decode_page_cursor, encode_page_cursor

    scope = {"entry": "questions", "quest_ref": "q:1"}
    rev1 = bind_page(scope, ["r1", "r2"], offset=0)

    # Omitting query_revision on offset > 0 succeeds when data is unchanged (optional qrev_).
    assert bind_page(scope, ["r1", "r2"], offset=12) == rev1

    # Opaque cursor round-trips offset + query_revision and verifies revision strictly.
    cursor = encode_page_cursor(offset=12, query_revision=rev1, extra={"entry_kind": "inputs"})
    decoded = decode_page_cursor(cursor)
    assert decoded["offset"] == 12
    assert decoded["query_revision"] == rev1
    assert decoded["entry_kind"] == "inputs"
    assert bind_page(scope, ["r1", "r2"], offset=12, cursor=cursor) == rev1

    # Explicit stale query_revision OR stale cursor MUST strictly raise precondition.failed.
    with pytest.raises(DomainRejected, match="precondition.failed"):
        bind_page(scope, ["r1", "r2", "r3"], offset=12, query_revision=rev1)
    with pytest.raises(DomainRejected, match="precondition.failed"):
        bind_page(scope, ["r1", "r2", "r3"], offset=12, cursor=cursor)

    # Corrupted cursor fails closed.
    with pytest.raises(OwnerConflict, match="research_cursor_invalid"):
        decode_page_cursor("not-a-valid-cursor")


# ---------------------------------------------------------------------------
# 3A. human_interaction.read across all 5 entry_kinds + cursor + legacy wrappers
# ---------------------------------------------------------------------------


def test_3a_human_interaction_read_all_five_entry_kinds_cursor_and_legacy_forwarding(tmp_path):
    from meta_research.human_reply import ProvidedReply
    from test_guidance_treatment_history import _multi_root_history
    from test_root_human_request_lifecycle import _open_arguments
    from test_root_workspace import _channel, _external_context
    from test_dataset_effect_scope_recovery import _scope

    runtime, quest, guide, observed_treatments = _multi_root_history(tmp_path / "hi")
    try:
        hc = runtime.owners.human_collaboration
        ar = runtime.owners.agent_runtime
        # Seed additional guidance so guidance cursor has 2+ items
        extra_guide = hc.submit_human_guidance(
            quest_ref=quest,
            original_text="Proactive guidance observation on biosignal calibration.",
            idempotency_key="hi-extra-guide",
        )
        # Seed 2 human requests with 2 responses on req-1 so we can paginate every kind with limit=1
        idea_scope = _scope(runtime, quest_ref=quest, run_ref="hi-idea-run", root_ref="hi-idea-sess")
        channel = _channel(runtime, _external_context(idea_scope))
        gw = runtime.harnesses._gateway
        # Companion external context cannot open human_request; open directly via AR owner for quest
        req_refs = []
        for idx in range(2):
            assertion = {"quest_ref": quest, "index": idx}
            opened = ar.open_human_request(
                request_kind="offline_action",
                obligation=f"Calibration check {idx}",
                business_purpose=f"Verify channel {idx}",
                target_assertion=assertion,
                acceptance_conditions=("Confirm calibration.",),
                direct_waiter={
                    "waiter_ref": f"hi-waiter:{idx}",
                    "generation": 1,
                    "target_assertion": assertion,
                    "wait_scope": "local",
                    "other_blockers": [],
                },
                quest_ref=quest,
                idempotency_key=f"hi-req-{idx}",
            )
            req_refs.append(opened["request_ref"])
        for r_idx in range(2):
            hc.respond_to_human_request(
                req_refs[0],
                reply=ProvidedReply(f"Calibration reply {r_idx}", {"reply_idx": r_idx}),
                idempotency_key=f"hi-reply-{r_idx}",
            )

        # 1. entry_kind="requests" paginated via opaque cursor
        req_p1 = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "requests", "limit": 1}))
        assert req_p1["entry_kind"] == "requests"
        assert len(req_p1["items"]) == 1
        assert req_p1["next_cursor"] is not None
        assert set(req_p1["items"][0]["reader"]) == {"operation_id", "arguments"}
        assert req_p1["items"][0]["reader"]["operation_id"] == "human_interaction.read"
        req_p2 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "requests", "limit": 1, "cursor": req_p1["next_cursor"],
            })
        )
        assert len(req_p2["items"]) == 1
        assert req_p2["items"][0]["request_ref"] != req_p1["items"][0]["request_ref"]

        # Exact request read via returned reader
        exact_req = _accepted(_call(gw, channel.connection.token, "tools.call", req_p1["items"][0]["reader"]))
        assert exact_req["complete"] is True
        assert json.loads(exact_req["text"])["request_ref"] == req_p1["items"][0]["request_ref"]

        # 2. entry_kind="responses" paginated via opaque cursor
        resp_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "responses", "request_ref": req_refs[0], "limit": 1,
            })
        )
        assert len(resp_p1["items"]) == 1 and resp_p1["next_cursor"] is not None
        resp_p2 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "responses", "request_ref": req_refs[0], "limit": 1, "cursor": resp_p1["next_cursor"],
            })
        )
        assert len(resp_p2["items"]) == 1
        assert resp_p2["items"][0]["response_ref"] != resp_p1["items"][0]["response_ref"]
        exact_resp = _accepted(_call(gw, channel.connection.token, "tools.call", resp_p1["items"][0]["reader"]))
        assert exact_resp["complete"] is True
        assert json.loads(exact_resp["text"])["response"]["response_ref"] == resp_p1["items"][0]["response_ref"]

        # 3. Removed entry_kind="inputs" fails closed with schema/parameter error
        inp_removed = _call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "inputs", "limit": 1})
        assert inp_removed["isError"] is True

        # 4. entry_kind="guidance" + exact guidance read
        guide_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "guidance", "limit": 1})
        )
        assert len(guide_p1["items"]) == 1
        exact_guide = _accepted(_call(gw, channel.connection.token, "tools.call", guide_p1["items"][0]["reader"]))
        assert exact_guide["complete"] is True
        guide_doc = json.loads(exact_guide["text"])
        assert guide_doc["constraint_ref"] == extra_guide["constraint_ref"]

        # 5. entry_kind="treatments" paginated via opaque cursor + exact treatment read
        tr_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "treatments",
                "constraint_ref": guide["constraint_ref"],
                "revision": guide["revision"],
                "limit": 1,
            })
        )
        assert len(tr_p1["items"]) == 1 and tr_p1["next_cursor"] is not None
        tr_p2 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "treatments",
                "constraint_ref": guide["constraint_ref"],
                "revision": guide["revision"],
                "limit": 1,
                "cursor": tr_p1["next_cursor"],
            })
        )
        assert len(tr_p2["items"]) == 1
        assert tr_p2["items"][0]["treatment_ref"] != tr_p1["items"][0]["treatment_ref"]
        exact_tr = _accepted(_call(gw, channel.connection.token, "tools.call", tr_p1["items"][0]["reader"]))
        tr_body = json.loads(exact_tr["text"])
        assert tr_body["understanding"] == "Consider the calibration."
        assert tr_body["delivery_ref"] in {t["delivery_ref"] for t in observed_treatments}

        # Stale cursor detection after Owner mutation
        gd_p1_cursor = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "guidance", "limit": 1})
        )["next_cursor"]
        assert gd_p1_cursor is not None
        hc.submit_human_guidance(quest_ref=quest, original_text="Late guidance invalidates cursor.", idempotency_key="late")
        stale = _call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "guidance", "limit": 1, "cursor": gd_p1_cursor,
        })
        assert stale["isError"] is True
        assert stale["structuredContent"]["code"] == "precondition.failed"

        # Deleted legacy 5 HC ops are no longer registered in the live gateway.
        for legacy_op in (
            "human_request.read",
            "human_request.responses.page",
            "human_collaboration.inputs.page",
            "human_collaboration.guidance.page",
            "human_collaboration.guidance.treatments.page",
        ):
            assert legacy_op not in gw._operations
            denied = _call(gw, channel.connection.token, legacy_op, {})
            assert denied["isError"] is True
            assert denied["structuredContent"]["code"] == "capability_unavailable"

        # 6. entry_kind="requests" status="open"|"closed" filter and entry_kind="materials" listing.
        open_reqs = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "requests", "status": "open", "limit": 10,
        }))
        assert len(open_reqs["items"]) == 2
        closed_reqs = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "requests", "status": "closed", "limit": 10,
        }))
        assert closed_reqs["items"] == []
        mats = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "materials", "limit": 10,
        }))
        assert mats["entry_kind"] == "materials"
        assert mats["quest_ref"] == quest
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3B. human_guidance.read idempotency by delivery_ref + resolves_receipts intact
# ---------------------------------------------------------------------------


def test_3b_human_guidance_read_idempotent_by_delivery_ref_and_resolves_receipts_intact(tmp_path):
    from test_guidance_scope_alignment import _confirm_guidance
    from test_human_guidance_providers import _tool, _tool_error
    from test_quest_goal_concurrent_roots import _ParallelBundle, _two_admitted_roots
    from test_target_root_finalizer import _current_bundle_runtime

    runtime = _current_bundle_runtime(tmp_path / "guidance-idemp", bundle_skill=_ParallelBundle())
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        quest_ref, admissions, target_refs = _two_admitted_roots(runtime)
        for target_ref in sorted(target_refs):
            launch = runtime.owners.agent_runtime.query_admitted_target_launch(target_ref)
            handle = runtime.target_run_authorities.agent_runtime.query_current_target_work_handle(target_ref)
            graph = runtime.owners.research_graph
            candidate = graph.query_target_candidate_projection(target_ref=target_ref).candidate
            formal_plan = graph.query_target_formal_plan_projection(graph_ref=launch.graph_ref).formal_plan
            runtime.target_root_lifecycle.activate(
                launch_ref=launch.launch_ref,
                handle=handle,
                candidate=candidate,
                formal_plan=formal_plan,
                idempotency_key="activate-wave2b-guidance:" + target_ref,
            )
        _confirm_guidance(
            runtime,
            quest_ref,
            {"kind": "quest", "quest_ref": quest_ref},
            strength=2,
            text="检查设备漂移并确认整体完成标准。",
        )
        adapter = runtime.harnesses._adapters["codex"]
        original_invoke = adapter.invoke
        observed = {}

        def invoke(invocation):
            if invocation.root_kind != "target":
                return original_invoke(invocation)
            token = invocation.mcp_token
            inbox = _tool(runtime, token, "human_guidance.read")
            delivery, = inbox["deliveries"]
            # Canonical reader works directly without requiring effect_id!
            assert delivery["reader"] == {
                "operation_id": "human_guidance.read",
                "arguments": {"delivery_ref": delivery["delivery_ref"]},
            }
            read1 = _tool(runtime, token, "human_guidance.read", delivery_ref=delivery["delivery_ref"])
            read2 = _tool(runtime, token, "human_guidance.read", delivery_ref=delivery["delivery_ref"])
            assert read1 == read2
            assert read1["full_read"] is True
            assert read1["received"] is True
            assert "receipt" not in read1 and read1["delivery_ref"] == delivery["delivery_ref"]

            # Undetermined assessment -> unread resolution MUST still fail closed until a fresh read observes it!
            base_fb = dict(
                delivery_ref=delivery["delivery_ref"],
                understanding="评估设备漂移影响。",
                changes="保留校准基线。",
                continuing_work="继续对照实验。",
                reasons="尚需确认整体目标影响。",
                disposition="considered",
            )
            uncertain = _tool(
                runtime, token, "human_guidance.feedback",
                **base_fb, effect_id="fb-uncertain", goal_impact="undetermined",
            )
            assert uncertain["goal_impact"] == "undetermined"
            from sqlalchemy import text as _sql_text

            with runtime._database.read() as _conn:
                raw_receipt = str(
                    _conn.execute(
                        _sql_text(
                            "SELECT receipt_json FROM hc_guidance_effects "
                            "WHERE kind = 'feedback' ORDER BY rowid DESC LIMIT 1"
                        )
                    ).scalar_one()
                )
            receipt_ref = str(json.loads(raw_receipt)["receipt"]["receipt_ref"])
            _tool_error(
                runtime, token, "human_guidance.feedback", "guidance_resolution_unread",
                **base_fb, effect_id="fb-resolve", goal_impact="none", resolves_receipts=[receipt_ref],
            )
            # Explicit fresh effect_id produces a new read receipt observing current goal_assessments!
            fresh_read = _tool(
                runtime, token, "human_guidance.read",
                delivery_ref=delivery["delivery_ref"], effect_id="fresh-read-after-assessment",
            )
            assert any(item["receipt_ref"] == receipt_ref for item in fresh_read["goal_assessments"])
            resolved = _tool(
                runtime, token, "human_guidance.feedback",
                **{**base_fb, "reasons": "复核后确认目标保持不变。"},
                effect_id="fb-resolve", goal_impact="none", resolves_receipts=[receipt_ref],
            )
            assert resolved == {
                "status": "accepted",
                "delivery_ref": delivery["delivery_ref"],
                "disposition": "considered",
                "goal_impact": "none",
            }
            observed["done"] = True
            return original_invoke(invocation)

        adapter.invoke = invoke
        runtime.harnesses.run_or_resume_target_root(
            admissions[0].run.request_ref,
            prompt="Verify guidance read idempotency and resolution receipts.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert observed.get("done") is True
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 4. materials.read optional observation_ref, copy TOCTOU fence, minimal feedback,
#    and Creation vs Manual dual authorization split
# ---------------------------------------------------------------------------


def test_4_materials_read_optional_obs_copy_toctou_minimal_feedback_and_creation_manual_split(tmp_path):
    from test_public_human_reply_delivery import _login, _open
    from test_public_plan_stage import _confirm_direct_quest
    from test_public_work_materials import _source
    from test_root_workspace import _make, _channel, _call as ws_call, _accepted as ws_accepted

    source = tmp_path / "reported.txt"
    source.write_text("Initial reported measurement: 42.0\n", encoding="utf-8")
    creation_src = tmp_path / "creation-doc.txt"
    creation_src.write_text("Creation phase source.", encoding="utf-8")
    manual_src = tmp_path / "manual-doc.txt"
    manual_src.write_text("Manual phase source.", encoding="utf-8")

    runtime = _make(tmp_path / "mat")
    try:
        _, context, opened = _open(runtime)
        channel = _channel(runtime, context)
        with TestClient(create_app_for_test(runtime)) as client:
            headers = _login(client, runtime)
            selection = client.get("/api/v1/server-materials/inspect", params={"path": str(source)}).json()
            reply = client.post(
                f"/api/v1/human-requests/{opened['request_ref']}/responses",
                headers=headers,
                json={"decision": "provided", "note": "Reported data.", "facts": {},
                      "materials": [{"kind": "server_reference", "selection": selection}]},
            )
            assert reply.status_code == 201, reply.text
            ref = reply.json()["delivery"]["work_materials"][0]["reference_ref"]

            # Research roots do NOT receive research_workspace.materials.{discover,read,copy};
            # reading goes through human_interaction.read(entry_kind="materials").
            for removed_op in (
                "research_workspace.materials.discover",
                "research_workspace.materials.read",
                "research_workspace.materials.copy",
            ):
                denied = ws_call(runtime, channel, removed_op)
                assert denied["isError"] is True
                assert denied["structuredContent"]["code"] == "capability_unavailable"
                if removed_op == "research_workspace.materials.copy":
                    assert denied["structuredContent"]["details"]["reason"] == "not_granted"

            # 1. human_interaction.read(entry_kind="materials") using public M1 key!
            read_auto = ws_accepted(ws_call(
                runtime, channel, "human_interaction.read",
                entry_kind="materials", reference_ref="M1", path="",
            ))
            assert read_auto["text"] == "Initial reported measurement: 42.0\n"
            computed_obs = read_auto["observation"]["observation_ref"]
            assert isinstance(computed_obs, str) and len(computed_obs) == 64

            # 2. human_interaction.read(entry_kind="materials") WITH wrong observation_ref rejects with material_source_changed!
            bad_read = ws_call(
                runtime, channel, "human_interaction.read",
                entry_kind="materials", reference_ref="M1", path="", observation_ref="0" * 64,
            )
            assert bad_read["isError"] is True
            assert bad_read["structuredContent"]["code"] == "material_source_changed"

            # 3. Creation vs Manual dual authorization split + creation materials.copy TOCTOU & effects.reconcile!
            split_runtime = _make(tmp_path / "mat-split")
            try:
                split_runtime.root_workspaces.configure_creation_endpoint("http://testserver")
                confirmed = _confirm_direct_quest(split_runtime)
                with TestClient(create_app_for_test(split_runtime)) as split_client:
                    split_headers = _login(split_client, split_runtime)
                    quest_ref = confirmed["receipts"]["quest_goal"]["subject_ref"]
                    question_ref = confirmed["receipts"]["question_identity"]["subject_ref"]
                    human = split_runtime.owners.human_collaboration
                    init_resp = split_client.post(
                        "/api/v1/quest-initializations", json={},
                        headers={**split_headers, "Idempotency-Key": "split-init"},
                    )
                    assert init_resp.status_code == 201
                    init_id = init_resp.json()["initialization_id"]
                    creation_sub = split_client.post(
                        f"/api/v1/quest-initializations/{init_id}/material-references",
                        json={"receiver": human.material_receiver("creation", init_id),
                              "selections": [_source(split_client, creation_src)], "description": "Creation material."},
                        headers={**split_headers, "Idempotency-Key": "split-creation-mat"},
                    )
                    assert creation_sub.status_code == 201
                    creation_ref = creation_sub.json()["references"][0]["reference_ref"]

                    # Creation-only channel exercises materials.copy TOCTOU & effects.reconcile.
                    from meta_research.creation_inputs import CreationAnchor
                    init_view = human.query_quest_creation(init_id)
                    anchor = CreationAnchor(
                        "quest_initialization",
                        init_id,
                        None,
                        init_view["quest_draft"]["revision"],
                        init_view["quest_draft"]["hash"],
                    )
                    inputs = human.creation_material_snapshot(anchor)
                    ws_binding = split_runtime.root_workspaces.bind_initialization(
                        init_id, init_view["intent_session"]["ref"]
                    )
                    creation_access = split_runtime.root_workspaces.protected_creation(
                        ws_binding, inputs, operation_ref="op:wave2b-copy-toctou"
                    ).channel()
                    creation_channel = SimpleNamespace(connection=SimpleNamespace(token=creation_access.token))

                    # materials.copy MUST strictly require observation_ref (missing -> schema mismatch)!
                    missing_obs_copy = ws_call(
                        split_runtime, creation_channel, "research_workspace.materials.copy",
                        effect_id="copy-no-obs", reference_ref=creation_ref, path="",
                    )
                    assert missing_obs_copy["isError"] is True
                    assert missing_obs_copy["structuredContent"]["code"] == "semantic_input_schema_mismatch"

                    first_read = ws_accepted(ws_call(
                        split_runtime, creation_channel, "research_workspace.materials.read",
                        reference_ref=creation_ref, path="",
                    ))
                    first_obs = first_read["observation"]["observation_ref"]
                    creation_src.write_text("Mutated creation source: 99.0", encoding="utf-8")
                    stale_copy = ws_call(
                        split_runtime, creation_channel, "research_workspace.materials.copy",
                        effect_id="copy-stale", reference_ref=creation_ref, path="", observation_ref=first_obs,
                    )
                    assert stale_copy["isError"] is True
                    assert stale_copy["structuredContent"]["code"] == "material_source_changed"

                    fresh_read = ws_accepted(ws_call(
                        split_runtime, creation_channel, "research_workspace.materials.read",
                        reference_ref=creation_ref, path="",
                    ))
                    fresh_obs = fresh_read["observation"]["observation_ref"]
                    assert fresh_obs != first_obs
                    copied = ws_accepted(ws_call(
                        split_runtime, creation_channel, "research_workspace.materials.copy",
                        effect_id="copy-fresh", reference_ref=creation_ref, path="", observation_ref=fresh_obs,
                    ))
                    assert copied["state"] == "ready"
                    reconciled_copy = ws_accepted(ws_call(
                        split_runtime, creation_channel, "effects.reconcile",
                        operation_id="research_workspace.materials.copy", effect_id="copy-fresh",
                    ))
                    assert reconciled_copy == {**copied, "status": "accepted"}

                    manual_resp = split_client.post(
                        "/api/v1/manual-question-creations",
                        json={"quest_ref": quest_ref, "parent_question_ref": question_ref},
                        headers={**split_headers, "Idempotency-Key": "split-manual"},
                    )
                    assert manual_resp.status_code == 201
                    manual_ctx = manual_resp.json()["context_ref"]
                    manual_sub = split_client.post(
                        f"/api/v1/manual-question-creations/{manual_ctx}/material-references",
                        json={"receiver": human.material_receiver("manual", manual_ctx),
                              "selections": [_source(split_client, manual_src)], "description": "Manual material."},
                        headers={**split_headers, "Idempotency-Key": "split-manual-mat"},
                    )
                    assert manual_sub.status_code == 201
                    manual_ref = manual_sub.json()["references"][0]["reference_ref"]

                    # Own anchor succeeds (even without observation_ref), cross-anchor fails closed!
                    assert human.read_creation_material(initialization_id=init_id, reference_ref=creation_ref, path="")["text"] == "Mutated creation source: 99.0"
                    assert human.read_creation_material(context_ref=manual_ctx, reference_ref=manual_ref, path="")["text"] == "Manual phase source."
                    with pytest.raises((OwnerConflict, DomainRejected)):
                        human.read_creation_material(initialization_id=init_id, reference_ref=manual_ref, path="")
                    with pytest.raises((OwnerConflict, DomainRejected)):
                        human.read_creation_material(context_ref=manual_ctx, reference_ref=creation_ref, path="")
                    with pytest.raises((OwnerConflict, DomainRejected)):
                        human.discover_creation_materials(initialization_id=init_id, reference_ref=manual_ref)
                    with pytest.raises((OwnerConflict, DomainRejected)):
                        human.discover_creation_materials(context_ref=manual_ctx, reference_ref=creation_ref)
            finally:
                split_runtime.close()
    finally:
        runtime.close()


def create_app_for_test(runtime):
    from meta_research.web import create_app
    return create_app(runtime, base_url="http://testserver", control_key="control")


# ---------------------------------------------------------------------------
# 5. stage_context.read convergence + CRITICAL UTF-8 chars vs bytes offset guard
# ---------------------------------------------------------------------------


def test_5_stage_context_convergence_offset_unit_chinese_utf8_and_legacy_forwarding():
    from meta_research.stage_context_access import stage_context_operations

    plan_pack = {
        "question": "中文研究问题：四次刺激事件特征提取与心电图皮电分析",
        "literature_binding": {"kind": "QuestionLiteratureReference", "revision_ref": "lit-rev:1"},
        "prior_accepted_bindings": [],
        "research_context": {"notes": "中文推理上下文"},
    }
    pack_hash = canonical_hash(plan_pack)
    req_plan = SimpleNamespace(
        request_ref="req:p1",
        cycle_ref="cycle:1",
        context_pack_ref="ctx:p1",
        context_pack_hash=pack_hash,
        context_pack=plan_pack,
        accepted_question=SimpleNamespace(quest_ref="quest:1", question_ref="q:1", content_ref="c:1", content_hash="h:1"),
    )
    req_reasoning = SimpleNamespace(
        request_ref="req:r1",
        cycle_ref="cycle:1",
        context_pack_ref="ctx:r1",
        context_pack_hash=pack_hash,
        context_pack=plan_pack,
        accepted_question=req_plan.accepted_question,
    )
    run_plan = SimpleNamespace(
        run_ref="run:p1", attempt_ref="att:1", root_session_ref="sess:1",
        fence_ref="fence:1", runtime_binding_hash="b" * 64,
    )
    run_reasoning = SimpleNamespace(
        run_ref="run:r1", attempt_ref="att:1", root_session_ref="sess:1",
        fence_ref="fence:1", runtime_binding_hash="b" * 64,
    )
    target_handle = SimpleNamespace(
        target_ref="target:1", target_run_ref="run:t1", execution_attempt_ref="att:1",
        root_session_ref="sess:1", execution_fence_ref="fence:1",
        accepted_input_target_commit_refs=(), accepted_input_asset_proofs=(),
    )
    ae = SimpleNamespace(
        query_plan_stage_request=Mock(return_value=req_plan),
        query_reasoning_stage_request=Mock(return_value=req_reasoning),
    )
    ar = SimpleNamespace(
        verify_root_agent_runtime_scope=Mock(side_effect=lambda **kw: {
            "run_kind": "target" if kw["root_kind"] == "target" else kw["root_kind"] + "_stage",
            "quest_ref": "quest:1",
            "target_ref": "target:1",
        }),
        verify_reasoning_runtime_scope=Mock(),
        query_managed_run=Mock(side_effect=lambda ref: {
            "run_kind": "plan_stage" if ref == "run:p1" else "reasoning_stage",
            "cycle_ref": "cycle:1",
            "attempt_ref": "att:1",
            "root_session_ref": "sess:1",
            "fence_ref": "fence:1",
        }),
        query_plan_stage_run=Mock(return_value=run_plan),
        query_reasoning_stage_run=Mock(return_value=run_reasoning),
        query_target_root_handle_history=Mock(return_value=SimpleNamespace(handle_history=(target_handle,))),
    )
    rg = SimpleNamespace(
        read_question_scientific_outcome=Mock(return_value={"kind": "ScientificOutcome", "summary": "中文结论"}),
    )
    rm = SimpleNamespace(
        read_question_content=Mock(return_value={"question": "中文问题正文"}),
        query_question_research_notes=Mock(return_value={"items": [{"note": "中文笔记"}], "offset": 0, "limit": 12, "next_offset": None}),
        query_target_input_research_notes=Mock(return_value={"items": [{"note": "目标中文笔记"}], "offset": 0, "limit": 12, "next_offset": None}),
    )

    ops = stage_context_operations(
        advancement_engine=ae, agent_runtime=ar, research_graph=rg, research_memory=rm
    )
    gateway = SemanticMcpGateway(ops)

    conn_p, _ = gateway.issue_channel(
        run_ref="run:p1", attempt_ref="att:1", root_session_ref="sess:1", fence_ref="fence:1",
        capability_binding_hash="b" * 64, operation_ids=gateway.operation_ids,
        root_kind="plan", phase="primary",
    )
    conn_r, _ = gateway.issue_channel(
        run_ref="run:r1", attempt_ref="att:1", root_session_ref="sess:1", fence_ref="fence:1",
        capability_binding_hash="b" * 64, operation_ids=gateway.operation_ids,
        root_kind="reasoning", phase="primary",
    )
    conn_t, _ = gateway.issue_channel(
        run_ref="run:t1", attempt_ref="att:1", root_session_ref="sess:1", fence_ref="fence:1",
        capability_binding_hash="b" * 64, operation_ids=gateway.operation_ids,
        root_kind="target", phase="primary",
    )

    # 1. stage_context.read exposes only the 8 utf8_bytes aspects (ZERO offset_unit="chars"!).
    sc_op = next(op for op in ops if op.semantic_operation_id == "research_memory.stage_context.read")
    assert set(sc_op.input_schema["properties"]["source"]["enum"]) == {
        "context_pack",
        "question",
        "literature_records",
        "scientific_outcome",
        "predecessor_closure",
        "bundle_initial_target_plan",
        "bundle_target",
        "bundle_target_commit",
    }

    # 2. Byte-offset reader (context_pack) uses UTF-8 BYTE offsets (offset_unit="utf8_bytes") with ZERO misalignment!
    chunks_bytes = []
    byte_offset = 0
    while True:
        bpage = _accepted(_call(gateway, conn_p.token, "research_memory.stage_context.read", {
            "context_pack_ref": "ctx:p1",
            "source": "context_pack",
            "path": ["question"],
            "offset": byte_offset,
            "limit": 10,  # 10 bytes splits mid-UTF-8; reader must clamp cleanly on char boundary!
        }))
        assert isinstance(bpage["text"], str)
        assert bpage["offset"] == byte_offset
        chunks_bytes.append(bpage["text"].encode("utf-8"))
        if bpage["next_offset"] is None:
            break
        assert bpage["next_offset"] == byte_offset + len(bpage["text"].encode("utf-8"))
        byte_offset = bpage["next_offset"]
    assert json.loads(b"".join(chunks_bytes).decode("utf-8")) == plan_pack["question"]

    # 3. Shared stage sources: question & scientific_outcome work in utf8_bytes.
    q_page = _accepted(_call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:p1", "source": "question",
    }))
    assert q_page["complete"] is True
    assert json.loads(q_page["text"])["question"] == "中文问题正文"

    so_page = _accepted(_call(gateway, conn_r.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:r1", "source": "scientific_outcome", "source_ref": "outcome:1",
    }))
    assert so_page["complete"] is True
    assert json.loads(so_page["text"])["summary"] == "中文结论"

    # 4. Independent research_memory.research_notes.read handles BOTH Stage (with context_pack_ref) and Target (without)!
    stage_notes = _accepted(_call(gateway, conn_p.token, "research_memory.research_notes.read", {
        "context_pack_ref": "ctx:p1", "source": "research_notes",
    }))
    assert stage_notes["offset_unit"] == "utf8_bytes"
    assert json.loads(stage_notes["text"])["items"][0]["note"] == "中文笔记"

    target_notes = _accepted(_call(gateway, conn_t.token, "research_memory.research_notes.read", {
        "source": "research_notes",
    }))
    assert target_notes["offset_unit"] == "utf8_bytes"
    assert json.loads(target_notes["text"])["items"][0]["note"] == "目标中文笔记"

    # 5. Removed aspects fail closed on stage_context.read.
    for removed_source in (
        "plan_evidence", "plan_evidence_page", "research_notes",
        "reasoning_evidence", "reasoning_context", "creation_basis", "question_history",
    ):
        err = _call(gateway, conn_p.token, "research_memory.stage_context.read", {
            "context_pack_ref": "ctx:p1", "source": removed_source,
        })
        assert err["isError"] is True
        assert err["structuredContent"]["code"] == "semantic_input_schema_mismatch"

    # 6. Omitting context_pack_ref succeeds when bound on the channel; wrong context_pack_ref still fails closed.
    missing_cp = _call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "source": "question",
    })
    assert missing_cp["isError"] is False
    assert json.loads(missing_cp["structuredContent"]["text"])["question"] == "中文问题正文"

    wrong_cp = _call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:wrong", "source": "question",
    })
    assert wrong_cp["isError"] is True
    assert wrong_cp["structuredContent"]["code"] == "stage_context_ref_unbound"

    # 7. Cross-role security: Plan CANNOT read bundle_target; Target is NOT granted stage_context.read in live role catalog!
    bundle_err = _call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:p1", "source": "bundle_target", "source_ref": "target:1",
    })
    assert bundle_err["isError"] is True
    assert bundle_err["structuredContent"]["code"] == "stage_bundle_source_unbound"
    assert "research_memory.stage_context.read" not in ROOT_AGENT_SEMANTIC_OPERATION_IDS["target"]
    assert "research_memory.stage_context.read" not in ROOT_AGENT_SEMANTIC_OPERATION_IDS["companion"]
    assert _call(gateway, conn_t.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:p1", "source": "context_pack",
    })["isError"] is True


# ---------------------------------------------------------------------------
# 6. Live ProductionRuntime gateway metrics, slim acquisition/deepfetch,
#    Companion view="all_contracts", and Owner permission preservation
# ---------------------------------------------------------------------------


def test_6_live_production_gateway_role_counts_owner_checks_and_companion_all_contracts(tmp_path):
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "wave2b-live-gateway"),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        gateway = runtime.harnesses._gateway
        all_ops = list(gateway._operations.values())
        assert "human_interaction.read" in gateway._operations

        # Zero bad summaries & zero Companion pollution across ALL registered operations.
        for op in all_ops:
            summary = str(operation_summary(op)["summary"])
            assert summary.strip(), op.semantic_operation_id
            assert len(summary) <= 160, (op.semantic_operation_id, len(summary), summary)
            assert "Companion may" not in summary, (op.semantic_operation_id, summary)

        rg_six = {
            "research_graph.questions.page",
            "research_graph.baselines.page",
            "research_graph.datasets.page",
            "research_graph.environments.page",
            "research_graph.literature.page",
            "human_interaction.read",
        }
        deleted_legacy_ops = {
            "human_request.read",
            "human_request.responses.page",
            "human_collaboration.inputs.page",
            "human_collaboration.guidance.page",
            "human_collaboration.guidance.treatments.page",
            "research_graph.plan_evidence.page",
            "research_memory.plan_evidence.read",
            "research_memory.reasoning_evidence.read",
            "research_graph.reasoning_context.read",
            "research_memory.assets.retire",
            "research_memory.assets.current",
            "research_graph.artifact_roles.adjust",
            "advancement_engine.reasoning_stage_run.observe",
            "agent_runtime.target_run.observe",
            "agent_runtime.host_compute.reconcile",
            "research_workspace.materials.feedback",
            "research_workspace.materials.acquire",
            "research_graph.question_relations.read",
            "research_graph.question_relations.record",
        }
        assert not ({op.semantic_operation_id for op in all_ops} & deleted_legacy_ops)

        upstream_stage_tools_must_be_visible = {
            "research_memory.creation_basis.read",
            "research_memory.research_notes.read",
            "research_memory.stage_context.read",
            "research_graph.datasets.read",
            "research_graph.datasets.reference",
            "research_graph.environments.read",
            "research_graph.environments.reference",
            "research_graph.literature.reference",
        }
        target_tools_must_be_visible = {
            "agent_runtime.target_run.progress",
            "research_memory.creation_basis.read",
            "research_memory.research_notes.read",
            "research_graph.datasets.read",
            "research_graph.environments.read",
        }
        unrelated_writes_denied = (
            "research_graph.datasets.register",
            "research_graph.datasets.reference",
            "research_graph.environments.register",
            "research_graph.environments.reference",
            "research_graph.literature.register",
            "research_graph.literature.reference",
            "research_memory.assets.intake",
        )

        counts = {}
        for role in ("idea", "plan", "bundle", "target", "reasoning", "companion", "acquisition", "deepfetch"):
            conn, _ = gateway.issue_channel(
                run_ref=f"run-{role}",
                attempt_ref=f"att-{role}",
                root_session_ref=f"sess-{role}",
                fence_ref=f"fence-{role}",
                capability_binding_hash="c" * 64,
                operation_ids=ROOT_AGENT_SEMANTIC_OPERATION_IDS[role],
                root_kind=role,
                phase="primary",
            )
            try:
                items = []
                offset = 0
                while True:
                    page = _accepted(_call(gateway, conn.token, "tools.catalog.page", {"view": "operations", "offset": offset, "limit": 25}))
                    items.extend(page["items"])
                    if page["next_offset"] is None:
                        break
                    offset = page["next_offset"]
                ids = {item["operation_id"] for item in items}
                counts[role] = len(items)

                # Universal invariants on default catalog
                assert all(item["callable_in_current_session"] is True for item in items), role
                assert all(item["access_mode"] != "reconcile" for item in items), role
                assert not (ids & deleted_legacy_ops), (role, ids & deleted_legacy_ops)

                if role in ("idea", "plan", "bundle", "target", "reasoning"):
                    assert rg_six <= ids, (role, rg_six - ids)
                    if role == "target":
                        assert target_tools_must_be_visible <= ids, (
                            role,
                            target_tools_must_be_visible - ids,
                        )
                        assert "assistant.content.generate" not in ids
                        assert "research_memory.stage_context.read" not in ids
                        assert "research_graph.question_relations.record" not in ids
                        for forbidden in unrelated_writes_denied:
                            assert forbidden not in ids
                    else:
                        assert upstream_stage_tools_must_be_visible <= ids, (
                            role,
                            upstream_stage_tools_must_be_visible - ids,
                        )
                        assert "assistant.content.generate" not in ids
                    # Human interaction converges cleanly to 4 intuitive tools in default catalog!
                    hc_ops = {op_id for op_id in ids if op_id.startswith(("human_request.", "human_interaction.", "human_guidance.", "human_collaboration."))}
                    assert hc_ops == {
                        "human_request.open",
                        "human_interaction.read",
                        "human_guidance.read",
                        "human_guidance.feedback",
                    }, (role, hc_ops)
                    # MCP initialize common_operations exposes human_interaction.read as 6th RG entry!
                    init_res = _dispatch(gateway, conn.token, "initialize")
                    first_packet = json.loads(init_res["instructions"].splitlines()[-1])
                    common_ids = {item["operation_id"] for item in first_packet["common_operations"]}
                    assert rg_six <= common_ids, (role, rg_six - common_ids)

                elif role == "acquisition":
                    assert len(items) <= 6, f"acquisition default visible={len(items)} ops={sorted(ids)}"
                    # Unrelated write operations + acquisition.request are not granted to acquisition!
                    for forbidden in (*unrelated_writes_denied, "agent_runtime.acquisition.request"):
                        assert forbidden not in ids
                        denied = _call(gateway, conn.token, forbidden, {})
                        assert denied["isError"] is True
                        assert denied["structuredContent"]["code"] == "capability_unavailable"
                        assert denied["structuredContent"]["details"]["reason"] == "not_granted"

                elif role == "deepfetch":
                    assert "research_memory.creation_basis.read" in ids
                    # DeepFetch gets ZERO unrelated RG/RM write operations!
                    for forbidden in unrelated_writes_denied:
                        assert forbidden not in ids
                        denied = _call(gateway, conn.token, forbidden, {})
                        assert denied["isError"] is True
                        assert denied["structuredContent"]["code"] == "capability_unavailable"
                        assert denied["structuredContent"]["details"]["reason"] == "not_granted"

                elif role == "companion":
                    assert "assistant.content.generate" not in ids
                    assert "research_memory.creation_basis.read" in ids
                    assert "research_graph.datasets.read" in ids
                    assert "research_graph.environments.read" in ids
                    assert "research_graph.question_relations.read" not in ids
                    assert "research_memory.assets.page" in ids
                    assert "research_memory.stage_context.read" not in ids
                    assert "research_memory.research_notes.read" not in ids
                    all_items = []
                    all_off = 0
                    while True:
                        all_page = _accepted(
                            _call(gateway, conn.token, "tools.catalog.page", {"view": "all_contracts", "offset": all_off, "limit": 25})
                        )
                        all_items.extend(all_page["items"])
                        if all_page["next_offset"] is None:
                            break
                        all_off = all_page["next_offset"]
                    all_ids = {item["operation_id"] for item in all_items}
                    assert all_ids == set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["companion"]) - {"assistant.content.generate"}
                    assert all(item["access_mode"] != "reconcile" for item in all_items)
                    # Companion effects remain denied!
                    denied = _call(gateway, conn.token, "human_request.open", {})
                    assert denied["isError"] is True
                    assert denied["structuredContent"]["details"]["reason"] == "not_granted"

                print(f"WAVE2B_GATEWAY_METRIC role={role} default_visible={len(items)}")
            finally:
                gateway.revoke_channel(conn.token)

        # Protected Creation narrow channel (no stage_context.read) keeps creation_basis.read visible!
        pc_conn, _ = gateway.issue_channel(
            run_ref="run-protected-creation",
            attempt_ref="att-pc",
            root_session_ref="sess-pc",
            fence_ref="fence-pc",
            capability_binding_hash="d" * 64,
            operation_ids=(
                "tools.catalog.page",
                "tools.contracts.read",
                "research_memory.creation_basis.read",
                "research_memory.content.read",
            ),
            root_kind="companion",
            phase="creation_materials",
        )
        try:
            pc_items = []
            pc_off = 0
            while True:
                pc_page = _accepted(_call(gateway, pc_conn.token, "tools.catalog.page", {"view": "operations", "offset": pc_off, "limit": 25}))
                pc_items.extend(pc_page["items"])
                if pc_page["next_offset"] is None:
                    break
                pc_off = pc_page["next_offset"]
            pc_ids = {item["operation_id"] for item in pc_items}
            assert "research_memory.creation_basis.read" in pc_ids
            assert "research_memory.content.read" in pc_ids
        finally:
            gateway.revoke_channel(pc_conn.token)

        # Narrow channel keeps granted standalone readers visible!
        narrow_hc, _ = gateway.issue_channel(
            run_ref="run-narrow-hc",
            attempt_ref="att-hc",
            root_session_ref="sess-hc",
            fence_ref="fence-hc",
            capability_binding_hash="e" * 64,
            operation_ids=(
                "tools.catalog.page",
                "tools.contracts.read",
                "human_interaction.read",
            ),
            root_kind="idea",
            phase="primary",
        )
        try:
            nhc_page = _accepted(_call(gateway, narrow_hc.token, "tools.catalog.page", {"view": "operations", "limit": 25}))
            nhc_ids = {item["operation_id"] for item in nhc_page["items"]}
            assert "human_interaction.read" in nhc_ids
        finally:
            gateway.revoke_channel(narrow_hc.token)

        print(f"WAVE2B_COUNTS={counts}")
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 7. M2 + Minor 3: Cursor hardening (64-bit bounds, bool v, base64url chars,
#    mandatory query_revision, requests staleness) & contradictory selectors
# ---------------------------------------------------------------------------


def test_7_cursor_hardening_staleness_and_contradictory_human_selectors(tmp_path):
    import base64
    from meta_research.research_pagination import decode_page_cursor, encode_page_cursor
    from test_public_idea_stage import _confirm_direct_quest, _DeterministicDraftingAdapter, _DeterministicIdeaSkill, _DeterministicProbe

    def _raw_cur(obj: dict) -> str:
        return "cur1_" + base64.urlsafe_b64encode(json.dumps(obj).encode("utf-8")).decode("ascii").rstrip("=")

    # M2 unit checks on encode_page_cursor / decode_page_cursor
    with pytest.raises(OwnerConflict) as exc:
        encode_page_cursor(offset=10**20)
    assert exc.value.code == "research_cursor_invalid"

    for bad_cursor in (
        _raw_cur({"v": True, "offset": 1, "query_revision": "rev1"}),
        _raw_cur({"v": 1, "offset": 10**20, "query_revision": "rev1"}),
        _raw_cur({"v": 1, "offset": True, "query_revision": "rev1"}),
        _raw_cur({"v": 1, "offset": -1, "query_revision": "rev1"}),
        "cur1_abc+def",
        "cur1_abc/def",
        "cur1_abc def",
        "cur1_abc=def",
        "cur1_",
    ):
        with pytest.raises(OwnerConflict) as dec_exc:
            decode_page_cursor(bad_cursor)
        assert dec_exc.value.code == "research_cursor_invalid", bad_cursor

    # Live runtime checks on human_interaction.read
    drafting = _DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "wave2b-m2-cursor"),
        host_compute_probe=_DeterministicProbe(),
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        idea_skill_provider=_DeterministicIdeaSkill(),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = quest["quest_ref"]
        hc = runtime.owners.human_collaboration
        ar = runtime.owners.agent_runtime

        admitted = runtime.idea_stage.start("m2-cursor-idea")
        run = ar.query_idea_stage_run(admitted["stage_run_request"]["request_ref"])
        assert run is not None
        channel = runtime.harnesses.issue_resident_mcp_channel(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            root_session_ref=run.root_session_ref,
            fence_ref=run.fence_ref,
            capability_binding_hash=run.runtime_binding_hash,
            operation_ids=ROOT_AGENT_SEMANTIC_OPERATION_IDS["idea"],
            root_kind="idea",
            phase="primary",
            subject_policy="operation_tree",
        )
        gw = runtime.harnesses._gateway

        # Seed 2 requests and 2 inputs
        for idx in (1, 2):
            assertion = {"quest_ref": quest_ref, "idx": idx}
            opened = ar.open_human_request(
                request_kind="offline_action",
                obligation=f"M2 obligation {idx}",
                business_purpose=f"M2 request {idx}",
                target_assertion=assertion,
                acceptance_conditions=("ack",),
                direct_waiter={
                    "waiter_ref": f"m2:w{idx}",
                    "generation": 1,
                    "target_assertion": assertion,
                    "wait_scope": "local",
                    "other_blockers": [],
                },
                quest_ref=quest_ref,
                idempotency_key=f"m2-req-{idx}",
            )
            req_ref = opened["request_ref"]
        guide = hc.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="M2 guidance",
            strength=3,
            idempotency_key="m2-guide-1",
        )
        hc.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="M2 guidance 2",
            strength=3,
            idempotency_key="m2-guide-2",
        )

        # (a) Oversized offset=10**20 cursor returns clean research_cursor_invalid (NEVER semantic_operation_failed!)
        huge_err = _call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "guidance",
            "cursor": _raw_cur({"v": 1, "offset": 10**20, "query_revision": "r", "entry_kind": "guidance"}),
        })
        assert huge_err["isError"] is True
        assert huge_err["structuredContent"]["code"] == "research_cursor_invalid"

        # (b) Revision-less tampered cur1_ cursor is rejected (cannot bypass staleness!)
        no_rev_err = _call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "guidance",
            "cursor": _raw_cur({"v": 1, "offset": 1, "entry_kind": "guidance"}),
        })
        assert no_rev_err["isError"] is True
        assert no_rev_err["structuredContent"]["code"] == "research_help_cursor_invalid"

        # (c) Tampered query_revision on entry_kind="requests" cursor is rejected with precondition.failed!
        req_p1 = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "requests", "limit": 1,
        }))
        assert req_p1["next_cursor"] is not None
        decoded_req_cur = decode_page_cursor(req_p1["next_cursor"])
        tampered_req_cur = encode_page_cursor(
            offset=int(decoded_req_cur["offset"]),
            query_revision="qrev_000000000000",
            extra={"entry_kind": "requests", "help_cursor": decoded_req_cur["help_cursor"]},
        )
        stale_req = _call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "requests", "limit": 1, "cursor": tampered_req_cur,
        })
        assert stale_req["isError"] is True
        assert stale_req["structuredContent"]["code"] == "precondition.failed"

        # (d) Minor 3: Contradictory entry_kind + selector combinations fail closed with research_help_selection_invalid!
        guide_item = _accepted(_call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "guidance",
        }))["items"][0]
        guide_revision = guide_item["reader"]["arguments"]["revision"]
        for bad_combo in (
            {"entry_kind": "materials", "request_ref": req_ref},
            {"entry_kind": "materials", "constraint_ref": guide["constraint_ref"], "revision": guide_revision},
            {"entry_kind": "requests", "constraint_ref": guide["constraint_ref"], "revision": guide_revision},
            {"entry_kind": "guidance", "request_ref": req_ref},
            {"entry_kind": "treatments", "request_ref": req_ref},
            {"entry_kind": "requests", "request_ref": req_ref, "response_ref": "resp_fake"},
        ):
            err = _call(gw, channel.connection.token, "human_interaction.read", bad_combo)
            assert err["isError"] is True, bad_combo
            assert err["structuredContent"]["code"] == "research_help_selection_invalid", (bad_combo, err)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 8. Minor 1 & Minor 2: compact_input_schema pattern + branch constraints,
#    and creation_basis truthful offset_unit ("entries" / "bytes" / "utf8_bytes")
# ---------------------------------------------------------------------------


def test_8_compact_schema_pattern_branch_and_creation_basis_offset_units():
    from meta_research.creation_basis import read_creation_basis
    from meta_research.tool_navigation import compact_input_schema

    # Minor 1: preserve pattern & flag oneOf/anyOf/allOf branch constraints
    raw_schema = {
        "type": "object",
        "properties": {
            "hash": {"type": "string", "pattern": "^[0-9a-f]{64}$", "description": "verbose prose stripped"},
            "choice": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        },
        "oneOf": [{"required": ["hash"]}, {"required": ["choice"]}],
    }
    compact = compact_input_schema(raw_schema)
    assert compact["has_branch_constraints"] is True
    assert compact["properties"]["hash"]["pattern"] == "^[0-9a-f]{64}$"
    assert "description" not in compact["properties"]["hash"]
    assert compact["properties"]["choice"]["has_branch_constraints"] is True

    # Minor 2: creation_basis view=source preserves "entries" for dirs, defaults to "bytes" for files,
    # and view=understanding returns "utf8_bytes"
    fake_basis = {
        "basis_ref": "cb:test",
        "basis_hash": "a" * 64,
        "kind": "existing_work",
        "understanding": {"summary": "测试理解"},
        "sources": [],
        "corrections": [],
        "search_assessment": {},
        "literature_snapshot": None,
        "predecessor": None,
    }
    from contextlib import nullcontext
    fake_db = SimpleNamespace(
        read=lambda: nullcontext(SimpleNamespace(execute=lambda *a, **kw: SimpleNamespace(first=lambda: (1,)))),
    )
    fake_cb = SimpleNamespace(
        query=lambda ref, h=None: fake_basis,
        reference=lambda b: {"basis_ref": b["basis_ref"], "basis_hash": b["basis_hash"], "kind": b["kind"]},
        public_basis_ref=lambda b: None if b is None else {"basis_ref": b["basis_ref"], "kind": b.get("kind")},
        public_literature_ref=lambda s: None if s is None else {"snapshot_ref": s["snapshot_ref"]},
        public_applicability=lambda a: a,
        public_inherited_literature=lambda items: list(items),
        understanding_view=lambda b: b["understanding"],
        source_views=lambda b, **_kw: [],
        read_source=lambda b, key, off, lim: (
            {"offset_unit": "entries", "entries": ["a.py"], "content": None}
            if key == "dir_key"
            else {"content": b"\x89PNG\r\n\x1a\n", "offset": off, "next_offset": None}
        ),
    )
    fake_memory = SimpleNamespace(creation_bases=fake_cb, _database=fake_db)
    fake_runtime = SimpleNamespace(
        verify_root_agent_runtime_scope=lambda **kw: {"quest_ref": "q:1"},
    )
    fake_ctx = SimpleNamespace(
        phase="primary", root_kind="idea", run_ref="r1", attempt_ref="a1",
        root_session_ref="s1", fence_ref="f1", capability_binding_hash="b" * 64,
    )
    dir_res = read_creation_basis(
        fake_memory, fake_runtime, None, fake_ctx,
        {"basis_ref": "cb:test", "view": "source", "material_key": "dir_key"},
    )
    assert dir_res["offset_unit"] == "entries"

    bin_res = read_creation_basis(
        fake_memory, fake_runtime, None, fake_ctx,
        {"basis_ref": "cb:test", "view": "source", "material_key": "bin_key"},
    )
    assert bin_res["text"] is None
    assert bin_res["complete"] is True and bin_res["next_offset"] is None
    assert "content_base64" not in bin_res and "hint" in bin_res

    und_res = read_creation_basis(
        fake_memory, fake_runtime, None, fake_ctx,
        {"basis_ref": "cb:test", "view": "understanding"},
    )
    assert isinstance(und_res["text"], str) and und_res["complete"] is True


def test_rg6_materials_deep_multibyte_path_pagination(tmp_path):
    from test_public_human_reply_delivery import _login, _open
    from test_root_workspace import _make, _channel, _call as ws_call, _accepted as ws_accepted

    root_dir = tmp_path / "materials_root"
    # Build an 8-level Chinese directory (~1440 UTF-8 bytes, well within 4096-char path limit)
    # whose raw path would exceed the 2048-char cursor limit if embedded unhashed.
    segment = "实验原始数据与多字节目录名称_" + ("数据" * 20)
    deep_parts = [f"{segment}_{idx}" for idx in range(8)]
    deep_rel_path = "/".join(deep_parts)
    assert len(deep_rel_path.encode("utf-8")) > 1300
    deep_dir = root_dir.joinpath(*deep_parts)
    deep_dir.mkdir(parents=True)
    for i in range(5):
        (deep_dir / f"sample_{i}.txt").write_text(f"payload-{i}\n", encoding="utf-8")

    runtime = _make(tmp_path / "mat-deep-page")
    try:
        _, context, opened = _open(runtime)
        channel = _channel(runtime, context)
        with TestClient(create_app_for_test(runtime)) as client:
            headers = _login(client, runtime)
            selection = client.get("/api/v1/server-materials/inspect", params={"path": str(root_dir)}).json()
            reply = client.post(
                f"/api/v1/human-requests/{opened['request_ref']}/responses",
                headers=headers,
                json={"decision": "provided", "note": "Deep Chinese directory.", "facts": {},
                      "materials": [{"kind": "server_reference", "selection": selection}]},
            )
            assert reply.status_code == 201, reply.text
            ref = reply.json()["delivery"]["work_materials"][0]["reference_ref"]

            page1 = ws_accepted(ws_call(
                runtime, channel, "human_interaction.read",
                entry_kind="materials", reference_ref="M1", path=deep_rel_path, limit=2,
            ))
            assert page1["total"] == 5 and page1["next_offset"] == 2
            assert len(page1["entries"]) == 2

            page2 = ws_accepted(ws_call(
                runtime, channel, "human_interaction.read",
                entry_kind="materials", reference_ref="M1", path=deep_rel_path, offset=page1["next_offset"], limit=2,
            ))
            assert len(page2["entries"]) == 2 and page2["next_offset"] == 4
            names1 = {entry["path"] for entry in page1["entries"]}
            names2 = {entry["path"] for entry in page2["entries"]}
            assert names1.isdisjoint(names2)

            bad = ws_call(
                runtime, channel, "human_interaction.read",
                entry_kind="materials", reference_ref="M1", path="../bad", limit=2,
            )
            assert bad["isError"] is True
    finally:
        runtime.close()
