import os

import pytest
from sqlalchemy import text

from meta_research.composition import build_production_runtime
from meta_research.deepfetch import DeepFetchUnavailable
from meta_research.idea_skill import IdeaSkillUnavailable
from meta_research.owners.common import OwnerConflict
from meta_research.paths import prepare_data_root
from meta_research.quest_drafting import DraftingUnavailable
from test_creation_companion_protected import ProtectedCreationFixture
from test_public_first_question_deepfetch import (
    DeterministicDeepFetchProvider, DeterministicProbe, RecordingAcquisitionProvider, _authenticate,
    _open_and_queue_deepfetch, _write_headers,
)
from test_public_work_materials import _source


pytestmark = pytest.mark.skipif(os.name != "posix" or os.geteuid() != 0,
                                reason="requires actual protected creation runtime")


class RejectFirstUnderstanding(ProtectedCreationFixture):
    def _invoke(self, **arguments):
        result = super()._invoke(**arguments)
        if arguments["operation_name"] == "initialization-understanding" and len(self.calls) == 1:
            raise IdeaSkillUnavailable("creation_input_stale")
        return result


@pytest.fixture
def preparation(tmp_path):
    data_root = prepare_data_root(tmp_path / "data")
    drafter = RejectFirstUnderstanding(data_root.root / "companion-provider")
    provider = DeterministicDeepFetchProvider()
    runtime = build_production_runtime(data_root, proposal_drafter=drafter,
        deepfetch_provider=provider, host_compute_probe=DeterministicProbe(),
        acquisition_provider=RecordingAcquisitionProvider())
    runtime.root_workspaces.configure_creation_runtime(executable="/bin/bash",
                                                       credentials_home=tmp_path / "credentials")
    client, headers = _authenticate(runtime)
    try:
        initialization, queued = _open_and_queue_deepfetch(client, headers, key_prefix="preparation")
        source = tmp_path / "note.txt"
        source.write_text("Calibration16 only applies in room conditions.")
        human = runtime.owners.human_collaboration
        delivered = client.post(f"/api/v1/quest-initializations/{initialization}/material-references",
            headers=_write_headers(headers, "preparation-material"),
            json={"receiver": human.material_receiver("creation", initialization),
                  "selections": [_source(client, source)], "description": "Read the calibration note."})
        assert delivered.status_code == 201, delivered.text
        yield runtime, client, headers, initialization, queued, drafter, provider
    finally:
        client.close()
        runtime.close()


def retry(client, headers, initialization, view, key="retry-preparation"):
    return client.post(f"/api/v1/quest-initializations/{initialization}/proposal-generations",
        headers=_write_headers(headers, key),
        json={"expected_draft_revision": view["quest_draft"]["revision"],
              "expected_draft_hash": view["quest_draft"]["hash"]})


def test_understanding_failure_is_terminal_and_explicit_retry_uses_a_new_protected_operation(preparation):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    request_ref = queued["deepfetch"]["request_ref"]
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["failure"] == {"code": "creation_input_stale"}
    assert failed["deepfetch"]["run"] is None
    first = failed["deepfetch"]["preparation"]
    assert first["ref"] == request_ref
    assert first["operation_state"] == "failed"
    assert isinstance(first["started_at"], float)
    assert first["completed_at"] >= first["started_at"]
    assert runtime.deepfetch.process_once() is False
    assert len(drafter.calls) == 1
    assert provider.requests == []

    predecessor = runtime.owners.human_collaboration.query_deepfetch_request(request_ref)

    response = retry(client, headers, initialization, failed)
    assert response.status_code == 202, response.text
    retried = response.json()
    assert retried["deepfetch"]["request_ref"] == request_ref
    assert retried["deepfetch"]["correlation_ref"] == failed["deepfetch"]["correlation_ref"]
    second = retried["deepfetch"]["preparation"]
    assert second["ref"] != first["ref"]
    assert second["ref"].startswith(request_ref + ":")
    assert second["started_at"] is None
    assert second["completed_at"] is None
    assert retry(client, headers, initialization, failed).json()["deepfetch"]["preparation"] == second
    runtime.owners.human_collaboration.record_deepfetch_failed(request_ref,
        "late_predecessor_failure", expected_scope_hash=predecessor.scope_hash)
    unchanged = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert unchanged["deepfetch"]["status"] == "queued"
    assert unchanged["deepfetch"]["failure"] is None
    stale = client.get(f"/api/v1/quest-initializations/{initialization}/preparation-output",
        params={"request_ref": request_ref, "preparation_ref": first["ref"]})
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "preparation_output_request_changed"

    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"
    assert succeeded["deepfetch"]["run"]["attempt_generation"] == 1
    assert len(provider.requests) == 1
    assert [call[0]["job_ref"] for call in drafter.calls] == [
        first["ref"] + ":understanding", second["ref"] + ":understanding"]
    with runtime._database.read() as connection:
        states = connection.execute(text("SELECT operation_ref,state FROM hc_creation_material_operations ORDER BY created_at")).all()
    assert [(row.operation_ref, row.state) for row in states] == [
        (first["ref"] + ":understanding", "failed"),
        (second["ref"] + ":understanding", "sealed")]


