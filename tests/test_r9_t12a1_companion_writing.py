"""Ticket #12a-1 TDD behavioral suite: shared TargetOutcomeCard, Companion, Writing 3-layer, and safe forwarding."""
from __future__ import annotations

from dataclasses import replace
import hashlib
from http.client import IncompleteRead
from io import BytesIO
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
from types import SimpleNamespace
import urllib.error

import pytest
from sqlalchemy import text

from meta_research.companion import CodexCompanionAdapter
from meta_research.companion_writing import WritingMaterial, WritingRequest, writing_message
from meta_research.composition import build_production_runtime
from meta_research.errors import ALL_ERROR_CODES
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.owners.research_graph import _question_receipt_hash
from meta_research.owners.research_memory import AssetIntakeRequest, _content_receipt_hash
from meta_research.paths import prepare_data_root
from meta_research.quest_drafting import (
    DraftingUnavailable,
    INTENT_REPLY_MAX_LENGTH,
    IntentTurnRequest,
)
from meta_research.quest_goal import EvolutionDecision, ResearchRoot, WorkDecision, WorkHandle
from meta_research.research_content import discover_questions, read_content
from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
from meta_research.semantic_mcp import SemanticCallContext
from meta_research.target_outcome_card import project_target_outcome_card
from meta_research.target_run_finalizer import TargetRunFinalizer
from meta_research.writing_content import generate
from test_public_first_question_deepfetch import (
    DeterministicDeepFetchProvider,
    DeterministicProbe,
    RecordingAcquisitionProvider,
    SnapshotAwareProposalDrafter,
)
from test_public_manual_question_lifecycle import (
    DeterministicDraftingAdapter,
    DeterministicProbe as ManualLifecycleProbe,
    _accept_root_question,
    _build_runtime,
    _open_and_confirm_seed,
)
from test_public_plan_stage import (
    _DeterministicDraftingAdapter,
    _DeterministicIdeaSkill,
    _DeterministicPlanSkill,
    _confirm_direct_quest,
    _finish_idea_stage,
    _runtime,
)
from test_public_quest_completion import (
    _CandidateCompletionReasoningSkill,
    _DeterministicDraftingAdapter as _CompletionDraftingAdapter,
    _DeterministicProbe as _CompletionProbe,
    _NoViableIdeaSkill,
    _accepted_candidate,
)
from test_public_reasoning_stage import _confirm_deepfetch_quest, _tick_reasoning
from test_research_notes_and_call_observations import _SystemEvidenceReader
from test_research_overview import CurrentReasoningSkill, reader
from test_target_root_finalizer import _root_finalizer_fixture
from test_writing_task_api import observed_endpoint, restricted_environment, task_selection

_HEX64_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", re.IGNORECASE)
_RETIRED_COMPANION_KEYS = frozenset({
    "content_hash",
    "draft_hash",
    "current_draft_hash",
    "runtime_binding_hash",
    "checkpoint_hash",
    "sha256",
    "receipt_ref",
    "question_receipt_ref",
    "content_receipt_ref",
    "unknown_statement",
    "parent_question_ref",
    "background_and_initial_direction",
    "manifest_hash",
    "source_receipt",
    "payload_hash",
    "target_assertion_hash",
    "authorization_receipt_ref",
    "work_hash",
    "target_spec_hash",
    "policy_hash",
    "resource_envelope_hash",
})


def _collect_hex64_and_retired(value: object, *, path: str = "$") -> list[str]:
    violations: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            k_str = str(k)
            if k_str in _RETIRED_COMPANION_KEYS:
                violations.append(f"retired_key:{path}.{k_str}")
            if _HEX64_RE.search(k_str):
                violations.append(f"hex64_key:{path}.{k_str}")
            violations.extend(_collect_hex64_and_retired(v, path=f"{path}.{k_str}"))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            violations.extend(_collect_hex64_and_retired(item, path=f"{path}[{idx}]"))
    elif isinstance(value, str):
        if _HEX64_RE.search(value):
            violations.append(f"hex64_value:{path}={value[:80]!r}")
    return violations


class _JobControlledRunner:
    """Realistic durable job-controlled process runner supporting job_ref, cancel_job, finish_job."""

    def __init__(self, payloads: list[dict[str, object]], *, thread_id: str = "job-thread-1") -> None:
        self._payloads = list(payloads)
        self.thread_id = thread_id
        self.calls: list[tuple[list[str], str, float | None]] = []
        self.cancelled_jobs: list[str] = []
        self.finished_jobs: list[str] = []

    def _run(self, argv: list[str], prompt: str, timeout: float | None):
        idx = min(len(self.calls), len(self._payloads) - 1)
        payload = self._payloads[idx]
        self.calls.append((list(argv), prompt, timeout))
        if "--output-last-message" in argv:
            out_path = Path(argv[argv.index("--output-last-message") + 1])
            out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        events = [
            json.dumps({"type": "thread.started", "thread_id": self.thread_id}),
            json.dumps({"type": "turn.completed"}),
        ]
        completed = subprocess.CompletedProcess(argv, 0, "\n".join(events) + "\n", "")
        completed.process_tree = {
            "schema_ref": "meta-research/provider-process-tree/v1",
            "state": "closed",
            "mechanism": "linux-subreaper-echild",
            "boot_identity_hash": "1" * 64,
            "host_identity_hash": "2" * 64,
        }
        return completed

    def __call__(self, argv: list[str], prompt: str, timeout: float | None, environment=None):
        del environment
        return self._run(argv, prompt, timeout)

    def run_job(self, job_ref: str, argv: list[str], prompt: str, timeout: float | None, environment=None):
        del job_ref, environment
        return self._run(argv, prompt, timeout)

    def cancel_job(self, job_ref: str) -> None:
        self.cancelled_jobs.append(job_ref)

    def finish_job(self, job_ref: str) -> None:
        self.finished_jobs.append(job_ref)


def _evolve_goal(runtime, quest_ref: str, author: ResearchRoot, asset, *, replacement: dict[str, object], effect_id: str):
    with runtime._database.fenced_write() as conn:
        direction_cut = runtime.owners.research_graph.freeze_quest_direction(
            connection=conn, quest_ref=quest_ref, author=author,
        )
    conditions = direction_cut["conditions"]
    work = tuple(WorkHandle(**item) for item in direction_cut["work"]["items"])
    decision = EvolutionDecision(
        expected_revision=direction_cut["goal"]["goal_revision_ref"],
        conditions_basis=conditions["basis_ref"],
        work_basis=direction_cut["work"]["basis_ref"],
        cause={
            "kind": "evidence",
            "evidence": [{"source_ref": asset.asset_ref, "version_ref": asset.version_ref}],
        },
        replacement=replacement,
        criteria_review="Criteria reviewed.",
        judgment="Evolution accepted.",
        conditions={
            "runtime_conditions_ref": conditions["runtime_conditions"]["revision"],
            "assessments": [
                {
                    "condition_ref": item["condition_ref"],
                    "disposition": "preserved",
                    "explanation": "Preserved.",
                }
                for item in conditions["enduring"]
            ],
            "newly_identified": [],
        },
        arrangements=tuple(
            WorkDecision(kind="finish_stage_boundary", work=item, reason="Finish boundary.")
            for item in work
        ),
        following_direction="Continue with updated goal.",
    )
    return runtime.owners.research_graph.evolve_quest_goal(
        author=author,
        quest_ref=quest_ref,
        direction_cut=direction_cut,
        effect_id=effect_id,
        decision=decision,
    )


def _setup_goal_evolution_fixture(tmp_path: Path, *, companion_adapter=None):
    runtime = build_production_runtime(
        prepare_data_root(tmp_path),
        proposal_drafter=_CompletionDraftingAdapter(),
        intent_drafting_provider=companion_adapter or _CompletionDraftingAdapter(),
        host_compute_probe=_CompletionProbe(),
        idea_skill_provider=_NoViableIdeaSkill(),
        reasoning_skill_provider=_CandidateCompletionReasoningSkill(),
    )
    quest, accepted, _reasoning_decision, _binding = _accepted_candidate(runtime)
    quest_ref = str(quest["quest_ref"])
    question_ref = str(quest["question_ref"])
    intake = runtime.owners.research_memory.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="text",
            custody_mode="managed",
            display_name="goal-evolution.txt",
            media_type="text/plain",
            content=b"Goal evolution evidence.\n",
            origin_quest_ref=quest_ref,
        ),
        idempotency_key="t12a1-goal-evo-intake",
    )
    assert intake.status == "accepted" and intake.asset is not None
    asset = intake.asset
    runtime.owners.research_graph.accept_asset_role(
        binding=asset.as_binding(),
        role="evidence",
        quest_ref=quest_ref,
        idempotency_key="t12a1-goal-evo-role",
    )
    run = accepted["run"]
    with runtime._database.read() as conn:
        op_row = conn.execute(
            text(
                "SELECT operation_ref FROM ar_stage_provider_invocations "
                "WHERE run_ref=:run_ref AND phase='primary' "
                "ORDER BY completed_at DESC, invocation_ref DESC LIMIT 1"
            ),
            {"run_ref": run["run_ref"]},
        ).first()
    assert op_row is not None
    author = ResearchRoot(
        kind="reasoning",
        run_ref=run["run_ref"],
        attempt_ref=run["attempt_ref"],
        root_session_ref=run["root_session_ref"],
        fence_ref=run["fence_ref"],
        runtime_binding_hash=run["runtime_binding_hash"],
        operation_ref=str(op_row.operation_ref),
    )
    return runtime, quest_ref, question_ref, author, asset


