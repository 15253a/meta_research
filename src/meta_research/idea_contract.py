from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import cast


REVIEW_CATEGORIES = {
    "question_alignment",
    "material_duplicate",
    "evidence_boundary",
    "falsifiability",
    "plan_usability",
}
DISPOSITION_ACTIONS = {"revised", "not_adopted"}
IDEA_OUTCOME_SCHEMA_REF = "meta-research/idea-outcome/v1"
IDEA_REVIEW_SCHEMA_V1_REF = "meta-research/idea-advisory-review/v1"
IDEA_REVIEW_SCHEMA_REF = "meta-research/idea-advisory-review/v2"
IDEA_CONTEXT_PACK_SCHEMA_REF = "meta-research/idea-context-pack/v1"
IDEA_CONTEXT_PACK_SCHEMA_V2_REF = "meta-research/idea-context-pack/v2"
IDEA_CONTEXT_PACK_SCHEMA_V3_REF = "meta-research/idea-context-pack/v3"
IDEA_CONTEXT_PACK_SCHEMA_V4_REF = "meta-research/idea-context-pack/v4"
MAX_IDEA_CONTEXT_EVIDENCE_REFS = 100
MAX_IDEA_CONTEXT_GUIDANCE_BINDINGS = 100
_IDEA_CONTEXT_PACK_V1_FIELDS = {
    "schema_ref",
    "cycle_ref",
    "accepted_question_binding",
    "accepted_evidence_refs",
    "literature_binding",
    "prior_accepted_bindings",
    "active_guidance_bindings",
}
_IDEA_CONTEXT_PACK_V2_FIELDS = _IDEA_CONTEXT_PACK_V1_FIELDS | {
    "evidence_reference_revision"
}
_IDEA_CONTEXT_PACK_V3_FIELDS = _IDEA_CONTEXT_PACK_V2_FIELDS
_PRIOR_REASONING_BINDING_FIELDS = {
    "stage",
    "commit_ref",
    "cycle_ref",
    "epoch",
    "disposition",
    "receipt",
    "request_ref",
    "run_ref",
    "outcome_ref",
    "outcome_kind",
    "run_completion_receipt",
    "outcome_receipt",
    "closure",
}
_MATERIAL_IDENTITY_FIELDS = {
    "key",
    "question_ref",
    "context_pack_ref",
    "notes",
}


