"""Focused regression coverage for Phase B Slice 2 Batch 2-3 (AD2 & T8)."""
from __future__ import annotations

import base64
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import meta_research.companion as companion
from meta_research.composition import build_production_runtime
from meta_research.creation_basis import FirstQuestionSynthesisResult
from meta_research.creation_inputs import CreationAnchor, material_snapshot
from meta_research.human_interaction_operations import human_interaction_operations
import meta_research.human_upload_content as human_upload_content
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.paths import prepare_data_root
from meta_research.quest_drafting import (
    HostComputeDevice,
    HostComputeSnapshot,
    IntentTurnRequest,
    IntentTurnResult,
)
from meta_research.quest_goal import (
    EvolutionDecision,
    ResearchRoot,
    WorkDecision,
    WorkHandle,
)
from meta_research.research_content import discover_authorized_quests
from meta_research.research_overview import ResearchOverviewReader
from meta_research.rg_overview import build_rg_overview
from meta_research.root_capabilities import root_operation_catalog
from meta_research.runtime_status import RuntimeStatusReader
from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS, SemanticMcpError
from meta_research.web import create_app
from meta_research.work_material_contract import (
    CREATION_MATERIAL_OPERATION_IDS,
    WORK_MATERIAL_OPERATION_IDS,
)

from creation_provider_support import synthesis_result
from test_human_guidance_inboxes import _InboxIdea
from test_public_idea_stage import _confirm_direct_quest as _idea_confirm_quest, _runtime as _idea_runtime
from test_public_manual_question_lifecycle import DeterministicManualDeepFetchProvider
from test_public_quest_completion import (
    _CandidateCompletionReasoningSkill,
    _DeterministicDraftingAdapter as _CompletionDraftingAdapter,
    _DeterministicProbe as _CompletionProbe,
    _NoViableIdeaSkill,
    _accepted_candidate,
    _finish_reasoning_stage,
)


class _DraftingProvider:
    def synthesize_first_question(self, request) -> FirstQuestionSynthesisResult:
        return synthesis_result(
            request,
            content={
                "title": "Bounded first question",
                "unknown_statement": "Which evidence gap decides feasibility?",
                "answer_shape": "Direct comparative evidence table.",
                "applicability_scope": "Active Quest",
                "background_context": "Initial setup",
                "requirements_constraints": "Keep provenance intact",
            },
            adapter_kind="codex_companion_root",
            companion_native_session_ref=request.companion_native_session_ref or "native_ad2_companion",
        )

    def reply(self, request) -> IntentTurnResult:
        if getattr(request, "creation_context_kind", None) == "manual_question_creation":
            if "plain-advice-only" in str(request.message or "") or "plain-advice-only" in json.dumps(request.draft):
                return IntentTurnResult(
                    reply="Suggest narrowing the hypothesis rather than returning JSON.",
                    native_session_ref=request.native_session_ref or "native_ad2_manual",
                    adapter_kind="codex_companion_root",
                )
            if "rewrite-draft-b" in str(request.message or ""):
                return IntentTurnResult(
                    reply=json.dumps({
                        "proposal": {
                            "title": "Rewritten draft B",
                            "unknown_statement": "Does rewriting produce updated draft B?",
                            "answer_shape": "Direct structured research proposal B.",
                            "applicability_scope": "Active Quest",
                            "background_context": "Rewritten via AI draft turn.",
                            "requirements_constraints": "Keep saved draft A separate until confirmed.",
                        }
                    }),
                    native_session_ref=request.native_session_ref or "native_ad2_manual",
                    adapter_kind="codex_companion_root",
                )
            return IntentTurnResult(
                reply=json.dumps({
                    "proposal": {
                        "title": "AI drafted manual question",
                        "unknown_statement": "Does unified AI drafting produce 6 fields?",
                        "answer_shape": "Direct structured research proposal.",
                        "applicability_scope": "Active Quest",
                        "background_context": "Synthesized asynchronously via 202.",
                        "requirements_constraints": "Preserve existing Quest Goal.",
                    }
                }),
                native_session_ref=request.native_session_ref or "native_ad2_manual",
                adapter_kind="codex_companion_root",
            )
        return IntentTurnResult(
            reply=f"Companion noted: {request.message}",
            native_session_ref=request.native_session_ref or "native_ad2_companion",
            adapter_kind="codex_companion_root",
        )

    def draft_manual_proposal(self, request) -> dict[str, object]:
        return {
            "content": {
                "title": "AI drafted manual question",
                "unknown_statement": "Does unified AI drafting produce 6 fields?",
                "answer_shape": "Direct structured research proposal.",
                "applicability_scope": "Active Quest",
                "background_context": "Synthesized asynchronously via 202.",
                "requirements_constraints": "Preserve existing Quest Goal.",
            },
            "native_session_ref": getattr(request, "native_session_ref", None) or "native_manual_draft",
            "adapter_kind": "codex_companion_root",
        }


class _HostProbe:
    def observe(self) -> HostComputeSnapshot:
        return HostComputeSnapshot(
            status="ready",
            observed_at=1720000100.0,
            devices=(
                HostComputeDevice(
                    uuid="GPU-ad2-test",
                    name="AD2 Test GPU",
                    memory_total_mib=81920,
                ),
            ),
            adapter_kind="deterministic_ad2_test",
        )


