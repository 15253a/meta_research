"""Ticket #10 S1 cross-question IdeaSet reuse, 1-SQL slimming & consumer tests."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.context_presentation import scientific_handoff
from meta_research.database import Database
from tests.migration_support import _upgrade_to_revision
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_graph import _scientific_outcome_one_line
from meta_research.research_overview import _extract_reasoning_skeleton


REPO_ROOT = Path(__file__).resolve().parents[1]


def _method_sources(rel_path: str, method_name: str) -> list[str]:
    path = REPO_ROOT / rel_path
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == method_name:
            found.append(ast.get_source_segment(src, node) or "")
    if not found:
        raise AssertionError(f"Method {method_name} not found in {rel_path}")
    return found


def test_s1_security_debloat_dismantled_6col_hash_and_nested_verify() -> None:
    rg_sources = _method_sources(
        "src/meta_research/owners/research_graph.py",
        "verify_accepted_idea_set_binding",
    )
    rg_impl = [s for s in rg_sources if "rg_idea_outcome_decisions" in s]
    assert rg_impl, "Expected SQLiteResearchGraphReceiptVerifier.verify_accepted_idea_set_binding"
    rg_src = rg_impl[0]
    assert "outcome_kind = 'idea_set'" in rg_src
    assert "decision = 'accepted'" in rg_src
    assert "quest_ref = :quest_ref" in rg_src
    assert "verify_idea_outcome_decision" not in rg_src
    assert "idea_content_receipt_hash" not in rg_src
    assert "canonical_hash" not in rg_src

    ae_src = _method_sources(
        "src/meta_research/owners/advancement_engine.py",
        "_verify_reused_stage_asset_skip_basis",
    )[0]
    assert "rg_idea_outcome_decisions" in ae_src
    assert "asset_cycle.question_ref != cycle.question_ref" not in ae_src
    assert "verify_idea_outcome_decision" not in ae_src


def test_verify_accepted_idea_set_binding_one_sql_allows_cross_question_blocks_cross_quest_and_draft(
    tmp_path: Path,
) -> None:
    from meta_research.owners.research_graph import (
        SQLiteResearchGraph,
        SQLiteResearchGraphReceiptVerifier,
    )

    db_path = tmp_path / "s1.sqlite3"
    _upgrade_to_revision(db_path, "head")
    db = Database(db_path)

    with db.write() as conn:
        h = "a" * 64
        conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
        conn.execute(
            text(
                "INSERT INTO rg_idea_outcome_decisions ("
                "decision_ref, request_ref, submission_ref, run_ref, attempt_ref, fence_ref, "
                "initialization_id, quest_ref, question_ref, context_pack_ref, "
                "question_content_ref, question_content_hash, question_receipt_ref, question_receipt_hash, "
                "idea_content_ref, idea_content_receipt_ref, idea_content_receipt_hash, "
                "execution_receipt_ref, execution_receipt_hash, "
                "outcome_kind, payload_hash, outcome_hash, reviewed_draft_hash, review_hash, "
                "decision, outcome_ref, reason_code, feedback_json, feedback_hash, "
                "receipt_ref, receipt_hash, decided_at"
                ") VALUES ("
                "'dec_1', 'req_i1', 'sub_1', 'run_1', 'att_1', 'fen_1', "
                "'init_1', 'quest_1', 'question_src', 'cp_1', "
                "'qc_1', :h, 'qrcpt_1', :h, "
                "'ic_1', 'r_1', :h, "
                "'ex_1', :h, "
                "'idea_set', :h, :h, :h, :h, "
                "'accepted', 'idea_outcome_crossq1', NULL, '[]', :h, 'drcpt_1', :h, 1.0)"
            ),
            {"h": h},
        )
        conn.execute(
            text(
                "INSERT INTO rg_idea_outcome_decisions ("
                "decision_ref, request_ref, submission_ref, run_ref, attempt_ref, fence_ref, "
                "initialization_id, quest_ref, question_ref, context_pack_ref, "
                "question_content_ref, question_content_hash, question_receipt_ref, question_receipt_hash, "
                "idea_content_ref, idea_content_receipt_ref, idea_content_receipt_hash, "
                "execution_receipt_ref, execution_receipt_hash, "
                "outcome_kind, payload_hash, outcome_hash, reviewed_draft_hash, review_hash, "
                "decision, outcome_ref, reason_code, feedback_json, feedback_hash, "
                "receipt_ref, receipt_hash, decided_at"
                ") VALUES ("
                "'dec_2', 'req_i2', 'sub_2', 'run_2', 'att_2', 'fen_2', "
                "'init_1', 'quest_1', 'question_src', 'cp_2', "
                "'qc_1', :h, 'qrcpt_1', :h, "
                "'ic_2', 'r_2', :h, "
                "'ex_2', :h, "
                "'idea_set', :h, :h, :h, :h, "
                "'rejected', NULL, 'reference.invalid', '[]', :h, 'drcpt_2', :h, 1.0)"
            ),
            {"h": h},
        )
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")

    rg = SQLiteResearchGraph.__new__(SQLiteResearchGraph)
    rg._database = db
    rg._receipt_verifier = SQLiteResearchGraphReceiptVerifier.__new__(SQLiteResearchGraphReceiptVerifier)
    rg._receipt_verifier._database = db
    # Cross-question inside same quest_1 passes even with bogus legacy hash fields!
    binding = SimpleNamespace(
        outcome_kind="idea_set",
        outcome_ref="idea_outcome_crossq1",
        idea_set={"quest_ref": "quest_1", "question_ref": "question_src"},
    )
    rg.verify_accepted_idea_set_binding(binding, quest_ref="quest_1")

    # Cross-Quest rejected
    with pytest.raises(OwnerConflict, match="accepted_idea_set_binding_invalid"):
        rg.verify_accepted_idea_set_binding(binding, quest_ref="quest_OTHER")

    # Missing / rejected IdeaSet rejected
    missing = SimpleNamespace(
        outcome_kind="idea_set",
        outcome_ref="idea_outcome_missing",
        idea_set={"quest_ref": "quest_1"},
    )
    with pytest.raises(OwnerConflict, match="accepted_idea_set_binding_invalid"):
        rg.verify_accepted_idea_set_binding(missing, quest_ref="quest_1")


def test_reasoning_consumers_project_six_fields_without_disposition() -> None:
    outcome = {
        "essence": "Model A improves OOD accuracy by 4.2%.",
        "big_picture": "Supports shifting primary focus to OOD regularization.",
        "key_findings": [{"statement": "OOD +4.2%", "evidence_refs": ["target_commit_1"]}],
        "cruxes": [{"problem": "Small N", "why_critical": "Need larger eval split"}],
        "reframing": "Reframe objective around worst-group error.",
        "question_impacts": [{"question_ref": "q_2", "statement": "Deprioritize baseline B"}],
    }
    line = _scientific_outcome_one_line(outcome, max_chars=72)
    assert line == "Model A improves OOD accuracy by 4.2%"

    handoff = scientific_handoff(outcome, source_ref="reasoning_outcome_test1", next_action="next_cycle")
    assert handoff["essence"]["text"] == outcome["essence"]
    assert handoff["big_picture"]["text"] == outcome["big_picture"]
    assert "disposition" not in handoff

    skeleton = _extract_reasoning_skeleton(
        [
            {
                "status": "accepted",
                "content": outcome,
                "transition": {"transition_kind": "complete_quest"},
            }
        ]
    )
    assert skeleton is not None
    assert skeleton["essence"] == outcome["essence"]
    assert skeleton["key_findings_count"] == 1
    assert skeleton["cruxes_count"] == 1
    assert skeleton["transition_kind"] == "complete_quest"
    assert "disposition" not in skeleton


def _make_s1_reasoning_skill(*, new_question: dict[str, object] | None, target_ref: str | None, reuse_ref: str | None, entry_stage: str = "plan"):
    from meta_research.reasoning_skill import ReasoningSkillDraft
    from test_public_reasoning_stage import _MultiRunReasoningSkill

    class _S1Skill(_MultiRunReasoningSkill):
        def generate_draft(self, request):
            draft = super().generate_draft(request)
            out = dict(draft.draft)
            if new_question is not None:
                out["new_question"] = dict(new_question)
            nc = dict(out["next_cycle_proposal"])
            effective_target = target_ref if target_ref is not None else request.question_ref
            nc["target_question_ref"] = effective_target
            if effective_target == "$new_question":
                nc.pop("target_question_anchor_ref", None)
            else:
                nc["target_question_anchor_ref"] = effective_target
            nc["entry_stage"] = entry_stage
            if entry_stage == "plan" and reuse_ref is not None:
                nc["typed_skip_basis_refs_by_stage"] = {"idea": [reuse_ref]}
            else:
                nc["typed_skip_basis_refs_by_stage"] = {}
            out["next_cycle_proposal"] = nc
            return ReasoningSkillDraft(
                draft=out,
                primary_session_ref=draft.primary_session_ref,
                adapter_kind=draft.adapter_kind,
            )

    return _S1Skill(entry_stage=entry_stage)


def test_e2e_s1_new_question_plan_reuses_cross_question_idea_set_and_survives_restart(
    tmp_path: Path,
) -> None:
    from test_public_bundle_stage import _ReplanBundleSkill
    from test_public_plan_stage import _DeterministicIdeaSkill, _finish_idea_stage
    from test_public_reasoning_stage import (
        _MultiRunPlanSkill,
        _confirm_deepfetch_quest,
        _finish_plan_and_bundle,
        _reasoning_runtime,
    )

    data_path = tmp_path / "ac3-s1-restart"
    new_q = {
        "question": {
            "title": "S1 transfer question reusing accepted IdeaSet",
            "objective": "Test cross-question Plan entry via explicit accepted IdeaSet.",
            "completion_criteria": "Plan runs cleanly against reused IdeaSet.",
            "background": "Created directly in Reasoning with S1.",
            "scope_and_constraints": "No Idea regeneration.",
        },
        "why_separate": "Independent evaluation axis sharing the accepted IdeaSet.",
        "acquisition_mode": "direct",
    }
    plan_skill = _MultiRunPlanSkill(no_gap=False)
    runtime = _reasoning_runtime(
        data_path,
        reasoning_skill=_make_s1_reasoning_skill(
            new_question=new_q,
            target_ref="$new_question",
            reuse_ref=None,  # populated after Idea finishes
            entry_stage="plan",
        ),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=plan_skill,
        bundle_skill=_ReplanBundleSkill(),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        idea = _finish_idea_stage(runtime)
        idea_outcome_ref = str(idea["stage_commit"]["outcome_ref"])
        _finish_plan_and_bundle(runtime)

        # Swap in S1 skill pointing directly to $new_question + entry_stage='plan' + accepted IdeaSet
        s1_skill = _make_s1_reasoning_skill(
            new_question=new_q,
            target_ref="$new_question",
            reuse_ref=idea_outcome_ref,
            entry_stage="plan",
        )
        runtime.reasoning_stage._provider = s1_skill
        for _ in range(20):
            state = runtime.reasoning_stage.query_current()
            if state["stage_commit"] is not None:
                break
            runtime.reasoning_stage.process_once()
        committed = runtime.reasoning_stage.query_current()
        assert committed["stage_commit"] is not None
        created_qref = committed["transition"]["created_question_ref"]
        assert created_qref and created_qref != quest["question_ref"]

        fg = runtime.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))
        assert fg is not None
        assert fg["question_ref"] == created_qref
        assert fg["stage"] == "plan"
        successor_cycle_ref = str(fg["cycle_ref"])
        # AE display must permit cross-question reused IdeaSet
        display = runtime.owners.advancement_engine.query_cycle_stage_display(
            str(quest["quest_ref"]), successor_cycle_ref
        )
        assert display is not None
    finally:
        runtime.close()

    # Restart runtime from disk and verify Plan stage picks up the reused cross-question IdeaSet!
    replay_plan_skill = _MultiRunPlanSkill(no_gap=False)
    restarted = _reasoning_runtime(
        data_path,
        reasoning_skill=_make_s1_reasoning_skill(
            new_question=None, target_ref=None, reuse_ref=None, entry_stage="idea"
        ),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=replay_plan_skill,
        bundle_skill=_ReplanBundleSkill(),
    )
    try:
        replayed_fg = restarted.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))
        assert replayed_fg is not None
        assert replayed_fg["cycle_ref"] == successor_cycle_ref
        assert replayed_fg["question_ref"] == created_qref
        assert replayed_fg["stage"] == "plan"
        for _ in range(16):
            plan_view = restarted.plan_stage.query_current()
            if plan_view["stage_commit"] is not None:
                break
            assert restarted.plan_stage.process_once(), restarted.plan_stage.transient_error
        plan_req = restarted.owners.advancement_engine.query_plan_stage_request(successor_cycle_ref)
        assert plan_req is not None
        assert plan_req.accepted_idea_set is not None
        assert plan_req.accepted_idea_set.outcome_ref == idea_outcome_ref
    finally:
        restarted.close()


def test_e2e_s1_invalid_reuse_ref_rejects_back_to_reasoning_without_downgrade(
    tmp_path: Path,
) -> None:
    from test_public_bundle_stage import _ReplanBundleSkill
    from test_public_plan_stage import _DeterministicIdeaSkill, _finish_idea_stage
    from test_public_reasoning_stage import (
        _MultiRunPlanSkill,
        _confirm_deepfetch_quest,
        _finish_plan_and_bundle,
        _reasoning_runtime,
    )

    runtime = _reasoning_runtime(
        tmp_path / "ac3-s1-invalid-reject",
        reasoning_skill=_make_s1_reasoning_skill(
            new_question=None,
            target_ref=None,
            reuse_ref="idea_outcome_nonexistent_draft",
            entry_stage="plan",
        ),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_MultiRunPlanSkill(no_gap=False),
        bundle_skill=_ReplanBundleSkill(),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_and_bundle(runtime)

        saw_rejected = False
        for _ in range(12):
            runtime.reasoning_stage.process_once()
            view = runtime.reasoning_stage.query_current()
            if view["reasoning_acceptance"]["status"] == "rejected":
                saw_rejected = True
                assert view["stage_commit"] is None
                # Must clear _transient_error on recoverable rejection (RG rejection-sleep fix)
                assert runtime.reasoning_stage.transient_error is None
                break
        assert saw_rejected, "Expected invalid reuse_idea_set_ref to reject back to Reasoning"
        fg = runtime.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))
        assert fg is not None and fg["stage"] == "reasoning"
    finally:
        runtime.close()


def test_e2e_complete_quest_triggers_confirmation_card_and_never_auto_completes(
    tmp_path: Path,
) -> None:
    from meta_research.runtime_status import RuntimeStatusReader
    from test_public_quest_completion import (
        _accepted_candidate,
        _completion_runtime,
    )

    runtime = _completion_runtime(tmp_path / "ac4-complete-quest")
    try:
        quest, _accepted, _decision, _binding = _accepted_candidate(runtime)
        # Quest MUST NOT be marked completed before human confirmation
        ending = runtime.owners.advancement_engine.query_quest_ending(str(quest["quest_ref"]))
        assert ending is None
        status_before = RuntimeStatusReader(runtime._database).query()
        assert status_before["state"] != "completed"
        assert status_before["pending_quest_completion"] is not None
        # QuestCompletionService auto-discovers pending complete_quest and prepares confirmation card
        for _ in range(5):
            runtime.reasoning_stage.process_once()
            runtime.quest_completion.process_once()
            if runtime.owners.human_collaboration.query_current_quest_completion() is not None:
                break
        card = runtime.owners.human_collaboration.query_current_quest_completion()
        assert card is not None
        assert card["candidate_completion"]["kind"] == "complete_quest"
        ending_after_card = runtime.owners.advancement_engine.query_quest_ending(str(quest["quest_ref"]))
        assert ending_after_card is None
        # Human rejection must NOT complete the Quest and must loop cleanly
        preview = runtime.owners.human_collaboration.preview_quest_completion(
            str(card["context_ref"]),
            idempotency_key="ac4-preview",
        )
        rejected = runtime.owners.human_collaboration.decide_quest_completion(
            preview_ref=str(preview["ref"]),
            preview_hash=str(preview["hash"]),
            decision="rejected",
            idempotency_key="ac4-reject",
        )
        assert rejected["decision"] == "rejected"
        assert runtime.owners.advancement_engine.query_quest_ending(str(quest["quest_ref"])) is None
        status_after_reject = RuntimeStatusReader(runtime._database).query()
        assert status_after_reject["pending_quest_completion"] is None
    finally:
        runtime.close()


def test_e2e_budget_unknown_to_known_across_deepfetch_no_deadlock(
    tmp_path: Path,
) -> None:
    from dataclasses import replace
    from meta_research.reasoning_skill import (
        RESEARCH_TIME_BUDGET_UNKNOWN,
        validate_reasoning_skill_draft,
        ReasoningSkillDraft,
    )
    from test_reasoning_skill_adapter import (
        _request,
        _stage_output,
        _research_time_snapshot,
    )

    # P0-A5: budget shifting from unknown -> concrete 64-hex revision never blocks handoff/validation
    req_unknown = replace(
        _request(),
        research_time_budget_revision=RESEARCH_TIME_BUDGET_UNKNOWN,
        research_time_snapshot=None,
    )
    output = _stage_output()
    draft = ReasoningSkillDraft(
        draft=output,
        primary_session_ref="provider-session:1",
        adapter_kind="deterministic-test",
    )
    h1 = validate_reasoning_skill_draft(req_unknown, draft)

    req_known = replace(
        _request(),
        research_time_budget_revision="a" * 64,
        research_time_snapshot=_research_time_snapshot(budget_revision="a" * 64),
    )
    h2 = validate_reasoning_skill_draft(req_known, draft)
    assert h1 == h2