class IdeaContractError(ValueError):
    """An Idea Outcome or advisory review violates the pure domain contract."""

    def __init__(
        self,
        code: str,
        *,
        detail_path: str | None = None,
        diagnostic: str | None = None,
        issues: tuple[object, ...] = (),
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail_path = detail_path
        self.diagnostic = diagnostic
        self.issues = tuple(issues)


def validate_idea_content(
    outcome: dict[str, object],
    review: dict[str, object],
    *,
    reviewed_draft: dict[str, object] | None = None,
    question_ref: str | None = None,
    context_pack_ref: str | None = None,
    accepted_evidence_refs: set[str] | None = None,
) -> tuple[str, str]:
    """Validate immutable Owner content and return outcome/review hashes."""

    outcome_hash = validate_idea_outcome(
        outcome,
        question_ref=question_ref,
        context_pack_ref=context_pack_ref,
        accepted_evidence_refs=accepted_evidence_refs,
    )
    if reviewed_draft is None:
        # Compatibility is safe only when no separate draft is claimed. A
        # revised result must carry the actual immutable bytes through AR/RM.
        if review.get("reviewed_draft_hash") != outcome_hash:
            raise IdeaContractError("idea_reviewed_draft_missing")
        reviewed_draft = outcome
    reviewed_draft_hash = validate_idea_outcome(
        reviewed_draft,
        question_ref=question_ref,
        context_pack_ref=context_pack_ref,
        accepted_evidence_refs=accepted_evidence_refs,
    )
    review_hash = validate_advisory_review(
        review,
        outcome_hash=outcome_hash,
        reviewed_draft_hash=reviewed_draft_hash,
    )
    return outcome_hash, review_hash


def idea_used_evidence_ref_paths(outcome: dict[str, object]) -> list[tuple[str, str]]:
    """Return (evidence_ref, json_path) pairs cited by a flat Idea outcome."""
    pairs: list[tuple[str, str]] = []
    if not isinstance(outcome, dict):
        return pairs
    if outcome.get("kind") == "IdeaSet":
        candidates = outcome.get("candidates")
        if isinstance(candidates, list):
            for idx, candidate in enumerate(candidates):
                if not isinstance(candidate, dict):
                    continue
                refs = candidate.get("evidence_refs", [])
                if not isinstance(refs, list) or any(not isinstance(value, str) or not value for value in refs):
                    raise IdeaContractError(
                        "accepted_evidence_ref_unbound",
                        detail_path=f"$.candidates[{idx}].evidence_refs",
                        diagnostic="Evidence reference lists must contain only non-empty ref strings.",
                    )
                for ridx, value in enumerate(refs):
                    pairs.append((value, f"$.candidates[{idx}].evidence_refs[{ridx}]"))
    elif outcome.get("kind") == "NoViableCandidate":
        no_viable = outcome.get("no_viable")
        if isinstance(no_viable, dict):
            refs = no_viable.get("evidence_refs", [])
            if not isinstance(refs, list) or any(not isinstance(value, str) or not value for value in refs):
                raise IdeaContractError(
                    "accepted_evidence_ref_unbound",
                    detail_path="$.no_viable.evidence_refs",
                    diagnostic="Evidence reference lists must contain only non-empty ref strings.",
                )
            for ridx, value in enumerate(refs):
                pairs.append((value, f"$.no_viable.evidence_refs[{ridx}]"))
    return pairs


def idea_used_evidence_refs(outcome: dict[str, object]) -> set[str]:
    """Exact immutable evidence identities actually cited by this outcome."""
    refs = {ref for ref, _path in idea_used_evidence_ref_paths(outcome)}
    if len(refs) > MAX_IDEA_CONTEXT_EVIDENCE_REFS:
        raise IdeaContractError(
            "idea_selected_evidence_too_large",
            diagnostic=(
                f"Cited evidence_refs count ({len(refs)}) exceeds "
                f"MAX_IDEA_CONTEXT_EVIDENCE_REFS ({MAX_IDEA_CONTEXT_EVIDENCE_REFS})."
            ),
        )
    return refs


def idea_validation_evidence_refs(context_pack: dict[str, object]) -> set[str] | None:
    # v4 freezes a discovery page, not the full eligible evidence universe.
    # RG authenticates actual cited identities before domain acceptance.
    if context_pack.get("schema_ref") == IDEA_CONTEXT_PACK_SCHEMA_V4_REF:
        return None
    return accepted_evidence_refs(context_pack)


def validate_idea_outcome(
    outcome: dict[str, object],
    *,
    question_ref: str | None,
    context_pack_ref: str | None,
    accepted_evidence_refs: set[str] | None,
) -> str:
    from meta_research.errors import ValidationIssueCollector

    if not isinstance(outcome, dict):
        collector = ValidationIssueCollector()
        collector.add("input.invalid", "$", message=f"Idea outcome must be a JSON object, got {type(outcome).__name__}.")
        raise IdeaContractError(
            "idea_outcome_not_object",
            detail_path="$",
            diagnostic=f"$: Idea outcome must be a JSON object, got {type(outcome).__name__}.",
            issues=collector.issues,
        )
    collector = ValidationIssueCollector()
    first_error: tuple[str, str | None, str | None] | None = None

    def record(code: str, issue_code: str, path: str, msg: str) -> None:
        nonlocal first_error
        collector.add(issue_code, path, message=msg)
        if first_error is None:
            first_error = (code, path, msg)

    if question_ref is not None and outcome.get("question_ref") != question_ref:
        record(
            "idea_outcome_question_mismatch",
            "input.invalid",
            "$.question_ref",
            f"$.question_ref={outcome.get('question_ref')!r} does not match frozen question_ref={question_ref!r}.",
        )
    if context_pack_ref is not None and outcome.get("context_pack_ref") != context_pack_ref:
        record(
            "idea_outcome_context_mismatch",
            "input.invalid",
            "$.context_pack_ref",
            f"$.context_pack_ref={outcome.get('context_pack_ref')!r} does not match frozen context_pack_ref={context_pack_ref!r}.",
        )
    if not isinstance(outcome.get("question_ref"), str) or not str(outcome.get("question_ref")).strip():
        record("question_ref_invalid", "input.invalid", "$.question_ref", "$.question_ref must be a non-empty string.")
    if not isinstance(outcome.get("context_pack_ref"), str) or not str(outcome.get("context_pack_ref")).strip():
        record("context_pack_ref_invalid", "input.invalid", "$.context_pack_ref", "$.context_pack_ref must be a non-empty string.")
    if "notes" in outcome and not isinstance(outcome["notes"], str):
        record("idea_notes_invalid", "input.invalid", "$.notes", "$.notes must be a string.")

    expected_root = {
        "kind",
        "question_ref",
        "context_pack_ref",
        "candidates",
        "recommendation",
        "no_viable",
    } | ({"notes"} if "notes" in outcome else set())
    if set(outcome) != expected_root:
        missing = sorted(expected_root - set(outcome))
        extra = sorted(set(outcome) - expected_root)
        record(
            "idea_set_shape_invalid" if outcome.get("kind") != "NoViableCandidate" else "no_viable_shape_invalid",
            "input.invalid",
            "$",
            f"Idea outcome root keys mismatch: missing={missing}, unexpected={extra}.",
        )

    kind = outcome.get("kind")
    if kind == "IdeaSet":
        _validate_flat_idea_set(outcome, accepted_evidence_refs, record)
    elif kind == "NoViableCandidate":
        _validate_flat_no_viable(outcome, accepted_evidence_refs, record)
    else:
        record(
            "idea_outcome_kind_invalid",
            "input.invalid",
            "$.kind",
            f"$.kind={kind!r} is invalid; expected 'IdeaSet' or 'NoViableCandidate'.",
        )

    if first_error is None:
        try:
            idea_used_evidence_refs(outcome)
        except IdeaContractError as error:
            record(error.code, "input.invalid", error.detail_path or "$", error.diagnostic or error.code)

    if first_error is not None:
        raise IdeaContractError(
            first_error[0],
            detail_path=first_error[1],
            diagnostic=first_error[2],
            issues=collector.issues,
        )
    return _canonical_hash(outcome)


def validate_advisory_review(review: dict[str, object], *, outcome_hash: str, reviewed_draft_hash: str | None = None) -> str:
    """Bind draft and final bytes; review feedback is part of native execution."""
    if (not isinstance(review, dict) or set(review) != {"schema_ref", "reviewed_draft_hash", "final_outcome_hash"}
        or review.get("schema_ref") != IDEA_REVIEW_SCHEMA_REF
        or review.get("final_outcome_hash") != outcome_hash
        or not isinstance(review.get("reviewed_draft_hash"), str)
        or len(review["reviewed_draft_hash"]) != 64
        or (reviewed_draft_hash is not None and review["reviewed_draft_hash"] != reviewed_draft_hash)):
        raise IdeaContractError("idea_review_binding_invalid")
    return _canonical_hash(review)


def validate_idea_context_pack(
    context_pack: dict[str, object],
    *,
    cycle_ref: str,
    accepted_question_binding: dict[str, object],
) -> set[str]:
    """Validate the pure shape of the current Idea invocation closure.

    The RG Owner verifies non-empty Evidence refs at command boundaries.  Empty
    packs remain valid historical artifacts after Evidence support is enabled.
    """

    if not isinstance(context_pack, dict):
        raise IdeaContractError("idea_context_pack_invalid")
    schema_ref = context_pack.get("schema_ref")
    if schema_ref == IDEA_CONTEXT_PACK_SCHEMA_V4_REF:
        return _validate_context_pack_v4(context_pack, cycle_ref=cycle_ref,
            accepted_question_binding=accepted_question_binding)
    expected_fields = (
        _IDEA_CONTEXT_PACK_V3_FIELDS
        if schema_ref == IDEA_CONTEXT_PACK_SCHEMA_V3_REF
        else (
            _IDEA_CONTEXT_PACK_V2_FIELDS
            if schema_ref == IDEA_CONTEXT_PACK_SCHEMA_V2_REF
            else _IDEA_CONTEXT_PACK_V1_FIELDS
        )
    )
    if "cycle_position" in context_pack:
        from meta_research.cycle_position import validate_cycle_position
        try:
            validate_cycle_position(context_pack["cycle_position"], cycle_ref=cycle_ref)
        except ValueError as error:
            raise IdeaContractError("idea_context_pack_invalid") from error
        expected_fields = expected_fields | {"cycle_position"}
    goal_fields = {"goal_revision_ref", "quest_goal_revision"} & set(context_pack)
    if goal_fields:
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
            raise IdeaContractError("idea_context_pack_invalid") from error
    expected_fields = expected_fields | goal_fields
    if set(context_pack) != expected_fields:
        raise IdeaContractError("idea_context_pack_invalid")
    if (
        schema_ref
        not in {
            IDEA_CONTEXT_PACK_SCHEMA_REF,
            IDEA_CONTEXT_PACK_SCHEMA_V2_REF,
            IDEA_CONTEXT_PACK_SCHEMA_V3_REF,
        }
        or context_pack["cycle_ref"] != cycle_ref
        or context_pack["accepted_question_binding"] != accepted_question_binding
    ):
        raise IdeaContractError("idea_context_pack_invalid")
    literature = context_pack["literature_binding"]
    if schema_ref == IDEA_CONTEXT_PACK_SCHEMA_REF:
        if literature is not None or context_pack["prior_accepted_bindings"] != []:
            raise IdeaContractError("idea_context_pack_invalid")
    elif schema_ref == IDEA_CONTEXT_PACK_SCHEMA_V2_REF:
        if context_pack["prior_accepted_bindings"] != []:
            raise IdeaContractError("idea_context_pack_invalid")
        if literature is not None:
            _validate_literature_binding(literature)
    else:
        _validate_question_literature_revision_binding(
            literature,
            question_ref=cast(dict[str, object], accepted_question_binding).get(
                "question_ref"
            ),
        )
        _validate_prior_reasoning_bindings(
            context_pack["prior_accepted_bindings"]
        )
    if schema_ref in {
        IDEA_CONTEXT_PACK_SCHEMA_V2_REF,
        IDEA_CONTEXT_PACK_SCHEMA_V3_REF,
    }:
        revision = context_pack["evidence_reference_revision"]
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
            raise IdeaContractError("idea_context_pack_invalid")
    refs = context_pack["accepted_evidence_refs"]
    if schema_ref == IDEA_CONTEXT_PACK_SCHEMA_REF and refs != []:
        # V1 never carried Evidence authority. Keep that immutable schema
        # violation on the original public error contract.
        raise IdeaContractError("idea_context_pack_invalid")
    if (
        not isinstance(refs, list)
        or len(refs) > MAX_IDEA_CONTEXT_EVIDENCE_REFS
        or not all(isinstance(item, str) and item for item in refs)
        or refs != sorted(set(refs))
    ):
        raise IdeaContractError("context_pack_evidence_bindings_invalid")
    guidance = context_pack["active_guidance_bindings"]
    if (
        not isinstance(guidance, list)
        or len(guidance) > MAX_IDEA_CONTEXT_GUIDANCE_BINDINGS
    ):
        raise IdeaContractError("idea_context_guidance_bindings_invalid")
    guidance_keys: list[tuple[str, str, int]] = []
    receipt_refs: list[str] = []
    expected_guidance_fields = {
        "schema_ref",
        "issuer",
        "constraint_ref",
        "scope_ref",
        "revision",
        "guidance",
        "guidance_hash",
        "receipt_ref",
        "receipt_hash",
    }
    for binding in guidance:
        if (
            not isinstance(binding, dict)
            or set(binding) != expected_guidance_fields
            or binding.get("schema_ref")
            != "meta-research/active-guidance-binding/v1"
            or binding.get("issuer") != "human_collaboration"
            or not isinstance(binding.get("revision"), int)
            or isinstance(binding.get("revision"), bool)
            or cast(int, binding.get("revision")) < 1
            or not isinstance(binding.get("guidance"), dict)
            or not binding.get("guidance")
            or not _is_hash(binding.get("guidance_hash"))
            or _canonical_hash(binding.get("guidance"))
            != binding.get("guidance_hash")
            or not _is_hash(binding.get("receipt_hash"))
        ):
            raise IdeaContractError("idea_context_guidance_bindings_invalid")
        _require_text(binding.get("constraint_ref"), "constraint_ref")
        _require_text(binding.get("scope_ref"), "scope_ref")
        _require_text(binding.get("receipt_ref"), "receipt_ref")
        constraint_ref = cast(str, binding["constraint_ref"])
        scope_ref = cast(str, binding["scope_ref"])
        receipt_ref = cast(str, binding["receipt_ref"])
        guidance_keys.append(
            (scope_ref, constraint_ref, cast(int, binding["revision"]))
        )
        receipt_refs.append(receipt_ref)
    if (
        guidance_keys != sorted(set(guidance_keys))
        or len(receipt_refs) != len(set(receipt_refs))
    ):
        raise IdeaContractError("idea_context_guidance_bindings_invalid")
    return set(cast(list[str], refs))


def literature_binding(
    context_pack: dict[str, object],
) -> dict[str, object] | None:
    value = context_pack.get("literature_binding")
    if value is None:
        return None
    if context_pack.get("schema_ref") == IDEA_CONTEXT_PACK_SCHEMA_V4_REF:
        _validate_literature_reference(value, context_pack["accepted_question_binding"].get("question_ref"))
        return value
    if context_pack.get("schema_ref") == IDEA_CONTEXT_PACK_SCHEMA_V3_REF:
        accepted = context_pack.get("accepted_question_binding")
        question_ref = (
            accepted.get("question_ref") if isinstance(accepted, dict) else None
        )
        _validate_question_literature_revision_binding(
            value, question_ref=question_ref
        )
    else:
        _validate_literature_binding(value)
    return cast(dict[str, object], value)


def _validate_question_literature_revision_binding(
    value: object, *, question_ref: object
) -> None:
    if not isinstance(value, dict) or set(value) != {
        "kind",
        "revision_ref",
        "question_ref",
        "literature_snapshot_ref",
        "records",
        "rm_acceptance_receipt_ref",
        "rg_question_association_receipt_ref",
        "receipt",
    }:
        raise IdeaContractError("idea_context_pack_invalid")
    receipt = value.get("receipt")
    if (
        value.get("kind") != "QuestionLiteratureRevision"
        or value.get("question_ref") != question_ref
        or not isinstance(value.get("records"), list)
        or not all(
            isinstance(value.get(field), str) and value.get(field)
            for field in (
                "revision_ref",
                "question_ref",
                "literature_snapshot_ref",
                "rm_acceptance_receipt_ref",
                "rg_question_association_receipt_ref",
            )
        )
        or not isinstance(receipt, dict)
        or receipt.get("status") != "accepted"
        or receipt.get("issuer") != "research_memory"
        or receipt.get("kind") != "question_literature_revision_acceptance"
        or receipt.get("subject_ref") != value.get("revision_ref")
        or receipt.get("receipt_ref") != value.get("rm_acceptance_receipt_ref")
        or not _is_hash(receipt.get("payload_hash"))
    ):
        raise IdeaContractError("idea_context_pack_invalid")


def _validate_prior_reasoning_bindings(value: object) -> None:
    if not isinstance(value, list) or not value:
        raise IdeaContractError("idea_context_pack_invalid")
    identities: list[tuple[str, int]] = []
    for binding in value:
        if not isinstance(binding, dict) or set(binding) != (
            _PRIOR_REASONING_BINDING_FIELDS
        ):
            raise IdeaContractError("idea_context_pack_invalid")
        closure = binding.get("closure")
        if (
            binding.get("stage") != "reasoning"
            or binding.get("disposition") != "completed"
            or binding.get("outcome_kind") != "reasoning_outcome"
            or not isinstance(binding.get("epoch"), int)
            or isinstance(binding.get("epoch"), bool)
            or cast(int, binding["epoch"]) < 1
            or not all(
                isinstance(binding.get(field), str) and binding.get(field)
                for field in (
                    "commit_ref",
                    "cycle_ref",
                    "request_ref",
                    "run_ref",
                    "outcome_ref",
                )
            )
            or not isinstance(closure, dict)
            or closure.get("transition_kind")
            not in {"next_cycle_proposal", "candidate_completion"}
        ):
            raise IdeaContractError("idea_context_pack_invalid")
        _validate_public_receipt(
            binding.get("run_completion_receipt"),
            issuer="agent_runtime",
            subject_ref=binding.get("run_ref"),
        )
        _validate_public_receipt(
            binding.get("outcome_receipt"),
            issuer="research_graph",
            subject_ref=binding.get("outcome_ref"),
        )
        _validate_public_receipt(
            binding.get("receipt"),
            issuer="advancement_engine",
            subject_ref=binding.get("commit_ref"),
        )
        identities.append(
            (cast(str, binding["cycle_ref"]), cast(int, binding["epoch"]))
        )
    if identities != sorted(set(identities), key=lambda item: item[1]):
        raise IdeaContractError("idea_context_pack_invalid")


def _validate_public_receipt(
    value: object, *, issuer: str, subject_ref: object
) -> None:
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "status",
            "issuer",
            "kind",
            "receipt_ref",
            "subject_ref",
            "payload_hash",
        }
        or value.get("status") != "accepted"
        or value.get("issuer") != issuer
        or value.get("subject_ref") != subject_ref
        or not isinstance(value.get("kind"), str)
        or not value.get("kind")
        or not isinstance(value.get("receipt_ref"), str)
        or not value.get("receipt_ref")
        or not _is_hash(value.get("payload_hash"))
    ):
        raise IdeaContractError("idea_context_pack_invalid")


