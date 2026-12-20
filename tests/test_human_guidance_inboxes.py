from __future__ import annotations

from dataclasses import replace

import json
import pytest

from meta_research.human_guidance import GuidanceRuntimeScope, StageGuidanceOperation
from meta_research.owners.common import OwnerConflict, canonical_hash
from test_public_human_collaboration_web import (
    _runtime as _web_runtime, _confirm_direct_quest as _web_quest, _authenticated_client,
)
from test_public_idea_stage import _DeterministicIdeaSkill, _runtime, _confirm_direct_quest


@pytest.mark.parametrize("strength", [1, 2, 3, 4, 5, None])
def test_explicit_http_submission_preserves_original_text_and_hashed_strength(tmp_path, strength):
    runtime = _web_runtime(tmp_path / "runtime")
    try:
        quest = _web_quest(runtime)["quest_ref"]
        client, headers = _authenticated_client(runtime)
        body = {"scope_ref": "quest:" + quest, "text": "  保留原文\nContinue the audit.  "}
        if strength is not None:
            body["strength"] = strength
        proposal = runtime.owners.human_collaboration.record_agent_proposal("quest:" + quest, {
            "proposal_kind": "soft_constraint", "text": body["text"],
            "assistant_understanding": "保留原文要求并继续核验。", "applies_to": ["整个 Quest"],
            "semantic_scope": {"kind": "quest", "quest_ref": quest},
            "strength": strength or 3, "preserve_conditions": [], "work_materials": None,
        }, "reviewed-guidance")
        body.update(proposal_ref=proposal["proposal_ref"], expected_proposal_hash=proposal["proposal_hash"])
        headers["Idempotency-Key"] = "submit-one"
        response = client.post("/api/v1/human-collaboration/guidance", json=body, headers=headers)
        assert response.status_code == 201, response.text
        accepted = response.json()
        assert "work_materials" not in accepted["guidance"]
        assert accepted["guidance"] == {
            k: v for k, v in proposal["proposal"].items() if k != "work_materials"
        }
        binding, = runtime.owners.human_collaboration.query_active_guidance_bindings("quest:" + quest)
        assert binding["guidance_hash"] == canonical_hash(accepted["guidance"])
        assert client.post("/api/v1/human-collaboration/guidance", json=body, headers=headers).json() == accepted
        conflict = client.post("/api/v1/human-collaboration/guidance",
            json={**body, "text": "Changed"}, headers=headers)
        assert conflict.status_code == 409
        projected, = runtime.owners.human_collaboration.query_collaboration_projection(("quest:" + quest,))["soft_constraints"]
        assert projected["strength"] == (strength or 3)
        assert projected["deliveries"] == []
        client.close()
    finally:
        runtime.close()


@pytest.mark.parametrize("strength", [True, False, 0, 6, 3.0, "3", None])
def test_http_rejects_malformed_strengths(tmp_path, strength):
    runtime = _web_runtime(tmp_path / "runtime")
    try:
        quest = _web_quest(runtime)["quest_ref"]
        client, headers = _authenticated_client(runtime)
        headers["Idempotency-Key"] = "invalid-strength"
        response = client.post("/api/v1/human-collaboration/guidance",
            json={"scope_ref": "quest:" + quest, "text": "Keep the audit", "strength": strength}, headers=headers)
        assert response.status_code == 422
        response = client.post("/api/v1/human-collaboration/guidance",
            json={"scope_ref": "quest:" + quest, "text": " \n\t "}, headers=headers)
        assert response.status_code == 409
        client.close()
    finally:
        runtime.close()


class _InboxIdea(_DeterministicIdeaSkill):
    def __init__(self, on_primary, on_local):
        super().__init__()
        self.on_primary = on_primary
        self.on_local = on_local

    def operation(self, request, name):
        scope = GuidanceRuntimeScope("idea", request.run_ref, request.attempt_ref,
            request.root_session_ref, request.fence_ref, canonical_hash(request.runtime_binding.as_dict()))
        return StageGuidanceOperation(scope, request.job_ref, name)

    def generate_draft(self, request):
        self.on_primary(self.runtime.owners.human_collaboration, self.operation(request, "primary"))
        return super().generate_draft(request)

    def finalize_draft(self, request, draft):
        self.on_local(self.runtime.owners.human_collaboration, self.operation(request, "primary"))
        return super().finalize_draft(request, draft)


class _RevisingInboxIdea(_InboxIdea):
    """A rejected local candidate causes a real new primary in the same Root."""

    def __init__(self, on_primary, on_revision):
        super().__init__(on_primary, lambda *_: None)
        self.on_revision = on_revision
        self.first_request = None
        self.rejected = False

    def generate_draft(self, request):
        if self.first_request is None:
            self.first_request = request
            callback = self.on_primary
        else:
            assert request.owner_feedback
            assert request.root_session_ref == self.first_request.root_session_ref
            assert request.attempt_ref != self.first_request.attempt_ref
            callback = self.on_revision
        callback(self.runtime.owners.human_collaboration, self.operation(request, "primary"))
        return _DeterministicIdeaSkill.generate_draft(self, request)

    def finalize_draft(self, request, draft):
        result = super().finalize_draft(request, draft)
        if not self.rejected:
            self.rejected = True
            return replace(result, final_outcome={**result.final_outcome, "question_ref": "wrong-question"})
        return result


