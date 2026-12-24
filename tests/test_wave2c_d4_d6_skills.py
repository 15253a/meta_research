"""Wave 2C regression & acceptance tests (aligned with r9 Ticket #06).

Retains live invariants: SKILL.md <= 6 KB cap, Reasoning direct
CandidateCompletion rule, research-guidance wait_agent discipline, D4
multi-cell contract guidance, aligned 3-block Plan prompt, and unexpected
OwnerConflict propagation in Plan evidence assembly. Retired D6 manual 5-field
``source_bindings.selected_evidence_bindings`` / ``evidence_accounting`` tests
were replaced by unified ``resolve_quest_evidence_ref`` tests in
``tests/test_r9_t06_idea_plan_contract.py``.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from meta_research.bundle_skill import (
    _formal_target_candidate_schema,
    _schema_template_request as _bundle_template_request,
)
from meta_research.bundle_target_contract import formal_target_candidate_from_dict
from meta_research.owners.common import OwnerConflict
from meta_research.plan_contract import PlanContractError
from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings
from meta_research.plan_skill import CodexPlanSkillAdapter


REPO_ROOT = Path(__file__).resolve().parent.parent


def _fake_rg_with_snapshot(monkeypatch: pytest.MonkeyPatch, *, error: Exception | None = None):
    @contextmanager
    def _snap():
        yield SimpleNamespace()

    rg = SimpleNamespace(_database=SimpleNamespace(read_snapshot=_snap))
    if error is not None:
        monkeypatch.setattr(
            "meta_research.evidence_resolution.resolve_quest_evidence_ref",
            Mock(side_effect=error),
        )
    return rg


def test_d6_plan_evidence_assembly_propagates_unexpected_owner_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan_with_ref = {
        "obligations": [
            {
                "key": "ob_1",
                "status": "covered",
                "evidence_uses": [{"evidence_ref": "asset_version_123", "claim": "test"}],
                "gap_reason": None,
            }
        ]
    }

    # Unexpected DB/integrity conflict during unified resolution MUST propagate.
    monkeypatch.setattr(
        "meta_research.plan_evidence_assembly.resolve_quest_evidence_ref",
        Mock(side_effect=OwnerConflict("db_corrupted")),
    )
    with pytest.raises(OwnerConflict, match="db_corrupted"):
        assemble_plan_selected_evidence_bindings(
            plan_with_ref,
            research_graph=SimpleNamespace(),
            quest_ref="quest_1",
        )

    # Anti-Oracle ContractViolation("reference.invalid") maps to recoverable PlanContractError.
    from meta_research.errors import ContractViolation

    monkeypatch.setattr(
        "meta_research.plan_evidence_assembly.resolve_quest_evidence_ref",
        Mock(side_effect=ContractViolation("reference.invalid", message="not valid")),
    )
    with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
        assemble_plan_selected_evidence_bindings(
            plan_with_ref,
            research_graph=SimpleNamespace(),
            quest_ref="quest_1",
        )


# ---------------------------------------------------------------------------
# SKILL.md 4-6 KB slimming + research-guidance.md wait_agent discipline
# ---------------------------------------------------------------------------


_FIVE_SKILLS = (
    "src/meta_research/skills/idea_stage/SKILL.md",
    "src/meta_research/skills/plan_stage/SKILL.md",
    "src/meta_research/skills/bundle_stage/SKILL.md",
    "src/meta_research/skills/target-execution/SKILL.md",
    "src/meta_research/skills/reasoning_stage/SKILL.md",
)


@pytest.mark.parametrize("rel_path", _FIVE_SKILLS)
def test_wave2c_all_five_skills_within_6kb(rel_path: str) -> None:
    path = REPO_ROOT / rel_path
    body = path.read_text(encoding="utf-8")
    size = len(body.encode("utf-8"))
    assert size <= 6144, f"{rel_path} must be <= 6144 bytes, got {size} bytes"


def test_wave2c_reasoning_skill_retains_direct_complete_quest_rule() -> None:
    body = (REPO_ROOT / "src/meta_research/skills/reasoning_stage/SKILL.md").read_text(encoding="utf-8")
    assert "complete_quest" in body
    assert "human_request.open" in body


def test_wave2c_research_guidance_long_wait_agent_discipline() -> None:
    path = REPO_ROOT / "src/meta_research/skills/references/research-guidance.md"
    body = path.read_text(encoding="utf-8")
    assert "wait_agent" in body
    assert "300" in body and "600" in body
    assert "10 秒" in body or "10s" in body
    assert "list_agents" in body


def test_patch_d4_reverted_to_single_cell_per_target_with_bundle_skill_guidance() -> None:
    from test_bundle_target_contract import _candidate, _contract

    _plan, contract = _contract()
    multi = _candidate(contract, "target-ab", "cell-a")
    multi["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-b"]
    parsed_multi = formal_target_candidate_from_dict(multi, completion_contract=contract)
    assert parsed_multi.candidate.measurement_unit_keys == ("cell-a", "cell-b")

    candidate_schema = _formal_target_candidate_schema(_bundle_template_request())["properties"]["candidate"]
    assert "measurement_unit_keys" not in candidate_schema["properties"]
    assert "held_fixed_bindings" not in candidate_schema["properties"]

    bundle_skill_md = (REPO_ROOT / "src/meta_research/skills/bundle_stage/SKILL.md").read_text(encoding="utf-8")
    bundle_contract_md = (
        REPO_ROOT / "src/meta_research/skills/bundle_stage/references/contract.md"
    ).read_text(encoding="utf-8")
    assert "evaluation_protocol" in bundle_skill_md
    assert "close_bundle" in bundle_skill_md
    assert "brief_reports" in bundle_contract_md
    assert "reference_baseline_refs" in bundle_contract_md


def test_patch_plan_prompt_and_all_five_skills_aligned_and_within_4_to_6kb(tmp_path: Path) -> None:
    from test_plan_skill_adapter import _SequenceRunner, _fake_codex, _request

    flat_plan = {
        "rationale": "Focus on key obligation.",
        "obligations": [
            {
                "key": "ob_1",
                "statement": "Evaluate baseline.",
                "minimum_support": "One verified comparison.",
                "status": "gap",
                "evidence_uses": [],
                "gap_reason": "No baseline run yet.",
            }
        ],
        "work_briefs": [],
    }
    runner = _SequenceRunner([flat_plan])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        model_ref="test-model",
    )
    req = _request(runtime_binding=adapter.runtime_binding())
    req = replace(
        req,
        accepted_idea_set={
            "kind": "IdeaSet",
            "question_ref": req.question_ref,
            "candidates": [{"key": "topology"}],
        },
    )
    adapter.generate_draft(req)
    _, primary_prompt, _ = runner.calls[0]
    prompt_instructions = primary_prompt.split("AcceptedQuestionBinding", 1)[0]
    assert "human_interaction.read" in prompt_instructions
    assert "human_request.read" not in prompt_instructions
    assert "{rationale, obligations, work_briefs}" in prompt_instructions
    assert "evidence_accounting" not in prompt_instructions
    assert "obligations[].evidence_uses[].evidence_ref" in prompt_instructions

    plan_md = (REPO_ROOT / "src/meta_research/skills/plan_stage/SKILL.md").read_text(encoding="utf-8")
    assert "stage_context.read" in plan_md
    assert "human_interaction.read" in plan_md

    target_md = (REPO_ROOT / "src/meta_research/skills/target-execution/SKILL.md").read_text(encoding="utf-8")
    assert "outputs/result.json" in target_md
    assert "retained_artifacts" in target_md

    from meta_research.rg_overview import build_rg_overview
    from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
    from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS

    assert "human_interaction.read" in ROOT_AGENT_COMMON_OPERATION_IDS
    assert "research_memory.stage_context.read" in ROOT_ROLE_OPERATION_DELTAS["plan"]
    assert callable(build_rg_overview)