def _validate_literature_binding(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {
        "schema_ref",
        "snapshot_ref",
        "snapshot_hash",
        "initialization_id",
        "draft_revision",
        "draft_hash",
        "receipt",
    }:
        raise IdeaContractError("idea_context_pack_invalid")
    receipt = value.get("receipt")
    revision = value.get("draft_revision")
    if (
        value.get("schema_ref")
        != "meta-research/idea-literature-binding/v1"
        or not all(
            isinstance(value.get(field), str) and value.get(field)
            for field in ("snapshot_ref", "initialization_id")
        )
        or not isinstance(value.get("snapshot_hash"), str)
        or len(cast(str, value["snapshot_hash"])) != 64
        or not isinstance(value.get("draft_hash"), str)
        or len(cast(str, value["draft_hash"])) != 64
        or not isinstance(revision, int)
        or isinstance(revision, bool)
        or revision < 1
        or not isinstance(receipt, dict)
        or set(receipt)
        != {
            "status",
            "issuer",
            "kind",
            "receipt_ref",
            "subject_ref",
            "payload_hash",
        }
        or receipt.get("status") != "accepted"
        or receipt.get("issuer") != "research_memory"
        or receipt.get("kind") != "literature_snapshot_acceptance"
        or receipt.get("subject_ref") != value.get("snapshot_ref")
        or not isinstance(receipt.get("receipt_ref"), str)
        or not receipt.get("receipt_ref")
        or not isinstance(receipt.get("payload_hash"), str)
        or len(cast(str, receipt["payload_hash"])) != 64
    ):
        raise IdeaContractError("idea_context_pack_invalid")


def evidence_reference_revision(context_pack: dict[str, object]) -> int | None:
    value = context_pack.get("evidence_reference_revision")
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise IdeaContractError("idea_context_pack_invalid")
    return value


def material_text(value: str) -> str:
    """Collapse whitespace only; preserve math symbols, operators, superscripts, and decimals."""

    return " ".join(value.split())


def material_outcome_hash(outcome: dict[str, object]) -> str:
    """Hash research meaning while excluding identity-only cosmetic changes."""

    return _canonical_hash(_material_value(outcome))


def _material_value(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _material_value(item)
            for key, item in value.items()
            if key not in _MATERIAL_IDENTITY_FIELDS
            and not (key == "notes" and isinstance(item, str) and not item.strip())
        }
    if isinstance(value, list):
        # Outcome list order and duplicate copies are not research changes.
        normalized = (_material_value(item) for item in value)
        unique = {_canonical_json(item): item for item in normalized}
        return [unique[key] for key in sorted(unique)]
    if isinstance(value, str):
        return material_text(value)
    return value


def accepted_evidence_refs(context_pack: dict[str, object]) -> set[str]:
    value = context_pack.get("accepted_evidence_refs", [])
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item for item in value
    ):
        raise IdeaContractError("context_pack_evidence_bindings_invalid")
    return set(cast(list[str], value))


