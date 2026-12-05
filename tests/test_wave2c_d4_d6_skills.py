"""Wave 2C regression & acceptance tests: D4 multi-cell Targets, D6 evidence auto-backfill, and SKILL slimming."""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from meta_research.bundle_completion import (
    build_report,
    result_sets,
    verify_accepted_closure,
    verify_candidate,
    verify_completion_cells,
)
from meta_research.bundle_protocol import (
    AcceptedMeasurementClosure,
    BundleProtocolError,
    ExperimentBrief,
    canonical_projection_bytes,
    projection_plain_value,
    validate_closed_bundle_projection,
)
from meta_research.bundle_contract import TARGET_PLAN_SCHEMA_REF, validate_target_plan
from meta_research.bundle_skill import _formal_target_candidate_schema, _schema_template_request as _bundle_template_request
from meta_research.bundle_target_contract import (
    BundleTargetContractError,
    apply_strategy_update,
    build_normalized_completion_contract,
    formal_target_candidate_from_dict,
    normalized_completion_contract_to_dict,
    rolling_strategy_state_from_dict,
    rolling_strategy_state_to_dict,
    start_rolling_strategy,
    strategy_update_from_dict,
)
from meta_research.owners.agent_runtime import (
    _stored_bundle_record,
    _validate_persisted_target_terminal,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.research_graph import TARGET_COMMIT_RECEIPT_KIND, _receipt_hash
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.owners.target_run_runtime import _decode_stored_record
from meta_research.plan_contract import PlanContractError
from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings
from meta_research.plan_skill import (
    CodexPlanSkillAdapter,
    PlanSkillContractError,
    PlanSkillDraft,
    PlanSkillUnavailable,
    _plan_document_schema,
    _with_derived_answer_contract_hash,
)
from meta_research.target_commit_evidence import target_adoption_binding
from meta_research.target_execution_contract import main as check_result_main
from meta_research.target_run_finalizer import TargetRunFinalizer


REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# D6: selected_evidence_bindings auto-backfill + strict anti-forgery tests
# ---------------------------------------------------------------------------


def test_d6_plan_skill_direct_json_and_file_submission_auto_backfill_from_frozen_catalog(
    tmp_path: Path,
) -> None:
    from test_plan_skill_adapter import _SequenceRunner, _fake_codex, _plan, _request

    raw_evidence = {
        "schema_ref": "meta-research/evidence-ref/v1",
        "evidence_ref": "evidence_frozen_001",
        "asset_version_ref": "asset_version_ev_001",
        "asset_ref": "asset_ev_001",
        "content_hash": "a" * 64,
        "manifest_hash": "b" * 64,
        "target_commit_root_ref": "target_commit_001",
        "provenance_closure_refs": ["target_1", "run_1", "eval_1"],
        "capabilities": ["experiment_result", "metric_result", "query_support"],
        "eligibility_token_ref": "receipt_role_001",
        "integrity_receipt_ref": "receipt_asset_001",
        "availability_receipt_ref": "receipt_asset_001",
        "currentness_receipt_ref": "receipt_role_001",
        "asset_receipt": {
            "issuer": "research_memory",
            "kind": "asset_version_accepted",
            "receipt_ref": "receipt_asset_001",
            "subject_ref": "asset_version_ev_001",
            "payload_hash": "c" * 64,
        },
        "role_ref": "role_001",
        "role_receipt": {
            "issuer": "research_graph",
            "kind": "asset_role_accepted",
            "receipt_ref": "receipt_role_001",
            "subject_ref": "role_001",
            "payload_hash": "d" * 64,
        },
    }
    expected_full = target_adoption_binding(raw_evidence)

    base_req = _request()
    context_pack = copy.deepcopy(base_req.context_pack)
    context_pack["evidence_catalog"] = [raw_evidence]
    context_pack["evidence_reference_revision"] = 1

    # 1. Direct JSON wire response with null optional fields auto-backfills from frozen catalog.
    wire_plan = _plan()
    for derived in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition"):
        wire_plan.pop(derived)
    wire_plan["answer_contract"].pop("answer_contract_hash")
    wire_plan["notes"] = "Adopt frozen evidence by ref only."
    wire_plan["experiment_briefs"][0]["reuse_material_refs"] = ["evidence_frozen_001"]
    wire_plan["selected_evidence_bindings"] = [{"evidence_ref": "evidence_frozen_001"}]

    runner = _SequenceRunner([{"plan": wire_plan}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-d6-wire",
        executable=str(_fake_codex(tmp_path / "codex-d6-wire")),
        process_runner=runner,
    )
    req = replace(
        base_req,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
        runtime_binding=adapter.runtime_binding(),
    )
    # Wire schema accepts only {"evidence_ref": ...}; assembly backfills full Owner binding.
    schema = _plan_document_schema(req)
    item_schema = schema["properties"]["selected_evidence_bindings"]["items"]
    assert set(item_schema["properties"]) == {"evidence_ref"}
    assert item_schema.get("additionalProperties") is False

    result = adapter.execute(req)
    assert result.final_plan["source_bindings"]["selected_evidence_bindings"] == [expected_full]

    # 3. Conflicting manually supplied field is strictly rejected (never silently overwritten).
    conflict_plan = copy.deepcopy(wire_plan)
    conflict_plan["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_kind": "AssetVersion"}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_plan, req)

    conflict_source_ref = copy.deepcopy(wire_plan)
    conflict_source_ref["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_ref": "target_commit_forged"}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_source_ref, req)

    conflict_source_binding = copy.deepcopy(wire_plan)
    tampered_binding = copy.deepcopy(raw_evidence)
    tampered_binding["content_hash"] = "f" * 64
    conflict_source_binding["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_binding": tampered_binding}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_source_binding, req)

    conflict_reader = copy.deepcopy(wire_plan)
    conflict_reader["selected_evidence_bindings"] = [
        {
            "evidence_ref": "evidence_frozen_001",
            "reader": {
                "operation": "research_memory.content.read",
                "args": {"source_ref": "target_commit_forged", "version_ref": "asset_version_forged"},
            },
        }
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_reader, req)

    # 4. Adapter generate_draft and finalize_draft forward error.diagnostic into rejected_feedback.
    conflict_wire = copy.deepcopy(wire_plan)
    conflict_wire["selected_evidence_bindings"] = [
        {
            "evidence_ref": "evidence_frozen_001",
            "source_kind": "AssetVersion",
            "source_ref": None,
            "source_binding": None,
            "reader": None,
        }
    ]
    conflict_adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-d6-conflict-diag",
        executable=str(_fake_codex(tmp_path / "codex-d6-conflict-diag")),
        process_runner=_SequenceRunner([{"plan": conflict_wire}]),
    )
    conflict_req = replace(req, runtime_binding=conflict_adapter.runtime_binding())
    with pytest.raises(PlanSkillUnavailable) as exc_info:
        conflict_adapter.generate_draft(conflict_req)
    assert exc_info.value.rejected_detail_code == "plan_selected_evidence_conflict"
    assert exc_info.value.rejected_feedback
    assert "evidence_frozen_001" in exc_info.value.rejected_feedback[0]

    bad_draft = PlanSkillDraft(
        draft=conflict_wire,
        primary_session_ref="session-conflict-local",
        adapter_kind="codex_cli",
    )
    local_req = replace(conflict_req, native_session_ref="session-conflict-local")
    with pytest.raises(PlanSkillUnavailable) as local_exc:
        conflict_adapter.finalize_draft(local_req, bad_draft)
    assert local_exc.value.code == "plan_local_result_contract_invalid"
    assert local_exc.value.rejected_detail_code == "plan_selected_evidence_conflict"
    assert local_exc.value.rejected_feedback
    assert "evidence_frozen_001" in local_exc.value.rejected_feedback[0]