def _insert_target_graph_and_targets(
    runtime,
    *,
    quest_ref: str,
    cycle_ref: str,
    request_ref: str,
    run_ref: str,
    attempt_ref: str,
    fence_ref: str,
    formal_plan_ref: str,
    plan_content_ref: str,
    plan_document_hash: str,
    graph_ref: str,
    targets: list[tuple[str, str]],
) -> None:
    h = "a" * 64
    with runtime._database.fenced_write() as conn:
        conn.execute(
            text(
                "INSERT INTO rg_target_graphs "
                "(graph_ref, request_ref, run_ref, attempt_ref, fence_ref, submission_ref, cycle_ref, "
                "quest_ref, formal_plan_ref, plan_content_ref, plan_document_hash, context_pack_ref, "
                "context_pack_hash, target_plan_json, target_plan_hash, execution_receipt_ref, "
                "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at) "
                "VALUES (:graph_ref, :request_ref, :run_ref, :attempt_ref, :fence_ref, :sub_ref, :cycle_ref, "
                ":quest_ref, :formal_plan_ref, :plan_content_ref, :plan_document_hash, 'cp_tg1', :h, '{}', :h, "
                "'exec_rcpt_tg1', :h, :rcpt_ref, :h, 100.0)"
            ),
            {
                "graph_ref": graph_ref,
                "request_ref": request_ref,
                "run_ref": run_ref,
                "attempt_ref": attempt_ref,
                "fence_ref": fence_ref,
                "sub_ref": f"sub_{graph_ref}",
                "cycle_ref": cycle_ref,
                "quest_ref": quest_ref,
                "formal_plan_ref": formal_plan_ref,
                "plan_content_ref": plan_content_ref,
                "plan_document_hash": plan_document_hash,
                "rcpt_ref": f"rcpt_{graph_ref}",
                "h": h,
            },
        )
        for ordinal, (tref, tkey) in enumerate(targets, start=1):
            spec = {"label": tkey, "brief_keys": ["brief_1"]}
            conn.execute(
                text(
                    "INSERT INTO rg_targets "
                    "(target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
                    "dependency_refs_json, dependency_refs_hash, receipt_ref, receipt_hash, accepted_at, append_ref) "
                    "VALUES (:tref, :gref, :tkey, :ord, :sjson, :shash, '[]', :dh, :rref, :rh, :ts, NULL)"
                ),
                {
                    "tref": tref,
                    "gref": graph_ref,
                    "tkey": tkey,
                    "ord": ordinal,
                    "sjson": canonical_json(spec),
                    "shash": canonical_hash(spec),
                    "dh": canonical_hash([]),
                    "rref": f"rcpt_{tref}",
                    "rh": h,
                    "ts": 100.0 + ordinal,
                },
            )


# ---------------------------------------------------------------------------
# 1. Shared TargetOutcomeCard projector (Mapping + snake_case + TechnicalBlocker + DB inference)
# ---------------------------------------------------------------------------

def test_target_outcome_card_mapping_snake_case_and_technical_blocker_fields(tmp_path: Path) -> None:
    tb_card = project_target_outcome_card(
        None,
        target_ref="target_tb0000000001",
        profile="writing",
        terminal={
            "kind": "technical_blocker",
            "target_ref": "target_tb0000000001",
            "origin": "agent",
            "reason": "CUDA driver mismatch on host node",
            "attempted_work": "Checked nvidia-smi and wheel compatibility",
            "evidence_refs": ["asset_version_aaa111222333"],
            "required_changes": ["Pin torch 2.4 wheel for CUDA 12.1"],
            "diagnostics_summary": "RuntimeError: driver version 535 insufficient",
        },
        handoff_manifest_ref="target_handoff_manifest_tb0000000001",
    )
    assert tb_card["status"] == "technical_blocker"
    assert tb_card["barrier"]["kind"] == "technical_blocker"
    assert tb_card["barrier"]["origin"] == "agent"
    assert tb_card["barrier"]["reason"] == "CUDA driver mismatch on host node"
    assert tb_card["barrier"]["attempted_work"] == "Checked nvidia-smi and wheel compatibility"
    assert tb_card["barrier"]["evidence_refs"] == ["asset_version_aaa111222333"]
    assert tb_card["barrier"]["required_changes"] == ["Pin torch 2.4 wheel for CUDA 12.1"]
    assert tb_card["barrier"]["diagnostics_summary"] == "RuntimeError: driver version 535 insufficient"
    assert tb_card["barrier"]["handoff_reader"] == {
        "operation_id": "research_memory.content.read",
        "arguments": {"source_ref": "target_handoff_manifest_tb0000000001"},
    }

    sb_card = project_target_outcome_card(
        None,
        target_ref="target_sb0000000002",
        profile="recorder",
        terminal={
            "kind": "semantic_barrier",
            "target_ref": "target_sb0000000002",
            "reason": "Dataset lacks ground-truth timestamps",
            "attempted_work": "Inspected all 12 parquet shards",
            "required_changes": ["Acquire timestamped calibration logs"],
        },
    )
    assert sb_card["status"] == "semantic_barrier"
    assert sb_card["barrier"]["kind"] == "semantic_barrier"
    assert sb_card["barrier"]["origin"] == "agent"
    assert sb_card["barrier"]["attempted_work"] == "Inspected all 12 parquet shards"

    cancel_card = project_target_outcome_card(
        None,
        target_ref="target_cn0000000003",
        profile="writing",
        terminal={
            "kind": "unlaunched_target_cancellation",
            "target_ref": "target_cn0000000003",
            "barrier_kind": "authorization_declined",
            "reason": "Human declined external GPU cluster spend",
        },
        handoff_manifest_ref="target_handoff_manifest_cn0000000003",
    )
    assert cancel_card["status"] == "cancelled"
    assert cancel_card["barrier"]["kind"] == "authorization_declined"
    assert cancel_card["barrier"]["origin"] == "system"
    assert "handoff_reader" not in cancel_card["barrier"]

    goal_card = project_target_outcome_card(
        None,
        target_ref="target_gc0000000004",
        profile="writing",
        terminal={
            "kind": "goal_work_disposition",
            "target_ref": "target_gc0000000004",
            "reason": "Goal revised to drop legacy benchmark",
        },
    )
    assert goal_card["status"] == "cancelled"
    assert goal_card["barrier"]["kind"] == "goal_cancelled"

    commit_card = project_target_outcome_card(
        None,
        target_ref="target_cm0000000005",
        profile="writing",
        commit={
            "target_ref": "target_cm0000000005",
            "commit_ref": "target_commit_cm0000000005",
            "closure": {
                "formal_metric": {"metrics": {"AUR": "0.4990"}},
            },
        },
    )
    assert commit_card["status"] == "committed"
    assert commit_card["commit_ref"] == "target_commit_cm0000000005"

    # Real SQLite DB inference must extract full TechnicalBlocker fields including attempted_work & diagnostics_summary
    runtime = _runtime(tmp_path / "card-db", idea_skill=_DeterministicIdeaSkill(),
                       plan_skill=_DeterministicPlanSkill(no_gap=False))
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = quest["quest_ref"]
        _finish_idea_stage(runtime)
        for _ in range(16):
            if runtime.plan_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.plan_stage.process_once()
        plan_commit = runtime.plan_stage.query_current()["stage_commit"]
        cycle_ref = plan_commit["cycle_ref"]
        with runtime._database.read() as conn:
            plan_req = conn.execute(
                text("SELECT request_ref FROM ae_stage_run_requests WHERE cycle_ref = :c AND stage = 'plan' LIMIT 1"),
                {"c": cycle_ref},
            ).one()
            plan_row = conn.execute(
                text("SELECT * FROM rg_formal_plan_decisions WHERE quest_ref = :q LIMIT 1"),
                {"q": quest_ref},
            ).mappings().one()
        _insert_target_graph_and_targets(
            runtime,
            quest_ref=quest_ref,
            cycle_ref=cycle_ref,
            request_ref=str(plan_req.request_ref),
            run_ref=str(plan_row["run_ref"]),
            attempt_ref=str(plan_row["attempt_ref"]),
            fence_ref=str(plan_row["fence_ref"]),
            formal_plan_ref=str(plan_row["formal_plan_ref"]),
            plan_content_ref=str(plan_row["plan_content_ref"]),
            plan_document_hash=str(plan_row["plan_document_hash"]),
            graph_ref="tg_card_db_1",
            targets=[("target_dbtb00000001", "db_tb_target")],
        )
        with runtime._database.fenced_write() as conn:
            conn.execute(
                text(
                    "INSERT INTO ar_target_handoff_manifests "
                    "(manifest_ref, target_ref, handoff_json, handoff_hash, semantic_barrier_fact_ref, published_at) "
                    "VALUES (:mref, :tref, :hjson, :hhash, NULL, :ts)"
                ),
                {
                    "mref": "target_handoff_manifest_dbtb00000001",
                    "tref": "target_dbtb00000001",
                    "hjson": canonical_json({
                        "terminal": {
                            "kind": "technical_blocker",
                            "origin": "agent",
                            "reason": "OOM on 80GB A100 during batch 64",
                            "attempted_work": "Reduced microbatch to 8 with grad checkpointing",
                            "evidence_refs": ["asset_version_ev0000000001"],
                            "required_changes": ["Switch to LoRA rank 16"],
                            "diagnostics_summary": "CUDA out of memory allocating 4.2 GiB",
                        }
                    }),
                    "hhash": "a" * 64,
                    "ts": 100.0,
                },
            )
        inferred = project_target_outcome_card(
            runtime.owners.research_graph,
            target_ref="target_dbtb00000001",
            profile="writing",
            status=None,
        )
        assert inferred["status"] == "technical_blocker"
        assert inferred["barrier"]["origin"] == "agent"
        assert inferred["barrier"]["attempted_work"] == "Reduced microbatch to 8 with grad checkpointing"
        assert inferred["barrier"]["evidence_refs"] == ["asset_version_ev0000000001"]
        assert inferred["barrier"]["required_changes"] == ["Switch to LoRA rank 16"]
        assert inferred["barrier"]["diagnostics_summary"] == "CUDA out of memory allocating 4.2 GiB"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 2. Companion real background, full-tree zero 64-hex, slim rg_overview, follow-up noise reduction & large Chinese Goal
