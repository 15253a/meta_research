from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from provider_supervisor_support import closed_tree_fixture

from meta_research.idea_skill import _compile_codex_output_schema
from meta_research.harness import FullConformanceBinding, ResidentMcpChannel
from meta_research.owners.agent_runtime import ReasoningRuntimeBinding
from meta_research.owners.common import canonical_hash
from meta_research.reasoning_contract import (
    REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF,
    CANDIDATE_COMPLETION_SCHEMA_REF,
    NEXT_CYCLE_PROPOSAL_SCHEMA_REF,
    REASONING_REVIEW_SCHEMA_REF,
    REASONING_STAGE_OUTPUT_SCHEMA_REF,
    SCIENTIFIC_OUTCOME_SCHEMA_REF,
    ReasoningContractError,
    assemble_reasoning_authoritative_metadata,
    material_reasoning_outcome_hash,
)
from meta_research.reasoning_skill import (
    RESEARCH_TIME_BUDGET_UNKNOWN,
    ReasoningSkillDraft,
    ReasoningSkillRequest,
    ReasoningSkillResult,
    ReasoningSkillUnavailable,
    CodexReasoningSkillAdapter,
    REASONING_ROOT_SEMANTIC_OPERATION_IDS,
    _reasoning_autonomous_checkpoint_schema,
    _reasoning_autonomous_resume_schema,
    _reasoning_primary_output_schema,
    _reasoning_review_response_schema,
    _reasoning_stage_output_schema,
    _owner_rejection_prompt,
    _validate_request,
    validate_reasoning_skill_draft,
    validate_reasoning_skill_result,
)
from meta_research.reasoning_stage import (
    _live_research_time_budget_revision,
    _live_research_time_snapshot,
)
from meta_research.semantic_mcp import McpConnection, ResidentMcpBinding


def _request() -> ReasoningSkillRequest:
    question = {
        "title": "Compare explanations", "unknown_statement": "Which explanation holds?",
        "answer_shape": "Bounded evidence", "applicability_scope": "Frozen observations",
        "background_context": "", "requirements_constraints": "",
    }
    context_pack: dict[str, object] = {
        "cycle_position": {"cycle_ref": "cycle:1", "round": 1, "cycle_focus": "Compare evidence and limitations", "focus_source": {"draft_hash": "a" * 64}},
        "schema_ref": "meta-research/reasoning-context-pack/v1",
        "cycle_ref": "cycle:1",
        "foreground_epoch": 7,
        "accepted_question_binding": {
            "question_ref": "question:1",
            "quest_ref": "quest:1",
            "content_ref": "question-content:1",
            "content_hash": canonical_hash(question),
        },
        "question_literature_input": {"kind": "revision"},
        "upstream_stage_closure": [
            {"stage": "idea", "commit_ref": "stage-commit:idea"},
            {"stage": "plan", "commit_ref": "stage-commit:plan"},
            {"stage": "bundle", "commit_ref": "stage-commit:bundle"},
        ],
        "plan_evidence_input": {
            "kind": "none",
            "basis_stage_commit_refs": [
                "stage-commit:idea", "stage-commit:plan", "stage-commit:bundle"
            ],
        },
        "accepted_target_commit_closures": [],
        "research_context": {
            "schema_ref": "meta-research/reasoning-research-context/v3",
            "cycle_ref": "cycle:1",
            "question_ref": "question:1",
            "quest_ref": "quest:1",
            "goal_revision_ref": "goal-revision:1",
            "quest_goal_revision": {
                "kind": "QuestGoalRevision",
                "quest_ref": "quest:1",
                "goal_revision_ref": "goal-revision:1",
            },
            "graph_binding": {
                "schema_ref": "meta-research/reasoning-graph-context/v1",
                "issuer": "research_graph",
                "quest_ref": "quest:1",
                "question_ref": "question:1",
                "graph_revision_ref": "graph-revision:1",
                "active_question_refs": ["question:1"],
                "parent_question_bindings": [],
                "prior_current_question_outcomes": [],
                "binding_ref": "reasoning-graph-context:1",
                "binding_hash": "a" * 64,
            },
            "causal_context": {
                "target_commit_refs": [], "changed_axis_fact_refs": [],
                "held_fixed_fact_refs": [], "provenance_refs": [],
            },
            "upstream_stage_commit_refs": [
                "stage-commit:idea", "stage-commit:plan", "stage-commit:bundle"
            ],
        },
    }
    return ReasoningSkillRequest(
        accepted_question_content=question,
        stage_request_ref="stage-request:reasoning:1",
        run_ref="reasoning-run:1",
        attempt_ref="reasoning-attempt:1",
        fence_ref="reasoning-fence:1",
        cycle_ref="cycle:1",
        question_ref="question:1",
        quest_ref="quest:1",
        goal_revision_ref="goal-revision:1",
        foreground_epoch=7,
        context_pack_ref="context-pack:reasoning:1",
        context_pack_hash=canonical_hash(context_pack),
        context_pack=context_pack,
        frozen_evidence_closure=(
            {
                "kind": "LiteratureRecord",
                "ref": "literature-record:1",
                "evidence_basis": "verified_fulltext",
                "evidence_basis_ref": "reading-result:1",
            },
            {
                "kind": "LogAsset",
                "ref": "log-asset:1",
                "source_subject_ref": "reasoning-run:1",
                "owner_acceptance_receipt_ref": "receipt:log-asset:1",
            },
        ),
        root_session_ref="ar-root-session:1",
        runtime_binding=ReasoningRuntimeBinding(
            packaged_skill_bundle_hash="1" * 64,
            instruction_set_hash="2" * 64,
            model_ref="test-model",
            harness_adapter_ref="test-harness",
            mcp_bindings=("semantic-mcp:test",),
            capability_bindings=("semantic-mcp-resident",),
            resource_bindings=("test:resource",),
        ),
    )


