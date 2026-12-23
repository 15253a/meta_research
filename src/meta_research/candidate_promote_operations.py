"""Ultra-minimal Bundle/Reasoning MCP write operation to promote Target resource candidates."""
from __future__ import annotations

from meta_research.environment_operations import _scope
from meta_research.errors import DomainRejected
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


_ALLOWED_ROOT_KINDS = frozenset({"bundle", "reasoning"})


def _candidate_promote_effect_key(context, effect_id: str) -> str:
    if not isinstance(effect_id, str) or not effect_id.strip() or len(effect_id) > 128:
        raise SemanticMcpError(
            "semantic_effect_id_invalid",
            {
                "execution_stage": "precondition_validation",
                "call_execution": "not_started",
                "effect_status": "not_applied",
            },
        )
    return "mcp-cand-promote:" + canonical_hash(
        {
            "run_ref": context.run_ref,
            "root_session_ref": context.root_session_ref,
            "root_kind": context.root_kind,
            "operation_family": "research_graph.candidates.promote",
            "effect_id": effect_id,
        }
    )


def reconcile_candidate_promote_operation(
    *, graph, agent_runtime, context, effect_id: str
) -> dict[str, object]:
    if context.root_kind not in _ALLOWED_ROOT_KINDS:
        raise DomainRejected(
            "access.denied",
            detail_kind="root_kind_not_owner",
            message="Only bundle or reasoning roots may reconcile candidate promotion.",
            legacy_code="capability_unavailable",
        )
    try:
        scope = _scope(agent_runtime, context, reconcile=True)
        key = _candidate_promote_effect_key(context, effect_id)
        reconciled = graph.reconcile_candidate_promote(
            idempotency_key=key,
            quest_ref=scope["quest_ref"],
        )
        if reconciled is None:
            return {"status": "not_applied", "result": None}
        return reconciled
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def candidate_promote_operations(graph, agent_runtime) -> tuple[SemanticOperation, ...]:
    def invoke(context, arguments):
        if context.root_kind not in _ALLOWED_ROOT_KINDS:
            raise DomainRejected(
                "access.denied",
                detail_kind="root_kind_not_owner",
                message="Only bundle or reasoning roots may promote candidates.",
                legacy_code="capability_unavailable",
            )
        try:
            scope = _scope(agent_runtime, context, reconcile=False)
            key = _candidate_promote_effect_key(context, arguments["effect_id"])

            def verify():
                if _scope(agent_runtime, context)["quest_ref"] != scope["quest_ref"]:
                    raise OwnerConflict("candidate_promote_quest_scope_invalid")

            return graph.promote_target_candidates(
                commit_ref=arguments["commit_ref"],
                candidate_ids=arguments["candidate_ids"],
                quest_ref=scope["quest_ref"],
                idempotency_key=key,
                notes=arguments.get("notes", ""),
                effect_scope=verify,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    return (
        SemanticOperation(
            semantic_operation_id="research_graph.candidates.promote",
            owning_module="research_graph",
            description=(
                "Promote selected Target candidates (D1..Dn, E1..En, L1..Ln) from an accepted "
                "TargetCommit into formal RG snapshots using short IDs; unpicked candidates stay in RM "
                "and do not appear in datasets/environments/literature.page until promoted."
            ),
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            input_schema={
                "type": "object",
                "properties": {
                    "commit_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "candidate_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 64,
                        "items": {"type": "string", "minLength": 2, "maxLength": 16},
                    },
                    "effect_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "notes": {"type": "string", "maxLength": 4096},
                },
                "required": ["commit_ref", "candidate_ids", "effect_id"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=invoke,
        ),
    )
