"""Related Question facts owned by RG, recorded by Idea, Plan, Bundle, or Reasoning runs."""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from sqlalchemy import text

from meta_research.research_content import _reading_quest
from meta_research.owners.common import OwnerConflict, canonical_hash, new_ref
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    bind_page,
    canonical_reader,
    page_envelope,
    summary_head,
    with_reader_quest,
)
from meta_research.root_capabilities import ROOT_AGENT_KINDS
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

QUESTION_RELATION_OPERATION_IDS = (
    "research_graph.question_relations.read",
    "research_graph.question_relations.record",
)

QUESTION_HISTORY_OPERATION_ID = "research_graph.question_history.read"

QUESTION_RELATION_WRITER_ROOT_KINDS = ("idea", "plan", "bundle", "reasoning")
SYMMETRIC_QUESTION_RELATION_KINDS = frozenset({"related", "overlaps", "competes"})
DIRECTED_QUESTION_RELATION_KINDS = frozenset({"depends_on", "subquestion_of", "refines", "supersedes"})
QUESTION_RELATION_KINDS = (
    "related",
    "overlaps",
    "competes",
    "depends_on",
    "subquestion_of",
    "refines",
    "supersedes",
)


def _relation_hash_payload(payload: dict[str, object], kind: str) -> dict[str, object]:
    base = {
        key: payload[key]
        for key in (
            "quest_ref",
            "source_run_ref",
            "source_request_ref",
            "effect_id",
            "left_question_ref",
            "right_question_ref",
            "notes",
        )
    }
    if kind != "related":
        base["kind"] = kind
    return base