def _stage_output() -> dict[str, object]:
    scientific_outcome: dict[str, object] = {
        "schema_ref": SCIENTIFIC_OUTCOME_SCHEMA_REF,
        "kind": "ScientificOutcomeCandidate",
        "outcome_ref": "scientific-outcome:1",
        "notes": "Bounded literature support; no new experiment was performed.",
        "stage_run_request_ref": "stage-request:reasoning:1",
        "cycle_ref": "cycle:1",
        "question_ref": "question:1",
        "quest_ref": "quest:1",
        "goal_revision_ref": "goal-revision:1",
        "foreground_epoch": 7,
        "disposition": "affirmed",
        "claim": "The accepted full-text record supports the bounded claim.",
        "evidence": [
            {
                "kind": "LiteratureRecord",
                "ref": "literature-record:1",
                "finding": "supporting",
            }
        ],
        "missing_evidence": [],
        "uncertainty_basis": [],
        "support_scope": ["The accepted Question within the frozen context."],
        "limitations": ["No inference outside the frozen applicability scope."],
        "causal_interpretation": {
            "attribution_basis_refs": ["literature-record:1"],
            "statement": "The record supports association, not intervention.",
            "confounders": ["No controlled intervention was frozen."],
        },
        "research_synthesis": {
            "cycle": {"cycle_ref": "cycle:1", "impact": "One bounded finding."},
            "current_question": {
                "question_ref": "question:1",
                "prior_accepted_outcome_refs": [],
                "progress": "The current Question gains bounded support.",
            },
            "parent_questions": [],
            "quest": {
                "quest_ref": "quest:1",
                "goal_revision_ref": "goal-revision:1",
                "graph_revision_ref": "graph-revision:1",
                "impact": "The frozen Goal gains bounded support.",
            },
        },
        "is_authoritative": False,
    }
    return {
        "schema_ref": REASONING_STAGE_OUTPUT_SCHEMA_REF,
        "scientific_outcome": scientific_outcome,
        "next_cycle_proposal": {
            "schema_ref": NEXT_CYCLE_PROPOSAL_SCHEMA_REF,
            "kind": "NextCycleProposal",
        "cycle_focus": "Reassess the next research direction using the accepted evidence",
            "source_quest_ref": "quest:1",
            "source_cycle_ref": "cycle:1",
            "source_reasoning_stage_run_request_ref": (
                "stage-request:reasoning:1"
            ),
            "source_scientific_outcome_ref": "scientific-outcome:1",
            "source_question_ref": "question:1",
            "source_foreground_epoch": 7,
            "target_question_ref": "question:1",
            "target_question_anchor_ref": "question-anchor:1",
            "entry_stage": "idea",
            "typed_skip_basis_refs_by_stage": {},
            "is_authoritative": False,
            "research_time_basis": {
                "schema_ref": "meta-research/research-time-basis/v1",
                "quest_ref": "quest:1",
                "budget_revision": "0" * 64,
                "observed_at": 1_735_000_000.0,
                "status": "running",
                "accuracy": "exact",
                "used_seconds": 120.0,
                "remaining_seconds": 480.0,
                "overrun_seconds": None,
                "unknown_intervals": [],
                "decision": "continue",
                "decision_rationale": "The remaining budget supports the next bounded comparison.",
            },
        },
        "candidate_completion": None,
    }


def test_public_draft_seam_validates_one_closed_reasoning_output() -> None:
    request = _request()
    output = _stage_output()
    result = ReasoningSkillDraft(
        draft=output,
        primary_session_ref="provider-session:1",
        adapter_kind="deterministic-test",
    )

    assert validate_reasoning_skill_draft(request, result) == (
        canonical_hash(output),
        canonical_hash(output["scientific_outcome"]),
        canonical_hash(output["next_cycle_proposal"]),
    )


def test_live_reasoning_accepts_stale_research_time_budget_revision() -> None:
    request = replace(_request(), research_time_budget_revision="1" * 64)
    output = _stage_output()
    result = ReasoningSkillDraft(
        draft=output,
        primary_session_ref="provider-session:1",
        adapter_kind="deterministic-test",
    )

    assert validate_reasoning_skill_draft(request, result) == (
        canonical_hash(output),
        canonical_hash(output["scientific_outcome"]),
        canonical_hash(output["next_cycle_proposal"]),
    )


def test_live_reasoning_rejects_missing_research_time_basis() -> None:
    request = replace(_request(), research_time_budget_revision="0" * 64)
    output = _stage_output()
    transition = output["next_cycle_proposal"]
    assert isinstance(transition, dict)
    transition.pop("research_time_basis", None)
    result = ReasoningSkillDraft(
        draft=output,
        primary_session_ref="provider-session:1",
        adapter_kind="deterministic-test",
    )

    with pytest.raises(
        ReasoningContractError,
        match="reasoning_research_time_basis_invalid",
    ):
        validate_reasoning_skill_draft(request, result)


def _research_time_snapshot(
    *,
    budget_revision: str = "2" * 64,
    observed_at: float = 1_735_000_000.0,
    used_seconds: float = 120.0,
    remaining_seconds: float = 480.0,
) -> dict[str, object]:
    return {
        "schema_ref": "meta-research/research-time-basis/v1",
        "quest_ref": "quest:1",
        "budget_revision": budget_revision,
        "observed_at": observed_at,
        "status": "running",
        "accuracy": "exact",
        "used_seconds": used_seconds,
        "remaining_seconds": remaining_seconds,
        "overrun_seconds": None,
        "unknown_intervals": [],
    }


def test_live_generation_captures_pre_turn_snapshot_and_assembles_time_basis() -> None:
    snapshot = _research_time_snapshot(budget_revision="2" * 64)
    owner = SimpleNamespace(query_research_time=lambda _quest_ref: dict(snapshot))
    captured_snapshot, captured_revision = _live_research_time_snapshot(
        "codex-opus-5-5", owner, "quest:1"
    )
    assert captured_revision == "2" * 64
    assert captured_snapshot == snapshot

    request = replace(
        _request(),
        research_time_budget_revision=captured_revision,
        research_time_snapshot=captured_snapshot,
        runtime_binding=replace(
            _request().runtime_binding,
            harness_adapter_ref="codex-opus-5-5",
        ),
    )
    output = _stage_output()
    output["next_cycle_proposal"]["research_time_basis"] = {
        "decision": "continue",
        "decision_rationale": "The remaining budget supports the next bounded comparison.",
    }
    assembled = assemble_reasoning_authoritative_metadata(
        output,
        frozen_research_context=request.context_pack["research_context"],
        stage_run_request_ref=request.stage_request_ref,
        foreground_epoch=request.foreground_epoch,
        research_time_snapshot=request.research_time_snapshot,
    )
    assert assembled["next_cycle_proposal"]["research_time_basis"] == {
        **snapshot,
        "decision": "continue",
        "decision_rationale": "The remaining budget supports the next bounded comparison.",
    }
    assert validate_reasoning_skill_draft(
        request,
        ReasoningSkillDraft(
            draft=assembled,
            primary_session_ref="provider-session:1",
            adapter_kind="codex_cli",
        ),
    ) == (
        canonical_hash(assembled),
        canonical_hash(assembled["scientific_outcome"]),
        canonical_hash(assembled["next_cycle_proposal"]),
    )


def test_live_generation_is_nonblocking_when_owner_revision_is_unknown() -> None:
    owner = SimpleNamespace(
        query_research_time=lambda _quest_ref: (_ for _ in ()).throw(
            RuntimeError("owner unavailable")
        )
    )
    snapshot, revision = _live_research_time_snapshot(
        "codex-opus-5-5", owner, "quest:1"
    )
    assert snapshot is None
    assert revision == RESEARCH_TIME_BUDGET_UNKNOWN
    assert (
        _live_research_time_budget_revision(
            "codex-opus-5-5", owner, "quest:1"
        )
        == RESEARCH_TIME_BUDGET_UNKNOWN
    )
    request = replace(
        _request(),
        research_time_budget_revision=revision,
        research_time_snapshot=snapshot,
        runtime_binding=replace(
            _request().runtime_binding,
            harness_adapter_ref="codex-opus-5-5",
        ),
    )
    output = _stage_output()
    assert validate_reasoning_skill_draft(
        request,
        ReasoningSkillDraft(
            draft=output,
            primary_session_ref="provider-session:1",
            adapter_kind="codex_cli",
        ),
    ) == (
        canonical_hash(output),
        canonical_hash(output["scientific_outcome"]),
        canonical_hash(output["next_cycle_proposal"]),
    )