# ---------------------------------------------------------------------------

def test_companion_goal_background_full_tree_zero_hex64_and_retired_fields(tmp_path: Path) -> None:
    runtime, quest_ref, question_ref, author, asset = _setup_goal_evolution_fixture(tmp_path / "companion-clean")
    try:
        rg = runtime.owners.research_graph
        hc = runtime.owners.human_collaboration

        evolved = _evolve_goal(
            runtime,
            quest_ref,
            author,
            asset,
            replacement={
                "goal": "Validate cross-subject EEG drift robustness",
                "completion_criteria": "Measure calibration error across 5 sessions",
                "background": "Evolved background anchor from revision 2",
            },
            effect_id="evolve-bg-2",
        )
        assert evolved["goal"]["goal_revision_ref"]

        # Open a human request + a prior /new conversation so every branch of Companion context is populated.
        hc.send_companion_message(f"quest:{quest_ref}", "Turn before /new.", "msg-before-new")
        assert hc.process_drafting_once()
        hc.start_new_companion_session(f"quest:{quest_ref}", "rotate-for-history")
        runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Confirm lab sensor calibration sheet.",
            business_purpose="Verify EEG sampling drift.",
            target_assertion={"quest_ref": quest_ref, "policy_hash": "b" * 64},
            acceptance_conditions=("Upload calibration sheet.",),
            direct_waiter={
                "waiter_ref": "waiter_clean_1",
                "generation": 1,
                "target_assertion": {"quest_ref": quest_ref, "target_spec_hash": "c" * 64},
                "wait_scope": "local",
                "other_blockers": [],
            },
            quest_ref=quest_ref,
            idempotency_key="open-hr-clean",
        )

        # Verify Quest context and Writing overview share the exact same evolved Goal background.
        quest_ctx = hc._resolve_companion_context(f"quest:{quest_ref}")
        writing_ctx = reader(runtime).writing_context(quest_ref)
        assert quest_ctx["quest"]["background"] == "Evolved background anchor from revision 2"
        assert writing_ctx["background"] == "Evolved background anchor from revision 2"
        assert "background_and_initial_direction" not in quest_ctx["quest"]
        assert quest_ctx.get("prior_conversations"), "Expected exported prior conversation after /new"
        assert quest_ctx.get("open_human_requests"), "Expected open human request in context"

        # Recursive full-tree check on Quest context
        quest_violations = _collect_hex64_and_retired(quest_ctx)
        assert quest_violations == [], f"64-hex / retired leaks in Quest context: {quest_violations}"

        # Verify Question view_context context also has zero 64-hex and zero retired fields
        q_obj = rg.query_question_by_ref(question_ref)
        q_lc = rg.query_question_lifecycle(question_ref)
        q_view_ctx = {
            "kind": "question",
            "quest_ref": quest_ref,
            "question_ref": question_ref,
            "content_ref": q_obj.content_ref,
            "content_hash": q_obj.content_hash,
            "lifecycle_revision": q_lc["revision"],
        }
        question_ctx = hc._resolve_companion_context(f"quest:{quest_ref}", view_context=q_view_ctx)
        q_violations = _collect_hex64_and_retired(question_ctx)
        assert q_violations == [], f"64-hex / retired leaks in Question context: {q_violations}"

        # Clearing background to "" must propagate as "" (not fall back to stale draft!)
        _evolve_goal(
            runtime,
            quest_ref,
            author,
            asset,
            replacement={
                "goal": "Validate cross-subject EEG drift robustness",
                "completion_criteria": "Measure calibration error across 5 sessions",
                "background": "",
            },
            effect_id="evolve-bg-clear",
        )
        assert hc._resolve_companion_context(f"quest:{quest_ref}")["quest"]["background"] == ""
        assert reader(runtime).writing_context(quest_ref)["background"] == ""
    finally:
        runtime.close()


def test_companion_slim_rg_overview_first_turn_only_and_role_differences(tmp_path: Path) -> None:
    runner = _JobControlledRunner(
        [{"reply": "Grounded answer.", "agent_proposal": None}],
        thread_id="sess-rg-1",
    )
    adapter = CodexCompanionAdapter(tmp_path / "provider", process_runner=runner)
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "rg-overview-rt"),
        proposal_drafter=DeterministicDraftingAdapter(),
        intent_drafting_provider=adapter,
        host_compute_probe=ManualLifecycleProbe(),
    )
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:18768")
    try:
        quest_ref, question_ref = _accept_root_question(runtime, "rg-ov")
        overview = build_rg_overview(
            runtime.owners.research_graph,
            quest_ref=quest_ref,
            current_question_ref=question_ref,
            role="companion",
        )
        encoded_bytes = len(canonical_json(overview).encode("utf-8"))
        assert encoded_bytes <= RG_OVERVIEW_MAX_BYTES
        assert "quests_reader" in overview
        assert "goal_reader" not in overview
        assert "inbox_reader" not in overview
        assert "local_direct_search" not in overview
        overview_text = canonical_json(overview)
        assert "current_context.quest" in overview_text
        assert "materials" in overview_text and "本Quest" in overview_text

        # Unscoped workspace turn: NO rg_overview injected
        hc = runtime.owners.human_collaboration
        hc.send_companion_message("workspace", "Hello workspace.", "ws-turn-1")
        assert hc.process_drafting_once()
        ws_prompt = runner.calls[-1][1]
        assert "rg_overview=" not in ws_prompt
        assert "meta-research/rg-overview/v1" not in ws_prompt

        # Quest-bound Turn 1 (fresh native session): rg_overview injected at prompt level, NOT inside current_context
        runner.calls.clear()
        hc.send_companion_message(f"quest:{quest_ref}", "Status of this Quest?", "q-turn-1")
        assert hc.process_drafting_once()
        t1_prompt = runner.calls[0][1]
        assert "rg_overview=" in t1_prompt
        assert "meta-research/rg-overview/v1" in t1_prompt
        assert "current_draft_hash=" not in t1_prompt
        assert "quests_reader" in t1_prompt
        ctx_obj = hc._resolve_companion_context(f"quest:{quest_ref}")
        assert "rg_overview" not in ctx_obj

        # Quest-bound Turn 2 (resumed native session): NO rg_overview re-injection!
        hc.send_companion_message(f"quest:{quest_ref}", "Follow-up question.", "q-turn-2")
        assert hc.process_drafting_once()
        t2_prompt = runner.calls[1][1]
        assert "rg_overview=" not in t2_prompt
        assert "meta-research/rg-overview/v1" not in t2_prompt

        # After /new rotation, new generation Turn 1 gets rg_overview again!
        runner.thread_id = "sess-rg-2"
        hc.start_new_companion_session(f"quest:{quest_ref}", "rotate-rg")
        hc.send_companion_message(f"quest:{quest_ref}", "Fresh session after /new.", "q-turn-3")
        assert hc.process_drafting_once()
        t3_prompt = runner.calls[2][1]
        assert "rg_overview=" in t3_prompt
        assert "meta-research/rg-overview/v1" in t3_prompt
    finally:
        runtime.close()


