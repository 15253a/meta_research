"""TDD behavioral tests for r9 Ticket #06: flat Idea + 3-block Plan + 0099 migration."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.composition import build_production_runtime
from meta_research.context_presentation import stage_context_json, stage_context_view
from meta_research.historical_research import discover_question_cycles
from meta_research.idea_contract import (
    IdeaContractError,
    idea_used_evidence_refs,
    material_outcome_hash,
    material_text,
    validate_idea_outcome,
)
from meta_research.idea_skill import (
    CodexIdeaSkillAdapter,
    IdeaSkillDraft,
    IdeaSkillRequest,
    IdeaSkillResult,
    _outcome_envelope_schema,
)
from meta_research.migration import upgrade_database
from meta_research.owners.agent_runtime import IdeaRuntimeBinding, PlanRuntimeBinding
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.paths import prepare_data_root
from meta_research.plan_contract import (
    PLAN_DOCUMENT_SCHEMA_REF,
    PlanContractError,
    material_plan_hash,
    validate_plan_document,
)
from meta_research.plan_skill import (
    PlanSkillDraft,
    PlanSkillRequest,
    PlanSkillResult,
    _plan_envelope_schema,
)
from meta_research.plan_stage import _public_commit as _plan_public_commit
from meta_research.research_content import read_content
from meta_research.research_overview import _extract_idea_skeleton, _extract_plan_skeleton
from migration_support import schema_head
from test_public_plan_stage import _confirm_direct_quest, _runtime as _plan_runtime

_HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")


def _sample_idea_set(
    *,
    question_ref: str = "question_test1",
    context_pack_ref: str = "idea_ctx_test1",
    key: str = "idea_a",
    direction: str = "Compare x² + 1 vs baseline.",
    rationale: str = "Distinct mathematical regime.",
    unknowns: str = "",
    evidence_refs: list[str] | None = None,
    recommendation: str | None = "Prefer idea_a first.",
    notes: str = "",
) -> dict[str, object]:
    return {
        "kind": "IdeaSet",
        "question_ref": question_ref,
        "context_pack_ref": context_pack_ref,
        "candidates": [
            {
                "key": key,
                "direction": direction,
                "rationale": rationale,
                "unknowns": unknowns,
                "evidence_refs": [] if evidence_refs is None else list(evidence_refs),
            }
        ],
        "recommendation": recommendation,
        "no_viable": None,
        "notes": notes,
    }


def _sample_no_viable(
    *,
    question_ref: str = "question_test1",
    context_pack_ref: str = "idea_ctx_test1",
    evidence_refs: list[str] | None = None,
    notes: str = "",
) -> dict[str, object]:
    return {
        "kind": "NoViableCandidate",
        "question_ref": question_ref,
        "context_pack_ref": context_pack_ref,
        "candidates": None,
        "recommendation": None,
        "no_viable": {
            "summary": "No viable approach under current constraints.",
            "considered": [
                {"approach": "Direct fine-tuning", "why_unviable": "Signal is missing."}
            ],
            "overturn_conditions": ["Labeled rare-morphology cohort becomes available."],
            "evidence_refs": [] if evidence_refs is None else list(evidence_refs),
        },
        "notes": notes,
    }


def _sample_plan_document(
    *,
    question_ref: str = "question_test1",
    idea_set_ref: str = "idea_outcome_test1",
    context_pack_ref: str = "plan_ctx_test1",
    obligations: list[dict[str, object]] | None = None,
    work_briefs: list[dict[str, object]] | None = None,
    selected_evidence_bindings: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    obs = obligations if obligations is not None else [
        {
            "key": "ob_1",
            "statement": "Establish baseline behavior under low light.",
            "minimum_support": "At least one reproducible evaluation.",
            "status": "gap",
            "evidence_uses": [],
            "gap_reason": "No target evaluation has been run yet.",
        }
    ]
    briefs = work_briefs if work_briefs is not None else [
        {
            "key": "brief_1",
            "obligation_keys": ["ob_1"],
            "goal": "Run baseline evaluation.",
            "design_and_constraints": "Use mature framework; compare on fixed split.",
            "idea_refs": ["idea_a"],
        }
    ]
    gap_set = [str(item["key"]) for item in obs if item.get("status") == "gap"]
    return {
        "schema_ref": PLAN_DOCUMENT_SCHEMA_REF,
        "kind": "PlanDocument",
        "question_ref": question_ref,
        "idea_set_ref": idea_set_ref,
        "context_pack_ref": context_pack_ref,
        "rationale": "Focus Cycle 1 on closing ob_1 within advisory appetite.",
        "obligations": obs,
        "work_briefs": briefs,
        "gap_set": gap_set,
        "bundle_disposition": "work_required" if briefs else "no_new_work_required",
        "selected_evidence_bindings": [] if selected_evidence_bindings is None else selected_evidence_bindings,
    }


class _FlatIdeaSkill:
    def __init__(self, *, no_viable: bool = False, evidence_refs: list[str] | None = None) -> None:
        self.no_viable = no_viable
        self.evidence_refs = list(evidence_refs or [])
        self.requests: list[IdeaSkillRequest] = []

    def runtime_binding(self) -> IdeaRuntimeBinding:
        return IdeaRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash({"skill": "t06-idea"}),
            instruction_set_hash=canonical_hash({"instructions": "t06-idea"}),
            model_ref="test-model-v1",
            harness_adapter_ref="test-t06-v1",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        )

    def generate_draft(self, request: IdeaSkillRequest) -> IdeaSkillDraft:
        self.requests.append(request)
        outcome = (
            _sample_no_viable(
                question_ref=request.question_ref,
                context_pack_ref=request.context_pack_ref,
                evidence_refs=self.evidence_refs,
            )
            if self.no_viable
            else _sample_idea_set(
                question_ref=request.question_ref,
                context_pack_ref=request.context_pack_ref,
                evidence_refs=self.evidence_refs,
            )
        )
        return IdeaSkillDraft(
            draft=outcome,
            primary_session_ref=request.native_session_ref or "idea-t06-session-1",
            adapter_kind="test_t06",
        )

    def finalize_draft(self, request: IdeaSkillRequest, draft: IdeaSkillDraft) -> IdeaSkillResult:
        return IdeaSkillResult(
            reviewed_draft=draft.draft,
            final_outcome=draft.draft,
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind="test_t06",
        )

    def execute(self, request: IdeaSkillRequest) -> IdeaSkillResult:
        return self.finalize_draft(request, self.generate_draft(request))


class _ThreeBlockPlanSkill:
    def __init__(
        self,
        *,
        empty_briefs: bool = False,
        bad_plan: dict[str, object] | None = None,
        cited_evidence: list[dict[str, object]] | None = None,
    ) -> None:
        self.empty_briefs = empty_briefs
        self.bad_plan = bad_plan
        self.cited_evidence = cited_evidence
        self.requests: list[PlanSkillRequest] = []
        self.used_bad_once = False

    def runtime_binding(self) -> PlanRuntimeBinding:
        return PlanRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash({"skill": "t06-plan"}),
            instruction_set_hash=canonical_hash({"instructions": "t06-plan"}),
            model_ref="test-model-v1",
            harness_adapter_ref="test-t06-v1",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        )

    def _build_plan(self, request: PlanSkillRequest) -> dict[str, object]:
        if self.bad_plan is not None and not self.used_bad_once:
            self.used_bad_once = True
            return json.loads(json.dumps(self.bad_plan))
        idea_key = request.accepted_idea_set["candidates"][0]["key"]
        obligations = None
        if self.cited_evidence is not None:
            obligations = [
                {
                    "key": "ob_1",
                    "statement": "Verify cited Quest evidence.",
                    "minimum_support": "At least one Quest-verified evidence reference.",
                    "status": "covered",
                    "evidence_uses": list(self.cited_evidence),
                    "gap_reason": None,
                }
            ]
        if self.empty_briefs:
            return _sample_plan_document(
                question_ref=request.question_ref,
                idea_set_ref=request.idea_set_ref,
                context_pack_ref=request.context_pack_ref,
                obligations=obligations,
                work_briefs=[],
            )
        return _sample_plan_document(
            question_ref=request.question_ref,
            idea_set_ref=request.idea_set_ref,
            context_pack_ref=request.context_pack_ref,
            obligations=obligations,
            work_briefs=[
                {
                    "key": "brief_1",
                    "obligation_keys": ["ob_1"],
                    "goal": "Run baseline evaluation.",
                    "design_and_constraints": "Use mature framework on fixed split.",
                    "idea_refs": [idea_key],
                }
            ],
        )

    def generate_draft(self, request: PlanSkillRequest) -> PlanSkillDraft:
        self.requests.append(request)
        return PlanSkillDraft(
            draft=self._build_plan(request),
            primary_session_ref=request.native_session_ref or "plan-t06-session-1",
            adapter_kind="test_t06",
        )

    def finalize_draft(self, request: PlanSkillRequest, draft: PlanSkillDraft) -> PlanSkillResult:
        return PlanSkillResult(
            reviewed_draft=draft.draft,
            final_plan=draft.draft,
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind="test_t06",
        )

    def execute(self, request: PlanSkillRequest) -> PlanSkillResult:
        return self.finalize_draft(request, self.generate_draft(request))


def test_migration_0099_plan_tables_constraints_and_partial_unique_index(tmp_path: Path) -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    db_path = tmp_path / "t06_migration.sqlite3"
    upgrade_database(db_path)

    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "src" / "meta_research" / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head = schema_head()
    assert script.get_heads() == [head]
    assert "0099_r9_t06_plan_contract_migration" in {rev.revision for rev in script.walk_revisions()}

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        version = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        assert version == [(head,)]

        for table in ("rm_plan_documents", "rg_formal_plan_decisions"):
            cols = {row[1]: row for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            assert "answer_contract_hash" in cols
            assert cols["answer_contract_hash"][3] == 0, f"{table}.answer_contract_hash must be nullable"
            ddl = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()[0]
            assert "length(answer_contract_hash)" not in ddl

        rg_ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='rg_formal_plan_decisions'"
        ).fetchone()[0]
        assert "work_required" in rg_ddl
        assert "no_new_work_required" in rg_ddl
        assert "experiments_required" not in rg_ddl
        assert "no_new_experiment_required" not in rg_ddl

        idx_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='uq_rg_formal_plan_one_accepted_per_request'"
        ).fetchone()
        assert idx_sql is not None
        assert "UNIQUE" in idx_sql[0].upper()
        assert "decision = 'accepted'" in idx_sql[0]


def test_idea_flat_contract_material_text_and_recommendation() -> None:
    assert material_text("x² + 1") != material_text("x2 + 1")
    assert material_text("a <= b") != material_text("a < b")
    assert material_text("0.5") != material_text("5")
    assert material_text("a   b\n\tc") == material_text("a b c")

    idea_a = _sample_idea_set(recommendation="Pick route A.")
    idea_b = _sample_idea_set(recommendation="Pick route B.")
    assert material_outcome_hash(idea_a) != material_outcome_hash(idea_b)

    h = validate_idea_outcome(
        idea_a,
        question_ref="question_test1",
        context_pack_ref="idea_ctx_test1",
        accepted_evidence_refs=None,
    )
    assert len(h) == 64
    assert idea_used_evidence_refs(idea_a) == set()

    nv = _sample_no_viable(evidence_refs=[])
    validate_idea_outcome(
        nv,
        question_ref="question_test1",
        context_pack_ref="idea_ctx_test1",
        accepted_evidence_refs=None,
    )
    assert idea_used_evidence_refs(nv) == set()

    # Old double-wrapped or evidence_boundary format must be rejected
    with pytest.raises(IdeaContractError):
        validate_idea_outcome(
            {"outcome": {"kind": "IdeaSet", "payload": {"candidates": []}}},
            question_ref="question_test1",
            context_pack_ref="idea_ctx_test1",
            accepted_evidence_refs=None,
        )

    schema = _outcome_envelope_schema("question_test1", "idea_ctx_test1")
    assert set(schema["properties"]) == {"kind", "candidates", "recommendation", "no_viable", "notes"}


def test_plan_3block_contract_and_error_envelope_aggregation() -> None:
    idea_set = _sample_idea_set()
    valid = _sample_plan_document(work_briefs=[])
    plan_hash = validate_plan_document(
        valid,
        question_ref="question_test1",
        idea_set_ref="idea_outcome_test1",
        context_pack_ref="plan_ctx_test1",
        context_pack_hash="a" * 64,
        accepted_idea_set=idea_set,
        evidence_by_ref={},
        evidence_reference_revision=0,
    )
    assert len(plan_hash) == 64
    assert material_plan_hash(valid)

    # Gap with empty evidence_uses is allowed
    assert valid["obligations"][0]["status"] == "gap"
    assert valid["obligations"][0]["evidence_uses"] == []

    # 10 covered obligations missing evidence must aggregate into 1 error capped at 8 + truncated_count=2
    bad_obs = [
        {
            "key": f"ob_{i}",
            "statement": f"Statement {i}",
            "minimum_support": "Verified evidence.",
            "status": "covered",
            "evidence_uses": [],
            "gap_reason": None,
        }
        for i in range(10)
    ]
    bad_plan = _sample_plan_document(obligations=bad_obs, work_briefs=[])
    with pytest.raises(PlanContractError) as exc_info:
        validate_plan_document(
            bad_plan,
            question_ref="question_test1",
            idea_set_ref="idea_outcome_test1",
            context_pack_ref="plan_ctx_test1",
            context_pack_hash="a" * 64,
            accepted_idea_set=idea_set,
            evidence_by_ref={},
            evidence_reference_revision=0,
        )
    assert len(exc_info.value.issues) == 10
    from meta_research.errors import ValidationIssueCollector
    collector = ValidationIssueCollector()
    collector.extend(exc_info.value.issues)
    envelope = collector.as_stage_rejection(max_items=8)
    assert len(envelope["errors"]) == 8
    assert envelope["truncated_count"] == 2

    schema = _plan_envelope_schema(None)
    assert set(schema["properties"]) == {"rationale", "obligations", "work_briefs"}


def test_context_presentation_strips_hashes_and_uses_canonical_reader_refs() -> None:
    goal_rev = {
        "goal_revision_ref": "goal_rev_abc123def456",
        "sequence": 1,
        "goal": {"goal": "Understand rare morphology.", "completion_criteria": "Clear report."},
        "conditions": [],
    }
    pack = {
        "schema_ref": "meta-research/idea-context-pack/v4",
        "cycle_ref": "cycle_1",
        "quest_goal_revision": goal_rev,
        "literature_binding": {
            "kind": "QuestionLiteratureReference",
            "revision_ref": "qlr_1",
            "records_preview": {"items": [], "reader": {"operation_id": "research_memory.stage_context.read", "arguments": {"source": "literature_records"}}},
        },
    }
    rendered = stage_context_json(
        "idea",
        pack,
        context_pack_ref="ctx_1",
        context_pack_hash="f" * 64,
    )
    view = json.loads(rendered)
    assert "source_context_pack_hash" not in view
    assert "schema_ref" not in view
    assert "schema_ref" not in view["sections"]
    assert "context_pack_hash" not in rendered
    assert "creation_understanding" not in rendered
    assert "operation_id" in view["reader"]
    assert "arguments" in view["reader"]
    assert "operation" not in view["reader"]
    assert "operation_id" in view["research_notes_reader"]
    assert "operation_id" in view["formal_human_guidance_reader"]


def test_no_viable_candidate_skips_plan_and_bundle_reaches_reasoning_and_survives_restart(tmp_path: Path) -> None:
    idea_skill = _FlatIdeaSkill(no_viable=True)
    plan_skill = _ThreeBlockPlanSkill(empty_briefs=False)
    root = tmp_path / "no-viable"
    runtime = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        quest = _confirm_direct_quest(runtime)
        for _ in range(12):
            if not runtime.idea_stage.process_once():
                break
        assert plan_skill.requests == []
        foreground = runtime.owners.advancement_engine.query_active_foregrounds()
        assert foreground
        assert foreground[0]["stage"].lower() == "reasoning"
        # Verify overview skeleton reads NoViableCandidate summary via Branch 2 cycle detail reader
        cycles = discover_question_cycles(
            runtime.owners.research_graph,
            quest_ref=quest["quest_ref"],
            question_ref=quest["question_ref"],
        )
        from meta_research.historical_research import question_history_operations
        from test_dataset_effect_scope_recovery import _scope
        from test_root_workspace import _external_context

        qh_op = question_history_operations(
            research_graph=runtime.owners.research_graph,
            agent_runtime=runtime.owners.agent_runtime,
            research_memory=runtime.owners.research_memory,
        )
        detail = qh_op.handler(
            _external_context(_scope(runtime, quest_ref=quest["quest_ref"])),
            {"question_ref": quest["question_ref"], "cycle_ref": cycles["items"][0]["cycle_ref"]},
        )
        stage = next(s for s in detail["stages"] if s["stage"] == "idea")
        assert stage["reader"]["operation_id"] == "research_memory.content.read"
        assert "version_ref" not in stage["reader"]["arguments"]
        content_ref = stage["reader"]["arguments"]["source_ref"]
        assert content_ref.startswith("idea_content_")
        # Zero 64-hex read_content without version_ref
        page = read_content(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest["quest_ref"],
            source_ref=content_ref,
        )
        assert "content_hash" not in page
        assert "version_ref" not in page
        assert not _HEX64_RE.search(json.dumps(page))
        parsed_body = json.loads(page["text"])
        assert parsed_body["kind"] == "NoViableCandidate"
        skel = _extract_idea_skeleton([{"status": "accepted", "content": parsed_body}])
        assert skel["no_viable"]["summary"] == "No viable approach under current constraints."
    finally:
        runtime.close()

    # Restart and verify durable readback
    restarted = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        foreground = restarted.owners.advancement_engine.query_active_foregrounds()
        assert foreground[0]["stage"].lower() == "reasoning"
    finally:
        restarted.close()


def test_plan_empty_work_briefs_skips_bundle_to_reasoning_and_survives_restart(tmp_path: Path) -> None:
    idea_skill = _FlatIdeaSkill(no_viable=False)
    plan_skill = _ThreeBlockPlanSkill(empty_briefs=True)
    root = tmp_path / "empty-plan"
    runtime = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        quest = _confirm_direct_quest(runtime)
        for _ in range(12):
            if not runtime.idea_stage.process_once():
                break
        for _ in range(12):
            if not runtime.plan_stage.process_once():
                break
        for _ in range(6):
            if not runtime.bundle_stage.process_once():
                break
        assert len(plan_skill.requests) == 1
        assert plan_skill.requests[0].rg_overview is not None
        assert "human_interaction" in plan_skill.requests[0].rg_overview
        assert {"requests", "materials"} <= set(plan_skill.requests[0].rg_overview["human_interaction"])

        cycles = discover_question_cycles(
            runtime.owners.research_graph,
            quest_ref=quest["quest_ref"],
            question_ref=quest["question_ref"],
        )
        from meta_research.historical_research import question_history_operations
        from test_dataset_effect_scope_recovery import _scope
        from test_root_workspace import _external_context

        qh_op = question_history_operations(
            research_graph=runtime.owners.research_graph,
            agent_runtime=runtime.owners.agent_runtime,
            research_memory=runtime.owners.research_memory,
        )
        detail = qh_op.handler(
            _external_context(_scope(runtime, quest_ref=quest["quest_ref"])),
            {"question_ref": quest["question_ref"], "cycle_ref": cycles["items"][0]["cycle_ref"]},
        )
        stages = detail["stages"]
        plan_stage_entry = next(s for s in stages if s["stage"] == "plan")
        assert plan_stage_entry["reader"]["operation_id"] == "research_memory.content.read"
        assert "version_ref" not in plan_stage_entry["reader"]["arguments"]
        plan_content_ref = plan_stage_entry["reader"]["arguments"]["source_ref"]
        assert plan_content_ref.startswith("plan_content_")
        page = read_content(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest["quest_ref"],
            source_ref=plan_content_ref,
        )
        assert "content_hash" not in page
        assert "version_ref" not in page
        plan_doc = json.loads(page["text"])
        assert plan_doc["bundle_disposition"] == "no_new_work_required"
        assert plan_doc["work_briefs"] == []
        skel = _extract_plan_skeleton([{"status": "accepted", "content": plan_doc}])
        assert skel["bundle_disposition"] == "no_new_work_required"
        assert skel["work_briefs"] == []

        bundle_stage_entry = next(s for s in stages if s["stage"] == "bundle")
        assert bundle_stage_entry["disposition"] == "skipped"
        foreground = runtime.owners.advancement_engine.query_active_foregrounds()
        assert foreground[0]["stage"].lower() == "reasoning"

        # Verify _public_commit routes empty work_briefs to Reasoning
        plan_req = runtime.owners.advancement_engine.query_plan_stage_request(cycles["items"][0]["cycle_ref"])
        plan_commit = runtime.owners.advancement_engine.query_plan_stage_commit(plan_req.request_ref)
        plan_run = runtime.owners.agent_runtime.query_plan_stage_run(plan_req.request_ref)
        decision = runtime.owners.research_graph.query_formal_plan_decision(plan_run.execution.submission_ref)
        pub_commit = _plan_public_commit(plan_commit, decision=decision)
        assert pub_commit["next_stage"] == "Reasoning"
    finally:
        runtime.close()

    restarted = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        foreground = restarted.owners.advancement_engine.query_active_foregrounds()
        assert foreground[0]["stage"].lower() == "reasoning"
    finally:
        restarted.close()


def test_plan_non_empty_3block_feeds_bundle_and_survives_restart(tmp_path: Path) -> None:
    idea_skill = _FlatIdeaSkill(no_viable=False)
    plan_skill = _ThreeBlockPlanSkill(empty_briefs=False)
    root = tmp_path / "non-empty-plan"
    runtime = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        quest = _confirm_direct_quest(runtime)
        for _ in range(12):
            if not runtime.idea_stage.process_once():
                break
        for _ in range(12):
            if not runtime.plan_stage.process_once():
                break
        cycles = discover_question_cycles(
            runtime.owners.research_graph,
            quest_ref=quest["quest_ref"],
            question_ref=quest["question_ref"],
        )
        plan_req = runtime.owners.advancement_engine.query_plan_stage_request(cycles["items"][0]["cycle_ref"])
        plan_run = runtime.owners.agent_runtime.query_plan_stage_run(plan_req.request_ref)
        content = runtime.owners.research_memory.query_plan_document(plan_run.execution.submission_ref)
        decision = runtime.owners.research_graph.query_formal_plan_decision(plan_run.execution.submission_ref)
        assert content.answer_contract_hash is None
        assert decision.answer_contract_hash is None
        assert decision.bundle_disposition == "work_required"
        plan_commit = runtime.owners.advancement_engine.query_plan_stage_commit(plan_req.request_ref)
        assert _plan_public_commit(plan_commit, decision=decision)["next_stage"] == "Bundle"

        # Verify Bundle eligibility / request creation succeeds with the 3-block Plan
        runtime.bundle_stage.process_once()
        bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(cycles["items"][0]["cycle_ref"])
        assert bundle_req is not None
        assert bundle_req.accepted_formal_plan is not None
        assert bundle_req.accepted_formal_plan.plan_document["work_briefs"][0]["key"] == "brief_1"
    finally:
        runtime.close()

    restarted = _plan_runtime(root, idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        bundle_req = restarted.owners.advancement_engine.query_bundle_stage_request(cycles["items"][0]["cycle_ref"])
        assert bundle_req is not None
        assert bundle_req.accepted_formal_plan.plan_document["bundle_disposition"] == "work_required"
    finally:
        restarted.close()


def test_prepare_stage_guidance_dedupes_sections_goal_and_uses_chronological_history(tmp_path: Path) -> None:
    adapter = CodexIdeaSkillAdapter.__new__(CodexIdeaSkillAdapter)
    adapter._workspace = tmp_path
    adapter._root_agent_kind = "idea"
    goal_v1 = {"goal_revision_ref": "goal_rev_111111111111", "goal": {"goal": "v1"}, "conditions": []}
    goal_v2 = {"goal_revision_ref": "goal_rev_222222222222", "goal": {"goal": "v2"}, "conditions": []}
    cut_v1 = SimpleNamespace(
        binding=SimpleNamespace(),
        deliveries=(),
        direction_cut={"goal": goal_v1, "conditions": {}},
    )
    adapter._human_guidance_authority = SimpleNamespace(
        freeze_operation_guidance=lambda op: cut_v1,
        human_response_events=lambda scope: (),
    )
    adapter._prior_native_inputs = lambda *a, **kw: ((), False)

    import meta_research.idea_skill as idea_skill_mod
    orig_bind = idea_skill_mod.bind_live_guidance
    orig_hist = idea_skill_mod.native_human_input_history
    idea_skill_mod.bind_live_guidance = lambda *a, **kw: None
    idea_skill_mod.native_human_input_history = lambda *a, **kw: ()
    try:
        view = {
            "sections": {"quest_goal_revision": goal_v1},
            "required_material": {},
        }
        prompt = f"header\nprovider_context_view={json.dumps(view)}\n"
        out, _ = adapter._prepare_stage_guidance(
            run_ref="r1",
            attempt_ref="a1",
            root_session_ref="rs1",
            fence_ref="f1",
            runtime_binding_hash="h" * 64,
            job_ref="j1",
            operation_name="primary",
            prompt=prompt,
            resident=True,
            include_direction=True,
            native_session_ref=None,
        )
        assert "current_goal_and_conditions=" not in out

        # Continuation turn: _prior_native_inputs returns newest-first [turn2(v2), turn1(v1)].
        # _prepare_stage_guidance must reverse it so guidance_prompt sees turn2(v2) as last!
        cut_v2 = SimpleNamespace(
            binding=SimpleNamespace(),
            deliveries=(),
            direction_cut={"goal": goal_v2, "conditions": {}},
        )
        adapter._human_guidance_authority = SimpleNamespace(
            freeze_operation_guidance=lambda op: cut_v2,
            human_response_events=lambda scope: (),
        )
        turn1 = "current_goal_and_conditions=" + canonical_json({"goal": goal_v1, "conditions": {}})
        turn2 = "current_goal_and_conditions=" + canonical_json({"goal": goal_v2, "conditions": {}})
        adapter._prior_native_inputs = lambda *a, **kw: ((turn2, turn1), True)
        out2, _ = adapter._prepare_stage_guidance(
            run_ref="r1",
            attempt_ref="a2",
            root_session_ref="rs1",
            fence_ref="f2",
            runtime_binding_hash="h" * 64,
            job_ref="j2",
            operation_name="primary",
            prompt="continue\n",
            resident=True,
            include_direction=False,
            native_session_ref="ns1",
        )
        assert "current_goal_and_conditions=" not in out2
    finally:
        idea_skill_mod.bind_live_guidance = orig_bind
        idea_skill_mod.native_human_input_history = orig_hist


def test_cited_evidence_valid_and_anti_oracle_rejection_end_to_end(tmp_path: Path) -> None:
    # 1. Valid Quest-scoped asset_version_* & human_response_* flow through Idea + Plan
    idea_skill = _FlatIdeaSkill(no_viable=False)
    plan_skill = _ThreeBlockPlanSkill(empty_briefs=True)
    runtime = _plan_runtime(tmp_path / "cited-valid", idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = str(quest["quest_ref"])
        asset = runtime.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="t06-evidence.txt",
                content=b"Verified observation for Ticket 06.\n",
            ),
            idempotency_key="t06-valid-asset",
        ).asset
        runtime.owners.research_graph.accept_asset_role(
            binding=asset.as_binding(),
            role="quest_source_material",
            quest_ref=quest_ref,
            idempotency_key="t06-valid-asset-role",
        )
        opened = runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Provide observation",
            business_purpose="Ticket 06 test",
            target_assertion={"quest_ref": quest_ref},
            acceptance_conditions=("Share observation.",),
            direct_waiter={
                "waiter_ref": "t06-waiter",
                "generation": 1,
                "target_assertion": {"quest_ref": quest_ref},
                "wait_scope": "local",
                "other_blockers": [],
            },
            quest_ref=quest_ref,
            idempotency_key="t06-human-req",
        )
        replied = runtime.owners.human_collaboration.respond_to_human_request(
            opened["request_ref"],
            decision="provided",
            facts={"observation": "Confirmed human note."},
            note="Note for Ticket 06.",
            idempotency_key="t06-human-resp",
        )
        human_resp_ref = str(replied["response_ref"])
        idea_skill.evidence_refs = [asset.version_ref, human_resp_ref]
        plan_skill.cited_evidence = [
            {"evidence_ref": asset.version_ref, "claim": "Asset confirms setup."},
            {"evidence_ref": human_resp_ref, "claim": "Human note confirms constraint."},
        ]
        for _ in range(12):
            if not runtime.idea_stage.process_once():
                break
        for _ in range(12):
            if not runtime.plan_stage.process_once():
                break
        cycles = discover_question_cycles(
            runtime.owners.research_graph,
            quest_ref=quest_ref,
            question_ref=quest["question_ref"],
        )
        plan_req = runtime.owners.advancement_engine.query_plan_stage_request(cycles["items"][0]["cycle_ref"])
        plan_run = runtime.owners.agent_runtime.query_plan_stage_run(plan_req.request_ref)
        content = runtime.owners.research_memory.query_plan_document(plan_run.execution.submission_ref)
        decision = runtime.owners.research_graph.query_formal_plan_decision(plan_run.execution.submission_ref)
        assert decision is not None and decision.decision == "accepted"
        bindings = content.plan_document["selected_evidence_bindings"]
        assert {b["canonical_ref"] for b in bindings} == {asset.version_ref, human_resp_ref}
        assert not _HEX64_RE.search(json.dumps(bindings))
        for b in bindings:
            assert set(b["reader"]) == {"operation_id", "arguments"}
    finally:
        runtime.close()

    # 2. Invalid / forged / out-of-Quest evidence_ref rejected cleanly by Idea & Plan (anti-Oracle)
    bad_idea = _FlatIdeaSkill(no_viable=False, evidence_refs=["asset_version_forged_999"])
    bad_plan_holder = _ThreeBlockPlanSkill(empty_briefs=True)
    runtime_bad = _plan_runtime(tmp_path / "cited-forged-idea", idea_skill=bad_idea, plan_skill=bad_plan_holder)
    try:
        quest = _confirm_direct_quest(runtime_bad)
        for _ in range(7):
            if not runtime_bad.idea_stage.process_once():
                break
        cycles = discover_question_cycles(
            runtime_bad.owners.research_graph,
            quest_ref=quest["quest_ref"],
            question_ref=quest["question_ref"],
        )
        idea_req = runtime_bad.owners.advancement_engine.query_idea_stage_request(cycles["items"][0]["cycle_ref"])
        with runtime_bad.owners.research_graph._database.read() as connection:
            dec_row = connection.execute(
                text(
                    "SELECT submission_ref FROM rg_idea_outcome_decisions "
                    "WHERE request_ref = :req ORDER BY decided_at ASC LIMIT 1"
                ),
                {"req": idea_req.request_ref},
            ).first()
        assert dec_row is not None
        # First submission was rejected by decide_idea_outcome with reference.invalid
        rejected_decision = runtime_bad.owners.research_graph.query_idea_outcome_decision(
            str(dec_row.submission_ref)
        )
        assert rejected_decision is not None
        assert rejected_decision.decision == "rejected"
        assert rejected_decision.reason_code == "reference.invalid"
        parsed_fb = json.loads(rejected_decision.feedback[0])
        assert parsed_fb["errors"][0]["code"] == "reference.invalid"
    finally:
        runtime_bad.close()

    # 3. Valid Idea, forged ref in Plan rejected by plan_stage/decide_formal_plan
    good_idea = _FlatIdeaSkill(no_viable=False)
    forged_plan = _ThreeBlockPlanSkill(
        empty_briefs=True,
        cited_evidence=[{"evidence_ref": "asset_version_forged_plan_999", "claim": "Forged."}],
    )
    runtime_bad_plan = _plan_runtime(tmp_path / "cited-forged-plan", idea_skill=good_idea, plan_skill=forged_plan)
    try:
        quest = _confirm_direct_quest(runtime_bad_plan)
        for _ in range(12):
            if not runtime_bad_plan.idea_stage.process_once():
                break
        for _ in range(8):
            if not runtime_bad_plan.plan_stage.process_once():
                break
        cycles = discover_question_cycles(
            runtime_bad_plan.owners.research_graph,
            quest_ref=quest["quest_ref"],
            question_ref=quest["question_ref"],
        )
        plan_req = runtime_bad_plan.owners.advancement_engine.query_plan_stage_request(cycles["items"][0]["cycle_ref"])
        plan_run = runtime_bad_plan.owners.agent_runtime.query_plan_stage_run(plan_req.request_ref)
        assert plan_run is None or plan_run.execution is None
        # Ensure Plan stage recorded recoverable rejection for forged evidence ref (no acceptance)
        assert forged_plan.requests
    finally:
        runtime_bad_plan.close()


def test_razor_adjudication_regressions_t06(tmp_path: Path) -> None:
    # #1: Duplicate paper vs LiteratureRecord reconciled cleanly in _frozen_evidence_closure
    from meta_research.evidence_resolution import ResolvedEvidenceRef
    from meta_research.plan_evidence_assembly import sanitize_resolved_evidence_binding
    from meta_research.reasoning_contract import validate_scientific_evidence_selection
    from meta_research.research_overview import ResearchOverviewReader

    # #3: tuple in metadata.variant_run_refs normalized to JSON list
    resolved_tc = ResolvedEvidenceRef(
        entity_kind="target_commit",
        category="empirical",
        canonical_ref="target_commit_abc",
        internal_ref="target_commit_abc",
        quest_ref="quest_1",
        reader={"operation_id": "research_graph.target_formal_results.read", "arguments": {"target_ref": "target_1"}},
        metadata={"target_ref": "target_1", "variant_run_refs": ("variant_run_1", "variant_run_2")},
    )
    sanitized_tc = sanitize_resolved_evidence_binding(resolved_tc)
    assert isinstance(sanitized_tc["metadata"]["variant_run_refs"], list)
    assert sanitized_tc == json.loads(json.dumps(sanitized_tc))

    # #4: plan_contract serializes aggregated ErrorEnvelope directly into diagnostic
    bad_obs = [
        {
            "key": f"ob_{i}",
            "statement": f"Statement {i}",
            "minimum_support": "Verified evidence.",
            "status": "covered",
            "evidence_uses": [],
            "gap_reason": None,
        }
        for i in range(10)
    ]
    with pytest.raises(PlanContractError) as exc_info:
        validate_plan_document(
            _sample_plan_document(obligations=bad_obs, work_briefs=[]),
            question_ref="question_test1",
            idea_set_ref="idea_outcome_test1",
            context_pack_ref="plan_ctx_test1",
            context_pack_hash="a" * 64,
            accepted_idea_set=_sample_idea_set(),
            evidence_by_ref={},
            evidence_reference_revision=0,
        )
    env = json.loads(exc_info.value.diagnostic)
    assert len(env["errors"]) == 8
    assert env["truncated_count"] == 2

    # #1: validate_scientific_evidence_selection passes after deduping paper vs LiteratureRecord
    from meta_research.reasoning_stage import _frozen_evidence_closure
    import meta_research.reasoning_stage as rs_mod
    import meta_research.reasoning_literature as rl_mod

    orig_lit = rl_mod.reasoning_literature_leaves
    orig_plan_leaves = rs_mod.plan_evidence_reuse_leaves
    orig_cur = rs_mod.current_target_evidence_leaves
    lit_leaf = {
        "kind": "LiteratureRecord",
        "ref": "doi:10.1000/test",
        "evidence_basis": "abstract",
        "evidence_basis_ref": "qlr_1",
    }
    paper_leaf = {
        "kind": "paper",
        "ref": "doi:10.1000/test",
        "source_subject_ref": "doi:10.1000/test",
        "reader": {"operation_id": "research_memory.content.read", "arguments": {"source_ref": "doi:10.1000/test"}},
        "metadata": {},
    }
    rl_mod.reasoning_literature_leaves = lambda *a, **kw: [lit_leaf]
    rs_mod.plan_evidence_reuse_leaves = lambda *a, **kw: [paper_leaf]
    rs_mod.current_target_evidence_leaves = lambda *a, **kw: []
    try:
        closure = _frozen_evidence_closure({})
        assert len(closure) == 1
        assert closure[0]["kind"] == "LiteratureRecord"
        validate_scientific_evidence_selection(
            [{"kind": "LiteratureRecord", "ref": "doi:10.1000/test", "finding": "supporting"}],
            frozen_evidence_closure=closure,
        )
    finally:
        rl_mod.reasoning_literature_leaves = orig_lit
        rs_mod.plan_evidence_reuse_leaves = orig_plan_leaves
        rs_mod.current_target_evidence_leaves = orig_cur

    # #6: _writing_artifact omits 64-hex version_ref for plan_content_* and reasoning_content_* (r9 #12a-1 L3 hashless read)
    plan_art = ResearchOverviewReader._writing_artifact(
        {
            "stage": "plan",
            "status": "accepted",
            "source": {"content_ref": "plan_content_123", "content_hash": "a" * 64},
            "content": {"bundle_disposition": "no_new_work_required", "rationale": "r"},
        },
        SimpleNamespace(commit_ref="commit_1", receipt=SimpleNamespace(payload_hash="b" * 64)),
    )
    assert "version_ref" not in plan_art["reader"]["arguments"]
    assert plan_art["reader"]["arguments"]["source_ref"] == "plan_content_123"
    reasoning_art = ResearchOverviewReader._writing_artifact(
        {
            "stage": "reasoning",
            "status": "accepted",
            "source": {"content_ref": "reasoning_content_123", "content_hash": "c" * 64},
            "content": {"disposition": "supported"},
        },
        SimpleNamespace(commit_ref="commit_2", receipt=SimpleNamespace(payload_hash="d" * 64)),
    )
    assert "version_ref" not in reasoning_art["reader"]["arguments"]
    assert reasoning_art["reader"]["arguments"]["source_ref"] == "reasoning_content_123"

    # #5: _prepare_stage_guidance dedupes Goal when conditions dict is populated & strips draft_hash
    adapter = CodexIdeaSkillAdapter.__new__(CodexIdeaSkillAdapter)
    adapter._workspace = tmp_path
    adapter._root_agent_kind = "idea"
    goal_v1 = {
        "goal_revision_ref": "goal_rev_111111111111",
        "draft_hash": "e" * 64,
        "goal": {"goal": "v1"},
    }
    cut = SimpleNamespace(
        binding=SimpleNamespace(),
        deliveries=(),
        direction_cut={
            "goal": goal_v1,
            "conditions": {"runtime_conditions": [], "enduring": [], "basis_ref": "b1"},
        },
    )
    adapter._human_guidance_authority = SimpleNamespace(
        freeze_operation_guidance=lambda op: cut,
        human_response_events=lambda scope: (),
    )
    adapter._prior_native_inputs = lambda *a, **kw: ((), False)
    import meta_research.idea_skill as idea_skill_mod
    orig_bind = idea_skill_mod.bind_live_guidance
    orig_hist = idea_skill_mod.native_human_input_history
    idea_skill_mod.bind_live_guidance = lambda *a, **kw: None
    idea_skill_mod.native_human_input_history = lambda *a, **kw: ()
    try:
        view = {
            "sections": {"quest_goal_revision": {"goal_revision_ref": "goal_rev_111111111111", "goal": {"goal": "v1"}}},
            "required_material": {},
        }
        out, _ = adapter._prepare_stage_guidance(
            run_ref="r1",
            attempt_ref="a1",
            root_session_ref="rs1",
            fence_ref="f1",
            runtime_binding_hash="h" * 64,
            job_ref="j1",
            operation_name="primary",
            prompt=f"hdr\nprovider_context_view={json.dumps(view)}\n",
            resident=True,
            include_direction=True,
            native_session_ref=None,
        )
        assert "current_goal_and_conditions=" not in out
        assert "current_conditions=" in out
        assert "e" * 64 not in out
    finally:
        idea_skill_mod.bind_live_guidance = orig_bind
        idea_skill_mod.native_human_input_history = orig_hist


def test_hiding_material_after_idea_acceptance_does_not_isolate_plan(tmp_path: Path) -> None:
    import base64
    from meta_research.work_materials import quest_material_aliases

    # #2: Idea cites visible M1 -> accepted -> user hides M1 -> Plan still reads/accepts Idea!
    idea_skill = _FlatIdeaSkill(no_viable=False)
    plan_skill = _ThreeBlockPlanSkill(empty_briefs=True)
    runtime = _plan_runtime(tmp_path / "hide-m1", idea_skill=idea_skill, plan_skill=plan_skill)
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = str(quest["quest_ref"])
        receiver = runtime.owners.human_collaboration.material_receiver("quest", quest_ref)
        guided = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Attached M1 material",
            strength=3,
            idempotency_key="t06-m1-reg",
            work_materials={
                "receiver": receiver,
                "selections": [],
                "uploads": [
                    {
                        "relative_path": "m1-visible.txt",
                        "media_type": "text/plain",
                        "content_base64": base64.b64encode(b"Material M1 content.\n").decode("ascii"),
                    }
                ],
                "description": "M1 visible material",
            },
            semantic_scope={"kind": "quest", "quest_ref": quest_ref},
        )
        internal_ref = str(guided["work_materials"][0]["references"][0]["reference_ref"])
        with runtime._database.read() as conn:
            aliases = quest_material_aliases(conn, quest_ref)
        assert [(a.material_key, a.reference_ref) for a in aliases] == [("M1", internal_ref)]
        idea_skill.evidence_refs = ["M1"]
        for _ in range(12):
            if not runtime.idea_stage.process_once():
                break
        idea_cur = runtime.idea_stage.query_current()
        assert idea_cur["stage_commit"] is not None

        # User hides M1 during Plan stage
        runtime.owners.human_collaboration.set_work_material_visibility(
            internal_ref, visible_to_agents=False
        )
        # Plan must still verify historical accepted Idea decision without isolating Cycle
        for _ in range(12):
            if not runtime.plan_stage.process_once():
                break
        plan_cur = runtime.plan_stage.query_current()
        assert plan_cur["stage_commit"] is not None
        assert plan_cur["plan_acceptance"]["domain"]["status"] == "accepted"
    finally:
        runtime.close()
