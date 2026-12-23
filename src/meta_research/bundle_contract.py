from __future__ import annotations

import re
from typing import cast

from meta_research.bundle_protocol import BUNDLE_ROOT_MAX_SERIALIZED_BYTES
from meta_research.bundle_target_contract import (
    FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
    NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF,
    BundleTargetContractError,
    LegacyV2TargetSpec,
    apply_strategy_update,
    normalized_completion_contract_from_dict,
    parse_legacy_v2_target_spec,
    start_rolling_strategy,
    strategy_update_from_dict,
)
from meta_research.owners.common import canonical_hash, canonical_json


BUNDLE_CONTEXT_PACK_SCHEMA_REF = "meta-research/bundle-context-pack/v1"
BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF = "meta-research/bundle-context-pack/v2"
LEGACY_TARGET_PLAN_SCHEMA_REF = "meta-research/target-plan/v2"
TARGET_PLAN_SCHEMA_REF = "meta-research/target-plan/v3"
TARGET_PLAN_REVIEW_SCHEMA_REF = "meta-research/target-plan-review/v1"
TARGET_GRAPH_APPEND_PROPOSAL_SCHEMA_REF = (
    "meta-research/target-graph-append-proposal/v2"
)
BUNDLE_DISPATCH_DECISION_SCHEMA_REF = "meta-research/bundle-dispatch-decision/v2"
MAX_BUNDLE_TARGETS = 64
MAX_BUNDLE_TARGET_PLAN_BYTES = BUNDLE_ROOT_MAX_SERIALIZED_BYTES


class BundleContractError(ValueError):
    def __init__(
        self,
        diagnostic: str,
        *,
        code: str | None = None,
        detail_path: str | None = None,
        diagnostic_detail: str | None = None,
    ) -> None:
        # Transport stores a short machine code. Preserve prose diagnostics
        # in the existing exception chain without making error recording fail.
        raw = diagnostic
        resolved_code = code if code is not None else raw
        if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", resolved_code) is None:
            resolved_code = {
                "FormalStrategyUpdate has oversized text": "formal_strategy_update_text_too_large",
                "FormalStrategyUpdate exceeds byte budget": "formal_strategy_update_byte_budget_exceeded",
            }.get(resolved_code, "bundle_result_contract_invalid")
        super().__init__(resolved_code)
        self.code = resolved_code
        self.detail_path = detail_path
        if diagnostic_detail is not None:
            self.diagnostic: str | None = diagnostic_detail
        elif raw != resolved_code:
            self.diagnostic = raw
        else:
            self.diagnostic = None
        if (
            self.diagnostic is not None
            and self.diagnostic != resolved_code
            and hasattr(self, "add_note")
        ):
            self.add_note(self.diagnostic)


def validate_dispatch_selection(
    action: str,
    refs: tuple[str, ...],
    frontier: tuple[dict[str, object], ...],
    state: dict[str, object],
) -> None:
    if (
        not isinstance(action, str)
        or action not in {"dispatch", "wait", "replan_required", "revise_strategy"}
        or not isinstance(refs, tuple)
        or len(refs) > MAX_BUNDLE_TARGETS
        or any(not isinstance(ref, str) or not ref for ref in refs)
        or len(set(refs)) != len(refs)
        or bool(refs) != (action == "dispatch")
    ):
        raise BundleContractError("bundle_dispatch_target_not_in_frontier")
    errors = state.get("launch_input_errors")
    for ref in refs:
        matches = [item for item in frontier if item.get("target_ref") == ref]
        if len(matches) != 1 or matches[0].get("dispatch_allowed", True) is not True:
            raise BundleContractError("bundle_dispatch_target_not_in_frontier")
        if isinstance(errors, dict) and ref in errors:
            diagnostic = errors[ref]
            raise BundleContractError(
                diagnostic if isinstance(diagnostic, str) else "bundle_dispatch_target_not_in_frontier"
            )
    if action == "revise_strategy" and (
        frontier or state.get("strategy_revision_available") is not True
    ):
        raise BundleContractError("bundle_strategy_revision_not_ready")


def target_execution_assertion(
    *,
    quest_ref: str,
    stage_request_ref: str,
    graph_ref: str,
    target_ref: str,
    target_spec_hash: str,
    risk_class: str,
) -> dict[str, object]:
    """Canonical exact subject used by the high-risk Target waiter."""

    return {
        "schema_ref": "meta-research/target-execution-assertion/v1",
        "operation": "execute_target",
        "quest_ref": quest_ref,
        "stage_request_ref": stage_request_ref,
        "graph_ref": graph_ref,
        "target_ref": target_ref,
        "target_spec_hash": target_spec_hash,
        "risk_class": risk_class,
    }