def test_companion_followup_noise_reduction_and_large_chinese_goal_revision(tmp_path: Path) -> None:
    runner = _JobControlledRunner(
        [{"reply": "已收到。", "agent_proposal": None}],
        thread_id="sess-zh-1",
    )
    adapter = CodexCompanionAdapter(tmp_path / "provider", process_runner=runner)
    runtime, quest_ref, _question_ref, author, asset = _setup_goal_evolution_fixture(
        tmp_path / "zh-goal-rt", companion_adapter=adapter
    )
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:18768")
    try:
        hc = runtime.owners.human_collaboration

        # Large Chinese Goal revision exceeding the old 64 KiB _document UTF-8 ceiling (~96 KiB UTF-8)
        long_goal = "研究跨被试脑电信号漂移与域适应机理。" * 700
        long_criteria = "在五个独立采集日上量化校准误差与泛化指标。" * 500
        long_bg_marker = "背景锚点甲乙丙丁"
        long_bg = (long_bg_marker + "详细实验前提与仪器漂移记录。") * 400
        assert len((long_goal + long_criteria + long_bg).encode("utf-8")) > 80 * 1024

        _evolve_goal(
            runtime,
            quest_ref,
            author,
            asset,
            replacement={
                "goal": long_goal,
                "completion_criteria": long_criteria,
                "background": long_bg,
            },
            effect_id="zh-evolve-1",
        )

        # Turn 1 must succeed without companion_context_invalid and include the large Chinese background
        runner.calls.clear()
        hc.send_companion_message(f"quest:{quest_ref}", "请概述目标。", "zh-turn-1")
        assert hc.process_drafting_once()
        turn1 = hc.query_companion(f"quest:{quest_ref}")["turns"][-1]
        assert turn1["assistant_status"] == "completed", turn1.get("reason")
        p1 = runner.calls[0][1]
        assert long_bg_marker in p1
        assert "current_draft_hash=" not in p1

        # Turn 2 (resumed, unchanged Goal): must NOT repeat unchanged long background or full Goal prose
        hc.send_companion_message(f"quest:{quest_ref}", "追问一个细节。", "zh-turn-2")
        assert hc.process_drafting_once()
        p2 = runner.calls[1][1]
        assert long_bg_marker not in p2
        assert len(p2.encode("utf-8")) < len(p1.encode("utf-8")) // 3

        # Evolve Goal again -> Turn 3 MUST deliver the new Goal delta!
        new_bg_marker = "新背景修订戊己庚辛"
        _evolve_goal(
            runtime,
            quest_ref,
            author,
            asset,
            replacement={
                "goal": "更新后的精简目标",
                "completion_criteria": "更新后的验收标准",
                "background": new_bg_marker + " 仅增量下发。",
            },
            effect_id="zh-evolve-2",
        )
        hc.send_companion_message(f"quest:{quest_ref}", "看看更新后的背景。", "zh-turn-3")
        assert hc.process_drafting_once()
        p3 = runner.calls[2][1]
        assert new_bg_marker in p3
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3. 12,000-char self-repair with real non-empty job_ref + runtime scope + output_language
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lang,expected_marker,forbidden_marker", [
    ("en", "deliverables/", "请将长稿"),
    ("zh", "deliverables/", "exceeds the 12000-character"),
])
def test_companion_12000_char_self_repair_reuses_job_ref_lifecycle_and_respects_output_language(
    tmp_path: Path, lang: str, expected_marker: str, forbidden_marker: str,
) -> None:
    oversized = "Long draft paragraph. " * 700  # > 12,000 chars
    assert len(oversized) > INTENT_REPLY_MAX_LENGTH
    concise = "Summary written to deliverables/report.md."
    runner = _JobControlledRunner([
        {"reply": oversized, "agent_proposal": None},
        {"reply": concise, "agent_proposal": None},
    ])
    data_root = prepare_data_root(tmp_path / f"rt-{lang}")
    (data_root.root / "user-preferences.json").write_text(
        json.dumps({"output_language": lang}), encoding="utf-8"
    )
    provider_root = data_root.run / "companion"
    adapter = CodexCompanionAdapter(provider_root, process_runner=runner)

    runtime = build_production_runtime(
        data_root,
        proposal_drafter=DeterministicDraftingAdapter(),
        intent_drafting_provider=adapter,
        host_compute_probe=ManualLifecycleProbe(),
    )
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:18768")
    try:
        quest_ref, _ = _accept_root_question(runtime, f"repair-{lang}")
        hc = runtime.owners.human_collaboration
        turn = hc.send_companion_message(f"quest:{quest_ref}", "Draft the full report.", f"repair-msg-{lang}")
        assert hc.process_drafting_once()

        final_turn = hc.query_companion(f"quest:{quest_ref}")["turns"][-1]
        assert final_turn["assistant_status"] == "completed", final_turn.get("reason")
        assert final_turn["assistant_content"] == concise
        assert len(runner.calls) == 2

        repair_prompt = runner.calls[1][1]
        assert expected_marker in repair_prompt
        assert forbidden_marker not in repair_prompt

        # Verify ZERO orphan job directories: only ONE job_ref directory exists under provider-operations/
        job_ref = turn["interaction_ref"]
        op_root = provider_root / "provider-operations"
        job_dirs = [p for p in op_root.iterdir() if p.is_dir()]
        expected_hash = canonical_hash({"job_ref": job_ref})
        assert [p.name for p in job_dirs] == [expected_hash]
        phase_dirs = sorted(p.name for p in (op_root / expected_hash).iterdir() if p.is_dir())
        assert phase_dirs == ["companion-turn", "companion-turn-repair"]

        # Verify companion-turn-repair registration, reconciliation, cancellation, and resident MCP cleanup with 0 leaks
        assert adapter._is_reconciliation_operation_name("companion-turn-repair") is True
        assert adapter._transport_contract_failure_code("companion-turn-repair") == "companion_turn_result_invalid"
        assert adapter.reconcile_job(job_ref) == "terminal"
        assert adapter.cancel_job(job_ref) is True
        adapter.finish_job(job_ref)
        assert adapter._root_resident_mcp._channels == {}
    finally:
        runtime.close()


def test_companion_12000_char_self_repair_caps_at_one_retry_and_fails_closed(tmp_path: Path) -> None:
    oversized = "Still way too long. " * 800
    runner = _JobControlledRunner([
        {"reply": oversized, "agent_proposal": None},
        {"reply": oversized, "agent_proposal": None},
        {"reply": "Should never reach 3rd call", "agent_proposal": None},
    ])
    adapter = CodexCompanionAdapter(tmp_path / "provider-cap", process_runner=runner)
    with pytest.raises(DraftingUnavailable, match="codex_intent_reply_invalid"):
        adapter.reply(
            IntentTurnRequest(
                initialization_id="quest:cap",
                draft_revision=0,
                draft_hash="a" * 64,
                draft={"interaction_kind": "conversation", "current_context": {"scope_ref": "quest:cap"}},
                message="Draft everything.",
                native_session_ref=None,
                job_ref="interaction_cap_001",
            )
        )
    assert len(runner.calls) == 2


# ---------------------------------------------------------------------------
# 4. Writing 3-layer reachability, >96 KiB L1 compression, L2 budget + 4+2 Target cards, L3 hashless reads
# ---------------------------------------------------------------------------

def test_writing_l1_over_96kib_compression_continuation_readers_and_stage_skipped(tmp_path: Path) -> None:
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "l1-big"),
        proposal_drafter=SnapshotAwareProposalDrafter(),
        intent_drafting_provider=_DeterministicDraftingAdapter(),
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=DeterministicDeepFetchProvider(),
        acquisition_provider=RecordingAcquisitionProvider(),
        idea_skill_provider=_DeterministicIdeaSkill(no_viable=True),
        plan_skill_provider=_DeterministicPlanSkill(no_gap=False),
        reasoning_skill_provider=CurrentReasoningSkill(),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        quest_ref = quest["quest_ref"]
        _finish_idea_stage(runtime)
        for _ in range(14):
            cur = _tick_reasoning(runtime)
            if cur["stage_commit"] is not None:
                break

        # Create 14 real manual follow-up Questions (active + pruned) with verbose 5-field content > 96 KiB total
        rg = runtime.owners.research_graph
        rm = runtime.owners.research_memory
        hc = runtime.owners.human_collaboration
        created_q_refs: list[str] = []
        for idx in range(14):
            key_prefix = f"bigdir-{idx:02d}"
            seeded = _open_and_confirm_seed(
                hc,
                quest_ref=quest_ref,
                parent_question_ref=quest["question_ref"],
                key_prefix=key_prefix,
                deepfetch_preference="skip",
            )
            prepared = hc.record_manual_deepfetch_waiver(
                seeded["context_ref"],
                expected_seed_ref=seeded["seed"]["ref"],
                expected_seed_hash=seeded["seed"]["hash"],
                idempotency_key=f"{key_prefix}-waiver",
            )
            body = {
                "title": f"Sub-question {idx}: robustness across cohort {idx}",
                "objective": f"Evaluate generalization under shift {idx}. " * 55,
                "completion_criteria": f"Verify calibration error <= 0.05 on split {idx}. " * 55,
                "background": f"Historical baseline analysis for cohort {idx}. " * 55,
                "scope_and_constraints": f"Fixed compute budget and frozen splits {idx}. " * 45,
            }
            saved = hc.save_manual_question_proposal(
                seeded["context_ref"],
                content=body,
                expected_basis_hash=prepared["research_path"]["basis_hash"],
                idempotency_key=f"{key_prefix}-proposal",
            )
            hc.confirm_manual_question_proposal(
                seeded["context_ref"],
                proposal_ref=saved["proposal"]["ref"],
                proposal_hash=saved["proposal"]["hash"],
                idempotency_key=f"{key_prefix}-confirm",
            )
            for _ in range(8):
                if not hc.reconcile_once():
                    break
            done = hc.query_manual_question_creation(seeded["context_ref"])
            assert done["status"] == "completed"
            with runtime._database.read() as conn:
                q_ref = str(
                    conn.execute(
                        text("SELECT question_ref FROM rg_manual_questions WHERE context_ref = :c"),
                        {"c": seeded["context_ref"]},
                    ).scalar_one()
                )
            created_q_refs.append(q_ref)

        # Mark half of the manual Questions as pruned to exercise active-before-pruned L1 prioritization
        with runtime._database.fenced_write() as conn:
            for idx, q_ref in enumerate(created_q_refs):
                if idx % 2 == 1:
                    conn.execute(
                        text("UPDATE rg_question_lifecycle SET status = 'pruned', revision = revision + 1 WHERE question_ref = :q"),
                        {"q": q_ref},
                    )

        # Must compress L1 <= 96 KiB without KeyError, distinguish accepted vs skipped stages,
        # and emit directly callable continuation_readers.
        ctx = reader(runtime).writing_context(quest_ref)
        l1_questions = ctx["questions"]
        assert len(canonical_json(l1_questions).encode("utf-8")) <= 96 * 1024
        assert all("lifecycle_status" in q for q in l1_questions)

        # First cycle had NoViableCandidate -> idea & reasoning accepted, plan & bundle skipped!
        root_entry = next(q for q in l1_questions if q["question_ref"] == quest["question_ref"])
        assert root_entry["cycles"], "Expected cycle directory on root Question"
        c0 = root_entry["cycles"][0]
        assert "idea" in c0["stages_accepted"]
        assert "reasoning" in c0["stages_accepted"]
        assert "plan" in c0["stages_skipped"]
        assert "bundle" in c0["stages_skipped"]

        # Continuation readers must exist and be directly callable!
        assert ctx["continuation_readers"], "Expected callable continuation_readers when L1 exceeds 96 KiB"
        assert "next_offset" not in ctx
        for cont_reader in ctx["continuation_readers"]:
            op = cont_reader["operation_id"]
            args = cont_reader["arguments"]
            assert op in {"research_graph.questions.page", "research_graph.question_history.read"}
            if op == "research_graph.questions.page":
                page = discover_questions(
                    rg, rm,
                    quest_ref=quest_ref, offset=args["offset"], limit=args["limit"],
                )
                assert page["total"] == 15
                assert len(page["items"]) > 0

        # NoViableCandidate.no_viable must be preserved in L2 idea artifact, and L3 hashless read must work!
        idea_art = next(a for a in ctx["scientific_artifacts"] if a["stage"] == "idea")
        assert idea_art["scientific_fields"].get("no_viable") is not None
        reasoning_art = next(a for a in ctx["scientific_artifacts"] if a["stage"] == "reasoning")
        assert "version_ref" not in reasoning_art["reader"]["arguments"]
        # Real L3 hashless read of reasoning_content_*
        r_page = read_content(
            rg, rm, quest_ref=quest_ref, **reasoning_art["reader"]["arguments"], offset=0, limit=65536
        )
        assert json.loads(r_page["text"])["essence"] == reasoning_art["scientific_fields"]["essence"]

        # Real L3 hashless read of ae_stage_commits (reasoning commit_ref)
        commit_ref = reasoning_art["commit_ref"]
        c_page = read_content(rg, rm, quest_ref=quest_ref, source_ref=commit_ref, offset=0, limit=65536)
        assert json.loads(c_page["text"])["commit_ref"] == commit_ref

        # Zero 64-hex anywhere in writing_context
        hex_leaks = _collect_hex64_and_retired(ctx)
        assert hex_leaks == [], f"64-hex / retired leaks in writing_context: {hex_leaks}"
    finally:
        runtime.close()