@pytest.mark.parametrize("kind", ["TargetCommit", "AssetVersion", "HumanInput", "LiteratureSnapshot"])
def test_d6_end_to_end_plan_stage_auto_backfills_all_source_kinds_and_rejects_forged_refs(
    tmp_path: Path, kind: str,
) -> None:
    from test_public_plan_stage import (
        _DeterministicIdeaSkill,
        _DeterministicPlanSkill,
        _confirm_direct_quest,
        _finish_idea_stage,
        _runtime,
    )
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle
    from test_plan_selected_evidence_roundtrip import (
        _LaterPageAuthority,
        _LaterPageReasoningSkill,
        _install_fixture_plan_evidence,
        _runtime as _later_page_runtime,
    )
    from meta_research.research_content import discover_literature

    class _RefOnlyPlanSkill(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=True)
            self.target_evidence_ref: str | None = None

        def _document(self, request):
            assert self.target_evidence_ref is not None
            self.selected_evidence_bindings = [{"evidence_ref": self.target_evidence_ref}]
            document = super()._document(request)
            document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = self.target_evidence_ref
            document["coverage"][0]["evidence_uses"][0]["supported_claim"] = "Authoritative source verified."
            document["coverage"][0]["evidence_uses"][0]["support_boundary"] = "Bounded to this Quest."
            return _with_derived_answer_contract_hash(document, request)

    plan_skill = _RefOnlyPlanSkill()
    if kind == "TargetCommit":
        from meta_research.target_commit_evidence import evidence_catalog_page_metadata

        class _ScopedLaterPageAuthority(_LaterPageAuthority):
            def query_plan_evidence_page(self, *, quest_ref, question_ref=None, offset=0, limit=32):
                if self.quest_ref is not None and quest_ref != self.quest_ref:
                    return evidence_catalog_page_metadata(
                        total=0, catalog=(), scanned=0, offset=offset,
                        limit=limit, question_ref=question_ref, projections=[],
                    ), ()
                return super().query_plan_evidence_page(
                    quest_ref=quest_ref, question_ref=question_ref, offset=offset, limit=limit,
                )

        authority = _ScopedLaterPageAuthority()
        runtime = _later_page_runtime(
            tmp_path / f"d6-{kind}",
            authority,
            plan_skill,
            _LaterPageReasoningSkill(),
        )
    elif kind == "LiteratureSnapshot":
        from test_public_reasoning_stage import (
            _DeterministicReasoningSkill as _ReasoningStub,
            _confirm_deepfetch_quest,
            _reasoning_runtime,
        )
        runtime = _reasoning_runtime(
            tmp_path / f"d6-{kind}",
            reasoning_skill=_ReasoningStub(),
            idea_skill=_DeterministicIdeaSkill(),
            plan_skill=plan_skill,
        )
    else:
        runtime = _runtime(
            tmp_path / f"d6-{kind}",
            idea_skill=_DeterministicIdeaSkill(),
            plan_skill=plan_skill,
        )

    try:
        quest = _confirm_deepfetch_quest(runtime) if kind == "LiteratureSnapshot" else _confirm_direct_quest(runtime)
        quest_ref = str(quest["quest_ref"])
        if kind == "TargetCommit":
            _install_fixture_plan_evidence(runtime, authority, quest_ref=quest_ref)
            plan_skill.target_evidence_ref = str(authority.catalog[0]["evidence_ref"])
        elif kind == "AssetVersion":
            asset = runtime.owners.research_memory.submit_asset_intake(
                AssetIntakeRequest(
                    source_kind="text",
                    custody_mode="managed",
                    display_name="D6 asset ref-only",
                    content=b"D6 authoritative asset observation.\n",
                ),
                idempotency_key="d6-asset-intake",
            ).asset
            runtime.owners.research_graph.accept_asset_role(
                binding=asset.as_binding(),
                role="quest_source_material",
                quest_ref=quest_ref,
                idempotency_key="d6-asset-role",
            )
            plan_skill.target_evidence_ref = asset.version_ref
        elif kind == "HumanInput":
            opened = runtime.owners.agent_runtime.open_human_request(
                request_kind="offline_action",
                obligation="Provide D6 human observation",
                business_purpose="D6 ref-only backfill",
                target_assertion={"quest_ref": quest_ref},
                acceptance_conditions=("Provide observation.",),
                direct_waiter={"waiter_ref": "d6-waiter", "generation": 1, "target_assertion": {"quest_ref": quest_ref}, "wait_scope": "local", "other_blockers": []},
                quest_ref=quest_ref,
                idempotency_key="d6-human-req",
            )
            replied = runtime.owners.human_collaboration.respond_to_human_request(
                opened["request_ref"],
                decision="provided",
                facts={"observation": "D6 human observation for ref-only backfill."},
                note="D6 human note.",
                idempotency_key="d6-human-input",
            )
            plan_skill.target_evidence_ref = str(replied["response_ref"])
        elif kind == "LiteratureSnapshot":
            page = discover_literature(runtime.owners.research_graph, runtime.owners.research_memory, quest_ref=quest_ref)
            reader = page["items"][0].get("deepfetch_reader") or page["items"][0]["reader"]
            rev_ref = reader.get("arguments", reader)["version_ref"]
            revision = runtime.owners.research_memory.query_question_literature_revision_ref(
                question_ref=page["items"][0]["question_ref"],
                revision_ref=rev_ref,
            )
            plan_skill.target_evidence_ref = str(revision["literature_snapshot_ref"])

        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)

        bundle_request = runtime.owners.advancement_engine.query_bundle_stage_request(str(quest["cycle_ref"]))
        assert bundle_request is not None and bundle_request.accepted_formal_plan is not None
        accepted = bundle_request.accepted_formal_plan
        selected = accepted.plan_document["source_bindings"]["selected_evidence_bindings"]
        assert len(selected) == 1
        assert selected[0]["evidence_ref"] == plan_skill.target_evidence_ref
        assert selected[0]["source_kind"] == kind
        assert isinstance(selected[0]["source_ref"], str) and selected[0]["source_ref"]
        assert isinstance(selected[0]["source_binding"], dict) and selected[0]["source_binding"]
        assert isinstance(selected[0]["reader"], dict) and selected[0]["reader"].get("operation")

        leaves = runtime.owners.research_graph.resolve_plan_evidence_reuse_leaves(
            quest_ref=quest_ref,
            accepted_formal_plan=accepted,
        )
        assert len(leaves) >= 1
        assert {leaf.evidence_ref for leaf in leaves} == {plan_skill.target_evidence_ref}

        # Out-of-Quest isolation: every source kind must fail closed for a foreign Quest.
        with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
            assemble_plan_selected_evidence_bindings(
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": plan_skill.target_evidence_ref}]}},
                research_graph=runtime.owners.research_graph,
                quest_ref="quest_foreign_other",
            )
    finally:
        runtime.close()


