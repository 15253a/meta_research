"""L1 TDD regression tests for Meta Research r9 Ticket #12a-2 (Recorder).

Covers:
1. Privacy double-hole plugging (visible_to_agents=1 + M1/M2 + logical filename, zero host path),
   SQL-level quest_ref scoping (no full-table scan), and visibility toggle refresh.
2. Unified TargetOutcomeCard 4+2 projection (committed/semantic_barrier/technical_blocker/cancelled/
   pending/running), "target:" prefixed rg_goal_work_intents (only do_not_start without handoff is
   cancelled; stop without handoff is never cancelled), and ReaderRef isolation to recorder_sources.read.
3. Frozen scan cut for ALL nodes (Target, Plan, Bundle, Reasoning — zero post-scan time travel),
   3-block PlanDocument, Bundle brief_reports/notes/escalation (real {kind, reason, details},
   escalation != null never treated as failure), 6-field ScientificOutcome, zero KeyError,
   and elimination of broad silent exception swallowing.
4. Honest compaction preserving multi-evaluations (verdict/summary) and qualitative metrics: {}.
5. Hashless 5-field model output (behind-the-gate source_hash), recorder_sources.read 16/64 KiB
   without source_hash/offset_unit, is_latest_epoch default False, gap source alignment,
   unified sentence guidance without resume repeat prefix.
6. Deterministic empty-stage skip before model call: all-empty batch writes zero fake native
   session ID and consumes zero session_call_count; mixed-batch failure merges settled empty
   stages into error.summaries so TimelineSummaryStore.publish passes full coverage without
   triggering a 30s infinite defer loop (including after crash recovery).
7. skills/research-recorder/SKILL.md D21 contract alignment.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import json
from pathlib import Path
import re
import sqlite3
import subprocess

import pytest
from sqlalchemy import event, text

from meta_research.bundle_protocol import (
    BundleBriefReport,
    BundleEscalation,
    BundleReport,
    GoalWorkDisposition,
    ReceiptProof,
    RouteDisposition,
    SemanticBarrier,
    TechnicalBlocker,
    UnlaunchedTargetCancellation,
    projection_plain_value,
)
from meta_research.bundle_skill import _escalation_schema
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.quest_drafting import CODEX_DRAFTING_LOCKED_VERSION, DraftingUnavailable
from meta_research.recorder_sources import READ_SOURCE, RecorderChannels
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.timeline_summaries import (
    TimelineSummaryService,
    TimelineSummaryStore,
)
from meta_research.timeline_summary_provider import (
    CodexTimelineSummaryAdapter,
    TimelineSummaryBatchError,
    _attach_bounded_research_facts,
    _shrink_target_fact,
)
from meta_research.timeline_summary_sources import TimelineSummarySourceReader
from test_public_plan_stage import (
    _DeterministicIdeaSkill,
    _DeterministicPlanSkill,
    _confirm_direct_quest,
    _finish_idea_stage,
    _runtime,
)
from test_timeline_quest_history_web import _quest as _create_named_quest


def _walk_reader_ops(value, found: list[tuple[str, dict]] | None = None) -> list[tuple[str, dict]]:
    if found is None:
        found = []
    if isinstance(value, dict):
        op = value.get("operation_id")
        if isinstance(op, str):
            found.append((op, value))
        for item in value.values():
            _walk_reader_ops(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_reader_ops(item, found)
    return found


def _make_empty_stage_node(
    quest_ref: str = "quest-1",
    question_ref: str = "q-1",
    cycle_ref: str = "c-1",
    stage: str = "plan",
    source_hash: str | None = None,
) -> dict:
    key = f"stage:{cycle_ref}:{stage}"
    return {
        "node_key": key,
        "kind": "stage",
        "quest_ref": quest_ref,
        "question_ref": question_ref,
        "cycle_ref": cycle_ref,
        "stage": stage,
        "source_hash": source_hash or ("e" * 64),
        "sources": [
            {
                "ref": cycle_ref,
                "label": "本轮研究重点",
                "binding": {"kind": "cycle", "cycle_ref": cycle_ref, "question_ref": question_ref, "ordinal": 1},
            },
            {
                "ref": key,
                "label": "阶段运行状态",
                "binding": {
                    "kind": "stage",
                    "cycle_ref": cycle_ref,
                    "question_ref": question_ref,
                    "stage": stage,
                    "artifacts": [],
                    "target_count": 0,
                    "current": None,
                },
            },
        ],
    }


def _make_non_empty_question_node(
    quest_ref: str = "quest-1",
    question_ref: str = "q-1",
    source_hash: str | None = None,
) -> dict:
    return {
        "node_key": f"question:{question_ref}",
        "kind": "question",
        "quest_ref": quest_ref,
        "question_ref": question_ref,
        "source_hash": source_hash or ("a" * 64),
        "sources": [
            {
                "ref": "q-content-1",
                "label": "已立项研究问题",
                "binding": {"kind": "question", "question_ref": question_ref, "hash": "1" * 64},
            }
        ],
    }


class _HashlessRecorderRunner:
    """Process runner emitting the new 5-field hashless Recorder output."""

    def __init__(self, responses: list[dict] | dict, *, sources: dict | None = None):
        self._responses = [responses] if isinstance(responses, dict) else list(responses)
        self.calls: list[tuple[list[str], str]] = []
        self.sources_data = dict(sources or {})
        self.channels = RecorderChannels()
        self.channels.reader = self
        self.channels.url = "http://127.0.0.1:18770/mcp"
        self.channels.gateway = SemanticMcpGateway((self.channels.operation,))
        self.reads: list[tuple[str, str]] = []
        self.token: str | None = None

    def read_source(self, quest, node, ref):
        return self.sources_data[ref]

    def run_command(self, argv, timeout):
        return subprocess.CompletedProcess(
            argv, 0, stdout=f"codex-cli {CODEX_DRAFTING_LOCKED_VERSION}\n", stderr=""
        )

    def call(self, op, arguments):
        return self.channels.gateway.dispatch(
            self.token,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": op, "arguments": arguments}},
        )

    def __call__(self, argv, prompt, timeout, environment):
        idx = min(len(self.calls), len(self._responses) - 1)
        payload = self._responses[idx]
        self.calls.append((argv, prompt))
        self.token = environment["META_RESEARCH_MCP_TOKEN"]
        events = [{"type": "thread.started", "thread_id": "native-rec-t12a2"}]
        for key, ref in self.reads:
            offset = 0
            while offset is not None:
                status, resp = self.call(READ_SOURCE, {"node_key": key, "source_ref": ref, "offset": offset})
                assert status == 200
                result = resp["result"]
                if result.get("isError"):
                    break
                offset = result["structuredContent"]["next_offset"]
        Path(argv[argv.index("--output-last-message") + 1]).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, 0, stdout="\n".join(map(json.dumps, events)), stderr="")


# ---------------------------------------------------------------------------
# 1. Privacy double-hole, SQL quest_ref scoping, and visibility toggle refresh
# ---------------------------------------------------------------------------


def test_recorder_privacy_double_hole_sql_scope_and_visibility_toggle_refresh(tmp_path: Path):
    """Hidden materials & host absolute_path never leak; SQL filters by quest_ref; visibility toggle refreshes."""
    runtime = _runtime(
        tmp_path / "privacy-rt",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_DeterministicPlanSkill(no_gap=False),
    )
    try:
        quest_a = _create_named_quest(runtime, "privacy-a").quest_ref
        quest_b = _create_named_quest(runtime, "privacy-b").quest_ref

        secret_dir = tmp_path / "host-secret-vault" / "nested-private"
        secret_dir.mkdir(parents=True)
        visible_file = secret_dir / "public_protocol.txt"
        hidden_file = secret_dir / "confidential_patient_ids.txt"
        other_quest_file = secret_dir / "quest_b_notes.txt"
        visible_file.write_text("Visible protocol notes.\n", encoding="utf-8")
        hidden_file.write_text("TOP SECRET PATIENT IDS\n", encoding="utf-8")
        other_quest_file.write_text("Quest B exclusive material.\n", encoding="utf-8")

        hc = runtime.owners.human_collaboration

        # Submit guidance with TWO materials on Quest A (M1 visible, M2 hidden via toggle)
        sel_m1 = runtime.root_workspaces.server_files.inspect(str(visible_file.resolve()))
        sel_m2 = runtime.root_workspaces.server_files.inspect(str(hidden_file.resolve()))
        guidance_a = hc.submit_human_guidance(
            quest_ref=quest_a,
            original_text="Follow attached protocol carefully.",
            strength=3,
            idempotency_key="rec-priv-guide-a",
            work_materials={
                "receiver": hc.material_receiver("quest", quest_a),
                "selections": [sel_m1, sel_m2],
                "description": "Guidance attachments for Quest A",
            },
            semantic_scope={"kind": "quest", "quest_ref": quest_a},
        )
        constraint_a = guidance_a["constraint_ref"]

        # Submit guidance with a visible material on Quest B to verify SQL quest_ref scoping
        sel_b = runtime.root_workspaces.server_files.inspect(str(other_quest_file.resolve()))
        hc.submit_human_guidance(
            quest_ref=quest_b,
            original_text="Quest B guidance.",
            strength=3,
            idempotency_key="rec-priv-guide-b",
            work_materials={
                "receiver": hc.material_receiver("quest", quest_b),
                "selections": [sel_b],
                "description": "Quest B material",
            },
            semantic_scope={"kind": "quest", "quest_ref": quest_b},
        )

        # Look up M1 / M2 internal reference_refs and hide M2
        mats_a = hc.query_quest_work_materials(quest_a)
        by_path = {m["source"]["absolute_path"]: m["reference_ref"] for m in mats_a}
        ref_m1 = by_path[str(visible_file.resolve())]
        ref_m2 = by_path[str(hidden_file.resolve())]
        hc.set_work_material_visibility(ref_m2, visible_to_agents=False)

        reader = TimelineSummarySourceReader(runtime)
        executed_sql: list[str] = []

        def _capture_sql(conn, cursor, statement, params, context, many):
            executed_sql.append(statement)

        event.listen(runtime._database._engine, "before_cursor_execute", _capture_sql)
        try:
            nodes_a = reader.read(quest_a)
        finally:
            event.remove(runtime._database._engine, "before_cursor_execute", _capture_sql)

        # Verify SQL-level quest_ref filtering on hc_work_material_submissions (no full-table scan)
        mat_sqls = [s for s in executed_sql if "hc_work_material_submissions" in s]
        assert mat_sqls, "Expected SQL queries touching hc_work_material_submissions"
        for sql in mat_sqls:
            lowered = sql.lower()
            assert ":quest" in lowered or "quest_ref" in lowered, (
                f"Material submission query lacked SQL quest_ref filter: {sql}"
            )

        cycle_node = next(n for n in nodes_a if n["kind"] == "cycle")
        guide_source = next(s for s in cycle_node["sources"] if s["ref"] == constraint_a)

        # Binding scan hole plugged: only visible M1 alias, never hidden M2, never raw internal ref
        assert guide_source["binding"]["material_refs"] == ["M1"]
        assert ref_m1 not in json.dumps(guide_source)
        assert ref_m2 not in json.dumps(guide_source)

        # Detail read hole plugged: only M1 with logical filename, zero host absolute_path, zero hidden M2
        detail = reader.read_source(quest_a, cycle_node, constraint_a)
        serialized_detail = json.dumps(detail, ensure_ascii=False)
        assert "host-secret-vault" not in serialized_detail
        assert "nested-private" not in serialized_detail
        assert "confidential_patient_ids" not in serialized_detail
        assert ref_m1 not in serialized_detail
        assert ref_m2 not in serialized_detail
        assert len(detail["materials"]) == 1
        mat_entry = detail["materials"][0]
        assert mat_entry["material_key"] == "M1"
        assert mat_entry["reference_ref"] == "M1"
        assert mat_entry["name"] == "public_protocol.txt"
        assert "absolute_path" not in mat_entry

        # Visibility toggle refresh: hiding M1 wakes Quest A via milestone feed & changes source_hash
        store = TimelineSummaryStore(tmp_path / "recorder" / "summaries.sqlite3")
        store.sync(quest_a, nodes_a, 100.0)
        before_cycle_hash = cycle_node["source_hash"]
        rev_before, _ = reader.milestone_quests_since(None)

        hc.set_work_material_visibility(ref_m1, visible_to_agents=False)

        rev_after, woken_quests = reader.milestone_quests_since(rev_before)
        assert rev_after > rev_before
        assert quest_a in woken_quests

        # Even using stale frozen cycle_node, read_source immediately excludes newly hidden M1
        detail_after_hide = reader.read_source(quest_a, cycle_node, constraint_a)
        assert detail_after_hide["materials"] == []

        # Re-scan updates source_hash so stale summaries refresh
        nodes_after_hide = reader.read(quest_a)
        cycle_after_hide = next(n for n in nodes_after_hide if n["kind"] == "cycle")
        assert cycle_after_hide["source_hash"] != before_cycle_hash
        guide_after_hide = next(s for s in cycle_after_hide["sources"] if s["ref"] == constraint_a)
        assert guide_after_hide["binding"]["material_refs"] == []

        # Restoring M2 wakes Quest A again and preserves stable M2 alias (never shifts to M1)
        rev_before_restore, _ = reader.milestone_quests_since(None)
        hc.set_work_material_visibility(ref_m2, visible_to_agents=True)
        rev_after_restore, woken_restore = reader.milestone_quests_since(rev_before_restore)
        assert rev_after_restore > rev_before_restore
        assert quest_a in woken_restore
        nodes_after_restore = reader.read(quest_a)
        cycle_after_restore = next(n for n in nodes_after_restore if n["kind"] == "cycle")
        guide_after_restore = next(s for s in cycle_after_restore["sources"] if s["ref"] == constraint_a)
        assert guide_after_restore["binding"]["material_refs"] == ["M2"]
        detail_restored = reader.read_source(quest_a, cycle_after_restore, constraint_a)
        assert [m["material_key"] for m in detail_restored["materials"]] == ["M2"]
        assert detail_restored["materials"][0]["name"] == "confidential_patient_ids.txt"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 2. Shared 4+2 TargetOutcomeCard, "target:" prefix do_not_start vs stop,
#    ReaderRef isolation, and frozen cut (zero post-scan time travel)
# ---------------------------------------------------------------------------


def _seed_target_with_graph(conn, *, graph_ref: str, target_ref: str, target_key: str, ordinal: int) -> None:
    spec = {
        "candidate": {"experiment_keys": ["B1"], "local_label": target_key},
        "label": target_key,
        "brief_keys": ["B1"],
    }
    spec_json = canonical_json(spec)
    dep_json = canonical_json([])
    conn.execute(
        text(
            "INSERT INTO rg_targets "
            "(target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
            " dependency_refs_json, dependency_refs_hash, accepted_at, receipt_ref, receipt_hash) "
            "VALUES (:tref, :gref, :tkey, :ord, :sjson, :shash, :djson, :dhash, :ts, :rref, :rhash)"
        ),
        {
            "tref": target_ref,
            "gref": graph_ref,
            "tkey": target_key,
            "ord": ordinal,
            "sjson": spec_json,
            "shash": canonical_hash(spec),
            "djson": dep_json,
            "dhash": canonical_hash([]),
            "ts": 1700000000.0 + ordinal,
            "rref": f"rcpt_t_{target_ref}",
            "rhash": canonical_hash({"t": target_ref}),
        },
    )


def _seed_handoff(conn, *, manifest_ref: str, target_ref: str, terminal_obj: object, semantic_barrier_fact_ref: str | None = None) -> None:
    handoff = {
        "target_ref": target_ref,
        "terminal": projection_plain_value(terminal_obj),
    }
    hjson = canonical_json(handoff)
    conn.execute(
        text(
            "INSERT INTO ar_target_handoff_manifests "
            "(manifest_ref, target_ref, handoff_json, handoff_hash, semantic_barrier_fact_ref, published_at) "
            "VALUES (:mref, :tref, :hjson, :hhash, :sbref, :ts)"
        ),
        {
            "mref": manifest_ref,
            "tref": target_ref,
            "hjson": hjson,
            "hhash": canonical_hash(handoff),
            "sbref": semantic_barrier_fact_ref,
            "ts": 1700000100.0,
        },
    )


def test_recorder_4plus2_target_cards_goal_intent_prefix_and_reader_ref_isolation(tmp_path: Path):
    """All 4+2 states project via shared TargetOutcomeCard; target: do_not_start != stop; ReaderRefs isolated."""
    from test_r8_batch_d_regressions import _r8_exact_raw_bytes_normal_finalization

    runtime, handle, _manifest, _commit = _r8_exact_raw_bytes_normal_finalization(tmp_path)
    try:
        rev_ref = "goal_rev_cards_2"
        with runtime._database.write() as conn:
            t_info = conn.execute(
                text(
                    "SELECT g.quest_ref, g.cycle_ref, g.graph_ref "
                    "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "WHERE t.target_ref = :tref"
                ),
                {"tref": handle.target_ref},
            ).first()
            quest_ref = str(t_info.quest_ref)
            cycle_ref = str(t_info.cycle_ref)
            graph_ref = str(t_info.graph_ref)
            max_ord = int(
                conn.execute(
                    text("SELECT COALESCE(MAX(ordinal), 0) FROM rg_targets WHERE graph_ref = :g"),
                    {"g": graph_ref},
                ).scalar_one()
            )

            # Seed 7 sibling targets covering all 4+2 states + stop-without-handoff trap + declined auth
            targets = [
                ("t_sem", "semantic_case", max_ord + 1),
                ("t_tech", "technical_case", max_ord + 2),
                ("t_dep", "dep_cancelled_case", max_ord + 3),
                ("t_dns", "goal_do_not_start_case", max_ord + 4),
                ("t_stop", "goal_stop_no_handoff_case", max_ord + 5),
                ("t_auth", "auth_declined_case", max_ord + 6),
                ("t_pend", "pending_case", max_ord + 7),
            ]
            for tref, tkey, ordinal in targets:
                _seed_target_with_graph(
                    conn,
                    graph_ref=graph_ref,
                    target_ref=tref,
                    target_key=tkey,
                    ordinal=ordinal,
                )

            # 1) SemanticBarrier handoff
            _seed_handoff(
                conn,
                manifest_ref="hm_sem",
                target_ref="t_sem",
                terminal_obj=SemanticBarrier(
                    target_ref="t_sem",
                    target_run_ref="trun_t_sem",
                    execution_attempt_ref="att_t_sem",
                    execution_fence_ref="fence_t_sem",
                    experiment_keys=("B1",),
                    reason="Control group violates stationarity assumption.",
                    route_dispositions=(
                        RouteDisposition(
                            disposition_ref="rd_1",
                            route_ref="route_1",
                            experiment_keys=("B1",),
                            outcome="blocked",
                            required_changes=("Switch to non-stationary baseline.",),
                            evidence_refs=("ev_1",),
                        ),
                    ),
                    attempted_work="Checked ADF tests across all subjects.",
                    evidence_refs=("ev_1",),
                    required_changes=("Switch to non-stationary baseline.",),
                ),
                semantic_barrier_fact_ref="sb_fact_1",
            )
            # 2) TechnicalBlocker handoff (MUST project technical_blocker, NOT semantic_barrier!)
            tech_term = {
                **projection_plain_value(
                    TechnicalBlocker(
                        target_ref="t_tech",
                        target_run_ref="trun_t_tech",
                        execution_attempt_ref="att_t_tech",
                        execution_fence_ref="fence_t_tech",
                        blocker_ref="blk_oom_1",
                        blocker_receipt=ReceiptProof(
                            receipt_ref="rcpt_blk_oom",
                            subject_ref="blk_oom_1",
                            verified=True,
                            currentness_known=True,
                            current=True,
                        ),
                        reason="CUDA out-of-memory exhausted all retries.",
                        recovery_ready=False,
                        origin="system",
                        attempted_work="Attempted batch size 64 training.",
                    )
                ),
                "kind": "technical_blocker",
                "diagnostics_summary": "OOM at epoch 1 step 4.",
            }
            _seed_handoff(
                conn,
                manifest_ref="hm_tech",
                target_ref="t_tech",
                terminal_obj=tech_term,
            )
            # 3) UnlaunchedTargetCancellation handoff
            _seed_handoff(
                conn,
                manifest_ref="hm_dep",
                target_ref="t_dep",
                terminal_obj=UnlaunchedTargetCancellation(
                    target_ref="t_dep",
                    barrier_kind="dependency_cancelled",
                    origin="system",
                    reason="Upstream preprocessing target failed.",
                    terminal_fact_ref="tfact_dep_1",
                ),
            )

            # Seed Goal revision + work intents with real "target:" prefix!
            head_row = conn.execute(
                text("SELECT current_revision_ref, current_sequence FROM rg_quest_goal_heads WHERE quest_ref = :q"),
                {"q": quest_ref},
            ).first()
            parent_rev = str(head_row.current_revision_ref) if head_row else "root"
            next_seq = (int(head_row.current_sequence) + 1) if head_row else 2
            rev_dec = {"goal": "Updated goal", "completion_criteria": "New criteria", "background": ""}
            rev_author = {"kind": "human"}
            rev_cause = {"kind": "human_goal_evolution"}
            rev_rcpt = {"rev": rev_ref}
            conn.execute(
                text(
                    "INSERT INTO rg_quest_goal_revisions "
                    "(revision_ref, quest_ref, parent_ref, sequence, decision_json, decision_hash, "
                    " author_json, author_hash, cause_json, cause_hash, "
                    " receipt_ref, receipt_json, receipt_hash, accepted_at) "
                    "VALUES (:rref, :q, :pref, :seq, :djson, :dhash, :ajson, :ahash, :cjson, :chash, "
                    "        'rcpt_grev_2', :rjson, :rhash, 1700000200.0)"
                ),
                {
                    "rref": rev_ref,
                    "q": quest_ref,
                    "pref": parent_rev,
                    "seq": next_seq,
                    "djson": canonical_json(rev_dec),
                    "dhash": canonical_hash(rev_dec),
                    "ajson": canonical_json(rev_author),
                    "ahash": canonical_hash(rev_author),
                    "cjson": canonical_json(rev_cause),
                    "chash": canonical_hash(rev_cause),
                    "rjson": canonical_json(rev_rcpt),
                    "rhash": canonical_hash(rev_rcpt),
                },
            )
            conn.execute(
                text(
                    "UPDATE rg_quest_goal_heads SET current_sequence = :seq, current_revision_ref = :rref "
                    "WHERE quest_ref = :q"
                ),
                {"seq": next_seq, "rref": rev_ref, "q": quest_ref},
            )
            # 4) do_not_start with "target:" prefix and NO handoff -> MUST be cancelled
            work_dns = {"work_ref": "target:t_dns", "kind": "target", "target_ref": "t_dns"}
            dec_dns = {"kind": "do_not_start", "work": work_dns, "reason": "Goal shifted away from branch."}
            conn.execute(
                text(
                    "INSERT INTO rg_goal_work_intents "
                    "(intent_ref, revision_ref, work_ref, decision_kind, work_json, work_hash, decision_json, decision_hash, created_at) "
                    "VALUES ('intent_dns', :rref, 'target:t_dns', 'do_not_start', :wjson, :whash, :djson, :dhash, 1700000201.0)"
                ),
                {
                    "rref": rev_ref,
                    "wjson": canonical_json(work_dns),
                    "whash": canonical_hash(work_dns),
                    "djson": canonical_json(dec_dns),
                    "dhash": canonical_hash(dec_dns),
                },
            )
            # 5) stop with "target:" prefix and NO handoff -> MUST NOT be counted as cancelled!
            work_stop = {"work_ref": "target:t_stop", "kind": "target", "target_ref": "t_stop"}
            dec_stop = {"kind": "stop", "work": work_stop, "reason": "Stop requested; awaiting worker shutdown."}
            conn.execute(
                text(
                    "INSERT INTO rg_goal_work_intents "
                    "(intent_ref, revision_ref, work_ref, decision_kind, work_json, work_hash, decision_json, decision_hash, created_at) "
                    "VALUES ('intent_stop', :rref, 'target:t_stop', 'stop', :wjson, :whash, :djson, :dhash, 1700000202.0)"
                ),
                {
                    "rref": rev_ref,
                    "wjson": canonical_json(work_stop),
                    "whash": canonical_hash(work_stop),
                    "djson": canonical_json(dec_stop),
                    "dhash": canonical_hash(dec_stop),
                },
            )
            # 6) Declined capability_authorization -> cancelled (authorization_declined)
            auth_assertion = {"condition": {"target_ref": "t_auth"}, "summary": "High-risk GPU run"}
            auth_conds = ["Approve high-risk GPU run"]
            conn.execute(
                text(
                    "INSERT INTO owner_human_requests "
                    "(request_ref, issuer, request_id, revision, quest_ref, kind, obligation, business_purpose, "
                    " target_assertion_json, target_assertion_hash, acceptance_conditions_json, acceptance_conditions_hash, "
                    " identity_hash, status, is_current, created_at, updated_at) "
                    "VALUES ('hr_auth_declined', 'agent_runtime', 'req_auth_t_auth', 1, :q, 'capability_authorization', "
                    " 'Approve external compute', 'High-risk compute approval declined.', :tajson, :tahash, :acjson, :achash, "
                    " :idhash, 'declined', 1, 1700000203.0, 1700000203.0)"
                ),
                {
                    "q": quest_ref,
                    "tajson": canonical_json(auth_assertion),
                    "tahash": canonical_hash(auth_assertion),
                    "acjson": canonical_json(auth_conds),
                    "achash": canonical_hash(auth_conds),
                    "idhash": canonical_hash({"req": "req_auth_t_auth"}),
                },
            )

        reader = TimelineSummarySourceReader(runtime)
        nodes = reader.read(quest_ref)
        facts = reader.inline_research_facts(quest_ref, nodes)

        def _card(tref: str) -> dict:
            return facts[f"target:{cycle_ref}:{tref}"]

        # Verify committed + all non-committed 4+2 states + no legacy keys
        assert _card(handle.target_ref)["status"] == "committed"
        assert _card("t_sem")["status"] == "semantic_barrier"
        assert _card("t_sem")["barrier"]["kind"] == "semantic_barrier"
        assert _card("t_sem")["barrier"]["origin"] == "agent"
        assert "blocker" not in _card("t_sem")
        assert "result_disposition" not in _card("t_sem")

        assert _card("t_tech")["status"] == "technical_blocker"
        assert _card("t_tech")["barrier"]["kind"] == "technical_blocker"
        assert _card("t_tech")["barrier"]["origin"] == "system"
        assert "OOM" in _card("t_tech")["barrier"].get("diagnostics_summary", "")

        assert _card("t_dep")["status"] == "cancelled"
        assert _card("t_dep")["barrier"]["kind"] == "dependency_cancelled"

        # "target:" prefixed do_not_start without handoff -> cancelled
        assert _card("t_dns")["status"] == "cancelled"
        assert _card("t_dns")["barrier"]["kind"] == "goal_cancelled"
        dns_node = next(n for n in nodes if n["node_key"] == f"target:{cycle_ref}:t_dns")
        dns_detail = reader.read_source(quest_ref, dns_node, "intent_dns")
        assert dns_detail["decision_kind"] == "do_not_start"

        # "target:" prefixed stop without handoff -> NEVER cancelled!
        assert _card("t_stop")["status"] != "cancelled"
        assert _card("t_stop")["status"] in {"pending", "running"}
        assert "barrier" not in _card("t_stop")

        # Declined high-risk authorization -> cancelled (authorization_declined)
        assert _card("t_auth")["status"] == "cancelled"
        assert _card("t_auth")["barrier"]["kind"] == "authorization_declined"

        assert _card("t_pend")["status"] == "pending"

        # Verify technical_blocker read_source does NOT mislabel as semantic_barrier
        tech_node = next(n for n in nodes if n["node_key"] == f"target:{cycle_ref}:t_tech")
        tech_detail = reader.read_source(quest_ref, tech_node, "hm_tech")
        assert "semantic_barrier" not in tech_detail
        assert tech_detail["outcome_card"]["status"] == "technical_blocker"

        # Verify ALL ReaderRefs across facts and read_source are strictly recorder_sources.read!
        for node_key, node_facts in facts.items():
            for op, ref_obj in _walk_reader_ops(node_facts):
                assert op == READ_SOURCE, f"Forbidden ReaderRef {op} in {node_key}: {ref_obj}"
        for op, ref_obj in _walk_reader_ops(tech_detail):
            assert op == READ_SOURCE, f"Forbidden ReaderRef {op} in tech_detail: {ref_obj}"
    finally:
        runtime.close()


def test_recorder_frozen_cut_blocks_post_scan_time_travel_and_projects_bundle_escalation(tmp_path: Path):
    """Plan, Target, Bundle, Reasoning inline_research_facts stay strictly frozen to the scan cut;
    Bundle escalation {kind, reason, details} is never treated as failure."""
    from test_r8_batch_d_regressions import _r8_exact_raw_bytes_normal_finalization

    runtime, handle, _manifest, _commit = _r8_exact_raw_bytes_normal_finalization(tmp_path)
    try:
        with runtime._database.read() as conn:
            quest_ref = conn.execute(text("SELECT quest_ref FROM rg_quests LIMIT 1")).scalar_one()
            cycle_ref = conn.execute(
                text("SELECT cycle_ref FROM ae_cycles WHERE quest_ref = :q LIMIT 1"), {"q": quest_ref}
            ).scalar_one()

        reader = TimelineSummarySourceReader(runtime)

        # Verify read_source(kind="target") succeeds on real runtime without KeyError('plan_document_hash')!
        live_nodes = reader.read(quest_ref)
        target_node = next(n for n in live_nodes if n["kind"] == "target" and n["target_ref"] == handle.target_ref)
        target_ctx = reader.read_source(quest_ref, target_node, handle.target_ref)
        assert target_ctx["target_ref"] == handle.target_ref
        assert "work_briefs" in target_ctx

        # Simulate a frozen target node scanned BEFORE the target committed (no "result" source in frozen cut)
        frozen_target_before_commit = deepcopy(target_node)
        frozen_target_before_commit["sources"] = [
            s for s in frozen_target_before_commit["sources"] if s["binding"]["kind"] != "result"
        ]
        # Also simulate a frozen plan stage node scanned BEFORE plan committed (no "artifact" source)
        plan_stage_live = next(n for n in live_nodes if n["kind"] == "stage" and n["stage"] == "plan")
        frozen_plan_before_commit = deepcopy(plan_stage_live)
        frozen_plan_before_commit["sources"] = [
            s for s in frozen_plan_before_commit["sources"] if s["binding"]["kind"] != "artifact"
        ]
        for s in frozen_plan_before_commit["sources"]:
            if s["binding"].get("kind") == "stage":
                s["binding"]["artifacts"] = []

        frozen_facts = reader.inline_research_facts(
            quest_ref, [frozen_target_before_commit, frozen_plan_before_commit]
        )
        # Must NOT time-travel to the post-scan target commit or plan commit!
        t_frozen = frozen_facts[frozen_target_before_commit["node_key"]]
        assert t_frozen["status"] in {"pending", "running"}
        assert "commit_ref" not in t_frozen
        assert t_frozen.get("runs", []) == []
        p_frozen = frozen_facts.get(frozen_plan_before_commit["node_key"], {})
        assert not p_frozen.get("plan"), f"Post-scan Plan leaked into frozen cut: {p_frozen}"

        # Live target node DOES project committed TargetOutcomeCard with exact trailing-zero metrics
        live_facts = reader.inline_research_facts(quest_ref, live_nodes)
        t_live = live_facts[target_node["node_key"]]
        assert t_live["status"] == "committed"
        assert "metrics_rows" not in t_live
        assert len(t_live["runs"]) >= 1
        all_eval_effects = [
            ev["metrics"]["metric:effect"]
            for run in t_live["runs"]
            for ev in run.get("evaluations", [])
            if "metric:effect" in ev.get("metrics", {})
        ]
        assert "0.3340" in all_eval_effects
        assert "0.4998" in all_eval_effects
        for op, ref_obj in _walk_reader_ops(t_live):
            assert op == READ_SOURCE, f"Non-recorder ReaderRef leaked in Target card: {op} {ref_obj}"

        # Verify Bundle escalation adheres to _escalation_schema ({kind, reason, details}) & is NOT failure
        esc_schema = _escalation_schema()
        assert set(esc_schema["required"]) == {"kind", "reason", "details"}
        sample_bundle_report = projection_plain_value(
            BundleReport(
                disposition="completed",
                stage_request_ref="req_b1",
                formal_plan_ref="plan_b1",
                accepted_target_commit_refs=(),
                accepted_evaluation_attempt_refs=(),
                metric_result_refs=(),
                execution_attempt_refs=(),
                execution_fence_refs=(),
                checkpoint_artifact_refs=(),
                realized_experiment_keys=("B1",),
                remaining_experiment_keys=(),
                brief_reports=(
                    BundleBriefReport(brief_key="B1", execution="partial", note="Baseline reproduced; GPU quota tight."),
                ),
                notes="Need strategy decision on extended sweep.",
                escalation=BundleEscalation(
                    kind="strategy",
                    reason="Compute appetite almost spent; recommend narrowing sweep.",
                    details="Remaining 2 variants need human or reasoning scope decision.",
                ),
            )
        )
        from meta_research.timeline_summary_sources import _extract_frozen_bundle_facts

        bundle_facts = _extract_frozen_bundle_facts(
            {"status": "accepted", "stage": "bundle", "source": {}, "content": sample_bundle_report}
        )
        assert bundle_facts["brief_reports"] == [
            {"brief_key": "B1", "execution": "partial", "note": "Baseline reproduced; GPU quota tight."}
        ]
        assert "Need strategy decision" in bundle_facts["notes"]
        assert bundle_facts["escalation"] == {
            "kind": "strategy",
            "reason": "Compute appetite almost spent; recommend narrowing sweep.",
            "details": "Remaining 2 variants need human or reasoning scope decision.",
        }
        assert bundle_facts.get("status") != "failed"
        assert "blocker" not in bundle_facts

        # Also verify frozen scan cut on Bundle & Reasoning (zero post-scan time travel) + 6-field ScientificOutcome!
        from meta_research.timeline_summary_sources import (
            _extract_frozen_plan_facts,
            _extract_frozen_reasoning_facts,
        )

        # Frozen bundle & reasoning stage nodes scanned BEFORE artifacts landed must stay empty
        bundle_stage_frozen = {
            "node_key": f"stage:{cycle_ref}:bundle",
            "kind": "stage",
            "quest_ref": quest_ref,
            "question_ref": target_node["question_ref"],
            "cycle_ref": cycle_ref,
            "stage": "bundle",
            "sources": [
                {
                    "ref": f"stage:{cycle_ref}:bundle",
                    "label": "阶段运行状态",
                    "binding": {
                        "kind": "stage",
                        "cycle_ref": cycle_ref,
                        "stage": "bundle",
                        "artifacts": [],
                        "target_count": 0,
                        "current": None,
                        "_frozen_cut": {"targets": [], "targets_total": 0, "plan_artifact": None},
                    },
                }
            ],
        }
        reasoning_stage_frozen = {
            "node_key": f"stage:{cycle_ref}:reasoning",
            "kind": "stage",
            "quest_ref": quest_ref,
            "question_ref": target_node["question_ref"],
            "cycle_ref": cycle_ref,
            "stage": "reasoning",
            "sources": [
                {
                    "ref": f"stage:{cycle_ref}:reasoning",
                    "label": "阶段运行状态",
                    "binding": {
                        "kind": "stage",
                        "cycle_ref": cycle_ref,
                        "stage": "reasoning",
                        "artifacts": [],
                        "target_count": 0,
                        "current": None,
                        "_frozen_cut": {"targets": [], "targets_total": 0, "bundle_artifact": None},
                    },
                }
            ],
        }
        empty_br_facts = reader.inline_research_facts(quest_ref, [bundle_stage_frozen, reasoning_stage_frozen])
        assert not empty_br_facts.get(bundle_stage_frozen["node_key"], {}).get("bundle")
        assert not empty_br_facts.get(bundle_stage_frozen["node_key"], {}).get("targets")
        assert not empty_br_facts.get(reasoning_stage_frozen["node_key"], {}).get("reasoning")

        # 3-block PlanDocument & 6-field ScientificOutcome projections (zero KeyError, zero experiment_briefs)
        plan_facts = _extract_frozen_plan_facts({
            "status": "accepted",
            "stage": "plan",
            "content": {
                "rationale": "Test two ablations cleanly.",
                "bundle_disposition": "work_required",
                "obligations": [
                    {"key": "O1", "statement": "Verify cross-subject generalization", "status": "gap", "gap_reason": "No external test yet"}
                ],
                "work_briefs": [
                    {"key": "W1", "obligation_keys": ["O1"], "goal": "Run baseline & ablation", "design_and_constraints": "Fixed split", "idea_refs": ["I1"]}
                ],
            },
        })
        assert plan_facts["rationale"] == "Test two ablations cleanly."
        assert plan_facts["bundle_disposition"] == "work_required"
        assert plan_facts["work_briefs"][0]["key"] == "W1"
        assert "experiment_briefs" not in plan_facts

        reasoning_facts = _extract_frozen_reasoning_facts({
            "status": "accepted",
            "stage": "reasoning",
            "transition": {"transition_kind": "next_cycle"},
            "content": {
                "essence": "Negative finding: baseline fails across subjects.",
                "key_findings": [{"statement": "AUC dropped to 0.51", "evidence_refs": ["tc_1"]}],
                "cruxes": [{"problem": "Domain shift across subjects", "why_critical": "Blocks clinical transfer"}],
                "big_picture": "Need subject-invariant representation.",
                "reframing": "Pivot from raw channels to domain adaptation.",
                "question_impacts": [{"question_ref": "q_sibling", "statement": "Reuse cleaned cohort split"}],
            },
        })
        assert reasoning_facts["essence"].startswith("Negative finding")
        assert reasoning_facts["key_findings_count"] == 1
        assert reasoning_facts["cruxes_count"] == 1
        assert reasoning_facts["reframing"].startswith("Pivot")
        assert reasoning_facts["question_impacts"][0]["question_ref"] == "q_sibling"
        assert reasoning_facts["transition_kind"] == "next_cycle"
    finally:
        runtime.close()


def test_inline_research_facts_does_not_silently_swallow_projection_bug(tmp_path: Path):
    """Projection errors like KeyError must propagate instead of being swallowed by except Exception."""
    q_node = _make_non_empty_question_node()
    runner = _HashlessRecorderRunner(
        {
            "summaries": [
                {
                    "node_key": q_node["node_key"],
                    "summary": "Summary.",
                    "summary_kind": "process",
                    "milestone": False,
                    "source_refs": ["q-content-1"],
                }
            ]
        }
    )

    class _BuggyInlineReader:
        def inline_research_facts(self, _qref, _nodes):
            raise KeyError("simulated_projection_contract_bug")

    runner.channels.reader = _BuggyInlineReader()
    adapter = CodexTimelineSummaryAdapter(tmp_path / "provider", process_runner=runner, channels=runner.channels)
    with pytest.raises(KeyError, match="simulated_projection_contract_bug"):
        adapter.summarize(
            quest_ref="quest-1",
            nodes=[q_node],
            native_session_ref=None,
            job_ref="job-no-swallow",
            observed_at=100.0,
            output_language="zh",
        )


# ---------------------------------------------------------------------------
# 3. Honest compaction: multi-evaluations (verdict/summary) & qualitative metrics: {}
# ---------------------------------------------------------------------------


def test_shrink_target_fact_preserves_multi_evaluations_and_qualitative_empty_metrics():
    """Compaction keeps multiple evaluations (verdict & summary) and NEVER strips qualitative metrics: {}."""
    target_card = {
        "target_ref": "target_qual_1",
        "label": "ablation_and_qualitative_audit",
        "status": "committed",
        "runs_total": 1,
        "runs_truncated": False,
        "runs": [
            {
                "run_key": "run_main",
                "label": "method_alpha",
                "status": "executed",
                "evaluations": [
                    {
                        "attempt_key": "eval_numeric",
                        "status": "executed",
                        "metrics": {f"m{i}": f"0.{i:04d}" for i in range(10)},
                        "verdict": "improved",
                        "summary": "Numeric benchmark improved over baseline.",
                    },
                    {
                        "attempt_key": "eval_qualitative",
                        "status": "executed",
                        "metrics": {},
                        "verdict": "verified_qualitative",
                        "summary": "Manual qualitative inspection confirmed clean outputs.",
                    },
                ],
                "metrics": {f"m{i}": f"0.{i:04d}" for i in range(10)},
                "summary": "Numeric benchmark improved over baseline.",
            }
        ],
    }

    for level_args in (
        {"max_rows": 4, "max_metrics": 6, "include_text": True},
        {"max_rows": 2, "max_metrics": 4, "include_text": False},
    ):
        shrunk = _shrink_target_fact(target_card, **level_args)
        assert len(shrunk["runs"]) == 1
        evals = shrunk["runs"][0]["evaluations"]
        assert len(evals) == 2
        assert evals[0]["verdict"] == "improved"
        assert "Numeric benchmark" in evals[0]["summary"]
        assert len(evals[0]["metrics"]) == level_args["max_metrics"]
        assert evals[0]["metrics_truncated_count"] == 10 - level_args["max_metrics"]
        # Pure qualitative evaluation MUST preserve empty dict metrics: {}!
        assert "metrics" in evals[1]
        assert evals[1]["metrics"] == {}
        assert evals[1]["verdict"] == "verified_qualitative"
        assert "Manual qualitative" in evals[1]["summary"]

    # End-to-end bounded attach also keeps both evaluations & metrics: {} under tight budget
    visible = [{"node_key": "target:c1:t1"}]
    _attach_bounded_research_facts(visible, {"target:c1:t1": target_card}, max_facts_bytes=1200)
    attached_evals = visible[0]["research_facts"]["runs"][0]["evaluations"]
    assert len(attached_evals) == 2
    assert attached_evals[1]["metrics"] == {}


# ---------------------------------------------------------------------------
# 4. Hashless 5-field output, 16/64 KiB recorder_sources.read, is_latest_epoch
#    default False, gap consistency, unified sentence guidance & resume prefix
# ---------------------------------------------------------------------------


def test_recorder_sources_read_16_64_kib_and_zero_source_hash_or_offset_unit():
    """recorder_sources.read defaults to 16 KiB, allows up to 64 KiB, and omits source_hash & offset_unit."""
    channels = RecorderChannels()
    op = channels.operation
    assert op.input_schema["properties"]["limit"]["maximum"] == 65536
    assert "source_hash" not in op.output_schema["properties"]
    assert "offset_unit" not in op.output_schema["properties"]
    assert "source_hash" not in op.output_schema["required"]
    assert "offset_unit" not in op.output_schema["required"]

    big_text = "实验记录" * 12000  # ~144 KB UTF-8
    q_node = _make_non_empty_question_node()
    basis = {"quest_ref": "quest-1", "nodes": [q_node]}

    class _Reader:
        def read_source(self, quest, node, ref):
            return {"body": big_text}

    channels.reader = _Reader()
    channels.url = "http://127.0.0.1:18770/mcp"
    channels.gateway = SemanticMcpGateway((op,))

    with channels.grant("job-16-64", basis, None) as conn:
        # Default page size = 16 KiB
        status, resp = channels.gateway.dispatch(
            conn.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": READ_SOURCE, "arguments": {"node_key": q_node["node_key"], "source_ref": "q-content-1"}},
            },
        )
        assert status == 200
        page1 = resp["result"]["structuredContent"]
        assert set(page1) == {"node_key", "source_ref", "text", "offset", "next_offset"}
        assert "source_hash" not in page1
        assert "offset_unit" not in page1
        assert 4096 < len(page1["text"].encode("utf-8")) <= 16384

        # Explicit 64 KiB page succeeds
        status, resp64 = channels.gateway.dispatch(
            conn.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": READ_SOURCE,
                    "arguments": {"node_key": q_node["node_key"], "source_ref": "q-content-1", "limit": 65536},
                },
            },
        )
        assert status == 200
        page64 = resp64["result"]["structuredContent"]
        assert 16384 < len(page64["text"].encode("utf-8")) <= 65536

        # Invalid offset error omits offset_unit
        status, resp_err = channels.gateway.dispatch(
            conn.token,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": READ_SOURCE,
                    "arguments": {"node_key": q_node["node_key"], "source_ref": "q-content-1", "offset": 9999999},
                },
            },
        )
        assert status == 200
        assert resp_err["result"]["isError"] is True
        assert "offset_unit" not in resp_err["result"]["structuredContent"]


def test_five_field_hashless_output_epoch_default_false_gap_and_resume_prompt(tmp_path: Path):
    """Model returns 5 fields (no source_hash); missing is_latest_epoch defaults False; gap aligns; resume drops boilerplate."""
    q_node = _make_non_empty_question_node()
    reasoning_node = {
        "node_key": "stage:c-1:reasoning",
        "kind": "stage",
        "quest_ref": "quest-1",
        "question_ref": "q-1",
        "cycle_ref": "c-1",
        "stage": "reasoning",
        "source_hash": "r" * 64,
        "sources": [
            {
                "ref": "stage:c-1:reasoning",
                "label": "阶段运行状态",
                "binding": {"kind": "stage", "cycle_ref": "c-1", "stage": "reasoning", "artifacts": ["out-1"], "current": None},
            },
            {
                "ref": "out-1",
                "label": "研究判断正式结果",
                "binding": {
                    "kind": "artifact",
                    "stage": "reasoning",
                    "cycle_ref": "c-1",
                    "disposition": "completed",
                    "commit_ref": "rc-1",
                    "outcome_ref": "out-1",
                    # NOTE: is_latest_epoch intentionally OMITTED -> MUST default to False!
                },
            },
        ],
    }

    # Missing is_latest_epoch MUST reject accepted_conclusion
    bad_epoch_runner = _HashlessRecorderRunner(
        {
            "summaries": [
                {
                    "node_key": reasoning_node["node_key"],
                    "summary": "负向结论：原假设未成立，建议转向新路线。",
                    "summary_kind": "accepted_conclusion",
                    "milestone": True,
                    "source_refs": ["out-1"],
                }
            ]
        }
    )
    adapter = CodexTimelineSummaryAdapter(
        tmp_path / "p-epoch", process_runner=bad_epoch_runner, channels=bad_epoch_runner.channels
    )
    with pytest.raises(TimelineSummaryBatchError) as exc_info:
        adapter.summarize(
            quest_ref="quest-1",
            nodes=[reasoning_node],
            native_session_ref=None,
            job_ref="job-epoch-missing",
            observed_at=100.0,
        )
    assert exc_info.value.failures[reasoning_node["node_key"]]["code"] == "unsupported_conclusion"

    # With is_latest_epoch=True, negative conclusion IS valid accepted_conclusion and model uses 5 fields (no source_hash)
    valid_reasoning = deepcopy(reasoning_node)
    valid_reasoning["sources"][1]["binding"]["is_latest_epoch"] = True
    good_runner = _HashlessRecorderRunner(
        {
            "summaries": [
                {
                    "node_key": valid_reasoning["node_key"],
                    "summary": "负向结论：跨被试对比零增益，本轮确认转向。",
                    "summary_kind": "accepted_conclusion",
                    "milestone": True,
                    "source_refs": ["out-1"],
                }
            ]
        }
    )
    good_adapter = CodexTimelineSummaryAdapter(
        tmp_path / "p-good", process_runner=good_runner, channels=good_runner.channels
    )
    rows, native = good_adapter.summarize(
        quest_ref="quest-1",
        nodes=[valid_reasoning],
        native_session_ref=None,
        job_ref="job-first-turn",
        observed_at=100.0,
    )
    assert rows[0]["source_hash"] == valid_reasoning["source_hash"]  # bound behind the gate!
    argv1, prompt1 = good_runner.calls[0]
    schema = json.loads(Path(argv1[argv1.index("--output-schema") + 1]).read_text(encoding="utf-8"))
    item_props = schema["properties"]["summaries"]["items"]["properties"]
    assert set(item_props) == {"node_key", "summary", "summary_kind", "milestone", "source_refs"}
    assert "source_hash" not in prompt1
    assert "不固定句数" not in prompt1  # unified sentence guidance, no contradiction

    # Resume turn drops repeated long prefix!
    good_adapter.summarize(
        quest_ref="quest-1",
        nodes=[valid_reasoning],
        native_session_ref=native,
        job_ref="job-resume-turn",
        observed_at=200.0,
    )
    _argv2, prompt2 = good_runner.calls[1]
    prefix1 = prompt1.split("\n", 1)[0]
    prefix2 = prompt2.split("\n", 1)[0]
    assert len(prefix2) < len(prefix1) // 2
    assert "不固定句数" not in prefix2

    # Gap-only node: visible sources == [] -> insufficient_evidence with source_refs=[] MUST PASS!
    gap_node = {
        "node_key": "target:c-1:t-gap",
        "kind": "target",
        "quest_ref": "quest-1",
        "question_ref": "q-1",
        "cycle_ref": "c-1",
        "target_ref": "t-gap",
        "source_hash": "g" * 64,
        "sources": [
            {"ref": "op-gap-1", "label": "缺失输出", "binding": {"kind": "gap", "reason": "unavailable"}},
        ],
    }
    gap_runner = _HashlessRecorderRunner(
        {
            "summaries": [
                {
                    "node_key": gap_node["node_key"],
                    "summary": "当前无可读取的公开来源，证据不足。",
                    "summary_kind": "insufficient_evidence",
                    "milestone": False,
                    "source_refs": [],
                }
            ]
        }
    )
    gap_rows, _ = CodexTimelineSummaryAdapter(
        tmp_path / "p-gap", process_runner=gap_runner, channels=gap_runner.channels
    ).summarize(
        quest_ref="quest-1",
        nodes=[gap_node],
        native_session_ref=None,
        job_ref="job-gap-ok",
        observed_at=100.0,
    )
    assert gap_rows[0]["source_refs"] == []
    assert gap_rows[0]["summary_kind"] == "insufficient_evidence"

    # Citing the hidden gap ref MUST fail as unallowed_source_refs
    gap_cite_runner = _HashlessRecorderRunner(
        {
            "summaries": [
                {
                    "node_key": gap_node["node_key"],
                    "summary": "引用了不可见的 gap 来源。",
                    "summary_kind": "insufficient_evidence",
                    "milestone": False,
                    "source_refs": ["op-gap-1"],
                }
            ]
        }
    )
    with pytest.raises(TimelineSummaryBatchError) as gap_exc:
        CodexTimelineSummaryAdapter(
            tmp_path / "p-gap-cite", process_runner=gap_cite_runner, channels=gap_cite_runner.channels
        ).summarize(
            quest_ref="quest-1",
            nodes=[gap_node],
            native_session_ref=None,
            job_ref="job-gap-bad",
            observed_at=100.0,
        )
    assert gap_exc.value.failures[gap_node["node_key"]]["code"] == "unallowed_source_refs"


# ---------------------------------------------------------------------------
# 5. Empty-stage deterministic skip: all-empty & mixed-batch failure deadlock fix
# ---------------------------------------------------------------------------


def test_all_empty_stage_batch_skips_model_without_fake_session_or_call_count(tmp_path: Path):
    """All-empty batch never invokes model, never writes 'empty-stage-noop', never burns session_call_count."""
    empty_node = _make_empty_stage_node()
    runner = _HashlessRecorderRunner({"summaries": []})
    adapter = CodexTimelineSummaryAdapter(tmp_path / "p-empty", process_runner=runner, channels=runner.channels)

    # Direct adapter call
    summaries, native = adapter.summarize(
        quest_ref="quest-1",
        nodes=[empty_node],
        native_session_ref=None,
        job_ref="job-all-empty-direct",
        observed_at=100.0,
        output_language="zh",
    )
    assert runner.calls == []
    assert native is None
    assert len(summaries) == 1
    assert summaries[0]["summary_kind"] == "insufficient_evidence"
    assert summaries[0]["milestone"] is False

    # End-to-end through TimelineSummaryStore + TimelineSummaryService with a pre-queued all-empty job
    store = TimelineSummaryStore(tmp_path / "all-empty.sqlite3")
    with store._write() as db:
        db.execute("INSERT INTO quests(quest_ref, observed_at, next_scan_at) VALUES ('quest-1', 100.0, 1000.0)")
        db.execute(
            "INSERT INTO nodes(quest_ref, node_key, source_hash, source_revision, node_json, status) "
            "VALUES ('quest-1', ?, ?, 1, ?, 'pending')",
            (empty_node["node_key"], empty_node["source_hash"], json.dumps(empty_node, ensure_ascii=False)),
        )

    class _StaticReader:
        def quest_refs(self):
            return []  # Don't re-sync; let service claim the pending all-empty batch!

        def read(self, quest_ref):
            return [deepcopy(empty_node)]

    service = TimelineSummaryService(store, _StaticReader(), lambda: adapter, clock=lambda: 100.0)
    service._next_scan["quest-1"] = 1000.0
    assert service.process_once() is True
    assert runner.calls == []
    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        q = db.execute("SELECT native_session_ref, session_call_count FROM quests WHERE quest_ref='quest-1'").fetchone()
        assert q["native_session_ref"] is None
        assert q["session_call_count"] == 0
        j = db.execute("SELECT status, native_session_ref FROM jobs").fetchone()
        assert j["status"] == "completed"
        assert j["native_session_ref"] is None
    row = store.query("quest-1")["nodes"][0]
    assert row["status"] == "ready"
    assert row["summary_kind"] == "insufficient_evidence"


def test_mixed_batch_empty_stage_and_non_empty_failure_merges_settlement_without_30s_loop(tmp_path: Path):
    """When a mixed batch's non-empty node fails validation, settled empty stages merge into error.summaries
    so TimelineSummaryStore.publish passes full coverage with zero 30s defer loop (including recovery)."""
    empty_node = _make_empty_stage_node()
    q_node = _make_non_empty_question_node()
    # Non-empty node fails validation (cites foreign source_ref)
    bad_non_empty = {
        "summaries": [
            {
                "node_key": q_node["node_key"],
                "summary": "引用了不属于该节点的来源。",
                "summary_kind": "process",
                "milestone": False,
                "source_refs": ["foreign-source-ref"],
            }
        ]
    }
    runner = _HashlessRecorderRunner(bad_non_empty)
    adapter = CodexTimelineSummaryAdapter(tmp_path / "p-mixed", process_runner=runner, channels=runner.channels)

    store = TimelineSummaryStore(tmp_path / "mixed-fail.sqlite3")
    with store._write() as db:
        db.execute("INSERT INTO quests(quest_ref, observed_at, next_scan_at) VALUES ('quest-1', 100.0, 1000.0)")
        for n in (empty_node, q_node):
            db.execute(
                "INSERT INTO nodes(quest_ref, node_key, source_hash, source_revision, node_json, status) "
                "VALUES ('quest-1', ?, ?, 1, ?, 'pending')",
                (n["node_key"], n["source_hash"], json.dumps(n, ensure_ascii=False)),
            )

    class _StaticReader:
        def quest_refs(self):
            return []

        def read(self, quest_ref):
            return [deepcopy(empty_node), deepcopy(q_node)]

    service = TimelineSummaryService(store, _StaticReader(), lambda: adapter, clock=lambda: 100.0)
    service._next_scan["quest-1"] = 1000.0
    # Process mixed batch: empty stage skipped before model call, non-empty fails validation
    assert service.process_once() is True
    assert len(runner.calls) == 1
    # Verify model was ONLY asked about the non-empty node!
    prompt_payload = json.loads(runner.calls[0][1].rsplit("\n", 1)[1])
    assert [n["node_key"] for n in prompt_payload["nodes"]] == [q_node["node_key"]]

    # Verify publish SUCCEEDED (no timeline_summary_settlement_invalid, no active deferred job!)
    assert service.last_error == "timeline_summary_output_invalid"
    rows = {r["node_key"]: r for r in store.query("quest-1")["nodes"]}
    assert rows[empty_node["node_key"]]["status"] == "ready"
    assert rows[empty_node["node_key"]]["summary_kind"] == "insufficient_evidence"
    assert rows[q_node["node_key"]]["status"] == "failed"

    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        active_jobs = db.execute("SELECT * FROM jobs WHERE status='active'").fetchall()
        assert active_jobs == [], "Active job must be settled, not stuck in 30s defer loop!"
        queued = db.execute("SELECT request_json FROM jobs WHERE status='queued'").fetchall()
        assert len(queued) == 1
        retry_nodes = json.loads(queued[0]["request_json"])["nodes"]
        assert [n["node_key"] for n in retry_nodes] == [q_node["node_key"]]

    # Also verify crash recovery (recover_summaries) on mixed batch merges settled empty stage!
    job_dict = {
        "quest_ref": "quest-1",
        "job_ref": "mixed-recover-job",
        "native_session_ref": None,
        "observed_at": 100.0,
        "output_language": "zh",
        "nodes": [empty_node, q_node],
    }
    rec_runner = _HashlessRecorderRunner(bad_non_empty)
    rec_adapter = CodexTimelineSummaryAdapter(tmp_path / "p-mixed-rec", process_runner=rec_runner, channels=rec_runner.channels)
    with pytest.raises(TimelineSummaryBatchError) as orig_err:
        rec_adapter.summarize(**job_dict)
    assert [s["node_key"] for s in orig_err.value.summaries] == [empty_node["node_key"]]
    assert set(orig_err.value.failures) == {q_node["node_key"]}

    restarted_adapter = CodexTimelineSummaryAdapter(
        tmp_path / "p-mixed-rec", process_runner=_HashlessRecorderRunner({"summaries": []}), channels=rec_runner.channels
    )
    with pytest.raises(TimelineSummaryBatchError) as rec_err:
        restarted_adapter.recover_summaries(job_dict)
    assert [s["node_key"] for s in rec_err.value.summaries] == [empty_node["node_key"]]
    assert set(rec_err.value.failures) == {q_node["node_key"]}


# ---------------------------------------------------------------------------
# 6. Skill document alignment (D21)
# ---------------------------------------------------------------------------


def test_research_recorder_skill_aligned_with_t12a2_contract():
    """skills/research-recorder/SKILL.md matches 5-field output, 16/64 KiB, M1/M2, 4+2 & escalation."""
    skill_path = Path(__file__).parents[1] / "src/meta_research/skills/research-recorder/SKILL.md"
    raw = skill_path.read_bytes()
    assert len(raw) <= 6144
    body = raw.decode("utf-8")
    assert "5 字段" in body
    assert "source_hash" not in body
    assert "offset_unit" not in body
    assert "4096" not in body
    assert "16384" in body or "16 KiB" in body
    assert "65536" in body or "64 KiB" in body
    assert "M1" in body and "M2" in body
    assert "technical_blocker" in body and "cancelled" in body
    assert "brief_reports" in body and "escalation" in body
    assert "不等于失败" in body or "非失败" in body or "绝不" in body
    assert "is_latest_epoch" in body


# ---------------------------------------------------------------------------
# 7. Razor Adjudicator Bucket-1 regressions (#1, #3, #4, #5, #6, #7)
# ---------------------------------------------------------------------------


def test_razor_f1_hide_material_purges_summary_and_session_blocks_inflight_restore(tmp_path: Path):
    """Hiding a material clears prior summary & native session and blocks in-flight jobs from restoring either,
    while normal non-privacy research progress preserves previous_summary and native session."""
    store = TimelineSummaryStore(tmp_path / "f1-privacy.sqlite3")

    def _cycle_node(mat_refs: list[str], extra_rev: int = 1) -> dict:
        sources = [
            {
                "ref": "cycle-1",
                "label": "本轮研究重点",
                "binding": {"kind": "cycle", "cycle_ref": "cycle-1", "question_ref": "q-1", "ordinal": 1},
            },
            {
                "ref": "constraint-1",
                "label": "人类确认指导与材料",
                "binding": {
                    "kind": "human_guidance",
                    "constraint_ref": "constraint-1",
                    "revision": extra_rev,
                    "guidance_hash": "1" * 64,
                    "material_refs": list(mat_refs),
                },
            },
        ]
        return {
            "node_key": "cycle:cycle-1",
            "kind": "cycle",
            "quest_ref": "quest-1",
            "question_ref": "q-1",
            "cycle_ref": "cycle-1",
            "source_hash": canonical_hash({"mats": mat_refs, "rev": extra_rev}),
            "sources": sources,
        }

    # Initial sync with M1 & M2 visible; publish summary mentioning M2 under native session "sess-with-m2"
    store.sync("quest-1", [_cycle_node(["M1", "M2"], extra_rev=1)], now=100.0)
    job1 = store.claim(100.0, "zh")
    assert job1 is not None
    store.publish(
        job1,
        [
            {
                "node_key": "cycle:cycle-1",
                "source_hash": job1["nodes"][0]["source_hash"],
                "summary": "依据 M1 和机密材料 M2 完成初步核查。",
                "summary_kind": "process",
                "milestone": False,
                "source_refs": ["cycle-1", "constraint-1"],
            }
        ],
        "sess-with-m2",
        now=101.0,
    )

    # Normal non-privacy update (e.g., guidance revision bump with same/expanded materials) preserves summary & session
    store.sync("quest-1", [_cycle_node(["M1", "M2"], extra_rev=2)], now=110.0)
    inflight_job = store.claim(110.0, "zh")
    assert inflight_job is not None
    assert inflight_job["native_session_ref"] == "sess-with-m2"
    assert inflight_job["nodes"][0]["previous_summary"] == "依据 M1 和机密材料 M2 完成初步核查。"

    # While inflight_job is running, user hides M2 -> material_refs contracts ["M1", "M2"] -> ["M1"]
    store.sync("quest-1", [_cycle_node(["M1"], extra_rev=2)], now=120.0)

    # Immediately purged: summary is NULL, native session cleared, privacy_epoch incremented
    after_hide = store.query("quest-1")["nodes"][0]
    assert after_hide["summary"] is None
    assert after_hide["status"] == "pending"
    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        qrow = db.execute(
            "SELECT native_session_ref, session_call_count, privacy_epoch FROM quests WHERE quest_ref='quest-1'"
        ).fetchone()
        assert qrow["native_session_ref"] is None
        assert qrow["session_call_count"] == 0
        assert qrow["privacy_epoch"] == 1

    # Stale inflight_job finishes and attempts to publish old summary & old native session -> MUST BE BLOCKED!
    store.publish(
        inflight_job,
        [
            {
                "node_key": "cycle:cycle-1",
                "source_hash": inflight_job["nodes"][0]["source_hash"],
                "summary": "旧批次残留机密材料 M2 摘要。",
                "summary_kind": "process",
                "milestone": False,
                "source_refs": ["cycle-1", "constraint-1"],
            }
        ],
        "sess-with-m2",
        now=125.0,
    )
    after_stale = store.query("quest-1")["nodes"][0]
    assert after_stale["summary"] is None, "Stale in-flight job must not restore hidden material summary!"
    assert after_stale["status"] == "pending"
    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        qrow = db.execute(
            "SELECT native_session_ref, session_call_count FROM quests WHERE quest_ref='quest-1'"
        ).fetchone()
        assert qrow["native_session_ref"] is None, "Stale in-flight job must not resurrect poisoned native session!"
        assert qrow["session_call_count"] == 0

    # Fresh job starts cleanly with no native_session_ref and no previous_summary, and publishes cleanly
    fresh_job = store.claim(130.0, "zh")
    assert fresh_job is not None
    assert fresh_job["native_session_ref"] is None
    assert fresh_job["nodes"][0]["previous_summary"] is None
    store.publish(
        fresh_job,
        [
            {
                "node_key": "cycle:cycle-1",
                "source_hash": fresh_job["nodes"][0]["source_hash"],
                "summary": "依据当前可见材料 M1 整理进展。",
                "summary_kind": "process",
                "milestone": False,
                "source_refs": ["cycle-1", "constraint-1"],
            }
        ],
        "sess-clean-new",
        now=135.0,
    )
    final_node = store.query("quest-1")["nodes"][0]
    assert final_node["status"] == "ready"
    assert final_node["summary"] == "依据当前可见材料 M1 整理进展。"
    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        qrow = db.execute("SELECT native_session_ref, session_call_count FROM quests WHERE quest_ref='quest-1'").fetchone()
        assert qrow["native_session_ref"] == "sess-clean-new"
        assert qrow["session_call_count"] == 1


def test_razor_f3_paused_quest_visibility_toggle_survives_restart_before_poll_and_during_delay(tmp_path: Path):
    """Hiding material on a paused Quest survives daemon restarts both before feed poll and during wake delay."""
    runtime = _runtime(
        tmp_path / "f3-rt",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_DeterministicPlanSkill(no_gap=False),
    )
    try:
        quest_a = _create_named_quest(runtime, "f3-paused").quest_ref
        mat_dir = tmp_path / "f3-mats"
        mat_dir.mkdir()
        m1_file = mat_dir / "protocol_v1.txt"
        m1_file.write_text("Protocol v1.\n", encoding="utf-8")

        hc = runtime.owners.human_collaboration
        sel_m1 = runtime.root_workspaces.server_files.inspect(str(m1_file.resolve()))
        guidance = hc.submit_human_guidance(
            quest_ref=quest_a,
            original_text="Check protocol v1.",
            strength=3,
            idempotency_key="f3-guide-1",
            work_materials={
                "receiver": hc.material_receiver("quest", quest_a),
                "selections": [sel_m1],
                "description": "Protocol v1 material",
            },
            semantic_scope={"kind": "quest", "quest_ref": quest_a},
        )
        constraint_ref = guidance["constraint_ref"]
        ref_m1 = hc.query_quest_work_materials(quest_a)[0]["reference_ref"]

        reader = TimelineSummarySourceReader(runtime)
        store_path = tmp_path / "f3-recorder" / "summaries.sqlite3"
        now = [100.0]

        class _StubProvider:
            def reconcile_job(self, job_ref):
                return "absent"

            def summarize(self, *, quest_ref, nodes, native_session_ref, job_ref, output_language="zh", observed_at=0.0):
                return (
                    [
                        {
                            "node_key": n["node_key"],
                            "source_hash": n["source_hash"],
                            "summary": f"摘要 {n['node_key']}",
                            "summary_kind": "process",
                            "milestone": False,
                            "source_refs": [n["sources"][0]["ref"]],
                        }
                        for n in nodes
                    ],
                    "sess-f3-1",
                )

            def finish_job(self, job_ref):
                pass

        # 1) Initial run scans Quest A, summarizes it, and persists last_feed_revision
        svc1 = TimelineSummaryService(TimelineSummaryStore(store_path), reader, _StubProvider, clock=lambda: now[0])
        assert svc1.process_once() is True
        assert TimelineSummaryStore(store_path).get_last_feed_revision() is not None

        # Suspend Quest A so is_quest_active(quest_a) is False
        with runtime._database.write() as conn:
            conn.execute(
                text("UPDATE ae_foreground_heads SET status='suspended' WHERE quest_ref=:q"),
                {"q": quest_a},
            )
        assert reader.is_quest_active(quest_a) is False

        # 2) Hide M1 while recorder daemon is stopped (before poll!)
        hc.set_work_material_visibility(ref_m1, visible_to_agents=False)

        # Restart #1 at t=120.0: polls durable_feed from persisted last_feed_revision, schedules wake at t=130.0
        now[0] = 120.0
        svc2 = TimelineSummaryService(TimelineSummaryStore(store_path), reader, _StubProvider, clock=lambda: now[0])
        svc2.process_once()
        due_at, _, wake_pending = TimelineSummaryStore(store_path).scan_state(quest_a)
        assert wake_pending is True
        assert due_at == pytest.approx(130.0)

        # 3) Restart #2 DURING the 10s delay window, then wake at t=135.0 (> due_at=130.0)
        now[0] = 135.0
        svc3 = TimelineSummaryService(TimelineSummaryStore(store_path), reader, _StubProvider, clock=lambda: now[0])
        assert svc3.process_once() is True

        # Verify paused Quest A WAS refreshed, M1 removed from binding, and wake_pending cleared!
        _, _, wake_after = TimelineSummaryStore(store_path).scan_state(quest_a)
        assert wake_after is False
        with sqlite3.connect(store_path) as db:
            db.row_factory = sqlite3.Row
            cycle_row = db.execute(
                "SELECT node_json FROM nodes WHERE quest_ref=? AND node_key LIKE 'cycle:%'",
                (quest_a,),
            ).fetchone()
            cycle_parsed = json.loads(cycle_row["node_json"])
            guide_src = next(s for s in cycle_parsed["sources"] if s["ref"] == constraint_ref)
            assert guide_src["binding"]["material_refs"] == []
    finally:
        runtime.close()


def test_razor_f4_frozen_reasoning_strips_post_scan_human_completion_decision(tmp_path: Path):
    """Post-scan hc_quest_completion_contexts decision must not leak into frozen Reasoning inline facts or read_source."""
    from test_public_quest_completion import (
        _accepted_candidate,
        _completion_runtime,
        _finish_reasoning_stage,
        _tick_completion,
    )

    runtime = _completion_runtime(tmp_path / "f4-rt")
    try:
        quest, _accepted, decision, binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        _finish_reasoning_stage(runtime)

        reader = TimelineSummarySourceReader(runtime)
        # Scan BEFORE any human completion decision exists
        frozen_nodes = reader.read(quest_ref)
        reasoning_node = next(n for n in frozen_nodes if n["kind"] == "stage" and n["stage"] == "reasoning")
        cycle_node = next(n for n in frozen_nodes if n["kind"] == "cycle")
        reasoning_art_ref = next(
            s["ref"]
            for s in reasoning_node["sources"]
            if (s.get("binding") or {}).get("kind") == "artifact" and (s.get("binding") or {}).get("stage") == "reasoning"
        )

        # NOW human confirms completion AFTER scan!
        runtime.quest_completion.start(
            source_outcome_ref=str(decision.outcome_ref),
            candidate_completion_ref=str(binding["transition_ref"]),
            idempotency_key="f4-comp-start",
        )
        previewed = _tick_completion(runtime, "human_collaboration")
        preview = previewed["human_confirmation"]["preview"]
        runtime.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview["ref"]),
            preview_hash=str(preview["hash"]),
            decision="confirmed",
            idempotency_key="f4-comp-confirm",
        )

        # Frozen Reasoning inline_research_facts & read_source MUST NOT expose post-scan human_decision!
        facts = reader.inline_research_facts(quest_ref, frozen_nodes)
        r_facts = facts[reasoning_node["node_key"]]["reasoning"]
        c_facts = facts[cycle_node["node_key"]]["reasoning"]
        assert "human_decision" not in r_facts
        assert "human_decision" not in c_facts

        art_detail = reader.read_source(quest_ref, reasoning_node, reasoning_art_ref)
        assert "human_decision" not in (art_detail.get("transition") or {})
    finally:
        runtime.close()


def test_razor_f5_rejected_completion_context_uses_foreground_epoch_for_reassessment_pending(tmp_path: Path):
    """Rejected completion context storing authoritative `foreground_epoch` marks epoch N pending
    and clears `reassessment_pending` once epoch N+1 Reasoning commits, allowing accepted_conclusion."""
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from meta_research.reasoning_skill import ReasoningSkillDraft
    from test_public_quest_completion import (
        _CandidateCompletionReasoningSkill,
        _DeterministicDraftingAdapter,
        _DeterministicProbe,
        _NoViableIdeaSkill,
        _accepted_candidate,
        _finish_reasoning_stage,
        _tick_completion,
    )

    class _PerEpochCompletionReasoningSkill(_CandidateCompletionReasoningSkill):
        def generate_draft(self, request):
            self._freeze_primary_guidance(request)
            return ReasoningSkillDraft(
                draft=self._output(request),
                primary_session_ref=request.native_session_ref
                or f"completion-reasoning-primary-e{request.foreground_epoch}",
                adapter_kind="test_deterministic",
            )

    drafting = _DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "f5-rt"),
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        host_compute_probe=_DeterministicProbe(),
        idea_skill_provider=_NoViableIdeaSkill(),
        reasoning_skill_provider=_PerEpochCompletionReasoningSkill(),
    )
    try:
        quest, _accepted, decision, binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        _finish_reasoning_stage(runtime)

        # Reject epoch-N completion via real HC owner (writes authoritative `foreground_epoch` into source_json)
        runtime.quest_completion.start(
            source_outcome_ref=str(decision.outcome_ref),
            candidate_completion_ref=str(binding["transition_ref"]),
            idempotency_key="f5-comp-start",
        )
        previewed = _tick_completion(runtime, "human_collaboration")
        preview = previewed["human_confirmation"]["preview"]
        runtime.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview["ref"]),
            preview_hash=str(preview["hash"]),
            decision="rejected",
            idempotency_key="f5-comp-reject",
        )
        assert runtime.quest_completion.process_once() is True

        # Sanity-check the real DB row uses `foreground_epoch` and NOT `epoch`
        with runtime._database.read() as conn:
            src_json = conn.execute(
                text("SELECT source_json FROM hc_quest_completion_contexts WHERE quest_ref=:q"),
                {"q": quest_ref},
            ).scalar_one()
        src_obj = json.loads(src_json)
        assert isinstance(src_obj.get("foreground_epoch"), int)
        assert "epoch" not in src_obj

        reader = TimelineSummarySourceReader(runtime)
        # Before epoch N+1 commits: reassessment_pending MUST be True
        nodes_pending = reader.read(quest_ref)
        r_pending = next(n for n in nodes_pending if n["kind"] == "stage" and n["stage"] == "reasoning")
        assert r_pending.get("reassessment_pending") is True

        # Now commit epoch N+1 Reasoning on the same cycle via real Owners!
        for _ in range(15):
            view = runtime.reasoning_stage.query_current()
            if view["stage_commit"] is not None:
                break
            assert runtime.reasoning_stage.process_once()
        else:
            raise AssertionError("Epoch N+1 Reasoning did not commit")

        # After epoch N+1 commits: reassessment_pending MUST clear to False and latest artifact allows accepted_conclusion!
        nodes_reassessed = reader.read(quest_ref)
        r_reassessed = next(n for n in nodes_reassessed if n["kind"] == "stage" and n["stage"] == "reasoning")
        assert r_reassessed.get("reassessment_pending") is not True
        r_artifacts = [
            s for s in r_reassessed["sources"]
            if (s.get("binding") or {}).get("kind") == "artifact" and (s.get("binding") or {}).get("stage") == "reasoning"
        ]
        assert len(r_artifacts) >= 2
        latest_art = r_artifacts[-1]
        assert latest_art["binding"]["is_latest_epoch"] is True
        assert latest_art["binding"]["reassessment_pending"] is False

        # Provider MUST accept summary_kind="accepted_conclusion" citing latest epoch N+1 artifact!
        ok_runner = _HashlessRecorderRunner(
            {
                "summaries": [
                    {
                        "node_key": r_reassessed["node_key"],
                        "summary": "经人类驳回重评后，最新纪元形成正式比较结论。",
                        "summary_kind": "accepted_conclusion",
                        "milestone": True,
                        "source_refs": [latest_art["ref"]],
                    }
                ]
            }
        )
        rows, _ = CodexTimelineSummaryAdapter(
            tmp_path / "f5-prov", process_runner=ok_runner, channels=ok_runner.channels
        ).summarize(
            quest_ref=quest_ref,
            nodes=[r_reassessed],
            native_session_ref=None,
            job_ref="job-f5-ok",
            observed_at=100.0,
        )
        assert rows[0]["summary_kind"] == "accepted_conclusion"
    finally:
        runtime.close()


def test_razor_f6_plan_bundle_reasoning_honest_projection_and_truncation_markers(tmp_path: Path):
    """Plan/Bundle preserve all legal 25+ items without silent drop at 16/24; >64 and Reasoning >6 targets expose totals & flags."""
    from meta_research.timeline_summary_sources import (
        _extract_frozen_bundle_facts,
        _extract_frozen_plan_facts,
    )

    plan_25 = _extract_frozen_plan_facts(
        {
            "status": "accepted",
            "content": {
                "rationale": "Full 25-brief plan.",
                "obligations": [
                    {"key": f"O{i}", "statement": f"Obligation {i}", "status": "covered"} for i in range(1, 26)
                ],
                "work_briefs": [
                    {"key": f"W{i}", "goal": f"Goal {i}", "obligation_keys": [f"O{i}"]} for i in range(1, 26)
                ],
                "bundle_disposition": "work_required",
            },
        }
    )
    assert len(plan_25["obligations"]) == 25
    assert len(plan_25["work_briefs"]) == 25
    assert plan_25["work_briefs"][-1]["key"] == "W25"
    assert "work_briefs_truncated" not in plan_25

    plan_reader = {"operation_id": READ_SOURCE, "arguments": {"node_key": "stage:c1:plan", "source_ref": "plan-art-1"}}
    plan_70 = _extract_frozen_plan_facts(
        {
            "status": "accepted",
            "content": {
                "rationale": "Oversized 70-brief plan.",
                "obligations": [
                    {"key": f"O{i}", "statement": f"Obligation {i}", "status": "covered"} for i in range(1, 71)
                ],
                "work_briefs": [
                    {"key": f"W{i}", "goal": f"Goal {i}", "obligation_keys": [f"O{i}"]} for i in range(1, 71)
                ],
                "bundle_disposition": "work_required",
            },
        },
        reader=plan_reader,
    )
    assert len(plan_70["obligations"]) == 64
    assert plan_70["obligations_total"] == 70
    assert plan_70["obligations_truncated"] is True
    assert len(plan_70["work_briefs"]) == 64
    assert plan_70["work_briefs_total"] == 70
    assert plan_70["work_briefs_truncated"] is True
    assert plan_70["detail_reader"] == plan_reader

    bundle_25 = _extract_frozen_bundle_facts(
        {
            "status": "accepted",
            "content": {
                "disposition": "completed",
                "formal_plan_ref": "plan-1",
                "brief_reports": [
                    {"brief_key": f"W{i}", "execution": "completed", "note": "ok"} for i in range(1, 25)
                ]
                + [{"brief_key": "W25", "execution": "not_executed", "note": "Critical control skipped due to missing calibration."}],
                "notes": "24 completed, W25 unexecuted.",
                "escalation": None,
            },
        }
    )
    assert len(bundle_25["brief_reports"]) == 25
    assert bundle_25["brief_reports"][-1]["brief_key"] == "W25"
    assert bundle_25["brief_reports"][-1]["execution"] == "not_executed"
    assert "brief_reports_truncated" not in bundle_25

    bundle_reader = {"operation_id": READ_SOURCE, "arguments": {"node_key": "stage:c1:bundle", "source_ref": "bundle-art-1"}}
    bundle_70 = _extract_frozen_bundle_facts(
        {
            "status": "accepted",
            "content": {
                "disposition": "completed",
                "formal_plan_ref": "plan-1",
                "brief_reports": [
                    {"brief_key": f"W{i}", "execution": "completed", "note": "ok"} for i in range(1, 71)
                ],
                "notes": "70 briefs.",
                "escalation": None,
            },
        },
        reader=bundle_reader,
    )
    assert len(bundle_70["brief_reports"]) == 64
    assert bundle_70["brief_reports_total"] == 70
    assert bundle_70["brief_reports_truncated"] is True
    assert bundle_70["detail_reader"] == bundle_reader

    # Real SQLite runtime with 8 targets -> stage:reasoning MUST expose targets_total=8 & targets_truncated=True!
    from test_r8_batch_d_regressions import _r8_exact_raw_bytes_normal_finalization

    runtime, handle, _manifest, _commit = _r8_exact_raw_bytes_normal_finalization(tmp_path / "f6-rt")
    try:
        with runtime._database.write() as conn:
            t_info = conn.execute(
                text(
                    "SELECT g.quest_ref, g.cycle_ref, g.graph_ref "
                    "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "WHERE t.target_ref = :tref"
                ),
                {"tref": handle.target_ref},
            ).first()
            quest_ref, cycle_ref, graph_ref = str(t_info.quest_ref), str(t_info.cycle_ref), str(t_info.graph_ref)
            max_ord = int(
                conn.execute(
                    text("SELECT COALESCE(MAX(ordinal), 0) FROM rg_targets WHERE graph_ref = :g"),
                    {"g": graph_ref},
                ).scalar_one()
            )
            for idx in range(1, 8):
                _seed_target_with_graph(
                    conn,
                    graph_ref=graph_ref,
                    target_ref=f"t_extra_{idx}",
                    target_key=f"extra_case_{idx}",
                    ordinal=max_ord + idx,
                )

        reader = TimelineSummarySourceReader(runtime)
        nodes = reader.read(quest_ref)
        facts = reader.inline_research_facts(quest_ref, nodes)
        r_facts = facts[f"stage:{cycle_ref}:reasoning"]
        assert len(r_facts["targets"]) == 6
        assert r_facts["targets_total"] == 8
        assert r_facts["targets_truncated"] is True
    finally:
        runtime.close()


def test_razor_f7_terminal_target_read_source_never_leaks_64hex_hashes_or_internal_receipts(tmp_path: Path):
    """read_source on TechnicalBlocker, GoalWorkDisposition, and SemanticBarrier handoffs emits zero 64-hex hashes or internal receipts."""
    from test_r8_batch_d_regressions import _r8_exact_raw_bytes_normal_finalization

    runtime, handle, _manifest, _commit = _r8_exact_raw_bytes_normal_finalization(tmp_path / "f7-rt")
    hex64_re = re.compile(r"\b[0-9a-fA-F]{64}\b")
    try:
        with runtime._database.write() as conn:
            t_info = conn.execute(
                text(
                    "SELECT g.quest_ref, g.cycle_ref, g.graph_ref "
                    "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "WHERE t.target_ref = :tref"
                ),
                {"tref": handle.target_ref},
            ).first()
            quest_ref, cycle_ref, graph_ref = str(t_info.quest_ref), str(t_info.cycle_ref), str(t_info.graph_ref)
            max_ord = int(
                conn.execute(
                    text("SELECT COALESCE(MAX(ordinal), 0) FROM rg_targets WHERE graph_ref = :g"),
                    {"g": graph_ref},
                ).scalar_one()
            )
            for idx, (tref, tkey) in enumerate(
                [("t_f7_tech", "f7_tech"), ("t_f7_disp", "f7_disp"), ("t_f7_sem", "f7_sem")], start=1
            ):
                _seed_target_with_graph(
                    conn, graph_ref=graph_ref, target_ref=tref, target_key=tkey, ordinal=max_ord + idx
                )

            _seed_handoff(
                conn,
                manifest_ref="hm_f7_tech",
                target_ref="t_f7_tech",
                terminal_obj={
                    **projection_plain_value(
                        TechnicalBlocker(
                            target_ref="t_f7_tech",
                            target_run_ref="trun_f7_tech",
                            execution_attempt_ref="att_f7_tech",
                            execution_fence_ref="fence_f7_tech",
                            blocker_ref="blk_f7",
                            blocker_receipt=ReceiptProof(
                                receipt_ref="rcpt_blk_f7",
                                subject_ref="blk_f7",
                                verified=True,
                                currentness_known=True,
                                current=True,
                            ),
                            reason="GPU driver reset mid-run.",
                            recovery_ready=False,
                            origin="system",
                            attempted_work="Running step 100.",
                        )
                    ),
                    "kind": "technical_blocker",
                    "asset_manifest_sha256": "a" * 64,
                },
            )
            _seed_handoff(
                conn,
                manifest_ref="hm_f7_disp",
                target_ref="t_f7_disp",
                terminal_obj={
                    "kind": "goal_work_disposition",
                    "target_ref": "t_f7_disp",
                    "goal_work_intent_ref": "intent_f7_1",
                    "decision_kind": "stop",
                    "reason": "Stopped cleanly after goal evolution.",
                    "goal_revision_receipt_ref": "rcpt_grev_f7",
                    "goal_revision_receipt_hash": "b" * 64,
                    "external_reconciliations": [{"receipt": "rcpt_ext_f7", "hash": "c" * 64}],
                },
            )
            _seed_handoff(
                conn,
                manifest_ref="hm_f7_sem",
                target_ref="t_f7_sem",
                terminal_obj=SemanticBarrier(
                    target_ref="t_f7_sem",
                    target_run_ref="trun_f7_sem",
                    execution_attempt_ref="att_f7_sem",
                    execution_fence_ref="fence_f7_sem",
                    experiment_keys=("W1",),
                    reason="Control cohort violates independence.",
                    route_dispositions=(
                        RouteDisposition(
                            disposition_ref="rd_f7",
                            route_ref="route_f7",
                            experiment_keys=("W1",),
                            outcome="blocked",
                            required_changes=("Use stratified split.",),
                            evidence_refs=("ev_f7",),
                        ),
                    ),
                    attempted_work="Evaluated independence diagnostics.",
                    evidence_refs=("ev_f7",),
                    required_changes=("Use stratified split.",),
                ),
                semantic_barrier_fact_ref="sb_f7",
            )

        reader = TimelineSummarySourceReader(runtime)
        nodes = reader.read(quest_ref)
        for tref, sref in [("t_f7_tech", "hm_f7_tech"), ("t_f7_disp", "hm_f7_disp"), ("t_f7_sem", "hm_f7_sem")]:
            node = next(n for n in nodes if n["node_key"] == f"target:{cycle_ref}:{tref}")
            detail = reader.read_source(quest_ref, node, sref)
            serialized = json.dumps(detail, ensure_ascii=False)
            assert not hex64_re.search(serialized), f"Leaked 64-hex hash in {tref}: {serialized}"
            assert "terminal" not in detail
            assert "goal_work_disposition" not in detail
            assert "blocker_receipt" not in serialized
            assert "asset_manifest_sha256" not in serialized
            assert "goal_revision_receipt_hash" not in serialized
            assert "goal_revision_receipt_ref" not in serialized
            assert "external_reconciliations" not in serialized
            assert detail["outcome_card"]["target_ref"] == tref
            if tref == "t_f7_sem":
                assert detail["route_dispositions"] == [
                    {
                        "route_ref": "route_f7",
                        "experiment_keys": ["W1"],
                        "outcome": "blocked",
                        "required_changes": ["Use stratified split."],
                        "evidence_refs": ["ev_f7"],
                    }
                ]
    finally:
        runtime.close()