class QuestionRelationOwnerMixin:
    def record_question_relation(self, *, quest_ref, source_run_ref, effect_id,
                                 left_question_ref, right_question_ref, notes,
                                 kind="related", source_stage=None):
        if (not isinstance(effect_id, str) or not 1 <= len(effect_id) <= 128
            or not isinstance(notes, str) or not notes.strip() or len(notes) > 8000
            or not isinstance(left_question_ref, str) or not isinstance(right_question_ref, str)):
            raise OwnerConflict("question_relation_invalid")
        if not isinstance(kind, str) or kind not in QUESTION_RELATION_KINDS:
            raise OwnerConflict("question_relation_invalid", {
                "fields": ["kind"],
                "message": f"Relation kind must be one of {', '.join(QUESTION_RELATION_KINDS)}.",
                "correction": "Choose a supported relation kind (default 'related').",
            })
        if left_question_ref == right_question_ref:
            raise OwnerConflict("question_relation_invalid", {
                "fields": ["left_question_ref", "right_question_ref"],
                "message": "The two Question references must be different.",
                "correction": "Select two existing Questions; do not invent one for this relation.",
            })
        if kind in SYMMETRIC_QUESTION_RELATION_KINDS:
            left_question_ref, right_question_ref = sorted((left_question_ref, right_question_ref))
        payload = {"quest_ref": quest_ref, "source_run_ref": source_run_ref,
                   "effect_id": effect_id, "left_question_ref": left_question_ref,
                   "right_question_ref": right_question_ref, "notes": notes}
        with self._database.fenced_write() as connection:
            source = connection.execute(text(
                "SELECT r.request_ref, r.stage FROM ar_stage_runs r JOIN ae_stage_run_requests q "
                "ON q.request_ref=r.request_ref WHERE r.run_ref=:source_run_ref "
                "AND r.stage IN ('idea', 'plan', 'bundle', 'reasoning') AND q.quest_ref=:quest_ref"
            ), payload).first()
            if source is None or (source_stage is not None and source.stage != source_stage):
                raise OwnerConflict("question_relation_source_invalid")
            payload["source_request_ref"] = source.request_ref
            digest = canonical_hash(_relation_hash_payload(payload, kind))
            previous = connection.execute(text("SELECT * FROM rg_question_relations WHERE source_run_ref=:source_run_ref AND effect_id=:effect_id"), payload).first()
            if previous is not None:
                result = _relation(previous)
                if result["content_hash"] != digest or result["kind"] != kind:
                    raise OwnerConflict("question_relation_identity_conflict")
                return result
            for question_ref in (left_question_ref, right_question_ref):
                question = _question(self, question_ref)
                if question is None or question.quest_ref != quest_ref:
                    raise OwnerConflict("question_relation_question_unbound")
            values = {**payload, "source_request_ref": source.request_ref,
                      "relation_ref": new_ref("question_relation"), "content_hash": digest,
                      "created_at": time.time()}
            connection.execute(text(
                "INSERT INTO rg_question_relations (relation_ref,quest_ref,left_question_ref,right_question_ref,"
                "source_run_ref,source_request_ref,effect_id,notes,relation_kind,content_hash,created_at) VALUES "
                "(:relation_ref,:quest_ref,:left_question_ref,:right_question_ref,:source_run_ref,"
                ":source_request_ref,:effect_id,:notes,:relation_kind,:content_hash,:created_at)"),
                {**values, "relation_kind": kind})
            self._feed.record(connection, "research_graph.question_relation_recorded",
                              {key: values[key] for key in ("relation_ref", "quest_ref", "left_question_ref", "right_question_ref", "source_run_ref")})
        return {**values, "kind": kind}

    def query_question_relations(self, *, quest_ref, question_ref=None, offset=0, limit=20,
                                 source_run_ref=None, effect_id=None, query_revision=None):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 25:
            raise OwnerConflict("question_relation_page_invalid")
        parameters = {"quest_ref": quest_ref, "question_ref": question_ref, "offset": offset,
                      "limit_plus_one": limit + 1, "source_run_ref": source_run_ref, "effect_id": effect_id}
        where = "quest_ref=:quest_ref"
        if question_ref is not None:
            question = _question(self, question_ref)
            if question is None or question.quest_ref != quest_ref:
                raise OwnerConflict("question_relation_question_unbound")
            where += " AND (left_question_ref=:question_ref OR right_question_ref=:question_ref)"
        if effect_id is not None:
            where += " AND source_run_ref=:source_run_ref AND effect_id=:effect_id"
        with self._database.read_snapshot() as connection:
            revisions = connection.execute(text("SELECT relation_ref,content_hash FROM rg_question_relations WHERE "
                + where + " ORDER BY relation_ref"), parameters).all()
            token = bind_page({"operation": "question_relations", "quest_ref": quest_ref,
                               "question_ref": question_ref, "source_run_ref": source_run_ref,
                               "effect_id": effect_id}, [list(row) for row in revisions],
                              offset=offset, query_revision=query_revision)
            rows = connection.execute(text("SELECT * FROM rg_question_relations WHERE " + where
                + " ORDER BY created_at,relation_ref LIMIT :limit_plus_one OFFSET :offset"), parameters).all()
        total = len(revisions)
        items = [_relation(row) for row in rows[:limit]]
        next_offset = offset + limit if len(rows) > limit and offset + len(items) < total else None
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=token,
            offset_unit="items",
        )


def _relation(row):
    value = dict(row._mapping)
    kind = value.pop("relation_kind", "related")
    if not isinstance(kind, str) or kind not in QUESTION_RELATION_KINDS:
        raise OwnerConflict("question_relation_content_invalid")
    payload = _relation_hash_payload(value, kind)
    if canonical_hash(payload) != value["content_hash"]:
        raise OwnerConflict("question_relation_content_invalid")
    return {**value, "kind": kind}


def _question(owner, question_ref):
    try:
        # Accepted history remains usable after a Question is temporarily put
        # aside. This public read already verifies the original RG acceptance.
        return owner.query_question_history_by_ref(question_ref)
    except OwnerConflict as error:
        if error.code in {"question_lifecycle_not_found", "question_not_found"}:
            raise OwnerConflict("question_relation_question_unbound") from error
        raise