def target_execution_technical_binding(assertion: dict[str, object]) -> dict[str, object]:
    """Read the exact execution binding without optional handoff narrative."""
    return {key: value for key, value in assertion.items() if key != "help_context"}


def target_execution_authorization_requirement(
    *,
    quest_ref: str,
    stage_request_ref: str,
    graph_ref: str,
    target_ref: str,
    target_spec_hash: str,
) -> dict[str, object]:
    """Canonical single-Target capability requirement verified by HC."""

    return {
        "capability": "execute_high_risk_target",
        "scope": {
            "authorization_mode": "single_target",
            "quest_ref": quest_ref,
            "stage_request_ref": stage_request_ref,
            "graph_ref": graph_ref,
            "target_ref": target_ref,
            "target_spec_hash": target_spec_hash,
        },
    }


_TARGET_EXECUTION_HELP_BACKGROUND_MAX_BYTES = 16384
_TARGET_EXECUTION_HELP_TRUNCATION_SUFFIX = "\n…（已截断，完整设计见当前 FormalPlan）"


def _bound_utf8_with_suffix(text: str, *, max_bytes: int, suffix: str) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    budget = max(0, max_bytes - len(suffix_bytes))
    head = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return head + suffix


def target_execution_help_context(spec: dict[str, object]) -> dict[str, object]:
    """Describe the accepted work and the risk check that requested permission."""
    descriptions = []
    semantic_inputs = spec.get("semantic_inputs")
    if isinstance(semantic_inputs, list):
        for semantic in semantic_inputs:
            if isinstance(semantic, dict):
                goal = semantic.get("goal")
                if isinstance(goal, str) and goal.strip():
                    descriptions.append(f"实验目的：{goal}")
                detail_pairs: list[tuple[str, str]] = []
                for key, label in (
                    ("characteristics", "实验内容"),
                    ("boundary_constraints", "约束"),
                    ("semantic_delta", "计划变化"),
                ):
                    value = semantic.get(key)
                    if isinstance(value, str) and value.strip():
                        detail_pairs.append((label, value))
                if detail_pairs:
                    unique_values = list(dict.fromkeys(v for _, v in detail_pairs))
                    if len(unique_values) == 1 and len(detail_pairs) > 1:
                        descriptions.append(f"设计与约束：{unique_values[0]}")
                    else:
                        seen_values: set[str] = set()
                        for label, value in detail_pairs:
                            if value not in seen_values:
                                descriptions.append(f"{label}：{value}")
                                seen_values.add(value)
    background = _bound_utf8_with_suffix(
        "当前工作来自已接受的研究计划。\n" + "\n".join(descriptions),
        max_bytes=_TARGET_EXECUTION_HELP_BACKGROUND_MAX_BYTES,
        suffix=_TARGET_EXECUTION_HELP_TRUNCATION_SUFFIX,
    )
    return {
        "background": background,
        "attempted_work": [{
            "action": "核对已接受计划中的实验目的、约束与执行风险。",
            "result": "当前工作被标记为高风险，执行前需要这一精确工作的单次授权。",
        }],
        "problem": "当前精确工作尚缺单次授权，不能据此启动高风险执行。",
        "requested_delivery": "请决定为当前精确工作授予或拒绝单次执行授权。",
        "impact": "授权并通过精确绑定检查后可恢复当前工作；其他独立普通工作继续推进。",
    }