def test_d6_end_to_end_rejects_unknown_forged_and_conflicting_evidence_refs(tmp_path: Path) -> None:
    from test_public_plan_stage import (
        _DeterministicIdeaSkill,
        _DeterministicPlanSkill,
        _confirm_direct_quest,
        _finish_idea_stage,
        _runtime,
    )

    class _ForgedRefPlanSkill(_DeterministicPlanSkill):
        def __init__(self, binding_entry: dict[str, object]) -> None:
            super().__init__(no_gap=True)
            self._binding_entry = binding_entry

        def _document(self, request):
            self.selected_evidence_bindings = [copy.deepcopy(self._binding_entry)]
            document = super()._document(request)
            document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = str(self._binding_entry["evidence_ref"])
            return _with_derived_answer_contract_hash(document, request)

    # Case 1: Completely fabricated / unknown evidence_ref.
    runtime = _runtime(
        tmp_path / "d6-forged-unknown",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_ForgedRefPlanSkill({"evidence_ref": "evidence_forged_unknown_999"}),
    )
    try:
        quest = _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        for _ in range(6):
            runtime.plan_stage.process_once()
            run = runtime.owners.agent_runtime.query_plan_stage_run(
                runtime.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"])).request_ref
            ) if runtime.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"])) else None
            if run is not None and run.completion_rejection is not None:
                break
        assert run is not None and run.completion_rejection is not None
        assert run.completion_rejection.detail_code == "plan_selected_evidence_unknown"
        assert runtime.plan_stage.query_current()["stage_commit"] is None
    finally:
        runtime.close()

    # Case 2: Valid AssetVersion ref paired with conflicting source_kind ("HumanInput") -> rejected!
    real_plan = _ForgedRefPlanSkill({"evidence_ref": "placeholder", "source_kind": "HumanInput"})
    runtime2 = _runtime(
        tmp_path / "d6-forged-conflict",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=real_plan,
    )
    try:
        quest = _confirm_direct_quest(runtime2)
        asset = runtime2.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="D6 conflict asset",
                content=b"Real asset content.\n",
            ),
            idempotency_key="d6-conflict-asset",
        ).asset
        runtime2.owners.research_graph.accept_asset_role(
            binding=asset.as_binding(),
            role="quest_source_material",
            quest_ref=str(quest["quest_ref"]),
            idempotency_key="d6-conflict-role",
        )
        real_plan._binding_entry = {"evidence_ref": asset.version_ref, "source_kind": "HumanInput"}
        _finish_idea_stage(runtime2)
        for _ in range(6):
            runtime2.plan_stage.process_once()
            req = runtime2.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"]))
            run = runtime2.owners.agent_runtime.query_plan_stage_run(req.request_ref) if req else None
            if run is not None and run.completion_rejection is not None:
                break
        assert run is not None and run.completion_rejection is not None
        assert run.completion_rejection.detail_code == "plan_selected_evidence_conflict"
        assert runtime2.plan_stage.query_current()["stage_commit"] is None

        # Conflicting source_binding and conflicting reader against live Owner records fail closed.
        with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
            assemble_plan_selected_evidence_bindings(
                {
                    "source_bindings": {
                        "selected_evidence_bindings": [
                            {"evidence_ref": asset.version_ref, "source_binding": {"version_ref": "forged"}}
                        ]
                    }
                },
                research_graph=runtime2.owners.research_graph,
                quest_ref=str(quest["quest_ref"]),
            )
        with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
            assemble_plan_selected_evidence_bindings(
                {
                    "source_bindings": {
                        "selected_evidence_bindings": [
                            {
                                "evidence_ref": asset.version_ref,
                                "reader": {
                                    "operation": "research_memory.content.read",
                                    "args": {"source_ref": asset.version_ref, "version_ref": "version_forged"},
                                },
                            }
                        ]
                    }
                },
                research_graph=runtime2.owners.research_graph,
                quest_ref=str(quest["quest_ref"]),
            )
    finally:
        runtime2.close()