def test_material_reasoning_outcome_hash_ignores_system_time_snapshot_fields() -> None:
    first = _stage_output()
    second = _stage_output()
    second["next_cycle_proposal"]["research_time_basis"].update(
        budget_revision="f" * 64,
        observed_at=1_735_000_999.0,
        used_seconds=300.0,
        remaining_seconds=300.0,
    )
    assert material_reasoning_outcome_hash(first) == material_reasoning_outcome_hash(second)

    third = _stage_output()
    third["next_cycle_proposal"]["research_time_basis"]["decision"] = "pause"
    assert material_reasoning_outcome_hash(first) != material_reasoning_outcome_hash(third)


def test_reasoning_successor_request_carries_owner_rejection_feedback() -> None:
    request = replace(
        _request(),
        native_session_ref="provider-session:1",
        predecessor_candidate_ref="reasoning-submission:rejected",
        owner_rejection_receipt_ref="rg-rejection-receipt:1",
        owner_rejection_kind="domain",
        owner_feedback=("Resolve the unsupported transition claim.",),
    )

    _validate_request(request)
    prompt = _owner_rejection_prompt(request)
    assert "同一 Root/native Session" in prompt
    assert "reasoning-submission:rejected" in prompt
    assert "rg-rejection-receipt:1" in prompt
    assert "Resolve the unsupported transition claim." in prompt
    completion_prompt = _owner_rejection_prompt(
        replace(request, owner_rejection_kind="completion")
    )
    assert "structured-completion rejection" in completion_prompt

    with pytest.raises(
        ReasoningContractError, match="owner_feedback_lineage_incomplete"
    ):
        _validate_request(replace(request, owner_rejection_receipt_ref=None))


@pytest.mark.parametrize("closure_size", [100, 550])
def test_large_legal_evidence_closure_keeps_actual_schemas_within_budget(
    closure_size: int,
) -> None:
    request = replace(
        _request(),
        frozen_evidence_closure=tuple(
            {
                "kind": "LiteratureRecord",
                "ref": f"literature-record:{index:04d}",
                "evidence_basis": "verified_fulltext",
                "evidence_basis_ref": f"reading-result:{index:04d}",
            }
            for index in range(closure_size)
        ),
    )

    _validate_request(request)
    closed = _reasoning_stage_output_schema(request)
    _compile_codex_output_schema(_reasoning_primary_output_schema(request))
    _compile_codex_output_schema(
        _reasoning_review_response_schema(request, closed)
    )


def test_large_legal_graph_context_keeps_all_actual_schemas_within_budget() -> None:
    request = _request()
    context_pack = json.loads(json.dumps(request.context_pack))
    graph = context_pack["research_context"]["graph_binding"]
    parent_refs = [f"question:parent:{index:03d}" for index in range(250)]
    graph["active_question_refs"] = sorted(
        [request.question_ref, *parent_refs]
    )
    graph["parent_question_bindings"] = [
        {
            "question_ref": ref,
            "parent_question_ref": None,
            "question_receipt_ref": f"receipt:{ref}",
        }
        for ref in parent_refs
    ]
    graph["prior_current_question_outcomes"] = [
        {
            "cycle_ref": f"cycle:prior:{index:03d}",
            "request_ref": f"stage-request:prior:{index:03d}",
            "outcome_ref": f"scientific-outcome:prior:{index:03d}",
            "disposition": "uncertain",
            "outcome_receipt_ref": f"receipt:outcome:{index:03d}",
        }
        for index in range(250)
    ]
    request = replace(
        request,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
    )

    _validate_request(request)
    closed = _reasoning_stage_output_schema(request)
    autonomous = _reasoning_autonomous_checkpoint_schema(request)
    _compile_codex_output_schema(_reasoning_primary_output_schema(request))
    _compile_codex_output_schema(
        _reasoning_review_response_schema(request, closed)
    )
    _compile_codex_output_schema(
        _reasoning_review_response_schema(request, autonomous)
    )


def test_live_reasoning_routes_require_research_time_basis() -> None:
    request = _request()
    closed_unknown = _reasoning_stage_output_schema(request)
    for variant in closed_unknown["anyOf"]:
        transition_key = (
            "next_cycle_proposal"
            if variant["properties"]["candidate_completion"].get("type") == "null"
            else "candidate_completion"
        )
        transition_schema = variant["properties"][transition_key]
        transition_variants = transition_schema.get("anyOf", [transition_schema])
        for transition in transition_variants:
            assert "research_time_basis" not in transition["properties"]

    live_request = replace(request, research_time_budget_revision="1" * 64)
    closed_live = _reasoning_stage_output_schema(live_request)
    for variant in closed_live["anyOf"]:
        transition_key = (
            "next_cycle_proposal"
            if variant["properties"]["candidate_completion"].get("type") == "null"
            else "candidate_completion"
        )
        transition_schema = variant["properties"][transition_key]
        transition_variants = transition_schema.get("anyOf", [transition_schema])
        for transition in transition_variants:
            assert "research_time_basis" in transition["properties"]
            assert "research_time_basis" in transition["required"]

    legacy_autonomous = _reasoning_autonomous_checkpoint_schema(request)
    for scope in legacy_autonomous["properties"]["autonomous_scope"]["anyOf"]:
        assert "research_time_basis" not in scope["properties"]

    live_autonomous = _reasoning_autonomous_checkpoint_schema(live_request)
    for scope in live_autonomous["properties"]["autonomous_scope"]["anyOf"]:
        assert "research_time_basis" in scope["properties"]
        assert "research_time_basis" in scope["required"]



@pytest.mark.parametrize("large_input", ["causal_ref", "milestone_ref"])
def test_long_legal_frozen_refs_do_not_expand_into_provider_schema(
    large_input: str,
) -> None:
    request = _request()
    context_pack = json.loads(json.dumps(request.context_pack))
    if large_input == "causal_ref":
        context_pack["research_context"]["causal_context"][
            "target_commit_refs"
        ] = ["t" * 38_000]
    else:
        context_pack["upstream_stage_closure"][0]["commit_ref"] = (
            "m" * 116_000
        )
    request = replace(
        request,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
    )

    _validate_request(request)
    closed = _reasoning_stage_output_schema(request)
    autonomous = _reasoning_autonomous_checkpoint_schema(request)
    _compile_codex_output_schema(_reasoning_primary_output_schema(request))
    _compile_codex_output_schema(
        _reasoning_review_response_schema(request, closed)
    )
    _compile_codex_output_schema(
        _reasoning_review_response_schema(request, autonomous)
    )


def test_public_result_seam_does_not_claim_internal_reviewer_identity() -> None:
    request = _request()
    output = _stage_output()
    result = ReasoningSkillResult(
        reviewed_draft=output,
        scientific_outcome=output["scientific_outcome"],  # type: ignore[arg-type]
        next_cycle_proposal=output["next_cycle_proposal"],  # type: ignore[arg-type]
        candidate_completion=None,


        primary_session_ref="provider-session:1",
        review_mode="advisory_unobserved",
        reviewer_agent_ref=None,
        adapter_kind="deterministic-test",
    )

    final_output = result.outcome_document()
    review = result.review_document()
    assert final_output == output
    assert review == {
        "schema_ref": REASONING_REVIEW_SCHEMA_REF,


        "reviewed_draft_hash": canonical_hash(output),


        "final_output_hash": canonical_hash(output),


    }
    assert validate_reasoning_skill_result(request, result) == (
        canonical_hash(output),
        canonical_hash(final_output),
        canonical_hash(output["scientific_outcome"]),
        canonical_hash(output["next_cycle_proposal"]),
        canonical_hash(review),
    )


