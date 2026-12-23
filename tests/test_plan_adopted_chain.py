"""Real Owners retain a complete adopted set across an unarranged-gap handoff."""
import meta_research.evidence_resolution as evidence_resolution
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.research_content import read_content
from test_public_plan_stage import (
    _runtime, _confirm_direct_quest, _finish_idea_stage,
    _DeterministicIdeaSkill, _DeterministicPlanSkill,
)
from test_plan_generic_sources import _finish_plan_and_skipped_bundle


class _UnarrangedPlan(_DeterministicPlanSkill):
    def __init__(self):
        super().__init__(no_gap=False)
        self.selected_refs = []

    def _document(self, request):
        document = super()._document(request)
        document["work_briefs"] = []
        document["bundle_disposition"] = "no_new_work_required"
        document["obligations"][0]["evidence_uses"] = [
            {
                "evidence_ref": ref,
                "claim": f"Candidate method material {idx} informs scope without settling comparison.",
            }
            for idx, ref in enumerate(self.selected_refs)
        ]
        document["obligations"][0]["gap_reason"] = (
            "The materials establish possible methods, but this Cycle lacks the necessary "
            "data for the comparison. Its conclusion remains open; a later Cycle must "
            "obtain the data before scheduling that work."
        )
        return document


def test_complete_adoption_survives_skipped_bundle_without_source_readmission(tmp_path, monkeypatch):
    calls = []
    original_resolve = evidence_resolution.resolve_quest_evidence_ref

    def counted(quest_ref, ref, **kwargs):
        calls.append((quest_ref, ref))
        return original_resolve(quest_ref, ref, **kwargs)

    monkeypatch.setattr(evidence_resolution, "resolve_quest_evidence_ref", counted)
    plan = _UnarrangedPlan()
    runtime = _runtime(tmp_path / "unarranged", idea_skill=_DeterministicIdeaSkill(), plan_skill=plan)
    try:
        quest = _confirm_direct_quest(runtime)
        memory, graph = runtime.owners.research_memory, runtime.owners.research_graph
        for index in range(33):
            asset = memory.submit_asset_intake(AssetIntakeRequest(
                source_kind="text", custody_mode="managed", display_name=f"method-{index}",
                content=f"Candidate method {index}; evaluation remains unperformed.\n".encode()),
                idempotency_key=f"material-{index}").asset
            graph.accept_asset_role(binding=asset.as_binding(), role="quest_source_material",
                quest_ref=quest["quest_ref"], idempotency_key=f"role-{index}")
            read_res = read_content(graph, memory, quest_ref=quest["quest_ref"],
                source_ref=asset.version_ref, version_ref=asset.version_ref)
            assert read_res["version_ref"] == asset.version_ref
            plan.selected_refs.append(asset.version_ref)
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        # Source refs are resolved during Plan assembly/acceptance only.
        admission_count = len(calls)
        assert admission_count >= 33
        assert {ref for _q, ref in calls} == set(plan.selected_refs)
        request = runtime.owners.advancement_engine.query_bundle_stage_request(quest["cycle_ref"])
        selected_bindings = request.accepted_formal_plan.plan_document["selected_evidence_bindings"]
        assert [b["canonical_ref"] for b in selected_bindings] == plan.selected_refs
        assert request.accepted_formal_plan.plan_document["gap_set"] == ["rare-morphology-comparison"]
        assert runtime.bundle_stage.query_current()["stage_commit"]["disposition"] == "skipped"
        submission = runtime.plan_stage.query_current()["run"]["submission_ref"]
        assert memory.query_plan_document(submission).plan_document == request.accepted_formal_plan.plan_document
        assert graph.query_formal_plan_decision(submission).decision == "accepted"
        # Reasoning request creation consumes the same FormalPlan without source re-admission.
        runtime.reasoning_stage.process_once()
        reasoning = runtime.owners.advancement_engine.query_reasoning_stage_request(quest["cycle_ref"])
        assert reasoning is not None
        downstream = reasoning.context_pack["plan_evidence_input"]
        assert downstream["formal_plan_binding"] == request.accepted_formal_plan.as_dict()
        assert len(downstream["evidence_reuse_closure"]) == 33
        assert len(calls) == admission_count
    finally:
        runtime.close()