def test_d6_plan_evidence_assembly_propagates_unexpected_owner_conflict() -> None:
    # 1. Unexpected DB/integrity conflict during TargetCommit hinted catalog lookup propagates.
    rg_catalog_broken = SimpleNamespace(
        query_plan_evidence_catalog=Mock(side_effect=OwnerConflict("db_corrupted")),
        query_plan_evidence_page=Mock(return_value=({"next_offset": None}, ())),
        resolve_reasoning_historical_evidence_leaf=Mock(return_value=None),
    )
    with pytest.raises(OwnerConflict, match="db_corrupted"):
        assemble_plan_selected_evidence_bindings(
            {
                "source_bindings": {
                    "selected_evidence_bindings": [
                        {"evidence_ref": "evidence_abc", "source_ref": "target_commit_abc"}
                    ]
                }
            },
            research_graph=rg_catalog_broken,
            quest_ref="quest_1",
        )

    # 2. Unexpected DB/integrity conflict during TargetCommit page lookup propagates.
    rg_page_broken = SimpleNamespace(
        query_plan_evidence_page=Mock(side_effect=OwnerConflict("target_commit_evidence_binding_invalid")),
        resolve_reasoning_historical_evidence_leaf=Mock(return_value=None),
    )
    with pytest.raises(OwnerConflict, match="target_commit_evidence_binding_invalid"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "evidence_abc"}]}},
            research_graph=rg_page_broken,
            quest_ref="quest_1",
        )

    # 3. Unexpected DB/integrity conflict during generic lookup propagates.
    rg_generic_broken = SimpleNamespace(
        resolve_reasoning_historical_evidence_leaf=Mock(side_effect=OwnerConflict("asset_receipt_invalid")),
    )
    with pytest.raises(OwnerConflict, match="asset_receipt_invalid"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "asset_version_123"}]}},
            research_graph=rg_generic_broken,
            quest_ref="quest_1",
        )

    # 4. Expected scope/not-found OwnerConflict still cleanly maps to plan_selected_evidence_unknown.
    rg_out_of_scope = SimpleNamespace(
        resolve_reasoning_historical_evidence_leaf=Mock(side_effect=OwnerConflict("asset_quest_scope_invalid")),
    )
    with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "asset_version_foreign"}]}},
            research_graph=rg_out_of_scope,
            quest_ref="quest_1",
        )