def test_public_draft_seam_rejects_completion_outside_frozen_milestone_basis(
) -> None:
    request = _request()
    context_pack = {
        **request.context_pack,
        "upstream_stage_closure": [
            {"stage": "idea", "commit_ref": "stage-commit:idea"},
            {"stage": "plan", "commit_ref": "stage-commit:plan"},
            {"stage": "bundle", "commit_ref": "stage-commit:bundle"},
        ],
    }
    request = replace(
        request,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
    )
    output = _stage_output()
    outcome = output["scientific_outcome"]
    assert isinstance(outcome, dict)
    output["next_cycle_proposal"] = None
    output["candidate_completion"] = {
        "schema_ref": CANDIDATE_COMPLETION_SCHEMA_REF,
        "kind": "CandidateCompletion",
        "source_quest_ref": request.quest_ref,
        "source_cycle_ref": request.cycle_ref,
        "source_reasoning_stage_run_request_ref": request.stage_request_ref,
        "source_scientific_outcome_ref": outcome["outcome_ref"],
        "source_question_ref": request.question_ref,
        "source_foreground_epoch": request.foreground_epoch,
        "current_quest_ref": request.quest_ref,
        "current_goal_revision_ref": request.goal_revision_ref,
        "completion_milestone_basis_refs": ["stage-commit:forged"],
        "rationale": "All current milestones are satisfied.",
        "is_authoritative": False,
        "research_time_basis": {
            "schema_ref": "meta-research/research-time-basis/v1",
            "quest_ref": request.quest_ref,
            "budget_revision": "0" * 64,
            "observed_at": 1_735_000_000.0,
            "status": "running",
            "accuracy": "exact",
            "used_seconds": 120.0,
            "remaining_seconds": 480.0,
            "overrun_seconds": None,
            "unknown_intervals": [],
            "decision": "complete",
            "decision_rationale": "The current milestones are satisfied within the observed budget.",
        },
    }
    result = ReasoningSkillDraft(
        draft=output,
        primary_session_ref="provider-session:1",
        adapter_kind="deterministic-test",
    )

    with pytest.raises(
        ReasoningContractError,
        match="candidate_completion_basis_invalid",
    ):
        validate_reasoning_skill_draft(request, result)


def _operation_binding(operation_id: str) -> dict[str, object]:
    return {
        "semantic_operation_id": operation_id,
        "operation_contract_version": "v1",
        "owning_module": operation_id.split(".", 1)[0],
        "access_mode": "read",
        "input_schema_hash": "4" * 64,
        "output_schema_hash": "5" * 64,
        "reconciliation_operation_id": None,
        "discovered_tool_name": operation_id,
        "contract_documentation_hash": "6" * 64,
    }


class _FullConformanceAuthority:
    def __init__(self) -> None:
        self.binding = FullConformanceBinding(
            contract_ref="meta-research/harness-full-conformance/v1",
            contract_hash="1" * 64,
            conformance_ref="hfc:reasoning:1",
            semantic_mcp_catalog_hash="2" * 64,
            semantic_mcp_operation_bindings_hash=canonical_hash([
                _operation_binding(operation_id)
                for operation_id in REASONING_ROOT_SEMANTIC_OPERATION_IDS
            ]),
            required_families=("codex", "claude"),
            required_capabilities=("semantic_mcp", "subagent"),
            required_operation_ids=REASONING_ROOT_SEMANTIC_OPERATION_IDS,
            profile_receipts=(
                "harness-profile:codex",
                "harness-profile:claude",
            ),
        )
        self.issued: list[dict[str, object]] = []
        self.revoked: list[ResidentMcpChannel] = []

    def require_full_conformance_binding(self) -> FullConformanceBinding:
        return self.binding

    def require_operation_binding(
        self,
        *,
        harness_family: str,
        required_operation_ids: tuple[str, ...],
        required_capabilities: tuple[str, ...],
    ) -> FullConformanceBinding:
        assert harness_family == "codex"
        assert required_operation_ids == REASONING_ROOT_SEMANTIC_OPERATION_IDS
        assert required_capabilities == ("semantic_mcp",)
        return FullConformanceBinding(
            contract_ref="meta-research/harness-operation-binding/v1",
            contract_hash="6" * 64,
            conformance_ref="operation-binding:reasoning:1",
            semantic_mcp_catalog_hash=self.binding.semantic_mcp_catalog_hash,
            semantic_mcp_operation_bindings_hash=(
                self.binding.semantic_mcp_operation_bindings_hash
            ),
            required_families=("codex",),
            required_capabilities=required_capabilities,
            required_operation_ids=required_operation_ids,
            profile_receipts=(),
        )

    def issue_resident_mcp_channel(
        self,
        *,
        root_kind: str,
        phase: str,
        subject_policy: str,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        capability_binding_hash: str,
        operation_ids: tuple[str, ...],
    ) -> ResidentMcpChannel:
        assert root_kind == "reasoning"
        assert phase in {"primary", "review", "autonomous-resume"}
        assert subject_policy == "operation_tree"
        self.issued.append(
            {
                "run_ref": run_ref,
                "attempt_ref": attempt_ref,
                "root_session_ref": root_session_ref,
                "fence_ref": fence_ref,
                "capability_binding_hash": capability_binding_hash,
                "operation_ids": operation_ids,
            }
        )
        generation = len(self.issued)
        grant_ref = f"mcp-grant:reasoning:{generation}"
        return ResidentMcpChannel(
            connection=McpConnection(
                token=f"reasoning-resident-secret-{generation}",
                grant_ref=grant_ref,
            ),
            binding=ResidentMcpBinding(
                server_instance_ref="semantic-mcp:reasoning-test",
                endpoint_ref="/mcp",
                catalog_revision=1,
                catalog_hash=self.binding.semantic_mcp_catalog_hash,
                health_receipt_ref="mcp-health:reasoning-test",
                connection_grant_ref=grant_ref,
                operation_bindings=tuple(
                    _operation_binding(operation_id)
                    for operation_id in operation_ids
                ),
                root_kind="reasoning",
                phase=phase,
            ),
        )

    def revoke_resident_mcp_channel(self, channel: ResidentMcpChannel) -> None:
        self.revoked.append(channel)