@pytest.mark.parametrize("operation_state", ["active", "unknown_outcome", "sealed"])
def test_preparation_retry_does_not_relaunch_unconfirmed_or_sealed_operation(preparation, operation_state):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    with runtime._database.write() as connection:
        connection.execute(text("UPDATE hc_creation_material_operations SET state=:state"),
                           {"state": operation_state})
    response = retry(client, headers, initialization, failed)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "protected_creation_unknown_outcome"
    current = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert current["deepfetch"]["status"] == "failed"
    assert current["deepfetch"]["preparation"]["ref"] == queued["deepfetch"]["request_ref"]
    assert current["deepfetch"]["preparation"]["operation_state"] == operation_state
    assert runtime.deepfetch.process_once() is False
    assert len(drafter.calls) == 1
    assert provider.requests == []


def test_legacy_stuck_request_records_the_current_rejection_without_inventing_history(preparation):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    assert runtime.deepfetch.process_once() is True
    with runtime._database.write() as connection:
        connection.execute(text("UPDATE hc_deepfetch_requests SET status='queued',failure_code=NULL,completed_at=NULL"))
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["failure"] == {"code": "protected_creation_unknown_outcome"}
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["run"] is None
    assert len(drafter.calls) == 1
    assert retry(client, headers, initialization, failed).status_code == 202


@pytest.mark.parametrize("failure_code", [
    "protected_creation_active", "protected_creation_unknown_outcome",
    "codex_operation_reconciliation_pending", "codex_job_outcome_unknown",
    "codex_job_spool_invalid", "codex_job_spool_conflict",
])
def test_active_preparation_error_without_durable_terminal_evidence_blocks_retry(preparation, monkeypatch, failure_code):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    def active(_request):
        raise DraftingUnavailable(failure_code)
    monkeypatch.setattr(drafter, "understand_initialization", active)
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["failure"] == {"code": failure_code}
    assert failed["deepfetch"]["preparation"]["retry_permitted"] is False
    response = retry(client, headers, initialization, failed)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "protected_creation_unknown_outcome"
    assert runtime.deepfetch.process_once() is False
    assert drafter.calls == []
    assert provider.requests == []


def test_sealed_current_basis_retries_runtime_admission_without_repeating_understanding(preparation, monkeypatch):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    monkeypatch.setattr(drafter, "_invoke", super(RejectFirstUnderstanding, drafter)._invoke)
    execute = runtime.owners.agent_runtime.execute_deepfetch
    def unavailable(_request, _provider):
        raise OwnerConflict("runtime_admission_temporarily_unavailable")
    monkeypatch.setattr(runtime.owners.agent_runtime, "execute_deepfetch", unavailable)
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["failure"] == {"code": "runtime_admission_temporarily_unavailable"}
    assert failed["deepfetch"]["run"] is None
    assert failed["deepfetch"]["preparation"]["operation_state"] == "sealed"
    assert failed["deepfetch"]["preparation"]["retry_permitted"] is True
    assert failed["creation_basis"]["freshness"] == "current"
    with runtime._database.read() as connection:
        operation_started = connection.execute(text(
            "SELECT created_at FROM hc_creation_material_operations")).scalar_one()
    response = retry(client, headers, initialization, failed)
    assert response.status_code == 202, response.text
    assert response.json()["deepfetch"]["preparation"]["ref"] == queued["deepfetch"]["request_ref"]
    assert response.json()["deepfetch"]["preparation"]["started_at"] == operation_started
    monkeypatch.setattr(runtime.owners.agent_runtime, "execute_deepfetch", execute)
    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"
    assert succeeded["deepfetch"]["preparation"]["started_at"] == operation_started
    assert len(drafter.calls) == 1
    assert len(provider.requests) == 1