def test_d6_scientific_outcome_ref_only_backfill_and_out_of_quest_rejection(tmp_path: Path) -> None:
    from test_public_plan_stage import _DeterministicIdeaSkill, _DeterministicPlanSkill, _finish_idea_stage
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle
    from test_public_reasoning_stage import _DeterministicReasoningSkill, _confirm_deepfetch_quest, _reasoning_runtime

    class _MultiCycleIdeaSkill(_DeterministicIdeaSkill):
        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(draft, primary_session_ref=f"idea-session:{request.stage_request_ref}")

    class _TwoCycleRefOnlyPlan(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=False)
            self.scientific_ref: str | None = None

        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(draft, primary_session_ref=f"plan-session:{request.stage_request_ref}")

        def _document(self, request):
            if self.scientific_ref is not None:
                self.no_gap = True
                self.selected_evidence_bindings = [{"evidence_ref": self.scientific_ref}]
                document = super()._document(request)
                document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = self.scientific_ref
                document["coverage"][0]["evidence_uses"][0]["supported_claim"] = "Cycle 1 ScientificOutcome verified."
                document["coverage"][0]["evidence_uses"][0]["support_boundary"] = "Bounded to Cycle 1 evidence."
                return _with_derived_answer_contract_hash(document, request)
            self.no_gap = False
            self.selected_evidence_bindings = []
            document = super()._document(request)
            document["coverage"][0]["disposition"] = "gap"
            document["coverage"][0]["evidence_uses"] = []
            document["coverage"][0]["insufficiency"] = "Deferred in Cycle 1 to seed ScientificOutcome."
            document["experiment_briefs"] = []
            document.pop("bundle_disposition", None)
            document.pop("gap_set", None)
            document.pop("evidence_reuse_set", None)
            return _with_derived_answer_contract_hash(document, request)

    plan_skill = _TwoCycleRefOnlyPlan()
    reasoning_skill = _DeterministicReasoningSkill()
    runtime = _reasoning_runtime(
        tmp_path / "d6-scientific-outcome",
        reasoning_skill=reasoning_skill,
        idea_skill=_MultiCycleIdeaSkill(),
        plan_skill=plan_skill,
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        for _ in range(16):
            if runtime.reasoning_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.reasoning_stage.process_once()
        scientific_ref = str(
            runtime.owners.research_graph.query_question_history(quest_ref=str(quest["quest_ref"]))["items"][0]["outcome_ref"]
        ) if hasattr(runtime.owners.research_graph, "query_question_history") else None
        if not scientific_ref:
            # Query directly from the reasoning outcome decision for Cycle 1.
            req = runtime.owners.advancement_engine.query_reasoning_stage_request(str(quest["cycle_ref"]))
            run = runtime.owners.agent_runtime.query_reasoning_stage_run(req.request_ref)
            decision = runtime.owners.research_graph.query_reasoning_outcome_decision(run.execution.submission_ref)
            assert decision is not None and decision.scientific_outcome_ref is not None
            scientific_ref = decision.scientific_outcome_ref

        # Verify direct assembler rejects out-of-Quest ScientificOutcome!
        from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings

        with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
            assemble_plan_selected_evidence_bindings(
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": scientific_ref}]}},
                research_graph=runtime.owners.research_graph,
                quest_ref="quest_foreign_other",
            )

        # Cycle 2 Plan adopts ScientificOutcome by ref-only and succeeds through RG acceptance!
        next_cycle = str(runtime.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))["cycle_ref"])
        assert next_cycle != str(quest["cycle_ref"])
        plan_skill.scientific_ref = scientific_ref
        for _ in range(16):
            idea_req = runtime.owners.advancement_engine.query_idea_stage_request(next_cycle)
            if idea_req is not None and runtime.owners.advancement_engine.query_idea_stage_commit(idea_req.request_ref) is not None:
                break
            assert runtime.idea_stage.process_once()
        for _ in range(16):
            plan_req = runtime.owners.advancement_engine.query_plan_stage_request(next_cycle)
            if plan_req is not None and runtime.owners.advancement_engine.query_plan_stage_commit(plan_req.request_ref) is not None:
                break
            assert runtime.plan_stage.process_once()
        for _ in range(8):
            bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(next_cycle)
            if bundle_req is not None:
                break
            assert runtime.bundle_stage.process_once()
        bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(next_cycle)
        assert bundle_req is not None and bundle_req.accepted_formal_plan is not None
        selected = bundle_req.accepted_formal_plan.plan_document["source_bindings"]["selected_evidence_bindings"]
        assert len(selected) == 1
        assert selected[0]["evidence_ref"] == scientific_ref
        assert selected[0]["source_kind"] == "ScientificOutcome"
        assert selected[0]["source_ref"] == scientific_ref
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# SKILL.md 4–6 KB slimming + research-guidance.md wait_agent discipline
# ---------------------------------------------------------------------------