class _SequenceRunner:
    def __init__(
        self,
        outputs: list[dict[str, object]],
        *,
        observed_operation_ids: tuple[str, ...] = (
            REASONING_ROOT_SEMANTIC_OPERATION_IDS
        ),
        emit_review_trace: bool = True,
        emit_primary_review_trace: bool = False,
        observed_operation_ids_by_call: (
            list[tuple[str, ...]] | None
        ) = None,
        provider_wire_envelope: bool = True,
    ) -> None:
        self._outputs = iter(outputs)
        self._observed_operation_ids = observed_operation_ids
        self._emit_review_trace = emit_review_trace
        self._emit_primary_review_trace = emit_primary_review_trace
        self._observed_operation_ids_by_call = observed_operation_ids_by_call
        self._provider_wire_envelope = provider_wire_envelope
        self.calls: list[tuple[list[str], str, dict[str, object]]] = []
        self.environments: list[dict[str, str] | None] = []

    def __call__(
        self,
        argv: list[str],
        prompt: str,
        timeout: float,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        schema_path = Path(argv[argv.index("--output-schema") + 1])
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        output_path = Path(argv[argv.index("--output-last-message") + 1])
        output = next(self._outputs)
        if (
            self._provider_wire_envelope
            and set(schema.get("properties", {})) == {"provider_output"}
            and set(output) != {"provider_output"}
        ):
            output = {"provider_output": output}
        output_path.write_text(json.dumps(output), encoding="utf-8")
        self.calls.append((argv, prompt, schema))
        self.environments.append(environment)
        events: list[dict[str, object]] = [
            {"type": "thread.started", "thread_id": "provider-session:1"}
        ]
        observed_operation_ids = (
            self._observed_operation_ids_by_call[len(self.calls) - 1]
            if self._observed_operation_ids_by_call is not None
            else self._observed_operation_ids
        )
        for operation_id in observed_operation_ids:
            events.append(
                {
                    "type": "item.completed",
                    "item": {
                        "id": f"mcp:{operation_id}",
                        "type": "mcp_tool_call",
                        "server": "meta_research",
                        "tool": operation_id,
                        "status": "completed",
                        "result": {"isError": False},
                    },
                }
            )
        properties = schema.get("properties", {})
        if self._emit_primary_review_trace and "scientific_outcome" in properties:
            reviewer = "provider-primary-reviewer:1"
            for tool, status in (
                ("spawn_agent", "pending_init"),
                ("wait", "completed"),
            ):
                events.append(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": f"collab:primary:{tool}",
                            "type": "collab_tool_call",
                            "tool": tool,
                            "sender_thread_id": "provider-session:1",
                            "receiver_thread_ids": [reviewer],
                            "agents_states": {reviewer: {"status": status}},
                            "status": "completed",
                        },
                    }
                )
        if self._emit_review_trace and "reviewer_agent_ref" in properties:
            reviewer = output["reviewer_agent_ref"]
            for tool, status in (
                ("spawn_agent", "pending_init"),
                ("wait", "completed"),
            ):
                events.append(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": f"collab:{tool}",
                            "type": "collab_tool_call",
                            "tool": tool,
                            "sender_thread_id": "provider-session:1",
                            "receiver_thread_ids": [reviewer],
                            "agents_states": {reviewer: {"status": status}},
                            "status": "completed",
                        },
                    }
                )
        completed = subprocess.CompletedProcess(
            argv,
            0,
            stdout="\n".join(json.dumps(event) for event in events),
            stderr="",
        )
        completed.process_tree = closed_tree_fixture()
        return completed

    def run_job(
        self,
        job_ref: str,
        argv: list[str],
        prompt: str,
        timeout: float,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del job_ref
        return self(argv, prompt, timeout, environment)


def _fake_codex(path: Path) -> Path:
    path.write_text("#!/bin/sh\nprintf 'codex-reasoning-test 1\\n'\n")
    path.chmod(0o700)
    return path


def test_current_reasoning_provider_authors_judgments_without_copying_metadata(
    tmp_path: Path,
) -> None:
    from jsonschema import Draft202012Validator

    context = json.loads(json.dumps(_request().context_pack))
    research = context["research_context"]
    research["schema_ref"] = "meta-research/reasoning-research-context/v3"
    research["causal_context"]["target_commit_refs"] = [
        "target-commit:one", "target-commit:two"
    ]
    graph = research["graph_binding"]
    graph["active_question_refs"] = ["question:1", "question:parent:one", "question:parent:two"]
    graph["parent_question_bindings"] = [
        {"question_ref": ref, "parent_question_ref": None, "question_receipt_ref": f"receipt:{ref}"}
        for ref in ("question:parent:one", "question:parent:two")
    ]
    graph["prior_current_question_outcomes"] = [{
        "cycle_ref": "cycle:prior", "request_ref": "request:prior",
        "outcome_ref": "scientific-outcome:prior", "disposition": "uncertain",
        "outcome_receipt_ref": "receipt:prior",
    }]
    full_output = _stage_output()
    full_outcome = full_output["scientific_outcome"]
    model_output = {
        "schema_ref": REASONING_STAGE_OUTPUT_SCHEMA_REF,
        "scientific_outcome": {
            "outcome_ref": full_outcome["outcome_ref"],
            "disposition": full_outcome["disposition"],
            "claim": full_outcome["claim"],
            "evidence": full_outcome["evidence"],
            "missing_evidence": full_outcome["missing_evidence"],
            "uncertainty_basis": full_outcome["uncertainty_basis"],
            "support_scope": full_outcome["support_scope"],
            "limitations": full_outcome["limitations"],
            "causal_interpretation": {
                "attribution_basis_refs": ["literature-record:1"],
                "statement": full_outcome["causal_interpretation"]["statement"],
                "confounders": ["The selected literature contains no controlled intervention."],
            },
            "research_synthesis": {
                "cycle": {"impact": full_outcome["research_synthesis"]["cycle"]["impact"]},
                "current_question": {"progress": full_outcome["research_synthesis"]["current_question"]["progress"]},
                "parent_questions": [
                    {"question_ref": "question:parent:two", "impact": "no_material", "statement": "The bounded finding does not address its intervention."},
                    {"question_ref": "question:parent:one", "impact": "material", "statement": "The accepted literature supplies relevant context."},
                ],
                "quest": {"impact": full_outcome["research_synthesis"]["quest"]["impact"]},
            },
            "notes": "",
        },
        "next_cycle_proposal": {
            "cycle_focus": full_output["next_cycle_proposal"]["cycle_focus"],
            "target_question_ref": "question:1",
            "entry_stage": "idea",
            "research_time_basis": {
                "decision": "continue",
                "decision_rationale": "The remaining budget supports the next bounded comparison.",
            },
        },
        "candidate_completion": None,
    }
    snapshot = _research_time_snapshot(budget_revision="0" * 64)
    request = replace(
        _request(),
        context_pack=context,
        context_pack_hash=canonical_hash(context),
        research_time_budget_revision="0" * 64,
        research_time_snapshot=snapshot,
    )

    # This is the response format actually compiled for the provider boundary.
    schema = _compile_codex_output_schema(_reasoning_primary_output_schema(request))
    Draft202012Validator(schema).validate({"provider_output": model_output})

    runner = _SequenceRunner([model_output])
    adapter = CodexReasoningSkillAdapter(
        tmp_path / "reasoning-metadata-provider",
        executable=str(_fake_codex(tmp_path / "codex-metadata")),
        process_runner=runner,
    )
    adapter.bind_full_conformance_authority(_FullConformanceAuthority())
    adapter.configure_resident_mcp_endpoint("http://semantic-mcp.invalid")
    request = replace(request, runtime_binding=adapter.runtime_binding())
    draft = adapter.generate_draft(request)
    result = adapter.finalize_draft(replace(request, native_session_ref=draft.primary_session_ref), draft)
    validate_reasoning_skill_result(request, result)
    final = result.outcome_document()["scientific_outcome"]
    assert final["causal_interpretation"] == {
        "attribution_basis_refs": ["literature-record:1"],
        "statement": full_outcome["causal_interpretation"]["statement"],
        "confounders": ["The selected literature contains no controlled intervention."],
    }
    assert final["research_synthesis"]["current_question"]["prior_accepted_outcome_refs"] == ["scientific-outcome:prior"]
    assert final["research_synthesis"]["parent_questions"] == [
        {"question_ref": "question:parent:one", "impact": "material", "statement": "The accepted literature supplies relevant context."},
        {"question_ref": "question:parent:two", "impact": "no_material", "statement": "The bounded finding does not address its intervention."},
    ]
    assert final["evidence"] == [{"kind": "LiteratureRecord", "ref": "literature-record:1", "finding": "supporting"}]
    assert result.next_cycle_proposal["research_time_basis"]["budget_revision"] == "0" * 64
    for _argv, _prompt, actual_schema in runner.calls:
        Draft202012Validator(actual_schema).validate({"provider_output": model_output})


def _durable_reasoning_codex(
    path: Path,
    output: dict[str, object],
) -> Path:
    events: list[dict[str, object]] = [
        {"type": "thread.started", "thread_id": "provider-session:1"}
    ]
    events.extend(
        {
            "type": "item.completed",
            "item": {
                "id": f"mcp:{operation_id}",
                "type": "mcp_tool_call",
                "server": "meta_research",
                "tool": operation_id,
                "status": "completed",
                "result": {"isError": False},
            },
        }
        for operation_id in REASONING_ROOT_SEMANTIC_OPERATION_IDS
    )
    encoded_output = repr(json.dumps(output, ensure_ascii=False))
    encoded_events = repr(
        "\n".join(json.dumps(event, ensure_ascii=False) for event in events)
    )
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        "if '--version' in sys.argv:\n"
        "    print('codex-reasoning-durable-test 1')\n"
        "    raise SystemExit(0)\n"
        "sys.stdin.buffer.read()\n"
        "args = sys.argv[1:]\n"
        "result_path = Path(args[args.index('--output-last-message') + 1])\n"
        f"result_path.write_text({encoded_output}, encoding='utf-8')\n"
        f"print({encoded_events})\n",
        encoding="utf-8",
    )
    path.chmod(0o700)
    return path