def _run_idea(tmp_path, provider):
    runtime = _runtime(tmp_path / "runtime", provider)
    provider.runtime = runtime
    quest = _confirm_direct_quest(runtime)["quest_ref"]
    return runtime, quest


def _finish(runtime):
    for _ in range(12):
        if runtime.idea_stage.query_current()["stage_commit"] is not None:
            return
        assert runtime.idea_stage.process_once(), runtime.idea_stage.transient_error
    raise AssertionError("Idea Stage did not reach its accepted StageCommit")


def test_empty_first_cut_survives_late_submit_and_new_operation_receives_it(tmp_path):
    observed = {}
    def primary(hc, operation):
        cut = hc.freeze_operation_guidance(operation)
        assert cut.deliveries == ()
        observed["empty"] = cut.binding.snapshot_ref
        hc.submit_human_guidance(quest_ref=cut.binding.quest_ref, original_text="Inspect device drift.", idempotency_key="late")
        recovered = hc.freeze_operation_guidance(operation)
        assert recovered.binding.snapshot_ref == observed["empty"]
        assert recovered.deliveries == ()
        with pytest.raises(OwnerConflict, match="guidance_provider_unit_unbound"):
            hc.freeze_operation_guidance(replace(operation, job_ref="foreign-job"))
    def revision(hc, operation):
        cut = hc.freeze_operation_guidance(operation)
        delivery, = cut.deliveries
        assert delivery.needs_treatment is True
        read = hc.read_operation_guidance(scope=operation.scope, binding=cut.binding,
            delivery_ref=delivery.delivery_ref, effect_id="read")
        assert json.loads(read["text"])["text"] == "Inspect device drift."
        assert read["strength"] == 3
        observed["revision"] = cut.binding.snapshot_ref
    provider = _RevisingInboxIdea(primary, revision)
    runtime, _ = _run_idea(tmp_path, provider)
    try:
        _finish(runtime)
        assert observed["revision"] != observed["empty"]
    finally:
        runtime.close()


def test_feedback_without_mechanical_read_preserves_replay_and_continuing_constraints(tmp_path):
    observed = {}
    def primary(hc, operation):
        cut = hc.freeze_operation_guidance(operation)
        delivery, = cut.deliveries
        command = dict(scope=operation.scope, binding=cut.binding, delivery_ref=delivery.delivery_ref,
            effect_id="decision", understanding="The audit must isolate drift.",
            changes="Compare each device separately.", continuing_work="Continue morphology checks.",
            reasons="Device mixing hides failures.", disposition="applied")
        receipt = hc.feedback_operation_guidance(**command)
        assert receipt["changes"] == "Compare each device separately."
        projection, = hc.query_guidance_deliveries(
            receipt["guide_ref"]["constraint_ref"])
        assert projection["read_at"] is None
        page = hc.read_operation_guidance(scope=operation.scope, binding=cut.binding,
            delivery_ref=delivery.delivery_ref, effect_id="page", limit=8)
        assert page["full_read"] is False
        assert hc.feedback_operation_guidance(**command) == receipt
        read = hc.read_operation_guidance(scope=operation.scope, binding=cut.binding,
            delivery_ref=delivery.delivery_ref, effect_id="full")
        assert json.loads(read["text"])["text"] == "Audit each device."
        assert read["full_read"] is True
        assert hc.read_operation_guidance(scope=operation.scope, binding=cut.binding,
            delivery_ref=delivery.delivery_ref, effect_id="full", reconcile=True) == read
        with pytest.raises(OwnerConflict, match="guidance_effect_conflict"):
            hc.read_operation_guidance(scope=operation.scope, binding=cut.binding,
                delivery_ref=delivery.delivery_ref, effect_id="full", limit=12)
        assert hc.feedback_operation_guidance(**command) == receipt
        assert hc.feedback_operation_guidance(**command, reconcile=True) == receipt
        with pytest.raises(OwnerConflict, match="guidance_effect_conflict"):
            hc.feedback_operation_guidance(**{**command, "changes": "Changed"})
        with pytest.raises(OwnerConflict, match="guidance_already_treated"):
            hc.feedback_operation_guidance(**{**command, "effect_id": "another"})
        observed["receipt"] = receipt
    def revision(hc, operation):
        cut = hc.freeze_operation_guidance(operation)
        delivery, = cut.deliveries
        assert delivery.needs_treatment is False
        page = hc.read_operation_guidance(scope=operation.scope, binding=cut.binding)
        assert page["deliveries"][0]["prior_treatment"]["disposition"] == observed["receipt"]["disposition"]
        assert page["deliveries"][0]["prior_treatment"]["guide_ref"] == {
            "constraint_ref": observed["receipt"]["guide_ref"]["constraint_ref"],
            "revision": observed["receipt"]["guide_ref"]["revision"],
        }
        assert page["deliveries"][0]["strength"] == 4
        observed["continuing"] = page
    provider = _RevisingInboxIdea(primary, revision)
    runtime, quest = _run_idea(tmp_path, provider)
    try:
        guide = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest, original_text="Audit each device.", strength=4, idempotency_key="audit")
        _finish(runtime)
        assert observed["continuing"]["summary_only"] is True
        projection = runtime.owners.human_collaboration.query_guidance_deliveries(guide["constraint_ref"])
        assert len(projection) == 2
        assert projection[0]["received_at"] is not None
        assert projection[0]["read_at"] is not None
        assert projection[1]["needs_treatment"] is False
        assert projection[1]["read_at"] is None
    finally:
        runtime.close()