def _read_scope(agent_runtime, context, *, allowed_root_kinds=None, reconcile=False):
    """Verify a bound Root's scope; reads admit any root, effects pass stage roots."""
    allowed = ROOT_AGENT_KINDS if allowed_root_kinds is None else allowed_root_kinds
    if context.root_kind not in allowed:
        raise OwnerConflict("question_relation_scope_invalid")
    verify = (
        agent_runtime.verify_root_agent_human_request_reconcile_scope
        if reconcile
        else agent_runtime.verify_root_agent_runtime_scope
    )
    scope = verify(
        root_kind=context.root_kind, run_ref=context.run_ref,
        attempt_ref=context.attempt_ref, root_session_ref=context.root_session_ref,
        fence_ref=context.fence_ref, runtime_binding_hash=context.capability_binding_hash)
    quest_ref = scope.get("quest_ref")
    if not isinstance(quest_ref, str) or not quest_ref:
        raise OwnerConflict("question_relation_scope_invalid")
    return quest_ref


def question_creation_basis_descriptor(research_graph, research_memory, *, quest_ref, question_ref, source_quest_ref=None):
    basis_ref_info = None
    creation_bases = getattr(research_memory, "creation_bases", None) if research_memory is not None else None
    if creation_bases is not None:
        basis = creation_bases.for_question(question_ref, quest_ref)
        if basis is not None:
            basis_ref_info = creation_bases.reference(basis)
    else:
        with research_graph._database.read() as connection:
            row = connection.execute(text(
                "SELECT binding_json FROM rm_question_creation_bases WHERE question_ref=:question AND quest_ref=:quest"
            ), {"question": question_ref, "quest": quest_ref}).first()
        if row is not None:
            basis_ref_info = json.loads(row.binding_json).get("basis")
    if basis_ref_info is None:
        return None
    reader = canonical_reader(
        "research_memory.creation_basis.read",
        {
            "basis_ref": basis_ref_info["basis_ref"],
            "expected_basis_hash": basis_ref_info["basis_hash"],
            "view": "understanding",
        },
        source_quest_ref=source_quest_ref,
    )
    return {
        "basis_ref": basis_ref_info["basis_ref"],
        "basis_hash": basis_ref_info["basis_hash"],
        "kind": basis_ref_info["kind"],
        "reader": reader,
    }


def _with_source_quest_ref(reader: dict, quest_ref: str) -> dict:
    return with_reader_quest(reader, quest_ref)