def test_production_adapter_uses_one_session_and_scoped_resident_mcp(
    tmp_path: Path,
) -> None:
    primary = _stage_output()
    review = {
        "schema_ref": REASONING_REVIEW_SCHEMA_REF,

        "final_output": primary,

    }
    runner = _SequenceRunner([primary, review])
    authority = _FullConformanceAuthority()
    adapter = CodexReasoningSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        model_ref="gpt-6-sol",
    )
    adapter.bind_full_conformance_authority(authority)
    adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
    binding = adapter.runtime_binding()
    request = replace(_request(), runtime_binding=binding)

    draft = adapter.generate_draft(request)
    result = adapter.finalize_draft(
        replace(request, native_session_ref=draft.primary_session_ref),
        draft,
    )

    assert result.outcome_document() == primary
    assert result.primary_session_ref == "provider-session:1"
    assert result.reviewer_agent_ref is None
    assert binding.model_ref == "gpt-6-sol"
    assert (
        "codex-effective:reasoning.effort=max"
        in binding.resource_bindings
    )
    assert any(
        item.startswith(
            "adapter-source:meta_research.idea_skill@sha256:"
        )
        for item in binding.resource_bindings
    )
    assert len(runner.calls) == 1
    primary_prompt = runner.calls[0][1]
    assert "graph_binding.active_question_refs" in primary_prompt
    assert "64 KiB" in primary_prompt
    assert "graph_binding.reader" in primary_prompt
    assert "Bundle notes" in primary_prompt
    assert "reuse_idea_set_ref" in primary_prompt
    assert 'model_reasoning_effort="ultra"' in runner.calls[0][0]
    assert len(authority.issued) == 1
    assert len(authority.revoked) == 1
    assert all(
        call["operation_ids"] == REASONING_ROOT_SEMANTIC_OPERATION_IDS
        for call in authority.issued
    )
    assert all(
        environment is not None
        and set(environment)
        == {"META_RESEARCH_MCP_TOKEN", "NO_PROXY", "no_proxy"}
        and environment["NO_PROXY"] == environment["no_proxy"]
        and {"127.0.0.1", "localhost", "::1"}
        <= set(environment["NO_PROXY"].split(","))
        for environment in runner.environments
    )
    for (argv, prompt, schema), environment in zip(
        runner.calls, runner.environments, strict=True
    ):
        assert schema["additionalProperties"] is False
        assert environment is not None
        token = environment["META_RESEARCH_MCP_TOKEN"]
        assert token not in prompt
        assert all(token not in value for value in argv)
        assert "mcp_servers.meta_research.required=true" in argv
        assert (
            'mcp_servers.meta_research.default_tools_approval_mode="approve"'
            in argv
        )
    primary_schema = runner.calls[0][2]
    assert primary_schema["required"] == ["provider_output"]
    provider_variants = primary_schema["properties"]["provider_output"][
        "anyOf"
    ]
    next_cycle_variant = next(
        variant
        for variant in provider_variants
        if variant["properties"]["schema_ref"]["const"]
        == REASONING_STAGE_OUTPUT_SCHEMA_REF
        and variant["properties"]["candidate_completion"].get("type")
        == "null"
    )
    completion_variant = next(
        variant
        for variant in provider_variants
        if variant["properties"]["schema_ref"]["const"]
        == REASONING_STAGE_OUTPUT_SCHEMA_REF
        and variant["properties"]["next_cycle_proposal"].get("type")
        == "null"
    )
    primary_properties = next_cycle_variant["properties"]
    assert isinstance(primary_properties, dict)
    scientific_schema = primary_properties["scientific_outcome"]
    assert isinstance(scientific_schema, dict)
    scientific_properties = scientific_schema["properties"]
    assert isinstance(scientific_properties, dict)
    evidence_schema = scientific_properties["evidence"]
    assert isinstance(evidence_schema, dict)
    evidence_item = evidence_schema["items"]
    assert isinstance(evidence_item, dict)
    evidence_properties = evidence_item["properties"]
    assert isinstance(evidence_properties, dict)
    from meta_research.reasoning_contract import VALID_CITATION_KINDS
    assert evidence_properties["kind"] == {"type": "string", "enum": list(VALID_CITATION_KINDS)}
    assert evidence_properties["ref"] == {"type": "string", "minLength": 1}
    assert evidence_properties["finding"]["enum"] == [
        "supporting",
        "negative",
        "partial",
        "context",
    ]
    candidate_schema = completion_variant["properties"]["candidate_completion"]
    assert isinstance(candidate_schema, dict)
    completion_properties = candidate_schema["properties"]
    assert isinstance(completion_properties, dict)
    assert set(completion_properties) == {"rationale", "deliverables"}
    assert completion_properties["deliverables"]["maxItems"] == 64
    assert set(completion_properties["deliverables"]["items"]["properties"]) == {
        "version_ref",
        "path",
        "title",
    }