def validate_bundle_context_pack(
    context_pack: dict[str, object],
    *,
    cycle_ref: str,
    accepted_question_binding: dict[str, object],
    accepted_formal_plan_binding: dict[str, object],
    accepted_idea_set_binding: dict[str, object] | None = None,
) -> dict[str, object]:
    schema_ref = context_pack.get("schema_ref")
    expected_keys = {
        "schema_ref",
        "cycle_ref",
        "cycle_position",
        "accepted_question_binding",
        "accepted_formal_plan_binding",
    }
    if "goal_revision_ref" in context_pack or "quest_goal_revision" in context_pack:
        expected_keys.update({"goal_revision_ref", "quest_goal_revision"})
    if "creation_basis" in context_pack:
        expected_keys.add("creation_basis")
    if schema_ref == BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF:
        expected_keys.add("accepted_idea_set_binding")
    _exact_keys(
        context_pack,
        expected_keys,
        "bundle_context_pack_invalid",
    )
    if "creation_basis" in context_pack:
        creation = context_pack["creation_basis"]
        if (
            not isinstance(creation, dict)
            or set(creation) != {"basis_ref", "basis_hash", "kind"}
            or not _text(creation.get("basis_ref"))
            or creation.get("kind") not in {"prepared", "literature_revised"}
        ):
            raise BundleContractError("bundle_context_pack_invalid")
        basis_hash = creation.get("basis_hash")
        if (
            not isinstance(basis_hash, str)
            or len(basis_hash) != 64
            or any(ch not in "0123456789abcdef" for ch in basis_hash)
        ):
            raise BundleContractError("bundle_context_pack_invalid")
    if "goal_revision_ref" in context_pack or "quest_goal_revision" in context_pack:
        from meta_research.quest_goal import validate_stage_quest_goal_binding
        expected_quest_ref = (
            accepted_question_binding.get("quest_ref")
            if isinstance(accepted_question_binding, dict)
            else None
        )
        try:
            validate_stage_quest_goal_binding(
                context_pack,
                expected_quest_ref=(
                    expected_quest_ref if isinstance(expected_quest_ref, str) else None
                ),
            )
        except ValueError as error:
            raise BundleContractError("bundle_context_pack_invalid") from error
    from meta_research.cycle_position import validate_cycle_position
    try:
        validate_cycle_position(context_pack.get("cycle_position"), cycle_ref=cycle_ref)
    except ValueError as error:
        raise BundleContractError("bundle_cycle_position_invalid") from error
    if (
        schema_ref
        not in {
            BUNDLE_CONTEXT_PACK_SCHEMA_REF,
            BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF,
        }
        or context_pack.get("cycle_ref") != cycle_ref
        or context_pack.get("accepted_question_binding") != accepted_question_binding
        or context_pack.get("accepted_formal_plan_binding")
        != accepted_formal_plan_binding
        or (
            schema_ref == BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF
            and (
                not isinstance(
                    context_pack.get("accepted_idea_set_binding"), dict
                )
                or (
                    accepted_idea_set_binding is not None
                    and context_pack.get("accepted_idea_set_binding")
                    != accepted_idea_set_binding
                )
            )
        )
        or (
            schema_ref == BUNDLE_CONTEXT_PACK_SCHEMA_REF
            and accepted_idea_set_binding is not None
        )
    ):
        raise BundleContractError("bundle_context_pack_invalid")
    plan = accepted_formal_plan_binding.get("plan_document")
    if not isinstance(plan, dict):
        raise BundleContractError("bundle_formal_plan_binding_invalid")
    if (
        canonical_hash(plan) != accepted_formal_plan_binding.get("plan_document_hash")
        or plan.get("question_ref") != accepted_question_binding.get("question_ref")
        or plan.get("bundle_disposition")
        not in {"work_required", "no_new_work_required"}
        or not isinstance(plan.get("gap_set"), list)
        or not isinstance(plan.get("work_briefs"), list)
        or not isinstance(plan.get("obligations"), list)
    ):
        raise BundleContractError("bundle_formal_plan_binding_invalid")
    if schema_ref == BUNDLE_SUCCESSOR_CONTEXT_PACK_SCHEMA_REF:
        idea_binding = cast(
            dict[str, object], context_pack["accepted_idea_set_binding"]
        )
        idea_set = idea_binding.get("idea_set")
        if (
            not isinstance(idea_set, dict)
            or (
                idea_set.get("quest_ref") is not None
                and accepted_question_binding.get("quest_ref") is not None
                and idea_set.get("quest_ref")
                != accepted_question_binding.get("quest_ref")
            )
            or plan.get("idea_set_ref")
            != idea_binding.get("outcome_ref")
        ):
            raise BundleContractError("bundle_context_pack_invalid")
    briefs = cast(list[object], plan["work_briefs"])
    expected = "work_required" if briefs else "no_new_work_required"
    if plan["bundle_disposition"] != expected:
        raise BundleContractError("bundle_formal_plan_binding_invalid")
    return plan


