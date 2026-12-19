from __future__ import annotations

from meta_research.human_guidance import GuidanceRuntimeScope, GUIDANCE_DOCUMENT_MAX_BYTES
from meta_research.owners.common import OwnerConflict
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


def reconcile_human_guidance(
    human_collaboration,
    context,
    *,
    kind: str,
    effect_id: str,
    delivery_ref: str | None = None,
) -> dict[str, object]:
    if context.guidance_binding is None:
        raise SemanticMcpError("guidance_snapshot_missing")
    scope = GuidanceRuntimeScope(
        context.root_kind,
        context.run_ref,
        context.attempt_ref,
        context.root_session_ref,
        context.fence_ref,
        context.capability_binding_hash,
    )
    try:
        receipt = human_collaboration.reconcile_operation_guidance(
            scope=scope,
            binding=context.guidance_binding,
            kind=kind,
            effect_id=effect_id,
            delivery_ref=delivery_ref,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if receipt is None:
        return {"status": "not_found", "effect_id": effect_id, "result": None}
    if kind == "feedback":
        return _minimal_feedback_result(receipt)
    return receipt


def _minimal_feedback_result(receipt: dict[str, object]) -> dict[str, object]:
    return {
        "status": "accepted",
        "delivery_ref": receipt["delivery_ref"],
        "disposition": receipt["disposition"],
        "goal_impact": receipt["goal_impact"],
    }


def human_guidance_operations(human_collaboration) -> tuple[SemanticOperation, ...]:
    selection = {
        "delivery_ref": {"type": "string", "minLength": 1, "maxLength": 96},
        "effect_id": {"type": "string", "minLength": 1, "maxLength": 128},
    }
    read_schema = {"type": "object", "additionalProperties": False, "properties": {
        **selection, "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": GUIDANCE_DOCUMENT_MAX_BYTES},
    }}
    feedback_schema = {"type": "object", "additionalProperties": False,
        "required": ["delivery_ref", "effect_id", "understanding", "reasons", "disposition"],
        "properties": {**selection,
            **{key: {"type": "string", "minLength": 1, "maxLength": 8192}
                for key in ("understanding", "reasons")},
            **{key: {"type": "string", "maxLength": 8192, "default": ""}
                for key in ("changes", "continuing_work")},
            "disposition": {"type": "string", "enum": [
                "applied", "considered", "deferred", "goal_alignment_pending"]},
            "goal_impact": {"type": "string", "enum": ["none", "requires_evolution", "undetermined"]},
            "resolves_receipts": {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True,
                "items": {"type": "string", "minLength": 1, "maxLength": 96}},
        }}

    def read(context, arguments, reconcile=False):
        return _call(human_collaboration.read_operation_guidance, context, arguments, reconcile)

    def feedback(context, arguments, reconcile=False):
        receipt = _call(human_collaboration.feedback_operation_guidance, context, arguments, reconcile)
        return _minimal_feedback_result(receipt)

    return (
        SemanticOperation("human_guidance.read", "human_collaboration",
            "List this operation's frozen guidance and applicability (summary_only, zero hashes), or read a byte page of the frozen guidance document. "
            "Background-only guidance remains readable and imposes no requirement on this work. "
            "List reads do not prove receipt or reading. For an exact read supply delivery_ref; "
            "reads are idempotent per delivery_ref and byte range when effect_id is omitted. "
            "complete=true means this page reached the end of the document; full_read=true means cumulative read ranges cover the entire frozen document (skipping to the last page sets complete=true, full_read=false). "
            "Visible M1/M2 materials are projected live on each read. "
            "A full read also observes current goal_assessments; supply a fresh explicit effect_id "
            "when you need a new observation before explicitly resolving an undetermined assessment. "
            "Use effects.reconcile with operation_id='human_guidance.read' and effect_id if an acknowledgement is uncertain.",
            read, read_schema, {"type": "object"}, "effect", "effects.reconcile"),
        SemanticOperation("human_guidance.feedback", "human_collaboration",
            "Declare your understanding, reasons, and optional changes or continuing work for the exact bound guidance. "
            "Guidance already supplied in native input needs no ceremonial read call. "
            "Use a stable effect_id. Treated guidance remains a constraint for the same work. "
            "Assess actual goal_impact independently of strength. requires_evolution applies to "
            "confirmed Quest scope; a wider scope needs fresh human confirmation. "
            "If goal_impact is omitted, disposition='goal_alignment_pending' persists requires_evolution "
            "(pass goal_impact='undetermined' explicitly when unresolved); under other dispositions, "
            "omitted impact remains undetermined for Quest guidance and legacy strength 5. "
            "After a fresh full read, use resolves_receipts to name current undetermined assessment "
            "receipts and explicitly conclude none or requires_evolution. Real evolution obligations cannot be erased. "
            "goal_alignment_pending never means the goal was changed. "
            "Returns compact {status, delivery_ref, disposition, goal_impact}. "
            "Use effects.reconcile with operation_id='human_guidance.feedback' and effect_id if an acknowledgement is uncertain.",
            feedback, feedback_schema, {"type": "object"}, "effect", "effects.reconcile"),
    )


def _call(method, context, arguments, reconcile):
    if context.guidance_binding is None:
        raise SemanticMcpError("guidance_snapshot_missing")
    scope = GuidanceRuntimeScope(context.root_kind, context.run_ref, context.attempt_ref,
        context.root_session_ref, context.fence_ref, context.capability_binding_hash)
    try:
        return method(scope=scope, binding=context.guidance_binding,
            reconcile=reconcile, **arguments)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
