import copy
import hashlib
import os

from fastapi.testclient import TestClient
import pytest

from meta_research.creation_basis import InitializationUnderstandingRequest, InitializationUnderstandingResult, empty_manifest, empty_understanding
from meta_research.creation_inputs import CreationInputIdentity, OriginalFile, WorkFile
from meta_research.owners.common import OwnerConflict
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS
from meta_research.web import create_app
from test_creation_material_consumption import _call, _open, _value
from test_root_workspace import _make


def _understood(runtime, client, source, key):
    anchor, binding, reference = _open(client, runtime, source, key)
    human, roots = runtime.owners.human_collaboration, runtime.root_workspaces
    inputs = human.creation_material_snapshot(anchor)
    work = roots.protected_creation(binding, inputs, operation_ref=key + "-understand")
    (work.work_directory / "result.txt").write_bytes(b"result 25\n")
    work.completed_handoff()
    access = work.channel()
    class Connection:
        token = access.token
    gateway = runtime.harnesses._gateway
    listing = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0], reference_ref=reference["reference_ref"]))
    entry = next(item for item in listing["entries"] if item.get("name") == "note.txt") if source.is_dir() else listing["entries"][0]
    path = "note.txt" if source.is_dir() else ""
    page = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[1],
        reference_ref=reference["reference_ref"], path=path, observation_ref=entry["observation"]["observation_ref"], max_bytes=65536))
    identity = work.seal()
    citation = {"witness_ref": page["read_witness"]["witness_ref"], "location": "note lines 1-2"}
    understanding = empty_understanding()
    understanding["coverage"] = [{"material_key": reference["reference_ref"], "kind": "partial" if source.is_dir() else "read",
        "read_ranges": [citation], "unread_description": "Other files were not read." if source.is_dir() else ""}]
    understanding["claims_and_conditions"] = [{"ref": "observation", "text": "The original reports 16, while the trial reports 25.",
        "kind": "reported_work", "conditions": ["Small program only."], "sources": [citation]}]
    request = InitializationUnderstandingRequest(anchor.ref, anchor.draft_revision, anchor.draft_hash,
        {}, empty_manifest(), work.operation.operation_ref, binding.location.root_session_ref, None, inputs=inputs)
    return request, understanding, identity, work, reference, entry, binding