def validate_target_plan(
    target_plan: dict[str, object],
    *,
    formal_plan_ref: str,
    context_pack_ref: str,
    context_pack_hash: str,
    plan_document: dict[str, object],
) -> str:
    if (
        len(canonical_json(target_plan).encode("utf-8"))
        > MAX_BUNDLE_TARGET_PLAN_BYTES
    ):
        raise BundleContractError("target_plan_too_large")
    if "notes" in target_plan and not isinstance(target_plan["notes"], str):
        raise BundleContractError("target_plan_notes_invalid")
    _exact_keys(
        target_plan,
        {
            "schema_ref",
            "kind",
            "formal_plan_ref",
            "context_pack_ref",
            "completion_contract",
            "initial_strategy_update",
            "source_bindings",
        } | ({"notes"} if "notes" in target_plan else set()),
        "target_plan_invalid",
    )
    if (
        target_plan.get("schema_ref") != TARGET_PLAN_SCHEMA_REF
        or target_plan.get("kind") != "TargetPlan"
        or target_plan.get("formal_plan_ref") != formal_plan_ref
        or target_plan.get("context_pack_ref") != context_pack_ref
    ):
        raise BundleContractError("target_plan_source_invalid")
    source = _object(target_plan.get("source_bindings"), "target_plan_source_invalid")
    if source != {
        "formal_plan_ref": formal_plan_ref,
        "plan_document_hash": canonical_hash(plan_document),
        "context_pack_ref": context_pack_ref,
        "context_pack_hash": context_pack_hash,
    }:
        raise BundleContractError("target_plan_source_invalid")

    completion_value = target_plan.get("completion_contract")
    update_value = target_plan.get("initial_strategy_update")
    if not isinstance(completion_value, dict) or not isinstance(update_value, dict):
        raise BundleContractError("target_plan_formal_contract_invalid")
    try:
        completion = normalized_completion_contract_from_dict(
            completion_value,
            plan_document=plan_document,
        )
        update = strategy_update_from_dict(
            update_value,
            completion_contract=completion,
        )
        if (
            update.update.revision != 1
            or update.update.requires_accepted_labels
            or (not update.candidates and not update.update.strategy_complete)
            or len(update.candidates) > MAX_BUNDLE_TARGETS
        ):
            raise BundleTargetContractError("initial_strategy_update_invalid")
        apply_strategy_update(
            start_rolling_strategy(completion),
            update,
            completion_contract=completion,
        )
    except BundleTargetContractError as error:
        raise BundleContractError(
            error.code,
            code=error.code,
            detail_path=error.detail_path,
            diagnostic_detail=error.diagnostic,
        ) from error
    return canonical_hash(target_plan)


def diagnose_legacy_target_plan_v2(
    target_plan: dict[str, object],
) -> tuple[LegacyV2TargetSpec, ...]:
    """Read a v2 minimal plan for diagnostics; never yield completion state.

    A legacy document which asserted ``strategy_complete=true`` is rejected:
    the old gap/count slice is not allowed to masquerade as the fixed Bundle
    completion contract.
    """

    _exact_keys(
        target_plan,
        {
            "schema_ref",
            "kind",
            "formal_plan_ref",
            "context_pack_ref",
            "targets",
            "strategy_complete",
            "source_bindings",
        },
        "legacy_target_plan_v2_invalid",
    )
    targets = target_plan.get("targets")
    if (
        target_plan.get("schema_ref") != LEGACY_TARGET_PLAN_SCHEMA_REF
        or target_plan.get("kind") != "TargetPlan"
        or not _text(target_plan.get("formal_plan_ref"))
        or not _text(target_plan.get("context_pack_ref"))
        or target_plan.get("strategy_complete") is not False
        or not isinstance(target_plan.get("source_bindings"), dict)
        or not isinstance(targets, list)
        or not targets
        or len(targets) > MAX_BUNDLE_TARGETS
    ):
        raise BundleContractError("legacy_target_plan_v2_invalid")
    try:
        return tuple(parse_legacy_v2_target_spec(value) for value in targets)
    except BundleTargetContractError as error:
        raise BundleContractError(
            error.code,
            code=error.code,
            detail_path=error.detail_path,
            diagnostic_detail=error.diagnostic,
        ) from error


def target_graph_append_proposal(
    *,
    graph_ref: str,
    base_generation: int,
    base_head_receipt: dict[str, object],
    strategy_update: dict[str, object],
) -> dict[str, object]:
    """Build the canonical AR-reviewed slice offered to RG.

    This envelope intentionally carries target keys rather than TargetRefs.  RG
    remains the sole allocator of Target identity and dependency refs.
    """

    value: dict[str, object] = {
        "schema_ref": TARGET_GRAPH_APPEND_PROPOSAL_SCHEMA_REF,
        "kind": "TargetGraphAppendProposal",
        "graph_ref": graph_ref,
        "base_generation": base_generation,
        "base_head_receipt": base_head_receipt,
        "strategy_update": strategy_update,
    }
    validate_target_graph_append_proposal(value)
    return value


