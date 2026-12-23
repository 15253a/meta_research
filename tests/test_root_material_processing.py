"""Actual receiving roots read materials via human_interaction.read and choose RM intake explicitly."""
import base64
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from meta_research.web import create_app
from test_public_human_reply_delivery import _login, _open
from test_root_workspace import _make, _channel, _call, _accepted
from test_public_plan_stage import _confirm_direct_quest, _DeterministicIdeaSkill
from test_root_workspace import _context


def _reply(client, runtime, source, opened):
    headers = _login(client, runtime)
    selection = client.get("/api/v1/server-materials/inspect", params={"path": str(source)}).json()
    response = client.post(
        f"/api/v1/human-requests/{opened['request_ref']}/responses",
        headers=headers,
        json={
            "decision": "provided",
            "note": "A human observation, not a measured result.",
            "facts": {},
            "materials": [{"kind": "server_reference", "selection": selection}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["delivery"]["work_materials"][0]["reference_ref"]


def test_original_request_root_records_actual_read_without_intake(tmp_path):
    source = tmp_path / "reported.txt"
    source.write_text("Human reports 17 degrees. Calibration is unknown.\n")
    runtime = _make(tmp_path / "runtime")
    try:
        _, context, opened = _open(runtime)
        channel = _channel(runtime, context)
        before = runtime.owners.research_memory.query_snapshot()
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            reference = _reply(client, runtime, source, opened)
            received = client.get(f"/api/v1/work-materials/{reference}").json()
            assert received["read_state"] == "not_read"
            for removed_op in ("research_workspace.materials.feedback", "research_workspace.materials.acquire"):
                assert removed_op not in runtime.harnesses._gateway._operations
            for non_creation_op in (
                "research_workspace.materials.discover",
                "research_workspace.materials.read",
                "research_workspace.materials.copy",
            ):
                denied = _call(runtime, channel, non_creation_op)
                assert denied["isError"] is True
                assert denied["structuredContent"]["code"] == "capability_unavailable"
                if non_creation_op == "research_workspace.materials.copy":
                    assert denied["structuredContent"]["details"]["reason"] == "not_granted"

            listed = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials"))
            assert any(item["reference_ref"] == "M1" for item in listed["items"])
            read = _accepted(
                _call(
                    runtime,
                    channel,
                    "human_interaction.read",
                    entry_kind="materials",
                    reference_ref="M1",
                    path="",
                )
            )
            assert read["text"] == "Human reports 17 degrees. Calibration is unknown.\n"
            public = client.get(f"/api/v1/work-materials/{reference}").json()
            assert public["read_state"] == "read"
            assert public["read_ranges"][0]["actor"] == context.run_ref
        assert runtime.owners.research_memory.query_snapshot() == before
        assert source.read_text() == "Human reports 17 degrees. Calibration is unknown.\n"
    finally:
        runtime.close()


def test_linked_processing_result_survives_cycle_cleanup_and_reports_later_drift(tmp_path):
    from test_completed_workspace_cleanup import _WorkspaceIdea, _cleanup_runtime, _complete
    from test_dataset_effect_scope_recovery import _scope
    from test_root_workspace import _external_context

    source = tmp_path / "human-observation.txt"
    source.write_text("Reported observation; no independent measurement.\n")

    class LinkedIdea(_WorkspaceIdea):
        def generate_draft(self, request):
            ctx = _context(request, "idea")
            channel = _channel(self.runtime, ctx)
            location = self.runtime.root_workspaces.bind_runtime(ctx).location
            self.result_path = location.directory / "retained-analysis.txt"
            self.result_path.write_text("Retained analysis: calibration is still required.\n")
            intaked = _accepted(
                _call(
                    self.runtime,
                    channel,
                    "research_memory.assets.intake",
                    effect_id="intake-linked",
                    intake={
                        "source_kind": "local_path",
                        "custody_mode": "linked_local",
                        "display_name": "retained-analysis.txt",
                        "source": {
                            "kind": "workspace",
                            "workspace_ref": location.workspace_ref,
                            "path": "retained-analysis.txt",
                        },
                    },
                )
            )
            self.reader = intaked["reader"]
            return super().generate_draft(request)

    idea = LinkedIdea()
    seeded = _cleanup_runtime(tmp_path / "cleanup-root", idea=idea)
    runtime, _, _, _, _, _, _ = _complete(tmp_path, runtime=seeded)
    try:
        location = idea.locations[runtime.cleanup_test_cycle_ref]
        report = runtime.target_run_runtime.cleanup_completed_workspaces(dry_run=False)
        protected = next(item for item in report if item["workspace_ref"] == location.workspace_ref)
        assert protected["action"] == "pruned" and protected["reason"] == "originals_preserved_in_place", report
        successor = _external_context(
            _scope(runtime, quest_ref=location.quest_ref, run_ref="post-cleanup-reader", root_ref="post-cleanup-session")
        )
        channel = _channel(runtime, successor)
        op = idea.reader["operation_id"]
        args = dict(idea.reader["arguments"])
        read_ok = _accepted(_call(runtime, channel, op, **args))
        decoded_text = (
            base64.b64decode(read_ok["text"]).decode("utf-8")
            if read_ok.get("encoding") == "base64"
            else read_ok["text"]
        )
        assert decoded_text == "Retained analysis: calibration is still required.\n"
        idea.result_path.write_text("Changed outside the retained version.\n")
        live_after = _accepted(_call(runtime, channel, op, **args))
        assert live_after["text"] == "Changed outside the retained version.\n"
        assert live_after["custody"] == "linked_local"
        assert source.read_text() == "Reported observation; no independent measurement.\n"
    finally:
        runtime.close()


def test_target_finalizer_does_not_admit_unselected_work_material_copies_or_results(tmp_path):
    import hashlib
    from meta_research.semantic_mcp import SemanticCallContext
    from test_formal_run_snapshots import _scenario

    runtime, _, completion_memory, handle, evidence, finalizer = _scenario(tmp_path)
    try:
        runtime.owners.agent_runtime.harness_runs.start_operation(
            run_ref=handle.target_run_ref,
            operation_ref="target-material-turn",
            generation=1,
            invocation_hash="a" * 64,
            resume=False,
        )
        run = runtime.owners.agent_runtime.harness_runs.query_target_run_by_ref(handle.target_run_ref)
        context = SemanticCallContext(
            run.run_ref,
            run.attempt_ref,
            run.root_session_ref,
            run.fence_ref,
            run.capability_binding_hash,
            "target",
            "target_root",
            "human_interaction.read",
        )
        channel = _channel(runtime, context)
        assert _call(runtime, channel, "research_memory.assets.intake")["structuredContent"]["details"]["reason"] == "not_granted"
        before = runtime.owners.research_memory.query_snapshot()
        location = runtime.root_workspaces.bind_runtime(context).location
        scratch = location.directory / ".work-materials" / "tentative.analysis.txt"
        scratch.parent.mkdir(parents=True, exist_ok=True)
        scratch.write_text("Tentative analysis rejected from the formal result.\n")
        assert runtime.owners.research_memory.query_snapshot() == before
        frozen = finalizer.finalize(handle=handle, evidence=evidence)
        manifest = completion_memory.query(frozen.manifest_ref)
        assert all(not item.declared_relative_path.startswith(".work-materials/") for item in manifest.entries)
        unwanted = {hashlib.sha256(scratch.read_bytes()).hexdigest()}
        assert unwanted.isdisjoint(item.content_hash for item in runtime.owners.research_memory.query_asset_inventory())
    finally:
        runtime.close()


@pytest.mark.parametrize("source_kind", ["request", "guidance"])
@pytest.mark.parametrize("choice", ["original", "neither"])
def test_receiving_research_root_chooses_custody_and_successor_reads_retained_use(tmp_path, source_kind, choice):
    source = tmp_path / "observation.txt"
    source.write_text("Reported 17 degrees; uncalibrated.\n")
    observed = {}

    class ProcessDuringIdea(_DeterministicIdeaSkill):
        def generate_draft(self, request):
            context = _context(request, "idea")
            channel = _channel(self.runtime, context)
            client = TestClient(create_app(self.runtime, base_url="http://testserver", control_key="control"))
            try:
                headers = _login(client, self.runtime)
                selection = client.get("/api/v1/server-materials/inspect", params={"path": str(source)}).json()
                if source_kind == "request":
                    from test_root_human_request_lifecycle import _open_arguments
                    opened = _accepted(_call(self.runtime, channel, "human_request.open", **_open_arguments("observe", "offline_action")))
                    response = client.post(
                        f"/api/v1/human-requests/{opened['request_ref']}/responses",
                        headers=headers,
                        json={
                            "decision": "provided",
                            "note": "Reported observation.",
                            "facts": {},
                            "materials": [{"kind": "server_reference", "selection": selection}],
                        },
                    )
                    assert response.status_code == 201, response.text
                    reference = response.json()["delivery"]["work_materials"][0]["reference_ref"]
                else:
                    receiver = client.get("/api/v1/work-materials/receiver", params={"quest_ref": observed["quest"]}).json()
                    from guidance_confirmation_helpers import prepare_guidance_submission
                    body = prepare_guidance_submission(
                        self.runtime.owners.human_collaboration,
                        observed["quest"],
                        "Consider this current observation.",
                        strength=2,
                        key="current-observation-guidance",
                        work_materials={"receiver": receiver, "selections": [selection], "description": "Human observation."},
                    )
                    response = client.post("/api/v1/human-collaboration/guidance", headers=headers, json=body)
                    assert response.status_code == 201, response.text
                    reference = response.json()["work_materials"][0]["references"][0]["reference_ref"]

                before = self.runtime.owners.research_memory.query_snapshot()
                listed_mat = _accepted(
                    _call(
                        self.runtime,
                        channel,
                        "human_interaction.read",
                        entry_kind="materials",
                    )
                )
                material_ref = listed_mat["items"][0]["reference_ref"]
                assert material_ref == "M1"
                read_mat = _accepted(
                    _call(
                        self.runtime,
                        channel,
                        "human_interaction.read",
                        entry_kind="materials",
                        reference_ref=material_ref,
                        path="",
                    )
                )
                assert read_mat["text"] == "Reported 17 degrees; uncalibrated.\n"
                assert self.runtime.owners.research_memory.query_snapshot() == before
                intaked = None
                if choice == "original":
                    intaked = _accepted(
                        _call(
                            self.runtime,
                            channel,
                            "research_memory.assets.intake",
                            effect_id="intake-original",
                            intake={
                                "source_kind": "local_path",
                                "custody_mode": "linked_local",
                                "display_name": "observation.txt",
                                "source": {"kind": "material", "reference_ref": material_ref, "path": ""},
                            },
                        )
                    )
                else:
                    assert self.runtime.owners.research_memory.query_snapshot() == before
                observed.update(intaked=intaked, reference=reference, context=context)
            finally:
                client.close()
            return super().generate_draft(request)

    provider = ProcessDuringIdea()
    runtime = _make(tmp_path / "runtime", idea=provider)
    try:
        observed["quest"] = _confirm_direct_quest(runtime)["quest_ref"]
        for _ in range(8):
            runtime.idea_stage.process_once()
            if "reference" in observed:
                break
        assert "reference" in observed
        from test_dataset_effect_scope_recovery import _scope
        from test_root_workspace import _external_context

        successor = _external_context(
            _scope(runtime, quest_ref=observed["quest"], run_ref="later-root", root_ref="later-session")
        )
        channel = _channel(runtime, successor)
        discovered = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials"))
        assert "M1" in [item["reference_ref"] for item in discovered["items"]]
        if choice == "original":
            reader = observed["intaked"]["reader"]
            op = reader["operation_id"]
            value = _accepted(_call(runtime, channel, op, **reader["arguments"]))
            decoded_value = (
                base64.b64decode(value["text"]).decode("utf-8")
                if value.get("encoding") == "base64"
                else value["text"]
            )
            assert decoded_value == "Reported 17 degrees; uncalibrated.\n"
            roles = runtime.owners.research_graph.query_asset_roles(
                quest_ref=observed["quest"],
                role="quest_source_material",
                version_refs=(observed["intaked"]["asset"]["version_ref"],),
            )
            assert len(roles) == 1
        assert source.read_text() == "Reported 17 degrees; uncalibrated.\n"
    finally:
        runtime.close()
