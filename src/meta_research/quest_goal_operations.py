from __future__ import annotations

from meta_research.errors import ContractViolation, DomainRejected, InvariantViolation
from meta_research.human_guidance import GuidanceRuntimeScope
from meta_research.owners.common import OwnerConflict
from meta_research.quest_goal import (
    GOAL_OPERATION_IDS,
    ResearchRoot,
    evolution_input_schema,
    parse_evolution_submission,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


def reconcile_quest_goal_evolution(
    *, research_graph, human_collaboration, context, effect_id: str
) -> dict[str, object]:
    if context.root_kind not in {"idea", "plan", "bundle", "target", "reasoning"}:
        raise SemanticMcpError("quest_goal_root_unauthorized")
    if context.guidance_binding is None:
        raise SemanticMcpError("goal_direction_cut_missing")
    scope = GuidanceRuntimeScope(
        root_kind=context.root_kind,
        run_ref=context.run_ref,
        attempt_ref=context.attempt_ref,
        root_session_ref=context.root_session_ref,
        fence_ref=context.fence_ref,
        runtime_binding_hash=context.capability_binding_hash,
    )
    try:
        cut = human_collaboration.authorize_quest_goal_operation(
            scope=scope,
            binding=context.guidance_binding,
            reconcile=True,
        )
        result = research_graph.reconcile_quest_goal_evolution(
            quest_ref=cut.binding.quest_ref,
            run_ref=context.run_ref,
            effect_id=effect_id,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if result is None:
        return {"status": "not_found", "effect_id": effect_id, "result": None}
    return result


def quest_goal_operations(*, research_graph, human_collaboration):
    def authorized(context, *, reconcile: bool):
        if context.root_kind not in {"idea", "plan", "bundle", "target", "reasoning"}:
            raise SemanticMcpError("quest_goal_root_unauthorized")
        if context.guidance_binding is None:
            raise SemanticMcpError("goal_direction_cut_missing")
        scope = GuidanceRuntimeScope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        try:
            cut = human_collaboration.authorize_quest_goal_operation(
                scope=scope,
                binding=context.guidance_binding,
                reconcile=reconcile,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
        author = ResearchRoot(
            kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
            operation_ref=context.guidance_binding.identity.operation_ref,
        )
        return cut, author

    def read(context, arguments):
        if arguments:
            raise ContractViolation(
                "input.invalid",
                expected="empty object {}",
                message="research_graph.quest_goal.read does not accept arguments.",
                legacy_code="quest_goal_read_invalid",
            )
        if context.root_kind not in {"idea", "plan", "bundle", "target", "reasoning"}:
            raise DomainRejected(
                "access.denied",
                detail_kind="root_kind_not_owner",
                message="Only research root sessions may read the quest goal.",
                legacy_code="quest_goal_root_unauthorized",
            )
        if context.guidance_binding is None:
            raise DomainRejected(
                "precondition.failed",
                message="Quest goal direction cut is missing from this session.",
                legacy_code="goal_direction_cut_missing",
            )
        scope = GuidanceRuntimeScope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        try:
            cut = human_collaboration.authorize_quest_goal_operation(
                scope=scope,
                binding=context.guidance_binding,
                reconcile=False,
            )
            return research_graph.query_quest_goal_view(
                cut.binding.quest_ref,
                direction_cut=cut.direction_cut,
            )
        except OwnerConflict as error:
            if error.code.endswith("_not_found"):
                raise DomainRejected(
                    "resource.not_found",
                    message=f"Quest goal resource was not found ({error.code}).",
                    legacy_code=error.code,
                ) from error
            if error.code.endswith("_stale"):
                raise DomainRejected(
                    "fence.stale",
                    message=f"Quest goal session binding is stale ({error.code}).",
                    legacy_code=error.code,
                ) from error
            if error.code.endswith("_unauthorized"):
                raise DomainRejected(
                    "access.denied",
                    detail_kind="unauthorized",
                    message=f"Quest goal operation is not authorized ({error.code}).",
                    legacy_code=error.code,
                ) from error
            if error.code == "quest_goal_revision_invalid":
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="Persisted quest goal revision is invalid.",
                    legacy_code=error.code,
                ) from error
            raise DomainRejected(
                "precondition.failed",
                message=f"Quest goal read precondition failed ({error.code}).",
                legacy_code=error.code,
            ) from error

    def evolve(context, arguments, *, reconcile: bool):
        cut, author = authorized(context, reconcile=reconcile)
        try:
            decision = parse_evolution_submission(arguments.get("decision"))
            return research_graph.evolve_quest_goal(
                author=author,
                quest_ref=cut.binding.quest_ref,
                direction_cut=cut.direction_cut,
                effect_id=arguments.get("effect_id"),
                decision=decision,
                reconcile=reconcile,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    read_schema = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    return (
        SemanticOperation(
            semantic_operation_id=GOAL_OPERATION_IDS[0],
            owning_module="research_graph",
            description=(
                "Read the current whole-Quest goal and completion criteria, enduring "
                "conditions, this logical operation's frozen direction/work cut, exact "
                "history, guidance alignment, and work intent beside actual execution "
                "and custody facts."
            ),
            input_schema=read_schema,
            output_schema={"type": "object"},
            handler=read,
        ),
        SemanticOperation(
            semantic_operation_id=GOAL_OPERATION_IDS[1],
            owning_module="research_graph",
            description=(
                "Append one authenticated Quest goal revision. Replace the goal and "
                "whole-Quest completion criteria together, optionally assess or "
                "supersede active enduring conditions (unmentioned ones are preserved "
                "automatically), and optionally declare delta work arrangements by "
                "work_ref (unmentioned active work keeps any prior stop/do_not_start "
                "intent or defaults to continue). Stop decisions record custody "
                "judgment; mechanical cancellation follows independently. Use "
                "effects.reconcile with this operation_id and effect_id to inspect an unknown outcome."
            ),
            input_schema=evolution_input_schema(),
            output_schema={"type": "object"},
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            handler=lambda context, arguments: evolve(
                context, arguments, reconcile=False
            ),
        ),
    )