def validate_target_graph_append_proposal(
    proposal: dict[str, object],
) -> str:
    _exact_keys(
        proposal,
        {
            "schema_ref",
            "kind",
            "graph_ref",
            "base_generation",
            "base_head_receipt",
            "strategy_update",
        },
        "target_graph_append_proposal_invalid",
    )
    base_generation = proposal.get("base_generation")
    update = proposal.get("strategy_update")
    receipt = proposal.get("base_head_receipt")
    if (
        proposal.get("schema_ref") != TARGET_GRAPH_APPEND_PROPOSAL_SCHEMA_REF
        or proposal.get("kind") != "TargetGraphAppendProposal"
        or not _text(proposal.get("graph_ref"))
        or not isinstance(base_generation, int)
        or isinstance(base_generation, bool)
        or base_generation < 0
        or not isinstance(receipt, dict)
        or not isinstance(update, dict)
    ):
        raise BundleContractError("target_graph_append_proposal_invalid")
    optional_update_keys = (
        ({"notes"} if "notes" in update else set())
        | ({"brief_reports"} if "brief_reports" in update else set())
        | ({"escalation"} if "escalation" in update else set())
    )
    _exact_keys(
        update,
        {
            "schema_ref",
            "revision",
            "candidates",
            "requires_accepted_labels",
            "strategy_complete",
        } | optional_update_keys,
        "target_graph_append_proposal_invalid",
    )
    if "notes" in update and not isinstance(update["notes"], str):
        raise BundleContractError("target_graph_append_proposal_invalid")
    if "brief_reports" in update:
        raw_briefs = update["brief_reports"]
        if (
            update.get("strategy_complete") is not True
            or not isinstance(raw_briefs, list)
            or any(not isinstance(item, dict) for item in raw_briefs)
        ):
            raise BundleContractError("target_graph_append_proposal_invalid")
    if "escalation" in update:
        raw_esc = update["escalation"]
        if (
            update.get("strategy_complete") is not True
            or (raw_esc is not None and not isinstance(raw_esc, dict))
        ):
            raise BundleContractError("target_graph_append_proposal_invalid")
    revision = update.get("revision")
    candidates = update.get("candidates")
    required = update.get("requires_accepted_labels")
    strategy_complete = update.get("strategy_complete")
    if (
        update.get("schema_ref") != FORMAL_STRATEGY_UPDATE_SCHEMA_REF
        or not isinstance(revision, int)
        or isinstance(revision, bool)
        or revision < 1
        or not isinstance(candidates, list)
        or len(candidates) > MAX_BUNDLE_TARGETS
        or any(not isinstance(candidate, dict) for candidate in candidates)
        or not isinstance(required, list)
        or any(not _text(label) for label in required)
        or len(required) != len(set(cast(list[str], required)))
        or not isinstance(strategy_complete, bool)
        or (not candidates and strategy_complete is not True)
    ):
        raise BundleContractError("target_graph_append_proposal_invalid")
    return canonical_hash(proposal)