def test_completion_rejection_feedback_reaches_reasoning_primary_and_review(
    tmp_path: Path,
) -> None:
    primary = _stage_output()
    runner = _SequenceRunner(
        [
            primary,
            {
                "schema_ref": REASONING_REVIEW_SCHEMA_REF,

                "final_output": primary,

            },
        ]
    )
    adapter = CodexReasoningSkillAdapter(
        tmp_path / "reasoning-successor-provider",
        executable=str(_fake_codex(tmp_path / "codex-successor")),
        process_runner=runner,
    )
    adapter.bind_full_conformance_authority(_FullConformanceAuthority())
    adapter.configure_resident_mcp_endpoint("http://semantic-mcp.invalid")
    request = replace(
        _request(),
        runtime_binding=adapter.runtime_binding(),
        native_session_ref="provider-session:1",
        predecessor_candidate_ref="reasoning-candidate:rejected",
        owner_rejection_receipt_ref="receipt:reasoning-completion-rejected",
        owner_rejection_kind="completion",
        owner_feedback=("修正 completion evidence refs 的精确绑定。",),
    )

    draft = adapter.generate_draft(request)
    adapter.finalize_draft(request, draft)

    assert len(runner.calls) == 1
    for _argv, prompt, _schema in runner.calls:
        assert "owner_rejection_kind=completion" in prompt
        assert "reasoning-candidate:rejected" in prompt
        assert "receipt:reasoning-completion-rejected" in prompt
        assert "修正 completion evidence refs 的精确绑定" in prompt


@pytest.mark.parametrize("autonomous", [False, True])
def test_reasoning_result_does_not_require_internal_review_trace(
    tmp_path: Path,
    autonomous: bool,
) -> None:
    base_request = _request()
    if autonomous:
        primary = _autonomous_checkpoint_fixture(base_request)
    else:
        primary = _stage_output()
    review = {
        "schema_ref": REASONING_REVIEW_SCHEMA_REF,

        "final_output": primary,

    }
    workspace = tmp_path / f"reasoning-terminal-{autonomous}"
    executable = _fake_codex(tmp_path / f"codex-terminal-{autonomous}")

    def configured(runner: _SequenceRunner) -> CodexReasoningSkillAdapter:
        adapter = CodexReasoningSkillAdapter(
            workspace,
            executable=str(executable),
            process_runner=runner,
        )
        adapter.bind_full_conformance_authority(_FullConformanceAuthority())
        adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
        return adapter

    runner = _SequenceRunner(
        [primary, review],
        emit_review_trace=False,
    )
    adapter = configured(runner)
    request = replace(
        base_request,
        runtime_binding=adapter.runtime_binding(),
        job_ref=f"reasoning-terminal-{autonomous}-job",
    )

    draft = adapter.generate_draft(request)
    result = adapter.finalize_draft(
        replace(request, native_session_ref=draft.primary_session_ref),
        draft,
    )

    assert result is not None
    assert len(runner.calls) == 1


def _autonomous_checkpoint_fixture(request):
    from test_public_reasoning_autonomous_checkpoint import _checkpoint
    return _checkpoint(SimpleNamespace(request_ref=request.stage_request_ref, context_pack=request.context_pack, cycle_ref=request.cycle_ref, epoch=request.foreground_epoch, accepted_question=SimpleNamespace(question_ref=request.question_ref, quest_ref=request.quest_ref)), question_title="A literature-informed follow-up")


def test_autonomous_question_checkpoint_accepts_empty_optional_fields() -> None:
    from jsonschema import Draft202012Validator

    request = _request()
    checkpoint = _autonomous_checkpoint_fixture(request)
    question = checkpoint["autonomous_scope"]["question_blueprint"]
    question["background_context"] = ""
    question["requirements_constraints"] = ""
    checkpoint["scientific_outcome"]["notes"] = ""

    validate_reasoning_skill_draft(request, ReasoningSkillDraft(
        draft=checkpoint, primary_session_ref="provider-session:optional-question",
        adapter_kind="deterministic-test",
    ))
    schema = _reasoning_autonomous_checkpoint_schema(request)
    # The provider authors scientific judgments and autonomous_scope mode/entry.
    # The Owner binds authoritative metadata before the full checkpoint is validated.
    outcome = checkpoint["scientific_outcome"]
    provider_checkpoint = {
        "schema_ref": checkpoint["schema_ref"],
        "scientific_outcome": {
            "outcome_ref": outcome["outcome_ref"],
            "disposition": outcome["disposition"],
            "claim": outcome["claim"],
            "evidence": outcome["evidence"],
            "missing_evidence": outcome["missing_evidence"],
            "uncertainty_basis": outcome["uncertainty_basis"],
            "support_scope": outcome["support_scope"],
            "limitations": outcome["limitations"],
            "causal_interpretation": {
                "attribution_basis_refs": outcome["causal_interpretation"]["attribution_basis_refs"],
                "statement": outcome["causal_interpretation"]["statement"],
                "confounders": outcome["causal_interpretation"]["confounders"],
            },
            "research_synthesis": {
                "cycle": {"impact": outcome["research_synthesis"]["cycle"]["impact"]},
                "current_question": {"progress": outcome["research_synthesis"]["current_question"]["progress"]},
                "parent_questions": outcome["research_synthesis"]["parent_questions"],
                "quest": {"impact": outcome["research_synthesis"]["quest"]["impact"]},
            },
            "notes": "",
        },
        "autonomous_scope": {
            "mode": "new",
            "question_blueprint": question,
            "entry_stage": "idea",
        },
    }
    Draft202012Validator(schema).validate(provider_checkpoint)


@pytest.mark.parametrize(
    "field", ["title", "unknown_statement", "answer_shape", "applicability_scope"],
)
def test_autonomous_question_checkpoint_rejects_a_missing_core(field: str) -> None:
    request = _request()
    checkpoint = _autonomous_checkpoint_fixture(request)
    checkpoint["autonomous_scope"]["question_blueprint"][field] = " "

    with pytest.raises(ReasoningContractError, match="autonomous_question_six_fields_incomplete"):
        validate_reasoning_skill_draft(request, ReasoningSkillDraft(
            draft=checkpoint, primary_session_ref="provider-session:missing-core",
            adapter_kind="deterministic-test",
        ))


def _autonomous_resume_fixture(
    request: ReasoningSkillRequest,
) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    from jsonschema import Draft202012Validator

    checkpoint = _autonomous_checkpoint_fixture(request)
    assert (
        checkpoint["schema_ref"]
        == REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF
    )
    creation_result: dict[str, object] = {
        "question_anchor": {
            "question_ref": "question:autonomous:1",
            "ref": "question-anchor:autonomous:1",
        },
        "graph_presence_fact": {
            "question_ref": "question:autonomous:1",
            "value": "present",
            "is_current": True,
            "graph_revision_ref": "graph-revision:autonomous:1",
        },
        "question_research_state_fact": {
            "question_ref": "question:autonomous:1",
            "value": "open",
            "is_current": True,
            "graph_revision_ref": "graph-revision:autonomous:1",
        },
        "scientific_outcome": checkpoint["scientific_outcome"],
    }
    wire_transition: dict[str, object] = {
        "next_cycle_proposal": {
            "cycle_focus": "Reassess the next research direction using the accepted evidence",
            "target_question_ref": "question:autonomous:1",
            "entry_stage": "idea",
            **(
                {}
                if request.research_time_budget_revision in (None, RESEARCH_TIME_BUDGET_UNKNOWN)
                else {
                    "research_time_basis": {
                        "decision": "continue",
                        "decision_rationale": "The remaining budget supports the next bounded comparison.",
                    },
                }
            ),
        },
        "candidate_completion": None,
    }
    Draft202012Validator(
        _compile_codex_output_schema(_reasoning_autonomous_resume_schema(request))
    ).validate({"provider_output": wire_transition})
    return checkpoint, creation_result, wire_transition


