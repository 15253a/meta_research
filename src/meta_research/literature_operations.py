"""Scoped ordinary Literature effects and 3-drawer paper_id reads (zero 64-hex)."""
from __future__ import annotations

from meta_research.environment_operations import _scope
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_content import _reading_quest, read_literature_paper
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    canonical_reader,
)
from meta_research.resource_selections import public_selection_items
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

_PRIVATE_LIT_FIELDS = frozenset(
    {"payload_hash", "receipt", "receipt_hash", "asset_bindings", "reading_bindings"}
)


def _public_literature_record(
    record: dict[str, object] | None, *, source_quest_ref: str | None = None
) -> dict[str, object] | None:
    if record is None:
        return None
    out = {k: v for k, v in record.items() if k not in _PRIVATE_LIT_FIELDS}
    if "selections" in out:
        out["selections"] = public_selection_items(record.get("selections"))
    if isinstance(out.get("record_ref"), str) and out["record_ref"].strip():
        out["paper_id"] = str(out["record_ref"]).strip().lower()
        out["reader"] = canonical_reader(
            "research_graph.literature.read",
            {"paper_id": out["paper_id"]},
            source_quest_ref=source_quest_ref,
        )
    return out


def reconcile_literature_operation(
    *, graph, agent_runtime, context, action: str, effect_id: str
) -> dict[str, object]:
    try:
        scope = _scope(agent_runtime, context, reconcile=True)
        key = "mcp-literature:" + canonical_hash({
            "run_ref": context.run_ref,
            "root_session_ref": context.root_session_ref,
            "root_kind": context.root_kind,
            "action": action,
            "effect_id": effect_id,
        })
        result = graph.reconcile_literature_operation(operation=action, idempotency_key=key)
        if result is not None and result["quest_ref"] != scope["quest_ref"]:
            raise OwnerConflict("literature_quest_scope_invalid")
        return {
            "status": "not_found" if result is None else "accepted",
            "result": _public_literature_record(result),
        }
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def literature_operations(graph, agent_runtime, human_collaboration=None, research_memory=None):
    string = {"type": "string", "minLength": 1, "maxLength": 65536}
    selection_schema = {
        "type": "array",
        "maxItems": 256,
        "items": {
            "type": "object",
            "properties": {
                "version_ref": {"type": "string", "minLength": 1, "maxLength": 1024},
                "path": {"type": ["string", "null"], "maxLength": 4096},
            },
            "required": ["version_ref"],
            "additionalProperties": False,
        },
    }
    schemas = {
        "register": (
            {
                "record_ref": string,
                "title": string,
                "source": string,
                "fulltext_status": {"type": "string", "enum": ["obtained", "abstract_only", "missing"]},
                "selections": selection_schema,
                "metadata": {"type": "object"},
            },
            ["record_ref", "title", "source", "fulltext_status"],
        ),
        "reference": (
            {
                "literature_ref": string,
                "question_ref": string,
                "purpose": string,
                "research_ref": string,
                "reading_summary": {"type": "string", "maxLength": 65536},
                "selections": selection_schema,
            },
            ["literature_ref", "question_ref", "purpose"],
        ),
    }

    def invoke(context, arguments, action, reconcile=False):
        try:
            scope = _scope(agent_runtime, context, reconcile=reconcile)
            key = "mcp-literature:" + canonical_hash({
                "run_ref": context.run_ref,
                "root_session_ref": context.root_session_ref,
                "root_kind": context.root_kind,
                "action": action,
                "effect_id": arguments["effect_id"],
            })
            if reconcile:
                result = graph.reconcile_literature_operation(operation=action, idempotency_key=key)
                if result is not None and result["quest_ref"] != scope["quest_ref"]:
                    raise OwnerConflict("literature_quest_scope_invalid")
            else:
                def verify():
                    if _scope(agent_runtime, context)["quest_ref"] != scope["quest_ref"]:
                        raise OwnerConflict("literature_quest_scope_invalid")
                result = getattr(graph, action + "_literature")(
                    **{k: v for k, v in arguments.items() if k != "effect_id"},
                    quest_ref=scope["quest_ref"],
                    idempotency_key=key,
                    effect_scope=verify,
                )
            return {
                "status": "not_found" if result is None else "accepted",
                "result": _public_literature_record(result),
            }
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def read(context, arguments):
        try:
            source_quest_ref = arguments.get("source_quest_ref")
            quest = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=source_quest_ref,
                human_collaboration=human_collaboration,
            )
            memory = research_memory if research_memory is not None else getattr(graph, "_memory", None)
            if memory is None:
                # Minimal fallback if caller didn't pass research_memory explicitly
                class _MemProxy:
                    _database = graph._database
                memory = _MemProxy()
            return read_literature_paper(
                graph,
                memory,
                quest_ref=quest,
                paper_id=arguments["paper_id"],
                section=arguments.get("section", "judgments"),
                offset=arguments.get("offset", 0),
                limit=arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT),
                query_revision=arguments.get("query_revision"),
                source_quest_ref=source_quest_ref,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    operations = []
    for action, (properties, required) in schemas.items():
        name = "research_graph.literature." + action
        operations.append(
            SemanticOperation(
                semantic_operation_id=name,
                owning_module="research_graph",
                description=(
                    "Register an ordinary paper's external source and minimal accepted RM selections ([{version_ref, path?}]). obtained requires nonempty selections; abstract_only/missing retain honest limitations. Does not claim reading or create a DeepFetch run. "
                    if action == "register"
                    else "Associate a registered paper with Question/research purpose and actual reading summary/note selections ([{version_ref, path?}]). Keep external authorship separate from this reading work. Target reading assets must belong to the accepted Target. "
                )
                + "Use effects.reconcile with this operation_id and effect_id for unknown effects. Empty or valueless candidates need no record.",
                access_mode="effect",
                reconciliation_operation_id="effects.reconcile",
                input_schema={
                    "type": "object",
                    "properties": {**properties, "effect_id": {"type": "string", "minLength": 1, "maxLength": 128}},
                    "required": ["effect_id", *required],
                    "additionalProperties": False,
                },
                output_schema={"type": "object"},
                handler=lambda c, a, action=action: invoke(c, a, action),
            )
        )
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_graph.literature.read",
            owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref and carry it when following returned readers. "
                "Read one canonical paper_id with 3 paginated drawers: "
                "section='judgments' (default, structured primary sources: literature_reference, deepfetch_revision, and accepted stage evidence_refs) | "
                "'selections' (deduplicated fulltext selections across this Quest) | "
                "'notes' (literature_reference reading note selections). "
                "Missing or cross-Quest paper_id returns {status:'not_found', result:null}. On version_stale, omit query_revision and restart at offset=0."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "paper_id": {"type": "string", "minLength": 1, "maxLength": 1024},
                    "section": {"type": "string", "enum": ["judgments", "selections", "notes"], "default": "judgments"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_LIST_PAGE_LIMIT,
                        "default": DEFAULT_LIST_PAGE_LIMIT,
                    },
                    "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
                    "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "required": ["paper_id"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=read,
        )
    )
    return tuple(operations)