def _authenticated_client(runtime) -> tuple[TestClient, dict[str, str]]:
    base_url = "http://testserver"
    client = TestClient(
        create_app(runtime, base_url=base_url, control_key="control-secret"),
        base_url=base_url,
    )
    bootstrap = runtime.authentication.issue_bootstrap_token()
    response = client.post(
        "/auth/bootstrap",
        headers={"Origin": base_url},
        json={"token": bootstrap},
    )
    assert response.status_code == 200, response.text
    return client, {
        "Origin": base_url,
        "X-CSRF-Token": response.json()["csrf_token"],
    }


def _confirm_direct_quest_without_preview(
    client: TestClient,
    auth_headers: dict[str, str],
    runtime,
    *,
    prefix: str,
) -> dict[str, object]:
    opened = client.post(
        "/api/v1/quest-initializations",
        headers={**auth_headers, "Idempotency-Key": f"{prefix}-open"},
        json={},
    )
    assert opened.status_code == 201, opened.text
    init_id = opened.json()["initialization_id"]
    probed = client.post(
        f"/api/v1/quest-initializations/{init_id}/compute-probe",
        headers={**auth_headers, "Idempotency-Key": f"{prefix}-probe"},
        json={"selected_device_uuids": ["GPU-ad2-test"]},
    )
    assert probed.status_code == 200, probed.text
    probed_body = probed.json()
    draft = dict(probed_body["quest_draft"]["value"])
    draft.update(
        {
            "goal": "Validate unified Batch 2-3 AD2 workflows.",
            "completion_criteria": "Verify every contract invariant.",
            "time_budget": "7d",
            "route": "direct",
            "literature": {
                "mode": "oa_only",
                "library_entry_url": "",
                "scope_exclusions": "",
                "accepted_material_bindings": [],
            },
            "background_and_initial_direction": "Direct verification.",
        }
    )
    revised = client.put(
        f"/api/v1/quest-initializations/{init_id}/draft",
        headers={**auth_headers, "Idempotency-Key": f"{prefix}-draft"},
        json={
            "draft": draft,
            "expected_draft_hash": probed_body["quest_draft"]["hash"],
            "expected_draft_revision": probed_body["quest_draft"]["revision"],
        },
    )
    assert revised.status_code == 200, revised.text
    revised_body = revised.json()
    started = client.post(
        f"/api/v1/quest-initializations/{init_id}/proposal-generations",
        headers={**auth_headers, "Idempotency-Key": f"{prefix}-proposal"},
        json={
            "expected_draft_hash": revised_body["quest_draft"]["hash"],
            "expected_draft_revision": revised_body["quest_draft"]["revision"],
        },
    )
    assert started.status_code == 202, started.text
    assert runtime.owners.human_collaboration.process_drafting_once()
    proposed = client.get(f"/api/v1/quest-initializations/{init_id}").json()
    # Direct confirm without prior preview_ref / preview_hash handshake (AD2-3).
    confirmed = client.post(
        f"/api/v1/quest-initializations/{init_id}/confirmation",
        headers={**auth_headers, "Idempotency-Key": f"{prefix}-confirm"},
        json={
            "quest_draft_revision": proposed["quest_draft"]["revision"],
            "quest_draft_hash": proposed["quest_draft"]["hash"],
            "proposal_ref": proposed["proposal"]["ref"],
            "proposal_hash": proposed["proposal"]["hash"],
        },
    )
    assert confirmed.status_code == 202, confirmed.text
    for _ in range(8):
        view = client.get(f"/api/v1/quest-initializations/{init_id}").json()
        if view["status"] == "completed":
            return view
        assert runtime.owners.human_collaboration.reconcile_once()
    raise AssertionError("Quest initialization did not complete")


def _human_interaction_op(runtime, quest_ref: str):
    class _Scope:
        def verify_root_agent_runtime_scope(self, **_kwargs):
            return {"quest_ref": quest_ref}

    runtime.owners.agent_runtime.verify_root_agent_runtime_scope = _Scope().verify_root_agent_runtime_scope
    runtime.root_workspaces.receiving_locations = lambda _ctx: ()
    runtime.root_workspaces.bind_runtime = lambda _ctx: SimpleNamespace(
        location=SimpleNamespace(quest_ref=quest_ref)
    )
    op, = human_interaction_operations(
        agent_runtime=_Scope(),
        human_collaboration=runtime.owners.human_collaboration,
    )
    ctx = SimpleNamespace(
        quest_ref=quest_ref,
        caller_kind="root_agent",
        root_kind="companion",
        run_ref="run-ad2",
        attempt_ref="attempt-ad2",
        root_session_ref="root-ad2",
        fence_ref="fence-ad2",
        capability_binding_hash="binding-ad2",
        operation_id="human_interaction.read",
        phase="primary",
    )
    return op, ctx