@pytest.mark.parametrize("selection", ["original", "result", "both", "neither"])
def test_exact_original_result_selection_custody_and_small_projection(tmp_path, selection):
    source = tmp_path / "original"
    source.mkdir()
    original = b"original 16\n"
    (source / "note.txt").write_bytes(original)
    with (source / "large.bin").open("wb") as stream:
        stream.truncate(4 * 1024**3)
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request, value, identity, work, ref, entry, binding = _understood(runtime, client, source, selection)
            if selection in {"original", "both"}:
                value["selection"].append({"source": OriginalFile(ref["reference_ref"], "note.txt", entry["observation"]["observation_ref"]).as_dict(),
                    "custody": "managed", "reason": "Retain the supplied measurement."})
            if selection in {"result", "both"}:
                value["selection"].append({"source": WorkFile(work.work_ref, "result.txt").as_dict(),
                    "custody": "linked_local", "reason": "Retain the explicitly selected trial result."})
            memory = runtime.owners.research_memory.creation_bases
            os.symlink(source, work.work_directory / "external-original")
            (work.binding.directory / "companion-kept.txt").write_text("Other Companion state.")
            if selection == "neither":
                from sqlalchemy import text
                with memory._database.write() as connection:
                    connection.execute(text("INSERT INTO hc_creation_material_copies "
                        "(effect_key,operation_ref,fence_ref,request_hash,state) VALUES ('pending-copy',:operation,:fence,:hash,'pending')"),
                        {"operation": work.operation.operation_ref, "fence": work.operation.fence_ref, "hash": "0" * 64})
            basis = memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))
            if selection == "neither":
                assert work.work_directory.exists()
                assert work.cleanup_after_acceptance(basis) == {"status": "retained", "reason": "creation_copy_pending"}
                with memory._database.write() as connection:
                    connection.execute(text("UPDATE hc_creation_material_copies SET state='failed' WHERE effect_key='pending-copy'"))
                assert work.cleanup_after_acceptance(basis) == {"status": "cleaned"}
            assert not work.work_directory.exists()
            assert (work.binding.directory / "companion-kept.txt").read_text() == "Other Companion state."
            assert work.cleanup_after_acceptance(basis) == {"status": "cleaned"}
            selected = [item for item in basis["sources"] if item["binding"] is not None]
            assert len(selected) == len(value["selection"])
            assert CreationInputIdentity.from_dict(basis["input_identity"]) == identity
            assert memory.prepared(request.initialization_id, request.draft_revision, request.draft_hash, request.inputs)["basis_hash"] == basis["basis_hash"]
            assert memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))["basis_ref"] == basis["basis_ref"]
            for item in selected:
                expected = original if item["source"]["kind"] == "original_file" else b"result 25\n"
                assert memory.read_source(basis, item["material_key"])["content"] == expected
                assert item["sha256"] == hashlib.sha256(expected).hexdigest()
                assert item["intake_state"] == "accepted"
            projected = memory.project(basis, None, binding)
            assert {item["path"].rsplit("/", 1)[-1] for item in projected["manifest"]} == {"basis.json", "understanding.json", "sources.json"}
            assert not list(binding.directory.glob(".creation-context/sources/*"))
            assert (source / "note.txt").read_bytes() == original
            assert (source / "large.bin").stat().st_blocks == 0
            assert not list(work.binding.directory.rglob("large.bin"))
            copied_value = copy.deepcopy(value)
            copied_value["claims_and_conditions"][0]["sources"][0]["witness_ref"] = "other-session"
            with pytest.raises(OwnerConflict, match="creation_understanding_invalid"):
                memory.accept_reference_prepared(request, InitializationUnderstandingResult(copied_value, input_identity=identity, work=work))
            (source / "note.txt").write_bytes(b"changed 36\n")
            assert memory.prepared(request.initialization_id, request.draft_revision, request.draft_hash, request.inputs) is None
    finally:
        runtime.close()


def test_selected_original_linked_custody_reports_drift_and_work_symlink_is_refused(tmp_path):
    source = tmp_path / "original.txt"
    source.write_bytes(b"original 16\n")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request, value, identity, work, ref, entry, _ = _understood(runtime, client, source, "linked")
            value["selection"] = [{"source": OriginalFile(ref["reference_ref"], "", entry["observation"]["observation_ref"]).as_dict(),
                "custody": "linked_local", "reason": "Keep the exact original locator."}]
            memory = runtime.owners.research_memory.creation_bases
            os.symlink(source, work.work_directory / "unsafe.txt")
            with pytest.raises(OwnerConflict, match="creation_work_unsafe"):
                work.retain_source(WorkFile(work.work_ref, "unsafe.txt").as_dict())
            basis = memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))
            selected = next(item for item in basis["sources"] if item["binding"] is not None)
            assert memory.read_source(basis, selected["material_key"])["content"] == b"original 16\n"
            assert source.read_bytes() == b"original 16\n"
            source.write_bytes(b"changed 36\n")
            with pytest.raises(OwnerConflict):
                memory.read_source(basis, selected["material_key"])
    finally:
        runtime.close()


