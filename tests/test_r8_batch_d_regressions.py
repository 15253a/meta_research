"""Batch D regression fixtures (F7: persistent multi-cycle overview, exact string metrics,
plain-Chinese rejection & hard-block alerts, Recorder medium effort & fed first packet).
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from meta_research.research_overview import ResearchOverviewReader
from meta_research.root_session_observations import RootSessionObservations
from meta_research.runtime_status import RuntimeStatusReader, project_worker_health
from meta_research.target_result_summary import (
    _extract_exact_metric_pairs,
    _extract_raw_result_metric_tokens,
    project_target_display_summary,
)
from meta_research.timeline_summaries import MAX_BATCH_BYTES
from meta_research.timeline_summary_provider import (
    CodexTimelineSummaryAdapter,
    _RECORDER_REASONING_EFFORT,
)
from meta_research.timeline_summary_sources import TimelineSummarySourceReader
from meta_research.web import create_app
from test_formal_run_snapshots import _scenario
from test_r8_batch_c_regressions import _R8_RESEARCH_NOTE_MD, _r8_five_run_scenario
from test_target_root_finalizer import _root_finalizer_fixture
from test_timeline_summary_provider import RecorderRunner


def _r8_exact_raw_bytes_normal_finalization(tmp_path: Path):
    """Run 100% NORMAL finalization over raw result.json bytes with trailing zeros, long decimals,
    64-bit ints, and structured numeric arrays — ZERO post-acceptance DB mutation.
    """
    def mutate(doc: dict[str, object]) -> None:
        doc["notes"] = "Normal finalization raw-precision fixture (5 evaluations)."
        doc["runs"] = [
            {
                "run_key": "fold0-official-baselines",
                "status": "executed",
                "summary": "Official baseline runs reproduced.",
                "implementation_paths": ["implementation/v1"],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run1.txt", "outputs/data/run2.txt"],
                "evaluations": [
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.334},
                        "summary": "Official DeepLIFT baseline (AUR=0.3340).",
                        "verdict": "baseline_verified",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.3294},
                        "summary": "Official IG baseline (AUR=0.3294).",
                        "verdict": "baseline_verified",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.2902},
                        "summary": "Official GradSHAP baseline (AUR=0.2902).",
                        "verdict": "baseline_verified",
                    },
                ],
            },
            {
                "run_key": "fold0-local-temporal-ablation",
                "status": "executed",
                "summary": "Reproduced baselines and window-5 ablation.",
                "implementation_paths": ["implementation/v2"],
                "local_inputs": [
                    {"producer_run_key": "fold0-official-baselines", "artifact_path": "outputs/data/run1.txt"}
                ],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run2.txt", "outputs/analysis/research-note.md"],
                "evaluations": [
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.4998},
                        "summary": "Window-5 DeepLIFT ablation (AUR=0.4998).",
                        "verdict": "improved",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.4819},
                        "summary": "Window-5 GradSHAP ablation (AUR=0.4819).",
                        "verdict": "improved",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.12345678901234568},
                        "summary": "High-precision decimal preservation check.",
                        "verdict": "verified",
                    },
                ],
            },
        ]

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, mutate)
    _, ws_dir = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
        target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref,
        root_session_ref=handle.root_session_ref,
        attempt_ref=handle.execution_attempt_ref,
        fence_ref=handle.execution_fence_ref,
    )
    workspace_path = Path(ws_dir)
    note_file = workspace_path / "outputs" / "analysis" / "research-note.md"
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text(_R8_RESEARCH_NOTE_MD, encoding="utf-8")

    # Patch raw result.json text BEFORE normal finalization so trailing zero `0.3340` and
    # 20-digit `0.12345678901234567890` exist in the real Target output file bytes.
    result_path = workspace_path / "outputs" / "result.json"
    raw_text = result_path.read_text(encoding="utf-8")
    raw_text = raw_text.replace('"metric:effect":0.334', '"metric:effect":0.3340', 1)
    raw_text = raw_text.replace('"metric:effect":0.12345678901234568', '"metric:effect":0.12345678901234567890', 1)
    assert '"metric:effect":0.3340' in raw_text
    assert '"metric:effect":0.12345678901234567890' in raw_text
    result_path.write_text(raw_text, encoding="utf-8")

    frozen = finalizer.finalize(handle=handle, evidence=evidence)
    manifest = memory.query(frozen.manifest_ref)
    graph = runtime.owners.research_graph
    accepted = graph.accept_target_commit_from_root_completion(
        completion=lifecycle.query_completion(handle.target_ref),
        manifest=manifest,
        result_document=manifest.result_document,
        idempotency_key="r8-f7-normal-finalization",
    )
    assert getattr(accepted, "issuer", None) != "research_graph", getattr(accepted, "feedback", "")
    commit_ref = str(accepted.target_commit_ref)
    from types import SimpleNamespace
    commit = SimpleNamespace(commit_ref=commit_ref)
    return runtime, handle, manifest, commit


def test_f7_target_display_summary_preserves_exact_four_decimal_and_int64_strings(tmp_path: Path):
    """Normal finalization preserves trailing zeros (`0.3340`), long decimals, int64, and native JSON arrays."""
    # Direct raw-JSON token fidelity check for int64 & structured numeric arrays/objects
    raw_doc = (
        '{"runs":[{"run_key":"r1","status":"executed","summary":"ok","evaluations":[{"status":"executed",'
        '"metrics":{"AUR":0.3340,"long_dec":0.12345678901234567890,'
        '"exact_seed":14748774831839608929,"interval":[1, 2.5],"nested":{"lo":0.1000,"hi":0.2500}}}]}]}'
    )
    raw_tokens = _extract_raw_result_metric_tokens(raw_doc)[("r1", "eval_0")]
    canonical_metrics = '{"AUR":0.334,"long_dec":0.12345678901234568,"exact_seed":14748774831839608929,"interval":[1,2.5],"nested":{"hi":0.25,"lo":0.1}}'
    pairs = {
        p["key"]: p["value_text"]
        for p in _extract_exact_metric_pairs(canonical_metrics, raw_result_tokens=raw_tokens)
    }
    assert pairs["AUR"] == "0.3340"
    assert pairs["long_dec"] == "0.12345678901234567890"
    assert pairs["exact_seed"] == "14748774831839608929"
    assert pairs["interval"] == "[1,2.5]"
    assert pairs["nested"] == '{"lo":0.1000,"hi":0.2500}'

    # End-to-end NORMAL finalization check (zero post-acceptance DB mutation)
    runtime, handle, _manifest, commit = _r8_exact_raw_bytes_normal_finalization(tmp_path)
    try:
        # Confirm normal finalization canonicalized metrics_json (turning 0.3340 -> 0.334),
        # proving display precision comes authentically from immutable raw result asset bytes.
        with runtime._database.read() as conn:
            stored_json = conn.execute(
                text(
                    "SELECT mr.metrics_json FROM rg_metric_results mr "
                    "JOIN rg_target_root_formal_entities e ON e.metric_result_ref = mr.metric_result_ref "
                    "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
                    "WHERE m.target_ref = :t ORDER BY e.ordinal ASC LIMIT 1"
                ),
                {"t": handle.target_ref},
            ).scalar_one()
        assert '"metric:effect":0.334}' in stored_json

        display = project_target_display_summary(
            runtime.owners.research_graph,
            target_ref=handle.target_ref,
            commit_ref=commit.commit_ref,
        )
        rows = display["metrics_rows"]
        assert len(rows) == 6
        all_effects = [
            next(m["value_text"] for m in row["metrics"] if m["key"] == "metric:effect")
            for row in rows
        ]
        assert all_effects == [
            "0.3340",
            "0.3294",
            "0.2902",
            "0.4998",
            "0.4819",
            "0.12345678901234567890",
        ]
        assert all(isinstance(row.get("method_label"), str) and row["method_label"] for row in rows)
        assert isinstance(display.get("research_note_excerpt"), str)
        assert "0.4998" in display["research_note_excerpt"]
    finally:
        runtime.close()


def test_f7_overview_persists_multi_cycle_skeleton_and_exact_metrics_across_cycles_and_quests(
    tmp_path: Path, monkeypatch
):
    """Overview persists Cycle 1 Idea/Plan/Targets/Metrics/Notes/Reasoning even after moving to Cycle 2,
    serves both /api/v1/quests/{quest_ref}/overview and /api/v1/research-overview, and isolates Quests.
    """
    monkeypatch.delenv("META_RESEARCH_TRUST_SSH_LOOPBACK", raising=False)
    runtime, handle, _manifest, commit = _r8_exact_raw_bytes_normal_finalization(tmp_path)
    client = None
    try:
        with runtime._database.read() as conn:
            fg = conn.execute(
                text("SELECT quest_ref, cycle_ref, question_ref FROM ae_foreground_heads LIMIT 1")
            ).mappings().first()
            assert fg is not None
            quest_ref = fg["quest_ref"]
            cycle1_ref = fg["cycle_ref"]
            question_ref = fg["question_ref"]
            cycle1_row = conn.execute(
                text("SELECT created_at FROM ae_cycles WHERE cycle_ref = :c"),
                {"c": cycle1_ref},
            ).first()
            assert cycle1_row is not None
            cycle1_created = float(cycle1_row.created_at)

        # Simulate Cycle 2 becoming foreground (so snapshot.bundle_stage no longer represents Cycle 1)
        # AND insert an unrelated second Quest with its own Target to assert strict Quest isolation.
        cycle2_ref = "cycle_f7_second_round"
        other_quest = "quest:f7_foreign_isolation"
        with runtime._database.write() as conn:
            c1_full = dict(
                conn.execute(
                    text("SELECT * FROM ae_cycles WHERE cycle_ref = :c"),
                    {"c": cycle1_ref},
                ).mappings().one()
            )
            c2_row = dict(c1_full)
            c2_row["cycle_ref"] = cycle2_ref
            c2_row["created_at"] = cycle1_created + 100.0
            if "updated_at" in c2_row and c2_row["updated_at"] is not None:
                c2_row["updated_at"] = cycle1_created + 100.0
            cols = ", ".join(c2_row.keys())
            placeholders = ", ".join(f":{k}" for k in c2_row.keys())
            conn.execute(text(f"INSERT INTO ae_cycles({cols}) VALUES ({placeholders})"), c2_row)
            conn.execute(
                text(
                    "UPDATE ae_foreground_heads "
                    "SET cycle_ref = :c2, stage = 'idea', epoch = 1, updated_at = :ts "
                    "WHERE quest_ref = :q"
                ),
                {"c2": cycle2_ref, "q": quest_ref, "ts": cycle1_created + 101.0},
            )
            # Also clone quest/cycle/graph/target for an isolated foreign quest (disabling FK
            # only for this synthetic foreign-row seed) to verify strict cross-quest isolation.
            q1_full = dict(
                conn.execute(
                    text("SELECT * FROM rg_quests WHERE quest_ref = :q"),
                    {"q": quest_ref},
                ).mappings().one()
            )
            g1_full = dict(
                conn.execute(
                    text("SELECT * FROM rg_target_graphs WHERE quest_ref = :q LIMIT 1"),
                    {"q": quest_ref},
                ).mappings().one()
            )
            t1_full = dict(
                conn.execute(
                    text("SELECT * FROM rg_targets WHERE target_ref = :t"),
                    {"t": handle.target_ref},
                ).mappings().one()
            )

        with runtime._database._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as raw_conn:
            raw_conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            try:
                q_foreign = dict(q1_full)
                q_foreign["quest_ref"] = other_quest
                for hcol in ("draft_hash", "receipt_hash", "payload_hash", "request_hash"):
                    if hcol in q_foreign and isinstance(q_foreign[hcol], str):
                        q_foreign[hcol] = "f" * 64
                for rcol in (
                    "receipt_ref", "idempotency_key", "initialization_id",
                    "proposal_ref", "preview_ref", "confirmation_ref", "initial_goal_revision_ref",
                ):
                    if rcol in q_foreign and isinstance(q_foreign[rcol], str):
                        q_foreign[rcol] = f"foreign_{rcol}"
                qcols = ", ".join(q_foreign.keys())
                qph = ", ".join(f":{k}" for k in q_foreign.keys())
                raw_conn.execute(text(f"INSERT INTO rg_quests({qcols}) VALUES ({qph})"), q_foreign)

                cf_row = dict(c1_full)
                cf_row["cycle_ref"] = "cycle_foreign"
                cf_row["quest_ref"] = other_quest
                cf_row["question_ref"] = "question_foreign"
                cf_row["created_at"] = cycle1_created + 10.0
                raw_conn.execute(text(f"INSERT INTO ae_cycles({cols}) VALUES ({placeholders})"), cf_row)

                g_foreign = dict(g1_full)
                g_foreign["graph_ref"] = "graph_foreign"
                g_foreign["quest_ref"] = other_quest
                g_foreign["cycle_ref"] = "cycle_foreign"
                g_foreign["request_ref"] = "req_foreign"
                g_foreign["submission_ref"] = "sub_foreign"
                for rcol in (
                    "receipt_ref", "idempotency_key", "run_ref", "attempt_ref", "fence_ref",
                    "execution_receipt_ref",
                ):
                    if rcol in g_foreign and isinstance(g_foreign[rcol], str):
                        g_foreign[rcol] = f"foreign_graph_{rcol}"
                for hcol in ("receipt_hash", "payload_hash", "request_hash", "target_plan_hash"):
                    if hcol in g_foreign and isinstance(g_foreign[hcol], str):
                        g_foreign[hcol] = "e" * 64
                gcols = ", ".join(g_foreign.keys())
                gph = ", ".join(f":{k}" for k in g_foreign.keys())
                raw_conn.execute(text(f"INSERT INTO rg_target_graphs({gcols}) VALUES ({gph})"), g_foreign)

                t_foreign = dict(t1_full)
                t_foreign["target_ref"] = "target_foreign_secret"
                t_foreign["graph_ref"] = "graph_foreign"
                t_foreign["target_key"] = "foreign_secret_target"
                t_foreign["receipt_ref"] = "foreign_target_receipt"
                t_foreign["receipt_hash"] = "d" * 64
                tcols = ", ".join(t_foreign.keys())
                tph = ", ".join(f":{k}" for k in t_foreign.keys())
                raw_conn.execute(text(f"INSERT INTO rg_targets({tcols}) VALUES ({tph})"), t_foreign)
            finally:
                raw_conn.exec_driver_sql("PRAGMA foreign_keys=ON")

        owners = runtime.owners
        overview = ResearchOverviewReader(
            owners.research_graph,
            owners.advancement_engine,
            owners.research_memory,
            owners.agent_runtime,
        ).query(quest_ref)

        assert len(overview["cycles"]) == 2
        c1, c2 = overview["cycles"][0], overview["cycles"][1]
        assert c1["cycle_ref"] == cycle1_ref
        assert c2["cycle_ref"] == cycle2_ref
        # Cycle 1 deterministic skeleton must persist even though foreground is Cycle 2
        assert "targets" in c1 and len(c1["targets"]) >= 1
        t1 = next(item for item in c1["targets"] if item["target_ref"] == handle.target_ref)
        assert t1["commit_ref"] == commit.commit_ref
        assert len(t1["metrics_rows"]) == 6
        effect_values = [
            next(m["value_text"] for m in row["metrics"] if m["key"] == "metric:effect")
            for row in t1["metrics_rows"]
        ]
        assert effect_values == [
            "0.3340",
            "0.3294",
            "0.2902",
            "0.4998",
            "0.4819",
            "0.12345678901234567890",
        ]
        assert "0.4998" in (t1.get("research_note_excerpt") or "")
        assert t1["drilldown"]["target_ref"] == handle.target_ref
        assert t1["drilldown"]["cycle_ref"] == cycle1_ref
        # Structured idea / plan / reasoning fields exist on every cycle
        assert "idea" in c1 and "plan" in c1 and "reasoning" in c1
        assert "idea" in c2 and "plan" in c2 and "reasoning" in c2
        # Cross-quest isolation
        assert "target_foreign_secret" not in json.dumps(overview, ensure_ascii=False)

        # HTTP endpoint /api/v1/quests/{quest_ref}/overview works with auth and matches /api/v1/research-overview
        client = TestClient(create_app(runtime, base_url="http://testserver", control_key="test-key"))
        assert client.get(f"/api/v1/quests/{quest_ref}/overview").status_code == 401
        token = runtime.authentication.issue_bootstrap_token()
        assert client.post("/auth/bootstrap", headers={"Origin": "http://testserver"}, json={"token": token}).status_code == 200
        resp_new = client.get(f"/api/v1/quests/{quest_ref}/overview")
        resp_legacy = client.get("/api/v1/research-overview", params={"quest_ref": quest_ref})
        assert resp_new.status_code == 200
        assert resp_legacy.status_code == 200
        assert resp_new.json()["projection_hash"] == resp_legacy.json()["projection_hash"]

        # Direct session lookup endpoint resolves exact Target session even outside bounded index
        session_ref = t1["drilldown"]["session_ref"]
        assert session_ref
        direct = RootSessionObservations(runtime).query_session(quest_ref, session_ref)
        assert direct["session"]["session_ref"] == session_ref
        resp_session = client.get(f"/api/v1/quests/{quest_ref}/root-sessions/{session_ref}")
        assert resp_session.status_code == 200
        assert resp_session.json()["session"]["session_ref"] == session_ref
    finally:
        if client is not None:
            client.close()
        runtime.close()


def test_f7_six_consecutive_rejections_and_bundle_stage_hard_block_chinese_alerts(tmp_path: Path):
    """RuntimeStatus exposes plain-Chinese 6-rejection counter and catches both bundle_stage & bundle_stage_worker."""
    runtime, _lifecycle, _memory, _authority, handle, _workspace, _evidence = _root_finalizer_fixture(tmp_path)
    try:
        # Insert 6 consecutive Target completion rejections simulating r8 Gen 1..6
        rejection_codes = [
            ("target_root_artifact_symlink_forbidden", "symlink in implementation/data/hmm"),
            ("target_root_commit_domain_invalid", "checkpoint overlaps artifact"),
            (
                "baseline_method_version_content_conflict",
                "Registered: 967129e8a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef012345678; "
                "submitted: b572b78b11223344556677889900aabbccddeeff0011223344556677889900aabb",
            ),
            (
                "baseline_method_version_content_conflict",
                "Registered: 967129e8a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef012345678; "
                "submitted: c673c89c11223344556677889900aabbccddeeff0011223344556677889900aabb",
            ),
            (
                "baseline_method_version_content_conflict",
                "method_contract differs on keys dataset, seed",
            ),
            (
                "target_formal_implementation_selection_required",
                "run fold0-local-temporal-ablation missing implementation_paths",
            ),
        ]
        with runtime._database.write() as conn:
            prev_comp = None
            prev_rej = None
            for gen, (code, feedback) in enumerate(rejection_codes, start=1):
                comp_ref = f"comp_f7_{gen}"
                rej_ref = f"rej_f7_{gen}"
                h = lambda tag: f"{gen:02x}" + (tag.encode().hex() * 16)[:62]
                conn.execute(
                    text(
                        "INSERT INTO ar_target_root_completions("
                        "completion_ref, target_ref, target_run_ref, target_attempt_ref, target_fence_ref, "
                        "generation, predecessor_completion_ref, predecessor_rejection_ref, "
                        "handle_json, handle_hash, handoff_json, handoff_hash, "
                        "harness_operation_ref, evidence_ref, evidence_content_hash, workspace_ref, "
                        "candidate_rejection_code, candidate_rejection_feedback, "
                        "payload_json, payload_hash, idempotency_key, request_hash, "
                        "receipt_ref, receipt_hash, accepted_at) "
                        "VALUES (:cref, :tref, :rref, :aref, :fref, :gen, :pcomp, :prej, "
                        "'{}', :hh, '{}', :hoh, :hop, :eref, :eh, 'ws_f7', :code, :fb, "
                        "'{}', :ph, :ik, :rqh, :rcr, :rch, :ts)"
                    ),
                    {
                        "cref": comp_ref,
                        "tref": handle.target_ref,
                        "rref": handle.target_run_ref,
                        "aref": handle.execution_attempt_ref,
                        "fref": handle.execution_fence_ref,
                        "gen": gen,
                        "pcomp": prev_comp,
                        "prej": prev_rej,
                        "hh": h(f"hh{gen}"),
                        "hoh": h(f"ho{gen}"),
                        "hop": f"op_f7_{gen}",
                        "eref": f"ev_f7_{gen}",
                        "eh": h(f"eh{gen}"),
                        "code": code,
                        "fb": feedback,
                        "ph": h(f"ph{gen}"),
                        "ik": f"ik_comp_f7_{gen}",
                        "rqh": h(f"rq{gen}"),
                        "rcr": f"rc_comp_f7_{gen}",
                        "rch": h(f"rc{gen}"),
                        "ts": 1796700000.0 + gen * 60.0,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_target_root_completion_rejections("
                        "rejection_ref, completion_ref, target_ref, target_run_ref, generation, "
                        "issuer, code, feedback, issuer_receipt_ref, issuer_receipt_hash, "
                        "payload_json, payload_hash, idempotency_key, request_hash, rejected_at) "
                        "VALUES (:rej, :cref, :tref, :rref, :gen, 'research_graph', :code, :fb, "
                        ":irr, :irh, '{}', :ph, :ik, :rqh, :ts)"
                    ),
                    {
                        "rej": rej_ref,
                        "cref": comp_ref,
                        "tref": handle.target_ref,
                        "rref": handle.target_run_ref,
                        "gen": gen,
                        "code": code,
                        "fb": feedback,
                        "irr": f"irr_f7_{gen}",
                        "irh": h(f"ir{gen}"),
                        "ph": h(f"rp{gen}"),
                        "ik": f"ik_rej_f7_{gen}",
                        "rqh": h(f"rr{gen}"),
                        "ts": 1796700010.0 + gen * 60.0,
                    },
                )
                prev_comp = comp_ref
                prev_rej = rej_ref

        reader = RuntimeStatusReader(runtime._database)
        status = reader.query()
        rev = status.get("submission_revision")
        assert isinstance(rev, dict)
        assert rev["rejection_count"] == 6
        assert rev["warning_level"] == "warn"
        assert rev["disposition"] in {"revising", "backoff_pending"}
        assert rev["operator_required"] is False
        assert rev["last_code"] == "target_formal_implementation_selection_required"
        assert isinstance(rev["last_reason_zh"], str) and rev["last_reason_zh"].strip()
        # Must not leak 64-char SHA hashes into plain-Chinese reason
        assert "967129e8" not in rev["last_reason_zh"]

        # At consecutive rejection limit (8), disposition switches to operator_required
        with runtime._database.write() as conn:
            for gen in (7, 8):
                comp_ref = f"comp_f7_{gen}"
                rej_ref = f"rej_f7_{gen}"
                h = lambda tag: f"{gen:02x}" + (tag.encode().hex() * 16)[:62]
                conn.execute(
                    text(
                        "INSERT INTO ar_target_root_completions("
                        "completion_ref, target_ref, target_run_ref, target_attempt_ref, target_fence_ref, "
                        "generation, predecessor_completion_ref, predecessor_rejection_ref, "
                        "handle_json, handle_hash, handoff_json, handoff_hash, "
                        "harness_operation_ref, evidence_ref, evidence_content_hash, workspace_ref, "
                        "candidate_rejection_code, candidate_rejection_feedback, "
                        "payload_json, payload_hash, idempotency_key, request_hash, "
                        "receipt_ref, receipt_hash, accepted_at) "
                        "VALUES (:cref, :tref, :rref, :aref, :fref, :gen, :pcomp, :prej, "
                        "'{}', :hh, '{}', :hoh, :hop, :eref, :eh, 'ws_f7', :code, :fb, "
                        "'{}', :ph, :ik, :rqh, :rcr, :rch, :ts)"
                    ),
                    {
                        "cref": comp_ref,
                        "tref": handle.target_ref,
                        "rref": handle.target_run_ref,
                        "aref": handle.execution_attempt_ref,
                        "fref": handle.execution_fence_ref,
                        "gen": gen,
                        "pcomp": prev_comp,
                        "prej": prev_rej,
                        "hh": h(f"hh{gen}"),
                        "hoh": h(f"ho{gen}"),
                        "hop": f"op_f7_{gen}",
                        "eref": f"ev_f7_{gen}",
                        "eh": h(f"eh{gen}"),
                        "code": "target_formal_implementation_selection_required",
                        "fb": "missing implementation_paths",
                        "ph": h(f"ph{gen}"),
                        "ik": f"ik_comp_f7_{gen}",
                        "rqh": h(f"rq{gen}"),
                        "rcr": f"rc_comp_f7_{gen}",
                        "rch": h(f"rc{gen}"),
                        "ts": 1796700000.0 + gen * 60.0,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_target_root_completion_rejections("
                        "rejection_ref, completion_ref, target_ref, target_run_ref, generation, "
                        "issuer, code, feedback, issuer_receipt_ref, issuer_receipt_hash, "
                        "payload_json, payload_hash, idempotency_key, request_hash, rejected_at) "
                        "VALUES (:rej, :cref, :tref, :rref, :gen, 'research_graph', :code, :fb, "
                        ":irr, :irh, '{}', :ph, :ik, :rqh, :ts)"
                    ),
                    {
                        "rej": rej_ref,
                        "cref": comp_ref,
                        "tref": handle.target_ref,
                        "rref": handle.target_run_ref,
                        "gen": gen,
                        "code": "target_formal_implementation_selection_required",
                        "fb": "missing implementation_paths",
                        "irr": f"irr_f7_{gen}",
                        "irh": h(f"ir{gen}"),
                        "ph": h(f"rp{gen}"),
                        "ik": f"ik_rej_f7_{gen}",
                        "rqh": h(f"rr{gen}"),
                        "ts": 1796700010.0 + gen * 60.0,
                    },
                )
                prev_comp = comp_ref
                prev_rej = rej_ref
        status_limit = reader.query()
        assert status_limit["submission_revision"]["rejection_count"] == 8
        assert status_limit["submission_revision"]["operator_required"] is True
        assert status_limit["submission_revision"]["disposition"] == "operator_required"

        # Operator acknowledgement via real owner clears the counter to None!
        _lifecycle.acknowledge_target_rejection_limit(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            operator_note="verified and resuming",
        )
        assert reader.query().get("submission_revision") is None

        # Stage scope: 3 provider_result_correction replacements with 2 safe points EACH must count as 3 (NOT 6),
        # and acknowledging stage rejections clears the counter to None!
        with runtime._database.write() as conn:
            conn.execute(
                text(
                    "UPDATE ar_target_root_lifecycles "
                    "SET status = 'completed', completion_ref = 'comp_f7_8' "
                    "WHERE target_ref = :t"
                ),
                {"t": handle.target_ref},
            )
            stage_run = conn.execute(
                text(
                    "SELECT run_ref, root_session_ref, current_attempt_ref "
                    "FROM ar_stage_runs WHERE stage = 'bundle' ORDER BY created_at DESC LIMIT 1"
                )
            ).mappings().one()
            stage_run_ref = str(stage_run["run_ref"])
            stage_sess_ref = str(stage_run["root_session_ref"])
            cur_att = conn.execute(
                text("SELECT * FROM ar_stage_attempts WHERE attempt_ref = :a"),
                {"a": stage_run["current_attempt_ref"]},
            ).mappings().one()
            base_gen = int(cur_att["generation"])
            for idx in range(1, 4):
                ret_att = f"att_ret_f7_{idx}"
                rep_att = f"att_rep_f7_{idx}"
                for aref, agen, astatus in (
                    (ret_att, base_gen + idx * 2 - 1, "rejected"),
                    (rep_att, base_gen + idx * 2, "replaced" if idx < 3 else "active"),
                ):
                    row_copy = dict(cur_att)
                    row_copy["attempt_ref"] = aref
                    row_copy["generation"] = agen
                    row_copy["status"] = astatus
                    if "fence_ref" in row_copy:
                        row_copy["fence_ref"] = f"fence_f7_{aref}"
                    for unique_col in (
                        "submission_ref",
                        "execution_receipt_ref",
                        "execution_receipt_hash",
                        "decision_receipt_ref",
                        "decision_receipt_subject_ref",
                        "decision_receipt_hash",
                        "primary_provider_unit_ref",
                        "reasoning_checkpoint_ref",
                        "reasoning_checkpoint_receipt_ref",
                    ):
                        if unique_col in row_copy:
                            row_copy[unique_col] = None
                    if "closed_at" in row_copy:
                        row_copy["closed_at"] = 1796701000.0 + agen if astatus != "active" else None
                    cols = ", ".join(row_copy.keys())
                    phs = ", ".join(f":{k}" for k in row_copy.keys())
                    conn.execute(text(f"INSERT INTO ar_stage_attempts({cols}) VALUES ({phs})"), row_copy)
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempt_replacements("
                        "replacement_attempt_ref, run_ref, retired_attempt_ref, reason_code, created_at) "
                        "VALUES (:rep, :run, :ret, 'provider_result_correction', :ts)"
                    ),
                    {"rep": rep_att, "run": stage_run_ref, "ret": ret_att, "ts": 1796701010.0 + idx},
                )
                for sp_i in (1, 2):
                    cp_json = json.dumps(
                        {"provider_exit": {"failure_code": "codex_contract_failure", "contract_failure_detail_code": "bundle_report_invalid"}}
                        if sp_i == 2
                        else {"step": "pre_exit"}
                    )
                    conn.execute(
                        text(
                            "INSERT INTO ar_safe_points("
                            "safe_point_ref, operation_ref, run_ref, attempt_ref, root_session_ref, fence_ref, "
                            "checkpoint_json, checkpoint_hash, created_at) "
                            "VALUES (:sp, :op, :run, :att, :sess, :fence, :cp, :cph, :ts)"
                        ),
                        {
                            "sp": f"sp_f7_{idx}_{sp_i}",
                            "op": f"op_sp_f7_{idx}_{sp_i}",
                            "run": stage_run_ref,
                            "att": ret_att,
                            "sess": stage_sess_ref,
                            "fence": f"fence_f7_{ret_att}",
                            "cp": cp_json,
                            "cph": f"{idx}{sp_i}" + "a" * 62,
                            "ts": 1796701005.0 + idx * 10 + sp_i,
                        },
                    )
            conn.execute(
                text("UPDATE ar_stage_runs SET current_attempt_ref = 'att_rep_f7_3' WHERE run_ref = :r"),
                {"r": stage_run_ref},
            )
        stage_status = reader.query()
        stage_rev = stage_status.get("submission_revision")
        assert isinstance(stage_rev, dict)
        assert stage_rev["scope"] == "stage"
        assert stage_rev["rejection_count"] == 3, f"expected 3 deduplicated replacements, got {stage_rev['rejection_count']}"

        runtime.owners.agent_runtime.acknowledge_stage_rejection_limit(
            run_ref=stage_run_ref,
            operator_note="cleared stage rejections",
        )
        assert reader.query().get("submission_revision") is None

        # Test hard-block detection for BOTH bare "bundle_stage" AND "bundle_stage_worker"
        for check_name in ("bundle_stage", "bundle_stage_worker"):
            s = {
                "state": "advancing",
                "waiting_reason": None,
                "foreground": {"stage": "bundle", "status": "active"},
                "current_task": {"kind": "stage", "title": "实验与证据", "status": "active"},
            }
            health = {
                "status": "unavailable",
                "checks": [
                    {
                        "name": check_name,
                        "status": "unavailable",
                        "reason": {"code": "codex_contract_failure_detail_code_invalid"},
                    }
                ],
            }
            project_worker_health(s, health)
            assert s["state"] == "failed", f"{check_name} must mark status failed"
            assert "hard_block" not in s
            assert isinstance(s.get("health_alerts"), list) and len(s["health_alerts"]) == 1
            alert = s["health_alerts"][0]
            assert alert["reason_code"] == "codex_contract_failure_detail_code_invalid"
            assert alert["reason_zh"] and "codex_contract_failure" not in alert["reason_zh"]
            assert alert["action_zh"]
    finally:
        runtime.close()


def test_f7_recorder_medium_effort_fed_first_packet_and_skill_gates(tmp_path: Path):
    """Recorder defaults to medium effort, receives deterministic facts in first packet, and honors skill gates."""
    assert _RECORDER_REASONING_EFFORT == "medium"

    # Skill size <= 6144 B & total skills/*.md count == 44 & no-prompt-repeat guidance
    skills_root = Path(__file__).parents[1] / "src" / "meta_research" / "skills"
    all_md = sorted(skills_root.rglob("*.md"))
    assert len(all_md) == 44
    recorder_skill_path = skills_root / "research-recorder" / "SKILL.md"
    raw_bytes = recorder_skill_path.read_bytes()
    assert len(raw_bytes) <= 6144
    skill_text = raw_bytes.decode("utf-8")
    assert "research_facts" in skill_text
    assert "复读" in skill_text or "复述" in skill_text

    # Real scenario: Recorder first packet receives inline deterministic facts (all 5 metrics + note excerpt)
    runtime, handle, _manifest, _commit = _r8_exact_raw_bytes_normal_finalization(tmp_path)
    try:
        with runtime._database.read() as conn:
            quest_ref = conn.execute(text("SELECT quest_ref FROM rg_quests LIMIT 1")).scalar_one()

        # Verify health-enriched Recorder sees a Bundle worker outage even while DB run is active
        outage_health = lambda: {
            "status": "unavailable",
            "checks": [
                {
                    "name": "bundle_stage",
                    "status": "unavailable",
                    "reason": {"code": "codex_contract_failure_detail_code_invalid"},
                }
            ],
        }
        source_reader = TimelineSummarySourceReader(runtime, health_provider=outage_health)
        nodes = source_reader.read(quest_ref)
        inline = source_reader.inline_research_facts(quest_ref, nodes)
        target_node = next(n for n in nodes if n["kind"] == "target" and n["target_ref"] == handle.target_ref)
        tfacts = inline[target_node["node_key"]]
        effect_texts = [
            ev["metrics"]["metric:effect"]
            for run in tfacts["runs"]
            for ev in run.get("evaluations", [])
            if "metric:effect" in ev.get("metrics", {})
        ]
        assert effect_texts == [
            "0.3340",
            "0.3294",
            "0.2902",
            "0.4998",
            "0.4819",
            "0.12345678901234567890",
        ]
        assert any("0.4998" in (n.get("excerpt") or "") for n in tfacts.get("research_notes") or [])
        blocker = tfacts.get("active_blocker", {})
        assert "hard_block" not in blocker
        assert blocker.get("state") == "failed"
        assert blocker.get("health_alerts") and blocker["health_alerts"][0]["check_name"] == "bundle_stage"

        # Verify Question-scoped findings never leak Q2 foreground findings onto an unrelated Q1 node
        synthetic_q1_node = {
            "node_key": "question:q_other_unstarted",
            "kind": "question",
            "question_ref": "q_other_unstarted",
            "sources": [],
        }
        orig_query_once = source_reader.overview._query_once

        def _fake_q2_foreground_overview(qref: str):
            ov = orig_query_once(qref)
            ov["findings"] = {
                "quest": [
                    {
                        "question_ref": "q_foreground_two",
                        "cycle_ordinal": 2,
                        "disposition": "supported",
                        "text": "Q2 exclusive finding",
                    }
                ],
                "question": [
                    {
                        "question_ref": "q_foreground_two",
                        "cycle_ordinal": 2,
                        "disposition": "supported",
                        "text": "Q2 exclusive finding",
                    }
                ],
                "cycle": [],
            }
            return ov

        source_reader.overview._query_once = _fake_q2_foreground_overview
        q1_inline = source_reader.inline_research_facts(quest_ref, [synthetic_q1_node])
        source_reader.overview._query_once = orig_query_once
        assert q1_inline["question:q_other_unstarted"]["cycle_count"] == 0
        assert q1_inline["question:q_other_unstarted"]["latest_findings"] == []

        # Verify CodexTimelineSummaryAdapter puts medium effort and inline research_facts into prompt
        runner = RecorderRunner()
        runner.channels.reader = source_reader
        runner.reads = []
        runner.value = {
            "summaries": [
                {
                    "node_key": n["node_key"],
                    "summary": "已完成基线复现与窗口消融对照，AUR 从 0.3340 提升至 0.4998。",
                    "summary_kind": "tentative_finding" if n["kind"] == "target" else "process",
                    "milestone": n["kind"] == "target",
                    "source_refs": [n["sources"][0]["ref"]],
                }
                for n in [target_node]
            ]
        }
        provider = CodexTimelineSummaryAdapter(
            tmp_path / "recorder-provider",
            process_runner=runner,
            channels=runner.channels,
        )
        provider.summarize(
            quest_ref=quest_ref,
            nodes=[target_node],
            native_session_ref=None,
            job_ref="f7-recorder-job",
            observed_at=1796701000.0,
            output_language="zh",
        )
        argv, prompt = runner.calls[0]
        configs = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--config"]
        assert 'model_reasoning_effort="medium"' in configs
        assert "0.3340" in prompt and "0.4998" in prompt
        assert "research_facts" in prompt
        assert "不要复读" in prompt or "禁止复读" in prompt or "严禁复读" in prompt
        assert len(prompt.encode("utf-8")) <= MAX_BATCH_BYTES

        # Verify giant inline research_facts (8 targets x 12 rows x 64 metrics > 350 KB)
        # NEVER blows past the 240,000-byte batch prompt ceiling!
        huge_targets = [
            {
                "target_key": f"target_huge_{ti}",
                "status": "committed",
                "metrics_rows_total": 12,
                "metrics_rows": [
                    {
                        "run_key": f"run_{ri}",
                        "method_label": f"method_{ti}_{ri}",
                        "metrics": [{"key": f"metric_{mi}", "value_text": f"0.{ti}{ri}{mi:04d}"} for mi in range(64)],
                    }
                    for ri in range(12)
                ],
                "research_note_excerpt": "N" * 400,
            }
            for ti in range(8)
        ]

        class _HugeFactsReader:
            def inline_research_facts(self, _qref, _nodes):
                return {target_node["node_key"]: {"targets": huge_targets}}

        runner_huge = RecorderRunner()
        runner_huge.channels.reader = _HugeFactsReader()
        runner_huge.value = runner.value
        provider_huge = CodexTimelineSummaryAdapter(
            tmp_path / "recorder-provider-huge",
            process_runner=runner_huge,
            channels=runner_huge.channels,
        )
        provider_huge.summarize(
            quest_ref=quest_ref,
            nodes=[target_node],
            native_session_ref=None,
            job_ref="f7-recorder-huge-job",
            observed_at=1796701001.0,
            output_language="zh",
        )
        _argv_huge, prompt_huge = runner_huge.calls[0]
        assert len(prompt_huge.encode("utf-8")) <= MAX_BATCH_BYTES
        assert '"truncated":true' in prompt_huge
    finally:
        runtime.close()