def test_ad2_1_unified_direct_guidance_browser_upload_and_cuts_legacy_inputs(
    tmp_path: Path,
) -> None:
    provider = _DraftingProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "ad2-1"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
        host_compute_probe=_HostProbe(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        completed = _confirm_direct_quest_without_preview(
            client, auth_headers, runtime, prefix="ad2-1"
        )
        quest_ref = str(completed["quest_ref"])

        # Legacy /api/v1/research-inputs routes are removed.
        assert (
            client.post(
                "/api/v1/research-inputs",
                headers={**auth_headers, "Idempotency-Key": "legacy-post"},
                json={"quest_ref": quest_ref, "text": "legacy note"},
            ).status_code
            in (404, 405)
        )
        assert client.get("/api/v1/research-inputs/legacy-ref").status_code in (404, 405)

        upload_payload = base64.b64encode(
            b"Browser uploaded guidance evidence.\nLine 2."
        ).decode("ascii")
        body = {
            "scope_ref": f"quest:{quest_ref}",
            "text": "Please prioritize the uploaded ablation sheet.",
            "strength": 4,
            "semantic_scope": {"kind": "quest", "quest_ref": quest_ref},
            "work_materials": {
                "receiver": {"kind": "quest", "quest_ref": quest_ref},
                "selections": [],
                "uploads": [
                    {
                        "relative_path": "ablation-notes.txt",
                        "media_type": "text/plain",
                        "content_base64": upload_payload,
                    }
                ],
                "description": "Uploaded beside chat input.",
            },
        }
        submitted = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "ad2-1-direct-upload"},
            json=body,
        )
        assert submitted.status_code == 201, submitted.text
        payload = submitted.json()
        assert payload["guidance"]["text"] == body["text"]
        assert payload["guidance"]["semantic_scope"] == {"kind": "quest", "quest_ref": quest_ref}
        assert len(payload["work_materials"]) == 1
        ref_item = payload["work_materials"][0]["references"][0]
        material_ref = str(ref_item["reference_ref"])
        assert payload["work_materials"][0]["receiver"] == {"kind": "quest", "quest_ref": quest_ref}
        assert ref_item["source"]["kind"] == "file"

        # Verify upload is persisted under <data_root>/quests/<quest_ref>/uploaded-materials/
        persisted_path = Path(ref_item["source"]["absolute_path"])
        assert persisted_path.is_file()
        expected_parent = runtime.data_root.root / "quests" / quest_ref / "uploaded-materials"
        assert persisted_path.resolve().is_relative_to(expected_parent.resolve())

        # Replay returns the exact same payload.
        replayed = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "ad2-1-direct-upload"},
            json=body,
        )
        assert replayed.status_code == 201, replayed.text
        assert replayed.json() == payload

        # HumanInteractionOperations replaces entry_kind="inputs" with "materials" and
        # removes second soft_constraint upload reader.
        assert not hasattr(human_upload_content, "_guidance_uploads")
        op, ctx = _human_interaction_op(runtime, quest_ref)
        materials_page = op.handler(ctx, {"entry_kind": "materials"})
        assert any(item["reference_ref"] == "M1" for item in materials_page["items"])
        material_read = op.handler(ctx, {"entry_kind": "materials", "reference_ref": "M1"})
        assert material_read["reference_ref"] == "M1"
        with pytest.raises(SemanticMcpError) as cross_quest_err:
            op.handler(
                ctx,
                {"entry_kind": "materials", "source_quest_ref": f"{quest_ref}-other"},
            )
        assert "quest" in str(cross_quest_err.value.code)

        # Preserve the 4 active formal guidance readers on HumanCollaboration.
        guidance_page = runtime.owners.human_collaboration.query_research_guidance(
            quest_ref=quest_ref
        )
        assert len(guidance_page["items"]) >= 1
        first_item = guidance_page["items"][0]
        read_detail = runtime.owners.human_collaboration.read_research_guidance(
            first_item["constraint_ref"],
            quest_ref=quest_ref,
            version_ref=first_item["content_reader"]["arguments"]["version_ref"],
        )
        assert read_detail["guidance"]["text"] == body["text"]
    finally:
        client.close()
        runtime.close()