@pytest.mark.parametrize("error_type", [OwnerConflict, DeepFetchUnavailable])
def test_late_preparation_worker_error_cannot_fail_explicit_retry(preparation, monkeypatch, error_type):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    human = runtime.owners.human_collaboration
    prepare = human.prepare_deepfetch_creation_basis
    def finish_predecessor_after_retry(request):
        try:
            return prepare(request)
        except DraftingUnavailable as error:
            human.record_deepfetch_failed(request.request_ref, error.code,
                                         expected_scope_hash=request.scope_hash)
            failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
            response = retry(client, headers, initialization, failed)
            assert response.status_code == 202, response.text
            assert response.json()["deepfetch"]["preparation"]["ref"] != request.request_ref
            raise error_type("late_preparation_failure") from error
    monkeypatch.setattr(human, "prepare_deepfetch_creation_basis", finish_predecessor_after_retry)
    assert runtime.deepfetch.process_once() is True
    successor = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert successor["deepfetch"]["status"] == "queued"
    assert successor["deepfetch"]["failure"] is None
    assert successor["deepfetch"]["run"] is None
    assert len(drafter.calls) == 1
    assert provider.requests == []
    monkeypatch.setattr(human, "prepare_deepfetch_creation_basis", prepare)
    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"
    assert succeeded["deepfetch"]["run"]["attempt_generation"] == 1
    assert len(provider.requests) == 1


def test_sealed_preparation_retry_is_available_with_a_retained_stale_proposal(preparation, monkeypatch):
    runtime, client, headers, initialization, queued, drafter, provider = preparation
    human = runtime.owners.human_collaboration
    monkeypatch.setattr(drafter, "_invoke", super(RejectFirstUnderstanding, drafter)._invoke)
    assert runtime.deepfetch.process_once() is True
    assert human.process_drafting_once() is True
    original = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert original["proposal"]["status"] == "current"
    changed_draft = {**original["quest_draft"]["value"], "goal": "Compare calibration transfer under a revised condition."}
    changed = client.put(f"/api/v1/quest-initializations/{initialization}/draft",
        headers=_write_headers(headers, "revised-goal"), json={
            "expected_draft_revision": original["quest_draft"]["revision"],
            "expected_draft_hash": original["quest_draft"]["hash"], "draft": changed_draft})
    assert changed.status_code == 200, changed.text
    assert changed.json()["proposal"]["status"] == "stale"
    basis = {"expected_draft_revision": changed.json()["quest_draft"]["revision"],
             "expected_draft_hash": changed.json()["quest_draft"]["hash"]}
    acquisition = client.post(f"/api/v1/quest-initializations/{initialization}/acquisition-session",
        headers=_write_headers(headers, "revised-acquisition"), json=basis)
    assert acquisition.status_code == 200, acquisition.text
    response = retry(client, headers, initialization, changed.json(), "revised-start")
    assert response.status_code == 202, response.text
    execute = runtime.owners.agent_runtime.execute_deepfetch
    def unavailable(_request, _provider):
        raise OwnerConflict("runtime_admission_temporarily_unavailable")
    monkeypatch.setattr(runtime.owners.agent_runtime, "execute_deepfetch", unavailable)
    assert runtime.deepfetch.process_once() is True
    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["proposal"]["ref"] == original["proposal"]["ref"]
    assert failed["proposal"]["status"] == "stale"
    assert failed["deepfetch"]["run"] is None
    assert failed["deepfetch"]["preparation"]["operation_state"] == "sealed"
    assert failed["deepfetch"]["preparation"]["retry_permitted"] is True
    response = retry(client, headers, initialization, failed, "revised-retry")
    assert response.status_code == 202, response.text
    assert response.json()["deepfetch"]["preparation"]["ref"] == failed["deepfetch"]["preparation"]["ref"]
    monkeypatch.setattr(runtime.owners.agent_runtime, "execute_deepfetch", execute)
    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"