_FIVE_SKILLS = (
    "src/meta_research/skills/idea_stage/SKILL.md",
    "src/meta_research/skills/plan_stage/SKILL.md",
    "src/meta_research/skills/bundle_stage/SKILL.md",
    "src/meta_research/skills/target-execution/SKILL.md",
    "src/meta_research/skills/reasoning_stage/SKILL.md",
)


@pytest.mark.parametrize("rel_path", _FIVE_SKILLS)
def test_wave2c_all_five_skills_within_4kb_to_6kb_and_cover_rg6_workspaces_review_and_handoff(
    rel_path: str,
) -> None:
    path = REPO_ROOT / rel_path
    body = path.read_text(encoding="utf-8")
    size = len(body.encode("utf-8"))
    assert 4096 <= size <= 6144, f"{rel_path} must be 4-6 KB (4096..6144 bytes), got {size} bytes"

    # RG six entrypoints / rg_overview role-specific usage
    assert "rg_overview" in body or "六入口" in body
    assert "RG" in body

    # Two Workspace boundaries (Workspace B mounted read-only vs Workspace A 3-cycle sliding + RM intake)
    assert "挂载" in body and "只读" in body
    assert ("3 轮" in body or "三轮" in body) and "intake" in body

    # Light foreground impression reuse (existing handoff fields, zero new tables)
    assert "current_handoff_notes" in body or "scientific_handoff" in body

    # Independent subagent review discipline: raw outputs/metric semantics & no re-review on pure format fixes
    assert "独立子智能体" in body or "独立子 Agent" in body
    assert "原始" in body or "原件" in body
    assert "纯格式" in body or "纯字段" in body
    if rel_path.endswith("bundle_stage/SKILL.md"):
        assert "同根自查不替代独立审阅" in body


def test_wave2c_reasoning_skill_retains_direct_candidate_completion_rule() -> None:
    body = (REPO_ROOT / "src/meta_research/skills/reasoning_stage/SKILL.md").read_text(encoding="utf-8")
    assert "CandidateCompletion" in body
    assert "human_request.open" in body
    assert "直接提交" in body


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
    for text_body in (bundle_skill_md, bundle_contract_md):
        assert "1 个所需 cell" in text_body or "单一所需 cell" in text_body
        assert "required_metrics" in text_body
        assert "formal_runs" in text_body


