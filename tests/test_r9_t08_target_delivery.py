"""Comprehensive behavioral tests for Meta Research r9 Ticket #08."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research import (
    baseline_identity,
    formal_entities,
    historical_research,
    target_execution_contract,
    target_result_summary,
    target_run_finalizer,
)
from meta_research.bundle_protocol import TechnicalBlocker
from meta_research.database import Database
from meta_research.migration import upgrade_database
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.target_outcome_card import project_target_outcome_card


def _make_clean_db(tmp_path: Path) -> Database:
    db_path = tmp_path / "clean.db"
    upgrade_database(db_path)
    return Database(db_path)


def test_0100_migration_clean_db_single_head_and_fk_check(tmp_path: Path) -> None:
    db_path = tmp_path / "t08_migration.db"
    upgrade_database(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        version = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        assert len(version) == 1
        from migration_support import schema_head
        assert version[0][0] == schema_head()

        role_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(rg_experiment_asset_roles)").fetchall()
        }
        assert "selection_path" in role_cols

        commit_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(rg_target_commits)").fetchall()
        }
        assert "result_disposition" not in commit_cols

        # Ensure historical_research reads without OperationalError after dropping result_disposition.
        role_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='rg_experiment_asset_roles'"
        ).fetchone()[0]
        assert "implementation_asset" in role_sql
        assert "target_commit" in role_sql
        assert "selection_path" in role_sql

        # Verify CHECK permits implementation_asset on variant_run and target_commit, plus selection_path.
        conn.execute(
            "INSERT INTO rg_experiment_asset_roles "
            "(role_ref, subject_kind, subject_ref, role, ordinal, selection_path, "
            "asset_ref, version_ref, content_hash, manifest_hash, asset_receipt_ref, "
            "asset_receipt_hash, receipt_ref, receipt_hash, accepted_at) "
            "VALUES ('r1', 'variant_run', 'vr1', 'implementation_asset', 0, 'src/a.py', "
            "'a1', 'v1', ?, ?, 'ar1', ?, 'rr1', ?, 1.0)",
            ("a" * 64, "b" * 64, "c" * 64, "d" * 64),
        )
        conn.execute(
            "INSERT INTO rg_experiment_asset_roles "
            "(role_ref, subject_kind, subject_ref, role, ordinal, selection_path, "
            "asset_ref, version_ref, content_hash, manifest_hash, asset_receipt_ref, "
            "asset_receipt_hash, receipt_ref, receipt_hash, accepted_at) "
            "VALUES ('r2', 'target_commit', 'tc1', 'analysis_asset', 0, NULL, "
            "'a2', 'v2', ?, ?, 'ar2', ?, 'rr2', ?, 1.0)",
            ("a" * 64, "b" * 64, "c" * 64, "d" * 64),
        )
        # Blank selection_path must fail CHECK.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO rg_experiment_asset_roles "
                "(role_ref, subject_kind, subject_ref, role, ordinal, selection_path, "
                "asset_ref, version_ref, content_hash, manifest_hash, asset_receipt_ref, "
                "asset_receipt_hash, receipt_ref, receipt_hash, accepted_at) "
                "VALUES ('r3', 'target_commit', 'tc1', 'analysis_asset', 1, '   ', "
                "'a3', 'v3', ?, ?, 'ar3', ?, 'rr3', ?, 1.0)",
                ("a" * 64, "b" * 64, "c" * 64, "d" * 64),
            )

    # Verify the exact SQL query used by historical_research.py:79 runs with zero OperationalError.
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT tc.commit_ref,tc.target_ref,tc.target_run_ref "
            "FROM rg_target_commits tc JOIN rg_targets t ON t.target_ref=tc.target_ref "
            "JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
            "JOIN ae_cycles c ON c.cycle_ref=g.cycle_ref "
            "ORDER BY tc.committed_at,tc.commit_ref"
        ).fetchall()
        assert rows == []


def test_end_to_end_target_commit_roles_forbid_reattribution_and_agent_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_target_root_finalizer import (
        _CurrentBindingBundleSkill,
        _EvidenceReader,
        _root_finalizer_fixture,
    )

    orig_target_plan = _CurrentBindingBundleSkill._target_plan

    def _qual_plan(self, request):
        doc = orig_target_plan(self, request)
        for cand in doc["initial_strategy_update"]["candidates"]:
            cand["measurement_contract"]["result_schema"] = {"type": "object"}
            cand["measurement_contract"]["protocol_version"]["required_metrics"] = []
            cand["measurement_contract"]["protocol_version"]["optional_metrics"] = []
        return doc

    with monkeypatch.context() as mp:
        mp.setattr(_CurrentBindingBundleSkill, "_target_plan", _qual_plan)

        # Case A: Target-level analysis + implementation_asset + forbid re-attribution + same-dir 2-PDF promote
        rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "case-a")
        try:
            (ws / "implementation/run.py").write_text("print('ok')\n", encoding="utf-8")
            (ws / "outputs/literature").mkdir(parents=True, exist_ok=True)
            (ws / "outputs/literature/p1.pdf").write_bytes(b"%PDF-1.4 paper one\n")
            (ws / "outputs/literature/p2.pdf").write_bytes(b"%PDF-1.4 paper two\n")
            (ws / "outputs/analysis").mkdir(parents=True, exist_ok=True)
            (ws / "outputs/analysis/synthesis.md").write_text("# Synthesis\nTarget-level analysis.\n", encoding="utf-8")
            (ws / "outputs/result.json").write_text(json.dumps({
                "baseline": {"key": "lit-survey", "version": "v1", "description": "Two-paper PDF survey"},
                "runs": [{
                    "run_key": "r1",
                    "status": "executed",
                    "summary": "Collected two PDFs",
                    "artifact_paths": ["outputs/literature"],
                    "checkpoint_paths": [],
                    "evaluations": [{
                        "status": "executed",
                        "summary": "Verified both PDFs",
                        "verdict": "sufficient",
                    }],
                }],
                "retained_artifacts": [
                    {"path": "outputs/literature", "role": "literature"},
                    {"path": "outputs/analysis/synthesis.md", "role": "analysis"},
                ],
                "candidates": {
                    "literature": [
                        {"path": "outputs/literature/p1.pdf", "summary": "Paper 1 summary", "paper_id": "arxiv:2501.10001", "title": "Paper One", "source": "arXiv:2501.10001", "fulltext_status": "obtained"},
                        {"path": "outputs/literature/p2.pdf", "summary": "Paper 2 summary", "paper_id": "arxiv:2501.10002", "title": "Paper Two", "source": "arXiv:2501.10002", "fulltext_status": "obtained"},
                    ]
                },
                "notes": "Two PDFs and standalone synthesis.",
            }), encoding="utf-8")
            fin = target_run_finalizer.TargetRunFinalizer(
                lifecycle=lc,
                memory=mem,
                workspace_resolver=rt.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev),
                measurement_authority=rt.owners.research_graph,
                graph_authority=rt.owners.research_graph,
            ).finalize(handle=handle, evidence=ev)
            assert fin.status == "completed"
            assert fin.target_commit_ref is not None

            with rt.owners.research_graph._database.read() as conn:
                impl_rows = conn.execute(
                    text("SELECT role_ref, subject_kind, subject_ref FROM rg_experiment_asset_roles WHERE role='implementation_asset'")
                ).mappings().all()
                tc_rows = conn.execute(
                    text("SELECT role_ref, subject_kind, subject_ref, role FROM rg_experiment_asset_roles WHERE subject_kind='target_commit'")
                ).mappings().all()
                assert len(impl_rows) >= 1
                assert len(tc_rows) >= 1
                # Unconditionally forbid re-attribution of implementation_asset & target_commit.
                quest_ref = conn.execute(
                    text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref WHERE t.target_ref=:t"),
                    {"t": handle.target_ref},
                ).scalar_one()
                with pytest.raises(OwnerConflict, match="artifact_role_adjustment_role_subject_invalid"):
                    rt.owners.research_graph.adjust_experiment_artifact_role(
                        role_ref=impl_rows[0]["role_ref"],
                        to_subject_kind="variant_run",
                        to_subject_ref="vr_other",
                        reason="should fail",
                        idempotency_key="adj-impl-1",
                        quest_ref=quest_ref,
                    )
                with pytest.raises(OwnerConflict, match="artifact_role_adjustment_role_subject_invalid"):
                    rt.owners.research_graph.adjust_experiment_artifact_role(
                        role_ref=tc_rows[0]["role_ref"],
                        to_subject_kind="variant_run",
                        to_subject_ref="vr_other",
                        reason="should fail",
                        idempotency_key="adj-tc-1",
                        quest_ref=quest_ref,
                    )

            # Promote both literature candidates (L1, L2) and verify independent entries.
            promoted = rt.owners.research_graph.promote_target_candidates(
                quest_ref=quest_ref,
                commit_ref=fin.target_commit_ref,
                candidate_ids=["L1", "L2"],
                notes="Promote both PDFs",
                idempotency_key="promote-l1-l2",
            )
            assert len(promoted["literature_refs"]) == 2
            assert promoted["literature_refs"][0] != promoted["literature_refs"][1]

            # Verify literature.page emits canonical paper_id cards and literature.read(section="selections")
            # emits distinct selection_path ReaderRefs (no entry_path), and resolve_resource_selection handles resource_kind="literature".
            from fastapi.testclient import TestClient
            from meta_research.research_content import _read_content, discover_literature, read_literature_paper
            from meta_research.resource_selections import content_selection_ref
            from meta_research.web import create_app

            lit_page = discover_literature(rt.owners.research_graph, rt.owners.research_memory, quest_ref=quest_ref)
            by_paper = {item["paper_id"]: item for item in lit_page["items"]}
            assert "arxiv:2501.10001" in by_paper and "arxiv:2501.10002" in by_paper
            p1_sel = read_literature_paper(rt.owners.research_graph, rt.owners.research_memory, quest_ref=quest_ref, paper_id="arxiv:2501.10001", section="selections")
            p2_sel = read_literature_paper(rt.owners.research_graph, rt.owners.research_memory, quest_ref=quest_ref, paper_id="arxiv:2501.10002", section="selections")
            r1 = p1_sel["result"]["items"][0]["reader"]
            r2 = p2_sel["result"]["items"][0]["reader"]
            assert r1["arguments"]["selection_path"] != r2["arguments"]["selection_path"]
            assert "entry_path" not in r1["arguments"] and "entry_path" not in r2["arguments"]
            p1_read = _read_content(rt.owners.research_graph, rt.owners.research_memory, quest_ref=quest_ref, **r1["arguments"])
            p2_read = _read_content(rt.owners.research_graph, rt.owners.research_memory, quest_ref=quest_ref, **r2["arguments"])
            assert p1_read["selection_path"] == r1["arguments"]["selection_path"]
            assert p2_read["selection_path"] == r2["arguments"]["selection_path"]
            lit1 = rt.owners.research_graph.query_literature(promoted["literature_refs"][0], quest_ref=quest_ref)
            sel_ref_1 = content_selection_ref(lit1["selections"][0])
            resolved_sel = rt.owners.research_graph.resolve_resource_selection(sel_ref_1, quest_ref=quest_ref)
            assert resolved_sel is not None and resolved_sel.path == lit1["selections"][0]["path"]

            # Web /api/v1/research-content/download (literature_ single PDF) & /api/v1/research-formal (artifacts[]).
            base_url = "http://testserver"
            client = TestClient(create_app(rt, base_url=base_url, control_key="t08-test"), base_url=base_url)
            auth = client.post(
                "/auth/bootstrap",
                headers={"Origin": base_url},
                json={"token": rt.authentication.issue_bootstrap_token()},
            )
            assert auth.status_code == 200, auth.text
            dl1 = client.get("/api/v1/research-content/download", params={"quest_ref": quest_ref, **r1["arguments"]})
            dl2 = client.get("/api/v1/research-content/download", params={"quest_ref": quest_ref, **r2["arguments"]})
            assert dl1.status_code == 200 and dl1.content == b"%PDF-1.4 paper one\n"
            assert dl2.status_code == 200 and dl2.content == b"%PDF-1.4 paper two\n"
            with rt.owners.research_graph._database.read() as conn:
                vr1 = conn.execute(
                    text("SELECT variant_run_ref FROM rg_target_root_formal_entities WHERE target_commit_ref=:c LIMIT 1"),
                    {"c": fin.target_commit_ref},
                ).scalar_one()
            rf = client.get("/api/v1/research-formal", params={"quest_ref": quest_ref, "ref": vr1})
            assert rf.status_code == 200, rf.text
            roles_seen = {item["details"]["role"] for item in rf.json().get("items", [])}
            assert "implementation" in roles_seen and "literature" in roles_seen

            # 0095 interrupted promotion recovery completes idempotently without duplicating refs.
            rec_key = "promote-recover-l1-l2"
            req_hash = canonical_hash({
                "commit_ref": fin.target_commit_ref,
                "candidate_ids": ["L1", "L2"],
                "notes": "Recovered promote",
                "quest_ref": quest_ref,
            })
            with rt.owners.research_graph._database.fenced_write() as conn:
                conn.execute(
                    text(
                        "INSERT INTO rg_candidate_promote_commands "
                        "(idempotency_key, quest_ref, commit_ref, request_hash, status, result_json, recorded_at) "
                        "VALUES (:key, :quest, :commit, :req_hash, 'in_progress', :result_json, 1.0)"
                    ),
                    {
                        "key": rec_key,
                        "quest": quest_ref,
                        "commit": fin.target_commit_ref,
                        "req_hash": req_hash,
                        "result_json": canonical_json({
                            "candidate_ids": ["L1", "L2"],
                            "notes": "Recovered promote",
                            "recovery_attempts": 0,
                            "next_retry_at": 0.0,
                            "recovery_exhausted": False,
                        }),
                    },
                )
            assert rt.owners.research_graph.process_pending_candidate_promotions_once() is True
            with rt.owners.research_graph._database.read() as conn:
                rec_row = conn.execute(
                    text("SELECT status, result_json FROM rg_candidate_promote_commands WHERE idempotency_key=:k"),
                    {"k": rec_key},
                ).first()
            assert rec_row is not None and rec_row.status == "applied"
            rec_result = json.loads(rec_row.result_json)
            assert sorted(rec_result["literature_refs"]) == sorted(promoted["literature_refs"])

            # Online anti-Oracle source_dataset_refs check on another run? Tested separately below.
        finally:
            rt.close()

        # Case B: Agent technical_blocker end-to-end + verify_asset_quest_scope R/W separation
        rt2, lc2, mem2, _auth2, handle2, ws2, ev2 = _root_finalizer_fixture(tmp_path / "case-b")
        try:
            (ws2 / "outputs/analysis").mkdir(parents=True, exist_ok=True)
            diag_file = ws2 / "outputs/analysis/diag.md"
            diag_file.write_text("# Diagnostic log\nGPU driver missing.\n", encoding="utf-8")
            (ws2 / "outputs/result.json").write_text(json.dumps({
                "technical_blocker": {
                    "reason": "CUDA driver missing",
                    "attempted_work": "Checked nvidia-smi",
                    "artifact_paths": ["outputs/analysis/diag.md"],
                    "required_changes": ["Install CUDA driver"],
                },
                "notes": "Agent blocker test.",
            }), encoding="utf-8")
            fin2 = target_run_finalizer.TargetRunFinalizer(
                lifecycle=lc2,
                memory=mem2,
                workspace_resolver=rt2.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev2),
                measurement_authority=rt2.owners.research_graph,
                graph_authority=rt2.owners.research_graph,
            ).finalize(handle=handle2, evidence=ev2)
            assert fin2.status == "technical_blocker"
            assert fin2.manifest_ref is not None

            handoff = rt2.owners.agent_runtime.publish_target_root_agent_technical_blocker(
                target_ref=handle2.target_ref,
                completion_ref=fin2.completion_ref,
                manifest_ref=fin2.manifest_ref,
            )
            assert isinstance(handoff.terminal, TechnicalBlocker)
            assert handoff.terminal.origin == "agent"
            assert handoff.terminal.asset_manifest_ref == fin2.manifest_ref

            # Find frozen diagnostic version_ref and verify R/W separation.
            manifest = mem2.query(fin2.manifest_ref)
            diag_entry = next(e for e in manifest.entries if e.declared_relative_path == "outputs/analysis/diag.md")
            with rt2.owners.research_graph._database.read() as conn:
                qref = conn.execute(
                    text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref WHERE t.target_ref=:t"),
                    {"t": handle2.target_ref},
                ).scalar_one()
            with pytest.raises(OwnerConflict, match="asset_quest_scope_invalid"):
                rt2.owners.research_graph.verify_asset_quest_scope(
                    diag_entry.binding.version_ref, quest_ref=qref, allow_terminal_diagnostics=False
                )
            allowed = rt2.owners.research_graph.verify_asset_quest_scope(
                diag_entry.binding.version_ref, quest_ref=qref, allow_terminal_diagnostics=True
            )
            assert allowed.version_ref == diag_entry.binding.version_ref
            # Web download succeeds for terminal diagnostic asset via allow_terminal_diagnostics=True.
            from fastapi.testclient import TestClient
            from meta_research.web import create_app

            base_url2 = "http://testserver"
            client2 = TestClient(create_app(rt2, base_url=base_url2, control_key="t08-diag"), base_url=base_url2)
            auth2 = client2.post(
                "/auth/bootstrap",
                headers={"Origin": base_url2},
                json={"token": rt2.authentication.issue_bootstrap_token()},
            )
            assert auth2.status_code == 200, auth2.text
            diag_dl = client2.get(
                "/api/v1/research-content/download",
                params={"quest_ref": qref, "source_ref": diag_entry.binding.version_ref, "version_ref": diag_entry.binding.version_ref},
            )
            assert diag_dl.status_code == 200 and b"GPU driver missing." in diag_dl.content
        finally:
            rt2.close()

        # Case C: status="failed" Run-only + formal_results.read UNION
        rt3, lc3, mem3, _auth3, handle3, ws3, ev3 = _root_finalizer_fixture(tmp_path / "case-c")
        try:
            (ws3 / "outputs/result.json").write_text(json.dumps({
                "baseline": {"key": "prep-fail", "version": "v1", "description": "Data prep run that failed"},
                "runs": [{
                    "run_key": "prep-1",
                    "status": "failed",
                    "summary": "Upstream schema mismatch during prep",
                    "implementation_paths": [],
                    "evaluations": [],
                }],
                "notes": "Failed run-only delivery.",
            }), encoding="utf-8")
            fin3 = target_run_finalizer.TargetRunFinalizer(
                lifecycle=lc3,
                memory=mem3,
                workspace_resolver=rt3.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev3),
                measurement_authority=rt3.owners.research_graph,
                graph_authority=rt3.owners.research_graph,
            ).finalize(handle=handle3, evidence=ev3)
            assert fin3.status == "completed"
            with rt3.owners.research_graph._database.read() as conn:
                qref3 = conn.execute(
                    text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref WHERE t.target_ref=:t"),
                    {"t": handle3.target_ref},
                ).scalar_one()
                vr3 = conn.execute(
                    text(
                        "SELECT variant_run_ref FROM rg_target_root_unassessed_runs WHERE target_ref=:t "
                        "UNION "
                        "SELECT l.variant_run_ref FROM rg_target_root_formal_entities l "
                        "JOIN rg_target_root_measurements m USING (measurement_ref) "
                        "WHERE m.target_ref=:t AND l.evaluation_attempt_ref IS NULL"
                    ),
                    {"t": handle3.target_ref},
                ).scalar_one()
            found = rt3.owners.research_graph.query_formal_result_by_ref(vr3, quest_ref=qref3)
            assert found is not None
            assert found["target_ref"] == handle3.target_ref
        finally:
            rt3.close()

        # Case D: Online anti-Oracle source_dataset_refs check rejects missing ref as single formal rejection
        rt4, lc4, mem4, _auth4, handle4, ws4, ev4 = _root_finalizer_fixture(tmp_path / "case-d")
        try:
            (ws4 / "outputs/data").mkdir(parents=True, exist_ok=True)
            (ws4 / "outputs/data/derived.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            (ws4 / "outputs/result.json").write_text(json.dumps({
                "baseline": {"key": "derive-bad", "version": "v1", "description": "Bad parent ref"},
                "runs": [{
                    "run_key": "r1",
                    "status": "executed",
                    "summary": "Derived csv",
                    "implementation_paths": [],
                    "artifact_paths": ["outputs/data/derived.csv"],
                    "evaluations": [],
                }],
                "candidates": {
                    "datasets": [{
                        "path": "outputs/data/derived.csv",
                        "summary": "Derived dataset",
                        "source_dataset_refs": ["dataset_nonexistent123"],
                    }]
                },
                "notes": "Should be rejected online with reference.invalid.",
            }), encoding="utf-8")
            fin4 = target_run_finalizer.TargetRunFinalizer(
                lifecycle=lc4,
                memory=mem4,
                workspace_resolver=rt4.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev4),
                measurement_authority=rt4.owners.research_graph,
                graph_authority=rt4.owners.research_graph,
            ).finalize(handle=handle4, evidence=ev4)
            assert fin4.status == "revision_required"
            assert "reference.invalid" in (fin4.pending_code or "") + (fin4.rejection_feedback or "")
            assert (ws4 / "outputs/data/derived.csv").is_file()
        finally:
            rt4.close()


def test_3way_mutex_rejects_retired_keys_origin_and_candidate_name() -> None:
    # 1. Normal branch rejects retired keys & origin.
    bad_normal = {
        "formal_runs": [],
        "metrics": {"a": 1},
        "result_disposition": "positive",
        "schema_ref": "legacy",
        "origin": "system",
        "notes": "hi",
        "runs": [
            {
                "run_key": "r1",
                "evaluations": [{"attempt_key": "manual", "status": "executed", "summary": "ok"}],
            }
        ],
        "candidates": {
            "datasets": [
                {
                    "path": "outputs/data/d.csv",
                    "name": "forbidden-name",
                    "summary": "bad",
                    "source_dataset_refs": ["$D1", "dataset_ok", "dataset_ok"],
                }
            ]
        },
    }
    res = target_execution_contract.validate_target_result_draft_core(bad_normal)
    paths = {issue.path for issue in res.issues}
    assert "formal_runs" in paths
    assert "metrics" in paths
    assert "result_disposition" in paths
    assert "schema_ref" in paths
    assert "origin" in paths
    assert "runs[0].evaluations[0].attempt_key" in paths
    assert "candidates.datasets[0].name" in paths
    assert any("source_dataset_refs" in (p or "") for p in paths)
    # ValidationIssue never leaks raw value.
    for issue in res.issues:
        assert "value" not in issue.as_envelope()

    # 2. Barrier mutually exclusive with runs & rejects origin inside barrier.
    both_barriers = {
        "semantic_barrier": {"reason": "r", "attempted_work": "a", "origin": "system"},
        "technical_blocker": {"reason": "r", "attempted_work": "a"},
    }
    res2 = target_execution_contract.validate_target_result_draft_core(both_barriers)
    assert any(i.path == "semantic_barrier.origin" for i in res2.issues)
    assert any("mutually exclusive" in (i.message or "") for i in res2.issues)

    # 3. Valid Agent technical_blocker (without origin).
    good_blocker = {
        "technical_blocker": {
            "reason": "CUDA driver missing on host",
            "attempted_work": "Probed nvidia-smi and torch.cuda",
            "artifact_paths": ["outputs/analysis/diag.md"],
            "required_changes": ["Provision GPU driver"],
        },
        "notes": "Cannot run training here.",
    }
    res3 = target_execution_contract.validate_target_result_draft_core(good_blocker)
    assert res3.issues == ()
    assert res3.is_technical_blocker is True
    assert res3.is_semantic_barrier is False
    assert res3.barrier_kind == "technical_blocker"


def test_h1_a1_barrier_with_missing_field_and_check_result_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ws"
    (ws / "implementation/.git").mkdir(parents=True)
    (ws / "implementation/.git/HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (ws / "implementation/sub/node_modules/pkg").mkdir(parents=True)
    (ws / "implementation/sub/node_modules/pkg/index.js").write_text("x", encoding="utf-8")
    (ws / "implementation/.gitignore").write_text("*.pyc\n", encoding="utf-8")
    (ws / "outputs").mkdir(parents=True)
    monkeypatch.chdir(ws)

    # Exit code 2 when draft is missing.
    rc_missing = target_execution_contract.main(
        ["--check-result", json.dumps({"summary": "qual", "required_metrics": [], "optional_metrics": [], "stop_rules": []})]
    )
    assert rc_missing == 2
    capsys.readouterr()

    # Non-short-circuit exit code 1 with barrier missing attempted_work + forbidden origin + ignored retained_artifacts.
    draft_bad = {
        "technical_blocker": {"reason": "oops", "origin": "agent"},
        "retained_artifacts": [{"path": "implementation/sub/node_modules/pkg", "role": "analysis"}],
    }
    (ws / "outputs/result.json").write_text(json.dumps(draft_bad), encoding="utf-8")
    rc_bad = target_execution_contract.main(
        ["--check-result", json.dumps({"summary": "qual", "required_metrics": [], "optional_metrics": [], "stop_rules": []})]
    )
    assert rc_bad == 1
    out_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    report = json.loads(out_lines[0])
    assert report["truncated_count"] == 0
    assert len(report["errors"]) >= 3
    # Local ignored summary emitted on second line (never persisted).
    ignored_line = json.loads(out_lines[1])
    assert ignored_line["local_ignored_implementation_summary"]["ignored_count"] >= 2

    # Fix draft -> exit code 0, preserves workspace files (.gitignore intact).
    draft_ok = {
        "technical_blocker": {"reason": "env broken", "attempted_work": "ran smoke test"},
        "notes": "fixed",
    }
    (ws / "outputs/result.json").write_text(json.dumps(draft_ok), encoding="utf-8")
    rc_ok = target_execution_contract.main(
        ["--check-result", json.dumps({"summary": "qual", "required_metrics": [], "optional_metrics": [], "stop_rules": []})]
    )
    assert rc_ok == 0
    assert (ws / "implementation/.gitignore").is_file()


def test_0o400_hardlinks_allowed_outside_result_json(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("POSIX hardlink permission test runs on remote Linux A100")

    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_bytes(b"hello read-only hardlink")
    os.chmod(src, 0o400)
    os.link(src, dst)

    fd = os.open(dst, os.O_RDONLY)
    try:
        st = os.fstat(fd)
        assert st.st_nlink == 2
        assert target_run_finalizer._read_stable_regular_file(fd, st, result_document=False) == b"hello read-only hardlink"
        with pytest.raises(OwnerConflict, match="target_root_artifact_type_unsupported"):
            target_run_finalizer._read_stable_regular_file(fd, st, result_document=True)
    finally:
        os.close(fd)


def test_qualitative_eval_attempt_key_derivation_and_trailing_zero() -> None:
    doc = {
        "runs": [
            {
                "run_key": "r1",
                "status": "executed",
                "summary": "qualitative + quantitative",
                "implementation_paths": [],
                "evaluations": [
                    {"status": "executed", "summary": "qualitative check passed", "verdict": "sufficient"},
                    {"status": "executed", "metrics": {"AUR": "0.49980"}},
                ],
            }
        ],
        "notes": "done",
    }
    work = formal_entities._declared_work(doc)
    keys = [attempt["attempt_key"] for _, attempt in work if attempt is not None]
    assert keys == ["eval_0", "eval_1"]
    qual = formal_entities._qualitative_evaluations_by_key(json.dumps(doc))
    assert qual[("r1", "eval_0")]["summary"] == "qualitative check passed"

    tokens = target_result_summary._extract_raw_result_metric_tokens(json.dumps(doc))
    assert tokens[("r1", "eval_1")]["AUR"] == "0.49980"


def test_baseline_anchor_scoped_by_target_ref() -> None:
    a1 = baseline_identity.normalize_baseline_declaration(
        None, target_label="t1", target_ref="target_aaa", run_key="r1"
    )
    a2 = baseline_identity.normalize_baseline_declaration(
        None, target_label="t1", target_ref="target_bbb", run_key="r1"
    )
    assert a1["method_key"] == a2["method_key"]
    assert a1["method_version"] != a2["method_version"]


def test_target_outcome_card_agent_technical_blocker() -> None:
    blocker = TechnicalBlocker(
        target_ref="target_1",
        target_run_ref="run_1",
        execution_attempt_ref="att_1",
        execution_fence_ref="fence_1",
        blocker_ref="agent_blocker_1",
        blocker_receipt=SimpleNamespace(
            issuer="research_memory", kind="target_root_completion_manifest_accepted",
            receipt_ref="rc_1", subject_ref="m_1", payload_hash="a" * 64,
        ),
        reason="external API removed",
        recovery_ready=False,
        bundle_decision_required=True,
        origin="agent",
        attempted_work="Checked v1 and v2 endpoints",
        evidence_refs=("ev_1",),
        required_changes=("Switch provider",),
        asset_manifest_ref="m_1",
        asset_manifest_sha256="b" * 64,
    )
    card = project_target_outcome_card(
        None,
        target_ref="target_1",
        label="probe",
        brief_keys=("b1",),
        terminal=blocker,
    )
    assert card["status"] == "technical_blocker"
    assert card["barrier"]["origin"] == "agent"
    assert card["barrier"]["attempted_work"] == "Checked v1 and v2 endpoints"
    assert card["barrier"]["evidence_refs"] == ["ev_1"]
    assert card["barrier"]["required_changes"] == ["Switch provider"]


def test_linked_local_exact_version_drift_detection(tmp_path: Path) -> None:
    import hashlib
    from meta_research.owners.research_memory import _linked_source_matches

    linked_file = tmp_path / "external_data.bin"
    original = b"exact-linked-v1"
    linked_file.write_bytes(original)
    manifest = {
        "kind": "file",
        "entries": [{
            "path": "external_data.bin",
            "size": len(original),
            "sha256": hashlib.sha256(original).hexdigest(),
        }],
    }
    assert _linked_source_matches(manifest, linked_file, verify_bytes=True) is True
    linked_file.write_bytes(b"drifted-linked!")
    assert _linked_source_matches(manifest, linked_file, verify_bytes=True) is False


def test_razor_p0_p1_regression_guards(tmp_path: Path) -> None:
    # #1: explicit paths=[] ALWAYS derives independent no-implementation fingerprint
    # even when fallback_revision_ref/fallback_tree_hash are passed from another Run.
    from meta_research.formal_run_bindings import implementation_binding

    rev, tree = implementation_binding(
        [],
        paths=[],
        run_key="empty-run",
        fallback_revision_ref="target_impl_other",
        fallback_tree_hash="f" * 64,
    )
    assert rev != "target_impl_other" and tree != "f" * 64

    # #2: DFS over many sibling dirs with only ignored entries closes all FDs safely.
    if os.name == "posix":
        root = tmp_path / "many_dirs"
        root.mkdir()
        for i in range(40):
            d = root / f"sub_{i:02d}"
            d.mkdir()
            (d / "__pycache__").mkdir()
            (d / "__pycache__" / "x.pyc").write_bytes(b"x")
        parent_fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            assert target_run_finalizer._workspace_artifact_has_non_ignored_impl(parent_fd, "many_dirs") is False
        finally:
            os.close(parent_fd)

    # #8: explicit null on optional arrays rejected by contract validator.
    null_ret = target_execution_contract.validate_target_result_draft_core({
        "runs": [{"run_key": "r1", "status": "executed", "summary": "ok", "implementation_paths": [], "evaluations": []}],
        "retained_artifacts": None,
        "notes": "n",
    })
    assert any(i.path == "retained_artifacts" for i in null_ret.issues)
    null_bar = target_execution_contract.validate_target_result_draft_core({
        "technical_blocker": {"reason": "r", "attempted_work": "a", "evidence_refs": None, "required_changes": None},
    })
    bar_paths = {i.path for i in null_bar.issues}
    assert "technical_blocker.evidence_refs" in bar_paths
    assert "technical_blocker.required_changes" in bar_paths

    # #9: --check-result does NOT short-circuit protocol check on valid Run 0 when Run 1 lacks run_key.
    bad_multi = {
        "runs": [
            {"run_key": "r0", "status": "executed", "summary": "ok", "implementation_paths": [], "evaluations": [{"status": "executed", "metrics": {}}]},
            {"status": "executed", "summary": "missing run_key", "implementation_paths": [], "evaluations": []},
        ],
        "notes": "multi",
    }
    res_multi = target_execution_contract.validate_target_result_draft_core(
        bad_multi,
        required_metric_keys=("score",),
        optional_metric_keys=(),
        check_metrics_against_protocol=True,
    )
    multi_paths = {i.path or "" for i in res_multi.issues}
    assert any("score" in f.get("missing_metric_keys", ()) for f in res_multi.metric_failures)
    assert any("runs" in p for p in multi_paths)

    # #12: literature record_ref normalization matches mixed-case arXiv IDs identically.
    from meta_research.research_content import _normalize_literature_record_ref
    from meta_research.owners.research_literature import _canonical_paper_id

    assert _normalize_literature_record_ref("arXiv:2501.10001") == _canonical_paper_id("arXiv:2501.10001") == "arxiv:2501.10001"


def test_razor_barrier_invalid_evidence_ref_and_gateway_output_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_target_root_finalizer import (
        _CurrentBindingBundleSkill,
        _EvidenceReader,
        _root_finalizer_fixture,
    )

    orig_target_plan = _CurrentBindingBundleSkill._target_plan

    def _qual_plan(self, request):
        doc = orig_target_plan(self, request)
        for cand in doc["initial_strategy_update"]["candidates"]:
            cand["measurement_contract"]["result_schema"] = {"type": "object"}
            cand["measurement_contract"]["protocol_version"]["required_metrics"] = []
            cand["measurement_contract"]["protocol_version"]["optional_metrics"] = []
        return doc

    with monkeypatch.context() as mp:
        mp.setattr(_CurrentBindingBundleSkill, "_target_plan", _qual_plan)

        # #7: Barrier with nonexistent evidence_ref -> single formal rejection preserving workspace files.
        rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "bad-ev")
        try:
            (ws / "outputs/analysis").mkdir(parents=True, exist_ok=True)
            diag = ws / "outputs/analysis/diag.md"
            diag.write_text("diag\n", encoding="utf-8")
            (ws / "outputs/result.json").write_text(json.dumps({
                "technical_blocker": {
                    "reason": "broken",
                    "attempted_work": "probed",
                    "evidence_refs": ["dataset_doesnotexist999"],
                    "artifact_paths": ["outputs/analysis/diag.md"],
                },
            }), encoding="utf-8")
            fin = target_run_finalizer.TargetRunFinalizer(
                lifecycle=lc,
                memory=mem,
                workspace_resolver=rt.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev),
                measurement_authority=rt.owners.research_graph,
                graph_authority=rt.owners.research_graph,
            ).finalize(handle=handle, evidence=ev)
            assert fin.status == "revision_required"
            assert fin.pending_code == "reference.invalid"
            assert diag.is_file()
        finally:
            rt.close()

        # #3 & #4: Gateway _formal_results_read pops target_commit_artifacts & strips binding/hash noise.
        from meta_research.semantic_owner_gateway import _formal_results_read

        class _FakeGraph:
            def query_target_result_handoff(self, target_ref, *, quest_ref):
                return {
                    "items": [{
                        "variant_run_ref": "vr_1",
                        "run_artifacts": [{
                            "role": "data_asset",
                            "version_ref": "asset_version_1",
                            "selection_path": "a.csv",
                            "content_hash": "a" * 64,
                            "manifest_hash": "b" * 64,
                            "asset_binding": {"version_ref": "asset_version_1"},
                            "selection": {"path": "a.csv", "asset_binding": {"content_hash": "a" * 64}},
                        }],
                    }],
                    "target_commit_artifacts": [{
                        "role": "analysis_asset",
                        "version_ref": "asset_version_2",
                        "content_hash": "c" * 64,
                    }],
                    "resource_candidates": {
                        "manifest_receipt": {"payload_hash": "d" * 64},
                        "dataset_candidates": [{
                            "candidate_id": "D1",
                            "path": "a.csv",
                            "asset_binding": {"version_ref": "asset_version_1", "content_hash": "a" * 64},
                            "selection": {"path": "a.csv", "asset_binding": {"content_hash": "a" * 64}},
                        }],
                        "environment_candidates": [],
                        "literature_candidates": [],
                    },
                }

        import meta_research.semantic_owner_gateway as gw
        orig_rq = gw._reading_quest
        mp.setattr(gw, "_reading_quest", lambda *_a, **_kw: "quest_1")
        try:
            out = _formal_results_read(_FakeGraph(), None, SimpleNamespace(), {"target_ref": "t_1"})
        finally:
            mp.setattr(gw, "_reading_quest", orig_rq)
        assert "target_commit_artifacts" not in out
        assert "manifest_receipt" not in out["resource_candidates"]
        serialized = json.dumps(out)
        assert "asset_binding" not in serialized
        assert "content_hash" not in serialized
        assert "manifest_hash" not in serialized
        assert len(out["artifacts"]) == 2
