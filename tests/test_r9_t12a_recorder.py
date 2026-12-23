"""Ticket #12a (Workstream B): Recorder privacy (visible_to_agents=1 + M1/M2 alias),
shared TargetOutcomeCard 4+2 states, Bundle brief_reports/notes/escalation, zero KeyError,
behind-the-door source_hash binding, 16/64 KiB paging, gap consistency, and empty-stage skip.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.owners.common import canonical_hash, canonical_json, new_ref
from meta_research.recorder_sources import READ_SOURCE, RecorderChannels
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.timeline_summaries import TimelineSummaryStore
from meta_research.timeline_summary_provider import (
    CodexTimelineSummaryAdapter,
    TimelineSummaryBatchError,
    _validate_node,
)
from meta_research.timeline_summary_sources import TimelineSummarySourceReader

_HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")


# ---------------------------------------------------------------------------
# 1. Privacy fix B1-23: visible_to_agents=1 + scope_material_alias_map M1/M2
# ---------------------------------------------------------------------------


def test_recorder_guidance_hides_invisible_materials_and_projects_m_aliases_without_host_paths(tmp_path):
    from fastapi.testclient import TestClient

    from meta_research.web import create_app
    from test_public_manual_question_lifecycle import _accept_root_question, _build_runtime
    from test_public_work_materials import _source

    runtime = _build_runtime(tmp_path / "rec-privacy")
    try:
        quest_ref, _ = _accept_root_question(runtime, "rec-privacy-seed")

        # Create two local material files; attach both to confirmed guidance, then hide the second!
        vis_file = tmp_path / "secret_host_dir" / "visible_data.csv"
        hid_file = tmp_path / "secret_host_dir" / "hidden_data.csv"
        vis_file.parent.mkdir(parents=True, exist_ok=True)
        vis_file.write_text("x,y\n1,2\n", encoding="utf-8")
        hid_file.write_text("secret,token\n9,9\n", encoding="utf-8")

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
                headers={**headers, "Idempotency-Key": "rec-guide-mats-1"},
                json={
                    "scope_ref": f"quest:{quest_ref}",
                    "text": "Use only authorized experimental data.",
                    "strength": 4,
                    "work_materials": {
                        "receiver": runtime.owners.human_collaboration.material_receiver("quest", quest_ref),
                        "selections": [_source(client, vis_file, "Visible data"), _source(client, hid_file, "Hidden data")],
                        "description": "Guidance datasets",
                    },
                },
            )
            assert r_guide.status_code == 201, r_guide.text
            guide = r_guide.json()
            constraint_ref = guide["constraint_ref"]
            refs = guide["work_materials"][0]["references"]
            m2_internal = refs[1]["reference_ref"]

            # Hide M2 (visible_to_agents=False).
            vis = client.patch(
                f"/api/v1/work-materials/{m2_internal}/visibility",
                headers={**headers, "Idempotency-Key": "rec-hide-m2"},
                json={"visible_to_agents": False},
            )
            assert vis.status_code == 200, vis.text

            reader = TimelineSummarySourceReader(runtime)
            nodes = reader.read(quest_ref)
            guidance_node = next(
                n for n in nodes
                if any(s["ref"] == constraint_ref for s in n["sources"])
            )
            g_source = next(s for s in guidance_node["sources"] if s["ref"] == constraint_ref)
            # Binding must ONLY list M1 (visible), never hidden M2 or raw 64-hex reference_ref!
            assert g_source["binding"]["material_refs"] == ["M1"]
            assert not _HEX64_RE.search(json.dumps(g_source["binding"]["material_refs"]))

            doc = reader.read_source(quest_ref, guidance_node, constraint_ref)
            serialized = json.dumps(doc, ensure_ascii=False)
            assert len(doc["materials"]) == 1
            assert doc["materials"][0]["material_key"] == "M1"
            assert "secret_host_dir" not in serialized
            assert "hidden_data.csv" not in serialized
            assert str(vis_file) not in serialized
            assert not _HEX64_RE.search(serialized)

            # Toggling visibility back on M2 refreshes source_hash without shifting M1!
            hash_before = guidance_node["source_hash"]
            vis_back = client.patch(
                f"/api/v1/work-materials/{m2_internal}/visibility",
                headers={**headers, "Idempotency-Key": "rec-show-m2"},
                json={"visible_to_agents": True},
            )
            assert vis_back.status_code == 200, vis_back.text
            nodes_after = reader.read(quest_ref)
            guidance_node_after = next(
                n for n in nodes_after if n["node_key"] == guidance_node["node_key"]
            )
            assert guidance_node_after["source_hash"] != hash_before
            doc_after = reader.read_source(quest_ref, guidance_node_after, constraint_ref)
            assert [m["material_key"] for m in doc_after["materials"]] == ["M1", "M2"]
            assert "secret_host_dir" not in json.dumps(doc_after, ensure_ascii=False)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 2. Real _read_target zero KeyError + 4+2 TargetOutcomeCard + Bundle escalation
# ---------------------------------------------------------------------------


def test_recorder_reads_real_target_without_keyerror_and_projects_4plus2_and_bundle_escalation(tmp_path):
    from test_formal_run_snapshots import _scenario
    from test_stage_resource_handoff import _accept

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        bundle_req = runtime.bundle_stage.query_current()["stage_run_request"]
        graph = runtime.owners.research_graph.query_target_graph(bundle_req["request_ref"])
        quest_ref = graph.quest_ref
        cycle_ref = graph.cycle_ref

        reader = TimelineSummarySourceReader(runtime)
        nodes = reader.read(quest_ref)
        target_node = next(n for n in nodes if n["kind"] == "target" and n["target_ref"] == handle.target_ref)

        # Reading the "target" source on real query_target_research_context MUST NOT raise KeyError!
        target_ctx_doc = reader.read_source(quest_ref, target_node, handle.target_ref)
        assert target_ctx_doc["target_ref"] == handle.target_ref
        assert "question" in target_ctx_doc
        assert "work_briefs" in target_ctx_doc

        # inline_research_facts uses shared #04a TargetOutcomeCard (runs[], 4+2 status, no legacy result_disposition/blocker).
        facts = reader.inline_research_facts(quest_ref, nodes)
        tfacts = facts[target_node["node_key"]]
        assert tfacts["status"] == "committed"
        assert tfacts["runs"]
        assert "result_disposition" not in tfacts
        assert "blocker" not in tfacts

        # Seed a technical_blocker handoff AND a cancelled (authorization_declined) handoff on sibling targets!
        tech_ref = new_ref("target")
        cancel_ref = new_ref("target")
        hm_tech = new_ref("target_handoff_manifest")
        hm_cancel = new_ref("target_handoff_manifest")
        tech_handoff = {
            "target_ref": tech_ref,
            "handle_history": [{"workspace_ref": "ws_secret", "fence_ref": "f_secret"}],
            "terminal": {
                "kind": "TechnicalBlocker",
                "blocker_ref": new_ref("blocker"),
                "origin": "system",
                "reason": "Single-target GPU OOM after bounded recovery.",
                "attempted_work": "Ran batch size 64 twice.",
                "evidence_refs": [],
                "required_changes": ["Reduce batch size to 16."],
            },
        }
        cancel_handoff = {
            "target_ref": cancel_ref,
            "handle_history": [],
            "terminal": {
                "kind": "UnlaunchedTargetCancellation",
                "barrier_kind": "authorization_declined",
                "reason": "Human declined high-risk external upload.",
            },
        }
        with runtime._database.fenced_write() as conn:
            for idx, (tref, tkey) in enumerate([(tech_ref, "tech-oom-target"), (cancel_ref, "auth-declined-target")], start=2):
                conn.execute(
                    text(
                        "INSERT INTO rg_targets (target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
                        "dependency_refs_json, dependency_refs_hash, receipt_ref, receipt_hash, accepted_at, append_ref) "
                        "SELECT :tref, graph_ref, :tkey, :ord, spec_json, spec_hash, "
                        "'[]', :dep_hash, :rec, :rec_hash, accepted_at + :ord, append_ref "
                        "FROM rg_targets WHERE target_ref = :orig"
                    ),
                    {
                        "tref": tref,
                        "tkey": tkey,
                        "ord": idx,
                        "dep_hash": canonical_hash([]),
                        "rec": new_ref("receipt"),
                        "rec_hash": canonical_hash({"t": tref}),
                        "orig": handle.target_ref,
                    },
                )
            for hm_ref, tref, payload in (
                (hm_tech, tech_ref, tech_handoff),
                (hm_cancel, cancel_ref, cancel_handoff),
            ):
                pjson = canonical_json(payload)
                conn.execute(
                    text(
                        "INSERT INTO ar_target_handoff_manifests "
                        "(manifest_ref, target_ref, handoff_json, handoff_hash, semantic_barrier_fact_ref, published_at) "
                        "VALUES (:mref, :tref, :hjson, :hhash, NULL, 100.0)"
                    ),
                    {"mref": hm_ref, "tref": tref, "hjson": pjson, "hhash": canonical_hash(payload)},
                )
            # Also seed a BundleReport with brief_reports, notes, and non-null escalation!
            report_ref = new_ref("bundle_report")
            report_doc = {
                "bundle_report_ref": report_ref,
                "formal_plan_ref": graph.formal_plan_ref,
                "target_outcomes": [],
                "brief_reports": [
                    {"brief_key": "brief-1", "execution": "partial", "note": "OOM on large batch; baseline committed."}
                ],
                "notes": "Baseline finished cleanly; large batch hit OOM and needs smaller scope.",
                "escalation": {
                    "reason": "Need smaller batch or extra VRAM budget.",
                    "evidence_refs": [],
                    "suggested_changes": "Adjust brief-1 batch budget.",
                },
            }
            srun = conn.execute(
                text("SELECT run_ref FROM ar_stage_runs WHERE request_ref = :req LIMIT 1"),
                {"req": graph.request_ref},
            ).mappings().one()
            satt = conn.execute(
                text("SELECT attempt_ref FROM ar_stage_attempts WHERE run_ref = :run LIMIT 1"),
                {"run": srun["run_ref"]},
            ).mappings().one()
            sfence = conn.execute(
                text("SELECT fence_ref FROM ar_execution_fences WHERE run_ref = :run LIMIT 1"),
                {"run": srun["run_ref"]},
            ).mappings().one()
            fp_rec = conn.execute(
                text("SELECT receipt_ref FROM rg_formal_plan_content_acceptances WHERE formal_plan_ref = :fp LIMIT 1"),
                {"fp": graph.formal_plan_ref},
            ).scalar_one()
            zero_h = canonical_hash({})
            conn.execute(
                text(
                    "INSERT INTO ar_bundle_reports ("
                    "report_ref, run_ref, ordinal, request_ref, attempt_ref, fence_ref, formal_plan_ref, "
                    "plan_document_hash, formal_plan_content_receipt_ref, formal_plan_content_receipt_hash, "
                    "formal_plan_projection_digest, formal_plan_projection_receipt_ref, formal_plan_projection_receipt_hash, "
                    "completion_contract_hash, formal_plan_briefs_hash, target_graph_ref, target_graph_generation, "
                    "target_set_hash, coverage_hash, target_graph_receipt_ref, target_graph_receipt_hash, "
                    "target_refs_json, target_refs_hash, notice_refs_json, notice_refs_hash, "
                    "handoff_manifest_refs_json, handoff_manifest_refs_hash, target_commit_receipts_json, "
                    "target_commit_receipts_hash, report_json, report_hash, disposition, idempotency_key, "
                    "request_hash, receipt_ref, receipt_hash, accepted_at"
                    ") VALUES ("
                    ":rref, :run_ref, 1, :req_ref, :attempt_ref, :fence_ref, :plan_ref, "
                    ":plan_hash, :fp_rec, :zh, NULL, NULL, NULL, NULL, NULL, :gref, 1, "
                    ":zh, :zh, 'rec_tg', :zh, '[]', :zh, '[]', :zh, '[]', :zh, '[]', :zh, "
                    ":rjson, :rhash, 'closed', 'idem-br-1', :zh, :rec, :rech, 200.0)"
                ),
                {
                    "rref": report_ref,
                    "run_ref": srun["run_ref"],
                    "req_ref": graph.request_ref,
                    "attempt_ref": satt["attempt_ref"],
                    "fence_ref": sfence["fence_ref"],
                    "plan_ref": graph.formal_plan_ref,
                    "plan_hash": graph.plan_document_hash,
                    "fp_rec": fp_rec,
                    "zh": zero_h,
                    "gref": graph.graph_ref,
                    "rjson": canonical_json(report_doc),
                    "rhash": canonical_hash(report_doc),
                    "rec": new_ref("receipt"),
                    "rech": canonical_hash({"rec": report_ref}),
                },
            )

        nodes2 = reader.read(quest_ref)
        tech_node = next(n for n in nodes2 if n["kind"] == "target" and n["target_ref"] == tech_ref)
        cancel_node = next(n for n in nodes2 if n["kind"] == "target" and n["target_ref"] == cancel_ref)
        assert any(s["ref"] == hm_tech for s in tech_node["sources"]), "technical_blocker handoff must not be dropped!"
        assert any(s["ref"] == hm_cancel for s in cancel_node["sources"]), "cancelled handoff must not be dropped!"

        # read_source on technical_blocker MUST NOT mislabel it as semantic_barrier and MUST NOT leak handle_history!
        tech_doc = reader.read_source(quest_ref, tech_node, hm_tech)
        assert "semantic_barrier" not in tech_doc
        assert "handle_history" not in json.dumps(tech_doc)
        assert tech_doc["status"] == "technical_blocker"
        assert tech_doc["barrier"]["kind"] == "technical_blocker"
        assert tech_doc["barrier"]["origin"] == "system"

        cancel_doc = reader.read_source(quest_ref, cancel_node, hm_cancel)
        assert cancel_doc["status"] == "cancelled"
        assert cancel_doc["barrier"]["kind"] == "authorization_declined"

        facts2 = reader.inline_research_facts(quest_ref, nodes2)
        assert facts2[tech_node["node_key"]]["status"] == "technical_blocker"
        assert facts2[tech_node["node_key"]]["barrier"]["origin"] == "system"
        assert facts2[cancel_node["node_key"]]["status"] == "cancelled"
        assert facts2[cancel_node["node_key"]]["barrier"]["kind"] == "authorization_declined"

        bundle_stage_node = next(n for n in nodes2 if n["kind"] == "stage" and n["stage"] == "bundle" and n["cycle_ref"] == cycle_ref)
        bfacts = facts2[bundle_stage_node["node_key"]]
        assert bfacts["bundle"]["brief_reports"] == report_doc["brief_reports"]
        assert bfacts["bundle"]["notes"] == report_doc["notes"]
        assert bfacts["bundle"]["escalation"] == report_doc["escalation"]
        # escalation != null MUST NOT mark bundle as failed!
        assert bfacts["bundle"].get("failed") is not True
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3. recorder_sources 16/64 KiB + no source_hash/offset_unit, behind-the-door
#    source_hash, is_latest_epoch default False, gap consistency, empty-stage skip
# ---------------------------------------------------------------------------


def test_recorder_sources_drops_source_hash_and_offset_unit_and_supports_16k_64k():
    channels = RecorderChannels()
    op = channels.operation
    assert op.input_schema["properties"]["limit"]["maximum"] == 65536
    assert "source_hash" not in op.output_schema["properties"]
    assert "offset_unit" not in op.output_schema["properties"]

    big_text = "x" * 25000
    channels.reader = SimpleNamespace(read_source=lambda q, n, r: {"payload": big_text})
    channels.gateway = SemanticMcpGateway((op,))
    channels.url = "http://127.0.0.1:0/mcp"
    basis = {
        "quest_ref": "quest_1",
        "nodes": [
            {
                "node_key": "stage:c1:idea",
                "source_hash": "a" * 64,
                "sources": [{"ref": "idea_1", "label": "Idea", "binding": {"kind": "artifact"}}],
            }
        ],
    }
    with channels.grant("job_1", basis, None) as conn:
        # Default limit = 16 KiB (16384 bytes)
        _, r1 = channels.gateway.dispatch(
            conn.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": READ_SOURCE, "arguments": {"node_key": "stage:c1:idea", "source_ref": "idea_1"}},
            },
        )
        page1 = r1["result"]["structuredContent"]
        assert "source_hash" not in page1
        assert "offset_unit" not in page1
        assert len(page1["text"].encode("utf-8")) == 16384
        assert page1["next_offset"] == 16384

        # Explicit 64 KiB (65536 bytes) limit reads entire 25 KB doc in one page!
        _, r2 = channels.gateway.dispatch(
            conn.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": READ_SOURCE,
                    "arguments": {"node_key": "stage:c1:idea", "source_ref": "idea_1", "limit": 65536},
                },
            },
        )
        page2 = r2["result"]["structuredContent"]
        assert "source_hash" not in page2
        assert "offset_unit" not in page2
        assert page2["next_offset"] is None
        assert len(page2["text"].encode("utf-8")) > 25000


def test_recorder_provider_drops_source_hash_gap_ok_is_latest_epoch_false_skips_empty_and_no_dup_prefix(tmp_path):
    # 1. gap-only node MUST NOT trigger empty_source_refs when model returns insufficient_evidence + []
    gap_node = {
        "node_key": "stage:c1:plan",
        "kind": "stage",
        "quest_ref": "quest_1",
        "question_ref": "q_1",
        "cycle_ref": "c1",
        "stage": "plan",
        "source_hash": "b" * 64,
        "sources": [
            {"ref": "gap:1", "label": "Missing", "binding": {"kind": "gap", "reason": "unavailable"}},
        ],
    }
    row_gap = {
        "node_key": "stage:c1:plan",
        "summary": "当前缺少可用的计划来源。",
        "summary_kind": "insufficient_evidence",
        "milestone": False,
        "source_refs": [],
    }
    validated = _validate_node(row_gap, gap_node, "zh")
    assert validated["summary_kind"] == "insufficient_evidence"
    assert validated["source_refs"] == []

    # 2. Missing is_latest_epoch MUST default to False -> accepted_conclusion rejected!
    reasoning_node_missing_flag = {
        "node_key": "cycle:c1",
        "kind": "cycle",
        "quest_ref": "quest_1",
        "question_ref": "q_1",
        "cycle_ref": "c1",
        "source_hash": "c" * 64,
        "sources": [
            {
                "ref": "outcome_1",
                "label": "Reasoning",
                "binding": {
                    "kind": "artifact",
                    "stage": "reasoning",
                    "cycle_ref": "c1",
                    "disposition": "completed",
                    "commit_ref": "stage_commit_1",
                    "outcome_ref": "outcome_1",
                    # is_latest_epoch intentionally OMITTED!
                },
            }
        ],
    }
    concl_row = {
        "node_key": "cycle:c1",
        "summary": "已完成本轮推理并形成正式结论。",
        "summary_kind": "accepted_conclusion",
        "milestone": True,
        "source_refs": ["outcome_1"],
    }
    with pytest.raises(Exception) as exc:
        _validate_node(concl_row, reasoning_node_missing_flag, "zh")
    assert exc.value.feedback["code"] == "unsupported_conclusion"

    # Setting is_latest_epoch=True allows accepted_conclusion!
    reasoning_node_latest = json.loads(json.dumps(reasoning_node_missing_flag))
    reasoning_node_latest["sources"][0]["binding"]["is_latest_epoch"] = True
    ok = _validate_node(concl_row, reasoning_node_latest, "zh")
    assert ok["summary_kind"] == "accepted_conclusion"

    # 3. Empty stage skipped BEFORE calling model + 5-field output + no source_hash in prompt + no dup continuation prefix!
    empty_stage_node = {
        "node_key": "stage:c1:bundle",
        "kind": "stage",
        "quest_ref": "quest_1",
        "question_ref": "q_1",
        "cycle_ref": "c1",
        "stage": "bundle",
        "source_hash": "d" * 64,
        "sources": [
            {"ref": "c1", "label": "Cycle", "binding": {"kind": "cycle", "cycle_ref": "c1", "question_ref": "q_1"}},
            {
                "ref": "stage:c1:bundle",
                "label": "Stage",
                "binding": {
                    "kind": "stage",
                    "stage": "bundle",
                    "cycle_ref": "c1",
                    "question_ref": "q_1",
                    "artifacts": [],
                    "target_count": 0,
                    "current": None,
                },
            },
        ],
    }

    channels = RecorderChannels()
    channels.gateway = SemanticMcpGateway((channels.operation,))
    channels.reader = SimpleNamespace(read_source=lambda *a: {}, inline_research_facts=lambda *a: {})
    channels.url = "http://127.0.0.1:0/mcp"

    invocations: list[tuple[str, dict, str | None]] = []

    class _StubAdapter(CodexTimelineSummaryAdapter):
        def _invoke(self, prompt, schema, *, native_session_ref, ephemeral, job_ref, request_hash, environment):
            invocations.append((prompt, schema, native_session_ref))
            return (
                {
                    "summaries": [
                        {
                            "node_key": "cycle:c1",
                            "summary": "本轮已完成推理判断并得出正式结论。",
                            "summary_kind": "accepted_conclusion",
                            "milestone": True,
                            "source_refs": ["outcome_1"],
                        }
                    ]
                },
                native_session_ref or "rec-session-1",
            )

    adapter = _StubAdapter(tmp_path / "rec-adapter", channels=channels)
    # All-empty batch: MUST NOT invoke model at all!
    empty_rows, _ = adapter.summarize(
        quest_ref="quest_1",
        nodes=[empty_stage_node],
        native_session_ref="rec-session-0",
        job_ref="job-empty-only",
        observed_at=100.0,
        output_language="zh",
    )
    assert len(invocations) == 0
    assert empty_rows[0]["summary_kind"] == "insufficient_evidence"

    # Mixed batch (empty + non-empty) on first turn vs continuation turn:
    rows1, nat1 = adapter.summarize(
        quest_ref="quest_1",
        nodes=[empty_stage_node, reasoning_node_latest],
        native_session_ref=None,
        job_ref="job-turn-1",
        observed_at=101.0,
        output_language="zh",
    )
    assert len(invocations) == 1
    prompt1, schema1, _ = invocations[0]
    assert "source_hash" not in schema1["properties"]["summaries"]["items"]["properties"]
    assert "c" * 64 not in prompt1
    # Unified sentence guidance: no self-contradictory "不固定句数" paired with "1–2 句"
    assert not ("1–2 句" in prompt1 and "不固定句数" in prompt1)
    assert [r["node_key"] for r in rows1] == ["stage:c1:bundle", "cycle:c1"]

    # Continuation turn must NOT repeat the full first-turn instruction block!
    rows2, _ = adapter.summarize(
        quest_ref="quest_1",
        nodes=[reasoning_node_latest],
        native_session_ref=nat1,
        job_ref="job-turn-2",
        observed_at=102.0,
        output_language="zh",
    )
    prompt2 = invocations[1][0]
    assert len(prompt2.split("{", 1)[0]) < len(prompt1.split("{", 1)[0]) // 2

    # 4. TimelineSummaryStore.publish binds node['source_hash'] behind the door from 5-field summaries!
    store = TimelineSummaryStore(tmp_path / "timeline.sqlite3")
    store.sync("quest_1", [reasoning_node_latest], now=100.0)
    job = store.claim(now=100.0, language="zh")
    assert job is not None
    # Summary row has ONLY 5 fields (no source_hash!)
    assert "source_hash" not in rows2[0]
    store.publish(job, rows2, nat1, now=103.0)
    queried = store.query("quest_1")
    assert queried["nodes"][0]["status"] == "ready"
    assert queried["nodes"][0]["summarized_source_hash"] == "c" * 64


# ---------------------------------------------------------------------------
# 4. Razor #9, #10, #11: Frozen-cut alignment, Recorder-only ReaderRefs, and
#    target:<ref> goal_work_intent matching (do_not_start vs pending stop)
# ---------------------------------------------------------------------------


def test_recorder_frozen_cut_no_post_scan_leak_authorized_readers_and_prefixed_goal_intents(tmp_path):
    from test_formal_run_snapshots import _scenario
    from test_stage_resource_handoff import _accept

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path / "rec-razor-9-10-11")
    try:
        bundle_req = runtime.bundle_stage.query_current()["stage_run_request"]
        graph = runtime.owners.research_graph.query_target_graph(bundle_req["request_ref"])
        quest_ref = graph.quest_ref

        reader = TimelineSummarySourceReader(runtime)
        # Scan BEFORE target commits: frozen node has ONLY "target" source (no "result" yet).
        pre_commit_nodes = reader.read(quest_ref)
        pre_target_node = next(
            n for n in pre_commit_nodes if n["kind"] == "target" and n["target_ref"] == handle.target_ref
        )
        assert not any(s["binding"]["kind"] == "result" for s in pre_target_node["sources"])

        # Now commit the target in live DB BEFORE calling inline_research_facts on the frozen pre-commit batch!
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)

        # #9: Frozen pre-commit target node MUST NOT pull newer post-scan commit metrics!
        pre_facts = reader.inline_research_facts(quest_ref, [pre_target_node])
        pre_tf = pre_facts[pre_target_node["node_key"]]
        assert pre_tf["status"] != "committed"
        assert pre_tf.get("runs") == []
        # #10: ReaderRef on pre-commit card MUST use recorder_sources.read (never research_graph.*)!
        if "detail_reader" in pre_tf:
            assert pre_tf["detail_reader"]["operation_id"] == "recorder_sources.read"
            assert pre_tf["detail_reader"]["arguments"]["node_key"] == pre_target_node["node_key"]

        # #11: Seed a do_not_start intent (work_ref="target:<ref>") AND a pending stop intent (no handoff yet)!
        t_dns = new_ref("target")
        t_stop = new_ref("target")
        rev_ref = new_ref("goal_rev")
        intent_dns = new_ref("goal_intent")
        intent_stop = new_ref("goal_intent")
        zero_h = canonical_hash({})
        with runtime._database.fenced_write() as conn:
            for idx, (tref, tkey) in enumerate([(t_dns, "dns-target"), (t_stop, "stop-pending-target")], start=2):
                conn.execute(
                    text(
                        "INSERT INTO rg_targets (target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
                        "dependency_refs_json, dependency_refs_hash, receipt_ref, receipt_hash, accepted_at, append_ref) "
                        "SELECT :tref, graph_ref, :tkey, :ord, spec_json, spec_hash, "
                        "'[]', :dh, :rec, :zh, accepted_at + :ord, append_ref "
                        "FROM rg_targets WHERE target_ref = :orig"
                    ),
                    {
                        "tref": tref,
                        "tkey": tkey,
                        "ord": idx,
                        "dh": canonical_hash([]),
                        "rec": new_ref("receipt"),
                        "zh": zero_h,
                        "orig": handle.target_ref,
                    },
                )
            existing_rev = conn.execute(
                text("SELECT revision_ref FROM rg_quest_goal_revisions WHERE quest_ref = :q LIMIT 1"),
                {"q": quest_ref},
            ).scalar_one_or_none()
            if existing_rev is None:
                conn.execute(
                    text(
                        "INSERT INTO rg_quest_goal_revisions "
                        "(revision_ref, quest_ref, parent_ref, sequence, decision_json, decision_hash, "
                        " author_json, author_hash, cause_json, cause_hash, "
                        " receipt_ref, receipt_json, receipt_hash, accepted_at) "
                        "VALUES (:rev, :q, 'goal_rev_initial', 1, '{}', :zh, '{}', :zh, '{}', :zh, :rec, '{}', :zh, 50.0)"
                    ),
                    {"rev": rev_ref, "q": quest_ref, "zh": zero_h, "rec": new_ref("receipt")},
                )
            else:
                rev_ref = str(existing_rev)
            for iref, tref, dkind in (
                (intent_dns, t_dns, "do_not_start"),
                (intent_stop, t_stop, "stop"),
            ):
                work_doc = {"work_ref": f"target:{tref}", "target_ref": tref}
                dec = {"decision_kind": dkind, "target_ref": tref}
                conn.execute(
                    text(
                        "INSERT INTO rg_goal_work_intents "
                        "(intent_ref, revision_ref, work_ref, decision_kind, work_json, work_hash, "
                        " decision_json, decision_hash, created_at) "
                        "VALUES (:iref, :rev, :wref, :dk, :wj, :wh, :dj, :dh, 60.0)"
                    ),
                    {
                        "iref": iref,
                        "rev": rev_ref,
                        "wref": f"target:{tref}",
                        "dk": dkind,
                        "wj": canonical_json(work_doc),
                        "wh": canonical_hash(work_doc),
                        "dj": canonical_json(dec),
                        "dh": canonical_hash(dec),
                    },
                )

        post_nodes = reader.read(quest_ref)
        post_target_node = next(
            n for n in post_nodes if n["kind"] == "target" and n["target_ref"] == handle.target_ref
        )
        dns_node = next(n for n in post_nodes if n["kind"] == "target" and n["target_ref"] == t_dns)
        stop_node = next(n for n in post_nodes if n["kind"] == "target" and n["target_ref"] == t_stop)

        # #11: do_not_start matches target:<ref> and reads cleanly; pending stop without handoff is NOT mislabeled!
        assert any(s["ref"] == intent_dns and s["binding"]["kind"] == "goal_disposition" for s in dns_node["sources"])
        assert not any(s["ref"] == intent_stop for s in stop_node["sources"])
        dns_doc = reader.read_source(quest_ref, dns_node, intent_dns)
        assert dns_doc["status"] == "cancelled"
        assert dns_doc["decision_kind"] == "do_not_start"

        # #10: All ReaderRefs across post-commit facts & read_source strictly stay within recorder_sources.read!
        post_facts = reader.inline_research_facts(quest_ref, post_nodes)
        serialized_facts = json.dumps(post_facts, ensure_ascii=False)
        assert "research_graph.target_formal_results.read" not in serialized_facts
        assert "research_memory.content.read" not in serialized_facts
        assert post_facts[post_target_node["node_key"]]["detail_reader"]["operation_id"] == "recorder_sources.read"
        assert post_facts[dns_node["node_key"]]["status"] == "cancelled"
        assert post_facts[stop_node["node_key"]]["status"] != "cancelled"

        commit_ref = next(s["ref"] for s in post_target_node["sources"] if s["binding"]["kind"] == "result")
        commit_doc = reader.read_source(quest_ref, post_target_node, commit_ref)
        assert "research_graph.target_formal_results.read" not in json.dumps(commit_doc, ensure_ascii=False)
    finally:
        runtime.close()
