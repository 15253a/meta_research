"""Before/After contract tests for r9 Ticket #09 Q3-slim capability_authorization."""
from __future__ import annotations

from meta_research.semantic_owner_gateway import (
    _resolve_reconcile_effect_id,
    _root_human_request_open_input_schema,
    _root_human_request_resolution,
)


def test_human_request_open_schema_has_q3_slim_capability_authorization_branch() -> None:
    schema = _root_human_request_open_input_schema()
    assert "oneOf" in schema
    branches = schema["oneOf"]
    assert isinstance(branches, list) and len(branches) >= 2
    slim_branches = [
        b for b in branches
        if isinstance(b, dict)
        and set(b.get("required", ())) == {"request_kind", "target_ref"}
    ]
    assert len(slim_branches) == 1
    slim = slim_branches[0]
    assert set(slim["properties"]) == {"request_kind", "target_ref", "reason", "effect_id"}
    assert slim["additionalProperties"] is False


def test_effects_reconcile_derives_cap_auth_effect_id_from_target_ref() -> None:
    effect_id = _resolve_reconcile_effect_id(
        {"operation_id": "human_request.open", "target_ref": "target_hr_42"}
    )
    assert effect_id == "cap-auth:target_hr_42"


def test_root_human_request_resolution_includes_declined_status() -> None:
    request = {
        "status": "declined",
        "evaluation": {
            "response_refs": ["resp_1"],
            "accepted_evidence_refs": [],
            "reason": {"code": "human_declined", "detail": "Too risky for cluster"},
        },
        "disposition": {"decision": "declined"},
        "responses": [
            {
                "response_ref": "resp_1",
                "decision": "declined",
                "facts": {},
                "note": "Too risky for cluster",
            }
        ],
    }
    resolution = _root_human_request_resolution(request)
    assert resolution is not None
    assert resolution["decision"] == "declined"
    assert "Too risky for cluster" in resolution["note"]