def material_target_plan_hash(target_plan: dict[str, object]) -> str:
    """Hash only a closed formal v3 envelope or normalized zero-dispatch close_bundle.

    Full Plan-semantic validation happens at admission, where the accepted
    PlanDocument is available.  This storage hook still rejects legacy or
    open-shaped documents rather than assigning them a formal outcome hash.
    """

    if isinstance(target_plan, dict) and target_plan.get("action") == "close_bundle":
        _exact_keys(
            target_plan,
            {"action", "targets", "brief_reports", "notes", "escalation"},
            "target_plan_invalid",
        )
        raw_targets = target_plan.get("targets")
        raw_briefs = target_plan.get("brief_reports")
        raw_notes = target_plan.get("notes")
        raw_escalation = target_plan.get("escalation")
        if (
            raw_targets != []
            or not isinstance(raw_briefs, list)
            or any(not isinstance(item, dict) for item in raw_briefs)
            or not isinstance(raw_notes, str)
            or (raw_escalation is not None and not isinstance(raw_escalation, dict))
            or len(canonical_json(target_plan).encode("utf-8"))
            > MAX_BUNDLE_TARGET_PLAN_BYTES
        ):
            raise BundleContractError("target_plan_invalid")
        return canonical_hash(target_plan)

    if "notes" in target_plan and not isinstance(target_plan["notes"], str):
        raise BundleContractError("target_plan_notes_invalid")
    _exact_keys(
        target_plan,
        {
            "schema_ref",
            "kind",
            "formal_plan_ref",
            "context_pack_ref",
            "completion_contract",
            "initial_strategy_update",
            "source_bindings",
        } | ({"notes"} if "notes" in target_plan else set()),
        "target_plan_invalid",
    )
    completion = target_plan.get("completion_contract")
    update = target_plan.get("initial_strategy_update")
    if (
        target_plan.get("schema_ref") != TARGET_PLAN_SCHEMA_REF
        or target_plan.get("kind") != "TargetPlan"
        or not _text(target_plan.get("formal_plan_ref"))
        or not _text(target_plan.get("context_pack_ref"))
        or not isinstance(completion, dict)
        or completion.get("schema_ref")
        != NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF
        or not isinstance(update, dict)
        or update.get("schema_ref") != FORMAL_STRATEGY_UPDATE_SCHEMA_REF
        or not isinstance(target_plan.get("source_bindings"), dict)
        or len(canonical_json(target_plan).encode("utf-8"))
        > MAX_BUNDLE_TARGET_PLAN_BYTES
    ):
        raise BundleContractError("target_plan_invalid")
    return canonical_hash(target_plan)


def validate_target_plan_review(
    review: dict[str, object],
    *,
    reviewed_draft_hash: str,
    final_target_plan_hash: str,
) -> str:
    _exact_keys(
        review,
        {
            "schema_ref",
            "review_mode",
            "reviewer_agent_ref",
            "reviewed_draft_hash",
            "findings",
            "dispositions",
            "final_target_plan_hash",
            "independent",
            "advisory_only",
        },
        "target_plan_review_invalid",
    )
    findings = review.get("findings")
    dispositions = review.get("dispositions")
    if (
        review.get("schema_ref") != TARGET_PLAN_REVIEW_SCHEMA_REF
        or review.get("review_mode") != "harness_child_agent"
        or not _text(review.get("reviewer_agent_ref"))
        or review.get("reviewed_draft_hash") != reviewed_draft_hash
        or review.get("final_target_plan_hash") != final_target_plan_hash
        or review.get("independent") is not True
        or review.get("advisory_only") is not True
        or not isinstance(findings, list)
        or not isinstance(dispositions, list)
    ):
        raise BundleContractError("target_plan_review_invalid")
    finding_ids: set[str] = set()
    for value in findings:
        finding = _object(value, "target_plan_review_invalid")
        _exact_keys(
            finding,
            {"finding_id", "category", "message"},
            "target_plan_review_invalid",
        )
        if (
            not _text(finding.get("finding_id"))
            or finding["finding_id"] in finding_ids
            or finding.get("category")
            not in {"lineage", "dag", "dedup", "feasibility", "owner_boundary"}
            or not _text(finding.get("message"))
        ):
            raise BundleContractError("target_plan_review_invalid")
        finding_ids.add(cast(str, finding["finding_id"]))
    disposition_ids: set[str] = set()
    revised = False
    for value in dispositions:
        disposition = _object(value, "target_plan_review_invalid")
        _exact_keys(
            disposition,
            {"finding_id", "action", "rationale"},
            "target_plan_review_invalid",
        )
        if (
            disposition.get("finding_id") not in finding_ids
            or disposition["finding_id"] in disposition_ids
            or disposition.get("action") not in {"revised", "not_adopted"}
            or not _text(disposition.get("rationale"))
        ):
            raise BundleContractError("target_plan_review_invalid")
        disposition_ids.add(cast(str, disposition["finding_id"]))
        revised = revised or disposition.get("action") == "revised"
    if disposition_ids != finding_ids:
        raise BundleContractError("target_plan_review_invalid")
    changed = reviewed_draft_hash != final_target_plan_hash
    if changed != revised:
        raise BundleContractError(
            "target_plan_review_revision_not_material"
            if revised
            else "target_plan_changed_without_review_revision"
        )
    return canonical_hash(review)


def _object(value: object, code: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise BundleContractError(code)
    return cast(dict[str, object], value)


def _exact_keys(value: dict[str, object], expected: set[str], code: str) -> None:
    if set(value) != expected:
        raise BundleContractError(code)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())