def test_writing_l2_prioritizes_reasoning_and_target_cards_over_prose_and_avoids_pending_override(
    tmp_path: Path,
) -> None:
    runtime = _runtime(tmp_path / "l2-priority", idea_skill=_DeterministicIdeaSkill(),
                       plan_skill=_DeterministicPlanSkill(no_gap=False))
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = quest["quest_ref"]
        _finish_idea_stage(runtime)
        for _ in range(16):
            if runtime.plan_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.plan_stage.process_once()

        plan_commit = runtime.plan_stage.query_current()["stage_commit"]
        cycle_ref = plan_commit["cycle_ref"]
        with runtime._database.read() as conn:
            plan_req = conn.execute(
                text("SELECT request_ref FROM ae_stage_run_requests WHERE cycle_ref = :c AND stage = 'plan' LIMIT 1"),
                {"c": cycle_ref},
            ).one()
            plan_row = conn.execute(
                text("SELECT * FROM rg_formal_plan_decisions WHERE quest_ref = :q LIMIT 1"),
                {"q": quest_ref},
            ).mappings().one()

        _insert_target_graph_and_targets(
            runtime,
            quest_ref=quest_ref,
            cycle_ref=cycle_ref,
            request_ref=str(plan_req.request_ref),
            run_ref=str(plan_row["run_ref"]),
            attempt_ref=str(plan_row["attempt_ref"]),
            fence_ref=str(plan_row["fence_ref"]),
            formal_plan_ref=str(plan_row["formal_plan_ref"]),
            plan_content_ref=str(plan_row["plan_content_ref"]),
            plan_document_hash=str(plan_row["plan_document_hash"]),
            graph_ref="target_graph_w1",
            targets=[("target_wdeclined001", "declined_target"), ("target_wblocker0002", "blocker_target")],
        )
        with runtime._database.fenced_write() as conn:
            conn.execute(
                text(
                    "INSERT INTO ar_target_handoff_manifests "
                    "(manifest_ref, target_ref, handoff_json, handoff_hash, semantic_barrier_fact_ref, published_at) "
                    "VALUES ('target_handoff_manifest_wdecl001', 'target_wdeclined001', :h1, :hh1, NULL, 102.0), "
                    "('target_handoff_manifest_wblk0002', 'target_wblocker0002', :h2, :hh2, NULL, 103.0)"
                ),
                {
                    "h1": canonical_json({
                        "terminal": {
                            "kind": "unlaunched_target_cancellation",
                            "barrier_kind": "authorization_declined",
                            "reason": "Human rejected GPU spend",
                        }
                    }),
                    "hh1": "1" * 64,
                    "h2": canonical_json({
                        "terminal": {
                            "kind": "technical_blocker",
                            "origin": "system",
                            "reason": "Kernel OOM confirmed",
                        }
                    }),
                    "hh2": "2" * 64,
                },
            )

        ctx = reader(runtime).writing_context(quest_ref)
        cards = {c["target_ref"]: c for c in ctx["target_outcomes"]}
        assert cards["target_wdeclined001"]["status"] == "cancelled"
        assert cards["target_wdeclined001"]["barrier"]["kind"] == "authorization_declined"
        assert cards["target_wblocker0002"]["status"] == "technical_blocker"
        assert cards["target_wblocker0002"]["barrier"]["origin"] == "system"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 5. research_memory.research_notes.read for Companion + multi-Target reuse + clean descriptions
# ---------------------------------------------------------------------------