def test_ad2_visible_to_agents_filtering_and_a4_guidance_paging_redline(
    tmp_path: Path,
) -> None:
    guidance_text = "Keep comparing protocol A vs protocol B across all metrics.\nSecond detailed paragraph."
    a4_pages: list[str] = []

    def _on_primary(hc, operation):
        cut = hc.freeze_operation_guidance(operation)
        delivery, = cut.deliveries
        page = hc.read_operation_guidance(
            scope=operation.scope,
            binding=cut.binding,
            delivery_ref=delivery.delivery_ref,
            effect_id="a4-page-0",
            offset=0,
            limit=4096,
        )
        assert page["full_read"] is True
        a4_pages.append(page["text"])

    idea_provider = _InboxIdea(_on_primary, lambda *_: None)
    runtime = _idea_runtime(tmp_path / "ad2-visibility", idea_provider)
    idea_provider.runtime = runtime
    client, auth_headers = _authenticated_client(runtime)
    try:
        completed = _idea_confirm_quest(runtime)
        quest_ref = str(completed["quest_ref"])

        raw_b64 = base64.b64encode(b"Sensitive reagent table").decode("ascii")
        created = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "vis-guide-1"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": guidance_text,
                "strength": 5,
                "work_materials": {
                    "receiver": {"kind": "quest", "quest_ref": quest_ref},
                    "selections": [],
                    "uploads": [
                        {
                            "relative_path": "reagent.txt",
                            "media_type": "text/plain",
                            "content_base64": raw_b64,
                        }
                    ],
                    "description": "Reagent notes",
                },
            },
        )
        assert created.status_code == 201, created.text
        reference_ref = str(created.json()["work_materials"][0]["references"][0]["reference_ref"])

        # Hide from agents via PATCH endpoint.
        hidden = client.patch(
            f"/api/v1/work-materials/{reference_ref}/visibility",
            headers={**auth_headers, "Idempotency-Key": "vis-hide"},
            json={"visible_to_agents": False},
        )
        assert hidden.status_code == 200, hidden.text
        assert hidden.json()["visible_to_agents"] is False

        # Human browser side still sees it (context is None).
        human_get = client.get(f"/api/v1/work-materials/{reference_ref}")
        assert human_get.status_code == 200, human_get.text
        assert human_get.json()["visible_to_agents"] is False
        human_items = runtime.owners.human_collaboration.query_quest_work_materials(quest_ref)
        assert any(item["reference_ref"] == reference_ref for item in human_items)

        # Agent entry layers filter/block hidden material.
        op, ctx = _human_interaction_op(runtime, quest_ref)
        agent_list = op.handler(ctx, {"entry_kind": "materials"})
        assert not any(item["reference_ref"] in {reference_ref, "M1"} for item in agent_list["items"])

        with pytest.raises(SemanticMcpError) as read_err:
            op.handler(ctx, {"entry_kind": "materials", "reference_ref": "M1"})
        assert read_err.value.code == "material_not_visible"

        with pytest.raises(OwnerConflict) as auth_err:
            runtime.owners.human_collaboration._authorize_material(hidden.json(), ctx)
        assert auth_err.value.code == "material_not_visible"

        # creation_inputs.material_snapshot and rg_overview filter hidden material.
        class _StubHuman:
            def query_work_materials(self, *_args):
                return [{"references": [hidden.json()]}]

        snap = material_snapshot(
            _StubHuman(),
            CreationAnchor("quest_initialization", "init_vis", None, 1, "0" * 64),
        )
        assert snap.references == ()
        with runtime._database.read() as connection:
            rg_ov = build_rg_overview(connection, quest_ref=quest_ref)
        assert not any(
            item.get("ref") == "M1" or item.get("reference_ref") in {reference_ref, "M1"}
            for item in rg_ov.get("materials", {}).get("items", [])
        )

        # A4 Red Line: running Idea reads historical hc_guidance_read_pages / full_read cleanly
        # even while the attached work_material is hidden from agents!
        for _ in range(6):
            if a4_pages:
                break
            runtime.idea_stage.process_once()
        assert a4_pages
        assert guidance_text.split("\n")[0] in a4_pages[0]

        # Restore visibility -> agent entry layers see it again.
        shown = client.patch(
            f"/api/v1/work-materials/{reference_ref}/visibility",
            headers={**auth_headers, "Idempotency-Key": "vis-show"},
            json={"visible_to_agents": True},
        )
        assert shown.status_code == 200, shown.text
        assert shown.json()["visible_to_agents"] is True
        restored_list = op.handler(ctx, {"entry_kind": "materials"})
        assert any(item["reference_ref"] == "M1" for item in restored_list["items"])

        # R3-R1-P2-4: Auto-detecting a mounted directory records no spurious material_file_required failure.
        mount_dir = tmp_path / "mounted-dir"
        mount_dir.mkdir(parents=True, exist_ok=True)
        (mount_dir / "protocol.txt").write_text("Directory entry content.", encoding="utf-8")
        dir_sel = runtime.root_workspaces.server_files.inspect(str(mount_dir))
        dir_guide = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "vis-dir-guide"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Inspect mounted directory without spurious failure logs.",
                "strength": 3,
                "work_materials": {
                    "receiver": {"kind": "quest", "quest_ref": quest_ref},
                    "selections": [dir_sel],
                    "uploads": [],
                    "description": "Mounted directory reference",
                },
            },
        )
        assert dir_guide.status_code == 201, dir_guide.text
        dir_ref = str(dir_guide.json()["work_materials"][0]["references"][0]["reference_ref"])
        op2, ctx2 = _human_interaction_op(runtime, quest_ref)
        listed_dir = op2.handler(ctx2, {"entry_kind": "materials", "reference_ref": dir_ref})
        assert any(entry.get("path") == "protocol.txt" for entry in listed_dir.get("entries", []))
        with runtime._database.read() as connection:
            access_rows = connection.execute(
                text("SELECT result_json FROM hc_work_material_accesses WHERE reference_ref = :ref"),
                {"ref": dir_ref},
            ).all()
        assert access_rows
        assert all('"error":"material_file_required"' not in r.result_json for r in access_rows)
    finally:
        client.close()
        runtime.close()


