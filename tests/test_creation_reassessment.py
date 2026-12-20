"""Shared material-reading helper retained for test_public_reference_creation.py.

The retired statement-level Diff reassessment tests were removed in Ticket #05;
diff-less Reassessment behavior is covered in tests/test_r9_t05_creation_deepfetch_contract.py.
"""
from meta_research.creation_basis import (
    InitializationUnderstandingRequest,
    empty_manifest,
)
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS
from test_creation_material_consumption import _call, _value
from test_creation_material_copy import _native


def read_materials(runtime, binding, inputs, operation_ref, reference, paths):
    work = runtime.root_workspaces.protected_creation(binding, inputs, operation_ref=operation_ref)
    assert _native(work, "true").returncode == 0
    access = work.channel()

    class Connection:
        token = access.token

    gateway = runtime.harnesses._gateway
    listing = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0], reference_ref=reference))
    citations = {}
    for path in paths:
        entry = next(item for item in listing["entries"] if item.get("name") == path)
        page = _value(
            _call(
                gateway,
                Connection(),
                CREATION_MATERIAL_OPERATION_IDS[1],
                reference_ref=reference,
                path=path,
                observation_ref=entry["observation"]["observation_ref"],
                max_bytes=65536,
            )
        )
        citations[path] = {"witness_ref": page["read_witness"]["witness_ref"], "location": path}
    identity = work.seal()
    request = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Compare the measurements."},
        empty_manifest(),
        operation_ref,
        binding.location.root_session_ref,
        None,
        inputs=inputs,
    )
    return request, work, identity, citations