def _validate_flat_idea_set(
    outcome: dict[str, object],
    accepted_refs: set[str] | None,
    record,
) -> None:
    if outcome.get("no_viable") is not None:
        record(
            "idea_set_shape_invalid",
            "input.invalid",
            "$.no_viable",
            "$.no_viable must be null when kind is 'IdeaSet'.",
        )
    candidates = outcome.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        record(
            "idea_set_empty",
            "input.invalid",
            "$.candidates",
            "$.candidates must be a non-empty array of Idea candidates.",
        )
    else:
        keys_seen: dict[str, int] = {}
        material_seen: dict[str, tuple[int, str]] = {}
        required = {"key", "direction", "rationale", "unknowns", "evidence_refs"}
        for index, candidate in enumerate(candidates):
            cand_path = f"$.candidates[{index}]"
            if not isinstance(candidate, dict):
                record(
                    "idea_candidate_shape_invalid",
                    "input.invalid",
                    cand_path,
                    f"{cand_path} must be a JSON object, got {type(candidate).__name__}.",
                )
                continue
            if set(candidate) != required:
                missing = sorted(required - set(candidate))
                extra = sorted(set(candidate) - required)
                record(
                    "idea_candidate_shape_invalid",
                    "input.invalid",
                    cand_path,
                    f"{cand_path} keys mismatch: missing={missing}, unexpected={extra}.",
                )
                continue
            for field in ("key", "direction", "rationale"):
                if not isinstance(candidate[field], str) or not str(candidate[field]).strip():
                    record(
                        f"{field}_invalid",
                        "input.invalid",
                        f"{cand_path}.{field}",
                        f"{cand_path}.{field} must be a non-empty string.",
                    )
            if not isinstance(candidate["unknowns"], str):
                record(
                    "unknowns_invalid",
                    "input.invalid",
                    f"{cand_path}.unknowns",
                    f"{cand_path}.unknowns must be a string.",
                )
            _validate_flat_evidence_refs(
                candidate["evidence_refs"],
                accepted_refs,
                path=f"{cand_path}.evidence_refs",
                record=record,
            )
            candidate_key = candidate["key"]
            if isinstance(candidate_key, str) and candidate_key.strip():
                if candidate_key in keys_seen:
                    first_idx = keys_seen[candidate_key]
                    record(
                        "idea_candidate_key_duplicate",
                        "input.invalid",
                        f"{cand_path}.key",
                        f"{cand_path}.key={candidate_key!r} duplicates $.candidates[{first_idx}].key.",
                    )
                else:
                    keys_seen[candidate_key] = index
                if (
                    isinstance(candidate["direction"], str)
                    and isinstance(candidate["rationale"], str)
                    and isinstance(candidate["unknowns"], str)
                    and isinstance(candidate["evidence_refs"], list)
                ):
                    material_candidate = {k: v for k, v in candidate.items() if k != "key"}
                    material_digest = _canonical_hash(_material_value(material_candidate))
                    if material_digest in material_seen:
                        first_idx, first_key = material_seen[material_digest]
                        record(
                            "idea_candidate_material_duplicate",
                            "input.invalid",
                            cand_path,
                            (
                                f"{cand_path} (key={candidate_key!r}) is materially identical to "
                                f"$.candidates[{first_idx}] (key={first_key!r})."
                            ),
                        )
                    else:
                        material_seen[material_digest] = (index, candidate_key)
    recommendation = outcome.get("recommendation")
    if recommendation is not None and (not isinstance(recommendation, str) or not recommendation.strip()):
        record(
            "recommendation_invalid",
            "input.invalid",
            "$.recommendation",
            "$.recommendation must be null or a non-empty string.",
        )