def test_companion_research_notes_read_multi_target_reuse_and_clean_descriptions(tmp_path: Path) -> None:
    assert "research_memory.research_notes.read" in ROOT_ROLE_OPERATION_DELTAS["companion"]

    runtime, lifecycle, memory, _authority, handle, workspace, old = _root_finalizer_fixture(tmp_path / "notes-reuse")
    try:
        note_text = "# Shared Target Note\nObserved drift coefficient = 0.0420.\n"
        analysis = workspace / "outputs" / "analysis"
        analysis.mkdir(parents=True, exist_ok=True)
        (analysis / "research-note.md").write_text(note_text, encoding="utf-8")
        workspace_ref, _ = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            root_session_ref=handle.root_session_ref,
            attempt_ref=handle.execution_attempt_ref,
            fence_ref=handle.execution_fence_ref,
        )
        evidence = replace(
            old,
            workspace_ref=workspace_ref,
            final_text=note_text,
            final_text_sha256=hashlib.sha256(note_text.encode("utf-8")).hexdigest(),
        )
        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_SystemEvidenceReader(),
            measurement_authority=runtime.owners.research_graph,
        )
        accepted = finalizer.finalize(handle=handle, evidence=evidence)
        assert accepted.status == "rm_accepted"

        rm = runtime.owners.research_memory
        with runtime._database.read() as conn:
            quest_ref = str(
                conn.execute(
                    text("SELECT quest_ref FROM rg_target_graphs g JOIN rg_targets t ON t.graph_ref = g.graph_ref WHERE t.target_ref = :t"),
                    {"t": handle.target_ref},
                ).scalar_one()
            )
            t_row = dict(conn.execute(text("SELECT * FROM rg_targets WHERE target_ref = :t"), {"t": handle.target_ref}).mappings().one())
            launch_row = dict(conn.execute(text("SELECT * FROM ar_target_launches WHERE target_ref = :t"), {"t": handle.target_ref}).mappings().one())
            dd_row = dict(conn.execute(text("SELECT * FROM ar_bundle_dispatch_decisions WHERE decision_ref = :d"), {"d": launch_row["dispatch_decision_ref"]}).mappings().one())
            lc_row = dict(conn.execute(text("SELECT * FROM ar_target_root_lifecycles WHERE target_ref = :t"), {"t": handle.target_ref}).mappings().one())
            comp_row = dict(conn.execute(text("SELECT * FROM ar_target_root_completions WHERE target_ref = :t"), {"t": handle.target_ref}).mappings().one())
            man_row = dict(conn.execute(text("SELECT * FROM rm_target_root_completion_manifests WHERE target_ref = :t"), {"t": handle.target_ref}).mappings().one())

        # Open the Companion session before inserting the second synthetic target row into the same graph
        hc = runtime.owners.human_collaboration
        hc.send_companion_message(f"quest:{quest_ref}", "Inspect shared research note.", "notes-session-seed")
        session = hc.query_companion(f"quest:{quest_ref}")

        # Extract the real RM note version_ref from the finalized manifest
        entries = json.loads(man_row["entries_json"])
        note_entry = next(e for e in entries if isinstance(e, dict) and e.get("research_note"))
        note_version_ref = str(
            (note_entry.get("binding") or {}).get("version_ref")
            or note_entry["research_note"]["version_ref"]
        )

        # Clone Target A's finalized manifest for a second Target B in the same Quest sharing the EXACT SAME immutable note version_ref!
        t2_ref = "target_note_reuse_b"
        with runtime._database.fenced_write() as conn:
            t2 = {
                **t_row,
                "target_ref": t2_ref,
                "target_key": "target_note_reuse_b",
                "ordinal": int(t_row["ordinal"]) + 1,
                "spec_hash": canonical_hash({"t": t2_ref, "k": "spec"}),
                "receipt_ref": "rg_target_rcpt_reuse_b",
                "receipt_hash": canonical_hash({"t": t2_ref, "k": "rcpt"}),
            }
            t_cols = ", ".join(t2.keys())
            t_vals = ", ".join(f":{k}" for k in t2.keys())
            conn.execute(text(f"INSERT INTO rg_targets ({t_cols}) VALUES ({t_vals})"), t2)

            dd2 = {
                **dd_row,
                "decision_ref": "dispatch_reuse_b",
                "generation": int(dd_row["generation"]) + 1,
                "selected_target_refs_json": json.dumps([t2_ref]),
                "decision_hash": canonical_hash({"t": t2_ref, "k": "dd"}),
                "idempotency_key": "dd-idem-reuse-b",
                "request_hash": canonical_hash({"t": t2_ref, "k": "dd_req"}),
                "receipt_ref": "ar_dd_rcpt_reuse_b",
                "receipt_hash": canonical_hash({"t": t2_ref, "k": "dd_rcpt"}),
            }
            dd_cols = ", ".join(dd2.keys())
            dd_vals = ", ".join(f":{k}" for k in dd2.keys())
            conn.execute(text(f"INSERT INTO ar_bundle_dispatch_decisions ({dd_cols}) VALUES ({dd_vals})"), dd2)

            ln2 = {
                **launch_row,
                "launch_ref": "target_launch_reuse_b",
                "operation_ref": "launch_op_reuse_b",
                "target_ref": t2_ref,
                "target_run_ref": "target_run_reuse_b",
                "status": "admitted",
                "root_session_ref": None,
                "execution_attempt_ref": None,
                "execution_fence_ref": None,
                "execution_input_binding_ref": None,
                "execution_input_binding_receipt_ref": None,
                "execution_input_binding_receipt_hash": None,
                "current_handle_json": None,
                "current_handle_hash": None,
                "dispatch_decision_ref": "dispatch_reuse_b",
                "idempotency_key": "launch-idem-reuse-b",
                "request_hash": canonical_hash({"t": t2_ref, "k": "ln_req"}),
                "receipt_ref": "ar_launch_rcpt_reuse_b",
                "receipt_hash": canonical_hash({"t": t2_ref, "k": "ln_rcpt"}),
            }
            ln_cols = ", ".join(ln2.keys())
            ln_vals = ", ".join(f":{k}" for k in ln2.keys())
            conn.execute(text(f"INSERT INTO ar_target_launches ({ln_cols}) VALUES ({ln_vals})"), ln2)

            lc2 = {
                **lc_row,
                "lifecycle_ref": "target_lc_reuse_b",
                "target_ref": t2_ref,
                "launch_ref": "target_launch_reuse_b",
                "target_run_ref": "target_run_reuse_b",
                "root_session_ref": "harness_session_reuse_b",
                "target_attempt_ref": "harness_attempt_reuse_b",
                "target_fence_ref": "harness_fence_reuse_b",
                "status": "running",
                "completion_ref": None,
                "idempotency_key": "lc-idem-reuse-b",
                "request_hash": canonical_hash({"t": t2_ref, "k": "lc_req"}),
            }
            lc_cols = ", ".join(lc2.keys())
            lc_vals = ", ".join(f":{k}" for k in lc2.keys())
            conn.execute(text(f"INSERT INTO ar_target_root_lifecycles ({lc_cols}) VALUES ({lc_vals})"), lc2)

            comp2 = {
                **comp_row,
                "completion_ref": "comp_reuse_b",
                "target_ref": t2_ref,
                "target_run_ref": "target_run_reuse_b",
                "target_attempt_ref": "harness_attempt_reuse_b",
                "target_fence_ref": "harness_fence_reuse_b",
                "harness_operation_ref": "hop_reuse_b",
                "evidence_ref": "ev_reuse_b",
                "artifact_snapshot_hash": canonical_hash({"t": t2_ref, "k": "snap"}),
                "payload_hash": canonical_hash({"t": t2_ref, "k": "comp_p"}),
                "idempotency_key": "comp-idem-reuse-b",
                "receipt_ref": "ar_comp_rcpt_reuse_b",
                "receipt_hash": canonical_hash({"t": t2_ref, "k": "comp_r"}),
            }
            c_cols = ", ".join(comp2.keys())
            c_vals = ", ".join(f":{k}" for k in comp2.keys())
            conn.execute(text(f"INSERT INTO ar_target_root_completions ({c_cols}) VALUES ({c_vals})"), comp2)

            man2 = {
                **man_row,
                "manifest_ref": "manifest_reuse_b",
                "completion_ref": "comp_reuse_b",
                "target_ref": t2_ref,
                "target_run_ref": "target_run_reuse_b",
                "artifact_snapshot_hash": canonical_hash({"t": t2_ref, "k": "msnap"}),
                "payload_hash": canonical_hash({"t": t2_ref, "k": "man_p"}),
                "idempotency_key": "man-idem-reuse-b",
                "receipt_ref": "rm_man_rcpt_reuse_b",
                "receipt_hash": canonical_hash({"t": t2_ref, "k": "man_r"}),
            }
            m_cols = ", ".join(man2.keys())
            m_vals = ", ".join(f":{k}" for k in man2.keys())
            conn.execute(text(f"INSERT INTO rm_target_root_completion_manifests ({m_cols}) VALUES ({m_vals})"), man2)

        # Direct RM read WITHOUT question_ref when 2 Targets share the same immutable note version_ref MUST succeed!
        note_doc = rm.read_question_research_note(
            quest_ref=quest_ref,
            question_ref=None,
            version_ref=note_version_ref,
        )
        assert note_doc["body"] == note_text

        # Through real SemanticMcpGateway as authenticated Companion
        scope_dict = {
            "quest_ref": quest_ref,
            "run_ref": "interaction_notes_1",
            "attempt_ref": "companion_attempt_1",
            "root_session_ref": session["session_ref"],
            "fence_ref": "companion_fence_notes_1",
            "runtime_binding_hash": "e" * 64,
            "generation": 1,
        }
        runtime.owners.agent_runtime.register_external_root_task_scope(
            root_kind="companion", root_runtime_scope=scope_dict,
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
            operation_ids=tuple(sorted(ROOT_ROLE_OPERATION_DELTAS["companion"])),
        )
        status, rpc = gateway.dispatch(
            channel.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "research_memory.research_notes.read",
                    "arguments": {"source": "research_note_body", "source_ref": note_version_ref},
                },
            },
        )
        assert status == 200 and rpc is not None
        resp = rpc["result"]
        assert not resp.get("isError"), resp
        body_payload = json.loads(resp["structuredContent"]["text"])
        assert body_payload["body"] == note_text
        assert "content_hash" not in resp["structuredContent"]
        assert "offset_unit" not in resp["structuredContent"]

        # Verify stage_context_access descriptions have zero residual offset_unit / content_hash
        for op_id in ("research_memory.stage_context.read", "research_memory.research_notes.read"):
            op = gateway._operations[op_id]
            meta_blob = canonical_json({
                "description": op.description,
                "return_description": op.return_description,
                "error_descriptions": op.error_descriptions,
                "input_schema": op.input_schema,
            })
            assert "offset_unit" not in meta_blob
            assert "content_hash" not in meta_blob
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 6. Writing material optional content_hash + zero 64-hex in Agent message & path
# ---------------------------------------------------------------------------

def test_writing_material_optional_content_hash_and_zero_hex64_in_message_and_path(tmp_path: Path) -> None:
    with_hash = WritingMaterial(version_ref="asset_version_abc123456789", content_hash="a" * 64, role="source")
    without_hash = WritingMaterial(version_ref="asset_version_abc123456789", role="source")
    assert with_hash.content_hash == "a" * 64
    assert without_hash.content_hash is None

    src = tmp_path / "note.txt"
    src.write_text("Primary result: AUR = 0.4990", encoding="utf-8")
    runtime = build_production_runtime(prepare_data_root(tmp_path / "mat-clean"))
    try:
        rm = runtime.owners.research_memory
        accepted = rm.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="note.txt",
                media_type="text/plain",
                content=b"Primary result: AUR = 0.4990",
            ),
            idempotency_key="mat-clean-1",
        )
        assert accepted.status == "accepted"
        asset = accepted.asset
        req = WritingRequest(
            requirements="Write concise methods.",
            materials=[WritingMaterial(version_ref=asset.version_ref, content_hash=asset.content_hash, role="source")],
        )
        msg = writing_message(
            req,
            "Write methods.",
            rm,
            science={"quest_ref": "quest_1", "background": "Clean bg"},
            workspace_root=tmp_path / "ws",
            input_key="writing-req-1",
        )
        task, _ = json.JSONDecoder().raw_decode(msg.split("写作任务（普通助手会话）：\n", 1)[1])
        mat = task["materials"][0]
        assert "content_hash" not in mat
        assert "manifest_hash" not in mat
        assert "source_receipt" not in mat
        assert "path" not in mat
        assert mat["reader"] == {
            "operation_id": "research_memory.content.read",
            "arguments": {"source_ref": asset.version_ref, "version_ref": asset.version_ref},
        }
        assert rm.read_asset_content_page(asset.version_ref)["text"] == "Primary result: AUR = 0.4990"
        leaks = _collect_hex64_and_retired(task)
        assert leaks == [], f"64-hex / retired leaks in writing task: {leaks}"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 7. External Writing safe forwarding: Anthropic thinking skip + AttributeError NOT swallowed
# ---------------------------------------------------------------------------

def test_writing_content_anthropic_thinking_skipped_and_attribute_error_not_swallowed(tmp_path: Path) -> None:
    response = {
        "type": "message",
        "stop_reason": "end_turn",
        "content": [
            {"type": "thinking", "thinking": "internal chain of thought"},
            {"type": "redacted_thinking", "data": "opaque"},
            {"type": "text", "text": "Clean final section."},
        ],
    }
    with observed_endpoint(response) as (url, calls):
        text_out = generate(
            task_selection(url, "anthropic_messages"),
            {"messages": [{"role": "user", "content": "Draft section 2."}]},
            environment=restricted_environment(tmp_path, url),
        )
    assert text_out == "Clean final section."
    assert len(calls) == 1

    url = "https://writer.example/v1/messages"
    env = restricted_environment(tmp_path, url)

    class _BrokenOpenerResponse:
        def __enter__(self):
            return self
        def __exit__(self, *_a):
            return False
        def read(self, _n):
            raise AttributeError("simulated_internal_bug")

    with pytest.raises(AttributeError, match="simulated_internal_bug"):
        generate(
            task_selection(url, "anthropic_messages"),
            {"messages": [{"role": "user", "content": "Trigger bug."}]},
            environment=env,
            opener=lambda _req, *, timeout: _BrokenOpenerResponse(),
        )


# ---------------------------------------------------------------------------
# 8. Shared pre-call billing ledger (Q4)
# ---------------------------------------------------------------------------

