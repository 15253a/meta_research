"""Keep an accepted creation Companion's native history boundary verified.

Host-direct creation writes rollouts directly to the active account home.
"""
import json

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict


def ensure_companion_native_handoff(adapter, binding, native: str) -> None:
    roots = adapter._workspaces
    if roots is None:
        return
    location = binding.location
    if location.root_kind != "companion" or location.quest_ref is None or location.context_generation is not None:
        return
    human = roots._hc
    facts = human.query_companion_work_context(location.root_session_ref)
    if (facts is None or facts["quest_ref"] != location.quest_ref
            or facts["scope_ref"] != "quest:" + location.quest_ref or facts["status"] != "open"):
        raise OwnerConflict("companion_native_handoff_scope_invalid")
    expected = roots.bind_companion_session(facts["scope_ref"], location.root_session_ref).location
    if (expected.workspace_ref, expected.directory) != (location.workspace_ref, location.directory):
        raise OwnerConflict("companion_native_handoff_scope_invalid")
    initialization = human.query_quest_creation(facts["initialization_id"])
    if initialization["status"] != "completed" or initialization["quest_ref"] != location.quest_ref:
        raise OwnerConflict("companion_native_handoff_scope_invalid")
    with human._database.read() as connection:
        preparation = connection.execute(text("SELECT session_ref,native_session_ref FROM hc_intent_drafting_sessions "
            "WHERE initialization_id=:initialization"), {"initialization": facts["initialization_id"]}).one()
        if preparation.session_ref != facts["preparation_root_session_ref"]:
            raise OwnerConflict("companion_native_handoff_scope_invalid")
        # New native generations have their own ordinary history; only the
        # explicitly inherited creation identity needs this custody boundary.
        if native != preparation.native_session_ref:
            return
        operations = connection.execute(text("SELECT workspace_ref,anchor_json,state FROM hc_creation_material_operations "
            "WHERE root_session_ref=:root"), {"root": preparation.session_ref}).all()
    if not operations:
        return  # A creation that never used creation material operations already used this home.
    prepared = roots._initialization_location(facts["initialization_id"], preparation.session_ref)
    if any(row.workspace_ref != prepared.workspace_ref
            or json.loads(row.anchor_json).get("kind") != "quest_initialization"
            or json.loads(row.anchor_json).get("ref") != facts["initialization_id"]
            for row in operations):
        raise OwnerConflict("companion_native_handoff_scope_invalid")
    if any(row.state not in {"sealed", "failed"} for row in operations):
        raise OwnerConflict("companion_native_handoff_unsealed")
    return