def test_sealed_understanding_validation_error_runs_single_repair_turn_and_succeeds(preparation, monkeypatch):
    import copy

    runtime, client, headers, initialization, queued, drafter, provider = preparation
    request_ref = queued["deepfetch"]["request_ref"]
    seen_requests = []
    orig_understand = drafter.understand_initialization
    orig_invoke = super(RejectFirstUnderstanding, drafter)._invoke
    saved = {}

    def track_understand(request):
        seen_requests.append(request)
        return orig_understand(request)

    def faulty_then_repair_invoke(**arguments):
        assert arguments["operation_name"] == "initialization-understanding"
        if not arguments["job_ref"].endswith(":repair"):
            valid, _native, out = orig_invoke(**arguments)
            saved["valid"] = copy.deepcopy(valid)
            bad = copy.deepcopy(valid)
            bad["coverage"].append(copy.deepcopy(bad["coverage"][0]))
            bad["work_already_done"] = [{
                "ref": "bad-work-1",
                "text": "Checked calibration file.",
                "kind": "reported_work",
                "conditions": ["Host check"],
                "sources": [{"witness_ref": "host:badshort", "location": "note.txt:1"}],
            }]
            return bad, "native-attempt-1", out
        assert arguments["native_session_ref"] == "native-attempt-1"
        assert "creation_understanding_invalid" in arguments["prompt"]
        drafter.calls.append((arguments, drafter._creation_calls[arguments["job_ref"]]))
        return copy.deepcopy(saved["valid"]), "native-attempt-1", ""

    monkeypatch.setattr(drafter, "understand_initialization", track_understand)
    monkeypatch.setattr(drafter, "_invoke", faulty_then_repair_invoke)

    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"
    assert len(provider.requests) == 1
    assert len(seen_requests) == 2
    assert seen_requests[0].job_ref == request_ref + ":understanding"
    assert seen_requests[1].job_ref == request_ref + ":understanding:repair"
    assert seen_requests[1].companion_native_session_ref == "native-attempt-1"
    assert seen_requests[1].repair_feedback["failure_code"] == "creation_understanding_invalid"
    with runtime._database.read() as connection:
        ops = connection.execute(
            text("SELECT operation_ref, state FROM hc_creation_material_operations ORDER BY created_at")
        ).all()
    assert [(row.operation_ref, row.state) for row in ops] == [
        (request_ref + ":understanding", "sealed"),
        (request_ref + ":understanding:repair", "sealed"),
    ]


