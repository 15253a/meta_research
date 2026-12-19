"""Ticket #07 end-to-end tests: human collaboration writes, 3-dim goal evolution, and zero 64-hex."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from meta_research.errors import ContractViolation, DomainRejected
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.semantic_mcp import ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS
from meta_research.web import create_app
from test_public_human_collaboration_web import _confirm_direct_quest, _runtime
from test_root_human_request_lifecycle import (
    _bundle_root_channel,
    _initialized_child,
    _runtime as _root_runtime,
    _structured,
    _tool_call,
)

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _assert_no_hex64(value: object, path: str = "$") -> None:
    if isinstance(value, str):
        assert not HEX64_RE.fullmatch(value), f"Unexpected 64-hex string at {path}: {value}"
        return
    if isinstance(value, dict):
        for k, v in value.items():
            assert not str(k).endswith("_hash"), f"Unexpected hash key at {path}.{k}"
            _assert_no_hex64(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_no_hex64(item, f"{path}[{idx}]")


def _ext_target(seconds: float = 3600) -> dict[str, object]:
    return {"condition": {"time_extension": {"requested_additional_seconds": seconds}}}


def _open_ext(runtime, quest: str, *, issuer: str = "agent_runtime", key: str = "ext", expires_at: float | None = None, seconds: float = 3600):
    owner = getattr(runtime.owners, issuer)
    target = _ext_target(seconds)
    return owner.open_human_request(
        request_kind="research_time_extension",
        quest_ref=quest,
        obligation=f"Allow extra time ({key}).",
        business_purpose="Need verification window.",
        target_assertion=target,
        acceptance_conditions=("Human approves extension.",),
        direct_waiter={
            "waiter_ref": f"{key}-waiter",
            "generation": 1,
            "target_assertion": target,
            "wait_scope": "local",
            "other_blockers": [],
        },
        idempotency_key=f"{key}-open",
        expires_at=expires_at,
    )


# ---------------------------------------------------------------------------
# Slice 1: research_time_extension uniqueness, lazy expiry, frozen budget_rev,
#          revision open_effect carryover, HC mutual exclusion & CAS 409
# ---------------------------------------------------------------------------


def test_time_extension_cross_issuer_single_open_and_lazy_expiry_cleanup(tmp_path: Path, monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    runtime = _runtime(tmp_path / "ext-unique")
    try:
        quest = _confirm_direct_quest(runtime)["quest_ref"]
        first = _open_ext(runtime, quest, issuer="agent_runtime", key="first", expires_at=1010.0)
        assert first["status"] == "open"
        # System froze budget_revision behind the gate without caller passing it
        frozen = first["target_assertion"]["condition"]["time_extension"]
        assert HEX64_RE.fullmatch(frozen["budget_revision"])

        # Same issuer or different issuer cannot open a second open extension
        with pytest.raises(DomainRejected) as exc:
            _open_ext(runtime, quest, issuer="research_graph", key="second")
        assert exc.value.code == "resource.conflict"

        # Advance past expiry: zombie row is lazily materialized before uniqueness check
        now[0] = 1020.0
        second = _open_ext(runtime, quest, issuer="research_graph", key="second")
        assert second["status"] == "open"
        old = runtime.owners.agent_runtime.query_human_request(first["request_ref"], materialize_expiration=False)
        assert old is not None and old["status"] == "expired"
        assert runtime.owners.agent_runtime.query_human_request(second["request_ref"]) is None
        assert runtime.owners.research_graph.query_human_request(second["request_ref"])["status"] == "open"

        # Verify partial unique index exists at SQLite level
        with runtime._database.read() as conn:
            indexes = conn.execute(
                text("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='owner_human_requests'")
            ).all()
        assert any(row.name == "uq_owner_human_requests_open_time_extension" for row in indexes)
    finally:
        runtime.close()


def test_time_extension_concurrent_open_allows_exactly_one(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "ext-concurrent")
    try:
        quest = _confirm_direct_quest(runtime)["quest_ref"]
        barrier = threading.Barrier(2)

        def _worker(idx: int):
            issuer = "agent_runtime" if idx == 0 else "research_graph"
            barrier.wait(timeout=10)
            try:
                return ("ok", _open_ext(runtime, quest, issuer=issuer, key=f"c{idx}"))
            except (DomainRejected, OwnerConflict) as err:
                return ("conflict", err)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_worker, (0, 1)))
        statuses = sorted(kind for kind, _ in results)
        assert statuses == ["conflict", "ok"], results
        with runtime._database.read() as conn:
            open_count = conn.execute(
                text(
                    "SELECT COUNT(*) FROM owner_human_requests "
                    "WHERE quest_ref=:q AND kind='research_time_extension' AND status='open'"
                ),
                {"q": quest},
            ).scalar_one()
        assert open_count == 1
    finally:
        runtime.close()


def test_time_extension_rejects_caller_supplied_budget_revision(tmp_path: Path) -> None:
    runtime = _root_runtime(tmp_path / "ext-no-budget-rev")
    try:
        run, channel = _bundle_root_channel(runtime)
        quest = runtime.owners.agent_runtime.query_managed_run(run.run_ref)["quest_ref"]
        budget = runtime.owners.advancement_engine.query_research_time(quest)
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            headers = _initialized_child(client, channel.connection.token)
            # Schema rejects 64-hex budget_revision
            bad = _tool_call(
                client,
                headers,
                operation_id=ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
                request_id=10,
                arguments={
                    "effect_id": "bad-ext",
                    "request_kind": "research_time_extension",
                    "obligation": "Allow extra time.",
                    "condition": {
                        "impact": "Otherwise stop early.",
                        "time_extension": {
                            "budget_revision": budget["budget_revision"],
                            "requested_additional_seconds": 3600,
                        },
                    },
                    "acceptance_conditions": ["Approved."],
                },
            )
            assert bad["isError"] is True
            # Clean call without budget_revision succeeds and freezes it internally
            ok = _structured(
                _tool_call(
                    client,
                    headers,
                    operation_id=ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
                    request_id=11,
                    arguments={
                        "effect_id": "good-ext",
                        "request_kind": "research_time_extension",
                        "obligation": "Allow extra time.",
                        "condition": {
                            "impact": "Otherwise stop early.",
                            "time_extension": {"requested_additional_seconds": 3600},
                        },
                        "acceptance_conditions": ["Approved."],
                    },
                )
            )
            req = runtime.owners.agent_runtime.query_human_request(ok["request_ref"])
            assert req["target_assertion"]["condition"]["time_extension"]["budget_revision"] == budget["budget_revision"]
    finally:
        runtime.close()


def test_time_extension_revision_carries_open_effect(tmp_path: Path) -> None:
    runtime = _root_runtime(tmp_path / "ext-revise-effect")
    try:
        run, channel = _bundle_root_channel(runtime)
        ar = runtime.owners.agent_runtime
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            headers = _initialized_child(client, channel.connection.token)
            opened = _structured(
                _tool_call(
                    client,
                    headers,
                    operation_id=ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
                    request_id=10,
                    arguments={
                        "effect_id": "eff-revise",
                        "request_kind": "research_time_extension",
                        "obligation": "Allow 1 hour.",
                        "condition": {
                            "impact": "Need more time.",
                            "time_extension": {"requested_additional_seconds": 3600},
                        },
                        "acceptance_conditions": ["Human approves."],
                    },
                )
            )
            orig_ref = opened["request_ref"]
            orig = ar.query_human_request(orig_ref)
            waiter = orig["direct_waiters"][0]
            new_target = {
                "condition": {
                    "impact": "Need more time.",
                    "time_extension": {"requested_additional_seconds": 7200},
                }
            }
            revised = ar.revise_human_request(
                orig_ref,
                expected_revision=1,
                obligation="Allow 2 hours.",
                target_assertion=new_target,
                acceptance_conditions=("Human approves revised allowance.",),
                direct_waiters=(
                    {
                        "waiter_ref": waiter["waiter_ref"],
                        "generation": waiter["generation"],
                        "target_assertion": new_target,
                        "wait_scope": "local",
                        "other_blockers": [],
                    },
                ),
                idempotency_key="revise-eff-1",
            )
            assert revised["revision"] == 2
            assert revised["open_effect"] is not None
            assert revised["open_effect"]["effect_id"] == "eff-revise"
            assert revised["open_effect"]["yield"]["request_ref"] == revised["request_ref"]
            reconciled = _structured(
                _tool_call(
                    client,
                    headers,
                    operation_id="effects.reconcile",
                    request_id=11,
                    arguments={
                        "operation_id": ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
                        "effect_id": "eff-revise",
                    },
                )
            )
            assert reconciled["status"] == "accepted"
            assert reconciled["request_ref"] == revised["request_ref"]
            # Original open_effect command row was updated to point to the transferred successor revision
            with runtime._database.read() as conn:
                cmd_result_ref = conn.execute(
                    text(
                        "SELECT result_ref FROM owner_human_request_commands "
                        "WHERE issuer = 'agent_runtime' AND command_kind = 'open_effect' "
                        "AND result_ref = :r"
                    ),
                    {"r": revised["request_ref"]},
                ).scalar_one()
            assert cmd_result_ref == revised["request_ref"]
            # Regression #5: HTTP approval on revised :r2 + reconcile_root_human_request succeeds
            # without root_human_request_scope_stale
            budget = runtime.owners.advancement_engine.query_research_time(
                ar.query_managed_run(run.run_ref)["quest_ref"]
            )
            auth = client.post(
                "/auth/bootstrap",
                headers={"Origin": "http://testserver"},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            assert auth.status_code == 200, auth.text
            approve_resp = client.post(
                f"/api/v1/human-requests/{revised['request_ref']}/responses",
                headers={
                    "Origin": "http://testserver",
                    "X-CSRF-Token": auth.json()["csrf_token"],
                    "Idempotency-Key": "approve-revised-r2",
                },
                json={
                    "decision": "provided",
                    "facts": {
                        "time_budget_decision": {
                            "decision": "approve",
                            "expected_revision": budget["budget_revision"],
                            "additional_seconds": 7200,
                        }
                    },
                    "note": "Approved revised allowance.",
                },
            )
            assert approve_resp.status_code == 201, approve_resp.text
            settled = ar.reconcile_root_human_request(revised["request_ref"])
            assert settled is not None
            assert settled["request_ref"] == revised["request_ref"]
            assert settled["status"] == "satisfied"
            assert settled["direct_waiters"][0]["status"] == "consumed"
    finally:
        runtime.close()


def test_time_extension_hc_approve_vs_reject_mutual_exclusion(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "ext-hc-mutex")
    try:
        ae = runtime.owners.advancement_engine
        hc = runtime.owners.human_collaboration
        quest = _confirm_direct_quest(runtime)["quest_ref"]
        before = ae.query_research_time(quest)
        req = _open_ext(runtime, quest, key="mutex")
        rev = before["budget_revision"]
        barrier = threading.Barrier(2)

        def _approve():
            barrier.wait(timeout=10)
            try:
                return (
                    "approve_ok",
                    hc.respond_to_human_request(
                        req["request_ref"],
                        decision="provided",
                        facts={"time_budget_decision": {"decision": "approve", "expected_revision": rev, "additional_seconds": 3600}},
                        note="Approve.",
                        idempotency_key="mutex-approve",
                    ),
                )
            except (DomainRejected, OwnerConflict) as err:
                return ("approve_conflict", err)

        def _decline():
            barrier.wait(timeout=10)
            try:
                return (
                    "decline_ok",
                    hc.respond_to_human_request(
                        req["request_ref"],
                        decision="declined",
                        facts={},
                        note="Decline.",
                        idempotency_key="mutex-decline",
                    ),
                )
            except (DomainRejected, OwnerConflict) as err:
                return ("decline_conflict", err)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_approve)
            f2 = pool.submit(_decline)
            r1, r2 = f1.result(), f2.result()
        outcomes = {r1[0], r2[0]}
        assert outcomes in ({"approve_ok", "decline_conflict"}, {"decline_ok", "approve_conflict"}), (r1, r2)
        after = ae.query_research_time(quest)
        if "approve_ok" in outcomes:
            assert after["approved_seconds"] == before["approved_seconds"] + 3600
        else:
            assert after["approved_seconds"] == before["approved_seconds"]
        # Regression #3: once a decisive response exists, a subsequent non-decisive note is rejected
        with pytest.raises(DomainRejected) as note_exc:
            hc.respond_to_human_request(
                req["request_ref"],
                decision="provided",
                facts={},
                note="Late note after decision.",
                idempotency_key="mutex-late-note",
            )
        assert note_exc.value.code == "resource.conflict"
        # Regression #4: no pending reply delivery left behind to starve recovery
        with runtime._database.read() as conn:
            pending_deliveries = conn.execute(
                text(
                    "SELECT COUNT(*) FROM hc_reply_deliveries "
                    "WHERE request_ref = :r AND state != 'ready'"
                ),
                {"r": req["request_ref"]},
            ).scalar_one()
        assert pending_deliveries == 0
    finally:
        runtime.close()


def test_time_extension_stale_cas_returns_409_without_overwriting(tmp_path: Path, monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    runtime = _runtime(tmp_path / "ext-cas")
    try:
        ae = runtime.owners.advancement_engine
        quest = _confirm_direct_quest(runtime)["quest_ref"]
        before = ae.query_research_time(quest)
        old_rev = before["budget_revision"]
        req = _open_ext(runtime, quest, key="cas", expires_at=1050.0)
        # Mutate the budget out-of-band so the frozen revision becomes stale
        with runtime._database.fenced_write() as conn:
            from meta_research.quest_research_time import apply_quest_time_budget
            newer = apply_quest_time_budget(
                conn,
                quest_ref=quest,
                expected_revision=old_rev,
                approval_ref="manual-update-1",
                request_ref="manual-req-1",
                response_ref="manual-resp-1",
                additional_seconds=7200,
            )
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            auth = client.post(
                "/auth/bootstrap",
                headers={"Origin": "http://testserver"},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            resp = client.post(
                f"/api/v1/human-requests/{req['request_ref']}/responses",
                headers={
                    "Origin": "http://testserver",
                    "X-CSRF-Token": auth.json()["csrf_token"],
                    "Idempotency-Key": "stale-approve",
                },
                json={
                    "decision": "provided",
                    "facts": {
                        "time_budget_decision": {
                            "decision": "approve",
                            "expected_revision": old_rev,
                            "additional_seconds": 3600,
                        }
                    },
                    "note": "Stale approval.",
                },
            )
            assert resp.status_code == 409, resp.text
            assert resp.json()["detail"]["code"] == "quest_time_budget_revision_stale"
        after = ae.query_research_time(quest)
        assert after["budget_revision"] == newer["budget_revision"]
        assert after["approved_seconds"] == before["approved_seconds"] + 7200
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Slice 2: human_guidance complete vs full_read, hidden M1脱敏, zero 64-hex
# ---------------------------------------------------------------------------


def test_human_guidance_pagination_complete_vs_full_read_and_zero_hex64(tmp_path: Path) -> None:
    from test_guidance_scope_alignment import _confirm_guidance
    from test_human_guidance_providers import _tool
    from test_target_root_finalizer import _admit_independent_target_root, _current_bundle_runtime

    runtime = _current_bundle_runtime(tmp_path / "guidance-pages")
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(runtime)
        launch = runtime.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        runtime.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-guidance-pages",
        )
        quest_ref = launch.quest_ref
        long_text = "Preserve the calibration control carefully. " * 20
        _confirm_guidance(
            runtime,
            quest_ref,
            {"kind": "quest", "quest_ref": quest_ref},
            strength=3,
            text=long_text,
        )
        adapter = runtime.harnesses._adapters["codex"]
        invoke = adapter.invoke
        captured = {}

        def _exercise(invocation):
            if invocation.root_kind != "target" or captured:
                return invoke(invocation)
            token = invocation.mcp_token
            inbox = _tool(runtime, token, "human_guidance.read")
            _assert_no_hex64(inbox, "inbox")
            delivery, = inbox["deliveries"]
            dref = delivery["delivery_ref"]

            # First page (partial)
            p1 = _tool(
                runtime, token, "human_guidance.read",
                delivery_ref=dref, effect_id="gpage-1", offset=0, limit=256,
            )
            _assert_no_hex64(p1, "p1")
            assert "original_text" not in p1
            assert p1["complete"] is False
            assert p1["full_read"] is False
            assert p1["next_offset"] is not None
            doc_len = p1["document_length"]
            assert doc_len > 512

            # Jump directly to the last page -> complete=True, next_offset=None, full_read=False
            jump_offset = doc_len - 120
            # Advance to valid UTF-8 boundary (ASCII here)
            p_jump = _tool(
                runtime, token, "human_guidance.read",
                delivery_ref=dref, effect_id="gpage-jump", offset=jump_offset, limit=256,
            )
            assert p_jump["complete"] is True
            assert p_jump["next_offset"] is None
            assert p_jump["full_read"] is False

            # Sequential fill from p1["next_offset"] to jump_offset covers entire frozen document
            cursor = p1["next_offset"]
            idx = 0
            last_page = p_jump
            while cursor < doc_len:
                last_page = _tool(
                    runtime, token, "human_guidance.read",
                    delivery_ref=dref, effect_id=f"gpage-seq-{idx}", offset=cursor, limit=256,
                )
                idx += 1
                if last_page["next_offset"] is None:
                    break
                cursor = last_page["next_offset"]
            assert last_page["complete"] is True
            assert last_page["next_offset"] is None
            assert last_page["full_read"] is True

            # Minimal feedback return & short guidance_effect_<12b36>
            fb = _tool(
                runtime, token, "human_guidance.feedback",
                delivery_ref=dref,
                effect_id="fb-pages",
                understanding="Preserving calibration control.",
                reasons="Follows confirmed human direction.",
                disposition="applied",
                goal_impact="none",
            )
            assert set(fb) == {"status", "delivery_ref", "disposition", "goal_impact"}
            assert fb["status"] == "accepted"

            # human_interaction.read guidance/treatments & research_memory.content.read are zero 64-hex
            g_list = _tool(runtime, token, "human_interaction.read", entry_kind="guidance")
            _assert_no_hex64(g_list, "guidance_list")
            g_item = g_list["items"][0]
            assert "version_ref" not in g_item["reader"]["arguments"]
            g_detail = _tool(
                runtime, token, g_item["reader"]["operation_id"], **g_item["reader"]["arguments"]
            )
            _assert_no_hex64(g_detail, "guidance_detail")
            t_list = _tool(
                runtime, token, "human_interaction.read",
                entry_kind="treatments", constraint_ref=g_item["constraint_ref"],
            )
            _assert_no_hex64(t_list, "treatments_list")
            t_item = t_list["items"][0]
            assert re.fullmatch(r"guidance_effect_[0-9a-z]{12}", t_item["treatment_ref"])
            assert "version_ref" not in t_item["reader"]["arguments"]
            t_detail = _tool(
                runtime, token, t_item["reader"]["operation_id"], **t_item["reader"]["arguments"]
            )
            _assert_no_hex64(t_detail, "treatment_detail")
            c_guide = _tool(
                runtime, token, "research_memory.content.read",
                source_ref=g_item["constraint_ref"],
            )
            _assert_no_hex64(c_guide, "content_guidance")
            c_treat = _tool(
                runtime, token, "research_memory.content.read",
                source_ref=t_item["treatment_ref"],
            )
            _assert_no_hex64(c_treat, "content_treatment")
            captured["ok"] = True
            return invoke(invocation)

        adapter.invoke = _exercise
        res = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Verify guidance pagination and zero hex64.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert res.status == "executed"
        assert captured.get("ok") is True
    finally:
        runtime.close()


def test_human_guidance_hidden_m1_zero_leak_and_isomorphic_not_found(tmp_path: Path) -> None:
    from test_public_work_materials import _source
    from test_guidance_scope_alignment import _confirm_guidance
    from test_human_guidance_providers import _tool
    from test_target_root_finalizer import _admit_independent_target_root, _current_bundle_runtime

    runtime = _current_bundle_runtime(tmp_path / "hidden-m1")
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(runtime)
        launch = runtime.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        runtime.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-hidden-m1",
        )
        quest_ref = launch.quest_ref
        f1 = tmp_path / "secret-m1.txt"
        f2 = tmp_path / "public-m2.txt"
        f1.write_text("SECRET_M1_CONTENT", encoding="utf-8")
        f2.write_text("PUBLIC_M2_CONTENT", encoding="utf-8")
        base_url = "http://127.0.0.1:8999"
        with TestClient(create_app(runtime, base_url=base_url, control_key="ctrl"), base_url=base_url) as client:
            auth = client.post(
                "/auth/bootstrap",
                headers={"Origin": base_url},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            assert auth.status_code == 200, auth.text
            headers = {"Origin": base_url, "X-CSRF-Token": auth.json()["csrf_token"]}
            r_guide = client.post(
                "/api/v1/human-collaboration/guidance",
                headers={**headers, "Idempotency-Key": "guide-mats-1"},
                json={
                    "scope_ref": f"quest:{quest_ref}",
                    "text": "Guidance with materials.",
                    "strength": 3,
                    "work_materials": {
                        "receiver": runtime.owners.human_collaboration.material_receiver("quest", quest_ref),
                        "selections": [_source(client, f1, "Secret M1"), _source(client, f2, "Public M2")],
                        "description": "Guidance materials",
                    },
                },
            )
            assert r_guide.status_code == 201, r_guide.text
            guide = r_guide.json()
            refs = guide["work_materials"][0]["references"]
            m1_internal = refs[0]["reference_ref"]
            m2_internal = refs[1]["reference_ref"]
            # Frozen guidance_json must NOT contain work_material_refs or work_materials
            with runtime._database.read() as conn:
                gjson = conn.execute(
                    text("SELECT guidance_json FROM hc_soft_constraints WHERE constraint_ref=:c"),
                    {"c": guide["constraint_ref"]},
                ).scalar_one()
            assert "work_material_refs" not in gjson
            assert "work_materials" not in gjson

            # Hide M1
            vis = client.patch(
                f"/api/v1/work-materials/{m1_internal}/visibility",
                headers={**headers, "Idempotency-Key": "hide-m1"},
                json={"visible_to_agents": False},
            )
            assert vis.status_code == 200, vis.text

            adapter = runtime.harnesses._adapters["codex"]
            invoke = adapter.invoke
            captured = {}

            def _check(invocation):
                if invocation.root_kind != "target" or captured:
                    return invoke(invocation)
                token = invocation.mcp_token
                inbox = _tool(runtime, token, "human_guidance.read")
                delivery, = inbox["deliveries"]
                exact = _tool(
                    runtime, token, "human_guidance.read",
                    delivery_ref=delivery["delivery_ref"], effect_id="read-mats",
                )
                replay = _tool(
                    runtime, token, "human_guidance.read",
                    delivery_ref=delivery["delivery_ref"], effect_id="read-mats",
                )
                reconciled = _tool(
                    runtime, token, "effects.reconcile",
                    operation_id="human_guidance.read", effect_id="read-mats",
                )
                for view in (exact, replay, reconciled):
                    keys = [m["material_key"] for m in view["materials"]]
                    assert "M1" not in keys
                    assert "M2" in keys
                    assert str(f1) not in str(view)
                # Isomorphic resource.not_found for hidden M1, nonexistent M99, and raw internal ref
                codes = []
                for ref in ("M1", "M99", m1_internal):
                    st, resp, _ = runtime.harnesses.dispatch_mcp_http(
                        token,
                        {
                            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {
                                "name": "tools.call",
                                "arguments": {
                                    "operation_id": "human_interaction.read",
                                    "arguments": {"entry_kind": "materials", "reference_ref": ref},
                                },
                            },
                        },
                        mcp_session_id=None,
                    )
                    assert st == 200
                    assert resp["result"]["isError"] is True
                    codes.append(resp["result"]["structuredContent"]["code"])
                assert codes == ["resource.not_found", "resource.not_found", "resource.not_found"]
                # Materials list includes M2 only
                mat_list = _tool(runtime, token, "human_interaction.read", entry_kind="materials")
                _assert_no_hex64(mat_list, "mat_list")
                assert all(item["reference_ref"] != "M1" for item in mat_list["items"])
                assert m2_internal not in str(mat_list)
                captured["ok"] = True
                return invoke(invocation)

            adapter.invoke = _check
            res = runtime.harnesses.run_or_resume_target_root(
                admission.run.request_ref,
                prompt="Verify hidden M1 zero leak.",
                mcp_base_url="http://127.0.0.1:8999",
            )
            assert res.status == "executed"
            assert captured.get("ok") is True
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Slice 3: quest_goal.read / .evolve 3A + B1-13
# ---------------------------------------------------------------------------


def test_quest_goal_background_3dim_operation_basis_dual_pagination_and_zero_hex64(tmp_path: Path) -> None:
    from test_guidance_scope_alignment import _confirm_guidance
    from test_human_guidance_providers import _tool
    from meta_research.runtime_conditions import read_runtime_conditions, save_runtime_conditions
    from test_target_root_finalizer import _admit_independent_target_root, _current_bundle_runtime

    runtime = _current_bundle_runtime(tmp_path / "goal-3dim")
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(runtime)
        launch = runtime.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        runtime.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-goal-3dim",
        )
        quest_ref = launch.quest_ref
        # Initial background None normalizes to ""
        initial = runtime.owners.research_graph.query_current_quest_goal_revision(quest_ref)
        assert isinstance(initial["background"], str)
        init_rev = initial["goal_revision_ref"]
        # 1-arg query_quest_goal_revision_detail still works for Web
        assert runtime.owners.research_graph.query_quest_goal_revision_detail(init_rev)["goal_revision_ref"] == init_rev
        # 2-arg scoped query returns None on foreign Quest
        assert runtime.owners.research_graph.query_quest_goal_revision_detail(init_rev, quest_ref="quest_foreign") is None

        guide = _confirm_guidance(
            runtime, quest_ref, {"kind": "quest", "quest_ref": quest_ref},
            strength=5, text="Update goal background and direction.",
        )
        adapter = runtime.harnesses._adapters["codex"]
        invoke = adapter.invoke
        captured = {}

        def _exercise(invocation):
            if invocation.root_kind != "target" or captured:
                return invoke(invocation)
            token = invocation.mcp_token
            # Fresh read: all 3 dims match -> operation_basis omitted & zero 64-hex
            v0 = _tool(runtime, token, "research_graph.quest_goal.read")
            _assert_no_hex64(v0, "v0")
            assert "operation_basis" not in v0
            assert v0["history"]["total"] == 1 and v0["history"]["next_offset"] is None
            assert v0["intents"]["next_offset"] is None if "intents" in v0 else v0["work"]["intents"]["next_offset"] is None

            # Single-revision mode covers seq=0; cross-Quest / nonexistent isomorphic not_found
            seq0 = _tool(runtime, token, "research_graph.quest_goal.read", goal_revision_ref=init_rev)
            _assert_no_hex64(seq0, "seq0")
            assert seq0["status"] == "ready" and seq0["result"]["sequence"] == 0
            nf1 = _tool(runtime, token, "research_graph.quest_goal.read", goal_revision_ref="goal_rev_nonexistent1")
            nf2 = _tool(runtime, token, "research_graph.quest_goal.read", goal_revision_ref="goal_rev_otherquest00")
            assert nf1 == {"status": "not_found", "result": None} == nf2

            # Combining goal_revision_ref with pagination rejected
            st, bad_combo, _ = runtime.harnesses.dispatch_mcp_http(
                token,
                {
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {
                        "name": "tools.call",
                        "arguments": {
                            "operation_id": "research_graph.quest_goal.read",
                            "arguments": {"goal_revision_ref": init_rev, "history_limit": 1},
                        },
                    },
                },
                mcp_session_id=None,
            )
            assert st == 200 and bad_combo["result"]["isError"] is True
            assert bad_combo["result"]["structuredContent"]["code"] == "input.invalid"

            # Evolve with explicit background, omitting conditions
            delivery, = _tool(runtime, token, "human_guidance.read")["deliveries"]
            d1 = {
                "expected_revision": init_rev,
                "cause": {"kind": "human_guidance", "delivery_ref": delivery["delivery_ref"]},
                "replacement": {
                    "goal": "Goal v1",
                    "completion_criteria": "Criteria v1",
                    "background": "Initial explicit background.",
                },
                "criteria_review": "Reviewed criteria.",
                "judgment": "Set background.",
                "following_direction": "Proceed with v1.",
            }
            ev1 = _tool(runtime, token, "research_graph.quest_goal.evolve", effect_id="ev-bg-1", decision=d1)
            assert set(ev1) == {"status", "goal_revision_ref", "sequence", "intents_summary"}
            assert ev1["sequence"] == 1
            # Replay before reading back returns identical compact result
            rep1 = _tool(runtime, token, "research_graph.quest_goal.evolve", effect_id="ev-bg-1", decision=d1)
            assert rep1 == ev1

            # After goal evolved, frozen cut detects goal_changed with pointer only (no inline old text)
            v1 = _tool(runtime, token, "research_graph.quest_goal.read", history_offset=0, history_limit=1)
            _assert_no_hex64(v1, "v1")
            assert v1["current"]["background"] == "Initial explicit background."
            assert v1["history"]["total"] == 2 and v1["history"]["next_offset"] == 1
            basis = v1["operation_basis"]
            assert basis["goal"]["goal_revision_ref"] == init_rev
            assert "background" in basis["goal"]["changed_fields"]
            assert "goal" not in basis["goal"] or not isinstance(basis["goal"].get("goal"), str)

            # Mutate runtime conditions -> conditions_changed: True
            rc = read_runtime_conditions(runtime.data_root.root, quest_ref)
            save_runtime_conditions(
                runtime.data_root.root, quest_ref,
                text="Updated runtime conditions for 3-dim diff test.",
                expected_revision=rc["revision"],
            )
            v1_cond = _tool(runtime, token, "research_graph.quest_goal.read")
            assert v1_cond["operation_basis"].get("conditions_changed") is True
            captured["ev1_ref"] = ev1["goal_revision_ref"]
            result = invoke(invocation)
            from test_harness_target_root_recovery import _signed_fixture_receipt
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return result

        adapter.invoke = _exercise
        res1 = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Exercise Goal 3A turn 1.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert res1.status == "executed"

        # Turn 2: omit background -> inherits parent; then turn 3: explicit "" clears it
        def _exercise_inherit(invocation):
            if invocation.root_kind != "target" or "ev2_ref" in captured:
                return invoke(invocation)
            token = invocation.mcp_token
            delivery, = _tool(runtime, token, "human_guidance.read")["deliveries"]
            d2 = {
                "expected_revision": captured["ev1_ref"],
                "cause": {"kind": "human_guidance", "delivery_ref": delivery["delivery_ref"]},
                "replacement": {"goal": "Goal v2", "completion_criteria": "Criteria v2"},
                "criteria_review": "Reviewed criteria v2.",
                "judgment": "Omit background to inherit.",
                "following_direction": "Proceed with v2.",
            }
            ev2 = _tool(runtime, token, "research_graph.quest_goal.evolve", effect_id="ev-bg-2", decision=d2)
            # Replay with exact original omitted command succeeds without hash mismatch
            assert _tool(runtime, token, "research_graph.quest_goal.evolve", effect_id="ev-bg-2", decision=d2) == ev2
            v2 = _tool(runtime, token, "research_graph.quest_goal.read")
            assert v2["current"]["background"] == "Initial explicit background."
            # Clear background in turn 3 (new operation cut)
            captured["ev2_ref"] = ev2["goal_revision_ref"]
            result = invoke(invocation)
            from test_harness_target_root_recovery import _signed_fixture_receipt
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return result

        adapter.invoke = _exercise_inherit
        res2 = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Exercise Goal 3A turn 2.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert res2.status == "executed"
        assert "ev2_ref" in captured

        def _exercise_clear(invocation):
            if invocation.root_kind != "target" or "ev3_ref" in captured:
                return invoke(invocation)
            token = invocation.mcp_token
            delivery, = _tool(runtime, token, "human_guidance.read")["deliveries"]
            d3 = {
                "expected_revision": captured["ev2_ref"],
                "cause": {"kind": "human_guidance", "delivery_ref": delivery["delivery_ref"]},
                "replacement": {"goal": "Goal v3", "completion_criteria": "Criteria v3", "background": ""},
                "criteria_review": "Reviewed criteria v3.",
                "judgment": "Clear background explicitly.",
                "following_direction": "Proceed with v3.",
            }
            ev3 = _tool(runtime, token, "research_graph.quest_goal.evolve", effect_id="ev-bg-3", decision=d3)
            v3 = _tool(runtime, token, "research_graph.quest_goal.read")
            assert v3["current"]["background"] == ""
            captured["ev3_ref"] = ev3["goal_revision_ref"]
            result = invoke(invocation)
            from test_harness_target_root_recovery import _signed_fixture_receipt
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return result

        adapter.invoke = _exercise_clear
        res3 = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Exercise Goal 3A turn 3.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert res3.status == "executed"
        assert "ev3_ref" in captured
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Slice 4: target_workspace_note Q8b / D13 / S6
# ---------------------------------------------------------------------------


def test_target_workspace_note_upstream_required_running_guard_and_frozen_replay(tmp_path: Path, monkeypatch) -> None:
    from test_public_plan_stage import _confirm_direct_quest as _cdq
    from test_root_workspace import _make
    from test_stage_asset_intake import channel

    runtime = _make(tmp_path / "note-q8b")
    try:
        confirmed = _cdq(runtime)
        quest_ref = confirmed["quest_ref"]
        question = SimpleNamespace(quest_ref=quest_ref, question_ref=confirmed["question_ref"])
        _context, call = channel(runtime, question, stage_name="note-q8b")

        # Upstream stage omitting target_ref rejected with input.invalid
        missing = call(
            "research_memory.assets.intake",
            effect_id="note-missing-ref",
            intake={
                "source_kind": "file",
                "custody_mode": "managed",
                "display_name": "note.md",
                "target_workspace_note": {"relative_path": "outputs/analysis/research-note.md"},
            },
        )
        assert missing["isError"] is True
        assert missing["structuredContent"]["code"] == "input.invalid"

        # Passing 64-hex expected_content_hash rejected by schema
        with_hash = call(
            "research_memory.assets.intake",
            effect_id="note-with-hash",
            intake={
                "source_kind": "file",
                "custody_mode": "managed",
                "display_name": "note.md",
                "target_workspace_note": {
                    "target_ref": "target_x",
                    "relative_path": "outputs/analysis/research-note.md",
                    "expected_content_hash": "a" * 64,
                },
            },
        )
        assert with_hash["isError"] is True
        assert with_hash["structuredContent"]["code"] == "semantic_input_schema_mismatch"

        # Seed a real terminal workspace file and verify frozen replay after file mutation
        ws_dir = tmp_path / "ws-terminal"
        note_file = ws_dir / "outputs" / "analysis" / "research-note.md"
        note_file.parent.mkdir(parents=True, exist_ok=True)
        original = b"# Original frozen note\n"
        note_file.write_bytes(original)
        original_hash = hashlib.sha256(original).hexdigest()
        ws_stub = SimpleNamespace(target_ref="target_term_1", target_run_ref="trun_term_1", workspace_ref="ws_term_1")
        monkeypatch.setattr(runtime.owners.research_graph, "verify_target_quest_scope", lambda _t, *, quest_ref: None)
        from meta_research.owners.target_run_runtime import SQLiteTargetRunAgentAuthority

        monkeypatch.setattr(SQLiteTargetRunAgentAuthority, "resolve_target_note_workspace", lambda _s, _t: (ws_stub, ws_dir))
        args = {
            "effect_id": "note-term-1",
            "intake": {
                "source_kind": "file",
                "custody_mode": "managed",
                "display_name": "note.md",
                "media_type": "text/markdown",
                "target_workspace_note": {
                    "target_ref": "target_term_1",
                    "relative_path": "outputs/analysis/research-note.md",
                },
            },
        }
        first = call("research_memory.assets.intake", **args)
        assert first["isError"] is False, first
        _assert_no_hex64(first["structuredContent"], "target_note_first")
        vref = first["structuredContent"]["asset"]["version_ref"]
        assert runtime.owners.research_memory.query_asset_version(vref).content_hash == original_hash

        # Overwrite and then delete file on disk: same-key replay MUST return original frozen asset
        note_file.write_bytes(b"# Mutated note\n")
        replay_mut = call("research_memory.assets.intake", **args)
        assert replay_mut["isError"] is False
        _assert_no_hex64(replay_mut["structuredContent"], "target_note_replay_mut")
        assert replay_mut["structuredContent"]["asset"]["version_ref"] == vref
        note_file.unlink()
        replay_del = call("research_memory.assets.intake", **args)
        assert replay_del["isError"] is False
        _assert_no_hex64(replay_del["structuredContent"], "target_note_replay_del")
        assert replay_del["structuredContent"]["asset"]["version_ref"] == vref
        assert runtime.owners.research_memory.query_asset_version(vref).content_hash == original_hash
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Review Fix Regressions (#1, #2, #8)
# ---------------------------------------------------------------------------


def test_proposal_conversion_with_materials_does_not_freeze_work_materials(tmp_path: Path) -> None:
    """Regression #1: proposal->constraint conversion strips work_materials from guidance_json and prompt events."""
    from meta_research.human_guidance import _guidance_event
    from test_public_human_collaboration_ladder import (
        _DeterministicDraftingProvider,
        _confirm_direct_quest as _confirm_hc,
        _runtime as _hc_runtime,
    )
    from test_public_work_materials import _source

    runtime = _hc_runtime(tmp_path / "prop-mat-no-freeze", _DeterministicDraftingProvider())
    try:
        human = runtime.owners.human_collaboration
        init_id = _confirm_hc(runtime)["initialization_id"]
        for _ in range(8):
            if not human.reconcile_once():
                break
        quest_ref = human.query_quest_creation(init_id)["quest_ref"]
        scope_ref = f"quest:{quest_ref}"
        mat_file = tmp_path / "prop-secret.txt"
        mat_file.write_text("PROPOSAL_MAT_SECRET", encoding="utf-8")
        base_url = "http://testserver"
        with TestClient(create_app(runtime, base_url=base_url, control_key="ctrl"), base_url=base_url) as client:
            auth = client.post(
                "/auth/bootstrap",
                headers={"Origin": base_url},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            assert auth.status_code == 200, auth.text
            headers = {"Origin": base_url, "X-CSRF-Token": auth.json()["csrf_token"]}
            wm_command = {
                "receiver": human.material_receiver("quest", quest_ref),
                "selections": [_source(client, mat_file, "Proposal Material")],
                "description": "Material attached to proposal",
            }
            proposal_value = {
                "proposal_kind": "soft_constraint",
                "text": "Follow proposal with material.",
                "assistant_understanding": "Apply material guidance.",
                "applies_to": ["Quest scope"],
                "semantic_scope": {"kind": "quest", "quest_ref": quest_ref},
                "strength": 4,
                "preserve_conditions": ["Goal unchanged"],
                "work_materials": wm_command,
            }
            proposal = human.record_agent_proposal(scope_ref, proposal_value, "prop-mat-record")
            converted = client.post(
                "/api/v1/human-collaboration/guidance",
                headers={**headers, "Idempotency-Key": "prop-mat-convert"},
                json={
                    "scope_ref": scope_ref,
                    "text": proposal_value["text"],
                    "strength": 4,
                    "semantic_scope": proposal_value["semantic_scope"],
                    "proposal_ref": proposal["proposal_ref"],
                    "expected_proposal_hash": proposal["proposal_hash"],
                    "work_materials": wm_command,
                },
            )
            assert converted.status_code == 201, converted.text
            constraint_ref = converted.json()["constraint_ref"]
            with runtime._database.read() as conn:
                gjson = conn.execute(
                    text("SELECT guidance_json FROM hc_soft_constraints WHERE constraint_ref = :c"),
                    {"c": constraint_ref},
                ).scalar_one()
            assert "work_materials" not in gjson
            assert "work_material_refs" not in gjson
            # Prompt event formatter also omits work_materials even if given a legacy dict
            event = _guidance_event(
                {
                    "constraint_ref": constraint_ref,
                    "revision": 1,
                    "guidance": {
                        "text": "Follow proposal.",
                        "strength": 4,
                        "semantic_scope": {"kind": "quest", "quest_ref": quest_ref},
                        "work_materials": wm_command,
                    },
                },
                "active",
                ["gdel_test"],
            )
            assert "work_materials" not in event
    finally:
        runtime.close()


def test_hidden_response_upload_filtered_from_live_push_and_readers(tmp_path: Path) -> None:
    """Regression #2: hiding an uploaded response attachment filters it from guidance_runtime,
    human_interaction.read, and research_memory.content.read, and omits reply_file."""
    from test_public_human_reply_delivery import _login, _open
    from test_root_workspace import _make

    runtime = _make(tmp_path / "hidden-resp-upload")
    try:
        scope, _context, opened = _open(runtime)
        quest_ref = scope["quest_ref"]
        secret_bytes = b"TOP_SECRET_RESPONSE_UPLOAD"
        body = {
            "decision": "provided",
            "facts": {"note_kind": "attachment"},
            "note": "Response with secret upload.",
            "materials": [
                {
                    "kind": "upload",
                    "relative_path": "secret/report.txt",
                    "media_type": "text/plain",
                    "content_base64": base64.b64encode(secret_bytes).decode(),
                }
            ],
        }
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control-key")) as client:
            headers = _login(client, runtime)
            resp = client.post(
                f"/api/v1/human-requests/{opened['request_ref']}/responses",
                headers=headers,
                json=body,
            )
            assert resp.status_code == 201, resp.text
            response_ref = resp.json()["response_ref"]
            # Find the committed work material reference for the uploaded file and hide it
            with runtime._database.read() as conn:
                mat_ref = conn.execute(
                    text(
                        "SELECT r.reference_ref FROM hc_work_material_references r "
                        "JOIN hc_work_material_submissions s USING(submission_ref) "
                        "WHERE s.anchor_ref = :r"
                    ),
                    {"r": opened["request_ref"]},
                ).scalar_one()
            vis = client.patch(
                f"/api/v1/work-materials/{mat_ref}/visibility",
                headers={**headers, "Idempotency-Key": "hide-resp-upload"},
                json={"visible_to_agents": False},
            )
            assert vis.status_code == 200, vis.text

        # 1) guidance_runtime live push events
        from meta_research.human_guidance import GuidanceRuntimeScope

        events = runtime.owners.agent_runtime.root_human_response_events(
            GuidanceRuntimeScope(
                root_kind="acquisition",
                run_ref=scope["run_ref"],
                attempt_ref=scope["attempt_ref"],
                root_session_ref=scope["root_session_ref"],
                fence_ref=scope["fence_ref"],
                runtime_binding_hash=scope["runtime_binding_hash"],
            )
        )
        matching = [e for e in events if e.get("response_ref") == response_ref]
        assert len(matching) == 1
        assert "secret/report.txt" not in json.dumps(matching[0])
        assert (matching[0].get("delivery") or {}).get("reply_file") is None

        # 2) human_interaction.read exact response reader
        from meta_research.human_interaction_operations import _sanitize_public_response

        hc = runtime.owners.human_collaboration
        raw_resp = hc.query_research_help_response(opened["request_ref"], response_ref, quest_ref=quest_ref)["response"]
        sanitized = _sanitize_public_response(hc, quest_ref=quest_ref, response=raw_resp)
        assert "secret/report.txt" not in json.dumps(sanitized)
        assert (sanitized.get("delivery") or {}).get("reply_file") is None

        # 3) research_memory.content.read response reader
        from meta_research.research_content import read_content

        content_page = read_content(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest_ref,
            source_ref=response_ref,
            human_collaboration=hc,
            respect_visibility=True,
        )
        assert "secret/report.txt" not in json.dumps(content_page)
        assert "reply_file" not in json.dumps(content_page)
    finally:
        runtime.close()


def test_project_intent_item_preserves_goal_revision_ref() -> None:
    """Regression #8: paginated work.intents items include goal_revision_ref."""
    from meta_research.quest_goal_operations import _project_intent_item

    projected = _project_intent_item(
        {
            "intent_ref": "intent_1",
            "revision_ref": "goal_rev_abc123def456",
            "decision": {
                "kind": "continue",
                "reason": "Keep running.",
                "work": {"work_ref": "work_1", "target_ref": "target_1", "cycle_ref": "cycle_1"},
            },
            "actual_status": "requested",
        }
    )
    assert projected["goal_revision_ref"] == "goal_rev_abc123def456"
    assert projected["intent_ref"] == "intent_1"
    assert projected["work_ref"] == "work_1"
    assert projected["decision_kind"] == "continue"
