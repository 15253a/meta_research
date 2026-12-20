import copy
import os

from fastapi.testclient import TestClient
import pytest

from meta_research.creation_basis import (
    InitializationUnderstandingRequest,
    InitializationUnderstandingResult,
    empty_manifest,
    empty_understanding,
)
from meta_research.creation_inputs import CreationInputIdentity, WorkFile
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
    _value(
        _call(
            gateway,
            Connection(),
            CREATION_MATERIAL_OPERATION_IDS[1],
            reference_ref=reference["reference_ref"],
            path=path,
            observation_ref=entry["observation"]["observation_ref"],
            max_bytes=65536,
        )
    )
    identity = work.seal()
    understanding = empty_understanding()
    understanding["materials"] = [{
        "material_key": reference["reference_ref"],
        "read_status": "partial" if source.is_dir() else "read",
        "summary": "Read note.txt.",
        "unread_scope": "Other files were not read." if source.is_dir() else "",
    }]
    understanding["key_findings"] = [{
        "text": "The original reports 16, while the trial reports 25.",
        "kind": "observed",
        "sources": [{"material_key": reference["reference_ref"], "location": "note lines 1-2"}],
    }]
    request = InitializationUnderstandingRequest(
        anchor.ref,
        anchor.draft_revision,
        anchor.draft_hash,
        {},
        empty_manifest(),
        work.operation.operation_ref,
        binding.location.root_session_ref,
        None,
        inputs=inputs,
    )
    return request, understanding, identity, work, reference, entry, binding


def test_reference_basis_projects_small_artifacts_cleans_work_and_rejects_forged_key(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    original = b"original 16\n"
    (source / "note.txt").write_bytes(original)
    with (source / "large.bin").open("wb") as stream:
        stream.truncate(4 * 1024**3)
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            request, value, identity, work, _ref, _entry, binding = _understood(runtime, client, source, "small-proj")
            memory = runtime.owners.research_memory.creation_bases
            os.symlink(source, work.work_directory / "external-original")
            (work.binding.directory / "companion-kept.txt").write_text("Other Companion state.")
            from sqlalchemy import text
            with memory._database.write() as connection:
                connection.execute(
                    text(
                        "INSERT INTO hc_creation_material_copies "
                        "(effect_key,operation_ref,fence_ref,request_hash,state) VALUES ('pending-copy',:operation,:fence,:hash,'pending')"
                    ),
                    {"operation": work.operation.operation_ref, "fence": work.operation.fence_ref, "hash": "0" * 64},
                )
            basis = memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))
            assert work.work_directory.exists()
            assert work.cleanup_after_acceptance(basis) == {"status": "retained", "reason": "creation_copy_pending"}
            with memory._database.write() as connection:
                connection.execute(text("UPDATE hc_creation_material_copies SET state='failed' WHERE effect_key='pending-copy'"))
            assert work.cleanup_after_acceptance(basis) == {"status": "cleaned"}
            assert not work.work_directory.exists()
            assert (work.binding.directory / "companion-kept.txt").read_text() == "Other Companion state."
            assert CreationInputIdentity.from_dict(basis["input_identity"]) == identity
            assert memory.prepared(request.initialization_id, request.draft_revision, request.draft_hash, request.inputs)["basis_hash"] == basis["basis_hash"]
            assert memory.accept_reference_prepared(request, InitializationUnderstandingResult(value, input_identity=identity, work=work))["basis_ref"] == basis["basis_ref"]
            projected = memory.project(basis, None, binding)
            assert {item["path"].rsplit("/", 1)[-1] for item in projected["manifest"]} == {"basis.json", "understanding.json", "sources.json"}
            assert not list(binding.directory.glob(".creation-context/sources/*"))
            assert (source / "note.txt").read_bytes() == original
            assert (source / "large.bin").stat().st_blocks == 0
            assert not list(work.binding.directory.rglob("large.bin"))
            copied_value = copy.deepcopy(value)
            copied_value["key_findings"][0]["sources"][0]["material_key"] = "forged-material-key"
            with pytest.raises(OwnerConflict, match="creation_understanding_invalid"):
                memory.accept_reference_prepared(request, InitializationUnderstandingResult(copied_value, input_identity=identity, work=work))
            (source / "note.txt").write_bytes(b"changed 36\n")
            assert memory.prepared(request.initialization_id, request.draft_revision, request.draft_hash, request.inputs) is None
    finally:
        runtime.close()


def test_work_symlink_is_refused(tmp_path):
    source = tmp_path / "original.txt"
    source.write_bytes(b"original 16\n")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            _request, _value, _identity, work, _ref, _entry, _ = _understood(runtime, client, source, "linked")
            os.symlink(source, work.work_directory / "unsafe.txt")
            with pytest.raises(OwnerConflict, match="creation_work_unsafe"):
                work.retain_source(WorkFile(work.work_ref, "unsafe.txt").as_dict())
    finally:
        runtime.close()