def _validate_flat_no_viable(
    outcome: dict[str, object],
    accepted_refs: set[str] | None,
    record,
) -> None:
    if outcome.get("candidates") is not None:
        record(
            "no_viable_shape_invalid",
            "input.invalid",
            "$.candidates",
            "$.candidates must be null when kind is 'NoViableCandidate'.",
        )
    if outcome.get("recommendation") is not None:
        record(
            "no_viable_shape_invalid",
            "input.invalid",
            "$.recommendation",
            "$.recommendation must be null when kind is 'NoViableCandidate'.",
        )
    no_viable = outcome.get("no_viable")
    required_nv = {"summary", "considered", "overturn_conditions", "evidence_refs"}
    if not isinstance(no_viable, dict):
        record(
            "no_viable_shape_invalid",
            "input.invalid",
            "$.no_viable",
            "$.no_viable must be a JSON object when kind is 'NoViableCandidate'.",
        )
        return
    if set(no_viable) != required_nv:
        missing = sorted(required_nv - set(no_viable))
        extra = sorted(set(no_viable) - required_nv)
        record(
            "no_viable_shape_invalid",
            "input.invalid",
            "$.no_viable",
            f"$.no_viable keys mismatch: missing={missing}, unexpected={extra}.",
        )
        return
    if not isinstance(no_viable["summary"], str) or not no_viable["summary"].strip():
        record("summary_invalid", "input.invalid", "$.no_viable.summary", "$.no_viable.summary must be a non-empty string.")
    considered = no_viable["considered"]
    if not isinstance(considered, list) or not considered:
        record(
            "candidate_families_missing",
            "input.invalid",
            "$.no_viable.considered",
            "$.no_viable.considered must be a non-empty array.",
        )
    else:
        for index, item in enumerate(considered):
            item_path = f"$.no_viable.considered[{index}]"
            if not isinstance(item, dict) or set(item) != {"approach", "why_unviable"}:
                record(
                    "candidate_family_shape_invalid",
                    "input.invalid",
                    item_path,
                    f"{item_path} must be an object with exact keys ['approach', 'why_unviable'].",
                )
                continue
            for field in ("approach", "why_unviable"):
                if not isinstance(item[field], str) or not item[field].strip():
                    record(
                        f"{field}_invalid",
                        "input.invalid",
                        f"{item_path}.{field}",
                        f"{item_path}.{field} must be a non-empty string.",
                    )
    overturn = no_viable["overturn_conditions"]
    if not isinstance(overturn, list) or not overturn:
        record(
            "overturn_conditions_missing",
            "input.invalid",
            "$.no_viable.overturn_conditions",
            "$.no_viable.overturn_conditions must be a non-empty array of non-empty strings.",
        )
    else:
        for index, cond in enumerate(overturn):
            if not isinstance(cond, str) or not cond.strip():
                record(
                    "overturn_conditions_invalid",
                    "input.invalid",
                    f"$.no_viable.overturn_conditions[{index}]",
                    f"$.no_viable.overturn_conditions[{index}] must be a non-empty string.",
                )
    _validate_flat_evidence_refs(
        no_viable["evidence_refs"],
        accepted_refs,
        path="$.no_viable.evidence_refs",
        record=record,
    )