def test_sealed_understanding_invalid_after_repair_is_retryable_and_uses_new_preparation_ref(preparation, monkeypatch):
    import copy

    runtime, client, headers, initialization, queued, drafter, provider = preparation
    request_ref = queued["deepfetch"]["request_ref"]
    orig_invoke = super(RejectFirstUnderstanding, drafter)._invoke
    saved = {}

    def always_bad_understanding(**arguments):
        if "valid" not in saved:
            valid, _native, out = orig_invoke(**arguments)
            saved["valid"] = copy.deepcopy(valid)
        else:
            drafter.calls.append((arguments, drafter._creation_calls[arguments["job_ref"]]))
        bad = copy.deepcopy(saved["valid"])
        bad["coverage"].append(copy.deepcopy(bad["coverage"][0]))
        return bad, "native-parent", ""

    monkeypatch.setattr(drafter, "_invoke", always_bad_understanding)
    assert runtime.deepfetch.process_once() is True
    assert len(drafter.calls) == 2  # initial attempt + max 1 repair attempt

    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["failure"] == {"code": "creation_understanding_invalid"}
    assert failed["deepfetch"]["run"] is None
    assert failed["deepfetch"]["preparation"]["operation_state"] == "sealed"
    assert failed["deepfetch"]["preparation"]["retry_permitted"] is True

    retried_resp = retry(client, headers, initialization, failed, key="retry-invalid-sealed")
    assert retried_resp.status_code == 202, retried_resp.text
    retried = retried_resp.json()
    assert retried["deepfetch"]["status"] == "queued"
    assert retried["deepfetch"]["failure"] is None
    assert retried["deepfetch"]["preparation"]["ref"] != request_ref
    assert retried["deepfetch"]["preparation"]["ref"].startswith(request_ref + ":")

    monkeypatch.setattr(drafter, "_invoke", orig_invoke)
    assert runtime.deepfetch.process_once() is True
    succeeded = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert succeeded["deepfetch"]["status"] == "succeeded"
    assert len(provider.requests) == 1
    with runtime._database.read() as connection:
        ops = connection.execute(
            text("SELECT operation_ref, state FROM hc_creation_material_operations ORDER BY created_at")
        ).all()
    assert [row.operation_ref for row in ops] == [
        request_ref + ":understanding",
        request_ref + ":understanding:repair",
        retried["deepfetch"]["preparation"]["ref"] + ":understanding",
    ]
    assert [row.state for row in ops] == ["sealed", "sealed", "sealed"]


@pytest.mark.parametrize("broken_state", ["unknown_outcome", "active"])
def test_repair_crash_leaving_unknown_outcome_or_active_blocks_retry(preparation, monkeypatch, broken_state):
    import copy

    runtime, client, headers, initialization, queued, drafter, provider = preparation
    request_ref = queued["deepfetch"]["request_ref"]
    orig_invoke = super(RejectFirstUnderstanding, drafter)._invoke

    def broken_on_repair(**arguments):
        if arguments["job_ref"].endswith(":repair"):
            if broken_state == "unknown_outcome":
                raise IdeaSkillUnavailable("protected_creation_unknown_outcome")
            monkeypatch.setattr(
                drafter._creation_calls[arguments["job_ref"]], "fail", lambda **kw: None
            )
            raise IdeaSkillUnavailable("protected_creation_active")
        valid, _native, out = orig_invoke(**arguments)
        bad = copy.deepcopy(valid)
        bad["coverage"].append(copy.deepcopy(bad["coverage"][0]))
        return bad, "native-parent", ""

    monkeypatch.setattr(drafter, "_invoke", broken_on_repair)
    assert runtime.deepfetch.process_once() is True

    failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert failed["deepfetch"]["status"] == "failed"
    assert failed["deepfetch"]["preparation"]["operation_state"] == broken_state
    assert failed["deepfetch"]["preparation"]["retry_permitted"] is False
    response = retry(client, headers, initialization, failed, key="retry-blocked-" + broken_state)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "protected_creation_unknown_outcome"
    assert provider.requests == []


