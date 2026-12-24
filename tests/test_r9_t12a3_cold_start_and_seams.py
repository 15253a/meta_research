"""Ticket #12a-3: 6-scenario cold-start golden flows & #12a-1/#12a-2/#12a-3 cross-seam tests.

All tests run against real SQLite persistence, real ``build_rg_overview``, and
real ``SemanticMcpGateway`` JSON-RPC dispatch (zero mock shortcuts bypassing
gateway validation).
"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re

import pytest
from sqlalchemy import text

from meta_research.bundle_protocol import (
    ReceiptProof,
    RouteDisposition,
    SemanticBarrier,
    TechnicalBlocker,
    UnlaunchedTargetCancellation,
    projection_plain_value,
)
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.research_overview import ResearchOverviewReader
from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
from meta_research.root_capabilities import root_operation_catalog
from meta_research.semantic_owner_gateway import ROOT_AGENT_COMMON_OPERATION_IDS
from meta_research.target_run_finalizer import TargetRunFinalizer
from meta_research.timeline_summary_sources import TimelineSummarySourceReader

from test_companion_authorization_revocation import revoke_quest_authority
from test_completed_workspace_cleanup import _cleanup_runtime, _next_foreground, _target_cleanup
from test_dataset_effect_scope_recovery import _scope
from test_formal_run_snapshots import _scenario
from test_public_bundle_stage import _finish_plan_stage
from test_public_plan_stage import (
    _DeterministicIdeaSkill,
    _DeterministicPlanSkill,
)
from test_public_reasoning_stage import (
    _DeterministicReasoningSkill,
    _confirm_deepfetch_quest,
    _reasoning_runtime,
)
from test_r9_t11_baselines_human_and_scope import _qual_plan_patch
from test_r9_t12a2_recorder import _seed_handoff, _seed_target_with_graph
from test_research_datasets import _quest
from test_research_notes_and_call_observations import _SystemEvidenceReader
from test_step3_skill_drift_gates import (
    SKILLS_ROOT,
    _INTERNAL_DB_TABLE_RE,
    _RETIRED_TOKENS,
    _ROUTES_SCHEMA_RE,
)
from test_target_root_finalizer import _EvidenceReader, _root_finalizer_fixture
from test_two_cycle_actual_work import _finish_stage, _ready_existing


_HEX64_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", re.IGNORECASE)


def _assert_zero_hex64(value: object, *, path: str = "$") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            k_str = str(k)
            assert not _HEX64_RE.search(k_str), f"64-hex leaked in key at {path}.{k_str}"
            _assert_zero_hex64(v, path=f"{path}.{k_str}")
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_zero_hex64(item, path=f"{path}[{idx}]")
    elif isinstance(value, str):
        assert not _HEX64_RE.search(value), f"64-hex leaked in value at {path}: {value!r}"


class _ColdStartSession:
    """Real SemanticMcpGateway cold-start tracker enforcing <=3 steps, 0 input.invalid, 0 hex64."""

    def __init__(self, gateway, token: str) -> None:
        self._gateway = gateway
        self._token = token
        self._rpc_id = 0
        self.steps = 0
        self.input_invalid_count = 0

    def follow(
        self,
        reader: dict[str, object],
        *,
        overrides: dict[str, object] | None = None,
    ) -> dict[str, object]:
        assert isinstance(reader, dict)
        op_id = reader["operation_id"]
        args = dict(reader.get("arguments") or {})
        if overrides:
            args.update(overrides)
        return self.call(str(op_id), args)

    def call(
        self,
        operation_id: str,
        arguments: dict[str, object] | None = None,
        *,
        expect_error: bool = False,
    ) -> dict[str, object]:
        self._rpc_id += 1
        status, rpc = self._gateway.dispatch(
            self._token,
            {
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": "tools/call",
                "params": {
                    "name": "tools.call",
                    "arguments": {
                        "operation_id": operation_id,
                        "arguments": dict(arguments or {}),
                    },
                },
            },
        )
        assert status == 200 and rpc is not None, f"Unexpected JSON-RPC response: {(status, rpc)}"
        result = rpc["result"]
        payload = result["structuredContent"]
        if not expect_error:
            self.steps += 1
            if result.get("isError") and payload.get("code") == "input.invalid":
                self.input_invalid_count += 1
            assert result.get("isError") is False, f"{operation_id} failed: {payload}"
            assert self.input_invalid_count == 0
            _assert_zero_hex64(payload, path=operation_id)
        else:
            assert result.get("isError") is True, f"Expected error for {operation_id}, got: {payload}"
            _assert_zero_hex64(payload, path=f"{operation_id}:error")
        return payload


def _issue_stage_channel(runtime, *, quest_ref: str, run_ref: str, root_kind: str = "idea"):
    scope = _scope(
        runtime,
        quest_ref=quest_ref,
        run_ref=run_ref,
        root_ref=f"{run_ref}-root",
        root_kind=root_kind,
    )
    ops = tuple(
        sorted(
            root_operation_catalog(
                root_kind,
                common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
                has_quest=True,
            )
        )
    )
    gateway = runtime.harnesses._gateway
    channel, _ = gateway.issue_channel(
        run_ref=scope["run_ref"],
        attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"],
        fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"],
        root_kind=root_kind,
        phase="primary",
        operation_ids=ops,
    )
    return gateway, channel


def _issue_companion_channel(runtime, *, quest_ref: str, run_ref: str):
    session = runtime.owners.human_collaboration.query_companion(f"quest:{quest_ref}")
    scope_dict = {
        "quest_ref": quest_ref,
        "run_ref": run_ref,
        "attempt_ref": f"{run_ref}-attempt",
        "root_session_ref": session["session_ref"],
        "fence_ref": f"{run_ref}-fence",
        "runtime_binding_hash": "e" * 64,
        "generation": 1,
    }
    runtime.owners.agent_runtime.register_external_root_task_scope(
        root_kind="companion",
        root_runtime_scope=scope_dict,
    )
    ops = tuple(
        sorted(
            root_operation_catalog(
                "companion",
                common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
                has_quest=True,
            )
        )
    )
    gateway = runtime.harnesses._gateway
    channel, _ = gateway.issue_channel(
        run_ref=scope_dict["run_ref"],
        attempt_ref=scope_dict["attempt_ref"],
        root_session_ref=scope_dict["root_session_ref"],
        fence_ref=scope_dict["fence_ref"],
        capability_binding_hash=scope_dict["runtime_binding_hash"],
        root_kind="companion",
        phase="companion-turn",
        operation_ids=ops,
    )
    return gateway, channel


class _MultiCycleIdeaSkill(_DeterministicIdeaSkill):
    def __init__(self, *, marker: str = "") -> None:
        super().__init__()
        self._marker = marker

    def generate_draft(self, request):
        draft = super().generate_draft(request)
        doc = dict(draft.draft)
        if self._marker:
            doc["notes"] = f"{doc.get('notes', '')} {self._marker}".strip()
            if isinstance(doc.get("candidates"), list) and doc["candidates"]:
                first = dict(doc["candidates"][0])
                first["rationale"] = f"{first.get('rationale', '')} {self._marker}".strip()
                doc["candidates"] = [first, *doc["candidates"][1:]]
        return replace(
            draft,
            draft=doc,
            primary_session_ref=request.native_session_ref or f"idea-sess-{request.stage_request_ref}",
        )


class _MultiCyclePlanSkill(_DeterministicPlanSkill):
    def __init__(self, *, no_gap: bool = False, marker: str = "") -> None:
        super().__init__(no_gap=no_gap)
        self._marker = marker

    def generate_draft(self, request):
        draft = super().generate_draft(request)
        doc = dict(draft.draft)
        if self._marker:
            doc["rationale"] = f"{doc.get('rationale', '')} {self._marker}".strip()
        return replace(
            draft,
            draft=doc,
            primary_session_ref=request.native_session_ref or f"plan-sess-{request.stage_request_ref}",
        )


class _DistinctTwoCycleReasoningSkill(_DeterministicReasoningSkill):
    """Produces distinct, identifiable Reasoning outcomes across Cycle 1 and Cycle 2."""

    def __init__(self, *, marker: str = "") -> None:
        super().__init__()
        self._count = 0
        self._marker = marker

    def generate_draft(self, request):
        draft = super().generate_draft(request)
        return replace(
            draft,
            primary_session_ref=request.native_session_ref or f"reasoning-sess-{request.stage_request_ref}",
        )

    def _result_parts(self, request):
        outcome, transition = super()._result_parts(request)
        self._count += 1
        suffix = f" {self._marker}" if self._marker else ""
        if self._count == 1:
            outcome = {
                **outcome,
                "essence": f"Cycle 1 baseline measured calibration drift signal at 0.8120.{suffix}",
                "big_picture": f"Cycle 1 established the initial calibration drift benchmark.{suffix}",
            }
            transition = {
                **transition,
                "cycle_focus": f"Cycle 2 warmup calibration drift follow-up{suffix}",
                "entry_stage": "idea",
            }
        else:
            outcome = {
                **outcome,
                "essence": f"Cycle 2 warmup reduced calibration drift signal to 0.8640.{suffix}",
                "big_picture": f"Cycle 2 improved calibration drift across all held-out sessions.{suffix}",
            }
            transition = {
                **transition,
                "cycle_focus": f"Cycle 3 cross-domain validation{suffix}",
                "entry_stage": "idea",
            }
        return outcome, transition


def _run_two_real_cycles(tmp_path: Path, *, marker: str = ""):
    """Run two real Idea -> Plan(no_gap, skipped Bundle) -> Reasoning cycles on real SQLite."""
    runtime = _reasoning_runtime(
        tmp_path / "two-cycles",
        idea_skill=_MultiCycleIdeaSkill(marker=marker),
        plan_skill=_MultiCyclePlanSkill(no_gap=True, marker=marker),
        reasoning_skill=_DistinctTwoCycleReasoningSkill(marker=marker),
    )
    quest = _confirm_deepfetch_quest(runtime)

    # Cycle 1
    _finish_stage(runtime, "idea")
    _finish_stage(runtime, "plan")
    _finish_stage(runtime, "bundle")
    _finish_stage(runtime, "reasoning")

    # Cycle 2 (real foreground transition created by Cycle 1 Reasoning)
    _finish_stage(runtime, "idea")
    _finish_stage(runtime, "plan")
    _finish_stage(runtime, "bundle")
    _finish_stage(runtime, "reasoning")
    return runtime, quest


# ---------------------------------------------------------------------------
# Scenario 1: Single Question comparing multiple Cycles (<= 3 steps)
# ---------------------------------------------------------------------------


def test_cold_start_s1_single_question_compare_multiple_cycles(tmp_path: Path) -> None:
    runtime, quest = _run_two_real_cycles(tmp_path)
    try:
        quest_ref = quest["quest_ref"]
        overview = build_rg_overview(runtime.owners.research_graph, quest_ref=quest_ref, role="stage")
        assert overview["status"] == "ready"
        assert len(json.dumps(overview, ensure_ascii=False).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES
        _assert_zero_hex64(overview, path="rg_overview")

        gateway, channel = _issue_stage_channel(runtime, quest_ref=quest_ref, run_ref="cs-s1")
        cs = _ColdStartSession(gateway, channel.token)

        # Step 1: follow rg_overview.questions.next_reader -> questions.page
        q_page = cs.follow(overview["questions"]["next_reader"])
        assert q_page["total"] >= 1
        q_card = next(item for item in q_page["items"] if item["question_ref"] == quest["question_ref"])
        assert q_card["summary_source"] == "reasoning"

        # Step 2: follow history_reader -> question_history.read(section="cycles") comparing Cycle 1 & Cycle 2
        cycles_view = cs.follow(q_card["history_reader"])
        assert cycles_view["status"] == "accepted"
        assert cycles_view["section"] == "cycles"
        cycles = cycles_view["items"]
        assert len(cycles) >= 2
        c1, c2 = cycles[0], cycles[1]
        assert c1["cycle_ref"] != c2["cycle_ref"]
        assert "0.8120" in (c1["summary"] or "")
        assert "0.8640" in (c2["summary"] or "")
        assert c1["reasoning_reader"] is not None and c2["reasoning_reader"] is not None

        # Step 3: follow Cycle 2's reasoning_reader -> full immutable Reasoning outcome via content.read
        r2_page = cs.follow(c2["reasoning_reader"])
        assert r2_page["complete"] is True
        assert "0.8640" in r2_page["text"]
        assert cs.steps == 3
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Scenario 2: Cross-layer lexical search with >3 hits via more_hits_reader (<= 3 steps)
# ---------------------------------------------------------------------------


def test_cold_start_s2_cross_layer_lexical_search_over_3_hits(tmp_path: Path) -> None:
    marker = "校准漂移 spectral_anchor_x9"
    runtime, quest = _run_two_real_cycles(tmp_path, marker=marker)
    try:
        quest_ref = quest["quest_ref"]
        question_ref = quest["question_ref"]
        overview = build_rg_overview(runtime.owners.research_graph, quest_ref=quest_ref, role="stage")
        _assert_zero_hex64(overview, path="rg_overview")
        gateway, channel = _issue_stage_channel(runtime, quest_ref=quest_ref, run_ref="cs-s2")
        cs = _ColdStartSession(gateway, channel.token)

        # Step 1: lexical search via overview.questions.next_reader with >3 hits -> returns more_hits_reader
        q_page = cs.follow(
            overview["questions"]["next_reader"],
            overrides={"query": "校准漂移 spectral_anchor_x9"},
        )
        assert q_page["total"] == 1
        card = q_page["items"][0]
        assert card["question_ref"] == question_ref
        assert card["matched_hit_count"] > 3
        assert len(card["matched_hits"]) == 3
        more_reader = card.get("more_hits_reader")
        assert isinstance(more_reader, dict)
        assert more_reader["operation_id"] == "research_graph.question_history.read"
        assert more_reader["arguments"]["section"] == "hits"

        # Step 2: follow more_hits_reader (page 1 with limit=3 -> has next_offset)
        hits_p1 = cs.follow(more_reader, overrides={"limit": 3})
        assert hits_p1["status"] == "accepted"
        assert hits_p1["section"] == "hits"
        assert hits_p1["total"] > 3
        assert len(hits_p1["items"]) == 3
        assert hits_p1["next_offset"] == 3

        # Step 3: paginate remaining hits using next_offset + query_revision
        hits_p2 = cs.follow(
            more_reader,
            overrides={"offset": hits_p1["next_offset"], "limit": 20, "query_revision": hits_p1["query_revision"]},
        )
        assert hits_p2["status"] == "accepted"
        all_hits = hits_p1["items"] + hits_p2["items"]
        assert len(all_hits) == hits_p1["total"]
        assert len({h["level"] for h in all_hits}) >= 3
        assert all(isinstance(h.get("reader"), dict) and "operation_id" in h["reader"] for h in all_hits)
        assert cs.steps == 3
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Scenario 3: Cross-cycle finding barrier Targets (semantic_barrier & technical_blocker)
# ---------------------------------------------------------------------------


def test_cold_start_s3_cross_cycle_find_barrier_targets(tmp_path: Path) -> None:
    runtime, quest = _run_two_real_cycles(tmp_path)
    try:
        quest_ref = quest["quest_ref"]
        question_ref = quest["question_ref"]
        h64 = "c" * 64
        with runtime._database.write() as conn:
            cycle_refs = [
                str(r[0])
                for r in conn.execute(
                    text("SELECT cycle_ref FROM ae_cycles WHERE quest_ref = :q ORDER BY created_at ASC"),
                    {"q": quest_ref},
                ).all()
            ]
            assert len(cycle_refs) >= 2
            c1, c2 = cycle_refs[0], cycle_refs[1]
            for g_ref, c_ref, ts in (("graph_cs3_1", c1, 100.0), ("graph_cs3_2", c2, 200.0)):
                fp = conn.execute(
                    text(
                        "SELECT d.decision_ref, d.request_ref, d.run_ref, d.attempt_ref, d.fence_ref, "
                        "d.context_pack_ref, d.plan_content_ref "
                        "FROM rg_formal_plan_decisions d "
                        "JOIN ae_stage_run_requests req ON req.request_ref = d.request_ref "
                        "WHERE req.cycle_ref = :c LIMIT 1"
                    ),
                    {"c": c_ref},
                ).one()
                conn.execute(
                    text(
                        "INSERT INTO rg_target_graphs "
                        "(graph_ref, request_ref, run_ref, attempt_ref, fence_ref, submission_ref, cycle_ref, quest_ref, "
                        " formal_plan_ref, plan_content_ref, plan_document_hash, context_pack_ref, context_pack_hash, "
                        " target_plan_json, target_plan_hash, execution_receipt_ref, execution_receipt_hash, "
                        " receipt_ref, receipt_hash, accepted_at) "
                        "VALUES (:g, :rq, :rn, :at, :fn, :sb, :c, :q, :fp, :pc, :h, :cp, :h, '{}', :h, :er, :h, :rr, :h, :ts)"
                    ),
                    {
                        "g": g_ref, "rq": fp.request_ref, "rn": fp.run_ref, "at": fp.attempt_ref,
                        "fn": fp.fence_ref, "sb": f"sub_{g_ref}", "c": c_ref, "q": quest_ref,
                        "fp": fp.decision_ref, "pc": fp.plan_content_ref, "cp": fp.context_pack_ref,
                        "h": h64, "er": f"exec_{g_ref}", "rr": f"rcpt_{g_ref}", "ts": ts,
                    },
                )
            _seed_target_with_graph(conn, graph_ref="graph_cs3_1", target_ref="t_cs3_sem", target_key="sem_c1", ordinal=1)
            _seed_target_with_graph(conn, graph_ref="graph_cs3_2", target_ref="t_cs3_tech", target_key="tech_c2", ordinal=1)
            _seed_handoff(
                conn,
                manifest_ref="target_handoff_manifest_cs3sem0001",
                target_ref="t_cs3_sem",
                terminal_obj=SemanticBarrier(
                    target_ref="t_cs3_sem",
                    target_run_ref="trun_cs3_sem",
                    execution_attempt_ref="att_cs3_sem",
                    execution_fence_ref="fence_cs3_sem",
                    experiment_keys=("B1",),
                    reason="Control cohort violates stationarity assumption.",
                    route_dispositions=(
                        RouteDisposition(
                            disposition_ref="rd_cs3_1",
                            route_ref="route_cs3_1",
                            experiment_keys=("B1",),
                            outcome="blocked",
                            required_changes=("Switch to non-stationary estimator.",),
                            evidence_refs=(),
                        ),
                    ),
                    attempted_work="Ran stationarity diagnostic across all subjects.",
                    evidence_refs=(),
                    required_changes=("Switch to non-stationary estimator.",),
                ),
                semantic_barrier_fact_ref="sb_fact_cs3_1",
            )
            tech_term = {
                **projection_plain_value(
                    TechnicalBlocker(
                        target_ref="t_cs3_tech",
                        target_run_ref="trun_cs3_tech",
                        execution_attempt_ref="att_cs3_tech",
                        execution_fence_ref="fence_cs3_tech",
                        blocker_ref="blk_cs3_oom",
                        blocker_receipt=ReceiptProof(
                            receipt_ref="rcpt_blk_cs3",
                            subject_ref="blk_cs3_oom",
                            verified=True,
                            currentness_known=True,
                            current=True,
                        ),
                        reason="CUDA OOM exhausted single-target retries.",
                        recovery_ready=False,
                        origin="system",
                        attempted_work="Attempted batch size 64 fine-tuning.",
                    )
                ),
                "kind": "technical_blocker",
            }
            _seed_handoff(
                conn,
                manifest_ref="target_handoff_manifest_cs3tec0002",
                target_ref="t_cs3_tech",
                terminal_obj=tech_term,
            )

        overview = build_rg_overview(runtime.owners.research_graph, quest_ref=quest_ref, role="stage")
        _assert_zero_hex64(overview, path="rg_overview")
        gateway, channel = _issue_stage_channel(runtime, quest_ref=quest_ref, run_ref="cs-s3")

        # Sub-flow A: cold-start to semantic_barrier across cycles in <= 3 steps
        cs_sem = _ColdStartSession(gateway, channel.token)
        q_page = cs_sem.follow(overview["questions"]["next_reader"])
        q_card = next(item for item in q_page["items"] if item["question_ref"] == question_ref)
        sem_page = cs_sem.follow(
            q_card["history_reader"],
            overrides={"section": "targets", "status": "semantic_barrier"},
        )
        assert sem_page["total"] == 1
        sem_card = sem_page["items"][0]
        assert sem_card["target_ref"] == "t_cs3_sem"
        assert sem_card["cycle_ref"] == c1
        assert sem_card["status"] == "semantic_barrier"
        sem_handoff = cs_sem.follow(sem_card["barrier"]["handoff_reader"])
        sem_body = json.loads(sem_handoff["text"])
        assert set(sem_body) <= {
            "target_ref", "status", "barrier", "attempted_work",
            "required_changes", "evidence_refs", "artifact_readers",
        }
        assert sem_body["status"] == "semantic_barrier"
        assert "stationarity" in sem_body["barrier"]["reason"]
        assert cs_sem.steps == 3

        # Sub-flow B: cold-start to technical_blocker across cycles in <= 3 steps
        cs_tech = _ColdStartSession(gateway, channel.token)
        q_page_b = cs_tech.follow(overview["questions"]["next_reader"])
        q_card_b = next(item for item in q_page_b["items"] if item["question_ref"] == question_ref)
        tech_page = cs_tech.follow(
            q_card_b["history_reader"],
            overrides={"section": "targets", "status": "technical_blocker"},
        )
        assert tech_page["total"] == 1
        tech_card = tech_page["items"][0]
        assert tech_card["target_ref"] == "t_cs3_tech"
        assert tech_card["cycle_ref"] == c2
        assert tech_card["status"] == "technical_blocker"
        assert tech_card["barrier"]["origin"] == "system"
        tech_handoff = cs_tech.follow(tech_card["barrier"]["handoff_reader"])
        tech_body = json.loads(tech_handoff["text"])
        assert tech_body["status"] == "technical_blocker"
        assert "CUDA OOM" in tech_body["barrier"]["reason"]
        assert cs_tech.steps == 3
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Scenario 4: From Baseline to reading implementation source code (<= 3 steps)
# ---------------------------------------------------------------------------


def test_cold_start_s4_baseline_to_implementation_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qual_plan_patch(monkeypatch)
    rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "cs-s4")
    try:
        source_code = "def solve_spectral_gap(x: float) -> float:\n    return x * 0.9250\n"
        (ws / "implementation/solver.py").write_text(source_code, encoding="utf-8")
        result_doc = {
            "baseline": {
                "key": "spectral-gap-solver",
                "version": "v1",
                "description": "Spectral gap estimation implementation",
            },
            "runs": [
                {
                    "run_key": "run_solver",
                    "status": "executed",
                    "summary": "Executed spectral gap solver.",
                    "implementation_paths": ["implementation/solver.py"],
                    "evaluations": [
                        {"status": "executed", "summary": "Verified solver convergence.", "metrics": {"AUR": "0.9250"}}
                    ],
                }
            ],
            "notes": "Solver baseline finalized.",
        }
        (ws / "outputs/result.json").write_text(json.dumps(result_doc), encoding="utf-8")
        fin = TargetRunFinalizer(
            lifecycle=lc,
            memory=mem,
            workspace_resolver=rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev),
            measurement_authority=rt.owners.research_graph,
            graph_authority=rt.owners.research_graph,
        ).finalize(handle=handle, evidence=ev)
        assert fin.status == "completed", fin

        with rt.owners.research_graph._database.read() as conn:
            quest_ref = str(
                conn.execute(
                    text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref WHERE t.target_ref = :t"),
                    {"t": handle.target_ref},
                ).scalar_one()
            )

        overview = build_rg_overview(rt.owners.research_graph, quest_ref=quest_ref, role="stage")
        assert overview["baselines"]["count"] >= 1
        _assert_zero_hex64(overview, path="rg_overview")

        gateway, channel = _issue_stage_channel(rt, quest_ref=quest_ref, run_ref="cs-s4")
        cs = _ColdStartSession(gateway, channel.token)

        # Step 1: follow overview.baselines.next_reader -> baselines.page
        b_page = cs.follow(overview["baselines"]["next_reader"])
        b_card = next(
            item for item in b_page["items"] if item.get("method_key") == "spectral-gap-solver"
        )

        # Step 2: baselines.read(section="artifacts") -> find implementation artifact reader
        b_artifacts = cs.follow(b_card["reader"], overrides={"section": "artifacts"})
        assert b_artifacts["status"] == "accepted"
        impl_item = next(
            item
            for item in b_artifacts["result"]["reusable_entities"]["items"]
            if item.get("role") == "implementation"
        )

        # Step 3: follow implementation reader -> read exact source code (via text or read-only access_path)
        impl_view = cs.follow(impl_item["reader"])
        if impl_view.get("kind") == "directory":
            assert impl_view.get("access_path"), f"Expected read-only access_path on directory: {impl_view}"
            read_back = (Path(str(impl_view["access_path"])) / "solver.py").read_text(encoding="utf-8")
            assert "solve_spectral_gap" in read_back and "0.9250" in read_back
        else:
            assert "solve_spectral_gap" in str(impl_view.get("text") or "")
            assert "0.9250" in str(impl_view.get("text") or "")
        assert cs.steps == 3
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# Scenario 5: Post 3-cycle GC content.read(entry_path=...) -> subtree read-only access_path
# ---------------------------------------------------------------------------


def test_cold_start_s5_post_3_cycle_gc_content_read_entry_path_access_path(tmp_path: Path) -> None:
    runtime = _cleanup_runtime(tmp_path / "cs-s5-gc")
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_stage(runtime, "idea")
        _finish_plan_stage(runtime)
        ready = _ready_existing(runtime)
        runtime, lifecycle, memory, handle, evidence, _ = _scenario(
            tmp_path / "cs-s5-ws", runtime=runtime, ready=ready
        )
        with runtime._database.read() as conn:
            root_name = conn.exec_driver_sql("SELECT root_name FROM ar_target_run_workspaces").scalar_one()
        workspace = Path(runtime.target_run_runtime._target_agent._workspace_root) / root_name
        # Add a nested subdirectory inside both implementation/v1 and implementation/v2 before finalization
        # so entry_path="sub" materializes a real read-only subtree after 3-cycle workspace GC deletes `workspace`.
        for variant_dir in ("v1", "v2"):
            sub_dir = workspace / f"implementation/{variant_dir}/sub"
            sub_dir.mkdir(parents=True, exist_ok=True)
            (sub_dir / "post_gc_kernel.py").write_text(
                "def post_gc_probe() -> int:\n    return 4242\n",
                encoding="utf-8",
            )
        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_SystemEvidenceReader(),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        )
        completed = finalizer.finalize(handle=handle, evidence=evidence)
        assert completed.status == "completed", completed
        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=completed.completion_ref,
            target_commit_ref=completed.target_commit_ref,
        )
        _finish_stage(runtime, "bundle")
        _finish_stage(runtime, "reasoning")
        _next_foreground(runtime)
        _next_foreground(runtime)

        # Trigger real 3-cycle GC and confirm the original Target workspace is removed from disk
        released = _target_cleanup(runtime, dry_run=False)
        if released and released[0].get("reason") == "recent_cycle_window":
            _next_foreground(runtime)
            released = _target_cleanup(runtime, dry_run=False)
        assert released and released[0]["action"] == "removed", released
        assert not workspace.exists(), f"Expected expired workspace to be deleted by 3-cycle GC: {workspace}"

        quest_ref = quest["quest_ref"]
        overview = build_rg_overview(runtime.owners.research_graph, quest_ref=quest_ref, role="stage")
        assert overview["baselines"]["count"] >= 1
        _assert_zero_hex64(overview, path="rg_overview")

        gateway, channel = _issue_stage_channel(runtime, quest_ref=quest_ref, run_ref="cs-s5")
        cs = _ColdStartSession(gateway, channel.token)

        # Step 1: overview.baselines.next_reader -> baselines.page
        b_page = cs.follow(overview["baselines"]["next_reader"])
        assert b_page["total"] >= 1
        b_card = b_page["items"][0]

        # Step 2: baselines.read(section="artifacts") -> find frozen implementation asset reader
        b_artifacts = cs.follow(b_card["reader"], overrides={"section": "artifacts"})
        impl_items = [
            item
            for item in b_artifacts["result"]["reusable_entities"]["items"]
            if item.get("role") == "implementation"
        ]
        assert impl_items, b_artifacts
        v1_item = next(
            (item for item in impl_items if "v1" in str(item.get("label") or item.get("selection_path") or "")),
            impl_items[0],
        )

        # Step 3: content.read(entry_path="sub") materializes read-only subtree access_path after GC!
        subtree_view = cs.follow(v1_item["reader"], overrides={"entry_path": "sub"})
        assert subtree_view["kind"] == "directory"
        access_path = subtree_view.get("access_path")
        assert isinstance(access_path, str) and access_path
        subtree_dir = Path(access_path)
        assert subtree_dir.is_dir()
        probe_file = subtree_dir / "post_gc_kernel.py"
        assert probe_file.is_file()
        assert "post_gc_probe" in probe_file.read_text(encoding="utf-8")
        assert "4242" in probe_file.read_text(encoding="utf-8")
        assert cs.steps == 3
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Scenario 6 (+ Seam 2): Companion cross-Quest discovery, scope boundary & research_notes.read
# ---------------------------------------------------------------------------


def test_cold_start_s6_companion_cross_quest_and_research_notes(tmp_path: Path) -> None:
    rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "cs-s6")
    try:
        # Finalize Q2 (the fixture quest) with a real research note so Companion can read it cross-Quest!
        note_text = "# Cross-Quest Research Note\nVerified spectral margin delta = 0.0410.\n"
        (ws / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (ws / "outputs/analysis/research-note.md").write_text(note_text, encoding="utf-8")
        fin = TargetRunFinalizer(
            lifecycle=lc,
            memory=mem,
            workspace_resolver=rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev),
            measurement_authority=rt.owners.research_graph,
            graph_authority=rt.owners.research_graph,
        ).finalize(handle=handle, evidence=ev)
        assert fin.status == "completed", fin
        rt.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=fin.completion_ref,
            target_commit_ref=fin.target_commit_ref,
        )

        with rt.owners.research_graph._database.read() as conn:
            q2_ref = str(
                conn.execute(
                    text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref WHERE t.target_ref = :t"),
                    {"t": handle.target_ref},
                ).scalar_one()
            )
            q2_question_ref = str(
                conn.execute(
                    text("SELECT question_ref FROM rg_questions WHERE quest_ref = :q LIMIT 1"),
                    {"q": q2_ref},
                ).scalar_one()
            )

        # Create current Quest Q1 and a third revoked Quest Q3 on the same SQLite runtime
        q1_ref = _quest(rt, "cs6-q1").quest_ref
        q3_ref = _quest(rt, "cs6-q3").quest_ref
        revoke_quest_authority(rt.owners.human_collaboration, q3_ref)

        # Compact Companion rg_overview (<= 3072 B, includes quests_reader, omits goal_reader)
        overview = build_rg_overview(rt.owners.research_graph, quest_ref=q1_ref, role="companion")
        assert overview["status"] == "ready"
        assert len(json.dumps(overview, ensure_ascii=False).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES
        assert "quests_reader" in overview
        assert "goal_reader" not in overview
        _assert_zero_hex64(overview, path="companion_rg_overview")

        gateway, channel = _issue_companion_channel(rt, quest_ref=q1_ref, run_ref="cs-s6-comp")
        cs = _ColdStartSession(gateway, channel.token)

        # Step 1: follow quests_reader -> lists authorized Q1 & Q2, omits revoked Q3
        quests_page = cs.follow(overview["quests_reader"])
        listed_quests = {item["quest_ref"]: item for item in quests_page["items"]}
        assert q1_ref in listed_quests and q2_ref in listed_quests
        assert q3_ref not in listed_quests

        # Step 2: follow Q2's reader -> cross-Quest questions.page carrying source_quest_ref=q2_ref
        q2_questions = cs.follow(listed_quests[q2_ref]["reader"])
        assert q2_questions["total"] >= 1
        assert q2_questions["items"][0]["question_ref"] == q2_question_ref
        assert q2_questions["items"][0]["history_reader"]["arguments"]["source_quest_ref"] == q2_ref

        # Step 3 (Seam 2): Companion reads Q2's research notes via research_memory.research_notes.read
        notes_page = cs.call(
            "research_memory.research_notes.read",
            {"source": "research_notes", "source_quest_ref": q2_ref, "question_ref": q2_question_ref},
        )
        assert "offset_unit" not in notes_page and "content_hash" not in notes_page
        notes_doc = json.loads(notes_page["text"])
        assert notes_doc["items"], f"Expected finalized note in Q2: {notes_doc}"
        assert cs.steps == 3

        # Verify exact note body readable too (outside the 3-step cold-start budget)
        note_ref = notes_doc["items"][0]["version_ref"]
        body_page = cs.call(
            "research_memory.research_notes.read",
            {"source": "research_note_body", "source_ref": note_ref, "source_quest_ref": q2_ref},
        )
        assert "0.0410" in json.loads(body_page["text"])["body"]
        assert "offset_unit" not in body_page and "content_hash" not in body_page

        # Scope boundary checks: revoked Q3 rejected, cross-Quest materials strictly rejected
        revoked_q = cs.call(
            "research_graph.questions.page",
            {"source_quest_ref": q3_ref},
            expect_error=True,
        )
        assert revoked_q["code"] in {"access.denied", "content_quest_not_authorized"}

        revoked_notes = cs.call(
            "research_memory.research_notes.read",
            {"source": "research_notes", "source_quest_ref": q3_ref},
            expect_error=True,
        )
        assert revoked_notes["code"] in {"access.denied", "content_quest_not_authorized"}

        cross_materials = cs.call(
            "human_interaction.read",
            {"entry_kind": "materials", "source_quest_ref": q2_ref},
            expect_error=True,
        )
        assert cross_materials["code"] in {"access.denied", "content_quest_not_authorized"}
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# Cross-Ticket #12a Seam 1: Shared target_outcome_card parity across Writing (#12a-1),
# Recorder (#12a-2), and question_history.read (#11)
# ---------------------------------------------------------------------------


def test_12a_seam_1_shared_target_outcome_card_writing_and_recorder_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qual_plan_patch(monkeypatch)
    rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "seam1")
    try:
        (ws / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (ws / "outputs/analysis/qual_check.md").write_text("Qualitative check OK.\n", encoding="utf-8")
        result_json_text = (
            '{'
            '"baseline": {"key": "seam1-method", "version": "v1", "description": "Seam 1 parity baseline"}, '
            '"runs": [{'
            '"run_key": "r1", "status": "executed", "summary": "Committed run", '
            '"implementation_paths": [], '
            '"evaluations": ['
            '{"status": "executed", "summary": "Trailing zero metric", "verdict": "improved", "metrics": {"AUR": 0.3340}}, '
            '{"status": "executed", "summary": "Qualitative check", "metrics": {}, "artifact_paths": ["outputs/analysis/qual_check.md"]}'
            ']'
            '}], '
            '"notes": "Committed target notes."'
            '}'
        )
        (ws / "outputs/result.json").write_text(result_json_text, encoding="utf-8")
        fin = TargetRunFinalizer(
            lifecycle=lc,
            memory=mem,
            workspace_resolver=rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev),
            measurement_authority=rt.owners.research_graph,
            graph_authority=rt.owners.research_graph,
        ).finalize(handle=handle, evidence=ev)
        assert fin.status == "completed", fin
        rt.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=fin.completion_ref,
            target_commit_ref=fin.target_commit_ref,
        )

        with rt._database.write() as conn:
            info = conn.execute(
                text(
                    "SELECT g.quest_ref, g.cycle_ref, g.graph_ref, r.question_ref "
                    "FROM rg_targets t "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "LEFT JOIN ae_stage_run_requests r ON r.request_ref = g.request_ref "
                    "WHERE t.target_ref = :t"
                ),
                {"t": handle.target_ref},
            ).one()
            quest_ref = str(info.quest_ref)
            cycle_ref = str(info.cycle_ref)
            graph_ref = str(info.graph_ref)
            question_ref = str(info.question_ref)
            max_ord = int(
                conn.execute(
                    text("SELECT COALESCE(MAX(ordinal), 0) FROM rg_targets WHERE graph_ref = :g"),
                    {"g": graph_ref},
                ).scalar_one()
            )
            _seed_target_with_graph(conn, graph_ref=graph_ref, target_ref="t_seam_sem", target_key="sem_k", ordinal=max_ord + 1)
            _seed_target_with_graph(conn, graph_ref=graph_ref, target_ref="t_seam_tech", target_key="tech_k", ordinal=max_ord + 2)
            _seed_target_with_graph(conn, graph_ref=graph_ref, target_ref="t_seam_cancel", target_key="cancel_k", ordinal=max_ord + 3)

            _seed_handoff(
                conn,
                manifest_ref="target_handoff_manifest_seamsem001",
                target_ref="t_seam_sem",
                terminal_obj=SemanticBarrier(
                    target_ref="t_seam_sem",
                    target_run_ref="trun_seam_sem",
                    execution_attempt_ref="att_seam_sem",
                    execution_fence_ref="fence_seam_sem",
                    experiment_keys=("B1",),
                    reason="Semantic assumption violated.",
                    route_dispositions=(
                        RouteDisposition(
                            disposition_ref="rd_s1",
                            route_ref="route_s1",
                            experiment_keys=("B1",),
                            outcome="blocked",
                            required_changes=("Reformulate test",),
                            evidence_refs=(),
                        ),
                    ),
                    attempted_work="Checked data invariance.",
                    evidence_refs=(),
                    required_changes=("Reformulate test",),
                ),
                semantic_barrier_fact_ref="sb_seam_1",
            )
            _seed_handoff(
                conn,
                manifest_ref="target_handoff_manifest_seamtec002",
                target_ref="t_seam_tech",
                terminal_obj={
                    **projection_plain_value(
                        TechnicalBlocker(
                            target_ref="t_seam_tech",
                            target_run_ref="trun_seam_tech",
                            execution_attempt_ref="att_seam_tech",
                            execution_fence_ref="fence_seam_tech",
                            blocker_ref="blk_seam_1",
                            blocker_receipt=ReceiptProof(
                                receipt_ref="rcpt_blk_seam",
                                subject_ref="blk_seam_1",
                                verified=True,
                                currentness_known=True,
                                current=True,
                            ),
                            reason="GPU memory exhausted.",
                            recovery_ready=False,
                            origin="system",
                            attempted_work="Batch 64 run.",
                        )
                    ),
                    "kind": "technical_blocker",
                },
            )
            _seed_handoff(
                conn,
                manifest_ref="target_handoff_manifest_seamcan003",
                target_ref="t_seam_cancel",
                terminal_obj=UnlaunchedTargetCancellation(
                    target_ref="t_seam_cancel",
                    barrier_kind="dependency_cancelled",
                    origin="system",
                    reason="Upstream target blocked.",
                    terminal_fact_ref="tfact_seam_cancel",
                ),
            )

        # 1) #12a-1 Writing projection
        writing_ctx = ResearchOverviewReader(
            rt.owners.research_graph,
            rt.owners.advancement_engine,
            rt.owners.research_memory,
            rt.owners.agent_runtime,
        ).writing_context(quest_ref)
        writing_cards = {card["target_ref"]: card for card in writing_ctx["target_outcomes"]}
        _assert_zero_hex64(writing_cards, path="writing_target_outcomes")

        # 2) #12a-2 Recorder projection
        rec_reader = TimelineSummarySourceReader(rt)
        rec_nodes = rec_reader.read(quest_ref)
        rec_facts = rec_reader.inline_research_facts(quest_ref, rec_nodes)
        recorder_cards = {
            tref: rec_facts[f"target:{cycle_ref}:{tref}"]
            for tref in (handle.target_ref, "t_seam_sem", "t_seam_tech", "t_seam_cancel")
        }
        _assert_zero_hex64(recorder_cards, path="recorder_target_facts")

        # 3) #11 question_history.read(section="targets") via real SemanticMcpGateway
        gateway, channel = _issue_stage_channel(rt, quest_ref=quest_ref, run_ref="seam1-hist")
        cs = _ColdStartSession(gateway, channel.token)
        hist_targets = cs.call(
            "research_graph.question_history.read",
            {"question_ref": question_ref, "section": "targets", "limit": 20},
        )
        history_cards = {card["target_ref"]: card for card in hist_targets["items"]}

        expected_statuses = {
            handle.target_ref: "committed",
            "t_seam_sem": "semantic_barrier",
            "t_seam_tech": "technical_blocker",
            "t_seam_cancel": "cancelled",
        }
        for tref, exp_status in expected_statuses.items():
            w_card = writing_cards[tref]
            r_card = recorder_cards[tref]
            h_card = history_cards[tref]
            assert w_card["status"] == r_card["status"] == h_card["status"] == exp_status
            if exp_status == "committed":
                # Verbatim trailing zero "0.3340" and qualitative {} preserved identically in all three
                for label, card in (("writing", w_card), ("recorder", r_card), ("history", h_card)):
                    evals = card["runs"][0]["evaluations"]
                    assert evals[0]["metrics"].get("AUR") == "0.3340", f"{label} lost trailing zero: {evals}"
                    assert evals[1]["metrics"] == {}, f"{label} lost qualitative empty dict: {evals}"
            else:
                for key in ("kind", "origin", "reason"):
                    assert w_card["barrier"][key] == r_card["barrier"][key] == h_card["barrier"][key]
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# Cross-Ticket #12a Seam 3: #12a-1 & #12a-2 updated skills and operations pass
# the enhanced retired-terms & internal-leak mechanical gate
# ---------------------------------------------------------------------------


def test_12a_seam_3_updated_skills_and_ops_pass_enhanced_drift_gates(tmp_path: Path) -> None:
    from meta_research.composition import OperatorAttestedPowerInhibitor, build_production_runtime
    from meta_research.paths import prepare_data_root

    t12a_skills = (
        "companion-work.md",
        "writing-report/SKILL.md",
        "writing-report/references/context-and-handoff.md",
        "research-recorder/SKILL.md",
    )
    for rel in t12a_skills:
        body = (SKILLS_ROOT / rel).read_text(encoding="utf-8")
        for token in _RETIRED_TOKENS:
            assert token not in body, f"Retired token {token!r} found in #12a skill {rel}"
        assert not _ROUTES_SCHEMA_RE.search(body), f"Retired routes token in #12a skill {rel}"
        tables = [t for t in _INTERNAL_DB_TABLE_RE.findall(body) if t != "rg_overview"]
        assert tables == [], f"Internal DB table leak {tables} in #12a skill {rel}"

    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "seam3"),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        ops = runtime.harnesses._gateway._operations
        for op_id in (
            "assistant.content.generate",
            "recorder_sources.read",
            "research_memory.research_notes.read",
            "research_memory.stage_context.read",
        ):
            op = ops[op_id]
            blob = json.dumps(
                {
                    "description": op.description,
                    "return_description": op.return_description,
                    "error_descriptions": op.error_descriptions,
                    "input_schema": op.input_schema,
                    "output_schema": op.output_schema,
                },
                ensure_ascii=False,
            )
            for token in _RETIRED_TOKENS:
                assert token not in blob, f"Retired token {token!r} in live op {op_id}"
            assert not _ROUTES_SCHEMA_RE.search(blob), f"Retired routes token in live op {op_id}"
            tables = [t for t in _INTERNAL_DB_TABLE_RE.findall(blob) if t != "rg_overview"]
            assert tables == [], f"Internal DB table leak {tables} in live op {op_id}"
    finally:
        runtime.close()


def test_zero_hex64_guard_catches_prefixed_hashes() -> None:
    sample_hex = "a1b2c3d4" * 8
    with pytest.raises(AssertionError, match="64-hex leaked in value"):
        _assert_zero_hex64({"ref": f"asset_{sample_hex}"})
    with pytest.raises(AssertionError, match="64-hex leaked in key"):
        _assert_zero_hex64({f"version_{sample_hex}": "ok"})
    _assert_zero_hex64({"ref": "asset_k9m2p4q7r1s3", "items": ["ok", "M1"]})