def test_ad2_2_to_ad2_5_companion_surface_fresh_goals_and_streamlined_creation(
    tmp_path: Path,
) -> None:
    # Deleted modules raise ImportError.
    with pytest.raises(ImportError):
        importlib.import_module("meta_research.protected_creation_runtime")
    with pytest.raises(ImportError):
        importlib.import_module("meta_research.initialization_materials")

    # Reconcile tool cut over from materials.copy.reconcile to effects.reconcile.
    assert "effects.reconcile" in companion._CREATION_DIRECT_MCP_SHAPES
    assert not any("materials.copy.reconcile" in op for op in WORK_MATERIAL_OPERATION_IDS)
    assert not any("materials.copy.reconcile" in op for op in CREATION_MATERIAL_OPERATION_IDS)

    # Companion operation surface removes stage_context.read & assets.current, preserves creation_basis.read.
    companion_ops = set(root_operation_catalog("companion", common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS))
    assert "research_memory.creation_basis.read" in companion_ops
    assert "research_memory.stage_context.read" not in companion_ops
    assert "research_memory.assets.current" not in companion_ops

    provider = _DraftingProvider()
    deepfetch_provider = DeterministicManualDeepFetchProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "ad2-creation"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
        deepfetch_provider=deepfetch_provider,
        host_compute_probe=_HostProbe(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        completed = _confirm_direct_quest_without_preview(
            client, auth_headers, runtime, prefix="ad2-3"
        )
        quest_ref = str(completed["quest_ref"])
        root_question_ref = str(completed["question_ref"])

        # Open manual creation -> check quest_goal & AI draft 202 & single-tx 6-field confirm.
        opened = client.post(
            "/api/v1/manual-question-creations",
            headers={**auth_headers, "Idempotency-Key": "manual-open"},
            json={"quest_ref": quest_ref, "parent_question_ref": root_question_ref},
        )
        assert opened.status_code == 201, opened.text
        context_ref = str(opened.json()["context_ref"])
        assert opened.json()["quest_goal"]["goal"] == "Validate unified Batch 2-3 AD2 workflows."

        ai_draft = client.post(
            f"/api/v1/manual-question-creations/{context_ref}/ai-draft",
            headers={**auth_headers, "Idempotency-Key": "manual-ai-draft"},
            json={
                "fields": {"title": "Partial idea", "unknown_statement": ""},
                "intent": "Fill out clean structured proposal",
                "use_deepfetch": False,
            },
        )
        assert ai_draft.status_code == 202, ai_draft.text
        assert runtime.owners.human_collaboration.process_drafting_once()
        after_ai = client.get(f"/api/v1/manual-question-creations/{context_ref}").json()
        assert after_ai["suggested_proposal"] is not None

        six_fields = {
            "title": "Single-tx manual question",
            "unknown_statement": "Does the unified flow commit atomically?",
            "answer_shape": "Accepted RG Question with provenance.",
            "applicability_scope": "Active Quest",
            "background_context": "Direct 6-field confirmation.",
            "requirements_constraints": "Zero separate preview or seed clicks.",
        }
        confirmed = client.post(
            f"/api/v1/manual-question-creations/{context_ref}/proposal-confirmation",
            headers={**auth_headers, "Idempotency-Key": "manual-single-tx-confirm"},
            json={
                "proposal_ref": None,
                "proposal_hash": None,
                "content": six_fields,
                "intent": "human direct confirmation",
            },
        )
        assert confirmed.status_code == 202, confirmed.text
        assert confirmed.json()["proposal"]["content"] == six_fields
        for _ in range(8):
            manual_view = client.get(f"/api/v1/manual-question-creations/{context_ref}").json()
            if manual_view["status"] == "completed":
                break
            assert runtime.owners.human_collaboration.reconcile_once()
        else:
            raise AssertionError("Manual question creation did not complete")
        # Saved proposal A must not shadow a newer completed AI rewrite B in suggested_proposal.
        opened3 = client.post(
            "/api/v1/manual-question-creations",
            headers={**auth_headers, "Idempotency-Key": "manual-open-rewrite"},
            json={"quest_ref": quest_ref, "parent_question_ref": root_question_ref},
        )
        assert opened3.status_code == 201, opened3.text
        context_ref3 = str(opened3.json()["context_ref"])
        seeded3 = client.post(
            f"/api/v1/manual-question-creations/{context_ref3}/seed-confirmation",
            headers={**auth_headers, "Idempotency-Key": "manual-seed-rewrite"},
            json={
                "seed": {
                    "intent": "Seed before saving A and rewriting B",
                    "fields": six_fields,
                    "accepted_material_bindings": [],
                    "deepfetch_preference": "skip",
                }
            },
        )
        assert seeded3.status_code == 201, seeded3.text
        waived3 = client.post(
            f"/api/v1/manual-question-creations/{context_ref3}/deepfetch-waiver",
            headers={**auth_headers, "Idempotency-Key": "manual-waive-rewrite"},
            json={
                "expected_seed_ref": seeded3.json()["seed"]["ref"],
                "expected_seed_hash": seeded3.json()["seed"]["hash"],
            },
        )
        assert waived3.status_code in {201, 202}, waived3.text
        ready3 = client.get(f"/api/v1/manual-question-creations/{context_ref3}").json()
        draft_a = {**six_fields, "title": "Saved draft A"}
        saved3 = client.put(
            f"/api/v1/manual-question-creations/{context_ref3}/proposal",
            headers={**auth_headers, "Idempotency-Key": "manual-save-draft-a"},
            json={
                "expected_basis_hash": ready3["research_path"]["basis_hash"],
                "expected_proposal_ref": None,
                "expected_proposal_hash": None,
                "content": draft_a,
            },
        )
        assert saved3.status_code == 200, saved3.text
        assert saved3.json()["proposal"]["content"]["title"] == "Saved draft A"
        rewrite3 = client.post(
            f"/api/v1/manual-question-creations/{context_ref3}/ai-draft",
            headers={**auth_headers, "Idempotency-Key": "manual-rewrite-draft-b"},
            json={
                "fields": draft_a,
                "intent": "rewrite-draft-b",
                "use_deepfetch": False,
            },
        )
        assert rewrite3.status_code == 202, rewrite3.text
        assert runtime.owners.human_collaboration.process_drafting_once()
        after_rewrite3 = client.get(f"/api/v1/manual-question-creations/{context_ref3}").json()
        assert after_rewrite3["proposal"]["content"]["title"] == "Saved draft A"
        assert after_rewrite3["suggested_proposal"]["title"] == "Rewritten draft B"

        opened2 = client.post(
            "/api/v1/manual-question-creations",
            headers={**auth_headers, "Idempotency-Key": "manual-open-plain-advice"},
            json={"quest_ref": quest_ref, "parent_question_ref": str(manual_view["question_anchor"]["question_ref"])},
        )
        assert opened2.status_code == 201, opened2.text
        context_ref2 = str(opened2.json()["context_ref"])
        bad_ai = client.post(
            f"/api/v1/manual-question-creations/{context_ref2}/ai-draft",
            headers={**auth_headers, "Idempotency-Key": "manual-ai-draft-plain-advice"},
            json={
                "fields": {"title": "Partial idea", "unknown_statement": ""},
                "intent": "plain-advice-only check",
                "use_deepfetch": False,
            },
        )
        assert bad_ai.status_code == 202, bad_ai.text
        assert runtime.owners.human_collaboration.process_drafting_once()
        bad_after = client.get(f"/api/v1/manual-question-creations/{context_ref2}").json()
        assert bad_after["suggested_proposal"] is None
        assert any(
            turn.get("assistant_status") == "failed"
            and (turn.get("reason") or {}).get("code") == "manual_proposal_draft_invalid"
            for turn in bad_after["drafting_session"]["turns"]
        )
    finally:
        client.close()
        runtime.close()


def test_ad2_manual_deepfetch_only_passes_literature_snapshot_to_companion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = companion.CodexCompanionAdapter(tmp_path / "companion-ws")
    captured: dict[str, str] = {}

    def _fake_invoke(**kwargs):
        captured["prompt"] = str(kwargs["prompt"])
        return (
            {
                "reply": json.dumps(
                    {
                        "title": "Lit-backed draft",
                        "unknown_statement": "Does literature snapshot reach drafting prompt?",
                        "answer_shape": "Snapshot-backed draft.",
                        "applicability_scope": "Active Quest",
                        "background_context": "DeepFetch only without uploaded files.",
                        "requirements_constraints": "Reference accepted snapshot only.",
                    }
                )
            },
            "native_lit_only",
            "",
        )

    monkeypatch.setattr(adapter, "_invoke_optional_root_task_operation", _fake_invoke)
    adapter.reply(
        IntentTurnRequest(
            initialization_id="init_lit_only",
            draft_revision=0,
            draft_hash="b" * 64,
            draft={"generate_proposal": True, "proposal_revision": 0},
            message="Draft from DeepFetch only.",
            native_session_ref=None,
            job_ref="job_lit_only",
            creation_context_kind="manual_question_creation",
            creation_context_ref="ctx_lit_only",
            context_generation=1,
            inputs=None,
            literature_snapshot={
                "source_snapshot": {
                    "snapshot_ref": "lit_snap_test_01",
                    "snapshot_hash": "a" * 64,
                },
                "completion": "complete",
                "summary": "Key literature finding X.",
                "limitations": ["Small sample"],
                "papers": [{"record_ref": "p1", "title": "Paper One", "year": 2025}],
            },
        )
    )
    prompt = captured["prompt"]
    assert "lit_snap_test_01" in prompt
    assert ("a" * 64) in prompt
    assert "Key literature finding X." in prompt
    assert "Small sample" in prompt
    assert "Paper One" in prompt


def test_ad2_four_fresh_quest_goal_reads_after_evolution(tmp_path: Path) -> None:
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "ad2-goal-reads"),
        proposal_drafter=_CompletionDraftingAdapter(),
        intent_drafting_provider=_CompletionDraftingAdapter(),
        host_compute_probe=_CompletionProbe(),
        idea_skill_provider=_NoViableIdeaSkill(),
        reasoning_skill_provider=_CandidateCompletionReasoningSkill(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        quest, accepted, _reasoning_decision, _binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        root_question_ref = str(quest["question_ref"])

        intake = runtime.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="goal-evolution.txt",
                media_type="text/plain",
                content=b"Goal evolution evidence.\n",
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="ad2-goal-evo-intake",
        )
        assert intake.status == "accepted" and intake.asset is not None
        asset = intake.asset
        runtime.owners.research_graph.accept_asset_role(
            binding=asset.as_binding(),
            role="evidence",
            quest_ref=quest_ref,
            idempotency_key="ad2-goal-evo-role",
        )
        run = accepted["run"]
        with runtime._database.read() as connection:
            op_row = connection.execute(
                text(
                    "SELECT operation_ref FROM ar_stage_provider_invocations "
                    "WHERE run_ref=:run_ref AND phase='primary' "
                    "ORDER BY completed_at DESC,invocation_ref DESC LIMIT 1"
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
            operation_ref=op_row.operation_ref,
        )
        with runtime._database.fenced_write() as connection:
            direction_cut = runtime.owners.research_graph.freeze_quest_direction(
                connection=connection,
                quest_ref=quest_ref,
                author=author,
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
            replacement={
                "goal": "Evolved goal: verify 4 fresh QuestGoal readers.",
                "completion_criteria": "All 4 readers see evolved goal immediately.",
            },
            criteria_review="Criteria updated cleanly.",
            judgment="Evolution accepted cleanly.",
            conditions={
                "runtime_conditions_ref": conditions["runtime_conditions"]["revision"],
                "assessments": [
                    {
                        "condition_ref": item["condition_ref"],
                        "disposition": "preserved",
                        "explanation": "Preserved condition.",
                    }
                    for item in conditions["enduring"]
                ],
                "newly_identified": [],
            },
            arrangements=tuple(
                WorkDecision(
                    kind="finish_stage_boundary",
                    work=item,
                    reason="Finish stage boundary before reassessment.",
                )
                for item in work
            ),
            following_direction="Reassess evolved goal.",
        )
        evolved = runtime.owners.research_graph.evolve_quest_goal(
            author=author,
            quest_ref=quest_ref,
            direction_cut=direction_cut,
            effect_id="ad2-goal-evolve-4-readers",
            decision=decision,
        )
        new_goal_ref = str(evolved["goal"]["goal_revision_ref"])

        # 1) research_content.py discover_authorized_quests (entry_kind="quests")
        quests_page = discover_authorized_quests(
            runtime.owners.research_graph,
            runtime.owners.human_collaboration,
        )
        assert quests_page["items"][0]["goal"] == "Evolved goal: verify 4 fresh QuestGoal readers."
        assert quests_page["items"][0]["goal_revision_ref"] == new_goal_ref

        # 2) research_overview.py ResearchOverviewReader.writing_context
        writing_ctx = ResearchOverviewReader(
            runtime.owners.research_graph,
            runtime.owners.advancement_engine,
            runtime.owners.research_memory,
            runtime.owners.agent_runtime,
        ).writing_context(quest_ref=quest_ref)
        assert writing_ctx["goal_revision_ref"] == new_goal_ref
        assert writing_ctx["goal"] == "Evolved goal: verify 4 fresh QuestGoal readers."

        # 3) owners/human_collaboration.py Companion goal read
        cmp_ctx = runtime.owners.human_collaboration._companion_quest_context(
            scope_ref=f"quest:{quest_ref}",
            quest_ref=quest_ref,
        )
        assert cmp_ctx["quest"]["goal"] == "Evolved goal: verify 4 fresh QuestGoal readers."
        assert cmp_ctx["quest"]["goal_revision_ref"] == new_goal_ref

        # 4) manual_creation.py fresh QuestGoal read
        opened2 = client.post(
            "/api/v1/manual-question-creations",
            headers={**auth_headers, "Idempotency-Key": "manual-open-after-evolve"},
            json={"quest_ref": quest_ref, "parent_question_ref": root_question_ref},
        )
        assert opened2.status_code == 201, opened2.text
        assert (
            opened2.json()["quest_goal"]["goal"]
            == "Evolved goal: verify 4 fresh QuestGoal readers."
        )
        assert opened2.json()["quest_goal"]["goal_revision_ref"] == new_goal_ref
    finally:
        client.close()
        runtime.close()


def test_t8_delivery_confirmation_asset_download_and_pending_guidance_gate(
    tmp_path: Path,
) -> None:
    drafting = _CompletionDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "ad2-t8"),
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        host_compute_probe=_CompletionProbe(),
        idea_skill_provider=_NoViableIdeaSkill(),
        reasoning_skill_provider=_CandidateCompletionReasoningSkill(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        quest, _accepted, reasoning_decision, binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        _finish_reasoning_stage(runtime)

        # Stage a directory deliverable asset with 2 files for ?path= export verification (single file + multi-file subdir ZIP).
        asset_src = tmp_path / "deliverable-dir"
        (asset_src / "report").mkdir(parents=True)
        (asset_src / "report" / "summary.md").write_text(
            "# Final Summary\nVerified.\n", encoding="utf-8"
        )
        (asset_src / "report" / "fig1.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        intake = runtime.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="deliverable-dir",
                source_locator=str(asset_src),
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="t8-dir-intake",
        )
        assert intake.status == "accepted" and intake.asset is not None
        memory_ref = str(intake.asset.version_ref)

        good_file = client.get(
            f"/api/v1/research-assets/{memory_ref}/content",
            params={"path": "report/summary.md"},
        )
        assert good_file.status_code == 200, good_file.text
        assert good_file.text == "# Final Summary\nVerified.\n"

        good_subdir = client.get(
            f"/api/v1/research-assets/{memory_ref}/content",
            params={"path": "report"},
        )
        assert good_subdir.status_code == 200, good_subdir.text
        assert good_subdir.headers["content-type"].startswith("application/zip")
        import io as _io, zipfile as _zipfile
        with _zipfile.ZipFile(_io.BytesIO(good_subdir.content)) as zf:
            assert set(zf.namelist()) >= {"summary.md", "fig1.png"}
            assert zf.read("summary.md") == b"# Final Summary\nVerified.\n"
            assert zf.read("fig1.png") == b"\x89PNG\r\n\x1a\nfake"

        traversal = client.get(
            f"/api/v1/research-assets/{memory_ref}/content",
            params={"path": "../secret.txt"},
        )
        assert traversal.status_code == 400, traversal.text

        missing = client.get(
            f"/api/v1/research-assets/{memory_ref}/content",
            params={"path": "report/nonexistent.md"},
        )
        assert missing.status_code == 404, missing.text

        # Submit proactive Question-scoped human guidance AFTER RG accepted candidate_completion
        # but BEFORE quest_completion.start() opens the HC context (R2-R1-P1-1).
        active_question_ref = str(quest["question_ref"])
        early_guidance_res = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "t8-pre-start-question-guidance"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Question guidance submitted after RG acceptance before home opens.",
                "strength": 3,
                "semantic_scope": {
                    "kind": "question",
                    "quest_ref": quest_ref,
                    "question_ref": active_question_ref,
                },
            },
        )
        assert early_guidance_res.status_code == 201, early_guidance_res.text

        # Start QuestCompletion -> pending_quest_completion surfaces on RuntimeStatusReader.
        runtime.quest_completion.start(
            source_outcome_ref=str(reasoning_decision.outcome_ref),
            candidate_completion_ref=str(binding["transition_ref"]),
            idempotency_key="t8-completion-start",
        )
        assert runtime.quest_completion.process_once()
        status_payload = RuntimeStatusReader(runtime._database).query()
        pending = status_payload["pending_quest_completion"]
        assert pending is not None
        context_ref = str(pending["context_ref"])
        current_completion = client.get("/api/v1/quest-completions/current")
        assert current_completion.status_code == 200, current_completion.text
        assert current_completion.json()["pending_guidance"]["has_pending"] is True
        preview = current_completion.json()["human_confirmation"]["preview"]

        # Submit additional Question-scoped guidance while completion confirmation is open (R1-P1-7).
        guidance_res = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "t8-late-question-guidance"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Late question-scoped guidance arriving during completion confirmation.",
                "strength": 3,
                "semantic_scope": {
                    "kind": "question",
                    "quest_ref": quest_ref,
                    "question_ref": active_question_ref,
                },
            },
        )
        assert guidance_res.status_code == 201, guidance_res.text

        with_guidance = client.get("/api/v1/quest-completions/current")
        assert with_guidance.status_code == 200, with_guidance.text
        assert with_guidance.json()["pending_guidance"]["has_pending"] is True
        assert with_guidance.json()["pending_guidance"]["items"]

        # Confirm without acknowledge_pending_guidance -> 409 alignment pending (even for question-scoped guidance).
        blocked = client.post(
            f"/api/v1/quest-completions/{context_ref}/decision",
            headers={**auth_headers, "Idempotency-Key": "t8-confirm-blocked"},
            json={
                "preview_ref": str(preview["ref"]),
                "preview_hash": str(preview["hash"]),
                "decision": "confirmed",
                "acknowledge_pending_guidance": False,
            },
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["code"] == "quest_completion_goal_alignment_pending"

        # Rejected + acknowledge_pending_guidance=True is disallowed.
        bad_reject = client.post(
            f"/api/v1/quest-completions/{context_ref}/decision",
            headers={**auth_headers, "Idempotency-Key": "t8-reject-ack-invalid"},
            json={
                "preview_ref": str(preview["ref"]),
                "preview_hash": str(preview["hash"]),
                "decision": "rejected",
                "reason": "Want to revisit",
                "acknowledge_pending_guidance": True,
            },
        )
        assert bad_reject.status_code in (409, 422), bad_reject.text

        # Confirm with acknowledge_pending_guidance=True bypasses alignment block cleanly.
        accepted = client.post(
            f"/api/v1/quest-completions/{context_ref}/decision",
            headers={**auth_headers, "Idempotency-Key": "t8-confirm-ack"},
            json={
                "preview_ref": str(preview["ref"]),
                "preview_hash": str(preview["hash"]),
                "decision": "confirmed",
                "acknowledge_pending_guidance": True,
            },
        )
        assert accepted.status_code in (200, 202), accepted.text
        assert accepted.json()["human_confirmation"]["decision"]["decision"] == "confirmed"
    finally:
        client.close()
        runtime.close()