def test_direct_route_and_manual_creation_repair_single_validation_failure(tmp_path, monkeypatch):
    import copy
    from test_public_first_question_deepfetch import _deepfetch_draft
    from test_public_manual_reference_creation import manual_reference_runtime, manual_register
    from test_public_reference_creation import register, reference_runtime

    # 1. Direct route quest initialization
    direct_src = tmp_path / "direct_src"
    direct_src.mkdir()
    (direct_src / "note.txt").write_text("Original16 applies cleanly.", encoding="utf-8")
    runtime_d, adapter_d = reference_runtime(tmp_path / "direct_rt", selection="both")
    client_d, headers_d = _authenticate(runtime_d)
    try:
        created = client_d.post("/api/v1/quest-initializations", headers=_write_headers(headers_d, "d-open"), json={}).json()
        init_id = created["initialization_id"]
        register(client_d, headers_d, runtime_d, created, direct_src, "d-mat")
        compute = client_d.post(f"/api/v1/quest-initializations/{init_id}/compute-probe",
            headers=_write_headers(headers_d, "d-compute"),
            json={"selected_device_uuids": ["GPU-deepfetch-1"]}).json()
        draft_payload = _deepfetch_draft(compute)
        draft_payload["route"] = "direct"
        revised_resp = client_d.put(f"/api/v1/quest-initializations/{init_id}/draft",
            headers=_write_headers(headers_d, "d-draft"),
            json={"expected_draft_revision": compute["quest_draft"]["revision"],
                  "expected_draft_hash": compute["quest_draft"]["hash"], "draft": draft_payload})
        assert revised_resp.status_code == 200, revised_resp.text
        revised = revised_resp.json()
        orig_d_invoke = adapter_d._invoke
        saved_d = {}

        def direct_faulty_then_repair(**arguments):
            if arguments["operation_name"] == "initialization-understanding":
                if not arguments["job_ref"].endswith(":repair"):
                    valid, _nat, out = orig_d_invoke(**arguments)
                    saved_d["valid"] = copy.deepcopy(valid)
                    bad = copy.deepcopy(valid)
                    bad["coverage"].append(copy.deepcopy(bad["coverage"][0]))
                    return bad, "native-parent", out
                assert arguments["native_session_ref"] == "native-parent"
                adapter_d.calls.append((arguments, adapter_d._creation_calls[arguments["job_ref"]]))
                return copy.deepcopy(saved_d["valid"]), "native-parent", ""
            return orig_d_invoke(**arguments)

        monkeypatch.setattr(adapter_d, "_invoke", direct_faulty_then_repair)
        queued = client_d.post(f"/api/v1/quest-initializations/{init_id}/proposal-generations",
            headers=_write_headers(headers_d, "d-gen"),
            json={"expected_draft_revision": revised["quest_draft"]["revision"],
                  "expected_draft_hash": revised["quest_draft"]["hash"]})
        assert queued.status_code == 202, queued.text
        assert runtime_d.owners.human_collaboration.process_drafting_once() is True
        ready = client_d.get(f"/api/v1/quest-initializations/{init_id}").json()
        assert ready["proposal"]["status"] == "current"
        assert ready["creation_basis"]["freshness"] == "current"
    finally:
        client_d.close()
        runtime_d.close()

    # 2. Manual question creation
    manual_src = tmp_path / "manual_src"
    manual_src.mkdir()
    (manual_src / "note.txt").write_text("Original16 manual note.", encoding="utf-8")
    runtime_m, adapter_m, anchor = manual_reference_runtime(tmp_path / "manual_rt", selection="both")
    client_m, headers_m = _authenticate(runtime_m)
    try:
        _, quest, parent = anchor
        opened = client_m.post("/api/v1/manual-question-creations",
            headers=_write_headers(headers_m, "m-open"),
            json={"quest_ref": quest, "parent_question_ref": parent}).json()
        ctx_ref = opened["context_ref"]
        manual_register(runtime_m, client_m, headers_m, opened, manual_src, "m-mat")
        orig_m_invoke = adapter_m._invoke
        saved_m = {}

        def manual_faulty_then_repair(**arguments):
            if arguments["operation_name"] == "initialization-understanding":
                if not arguments["job_ref"].endswith(":repair"):
                    valid, _nat, out = orig_m_invoke(**arguments)
                    saved_m["valid"] = copy.deepcopy(valid)
                    bad = copy.deepcopy(valid)
                    bad["coverage"].append(copy.deepcopy(bad["coverage"][0]))
                    return bad, "native-parent", out
                assert arguments["native_session_ref"] == "native-parent"
                adapter_m.calls.append((arguments, adapter_m._creation_calls[arguments["job_ref"]]))
                return copy.deepcopy(saved_m["valid"]), "native-parent", ""
            return orig_m_invoke(**arguments)

        monkeypatch.setattr(adapter_m, "_invoke", manual_faulty_then_repair)
        understood = client_m.post(f"/api/v1/manual-question-creations/{ctx_ref}/understanding",
            headers=_write_headers(headers_m, "m-understand"), json={})
        assert understood.status_code == 200, understood.text
        assert understood.json()["creation_basis"]["freshness"] == "current"
    finally:
        client_m.close()
        runtime_m.close()
