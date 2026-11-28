"""Wave 2 PR-2B regression tests: Tool-Surface Convergence without weakening security."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from meta_research.composition import build_production_runtime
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

    # Omitting query_revision on offset > 0 succeeds without forcing 64-char hash copy.
    assert bind_page(scope, ["r1", "r2"], offset=12) == rev1

    # Opaque cursor round-trips offset + query_revision and verifies revision strictly.
    cursor = encode_page_cursor(offset=12, query_revision=rev1, extra={"entry_kind": "inputs"})
    decoded = decode_page_cursor(cursor)
    assert decoded["offset"] == 12
    assert decoded["query_revision"] == rev1
    assert decoded["entry_kind"] == "inputs"
    assert bind_page(scope, ["r1", "r2"], offset=12, cursor=cursor) == rev1

    # Explicit stale query_revision OR stale cursor MUST strictly raise research_query_changed.
    with pytest.raises(OwnerConflict, match="research_query_changed"):
        bind_page(scope, ["r1", "r2", "r3"], offset=12, query_revision=rev1)
    with pytest.raises(OwnerConflict, match="research_query_changed"):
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
        # Seed 2 proactive inputs
        for idx in range(2):
            hc.submit_research_input(
                quest_ref=quest,
                text_content=f"Proactive human observation {idx} on biosignal calibration.",
                idempotency_key=f"hi-input-{idx}",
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
        assert exact_req["offset_unit"] == "utf8_bytes"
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
        assert exact_resp["offset_unit"] == "utf8_bytes"
        assert json.loads(exact_resp["text"])["response"]["response_ref"] == resp_p1["items"][0]["response_ref"]

        # 3. entry_kind="inputs" paginated via opaque cursor
        inp_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "inputs", "limit": 1})
        )
        assert len(inp_p1["items"]) == 1 and inp_p1["next_cursor"] is not None
        inp_p2 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "inputs", "limit": 1, "cursor": inp_p1["next_cursor"],
            })
        )
        assert len(inp_p2["items"]) == 1
        assert inp_p2["items"][0]["input_ref"] != inp_p1["items"][0]["input_ref"]

        # 4. entry_kind="guidance" + exact guidance read
        guide_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {"entry_kind": "guidance", "limit": 1})
        )
        assert len(guide_p1["items"]) == 1
        exact_guide = _accepted(_call(gw, channel.connection.token, "tools.call", guide_p1["items"][0]["reader"]))
        assert exact_guide["offset_unit"] == "utf8_bytes"
        guide_doc = json.loads(exact_guide["text"])
        assert guide_doc["constraint_ref"] == guide["constraint_ref"]

        # 5. entry_kind="treatments" paginated via opaque cursor + exact treatment read
        tr_p1 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "treatments",
                "constraint_ref": guide["constraint_ref"],
                "version_ref": guide["guidance_hash"],
                "limit": 1,
            })
        )
        assert len(tr_p1["items"]) == 1 and tr_p1["next_cursor"] is not None
        tr_p2 = _accepted(
            _call(gw, channel.connection.token, "human_interaction.read", {
                "entry_kind": "treatments",
                "constraint_ref": guide["constraint_ref"],
                "version_ref": guide["guidance_hash"],
                "limit": 1,
                "cursor": tr_p1["next_cursor"],
            })
        )
        assert len(tr_p2["items"]) == 1
        assert tr_p2["items"][0]["treatment_ref"] != tr_p1["items"][0]["treatment_ref"]
        exact_tr = _accepted(_call(gw, channel.connection.token, "tools.call", tr_p1["items"][0]["reader"]))
        assert json.loads(exact_tr["text"]) in observed_treatments

        # Stale cursor detection after Owner mutation
        hc.submit_research_input(quest_ref=quest, text_content="Late input invalidates cursor.", idempotency_key="late")
        stale = _call(gw, channel.connection.token, "human_interaction.read", {
            "entry_kind": "inputs", "limit": 1, "cursor": inp_p1["next_cursor"],
        })
        assert stale["isError"] is True
        assert stale["structuredContent"]["code"] == "research_query_changed"

        # Legacy 5 IDs remain registered & callable on backend while hidden from default catalog.
        for legacy_op, legacy_args in (
            ("human_request.read", {}),
            ("human_request.responses.page", {"request_ref": req_refs[0]}),
            ("human_collaboration.inputs.page", {}),
            ("human_collaboration.guidance.page", {}),
            ("human_collaboration.guidance.treatments.page", {
                "constraint_ref": guide["constraint_ref"], "version_ref": guide["guidance_hash"],
            }),
        ):
            assert _call(gw, channel.connection.token, legacy_op, legacy_args)["isError"] is False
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
            assert read1["receipt"]["kind"] == "guidance_read"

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
            receipt_ref = uncertain["receipt"]["receipt_ref"]
            _tool_error(
                runtime, token, "human_guidance.feedback", "guidance_resolution_unread",
                **base_fb, effect_id="fb-resolve", goal_impact="none", resolves_receipts=[receipt_ref],
            )
            # Explicit fresh effect_id produces a new read receipt observing current goal_assessments!
            fresh_read = _tool(
                runtime, token, "human_guidance.read",
                delivery_ref=delivery["delivery_ref"], effect_id="fresh-read-after-assessment",
            )
            assert fresh_read["receipt"]["receipt_ref"] != read1["receipt"]["receipt_ref"]
            assert any(item["receipt_ref"] == receipt_ref for item in fresh_read["goal_assessments"])
            resolved = _tool(
                runtime, token, "human_guidance.feedback",
                **{**base_fb, "reasons": "复核后确认目标保持不变。"},
                effect_id="fb-resolve", goal_impact="none", resolves_receipts=[receipt_ref],
            )
            assert resolved["goal_update_pending"] is False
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

            # 1. materials.read WITHOUT observation_ref computes observation_ref on-the-fly & returns it!
            read_auto = ws_accepted(ws_call(runtime, channel, "research_workspace.materials.read", reference_ref=ref, path=""))
            assert read_auto["text"] == "Initial reported measurement: 42.0\n"
            computed_obs = read_auto["observation"]["observation_ref"]
            assert isinstance(computed_obs, str) and len(computed_obs) == 64

            # 2. materials.read WITH wrong observation_ref STILL rejects with material_source_changed!
            bad_read = ws_call(
                runtime, channel, "research_workspace.materials.read",
                reference_ref=ref, path="", observation_ref="0" * 64,
            )
            assert bad_read["isError"] is True
            assert bad_read["structuredContent"]["code"] == "material_source_changed"

            # 3. materials.copy MUST STILL strictly require observation_ref (missing -> schema mismatch)!
            missing_obs_copy = ws_call(
                runtime, channel, "research_workspace.materials.copy",
                effect_id="copy-no-obs", reference_ref=ref, path="",
            )
            assert missing_obs_copy["isError"] is True
            assert missing_obs_copy["structuredContent"]["code"] == "semantic_input_schema_mismatch"

            # Modify file on disk -> stale observation_ref MUST STILL fail TOCTOU fence on materials.copy!
            source.write_text("Mutated measurement after read: 99.0\n", encoding="utf-8")
            stale_copy = ws_call(
                runtime, channel, "research_workspace.materials.copy",
                effect_id="copy-stale", reference_ref=ref, path="", observation_ref=computed_obs,
            )
            assert stale_copy["isError"] is True
            assert stale_copy["structuredContent"]["code"] == "material_source_changed"

            # Fresh read yields updated observation_ref which materials.copy accepts!
            fresh_read = ws_accepted(ws_call(runtime, channel, "research_workspace.materials.read", reference_ref=ref))
            fresh_obs = fresh_read["observation"]["observation_ref"]
            assert fresh_obs != computed_obs
            copied = ws_accepted(ws_call(
                runtime, channel, "research_workspace.materials.copy",
                effect_id="copy-fresh", reference_ref=ref, path="", observation_ref=fresh_obs,
            ))
            assert copied["state"] == "ready"

            # 4. materials.feedback accepts minimal {effect_id, reference_ref, understanding, disposition}!
            minimal_fb = ws_accepted(ws_call(
                runtime, channel, "research_workspace.materials.feedback",
                effect_id="fb-minimal",
                reference_ref=ref,
                understanding="Recorded reported measurement after verifying update.",
                disposition="considered",
            ))
            assert minimal_fb["understanding"] == "Recorded reported measurement after verifying update."
            assert minimal_fb["disposition"] == "considered"
            assert minimal_fb["selections"] == []
            assert minimal_fb["changes"] == ""
            assert minimal_fb["reasons"] == ""
            # Idempotent replay matches exact receipt
            assert ws_accepted(ws_call(
                runtime, channel, "research_workspace.materials.feedback",
                effect_id="fb-minimal",
                reference_ref=ref,
                understanding="Recorded reported measurement after verifying update.",
                disposition="considered",
            )) == minimal_fb

            # 5. Creation vs Manual dual authorization split MUST remain strictly isolated!
            split_runtime = _make(tmp_path / "mat-split")
            try:
                with TestClient(create_app_for_test(split_runtime)) as split_client:
                    split_headers = _login(split_client, split_runtime)
                    confirmed = _confirm_direct_quest(split_runtime)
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

                    # Own anchor succeeds (even without observation_ref), cross-anchor fails with material_not_visible!
                    assert human.read_creation_material(initialization_id=init_id, reference_ref=creation_ref, path="")["text"] == "Creation phase source."
                    assert human.read_creation_material(context_ref=manual_ctx, reference_ref=manual_ref, path="")["text"] == "Manual phase source."
                    with pytest.raises(OwnerConflict, match="material_not_visible"):
                        human.read_creation_material(initialization_id=init_id, reference_ref=manual_ref, path="")
                    with pytest.raises(OwnerConflict, match="material_not_visible"):
                        human.read_creation_material(context_ref=manual_ctx, reference_ref=creation_ref, path="")
                    with pytest.raises(OwnerConflict, match="material_not_visible"):
                        human.discover_creation_materials(initialization_id=init_id, reference_ref=manual_ref)
                    with pytest.raises(OwnerConflict, match="material_not_visible"):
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
    from meta_research.semantic_owner_gateway import _plan_evidence_operations, _reasoning_operations
    from meta_research.stage_context_access import stage_context_operations

    # Multi-byte Chinese UTF-8 payload (each Chinese char = 3 UTF-8 bytes!)
    chinese_evidence = "生理信号实验记录：心电图与皮电反应在四次刺激事件后显著上升。完整数据验证通过。"
    chinese_bytes = chinese_evidence.encode("utf-8")
    assert len(chinese_bytes) > len(chinese_evidence) * 2
    evidence_hash = hashlib.sha256(chinese_bytes).hexdigest()

    evidence_binding = {
        "evidence_ref": "ev:1",
        "target_commit_root_ref": "tc:1",
        "target_commit_ref": "tc:1",
        "asset_ref": "asset:1",
        "asset_version_ref": "ver:1",
        "content_hash": evidence_hash,
        "role_ref": "role:1",
        "target_ref": "target:1",
        "target_run_ref": "trun:1",
        "commit_receipt_ref": "rcpt:tc1",
        "role_receipt_ref": "rcpt:role1",
        "rm_receipt_ref": "rcpt:rm1",
    }
    plan_pack = {
        "question": "中文研究问题：四次刺激事件特征提取",
        "evidence_catalog": [evidence_binding],
        "question_literature_input": {"kind": "none"},
        "plan_evidence_input": {"kind": "accepted"},
        "accepted_target_commit_closures": [{"target_commit_ref": "tc:1", "summary": "中文结论摘要"}],
        "accepted_question_binding": {"question_ref": "q:1"},
        "upstream_stage_closure": [],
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
        query_plan_evidence_page=Mock(return_value=({"offset": 0, "limit": 32, "next_offset": None}, (evidence_binding,))),
        query_plan_evidence_catalog=Mock(return_value=(1, (evidence_binding,))),
    )
    rm = SimpleNamespace(
        materialize_asset=Mock(return_value=SimpleNamespace(content=chinese_bytes)),
        query_question_research_notes=Mock(return_value={"items": [{"note": "中文笔记"}], "offset": 0, "limit": 12, "next_offset": None}),
        query_target_input_research_notes=Mock(return_value={"items": [{"note": "目标中文笔记"}], "offset": 0, "limit": 12, "next_offset": None}),
    )

    ops = (
        *_plan_evidence_operations(advancement_engine=ae, agent_runtime=ar, research_graph=rg, research_memory=rm),
        *_reasoning_operations(advancement_engine=ae, agent_runtime=ar),
        *stage_context_operations(advancement_engine=ae, agent_runtime=ar, research_graph=rg, research_memory=rm),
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

    # 1. plan_evidence via stage_context.read uses CHARACTER offsets (offset_unit="chars") with ZERO overlap/misalignment!
    chunks_chars = []
    char_offset = 0
    while True:
        page = _accepted(_call(gateway, conn_p.token, "research_memory.stage_context.read", {
            "source": "plan_evidence",
            "target_commit_ref": "tc:1",
            "asset_version_ref": "ver:1",
            "content_hash": evidence_hash,
            "role_ref": "role:1",
            "offset": char_offset,
            "limit": 7,  # 7 Chinese chars per page (= 21 UTF-8 bytes!)
        }))
        assert page["offset_unit"] == "chars"
        assert page["offset"] == char_offset
        assert len(page["text"]) <= 7
        chunks_chars.append(page["text"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == char_offset + len(page["text"])
        char_offset = page["next_offset"]
    assert "".join(chunks_chars) == chinese_evidence

    # Legacy research_memory.plan_evidence.read also explicitly returns offset_unit="chars"!
    legacy_pe = _accepted(_call(gateway, conn_p.token, "research_memory.plan_evidence.read", {
        "target_commit_ref": "tc:1", "asset_version_ref": "ver:1",
        "content_hash": evidence_hash, "role_ref": "role:1", "offset": 0, "limit": 7,
    }))
    assert legacy_pe["offset_unit"] == "chars"
    assert legacy_pe["text"] == chinese_evidence[:7]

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
        assert bpage["offset_unit"] == "utf8_bytes"
        assert bpage["offset"] == byte_offset
        chunks_bytes.append(bpage["text"].encode("utf-8"))
        if bpage["next_offset"] is None:
            break
        assert bpage["next_offset"] == byte_offset + bpage["returned_bytes"]
        byte_offset = bpage["next_offset"]
    assert json.loads(b"".join(chunks_bytes).decode("utf-8")) == plan_pack["question"]

    # 3. plan_evidence_page via stage_context.read
    pe_page = _accepted(_call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "source": "plan_evidence_page",
    }))
    assert pe_page["context_pack_ref"] == "ctx:p1"
    assert len(pe_page["evidence_catalog"]) == 1

    # 4. research_notes via stage_context.read for BOTH Stage (with context_pack_ref) and Target (without context_pack_ref)!
    stage_notes = _accepted(_call(gateway, conn_p.token, "research_memory.stage_context.read", {
        "context_pack_ref": "ctx:p1", "source": "research_notes",
    }))
    assert stage_notes["offset_unit"] == "utf8_bytes"
    assert json.loads(stage_notes["text"])["items"][0]["note"] == "中文笔记"

    target_notes = _accepted(_call(gateway, conn_t.token, "research_memory.stage_context.read", {
        "source": "research_notes",
    }))
    assert target_notes["offset_unit"] == "utf8_bytes"
    assert json.loads(target_notes["text"])["items"][0]["note"] == "目标中文笔记"

    # 5. reasoning_evidence and reasoning_context via stage_context.read
    r_ev = _accepted(_call(gateway, conn_r.token, "research_memory.stage_context.read", {
        "source": "reasoning_evidence",
    }))
    assert r_ev["request_ref"] == "req:r1"
    assert r_ev["total_target_commits"] == 1

    r_ctx = _accepted(_call(gateway, conn_r.token, "research_memory.stage_context.read", {
        "source": "reasoning_context",
    }))
    assert r_ctx["request_ref"] == "req:r1"
    assert r_ctx["research_context"] == {"notes": "中文推理上下文"}

    # Cross-role security: plan CANNOT read reasoning_context, target CANNOT read context_pack!
    assert _call(gateway, conn_p.token, "research_memory.stage_context.read", {"source": "reasoning_context"})["isError"] is True
    assert _call(gateway, conn_t.token, "research_memory.stage_context.read", {"context_pack_ref": "ctx:p1", "source": "context_pack"})["isError"] is True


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
        converged_legacy_hidden = {
            "human_request.read",
            "human_request.responses.page",
            "human_collaboration.inputs.page",
            "human_collaboration.guidance.page",
            "human_collaboration.guidance.treatments.page",
            "research_memory.creation_basis.read",
            "research_memory.research_notes.read",
            "research_graph.plan_evidence.page",
            "research_memory.plan_evidence.read",
            "research_memory.reasoning_evidence.read",
            "research_graph.reasoning_context.read",
        }
        unrelated_writes_denied = (
            "research_graph.datasets.register",
            "research_graph.datasets.register_version",
            "research_graph.datasets.reference",
            "research_graph.datasets.derive",
            "research_graph.environments.register",
            "research_graph.environments.reference",
            "research_graph.literature.register",
            "research_graph.literature.reference",
            "research_memory.assets.intake",
            "research_memory.assets.retire",
            "research_graph.artifact_roles.adjust",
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
                page = _accepted(_call(gateway, conn.token, "tools.catalog.page", {"view": "operations", "limit": 100}))
                items = page["items"]
                ids = {item["operation_id"] for item in items}
                counts[role] = len(items)

                # Universal invariants on default catalog
                assert all(item["callable_in_current_session"] is True for item in items), role
                assert all(item["access_mode"] != "reconcile" for item in items), role
                assert not (ids & converged_legacy_hidden), (role, ids & converged_legacy_hidden)

                if role in ("idea", "plan", "bundle", "target", "reasoning"):
                    assert 24 <= len(items) <= 30, f"{role} default visible={len(items)} ops={sorted(ids)}"
                    assert rg_six <= ids, (role, rg_six - ids)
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
                    assert len(items) <= 12, f"acquisition default visible={len(items)} ops={sorted(ids)}"
                    # Unrelated write operations + acquisition.request are Owner-gated (root_kind_not_owner)!
                    for forbidden in (*unrelated_writes_denied, "agent_runtime.acquisition.request"):
                        assert forbidden not in ids
                        denied = _call(gateway, conn.token, forbidden, {})
                        assert denied["isError"] is True
                        assert denied["structuredContent"]["code"] == "capability_unavailable"
                        assert denied["structuredContent"]["details"]["reason"] == "root_kind_not_owner"

                elif role == "deepfetch":
                    # DeepFetch gets ZERO unrelated RG/RM write operations!
                    for forbidden in unrelated_writes_denied:
                        assert forbidden not in ids
                        denied = _call(gateway, conn.token, forbidden, {})
                        assert denied["isError"] is True
                        assert denied["structuredContent"]["code"] == "capability_unavailable"
                        assert denied["structuredContent"]["details"]["reason"] == "root_kind_not_owner"

                elif role == "companion":
                    # Companion view="all_contracts" STILL returns ALL granted contracts (including reconcile & cross-role)!
                    all_page = _accepted(
                        _call(gateway, conn.token, "tools.catalog.page", {"view": "all_contracts", "limit": 100})
                    )
                    all_ids = {item["operation_id"] for item in all_page["items"]}
                    assert all_ids == set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["companion"])
                    assert any(item["access_mode"] == "reconcile" for item in all_page["items"])
                    assert converged_legacy_hidden <= all_ids
                    # Companion effects remain Owner-gated!
                    denied = _call(gateway, conn.token, "human_request.open", {})
                    assert denied["isError"] is True
                    assert denied["structuredContent"]["details"]["reason"] == "root_kind_not_owner"

                print(f"WAVE2B_GATEWAY_METRIC role={role} default_visible={len(items)}")
            finally:
                gateway.revoke_channel(conn.token)
        print(f"WAVE2B_COUNTS={counts}")
    finally:
        runtime.close()
