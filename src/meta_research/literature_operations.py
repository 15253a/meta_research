"""Scoped ordinary Literature effects reuse RG/RM and Root effect reconciliation."""
from meta_research.environment_operations import _scope
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_content import _reading_quest
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


def reconcile_literature_operation(
    *, graph, agent_runtime, context, action: str, effect_id: str
) -> dict[str, object]:
    try:
        scope = _scope(agent_runtime, context, reconcile=True)
        key = "mcp-literature:" + canonical_hash({"run_ref": context.run_ref,
            "root_session_ref": context.root_session_ref, "root_kind": context.root_kind,
            "action": action, "effect_id": effect_id})
        result = graph.reconcile_literature_operation(operation=action, idempotency_key=key)
        if result is not None and result["quest_ref"] != scope["quest_ref"]:
            raise OwnerConflict("literature_quest_scope_invalid")
        return {"status": "not_found" if result is None else "accepted", "result": result}
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def literature_operations(graph, agent_runtime, human_collaboration=None):
    from meta_research.asset_lifecycle_operations import ASSET_BINDING_SCHEMA

    string = {"type":"string","minLength":1,"maxLength":65536}
    bindings = {"type": "array", "items": ASSET_BINDING_SCHEMA}
    schemas = {
        "register": ({"record_ref":string,"title":string,"source":string,
            "fulltext_status":{"type":"string","enum":["obtained","abstract_only","missing"]},
            "asset_bindings":bindings,
            "selections":{"type":"array","items":{"type":"object","properties":{"asset_binding":ASSET_BINDING_SCHEMA,"path":{"type":["string","null"]}},"required":["asset_binding"],"additionalProperties":False}},
            "metadata":{"type":"object"}},
            ["record_ref","title","source","fulltext_status"]),
        "reference": ({"literature_ref":string,"question_ref":string,"purpose":string,
            "research_ref":string,"reading_summary":{"type":"string","maxLength":65536},"reading_bindings":bindings},
            ["literature_ref","question_ref","purpose"]),
    }

    def invoke(context, arguments, action, reconcile=False):
        try:
            scope = _scope(agent_runtime, context, reconcile=reconcile)
            key = "mcp-literature:" + canonical_hash({"run_ref":context.run_ref,
                "root_session_ref":context.root_session_ref,"root_kind":context.root_kind,
                "action":action,"effect_id":arguments["effect_id"]})
            if reconcile:
                result = graph.reconcile_literature_operation(operation=action,idempotency_key=key)
                if result is not None and result["quest_ref"] != scope["quest_ref"]:
                    raise OwnerConflict("literature_quest_scope_invalid")
            else:
                def verify():
                    if _scope(agent_runtime, context)["quest_ref"] != scope["quest_ref"]:
                        raise OwnerConflict("literature_quest_scope_invalid")
                result = getattr(graph, action + "_literature")(
                    **{k:v for k,v in arguments.items() if k != "effect_id"}, quest_ref=scope["quest_ref"],
                    idempotency_key=key,effect_scope=verify)
            return {"status":"not_found" if result is None else "accepted","result":result}
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def read(context, arguments):
        try:
            quest = _reading_quest(agent_runtime, context,
                source_quest_ref=arguments.get("source_quest_ref"), human_collaboration=human_collaboration)
            result = graph.query_literature(arguments["literature_ref"],quest_ref=quest)
            return {"status":"not_found" if result is None else "accepted","result":result}
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    operations=[]
    for action,(properties,required) in schemas.items():
        name="research_graph.literature."+action
        operations.append(SemanticOperation(semantic_operation_id=name,owning_module="research_graph",
            description=("Register an ordinary paper's external source and exact accepted RM originals (supports single-file selections inside a directory asset). obtained requires originals; abstract_only/missing retain honest limitations. Does not claim reading or create a DeepFetch run. "
                if action == "register" else "Associate a registered paper with Question/research purpose and actual reading summary/accepted note assets. Keep external authorship separate from this reading work. Target reading assets must belong to the accepted Target. ") +
                "Use effects.reconcile with this operation_id and effect_id for unknown effects. Empty or valueless candidates need no record.",
            access_mode="effect",reconciliation_operation_id="effects.reconcile",
            input_schema={"type":"object","properties":{**properties,"effect_id":{"type":"string","minLength":1,"maxLength":128}},
                "required":["effect_id",*required],"additionalProperties":False},output_schema={"type":"object"},
            handler=lambda c,a,action=action:invoke(c,a,action)))
    operations.append(SemanticOperation(semantic_operation_id="research_graph.literature.read",owning_module="research_graph",
        description="Read an exact ordinary Literature record or reference. Companion may set source_quest_ref for another currently HC-authorized Quest; other roots retain the current Quest. Original files and reading notes use content.read with their exact AssetVersion refs and the same source_quest_ref.",
        input_schema={"type":"object","properties":{"literature_ref":string,
            "source_quest_ref":{"type":"string","minLength":1,"maxLength":256}},
            "required":["literature_ref"],"additionalProperties":False},
        output_schema={"type":"object"},handler=read))
    return tuple(operations)