def test_patch_plan_accepts_canonical_operation_id_arguments_reader_and_normalizes(tmp_path: Path) -> None:
    from jsonschema import Draft202012Validator
    from meta_research.idea_skill import _compile_codex_output_schema
    from meta_research.plan_skill import (
        _schema_template_request as _plan_template_request,
    )
    from test_plan_skill_adapter import _SequenceRunner, _fake_codex, _plan, _request

    raw_evidence = {
        "schema_ref": "meta-research/evidence-ref/v1",
        "evidence_ref": "evidence_patch_001",
        "asset_version_ref": "asset_version_patch_001",
        "asset_ref": "asset_patch_001",
        "content_hash": "a" * 64,
        "manifest_hash": "b" * 64,
        "target_commit_root_ref": "target_commit_patch_001",
        "provenance_closure_refs": ["target_1", "run_1", "eval_1"],
        "capabilities": ["experiment_result", "metric_result", "query_support"],
        "eligibility_token_ref": "receipt_role_patch_001",
        "integrity_receipt_ref": "receipt_asset_patch_001",
        "availability_receipt_ref": "receipt_asset_patch_001",
        "currentness_receipt_ref": "receipt_role_patch_001",
        "asset_receipt": {
            "issuer": "research_memory",
            "kind": "asset_version_accepted",
            "receipt_ref": "receipt_asset_patch_001",
            "subject_ref": "asset_version_patch_001",
            "payload_hash": "c" * 64,
        },
        "role_ref": "role_patch_001",
        "role_receipt": {
            "issuer": "research_graph",
            "kind": "asset_role_accepted",
            "receipt_ref": "receipt_role_patch_001",
            "subject_ref": "role_patch_001",
            "payload_hash": "d" * 64,
        },
    }
    expected_full = target_adoption_binding(raw_evidence)
    canonical_args = copy.deepcopy(expected_full["reader"]["args"])
    canonical_entry = {
        "evidence_ref": expected_full["evidence_ref"],
        "source_kind": expected_full["source_kind"],
        "source_ref": expected_full["source_ref"],
        "source_binding": copy.deepcopy(expected_full["source_binding"]),
        "reader": {
            "operation_id": expected_full["reader"]["operation"],
            "arguments": canonical_args,
        },
    }

    wire_plan = _plan()
    for derived in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition",
                    "schema_ref", "kind", "question_ref", "idea_set_ref", "context_pack_ref"):
        wire_plan.pop(derived)
    for derived_contract in ("answer_contract_hash", "source_question_ref", "source_idea_set_ref"):
        wire_plan["answer_contract"].pop(derived_contract)
    wire_plan["notes"] = "Canonical operation_id/arguments reader normalization test."
    wire_plan["experiment_briefs"][0]["reuse_material_refs"] = [expected_full["evidence_ref"]]
    wire_plan["selected_evidence_bindings"] = [{"evidence_ref": expected_full["evidence_ref"]}]
    wire_plan["evidence_accounting"] = None

    # 1. Direct JSON wire schema accepts minimal {"evidence_ref": ...}
    req = replace(
        _request(),
        context_pack={
            **_request().context_pack,
            "evidence_catalog": [raw_evidence],
            "evidence_reference_revision": 1,
        },
    )
    req = replace(req, context_pack_hash=canonical_hash(req.context_pack))
    wire_schema = _plan_document_schema(req)
    compiled_schema = _compile_codex_output_schema(wire_schema)
    minimal_wire = copy.deepcopy(wire_plan)
    assert Draft202012Validator(compiled_schema).is_valid(minimal_wire)

    # 3. Direct assemble_plan_selected_evidence_bindings normalizes {operation_id, arguments} -> {operation, args}
    assembled = assemble_plan_selected_evidence_bindings(
        {"source_bindings": {"selected_evidence_bindings": [copy.deepcopy(canonical_entry)]}},
        frozen_catalog=[raw_evidence],
        quest_ref="quest_1",
    )
    assert assembled["source_bindings"]["selected_evidence_bindings"] == [expected_full]

    # 4. CodexPlanSkillAdapter.execute(req) end-to-end assembles canonical {operation, args} from minimal wire
    runner = _SequenceRunner([{"plan": copy.deepcopy(minimal_wire)}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        model_ref="test-model",
    )
    adapter_req = replace(req, runtime_binding=adapter.runtime_binding())
    res = adapter.execute(adapter_req)
    assert res.final_plan["source_bindings"]["selected_evidence_bindings"] == [expected_full]
    assert set(res.final_plan["source_bindings"]["selected_evidence_bindings"][0]["reader"]) == {"operation", "args"}


def test_patch_complete_five_field_binding_outside_catalog_verified_live_and_catalog_errors_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from meta_research.plan_stage import RecoverablePlanSkillCandidateError
    from test_public_reasoning_stage import (
        _DeterministicIdeaSkill,
        _DeterministicReasoningSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )
    from meta_research.plan_skill import _with_derived_answer_contract_hash
    from meta_research.research_content import discover_literature, read_content
    from test_public_plan_stage import _DeterministicPlanSkill, _finish_idea_stage
    from test_plan_owner_acceptance import _DoiInsteadOfSnapshotPlan, _advance_to_domain_decision

    # 1. Forged/invalid complete 5-field binding outside frozen_catalog MUST NOT skip live RG verification.
    fake_rg = SimpleNamespace(
        resolve_reasoning_historical_evidence_leaf=lambda **kw: None,
        query_plan_evidence_catalog=lambda **kw: (0, ()),
        query_plan_evidence_page=lambda **kw: ({"next_offset": None}, ()),
    )
    forged = {
        "evidence_ref": "doi:10.1234/forged-paper",
        "source_kind": "LiteratureSnapshot",
        "source_ref": "doi:10.1234/forged-paper",
        "source_binding": {"kind": "LiteratureSnapshot", "ref": "doi:10.1234/forged-paper"},
        "reader": {
            "operation": "research_memory.content.read",
            "args": {"source_ref": "doi:10.1234/forged-paper", "version_ref": "doi:10.1234/forged-paper"},
        },
    }
    with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [forged]}},
            frozen_catalog=(),
            research_graph=fake_rg,
            quest_ref="quest_1",
        )

    # 2. PlanStageWorker turns plan_evidence_catalog_invalid into RecoverablePlanSkillCandidateError (same session, no Cycle isolation).
    runtime = _reasoning_runtime(
        tmp_path / "catalog-invalid-recoverable",
        reasoning_skill=_DeterministicReasoningSkill(),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_DoiInsteadOfSnapshotPlan(),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        req = SimpleNamespace(
            context_pack={"evidence_catalog": []},
            accepted_question=SimpleNamespace(quest_ref=quest["quest_ref"]),
        )
        broken_catalog_rg = SimpleNamespace(
            query_plan_evidence_catalog=Mock(side_effect=OwnerConflict("plan_evidence_catalog_invalid")),
            query_plan_evidence_page=Mock(side_effect=OwnerConflict("plan_evidence_catalog_invalid")),
            resolve_reasoning_historical_evidence_leaf=Mock(side_effect=OwnerConflict("plan_evidence_catalog_invalid")),
        )
        monkeypatch.setattr(runtime.plan_stage, "_research_graph", broken_catalog_rg)
        with pytest.raises(RecoverablePlanSkillCandidateError, match="plan_evidence_catalog_invalid"):
            runtime.plan_stage._assemble_plan_document_evidence(
                req,
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "evidence_missing_commit"}]}},
            )
    finally:
        runtime.close()

    # 3. ResearchGraph.decide_formal_plan turns plan_evidence_catalog_invalid from verify_plan_evidence_catalog
    #    into a formal Owner rejection receipt (no Cycle isolation), and Plan recovers in the same native session.
    class _RetryUpdatingPlan(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=True)
            self.runtime = None

        def _document(self, request):
            runtime = self.runtime
            graph = runtime.owners.research_graph
            memory = runtime.owners.research_memory
            quest = request.context_pack["accepted_question_binding"]["quest_ref"]
            page = discover_literature(graph, memory, quest_ref=quest)
            reader = page["items"][0].get("deepfetch_reader") or page["items"][0]["reader"]
            rev_ref = reader["arguments"]["version_ref"]
            revision = memory.query_question_literature_revision_ref(
                question_ref=page["items"][0]["question_ref"], revision_ref=rev_ref
            )
            ref = revision["literature_snapshot_ref"]
            read = read_content(
                graph, memory, quest_ref=quest, human_collaboration=runtime.owners.human_collaboration,
                source_ref=ref, version_ref=ref,
            )
            assert read["text"]
            self.selected_evidence_bindings = [read["selected_evidence_binding"]]
            doc = super()._document(request)
            doc["coverage"][0]["evidence_uses"][0]["supported_claim"] = (
                "The source records the observation and its context."
                + (" (revised after feedback)" if request.owner_feedback else "")
            )
            doc["coverage"][0]["evidence_uses"][0]["support_boundary"] = (
                "A reported observation; no causal or experimental claim."
            )
            return _with_derived_answer_contract_hash(doc, request)

    rg_skill = _RetryUpdatingPlan()
    runtime2 = _reasoning_runtime(
        tmp_path / "rg-catalog-invalid-recoverable",
        reasoning_skill=_DeterministicReasoningSkill(),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=rg_skill,
    )
    rg_skill.runtime = runtime2
    try:
        _confirm_deepfetch_quest(runtime2)
        _finish_idea_stage(runtime2)
        for _ in range(8):
            pre_cur = runtime2.plan_stage.query_current()
            if pre_cur["plan_acceptance"]["content"]["status"] == "accepted":
                break
            assert runtime2.plan_stage.process_once()
        else:
            raise AssertionError("Plan content was not accepted before RG decision")
        original_verify = runtime2.owners.research_graph._receipt_verifier.verify_plan_evidence_catalog
        calls = {"count": 0}

        def _fail_first_catalog(**kwargs):
            if kwargs.get("selected_evidence_refs") is not None and calls["count"] == 0:
                calls["count"] += 1
                raise OwnerConflict("plan_evidence_catalog_invalid")
            return original_verify(**kwargs)

        monkeypatch.setattr(
            runtime2.owners.research_graph._receipt_verifier,
            "verify_plan_evidence_catalog",
            _fail_first_catalog,
        )
        _cur, decision, _sub = _advance_to_domain_decision(runtime2)
        assert calls["count"] == 1
        assert decision.decision == "rejected"
        assert decision.reason_code == "plan_evidence_catalog_invalid"

        # Same native session recovers on retry without Cycle isolation!
        for _ in range(12):
            cur = runtime2.plan_stage.query_current()
            if cur["stage_commit"] is not None:
                break
            assert runtime2.plan_stage.process_once()
        else:
            raise AssertionError(f"Same session did not commit after catalog rejection: {cur}")
        assert cur["plan_acceptance"]["domain"]["status"] == "accepted"
    finally:
        runtime2.close()