def _validate_flat_evidence_refs(
    refs: object,
    accepted_refs: set[str] | None,
    *,
    path: str,
    record,
) -> None:
    if not isinstance(refs, list):
        record(
            "accepted_evidence_ref_unbound",
            "input.invalid",
            path,
            f"{path} must be a JSON array of evidence ref strings.",
        )
        return
    for index, item in enumerate(refs):
        if not isinstance(item, str) or not item.strip():
            record(
                "accepted_evidence_ref_unbound",
                "input.invalid",
                f"{path}[{index}]",
                f"{path}[{index}] must be a non-empty evidence ref string.",
            )
        elif accepted_refs is not None and item not in accepted_refs:
            record(
                "accepted_evidence_ref_unbound",
                "reference.invalid",
                f"{path}[{index}]",
                f"{path}[{index}] references unbound evidence ref not present in frozen accepted_evidence_refs.",
            )


def _validate_text_object(value: object, fields: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != fields:
        raise IdeaContractError(f"{label}_shape_invalid")
    for field in fields:
        _require_text(value[field], f"{label}_{field}")


def _require_text_list(
    value: object, label: str, *, detail_path: str | None = None
) -> None:
    loc = detail_path or label
    if not isinstance(value, list) or not value:
        raise IdeaContractError(
            f"{label}_missing",
            detail_path=detail_path,
            diagnostic=f"{loc} must be a non-empty array of non-empty strings.",
        )
    for index, item in enumerate(value):
        _require_text(
            item,
            label,
            detail_path=f"{detail_path}[{index}]" if detail_path else None,
        )


def _require_text(
    value: object, label: str, *, detail_path: str | None = None
) -> None:
    if not isinstance(value, str) or not value.strip():
        loc = detail_path or label
        raise IdeaContractError(
            f"{label}_invalid",
            detail_path=detail_path,
            diagnostic=f"{loc} must be a non-empty string.",
        )


def _is_hash(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        character in "0123456789abcdef" for character in value
    )


def _canonical_hash(value: object) -> str:
    payload = _canonical_json(value)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _validate_literature_reference(value, question_ref):
    if value is None:
        return
    fields={"kind","revision_ref","question_ref","literature_snapshot_ref",
        "rm_acceptance_receipt_ref","rg_question_association_receipt_ref","receipt",
        "records_hash","record_count","records_preview"}
    if not isinstance(value,dict) or set(value)!=fields or value["kind"]!="QuestionLiteratureReference" or type(value["record_count"])is not int or value["record_count"]<0 or not _is_hash(value["records_hash"]):
        raise IdeaContractError("idea_context_pack_invalid")
    # Pure receipt/identity shape check; Owner separately compares this reference
    # to the exact accepted revision. The empty records here are never authority.
    structural={k:v for k,v in value.items() if k not in {"records_hash","record_count","records_preview"}}
    structural.update(kind="QuestionLiteratureRevision",records=[])
    _validate_question_literature_revision_binding(structural,question_ref=question_ref)
    page=value["records_preview"]
    if not isinstance(page,dict) or type(page.get("items"))is not list or page.get("shown_count")!=len(page["items"]) or page.get("total_count")!=value["record_count"] or len(page["items"])>24 or page.get("truncated")!=(len(page["items"])<value["record_count"]):
        raise IdeaContractError("idea_context_pack_invalid")


def _validate_context_pack_v4(pack, *, cycle_ref, accepted_question_binding):
    goal_fields = {"goal_revision_ref", "quest_goal_revision"} & set(pack)
    if goal_fields:
        from meta_research.quest_goal import validate_stage_quest_goal_binding
        expected_quest_ref = (
            accepted_question_binding.get("quest_ref")
            if isinstance(accepted_question_binding, dict)
            else None
        )
        try:
            validate_stage_quest_goal_binding(
                pack,
                expected_quest_ref=(
                    expected_quest_ref if isinstance(expected_quest_ref, str) else None
                ),
            )
        except ValueError as error:
            raise IdeaContractError("idea_context_pack_invalid") from error
    if set(pack) - {"cycle_position", *goal_fields} not in (_IDEA_CONTEXT_PACK_V2_FIELDS|{"evidence_page"}, _IDEA_CONTEXT_PACK_V2_FIELDS|{"evidence_page", "creation_basis"}):
        raise IdeaContractError("idea_context_pack_invalid")
    if "cycle_position" in pack:
        from meta_research.cycle_position import validate_cycle_position
        try:
            validate_cycle_position(pack["cycle_position"], cycle_ref=cycle_ref)
        except ValueError as error:
            raise IdeaContractError("idea_context_pack_invalid") from error
    creation=pack.get("creation_basis")
    if creation is not None and (not isinstance(creation,dict) or set(creation)!={"basis_ref","basis_hash","kind"} or not isinstance(creation["basis_ref"],str) or not _is_hash(creation["basis_hash"]) or creation["kind"] not in {"prepared","literature_revised"}):
        raise IdeaContractError("idea_context_pack_invalid")
    legacy={k:v for k,v in pack.items() if k not in {"evidence_page", "creation_basis", "cycle_position", *goal_fields}}
    legacy.update(schema_ref=IDEA_CONTEXT_PACK_SCHEMA_V2_REF,literature_binding=None,prior_accepted_bindings=[])
    refs=validate_idea_context_pack(legacy,cycle_ref=cycle_ref,accepted_question_binding=accepted_question_binding)
    page=pack["evidence_page"]
    if page is None:
        if refs or pack["evidence_reference_revision"] != 0:
            raise IdeaContractError("idea_context_pack_invalid")
    elif not isinstance(page,dict) or set(page)!={"schema_ref","total_count","shown_count","offset","limit","next_offset","selection","complete","references_hash"} or page["schema_ref"]!="meta-research/evidence-reference-page/v1" or type(page["total_count"])is not int or page["total_count"]<len(refs) or page["shown_count"]!=len(refs) or page["total_count"]!=pack["evidence_reference_revision"] or page["offset"]!=0 or page["limit"]!=32 or len(refs)>32 or page["references_hash"]!=_canonical_hash(sorted(refs)) or page["complete"]!=(len(refs)==page["total_count"]) or page["next_offset"]!=(len(refs) if len(refs)<page["total_count"] else None):
        raise IdeaContractError("idea_context_pack_invalid")
    _validate_literature_reference(pack["literature_binding"],accepted_question_binding.get("question_ref"))
    validate_reasoning_handoff_references(pack["prior_accepted_bindings"])
    return refs


def validate_reasoning_handoff_references(prior: object) -> None:
    """Validate the shared frozen predecessor reference used by research stages."""
    if not isinstance(prior,list) or len(prior)>1:
        raise IdeaContractError("idea_context_pack_invalid")
    for item in prior:
        if not isinstance(item,dict) or set(item)-{"research_notes","handoff_notes"}!={"kind","cycle_ref","commit_ref","outcome_ref","closure_hash","receipt","outcome_receipt","scientific_summary","exact_reader"} or item["kind"]!="ReasoningHandoffReference" or not _is_hash(item["closure_hash"]) or item["exact_reader"]!="research_memory.stage_context.read":
            raise IdeaContractError("idea_context_pack_invalid")
        if "research_notes" in item and not isinstance(item["research_notes"], list):
            raise IdeaContractError("idea_context_pack_invalid")
        if "handoff_notes" in item:
            note = item["handoff_notes"]
            if (not isinstance(note, dict) or set(note) != {"text", "source_utf8_bytes", "truncated"}
                or not isinstance(note["text"], str)
                or type(note["source_utf8_bytes"]) is not int
                or note["source_utf8_bytes"] != len(note["text"].encode())
                or note["truncated"] is not False):
                raise IdeaContractError("idea_context_pack_invalid")
        _validate_public_receipt(item["receipt"],issuer="advancement_engine",subject_ref=item["commit_ref"])
        _validate_public_receipt(item["outcome_receipt"],issuer="research_graph",subject_ref=item["outcome_ref"])