def _setup_target_writing_gateway(tmp_path: Path):
    runtime, _lifecycle, _memory, _authority, handle, _workspace, _old = _root_finalizer_fixture(tmp_path)
    runtime.owners.agent_runtime.harness_runs.start_operation(
        run_ref=handle.target_run_ref,
        operation_ref="writing-content-active-op",
        generation=1,
        invocation_hash="a" * 64,
        resume=False,
    )
    with runtime._database.read() as conn:
        binding_hash = str(
            conn.execute(
                text("SELECT capability_binding_hash FROM ar_harness_runs WHERE run_ref = :ref"),
                {"ref": handle.target_run_ref},
            ).scalar_one()
        )
    gateway = runtime.harnesses._gateway

    def _issue_for(attempt_ref: str, root_session_ref: str, fence_ref: str):
        ch, _ = gateway.issue_channel(
            run_ref=handle.target_run_ref,
            attempt_ref=attempt_ref,
            root_session_ref=root_session_ref,
            fence_ref=fence_ref,
            capability_binding_hash=binding_hash,
            root_kind="target",
            phase="target_root",
            operation_ids=("assistant.content.generate",),
        )

        def _call(arguments: dict) -> dict:
            status, rpc = gateway.dispatch(
                ch.token,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "assistant.content.generate", "arguments": arguments},
                },
            )
            assert status == 200 and rpc is not None
            return rpc["result"]

        return _call

    call_gen1 = _issue_for(
        handle.execution_attempt_ref,
        handle.root_session_ref,
        handle.execution_fence_ref,
    )

    def _rotate_session():
        new_attempt = f"{handle.execution_attempt_ref}_rot2"
        new_session = f"{handle.root_session_ref}_rot2"
        new_fence = f"{handle.execution_fence_ref}_rot2"
        with runtime._database.fenced_write() as conn:
            conn.execute(
                text(
                    "UPDATE ar_harness_runs "
                    "SET attempt_ref = :att, root_session_ref = :rs, fence_ref = :f, attempt_generation = attempt_generation + 1 "
                    "WHERE run_ref = :run"
                ),
                {
                    "att": new_attempt,
                    "rs": new_session,
                    "f": new_fence,
                    "run": handle.target_run_ref,
                },
            )
        return _issue_for(new_attempt, new_session, new_fence)

    return runtime, call_gen1, _rotate_session


@pytest.mark.parametrize("failure_mode", ["truncated_json_eof", "truncated_utf8_multibyte_eof", "incomplete_read"])
def test_writing_content_shared_billable_ledger_eof_unknown_blocks_across_rotation_and_unblocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_mode: str,
) -> None:
    from meta_research import writing_content

    runtime, call_gen1, rotate_session = _setup_target_writing_gateway(tmp_path / f"billable-{failure_mode}")
    try:
        url = "https://writer.example/v1/messages"
        env_dir = tmp_path / f"env-{failure_mode}"
        env_dir.mkdir(parents=True, exist_ok=True)
        env = restricted_environment(env_dir, url)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        selection = task_selection(url, "anthropic_messages")
        args = {"model": selection, "messages": [{"role": "user", "content": "Write abstract."}]}

        calls = {"count": 0}

        class _FailingResp:
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False
            def read(self, _n):
                if failure_mode == "incomplete_read":
                    raise IncompleteRead(b'{"type":"message"', 100)
                if failure_mode == "truncated_utf8_multibyte_eof":
                    # Cut mid-way through a 3-byte Chinese UTF-8 sequence (\xe4\xb8\xad = '中')
                    return b'{"type":"message","content":[{"type":"text","text":"\xe4\xb8'
                return b'{"type":"message","content":[{"type":"text","text":"half'

        def _opener(req, *, timeout):
            calls["count"] += 1
            if calls["count"] == 1:
                return _FailingResp()
            return BytesIO(json.dumps({
                "type": "message",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Recovered cleanly after verification."}],
            }).encode("utf-8"))

        monkeypatch.setattr(writing_content, "_open_content_model", _opener)

        r1 = call_gen1(args)
        assert r1["isError"] is True
        env1 = r1["structuredContent"]
        assert env1["effect_status"] == "unknown"
        assert "reconcile_reader" not in env1
        assert calls["count"] == 1
        # F4: First unknown response MUST already carry the extcall_* verification handle!
        m1 = re.search(r"(extcall_[0-9a-f]{24})", env1["message"])
        assert m1 is not None, f"Expected extcall_ ref on FIRST unknown response: {env1}"
        assert "verified_unresolved_call_ref" in env1["message"]
        first_call_ref = m1.group(1)

        # Rotate Target attempt_ref / root_session_ref / fence_ref -> SAME logical scope target:{target_ref} MUST stay blocked!
        call_gen2 = rotate_session()
        r2 = call_gen2(args)
        assert r2["isError"] is True
        env2 = r2["structuredContent"]
        assert env2["effect_status"] == "unknown"
        assert "reconcile_reader" not in env2
        assert calls["count"] == 1, "Blind re-dispatch occurred after Target rotation!"

        m2 = re.search(r"(extcall_[0-9a-f]{24})", env2["message"])
        assert m2 is not None and m2.group(1) == first_call_ref

        r3 = call_gen2({**args, "verified_unresolved_call_ref": first_call_ref})
        assert not r3.get("isError"), r3
        assert r3["structuredContent"]["content"] == "Recovered cleanly after verification."
        assert calls["count"] == 2
    finally:
        runtime.close()


def test_writing_content_preserves_paid_text_when_finish_call_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from meta_research import writing_content
    from meta_research.billable_call_ledger import (
        billable_ledger_health_status,
        reset_billable_ledger_health_status,
    )

    reset_billable_ledger_health_status()
    runtime, call_gen1, _rotate = _setup_target_writing_gateway(tmp_path / "billable-preserve")
    try:
        url = "https://writer.example/v1/messages"
        env_dir = tmp_path / "env-preserve"
        env_dir.mkdir(parents=True, exist_ok=True)
        env = restricted_environment(env_dir, url)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        selection = task_selection(url, "anthropic_messages")
        args = {"model": selection, "messages": [{"role": "user", "content": "Write results."}]}

        monkeypatch.setattr(
            writing_content,
            "_open_content_model",
            lambda _req, *, timeout: BytesIO(json.dumps({
                "type": "message",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Paid valuable manuscript text."}],
            }).encode("utf-8")),
        )

        ledger = runtime.external_mcp.billable_ledger
        orig_finish = ledger.finish_call

        def _failing_finish(call_ref: str, state: str) -> None:
            if state == "completed":
                raise sqlite3.OperationalError("database or disk is full")
            return orig_finish(call_ref, state)

        monkeypatch.setattr(ledger, "finish_call", _failing_finish)

        resp = call_gen1(args)
        assert not resp.get("isError"), resp
        assert resp["structuredContent"]["content"] == "Paid valuable manuscript text."
        health = billable_ledger_health_status()
        assert health["degraded"] is True
        assert int(health["failure_count"]) >= 1
    finally:
        reset_billable_ledger_health_status()
        runtime.close()


# ---------------------------------------------------------------------------
# 9. Three-protocol accurate errors (Q5) + zero unmapped warnings + zero details.correction + skill doc parity
# ---------------------------------------------------------------------------

