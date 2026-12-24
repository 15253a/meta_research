"""Strict TDD behavioral tests for r9 Ticket #12b-1:
Web read-only projections (started_at, authoritative 4+2 distribution & bundle_summary,
pending_quest_completion decoupled from completed + 5 objective phase states,
current Quest Goal background, and general-research backend display labels).
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import time

from sqlalchemy import text

from meta_research import research_overview, runtime_status
from meta_research.bundle_protocol import (
    BundleEscalation,
    BundleReport,
    BundleBriefReport,
)
from meta_research.owners.common import canonical_hash
from meta_research.runtime_status import RuntimeStatusReader, project_worker_health
from test_public_human_collaboration_web import (
    _authenticated_client,
    _confirm_direct_quest,
    _runtime,
)
from test_public_plan_stage import (
    _DeterministicIdeaSkill,
    _DeterministicPlanSkill,
    _confirm_direct_quest as _stage_confirm_direct_quest,
    _runtime as _stage_runtime,
)
from test_public_quest_completion import _accepted_candidate, _completion_runtime
from test_target_root_finalizer import _root_finalizer_fixture


def _assert_iso_timestamp(value: object) -> None:
    assert isinstance(value, str) and value, f"expected non-empty ISO timestamp, got {value!r}"
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None


def _scan_narrowed_backend_labels(mapping: dict[str, object]) -> list[str]:
    """Mechanical label scanner for ML/experiment-narrowed phrases in backend display maps."""
    forbidden = (
        "实验与证据",
        "验证计划",
        "实验任务",
        "实验产物",
        "实验派单",
        "实验汇总",
    )
    hits: list[str] = []
    for key, val in mapping.items():
        texts = val if isinstance(val, (tuple, list)) else (val,)
        for item in texts:
            if not isinstance(item, str):
                continue
            for bad in forbidden:
                if bad in item:
                    hits.append(f"{key}:{bad}")
    return hits


def test_regular_stage_and_target_tasks_expose_started_at(tmp_path: Path) -> None:
    """Non-DeepFetch regular active stage & target tasks must expose authoritative started_at."""
    # 1. Pending stage (run is None) must NOT fabricate a started_at.
    runtime = _stage_runtime(
        tmp_path / "stage-started-at",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_DeterministicPlanSkill(no_gap=False),
    )
    try:
        quest = _stage_confirm_direct_quest(runtime)
        reader = RuntimeStatusReader(runtime._database)
        pending_status = reader.query()
        assert pending_status["current_task"] is not None
        assert pending_status["current_task"]["kind"] == "stage"
        assert pending_status["current_task"]["run_ref"] is None
        assert "started_at" in pending_status["current_task"]
        assert pending_status["current_task"]["started_at"] is None

        # 2. Regular active stage run exposes started_at from ar_stage_runs.created_at.
        # Tick idea_stage twice: first issues StageRunRequest, second admits ar_stage_runs.
        assert runtime.idea_stage.process_once()
        assert runtime.idea_stage.process_once()
        stage_status = reader.query()
        assert stage_status["state"] == "running"
        assert stage_status["current_task"]["kind"] == "stage"
        assert stage_status["current_task"]["run_ref"] is not None
        _assert_iso_timestamp(stage_status["current_task"].get("started_at"))
    finally:
        runtime.close()

    # 3. Regular active Target run exposes started_at from ar_target_root_lifecycles.created_at.
    t_runtime, _lifecycle, _memory, _authority, handle, _workspace, _evidence = (
        _root_finalizer_fixture(tmp_path / "target-started-at")
    )
    try:
        t_status = RuntimeStatusReader(t_runtime._database).query()
        assert t_status["state"] == "running"
        assert t_status["current_task"]["kind"] == "target"
        assert t_status["current_task"]["target_ref"] == handle.target_ref
        _assert_iso_timestamp(t_status["current_task"].get("started_at"))
    finally:
        t_runtime.close()


def test_runtime_status_and_overview_share_4plus2_distribution_and_escalation(
    tmp_path: Path,
) -> None:
    """RuntimeStatusReader and ResearchOverviewReader project identical 4+2 counts and escalation."""
    runtime, _lifecycle, _memory, _authority, handle, _workspace, _evidence = (
        _root_finalizer_fixture(tmp_path / "bundle-4plus2")
    )
    try:
        with runtime._database.read() as c:
            fg = c.execute(
                text(
                    "SELECT quest_ref, cycle_ref, question_ref, stage, epoch "
                    "FROM ae_foreground_heads LIMIT 1"
                )
            ).mappings().first()
            assert fg is not None
            quest_ref = str(fg["quest_ref"])
            cycle_ref = str(fg["cycle_ref"])
            graph = c.execute(
                text(
                    "SELECT graph_ref, request_ref, formal_plan_ref "
                    "FROM rg_target_graphs WHERE quest_ref=:q AND cycle_ref=:c LIMIT 1"
                ),
                {"q": quest_ref, "c": cycle_ref},
            ).mappings().first()
            assert graph is not None
            graph_ref = str(graph["graph_ref"])
            existing_target = c.execute(
                text("SELECT * FROM rg_targets WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).mappings().first()
            assert existing_target is not None

        # Existing handle.target_ref is currently 'running' via ar_target_root_lifecycles.
        # Add 5 more sibling targets in the same TargetGraph covering all remaining 4+2 states:
        #   t_committed -> committed
        #   t_sem       -> semantic_barrier
        #   t_tech      -> technical_blocker
        #   t_cancel    -> cancelled (UnlaunchedTargetCancellation handoff)
        #   t_pending   -> pending
        now = time.time()
        with runtime._database.write() as c:
            cols = [r[1] for r in c.exec_driver_sql("PRAGMA table_info(rg_targets)").all()]
            base_row = dict(existing_target)

            def _insert_target(tref: str, tkey: str, ordinal: int) -> None:
                row = dict(base_row)
                row["target_ref"] = tref
                row["target_key"] = tkey
                if "ordinal" in row:
                    row["ordinal"] = ordinal
                if "spec_hash" in row:
                    row["spec_hash"] = canonical_hash({"tref": tref})
                if "receipt_ref" in row:
                    row["receipt_ref"] = f"rcpt_{tref}"
                if "receipt_hash" in row:
                    row["receipt_hash"] = canonical_hash({"rcpt": tref})
                col_list = ", ".join(cols)
                val_list = ", ".join(f":{col}" for col in cols)
                c.execute(text(f"INSERT INTO rg_targets ({col_list}) VALUES ({val_list})"), row)

            _insert_target("target_t12b1_committed", "committed-item", 2)
            _insert_target("target_t12b1_sem", "semantic-barrier-item", 3)
            _insert_target("target_t12b1_tech", "technical-blocker-item", 4)
            _insert_target("target_t12b1_cancel", "cancelled-item", 5)
            _insert_target("target_t12b1_pending", "pending-item", 6)

            # 1. committed in rg_target_commits
            tc_cols = [r[1] for r in c.exec_driver_sql("PRAGMA table_info(rg_target_commits)").all()]
            tc_vals = {
                "commit_ref": "target_commit_t12b1_1",
                "target_ref": "target_t12b1_committed",
                "target_run_ref": "target_run_t12b1_1",
                "graph_ref": graph_ref,
                "quest_ref": quest_ref,
                "cycle_ref": cycle_ref,
                "question_ref": str(fg["question_ref"]),
                "formal_plan_ref": str(graph["formal_plan_ref"]),
                "target_spec_hash": canonical_hash({"tref": "target_t12b1_committed"}),
                "closure_json": json.dumps({"root_measurement": {"formal_entities": []}}),
                "closure_hash": "b" * 64,
                "receipt_ref": "rcpt_tc_t12b1_1",
                "receipt_hash": "c" * 64,
                "committed_at": now,
                "created_at": now,
                "accepted_at": now,
            }
            used_tc_cols = [col for col in tc_cols if col in tc_vals]
            c.execute(
                text(
                    f"INSERT INTO rg_target_commits ({', '.join(used_tc_cols)}) "
                    f"VALUES ({', '.join(':' + col for col in used_tc_cols)})"
                ),
                {col: tc_vals[col] for col in used_tc_cols},
            )

            # 2-4. handoff manifests for semantic_barrier, technical_blocker, cancelled
            hm_cols = [
                r[1]
                for r in c.exec_driver_sql("PRAGMA table_info(ar_target_handoff_manifests)").all()
            ]

            def _insert_handoff(
                mref: str,
                tref: str,
                terminal_payload: dict[str, object],
                sem_fact_ref: str | None = None,
            ) -> None:
                ho_json = json.dumps({"target_ref": tref, "terminal": terminal_payload})
                vals = {
                    "manifest_ref": mref,
                    "target_ref": tref,
                    "target_run_ref": f"run_{tref}",
                    "launch_ref": None,
                    "root_session_ref": f"rs_{tref}",
                    "target_attempt_ref": f"att_{tref}",
                    "target_fence_ref": f"fence_{tref}",
                    "handoff_json": ho_json,
                    "handoff_hash": canonical_hash(ho_json),
                    "semantic_barrier_fact_ref": sem_fact_ref,
                    "receipt_ref": f"rcpt_{mref}",
                    "receipt_hash": canonical_hash({"mref": mref}),
                    "created_at": now,
                    "recorded_at": now,
                    "published_at": now,
                }
                used = [col for col in hm_cols if col in vals]
                c.execute(
                    text(
                        f"INSERT INTO ar_target_handoff_manifests ({', '.join(used)}) "
                        f"VALUES ({', '.join(':' + col for col in used)})"
                    ),
                    {col: vals[col] for col in used},
                )

            _insert_handoff(
                "handoff_t12b1_sem",
                "target_t12b1_sem",
                {
                    "kind": "SemanticBarrier",
                    "origin": "agent",
                    "reason": "Source archive lacks required split labels.",
                    "route_dispositions": [],
                },
                sem_fact_ref="sem_fact_t12b1_1",
            )
            _insert_handoff(
                "handoff_t12b1_tech",
                "target_t12b1_tech",
                {
                    "kind": "TechnicalBlocker",
                    "origin": "system",
                    "blocker_ref": "blk_t12b1_1",
                    "reason": "Local tool crashed after bounded retries.",
                },
            )
            _insert_handoff(
                "handoff_t12b1_cancel",
                "target_t12b1_cancel",
                {
                    "kind": "UnlaunchedTargetCancellation",
                    "barrier_kind": "authorization_declined",
                    "origin": "system",
                    "reason": "Human declined high-risk step.",
                },
            )

        expected_counts = {
            "committed": 1,
            "semantic_barrier": 1,
            "technical_blocker": 1,
            "cancelled": 1,
            "running": 1,
            "pending": 1,
        }

        status_payload = RuntimeStatusReader(runtime._database).query()
        status_bundle = status_payload.get("bundle_summary")
        assert isinstance(status_bundle, dict), f"missing bundle_summary on runtime status: {status_payload.keys()}"
        assert status_bundle["counts"] == expected_counts
        assert status_bundle["total"] == 6
        assert "completion_rate" not in status_bundle
        assert "progress_pct" not in status_bundle

        overview_reader = research_overview.ResearchOverviewReader(
            runtime.owners.research_graph,
            runtime.owners.advancement_engine,
            runtime.owners.research_memory,
            runtime.owners.agent_runtime,
        )
        overview_payload = overview_reader.query(quest_ref)
        cycle_item = next(c for c in overview_payload["cycles"] if c["cycle_ref"] == cycle_ref)
        ov_bundle = cycle_item.get("bundle_summary")
        assert isinstance(ov_bundle, dict), f"missing bundle_summary on overview cycle: {cycle_item.keys()}"
        assert ov_bundle["counts"] == expected_counts
        assert ov_bundle["total"] == 6
        assert "completion_rate" not in ov_bundle
        assert "progress_pct" not in ov_bundle

        # Every target in overview cycle must strictly use the canonical 4+2 status taxonomy.
        canonical_4plus2 = set(expected_counts.keys())
        seen_statuses = {t["status"] for t in cycle_item["targets"]}
        assert seen_statuses == canonical_4plus2
        assert not (seen_statuses & {"blocked", "failed", "fenced", "completed", "admitted", "replan_required"})

        # Now test escalation extraction on bundle_summary (neutral, NEVER classified as failure)
        esc_report = BundleReport(
            disposition="close_bundle",
            stage_request_ref=str(graph["request_ref"]),
            formal_plan_ref=str(graph["formal_plan_ref"]),
            accepted_target_commit_refs=("target_commit_t12b1_1",),
            accepted_evaluation_attempt_refs=(),
            metric_result_refs=(),
            execution_attempt_refs=(),
            execution_fence_refs=(),
            checkpoint_artifact_refs=(),
            realized_experiment_keys=(),
            remaining_experiment_keys=(),
            brief_reports=(BundleBriefReport(brief_key="b1", execution="partial", note="Split missing"),),
            notes="Closing bundle with escalation for upstream plan adjustment.",
            escalation=BundleEscalation(
                kind="scope_adjustment",
                reason="Primary split unavailable in archive.",
                details="Consider switching to secondary benchmark or requesting new data.",
            ),
        )
        # Verify pure read helper extracts escalation cleanly without marking failure.
        bundle_summary_with_esc = research_overview._extract_cycle_bundle_summary(
            cycle_item["targets"],
            [
                {
                    "stage": "bundle",
                    "status": "report_accepted",
                    "epoch": 1,
                    "source": {},
                    "content": asdict(esc_report),
                    "reason": None,
                }
            ],
        )
        assert bundle_summary_with_esc["counts"] == expected_counts
        assert bundle_summary_with_esc["report_accepted"] is True
        assert bundle_summary_with_esc["escalation"] == {
            "kind": "scope_adjustment",
            "reason": "Primary split unavailable in archive.",
            "details": "Consider switching to secondary benchmark or requesting new data.",
        }
        assert "failed" not in str(bundle_summary_with_esc.get("status", "")).lower()
    finally:
        runtime.close()


def test_pending_quest_completion_never_completed_and_five_objective_phases_distinct(
    tmp_path: Path,
) -> None:
    """When pending_quest_completion is active (even after complete_reasoning_run),
    state MUST NOT be 'completed', and all 5 objective phases are cleanly distinguished.
    """
    runtime = _completion_runtime(tmp_path / "five-phases")
    try:
        quest, _accepted, _decision, _binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])

        # Drive reasoning_stage.process_once() so complete_reasoning_run sets ar_stage_runs.status='completed'
        # while ae_foreground_heads.status stays 'active' awaiting human confirmation.
        for _ in range(5):
            runtime.reasoning_stage.process_once()
            runtime.quest_completion.process_once()
            if runtime.owners.human_collaboration.query_current_quest_completion() is not None:
                break

        with runtime._database.read() as c:
            run_row = c.execute(
                text("SELECT status FROM ar_stage_runs WHERE stage='reasoning' ORDER BY created_at DESC LIMIT 1")
            ).mappings().first()
            assert run_row is not None
            assert run_row["status"] == "completed", "precondition: reasoning run itself completed"

        reader = RuntimeStatusReader(runtime._database)
        # Phase 4: 待人类确认结题 (pending_quest_completion active, reasoning run completed, human NOT yet confirmed)
        awaiting_confirm = reader.query()
        assert awaiting_confirm["pending_quest_completion"] is not None
        assert awaiting_confirm["state"] != "completed", (
            "pending_quest_completion MUST NEVER report top-level state='completed'"
        )
        assert awaiting_confirm["state"] == "awaiting_quest_completion"
        assert awaiting_confirm["phase"] == "awaiting_quest_completion"

        # Worker health with stopped reasoning_stage_worker must NOT clobber awaiting_quest_completion into failed.
        project_worker_health(
            awaiting_confirm,
            {"status": "unavailable", "checks": [{"name": "reasoning_stage_worker", "status": "unavailable"}]},
        )
        assert awaiting_confirm["state"] == "awaiting_quest_completion"

        # Phase 5: 已完成 (only after human confirms and Quest actually ends)
        card = runtime.owners.human_collaboration.query_current_quest_completion()
        assert card is not None
        preview = runtime.owners.human_collaboration.preview_quest_completion(
            str(card["context_ref"]), idempotency_key="t12b1-preview"
        )
        runtime.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview["ref"]),
            preview_hash=str(preview["hash"]),
            decision="confirmed",
            idempotency_key="t12b1-confirm",
        )
        for _ in range(5):
            runtime.quest_completion.process_once()
        completed_status = reader.query()
        assert completed_status["state"] == "completed"
        assert completed_status["phase"] == "completed"
    finally:
        runtime.close()

    # Verify Phases 1, 2, 3 distinctly on a real SQLite Target/Bundle runtime:
    #   Phase 1: running (active target)
    #   Phase 2: awaiting_bundle_synthesis (all dispatched targets settled, no BundleReport yet)
    #   Phase 3: awaiting_reasoning (BundleReport accepted OR foreground moved to reasoning pending run)
    rt2, _lc2, _mem2, _auth2, handle2, _ws2, _ev2 = _root_finalizer_fixture(tmp_path / "phases-123")
    try:
        reader2 = RuntimeStatusReader(rt2._database)
        # Phase 1: 运行中
        phase1 = reader2.query()
        assert phase1["state"] == "running"
        assert phase1["phase"] == "running"

        # Settle the only target to cancelled (no running/pending targets remain, no BundleReport yet)
        with rt2._database.write() as c:
            c.execute(
                text(
                    "UPDATE ar_target_root_lifecycles "
                    "SET status='cancelled', cancel_ref='cancel_t12b1_1', "
                    "cancel_requested_at=100.0, cancelled_at=101.0 "
                    "WHERE target_ref=:t"
                ),
                {"t": handle2.target_ref},
            )
            c.execute(
                text(
                    "UPDATE ar_target_frontier_entries "
                    "SET state='terminal', terminal_fact_ref='cancel_t12b1_1' "
                    "WHERE target_ref=:t"
                ),
                {"t": handle2.target_ref},
            )
        # Phase 2: 等 Bundle 汇总 (even while ar_stage_runs.status remains 'running'!)
        phase2 = reader2.query()
        assert phase2["state"] == "awaiting_bundle_synthesis"
        assert phase2["phase"] == "awaiting_bundle_synthesis"
        assert phase2["bundle_summary"] is not None
        assert phase2["bundle_summary"]["counts"]["cancelled"] == 1
        assert phase2["bundle_summary"]["counts"]["running"] == 0
        assert phase2["bundle_summary"]["counts"]["pending"] == 0

        # Phase 3: 待 Reasoning (foreground enters reasoning before run starts)
        with rt2._database.write() as c:
            c.execute(
                text("UPDATE ae_foreground_heads SET stage='reasoning', epoch=epoch+1")
            )
        phase3 = reader2.query()
        assert phase3["state"] == "awaiting_reasoning"
        assert phase3["phase"] == "awaiting_reasoning"

        # Also verify mid-cycle non-quest stage run completed (e.g. idea run completed while
        # foreground is still active) NEVER reports top-level state='completed'.
        rt3 = _stage_runtime(
            tmp_path / "mid-cycle-idea-done",
            idea_skill=_DeterministicIdeaSkill(),
            plan_skill=_DeterministicPlanSkill(no_gap=False),
        )
        try:
            _stage_confirm_direct_quest(rt3)
            assert rt3.idea_stage.process_once()
            assert rt3.idea_stage.process_once()
            with rt3._database.write() as c:
                c.execute(
                    text(
                        "UPDATE ar_stage_runs "
                        "SET status='completed', completion_receipt_ref='rcpt_idea_done', "
                        "completion_receipt_hash=:h, outcome_ref='idea_set_done' "
                        "WHERE stage='idea'"
                    ),
                    {"h": "e" * 64},
                )
            mid_cycle = RuntimeStatusReader(rt3._database).query()
            assert mid_cycle["state"] != "completed"
        finally:
            rt3.close()
    finally:
        rt2.close()


def test_current_quest_goal_projection_exposes_background_for_initial_evolved_and_empty(
    tmp_path: Path,
) -> None:
    """_query_current_quest_goal and /api/v1/snapshot expose current effective Goal background."""
    from test_guidance_scope_alignment import _confirm_guidance
    from test_human_guidance_providers import _tool
    from test_target_root_finalizer import (
        _admit_independent_target_root,
        _current_bundle_runtime,
    )

    # 1. Unbound quest -> background is None; initial direct quest -> initial background exposed.
    runtime = _runtime(tmp_path / "goal-bg-initial")
    client, _ = _authenticated_client(runtime)
    try:
        unbound = runtime.projection.query_snapshot()["research_space"]["current_quest"]
        assert "background" in unbound
        assert unbound["background"] is None

        _confirm_direct_quest(runtime)
        snap1 = client.get("/api/v1/snapshot").json()
        cq1 = snap1["research_space"]["current_quest"]
        assert cq1["status"] == "ready"
        assert cq1["background"] == "Start with public literature."
    finally:
        client.close()
        runtime.close()

    # 2. Evolved non-empty background and intentionally cleared empty background ("")
    rt2 = _current_bundle_runtime(tmp_path / "goal-bg-evolve")
    rt2.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(rt2)
        launch = rt2.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        rt2.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-t12b1-goal-bg",
        )
        quest_ref = launch.quest_ref
        initial = rt2.owners.research_graph.query_current_quest_goal_revision(quest_ref)
        assert initial is not None
        init_rev = str(initial["goal_revision_ref"])
        _confirm_guidance(
            rt2,
            quest_ref,
            {"kind": "quest", "quest_ref": quest_ref},
            strength=5,
            text="Refine goal background then clear it.",
        )

        adapter = rt2.harnesses._adapters["codex"]
        invoke = adapter.invoke
        observed: dict[str, object] = {}

        from test_harness_target_root_recovery import _signed_fixture_receipt

        def _exercise_turn1(invocation):
            if invocation.root_kind != "target" or "ev1_ref" in observed:
                return invoke(invocation)
            token = invocation.mcp_token
            (delivery,) = _tool(rt2, token, "human_guidance.read")["deliveries"]
            ev1 = _tool(
                rt2,
                token,
                "research_graph.quest_goal.evolve",
                effect_id="t12b1-ev-bg-1",
                decision={
                    "expected_revision": init_rev,
                    "cause": {"kind": "human_guidance", "delivery_ref": delivery["delivery_ref"]},
                    "replacement": {
                        "goal": "Goal v1",
                        "completion_criteria": "Criteria v1",
                        "background": "Updated background after phase-1 review.",
                    },
                    "criteria_review": "Criteria remain valid.",
                    "judgment": "Set updated background.",
                    "following_direction": "Proceed with v1.",
                },
            )
            observed["ev1_ref"] = ev1["goal_revision_ref"]
            observed["delivery_ref"] = delivery["delivery_ref"]
            observed["snap_updated"] = rt2.projection.query_snapshot()["research_space"]["current_quest"]
            result = invoke(invocation)
            _signed_fixture_receipt(
                rt2.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return result

        def _exercise_turn2(invocation):
            if invocation.root_kind != "target" or "snap_cleared" in observed:
                return invoke(invocation)
            token = invocation.mcp_token
            (delivery,) = _tool(rt2, token, "human_guidance.read")["deliveries"]
            _tool(
                rt2,
                token,
                "research_graph.quest_goal.evolve",
                effect_id="t12b1-ev-bg-2",
                decision={
                    "expected_revision": observed["ev1_ref"],
                    "cause": {"kind": "human_guidance", "delivery_ref": delivery["delivery_ref"]},
                    "replacement": {
                        "goal": "Goal v2",
                        "completion_criteria": "Criteria v2",
                        "background": "",
                    },
                    "criteria_review": "Criteria unchanged.",
                    "judgment": "Cleared redundant background.",
                    "following_direction": "Proceed with v2.",
                },
            )
            observed["snap_cleared"] = rt2.projection.query_snapshot()["research_space"]["current_quest"]
            result = invoke(invocation)
            _signed_fixture_receipt(
                rt2.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref,
                invocation.owner_invocation_hash,
                prompt=invocation.prompt,
                returncode=0,
            )
            return result

        try:
            adapter.invoke = _exercise_turn1
            res1 = rt2.harnesses.run_or_resume_target_root(
                admission.run.request_ref,
                prompt="Exercise Goal background update turn 1.",
                mcp_base_url="http://127.0.0.1:8999",
            )
            assert res1.status == "executed"

            adapter.invoke = _exercise_turn2
            res2 = rt2.harnesses.run_or_resume_target_root(
                admission.run.request_ref,
                prompt="Exercise Goal background clear turn 2.",
                mcp_base_url="http://127.0.0.1:8999",
            )
            assert res2.status == "executed"
        finally:
            adapter.invoke = invoke

        assert observed.get("snap_updated"), "precondition: turn 1 must capture updated snapshot"
        assert observed.get("snap_cleared"), "precondition: turn 2 must capture cleared snapshot"
        assert observed["snap_updated"]["background"] == "Updated background after phase-1 review."
        assert observed["snap_cleared"]["background"] == ""
    finally:
        rt2.close()


def test_backend_display_labels_are_general_research_with_scanner_negative_self_check() -> None:
    """Backend display labels must avoid ML/experiment-narrowed wording and retired transition labels."""
    # Negative self-check: prove the scanner itself catches narrowed dirty samples.
    dirty_hits = _scan_narrowed_backend_labels(
        {
            "bundle": "实验与证据",
            "plan": "验证计划",
            "target_run_worker": "实验任务执行器",
            "storage": ("实验产物入库存储暂不可用", "ok"),
        }
    )
    assert len(dirty_hits) == 4, f"scanner failed negative self-check: {dirty_hits}"

    # Actual production backend label maps must be clean.
    assert _scan_narrowed_backend_labels(runtime_status.STAGES) == []
    assert _scan_narrowed_backend_labels(runtime_status._CHECK_COMPONENT_LABELS) == []
    assert _scan_narrowed_backend_labels(runtime_status._HEALTH_REASON_MAP) == []
    assert _scan_narrowed_backend_labels(runtime_status._REJECTION_CODE_LABELS) == []
    assert "replan_required" not in research_overview._TRANSITION_KIND_LABELS


def test_bundle_stage_snapshot_exposes_homomorphic_canonical_status_and_bundle_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bundle_stage.query_current() and /api/v1/snapshot expose homomorphic 4+2 canonical_status & bundle_summary."""
    from test_target_root_finalizer import (
        _admit_independent_target_root,
        _current_bundle_runtime,
    )

    # 1. Cancelled target: legacy target["status"] stays "running" while canonical_status == "cancelled"
    #    and bundle_summary matches RuntimeStatusReader + ResearchOverviewReader identically.
    rt_cancel = _current_bundle_runtime(tmp_path / "bundle-snapshot-cancelled")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(rt_cancel)
        launch = rt_cancel.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        rt_cancel.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-t12b1-cancel-homomorphic",
        )
        rt_cancel.target_root_lifecycle.request_cancel(
            target.target_ref, "Cancelled for homomorphic snapshot projection check."
        )
        monkeypatch.setattr(
            rt_cancel.owners.agent_runtime.harness_runs._target_provider_ceiling_receipt_verifier,
            "verify_signed_transport_receipt",
            lambda *a, **kw: {"termination_reason": "completed"},
        )
        assert rt_cancel.harnesses.cancel_target_root(admission.run.request_ref)
        rt_cancel.target_root_lifecycle.mark_cancelled(target_ref=target.target_ref)

        current = rt_cancel.bundle_stage.query_current()
        snapshot = rt_cancel.projection.query_snapshot()
        assert snapshot["bundle_stage"] == current

        row = next(
            item
            for item in current["target_graph"]["targets"]
            if item["target_ref"] == target.target_ref
        )
        assert row["status"] == "running"  # Existing legacy status preserved
        assert row.get("canonical_status") == "cancelled"

        expected_counts = {
            "committed": 0,
            "semantic_barrier": 0,
            "technical_blocker": 0,
            "cancelled": 1,
            "running": 0,
            "pending": 0,
        }
        assert isinstance(current.get("bundle_summary"), dict)
        assert current["bundle_summary"]["counts"] == expected_counts
        assert current["bundle_summary"]["total"] == 1

        rt_status = RuntimeStatusReader(rt_cancel._database).query()
        assert rt_status["bundle_summary"]["counts"] == expected_counts
    finally:
        rt_cancel.close()

    # 2. SemanticBarrier handoff on admitted target: canonical_status == "semantic_barrier"
    #    and bundle_summary matches RuntimeStatusReader + ResearchOverviewReader identically.
    rt_sem = _current_bundle_runtime(tmp_path / "bundle-snapshot-sem-barrier")
    try:
        target, candidate, formal_plan, _admission, handle = _admit_independent_target_root(rt_sem)
        launch = rt_sem.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        rt_sem.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref,
            handle=handle,
            candidate=candidate,
            formal_plan=formal_plan,
            idempotency_key="activate-t12b1-sem-homomorphic",
        )
        now = time.time()
        with rt_sem._database.write() as c:
            hm_cols = [
                r[1]
                for r in c.exec_driver_sql("PRAGMA table_info(ar_target_handoff_manifests)").all()
            ]
            ho_json = json.dumps(
                {
                    "target_ref": target.target_ref,
                    "terminal": {
                        "kind": "SemanticBarrier",
                        "origin": "agent",
                        "reason": "Source corpus lacks required stratification labels.",
                        "route_dispositions": [],
                    },
                }
            )
            vals = {
                "manifest_ref": "handoff_t12b1_homomorphic_sem",
                "target_ref": target.target_ref,
                "target_run_ref": handle.target_run_ref,
                "launch_ref": launch.launch_ref,
                "root_session_ref": handle.root_session_ref,
                "target_attempt_ref": handle.execution_attempt_ref,
                "target_fence_ref": handle.execution_fence_ref,
                "handoff_json": ho_json,
                "handoff_hash": canonical_hash(ho_json),
                "semantic_barrier_fact_ref": "sem_fact_t12b1_homomorphic",
                "receipt_ref": "rcpt_t12b1_homomorphic_sem",
                "receipt_hash": canonical_hash({"mref": "handoff_t12b1_homomorphic_sem"}),
                "created_at": now,
                "recorded_at": now,
                "published_at": now,
            }
            used = [col for col in hm_cols if col in vals]
            c.execute(
                text(
                    f"INSERT INTO ar_target_handoff_manifests ({', '.join(used)}) "
                    f"VALUES ({', '.join(':' + col for col in used)})"
                ),
                {col: vals[col] for col in used},
            )

        current = rt_sem.bundle_stage.query_current()
        row = next(
            item
            for item in current["target_graph"]["targets"]
            if item["target_ref"] == target.target_ref
        )
        assert row.get("canonical_status") == "semantic_barrier"
        expected_sem_counts = {
            "committed": 0,
            "semantic_barrier": 1,
            "technical_blocker": 0,
            "cancelled": 0,
            "running": 0,
            "pending": 0,
        }
        assert current["bundle_summary"]["counts"] == expected_sem_counts
        assert RuntimeStatusReader(rt_sem._database).query()["bundle_summary"]["counts"] == expected_sem_counts

        overview_reader = research_overview.ResearchOverviewReader(
            rt_sem.owners.research_graph,
            rt_sem.owners.advancement_engine,
            rt_sem.owners.research_memory,
            rt_sem.owners.agent_runtime,
        )
        overview = overview_reader.query(launch.quest_ref)
        cycle_item = next(
            c for c in overview["cycles"] if c["cycle_ref"] == current["eligibility"]["cycle_ref"]
        )
        assert cycle_item["bundle_summary"]["counts"] == expected_sem_counts
    finally:
        rt_sem.close()