def test_completion_rejection_feedback_reaches_reasoning_autonomous_resume(
    tmp_path: Path,
) -> None:
    base_request = replace(
        _request(),
        research_time_budget_revision="0" * 64,
        research_time_snapshot=_research_time_snapshot(budget_revision="0" * 64),
    )
    checkpoint, creation_result, wire_transition = _autonomous_resume_fixture(base_request)
    runner = _SequenceRunner([wire_transition])
    adapter = CodexReasoningSkillAdapter(
        tmp_path / "reasoning-autonomous-successor-provider",
        executable=str(_fake_codex(tmp_path / "codex-autonomous-successor")),
        process_runner=runner,
    )
    adapter.bind_full_conformance_authority(_FullConformanceAuthority())
    adapter.configure_resident_mcp_endpoint("http://semantic-mcp.invalid")
    request = replace(
        base_request,
        runtime_binding=adapter.runtime_binding(),
        native_session_ref="provider-session:1",
        predecessor_candidate_ref="reasoning-candidate:rejected",
        owner_rejection_receipt_ref="receipt:reasoning-completion-rejected",
        owner_rejection_kind="completion",
        owner_feedback=("修正 autonomous completion 的 transition 表达。",),
    )

    adapter.resume_after_autonomous_creation(request, checkpoint, creation_result)

    assert len(runner.calls) == 1
    prompt = runner.calls[0][1]
    assert "owner_rejection_kind=completion" in prompt
    assert "reasoning-candidate:rejected" in prompt
    assert "receipt:reasoning-completion-rejected" in prompt
    assert "修正 autonomous completion 的 transition 表达" in prompt


@pytest.mark.parametrize(
    "operation_name", ["primary", "review", "autonomous-resume"]
)
def test_reasoning_result_does_not_require_semantic_call_trace(
    tmp_path: Path,
    operation_name: str,
) -> None:
    workspace = tmp_path / f"reasoning-semantic-terminal-{operation_name}"
    executable = _fake_codex(tmp_path / f"codex-{operation_name}")
    base_request = replace(
        _request(),
        research_time_budget_revision="0" * 64,
        research_time_snapshot=_research_time_snapshot(budget_revision="0" * 64),
    )
    primary = _stage_output()
    checkpoint: dict[str, object] | None = None
    creation_result: dict[str, object] | None = None
    if operation_name == "primary":
        outputs = [primary]
        traces = [()]
    elif operation_name == "review":
        outputs = [primary]
        traces = [REASONING_ROOT_SEMANTIC_OPERATION_IDS]
    else:
        checkpoint, creation_result, wire_transition = _autonomous_resume_fixture(
            base_request
        )
        outputs = [wire_transition]
        traces = [()]

    def configured(runner: _SequenceRunner) -> CodexReasoningSkillAdapter:
        adapter = CodexReasoningSkillAdapter(
            workspace,
            executable=str(executable),
            process_runner=runner,
        )
        adapter.bind_full_conformance_authority(_FullConformanceAuthority())
        adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
        return adapter

    runner = _SequenceRunner(
        outputs,
        observed_operation_ids_by_call=traces,
    )
    adapter = configured(runner)
    request = replace(
        base_request,
        runtime_binding=adapter.runtime_binding(),
        native_session_ref=(
            "provider-session:1"
            if operation_name == "autonomous-resume"
            else None
        ),
        job_ref=f"reasoning-semantic-{operation_name}-job",
    )

    def invoke(current: CodexReasoningSkillAdapter) -> object:
        current_request = replace(
            request,
            runtime_binding=current.runtime_binding(),
        )
        if operation_name == "primary":
            return current.generate_draft(current_request)
        if operation_name == "review":
            return current.execute(current_request)
        assert checkpoint is not None and creation_result is not None
        return current.resume_after_autonomous_creation(
            current_request,
            checkpoint,
            creation_result,
        )

    result = invoke(adapter)

    assert result is not None
    assert len(runner.calls) == len(outputs)


def test_restart_reconciles_cancelled_autonomous_resume_operation(
    tmp_path: Path,
) -> None:
    base_request = replace(
        _request(),
        research_time_budget_revision="0" * 64,
        research_time_snapshot=_research_time_snapshot(budget_revision="0" * 64),
    )
    checkpoint, creation_result, wire_transition = _autonomous_resume_fixture(
        base_request
    )
    executable = _durable_reasoning_codex(
        tmp_path / "codex-autonomous-resume",
        {"provider_output": wire_transition},
    )
    workspace = tmp_path / "reasoning-autonomous-resume"

    def configured() -> CodexReasoningSkillAdapter:
        adapter = CodexReasoningSkillAdapter(
            workspace,
            executable=str(executable),
        )
        adapter.bind_full_conformance_authority(_FullConformanceAuthority())
        adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
        return adapter

    adapter = configured()
    job_ref = "reasoning-autonomous-resume-job"
    request = replace(
        base_request,
        runtime_binding=adapter.runtime_binding(),
        native_session_ref="provider-session:1",
        job_ref=job_ref,
    )

    result = adapter.resume_after_autonomous_creation(
        request,
        checkpoint,
        creation_result,
    )
    assert result.outcome_document()["scientific_outcome"] == checkpoint["scientific_outcome"]
    assert result.next_cycle_proposal["target_question_ref"] == "question:autonomous:1"
    assert result.next_cycle_proposal["entry_stage"] == "idea"
    assert result.next_cycle_proposal["research_time_basis"]["budget_revision"] == "0" * 64
    assert result.candidate_completion is None
    operation = next(
        workspace.glob("provider-operations/*/autonomous-resume")
    )
    assert (operation / "invocation.json").is_file()
    assert (operation / "exit.json").is_file()
    assert (operation / "completed.json").is_file()

    restarted = configured()
    assert restarted.reconcile_cancelled_job(job_ref) is True


def test_reasoning_schema_allows_empty_support_scope_and_none_budget_revision() -> None:
    from meta_research.reasoning_skill import _reasoning_primary_output_schema

    req = replace(_request(), research_time_budget_revision=None, research_time_snapshot=None)
    schema = _reasoning_primary_output_schema(req)
    next_cycle_variant = next(
        variant
        for variant in schema["oneOf"]
        if variant["properties"].get("schema_ref", {}).get("const")
        == REASONING_STAGE_OUTPUT_SCHEMA_REF
        and variant["properties"]["candidate_completion"].get("type") == "null"
    )
    support_scope = next_cycle_variant["properties"]["scientific_outcome"]["properties"]["support_scope"]
    assert "minItems" not in support_scope
    for sub in next_cycle_variant["properties"]["next_cycle_proposal"]["anyOf"]:
        assert "research_time_basis" not in sub["properties"]
    completion_variant = next(
        variant
        for variant in schema["oneOf"]
        if variant["properties"].get("schema_ref", {}).get("const")
        == REASONING_STAGE_OUTPUT_SCHEMA_REF
        and variant["properties"]["next_cycle_proposal"].get("type") == "null"
    )
    assert "research_time_basis" not in completion_variant["properties"]["candidate_completion"]["properties"]