def test_patch_plan_prompt_and_all_five_skills_aligned_and_within_4_to_6kb(tmp_path: Path) -> None:
    from test_plan_skill_adapter import _SequenceRunner, _fake_codex, _plan, _request

    runner = _SequenceRunner([{"plan": _plan()}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        model_ref="test-model",
    )
    adapter.generate_draft(_request(runtime_binding=adapter.runtime_binding()))
    _, primary_prompt, _ = runner.calls[0]
    prompt_instructions = primary_prompt.split("AcceptedQuestionBinding=", 1)[0]
    assert "research_memory.stage_context.read" in prompt_instructions
    assert "human_interaction.read" in prompt_instructions
    assert "human_request.read" not in prompt_instructions
    assert "evidence_accounting is optional" in prompt_instructions and "null" in prompt_instructions
    assert '{"evidence_ref":' in prompt_instructions

    for rel_path in _FIVE_SKILLS:
        body = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        size = len(body.encode("utf-8"))
        assert 4096 <= size <= 6144, f"{rel_path} size={size} out of 4..6 KB"
        assert "rg_overview" in body and "六入口" in body
        assert "计数" in body or "省略" in body

    plan_md = (REPO_ROOT / "src/meta_research/skills/plan_stage/SKILL.md").read_text(encoding="utf-8")
    assert "stage_context.read" in plan_md
    assert "human_interaction.read" in plan_md
    assert "plan_candidate.json" in plan_md and "null" in plan_md

    target_md = (REPO_ROOT / "src/meta_research/skills/target-execution/SKILL.md").read_text(encoding="utf-8")
    assert "inputs/manifest.json" in target_md
    assert "outputs/analysis/research-note.md" in target_md

    from meta_research.rg_overview import build_rg_overview
    from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
    from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS

    assert "human_interaction.read" in ROOT_AGENT_COMMON_OPERATION_IDS
    assert "research_memory.stage_context.read" in ROOT_ROLE_OPERATION_DELTAS["plan"]
    assert callable(build_rg_overview)