def test_writing_content_three_protocol_errors_zero_unmapped_zero_correction_and_skill_docs_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    from meta_research import writing_content

    runtime, call_gen1, _rotate = _setup_target_writing_gateway(tmp_path / "q5-errors")
    try:
        def _invoke_with(protocol: str, *, status: int = 200, body: dict | bytes, msg_tag: str):
            url = f"https://writer.example/{protocol}/{msg_tag}"
            env_dir = tmp_path / f"env-{protocol}-{msg_tag}"
            env_dir.mkdir(parents=True, exist_ok=True)
            env = restricted_environment(env_dir, url)
            for k, v in env.items():
                monkeypatch.setenv(k, v)
            sel = task_selection(url, protocol)
            attempts = {"n": 0}
            raw_bytes = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

            def _opener(req, *, timeout):
                attempts["n"] += 1
                if status != 200:
                    raise urllib.error.HTTPError(url, status, "err", {}, BytesIO(raw_bytes))
                return BytesIO(raw_bytes)

            monkeypatch.setattr(writing_content, "_open_content_model", _opener)
            resp = call_gen1({"model": sel, "messages": [{"role": "user", "content": f"Draft {msg_tag}"}]})
            return resp, attempts["n"]

        with caplog.at_level(logging.WARNING):
            for proto, err_body in (
                ("openai_chat_completions", {"error": {"code": "context_length_exceeded", "message": "maximum context length exceeded"}}),
                ("openai_responses", {"error": {"code": "context_length_exceeded", "message": "Input exceeds context window"}}),
                ("anthropic_messages", {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long: 210000 tokens > 200000 maximum"}}),
            ):
                resp, n = _invoke_with(proto, status=400, body=err_body, msg_tag="overflow")
                assert n == 1, "System must NOT auto-shrink/retry on context_overflow"
                assert resp["isError"] is True
                env_out = resp["structuredContent"]
                assert env_out["code"] in ALL_ERROR_CODES
                assert env_out["owner"] == "agent"
                assert env_out["effect_status"] == "not_applied"
                assert env_out["path"] == "messages"
                assert "context_overflow" in env_out["message"]
                assert "correction" not in env_out and "details" not in env_out

            for proto, trunc_body in (
                ("anthropic_messages", {"type": "message", "stop_reason": "max_tokens", "content": [{"type": "text", "text": "Half cut text"}]}),
                ("openai_chat_completions", {"choices": [{"finish_reason": "length", "message": {"content": "Half cut text"}}]}),
                ("openai_responses", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": [{"type": "message", "content": [{"type": "output_text", "text": "Half cut text"}]}]}),
            ):
                resp, n = _invoke_with(proto, status=200, body=trunc_body, msg_tag="trunc")
                assert n == 1
                assert resp["isError"] is True
                env_out = resp["structuredContent"]
                assert env_out["code"] in ALL_ERROR_CODES
                assert env_out["owner"] == "agent"
                assert env_out["effect_status"] == "not_applied"
                assert "output_truncated" in env_out["message"]
                assert "Half cut text" not in json.dumps(resp)

            resp_400, _ = _invoke_with(
                "openai_chat_completions",
                status=400,
                body={"error": {"type": "invalid_request_error", "message": "unsupported temperature"}},
                msg_tag="bad400",
            )
            assert resp_400["isError"] is True
            assert resp_400["structuredContent"]["code"] == "input.invalid"
            assert resp_400["structuredContent"]["owner"] == "agent"
            assert "request_rejected" in resp_400["structuredContent"]["message"]

            for status_code, tag in ((401, "auth401"), (403, "auth403")):
                resp_auth, _ = _invoke_with(
                    "anthropic_messages",
                    status=status_code,
                    body={"error": {"message": "invalid api key"}},
                    msg_tag=tag,
                )
                assert resp_auth["isError"] is True
                assert resp_auth["structuredContent"]["code"] == "provider.failed"
                assert resp_auth["structuredContent"]["effect_status"] == "not_applied"

            resp_429, _ = _invoke_with(
                "openai_chat_completions",
                status=429,
                body={"error": {"message": "rate limit"}},
                msg_tag="rl429",
            )
            assert resp_429["isError"] is True
            assert resp_429["structuredContent"]["code"] == "resource.exhausted"
            assert resp_429["structuredContent"]["effect_status"] == "not_applied"

            resp_504, _ = _invoke_with(
                "openai_chat_completions",
                status=504,
                body=b"gateway timeout",
                msg_tag="to504",
            )
            assert resp_504["isError"] is True
            assert resp_504["structuredContent"]["code"] == "provider.failed"
            assert resp_504["structuredContent"]["effect_status"] == "unknown"
            assert "reconcile_reader" not in resp_504["structuredContent"]

        unmapped_logs = [r for r in caplog.records if "error_bridge_unmapped_legacy_code" in r.getMessage()]
        assert unmapped_logs == [], f"Unexpected unmapped legacy bridge logs: {[r.getMessage() for r in unmapped_logs]}"

        with runtime._database.read() as conn:
            audit_rows = conn.execute(
                text("SELECT payload_json FROM durable_feed WHERE event_type = 'system.error_contract'")
            ).scalars().all()
        parsed_audits = [json.loads(r) for r in audit_rows]
        auth_audits = [
            a for a in parsed_audits
            if (a.get("native_meta") or {}).get("http_status") in {401, 403}
        ]
        assert len(auth_audits) == 2
        assert all(a["owner"] == "operator" for a in auth_audits)

        skills_root = Path(writing_content.__file__).parent / "skills"
        companion_md = (skills_root / "companion-work.md").read_text(encoding="utf-8")
        writing_md = (skills_root / "writing-report" / "SKILL.md").read_text(encoding="utf-8")
        handoff_md = (skills_root / "writing-report" / "references" / "context-and-handoff.md").read_text(encoding="utf-8")

        assert "details.reason_code" not in handoff_md
        assert "details.correction" not in handoff_md
        for key in ("code", "owner", "effect_status", "path", "message"):
            assert f"`{key}`" in handoff_md, f"Missing View 3a key `{key}` in context-and-handoff.md"
        for marker in ("context_overflow", "output_truncated", "verified_unresolved_call_ref", "max_tokens", "max_output_tokens"):
            assert marker in handoff_md, f"Missing `{marker}` in context-and-handoff.md"
        assert "research_memory.research_notes.read" in companion_md
        assert "rg_overview" in companion_md
        assert "context_overflow" in writing_md and "output_truncated" in writing_md
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 10. Codex Review Bucket-1 Regressions (F2: L2 100-cycle shell cap; F3: missing delta baseline)
# ---------------------------------------------------------------------------

def test_writing_l2_strictly_bounds_hundreds_of_accepted_stage_artifacts_within_256k_limit(
    tmp_path: Path,
) -> None:
    """F2 regression: many real accepted Cycles whose unbudgeted artifact shells alone exceed 96 KiB
    must stay strictly within L2's 96 KiB UTF-8 budget, report omitted counts + continuation_readers,
    and pass the unchanged 256 Ki-char Writing admission limit end-to-end.
    """
    from meta_research.research_overview import ResearchOverviewReader

    class _MultiCycleIdeaSkill(_DeterministicIdeaSkill):
        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(
                draft,
                primary_session_ref=request.native_session_ref or f"idea-sess-{request.stage_request_ref}",
            )

    class _VerboseTransitionReasoningSkill(CurrentReasoningSkill):
        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(
                draft,
                primary_session_ref=request.native_session_ref or f"reasoning-sess-{request.stage_request_ref}",
            )

        def _result_parts(self, request):
            outcome, transition = super()._result_parts(request)
            transition = dict(transition)
            transition["cycle_focus"] = (
                f"Long-horizon synthesis focus for {request.stage_request_ref}: "
                + ("evaluate cross-cohort invariance and calibration drift under shift. " * 220)
            )
            return outcome, transition

    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "l2-longrun-cycles"),
        proposal_drafter=SnapshotAwareProposalDrafter(),
        intent_drafting_provider=_DeterministicDraftingAdapter(),
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=DeterministicDeepFetchProvider(),
        acquisition_provider=RecordingAcquisitionProvider(),
        idea_skill_provider=_MultiCycleIdeaSkill(no_viable=True),
        plan_skill_provider=_DeterministicPlanSkill(no_gap=False),
        reasoning_skill_provider=_VerboseTransitionReasoningSkill(),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        quest_ref = quest["quest_ref"]
        # Run 8 real Cycles (16 real accepted idea+reasoning artifacts; >120 KiB of shells alone)
        for _ in range(8):
            _finish_idea_stage(runtime)
            for _step in range(14):
                cur = _tick_reasoning(runtime)
                if cur["stage_commit"] is not None:
                    break

        ctx = reader(runtime).writing_context(quest_ref)
        l2_bytes = (
            len(canonical_json(ctx["scientific_artifacts"]).encode("utf-8"))
            + len(canonical_json(ctx["target_outcomes"]).encode("utf-8"))
        )
        assert l2_bytes <= ResearchOverviewReader._WRITING_L2_BUDGET_BYTES, (
            f"L2 exceeded 96 KiB budget: {l2_bytes}"
        )
        assert ctx["scientific_artifacts_omitted_count"] > 0
        assert len(ctx["scientific_artifacts"]) < 16
        assert ctx["availability"] == "accepted_scientific_content"
        assert ctx["continuation_readers"], "Expected continuation_readers when L2 omits older artifacts"

        # Real end-to-end Companion Writing admission must pass unchanged 256 Ki-char ceiling!
        turn = runtime.owners.human_collaboration.send_companion_message(
            f"quest:{quest_ref}",
            "Synthesize the multi-cycle research trajectory.",
            "long-quest-writing-admission",
            writing_request={"requirements": "Synthesize all 8 cycles."},
        )
        assert turn["assistant_status"] == "queued"
        assert len(turn["message"]) <= 256 * 1024
    finally:
        runtime.close()


def test_companion_followup_missing_delta_baseline_sends_revised_goal_instead_of_unchanged(
    tmp_path: Path,
) -> None:
    """F3 regression: if the persisted delta baseline file is missing before a follow-up turn,
    Companion must honestly re-send the current Goal/background (never lying unchanged=True),
    then resume deduplication once the baseline is rewritten.
    """
    runner = _JobControlledRunner(
        [
            {"reply": "Turn 1 acknowledged.", "agent_proposal": None},
            {"reply": "Turn 2 read revised goal.", "agent_proposal": None},
            {"reply": "Turn 3 deduplicated again.", "agent_proposal": None},
        ],
        thread_id="sess-delta-loss-1",
    )
    provider_root = tmp_path / "provider-delta-loss"
    adapter = CodexCompanionAdapter(provider_root, process_runner=runner)
    runtime, quest_ref, _question_ref, author, asset = _setup_goal_evolution_fixture(
        tmp_path / "missing-delta-baseline", companion_adapter=adapter
    )
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:18769")
    try:
        hc = runtime.owners.human_collaboration

        # Turn 1 completes and persists delta baseline
        hc.send_companion_message(f"quest:{quest_ref}", "Turn 1 hello.", "delta-loss-t1")
        assert hc.process_drafting_once()
        delta_dir = provider_root / "companion-turn-deltas"
        baseline_files = list(delta_dir.glob("*.json"))
        assert len(baseline_files) == 1

        # Simulate missing/lost baseline file AND user revising the Quest Goal + background
        for bf in baseline_files:
            bf.unlink()
        revised_goal_text = "Revised goal after baseline loss: measure phase-transition sharpness."
        revised_bg_text = "Revised background after baseline loss: cohort B replaced cohort A."
        _evolve_goal(
            runtime,
            quest_ref,
            author,
            asset,
            replacement={
                "goal": revised_goal_text,
                "completion_criteria": "Verify transition sharpness across 3 cohorts.",
                "background": revised_bg_text,
            },
            effect_id="delta-loss-goal-rev",
        )

        # Turn 2: missing baseline -> MUST honestly include revised goal & background, NOT unchanged:true!
        hc.send_companion_message(f"quest:{quest_ref}", "Turn 2 check goal.", "delta-loss-t2")
        assert hc.process_drafting_once()
        t2_prompt = runner.calls[1][1]
        assert revised_goal_text in t2_prompt
        assert revised_bg_text in t2_prompt
        assert '"unchanged":true' not in t2_prompt

        # Turn 3: baseline was re-written at end of Turn 2 -> unchanged Goal deduplicates again!
        hc.send_companion_message(f"quest:{quest_ref}", "Turn 3 quick question.", "delta-loss-t3")
        assert hc.process_drafting_once()
        t3_prompt = runner.calls[2][1]
        assert '"unchanged":true' in t3_prompt
        assert revised_goal_text not in t3_prompt
    finally:
        runtime.close()