def question_history_operations(*, research_graph, agent_runtime, human_collaboration=None, research_memory=None):
    def read(context, arguments):
        try:
            quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=arguments.get("source_quest_ref"),
                human_collaboration=human_collaboration)
            question = research_graph.query_question_history_by_ref(
                arguments["question_ref"])
            if question is None or question.quest_ref != quest_ref:
                return {"status": "not_visible", "question": None, "items": []}
            # Reads deliberately include pruned questions; history stays exact.
            from meta_research.historical_research import discover_question_cycles
            history = discover_question_cycles(
                research_graph, quest_ref=question.quest_ref, question_ref=question.question_ref,
                offset=arguments.get("offset", 0), limit=arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT),
                query_revision=arguments.get("query_revision"))
            if arguments.get("source_quest_ref") is not None:
                for cycle in history["items"]:
                    if isinstance(cycle.get("reader"), dict):
                        cycle["reader"] = _with_source_quest_ref(cycle["reader"], quest_ref)
                    for stage in cycle["stages"]:
                        for key in ("reader", "basis_reader"):
                            if key in stage:
                                stage[key] = _with_source_quest_ref(stage[key], quest_ref)
                    for target_commit in cycle.get("target_commits", ()):
                        if "reader" in target_commit and isinstance(target_commit["reader"], dict):
                            target_commit["reader"] = _with_source_quest_ref(target_commit["reader"], quest_ref)
            creation_basis = question_creation_basis_descriptor(
                research_graph,
                research_memory,
                quest_ref=question.quest_ref,
                question_ref=question.question_ref,
                source_quest_ref=quest_ref if arguments.get("source_quest_ref") is not None else None,
            )
            return {"status": "accepted", "question": asdict(question), "creation_basis": creation_basis, **history}
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    return SemanticOperation(
        semantic_operation_id=QUESTION_HISTORY_OPERATION_ID, owning_module="research_graph",
        description="Companion may select another HC-authorized source_quest_ref and carry it when following returned readers. Read one accepted Question of this Quest (including a question set aside), its attached creation_basis reader when present, and a bounded page of historical Cycles (offset/limit, default 20, max 25, next_offset == null ends). Each Cycle lists stage dispositions and canonical {\"operation_id\", \"arguments\"} readers. Optional query_revision (qrev_) detects changed scope/Owner facts; Bundle readers resolve stored AE closures independent of current Sessions.",
        input_schema={"type": "object", "properties": {
            "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
            "question_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_PAGE_LIMIT, "default": DEFAULT_LIST_PAGE_LIMIT}},
            "required": ["question_ref"], "additionalProperties": False},
        output_schema={"type": "object"}, access_mode="read",
        handler=lambda context, arguments: read(context, arguments))


def reconcile_question_relation(
    *, research_graph, agent_runtime, context, effect_id: str
) -> dict[str, object]:
    try:
        quest_ref = _read_scope(
            agent_runtime,
            context,
            allowed_root_kinds=QUESTION_RELATION_WRITER_ROOT_KINDS,
            reconcile=True,
        )
        result = research_graph.query_question_relations(
            quest_ref=quest_ref,
            source_run_ref=context.run_ref,
            effect_id=effect_id,
        )
        return {
            "status": "recorded" if result["items"] else "not_found",
            "relation": result["items"][0] if result["items"] else None,
        }
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def question_relation_operations(*, research_graph, agent_runtime, human_collaboration=None):
    def invoke(action, context, arguments):
        try:
            arguments = dict(arguments)
            quest_ref = (_reading_quest(agent_runtime, context, source_quest_ref=arguments.pop("source_quest_ref", None),
                human_collaboration=human_collaboration) if action == "read" else
                _read_scope(agent_runtime, context, allowed_root_kinds=QUESTION_RELATION_WRITER_ROOT_KINDS,
                            reconcile=False))
            if action == "record":
                return research_graph.record_question_relation(quest_ref=quest_ref,
                    source_run_ref=context.run_ref, source_stage=context.root_kind, **arguments)
            return research_graph.query_question_relations(quest_ref=quest_ref, **arguments)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
    ref = {"type": "string", "minLength": 1, "maxLength": 96}
    effect = {"type": "string", "minLength": 1, "maxLength": 128}
    schemas = (
        {"type": "object", "properties": {"source_quest_ref": ref, "question_ref": ref,
         "offset": {"type": "integer", "minimum": 0, "default": 0},
         "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_PAGE_LIMIT, "default": DEFAULT_LIST_PAGE_LIMIT},
         "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN}}, "additionalProperties": False},
        {"type": "object", "properties": {"effect_id": effect, "left_question_ref": ref,
         "right_question_ref": ref, "kind": {"type": "string", "enum": list(QUESTION_RELATION_KINDS)},
         "notes": {"type": "string", "minLength": 1, "maxLength": 8000}},
         "required": ["effect_id", "left_question_ref", "right_question_ref", "notes"], "additionalProperties": False},
    )
    descriptions = (
        "Companion may select another HC-authorized source_quest_ref. Read a page of related accepted Questions in this Quest, optionally focused on one Question. Continue with next_offset and query_revision; restart if the query or scoped Owner facts changed.",
        "Record a typed Question relation (related, overlaps, competes, depends_on, subquestion_of, refines, supersedes) and concise explanation, using exact accepted refs. For directed kinds, left_question_ref relates to right_question_ref in order. An Idea, Plan, Bundle, or Reasoning stage run supplies provenance; effect_id has stable retry identity. Reconcile unknown outcomes via effects.reconcile.",
    )
    return tuple(SemanticOperation(semantic_operation_id=operation, owning_module="research_graph",
        description=description, input_schema=schema, output_schema={"type": "object"},
        access_mode="effect" if action == "record" else "read",
        reconciliation_operation_id="effects.reconcile" if action == "record" else None,
        handler=lambda context, arguments, action=action: invoke(action, context, arguments))
        for operation, schema, description, action in zip(QUESTION_RELATION_OPERATION_IDS,
            schemas, descriptions, ("read", "record")))