def test_pending_selected_intake_retains_sealed_work_for_recovery(tmp_path, monkeypatch):
    source = tmp_path / "original.txt"
    source.write_bytes(b"original 16\n")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request, value, identity, work, _, _, _ = _understood(runtime, client, source, "pending-intake")
            value["selection"] = [{"source": WorkFile(work.work_ref, "result.txt").as_dict(),
                "custody": "managed", "reason": "Retain only after formal intake completes."}]
            memory = runtime.owners.research_memory.creation_bases
            monkeypatch.setattr(memory._owner, "_process_asset_job", lambda *args, **kwargs: None)
            with pytest.raises(OwnerConflict, match="creation_source_not_accepted"):
                memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))
            assert (work.work_directory / "result.txt").read_bytes() == b"result 25\n"
            assert memory.prepared(request.initialization_id, request.draft_revision, request.draft_hash, request.inputs) is None
            assert source.read_bytes() == b"original 16\n"
    finally:
        runtime.close()


def test_validation_error_details_distinguish_duplicate_coverage_and_unresolved_witness(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "note.txt").write_bytes(b"original 16\n")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request, value, identity, work, ref, _, _ = _understood(runtime, client, source, "err-details")
            memory = runtime.owners.research_memory.creation_bases

            dup_cov = copy.deepcopy(value)
            dup_cov["coverage"].append(copy.deepcopy(dup_cov["coverage"][0]))
            with pytest.raises(OwnerConflict, match="creation_understanding_invalid") as cov_err:
                memory.accept_reference_prepared(
                    request, InitializationUnderstandingResult(dup_cov, input_identity=identity, work=work)
                )
            assert isinstance(cov_err.value.details, dict)
            assert cov_err.value.details.get("error_type") == "ValueError"
            assert "duplicate" in str(cov_err.value.details.get("reason", "")).lower()
            assert ref["reference_ref"] in str(cov_err.value.details.get("reason", ""))

            bad_witness = copy.deepcopy(value)
            bad_witness["work_already_done"] = [{
                "ref": "work-bad-ref",
                "text": "Checked calibration note.",
                "kind": "reported_work",
                "conditions": ["Host inspection"],
                "sources": [{"witness_ref": "host:" + ref["reference_ref"][:-5], "location": "note.txt:1"}],
            }]
            with pytest.raises(OwnerConflict, match="creation_understanding_invalid") as wit_err:
                memory.accept_reference_prepared(
                    request, InitializationUnderstandingResult(bad_witness, input_identity=identity, work=work)
                )
            assert isinstance(wit_err.value.details, dict)
            assert "work_already_done" in str(wit_err.value.details.get("reason", ""))
            assert "witness source" in str(wit_err.value.details.get("reason", ""))
    finally:
        runtime.close()


def test_accept_reference_prepared_merges_prior_consumed_witnesses(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "note.txt").write_bytes(b"original 16\n")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request1, value, identity1, work1, _, _, binding = _understood(runtime, client, source, "merge-prior")
            assert len(identity1.consumed) == 1
            assert work1.work_directory.exists()

            work2 = runtime.root_workspaces.protected_creation(
                binding, request1.inputs, operation_ref=request1.job_ref + ":repair"
            )
            work2.completed_handoff()
            identity2 = work2.seal()
            assert identity2.consumed == ()
            assert work2.work_directory.exists()

            request2 = InitializationUnderstandingRequest(
                request1.initialization_id,
                request1.draft_revision,
                request1.draft_hash,
                request1.draft,
                request1.manifest,
                work2.operation.operation_ref,
                request1.root_session_ref,
                "native-parent",
                inputs=request1.inputs,
            )
            memory = runtime.owners.research_memory.creation_bases
            basis = memory.accept_reference_prepared(
                request2,
                InitializationUnderstandingResult(value, input_identity=identity2, work=work2),
                prior_consumed=identity1.consumed,
                prior_works=(work1,),
            )
            assert basis["input_identity"]["consumed"] == [item.as_dict() for item in identity1.consumed]
            assert not work1.work_directory.exists()
            assert not work2.work_directory.exists()
            memory.require_current(basis)
            projected = memory.project(basis, None, binding)
            assert projected["manifest"]
    finally:
        runtime.close()
