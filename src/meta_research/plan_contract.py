from __future__ import annotations

import re
from typing import cast

from meta_research.errors import ValidationIssueCollector
from meta_research.idea_contract import (
    IdeaContractError,
    _validate_literature_reference,
    validate_idea_outcome,
    validate_reasoning_handoff_references,
)
from meta_research.owners.common import canonical_hash, canonical_json


PLAN_CONTEXT_PACK_SCHEMA_REF = "meta-research/plan-context-pack/v1"
PLAN_DOCUMENT_SCHEMA_REF = "meta-research/plan-document/v1"
PLAN_REVIEW_SCHEMA_REF = "meta-research/plan-advisory-review/v1"
EVIDENCE_REF_SCHEMA_REF = "meta-research/evidence-ref/v1"
GENERIC_EVIDENCE_KINDS = frozenset({"HumanInput", "ScientificOutcome", "AssetVersion", "LiteratureSnapshot"})
UNIFIED_EVIDENCE_ENTITY_KINDS = frozenset({
    "material",
    "target_commit",
    "variant_run",
    "evaluation_attempt",
    "metric_result",
    "baseline",
    "dataset",
    "environment",
    "asset_version",
    "soft_constraint",
    "literature_snapshot",
    "literature",
    "literature_reference",
    "paper",
    "human_response",
    "guidance_delivery",
    "human_request",
    "guidance_effect",
    "goal_revision",
    "reasoning_outcome",
})
MAX_PLAN_OBLIGATIONS = 64
MAX_PLAN_EVIDENCE_REFS = 256
MAX_PLAN_WORK_BRIEFS = 64
MAX_PLAN_EXPERIMENT_BRIEFS = MAX_PLAN_WORK_BRIEFS
PLAN_TEXT_MAX_CHARS = 8_192

_OBLIGATION_STATUSES = {"covered", "gap"}
_BUNDLE_DISPOSITIONS = {"work_required", "no_new_work_required"}
_SELECTED_BINDING_KEYS = {
    "entity_kind",
    "category",
    "canonical_ref",
    "quest_ref",
    "reader",
    "metadata",
}
_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")


class PlanContractError(ValueError):
    """A Plan candidate or its frozen invocation closure is invalid."""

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


def adoption_binding_with_reader_quest(binding, quest_ref):
    """Keep the accepted source identity when making its reader Quest explicit."""
    from meta_research.research_pagination import with_reader_quest
    return {**binding, "reader": with_reader_quest(binding["reader"], quest_ref)}


def _contains_hex64(value: object) -> bool:
    if isinstance(value, str):
        return bool(_HEX64_RE.search(value))
    if isinstance(value, dict):
        return any(_contains_hex64(k) or _contains_hex64(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_contains_hex64(item) for item in value)
    return False


def validate_plan_context_pack(
    context_pack: dict[str, object],
    *,
    cycle_ref: str,
    accepted_question_binding: dict[str, object],
) -> dict[str, dict[str, object]]:
    """Validate the exact Plan inputs and return EvidenceRefs by identity."""

    expected_keys = (
        {
            "schema_ref",
            "cycle_ref",
            "accepted_question_binding",
            "accepted_idea_set_binding",
            "evidence_catalog",
            "evidence_reference_revision",
        }
        | ({"evidence_catalog_page"} if "evidence_catalog_page" in context_pack else set())
        | ({"cycle_position"} if "cycle_position" in context_pack else set())
        | ({"creation_basis"} if "creation_basis" in context_pack else set())
        | ({"literature_binding"} if "literature_binding" in context_pack else set())
        | ({"prior_accepted_bindings"} if "prior_accepted_bindings" in context_pack else set())
        | (
            {"goal_revision_ref", "quest_goal_revision"}
            if "goal_revision_ref" in context_pack and "quest_goal_revision" in context_pack
            else set()
        )
    )
    _exact_keys(context_pack, expected_keys, "plan_context_pack_invalid")

    if "creation_basis" in context_pack:
        creation = context_pack["creation_basis"]
        if (
            not isinstance(creation, dict)
            or set(creation) != {"basis_ref", "basis_hash", "kind"}
            or not _text(creation.get("basis_ref"))
            or not isinstance(creation.get("kind"), str)
            or creation.get("kind") not in {"prepared", "literature_revised"}
        ):
            raise PlanContractError("plan_context_pack_invalid")
        _sha256(creation.get("basis_hash"), "plan_context_pack_invalid")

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
            raise PlanContractError("plan_context_pack_invalid") from error

    if (
        context_pack.get("schema_ref") != PLAN_CONTEXT_PACK_SCHEMA_REF
        or context_pack.get("cycle_ref") != cycle_ref
        or context_pack.get("accepted_question_binding") != accepted_question_binding
    ):
        raise PlanContractError("plan_context_pack_invalid")

    if "cycle_position" in context_pack:
        from meta_research.cycle_position import validate_cycle_position
        try:
            validate_cycle_position(context_pack["cycle_position"], cycle_ref=cycle_ref)
        except ValueError as error:
            raise PlanContractError("plan_context_pack_invalid") from error

    if "prior_accepted_bindings" in context_pack:
        try:
            validate_reasoning_handoff_references(context_pack["prior_accepted_bindings"])
        except IdeaContractError as error:
            raise PlanContractError("plan_context_pack_invalid") from error

    question_ref = accepted_question_binding.get("question_ref")
    if not _text(question_ref):
        raise PlanContractError("plan_context_pack_invalid")

    if "literature_binding" in context_pack and context_pack["literature_binding"] is not None:
        try:
            _validate_literature_reference(context_pack["literature_binding"], question_ref)
        except IdeaContractError as error:
            raise PlanContractError("plan_context_pack_invalid") from error

    idea_binding = _object(
        context_pack.get("accepted_idea_set_binding"),
        "plan_idea_set_binding_invalid",
    )
    _validate_idea_set_binding(idea_binding, question_ref=cast(str, question_ref))

    revision = context_pack.get("evidence_reference_revision")
    catalog = context_pack.get("evidence_catalog")
    if (
        not isinstance(revision, int)
        or isinstance(revision, bool)
        or revision < 0
        or not isinstance(catalog, list)
        or len(catalog) > MAX_PLAN_EVIDENCE_REFS
        or revision != len(catalog)
    ):
        raise PlanContractError("plan_evidence_catalog_invalid")

    evidence_by_ref: dict[str, dict[str, object]] = {}
    for value in catalog:
        evidence = _object(value, "plan_evidence_ref_invalid")
        ref = evidence.get("evidence_ref")
        if _text(ref):
            if ref in evidence_by_ref:
                raise PlanContractError("plan_evidence_catalog_invalid")
            evidence_by_ref[cast(str, ref)] = evidence
    return evidence_by_ref


def plan_cited_evidence_ref_paths(document: dict[str, object]) -> list[tuple[str, str]]:
    """Collect (evidence_ref, json_path) pairs from obligations[].evidence_uses[]."""
    pairs: list[tuple[str, str]] = []
    if not isinstance(document, dict):
        return pairs
    obligations = document.get("obligations")
    if not isinstance(obligations, list):
        return pairs
    for ob_idx, obligation in enumerate(obligations):
        if not isinstance(obligation, dict):
            continue
        uses = obligation.get("evidence_uses")
        if not isinstance(uses, list):
            continue
        for use_idx, use in enumerate(uses):
            if not isinstance(use, dict):
                continue
            ref = use.get("evidence_ref")
            if isinstance(ref, str) and ref.strip():
                pairs.append((ref, f"$.obligations[{ob_idx}].evidence_uses[{use_idx}].evidence_ref"))
    return pairs


def plan_evidence_uses(document: dict[str, object]) -> list[dict[str, object]]:
    """Flatten obligations[].evidence_uses into [{obligation_key, evidence_ref, claim}, ...]."""
    flattened: list[dict[str, object]] = []
    if not isinstance(document, dict):
        return flattened
    obligations = document.get("obligations")
    if not isinstance(obligations, list):
        return flattened
    for obligation in obligations:
        if not isinstance(obligation, dict):
            continue
        ob_key = obligation.get("key")
        uses = obligation.get("evidence_uses")
        if not isinstance(uses, list):
            continue
        for use in uses:
            if not isinstance(use, dict):
                continue
            flattened.append({
                "obligation_key": ob_key,
                "evidence_ref": use.get("evidence_ref"),
                "claim": use.get("claim"),
            })
    return flattened


def selected_plan_evidence_catalog(
    document: dict[str, object],
    frozen_catalog: list[dict[str, object]] | tuple[dict[str, object], ...] = (),
) -> list[dict[str, object]]:
    """Validate and return unified top-level selected_evidence_bindings."""
    del frozen_catalog
    selected = document.get("selected_evidence_bindings")
    if not isinstance(selected, list):
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            detail_path="$.selected_evidence_bindings",
            diagnostic="$.selected_evidence_bindings must be a JSON array.",
        )
    result: list[dict[str, object]] = []
    seen_refs: set[str] = set()
    for index, raw in enumerate(selected):
        entry_path = f"$.selected_evidence_bindings[{index}]"
        entry = _object(raw, "plan_selected_evidence_invalid", path=entry_path)
        _exact_keys(entry, _SELECTED_BINDING_KEYS, "plan_selected_evidence_invalid", path=entry_path)
        entity_kind = entry.get("entity_kind")
        if not isinstance(entity_kind, str) or entity_kind not in UNIFIED_EVIDENCE_ENTITY_KINDS:
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                detail_path=f"{entry_path}.entity_kind",
                diagnostic=f"{entry_path}.entity_kind={entity_kind!r} is not a recognized evidence kind.",
            )
        for field in ("category", "canonical_ref", "quest_ref"):
            _require_text(entry.get(field), "plan_selected_evidence_invalid", field_name=f"{entry_path}.{field}")
        canonical_ref = cast(str, entry["canonical_ref"])
        if canonical_ref in seen_refs:
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                detail_path=f"{entry_path}.canonical_ref",
                diagnostic=f"{entry_path}: duplicate canonical_ref={canonical_ref!r}.",
            )
        reader = _object(entry.get("reader"), "plan_selected_evidence_invalid", path=f"{entry_path}.reader")
        _exact_keys(reader, {"operation_id", "arguments"}, "plan_selected_evidence_invalid", path=f"{entry_path}.reader")
        _require_text(reader.get("operation_id"), "plan_selected_evidence_invalid", field_name=f"{entry_path}.reader.operation_id")
        if not isinstance(reader.get("arguments"), dict):
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                detail_path=f"{entry_path}.reader.arguments",
                diagnostic=f"{entry_path}.reader.arguments must be a JSON object.",
            )
        if not isinstance(entry.get("metadata"), dict):
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                detail_path=f"{entry_path}.metadata",
                diagnostic=f"{entry_path}.metadata must be a JSON object.",
            )
        if _contains_hex64(canonical_ref) or _contains_hex64(reader) or _contains_hex64(entry["metadata"]):
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                detail_path=entry_path,
                diagnostic=f"{entry_path} must not contain 64-hex hashes.",
            )
        seen_refs.add(canonical_ref)
        result.append(entry)
    return result


def validate_plan_document(
    document: dict[str, object],
    *,
    question_ref: str,
    idea_set_ref: str,
    context_pack_ref: str,
    context_pack_hash: str,
    accepted_idea_set: dict[str, object],
    evidence_by_ref: dict[str, dict[str, object]],
    evidence_reference_revision: int,
) -> str:
    """Validate a 3-block PlanDocument in one pass and return its immutable hash."""
    del evidence_by_ref
    collector = ValidationIssueCollector()
    first_error: tuple[str, str | None, str | None] | None = None

    def record(code: str, issue_code: str, path: str, message: str) -> None:
        nonlocal first_error
        collector.add(issue_code, path, message=message)
        if first_error is None:
            first_error = (code, path, message)

    if not isinstance(document, dict):
        record("plan_document_invalid", "input.invalid", "$", "PlanDocument must be a JSON object.")
        raise PlanContractError(
            first_error[0], detail_path=first_error[1], diagnostic=first_error[2], issues=collector.issues
        )

    expected_root = {
        "schema_ref",
        "kind",
        "question_ref",
        "idea_set_ref",
        "context_pack_ref",
        "rationale",
        "obligations",
        "work_briefs",
        "gap_set",
        "bundle_disposition",
        "selected_evidence_bindings",
    } | ({"notes"} if "notes" in document else set())
    if set(document) != expected_root:
        missing = sorted(expected_root - set(document))
        extra = sorted(set(document) - expected_root)
        record(
            "plan_document_invalid",
            "input.invalid",
            "$",
            f"PlanDocument root keys mismatch: missing={missing}, unexpected={extra}.",
        )

    if "notes" in document and not isinstance(document["notes"], str):
        record("plan_notes_invalid", "input.invalid", "$.notes", "$.notes must be a string.")

    if (
        document.get("schema_ref") != PLAN_DOCUMENT_SCHEMA_REF
        or document.get("kind") != "PlanDocument"
        or document.get("question_ref") != question_ref
        or document.get("idea_set_ref") != idea_set_ref
        or document.get("context_pack_ref") != context_pack_ref
    ):
        record(
            "plan_document_source_invalid",
            "input.invalid",
            "$",
            "PlanDocument identity mismatch against frozen request bindings.",
        )

    if (
        not isinstance(context_pack_hash, str)
        or len(context_pack_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in context_pack_hash)
        or not isinstance(evidence_reference_revision, int)
        or isinstance(evidence_reference_revision, bool)
    ):
        record(
            "plan_document_source_invalid",
            "input.invalid",
            "$",
            "Invalid frozen context_pack_hash or evidence_reference_revision.",
        )

    if not _text(document.get("rationale")):
        record("plan_rationale_invalid", "input.invalid", "$.rationale", "$.rationale must be a non-empty string.")

    selected_by_ref: dict[str, dict[str, object]] = {}
    selected_valid = False
    if "selected_evidence_bindings" in document:
        try:
            selected_list = selected_plan_evidence_catalog(document)
            selected_by_ref = {cast(str, item["canonical_ref"]): item for item in selected_list}
            selected_valid = True
        except PlanContractError as error:
            record(
                error.code,
                "input.invalid",
                error.detail_path or "$.selected_evidence_bindings",
                error.diagnostic or error.code,
            )

    candidate_refs: tuple[str, ...] = ()
    try:
        candidate_refs = _accepted_candidate_refs(accepted_idea_set, question_ref=question_ref)
    except PlanContractError as error:
        record(error.code, "input.invalid", "$", error.diagnostic or error.code)

    obligations = document.get("obligations")
    obligation_keys: set[str] = set()
    gap_keys: set[str] = set()
    if not isinstance(obligations, list) or not obligations or len(obligations) > MAX_PLAN_OBLIGATIONS:
        record(
            "plan_obligations_invalid",
            "input.invalid",
            "$.obligations",
            f"$.obligations must be a non-empty array with at most {MAX_PLAN_OBLIGATIONS} entries.",
        )
    else:
        required_ob_keys = {"key", "statement", "minimum_support", "status", "evidence_uses", "gap_reason"}
        for ob_idx, ob in enumerate(obligations):
            ob_path = f"$.obligations[{ob_idx}]"
            if not isinstance(ob, dict):
                record("plan_obligations_invalid", "input.invalid", ob_path, f"{ob_path} must be an object.")
                continue
            if set(ob) != required_ob_keys:
                missing = sorted(required_ob_keys - set(ob))
                extra = sorted(set(ob) - required_ob_keys)
                record(
                    "plan_obligations_invalid",
                    "input.invalid",
                    ob_path,
                    f"{ob_path} keys mismatch: missing={missing}, unexpected={extra}.",
                )
                continue
            ob_key = ob.get("key")
            if not _text(ob_key):
                record("plan_obligations_invalid", "input.invalid", f"{ob_path}.key", f"{ob_path}.key must be a non-empty string.")
            elif ob_key in obligation_keys:
                record("plan_obligations_invalid", "input.invalid", f"{ob_path}.key", f"{ob_path}.key duplicates an earlier obligation key.")
            else:
                obligation_keys.add(cast(str, ob_key))
            if not _text(ob.get("statement")):
                record("plan_obligations_invalid", "input.invalid", f"{ob_path}.statement", f"{ob_path}.statement must be a non-empty string.")
            if not _text(ob.get("minimum_support")):
                record("plan_obligations_invalid", "input.invalid", f"{ob_path}.minimum_support", f"{ob_path}.minimum_support must be a non-empty string.")

            status = ob.get("status")
            uses = ob.get("evidence_uses")
            gap_reason = ob.get("gap_reason")
            valid_uses: list[dict[str, object]] = []
            if not isinstance(uses, list):
                record("plan_evidence_use_invalid", "input.invalid", f"{ob_path}.evidence_uses", f"{ob_path}.evidence_uses must be an array.")
            else:
                for u_idx, raw_use in enumerate(uses):
                    u_path = f"{ob_path}.evidence_uses[{u_idx}]"
                    if not isinstance(raw_use, dict) or set(raw_use) != {"evidence_ref", "claim"}:
                        record(
                            "plan_evidence_use_invalid",
                            "input.invalid",
                            u_path,
                            f"{u_path} must be an object with exact keys ['claim', 'evidence_ref'].",
                        )
                        continue
                    ev_ref = raw_use.get("evidence_ref")
                    if not _text(ev_ref):
                        record("plan_evidence_use_invalid", "input.invalid", f"{u_path}.evidence_ref", f"{u_path}.evidence_ref must be a non-empty string.")
                    elif selected_valid and ev_ref not in selected_by_ref:
                        record(
                            "plan_evidence_ref_unbound",
                            "reference.invalid",
                            f"{u_path}.evidence_ref",
                            f"{u_path}.evidence_ref is not resolved in selected_evidence_bindings.",
                        )
                    if not _text(raw_use.get("claim")):
                        record("plan_evidence_use_invalid", "input.invalid", f"{u_path}.claim", f"{u_path}.claim must be a non-empty string.")
                    valid_uses.append(raw_use)

            if status not in _OBLIGATION_STATUSES:
                record("plan_coverage_invalid", "input.invalid", f"{ob_path}.status", f"{ob_path}.status must be 'covered' or 'gap'.")
            elif status == "covered":
                if not valid_uses:
                    record(
                        "plan_coverage_invalid",
                        "input.invalid",
                        f"{ob_path}.evidence_uses",
                        f"{ob_path}: status='covered' requires at least one entry in evidence_uses; otherwise use status='gap'.",
                    )
                if gap_reason is not None:
                    record(
                        "plan_coverage_invalid",
                        "input.invalid",
                        f"{ob_path}.gap_reason",
                        f"{ob_path}: status='covered' requires gap_reason=null.",
                    )
            else:
                if _text(ob_key):
                    gap_keys.add(cast(str, ob_key))
                if not _text(gap_reason):
                    record(
                        "plan_coverage_invalid",
                        "input.invalid",
                        f"{ob_path}.gap_reason",
                        f"{ob_path}: status='gap' requires a non-empty gap_reason.",
                    )

    gap_set = document.get("gap_set")
    if (
        not isinstance(gap_set, list)
        or not all(_text(key) for key in gap_set)
        or len(gap_set) != len(set(cast(list[str], gap_set)))
        or set(cast(list[str], gap_set)) != gap_keys
    ):
        record(
            "plan_gap_set_invalid",
            "input.invalid",
            "$.gap_set",
            f"$.gap_set must match the unique keys of obligations with status='gap': {sorted(gap_keys)!r}.",
        )

    work_briefs = document.get("work_briefs")
    if not isinstance(work_briefs, list) or len(work_briefs) > MAX_PLAN_WORK_BRIEFS:
        record(
            "plan_work_brief_invalid",
            "input.invalid",
            "$.work_briefs",
            f"$.work_briefs must be an array with at most {MAX_PLAN_WORK_BRIEFS} entries.",
        )
    else:
        seen_brief_keys: set[str] = set()
        required_brief_keys = {"key", "obligation_keys", "goal", "design_and_constraints", "idea_refs"}
        candidate_set = set(candidate_refs)
        for b_idx, brief in enumerate(work_briefs):
            b_path = f"$.work_briefs[{b_idx}]"
            if not isinstance(brief, dict):
                record("plan_work_brief_invalid", "input.invalid", b_path, f"{b_path} must be an object.")
                continue
            if set(brief) != required_brief_keys:
                missing = sorted(required_brief_keys - set(brief))
                extra = sorted(set(brief) - required_brief_keys)
                record(
                    "plan_work_brief_invalid",
                    "input.invalid",
                    b_path,
                    f"{b_path} keys mismatch: missing={missing}, unexpected={extra}.",
                )
                continue
            b_key = brief.get("key")
            if not _text(b_key):
                record("plan_work_brief_invalid", "input.invalid", f"{b_path}.key", f"{b_path}.key must be a non-empty string.")
            elif b_key in seen_brief_keys:
                record("plan_work_brief_invalid", "input.invalid", f"{b_path}.key", f"{b_path}.key duplicates an earlier brief key.")
            else:
                seen_brief_keys.add(cast(str, b_key))
            if not _text(brief.get("goal")):
                record("plan_work_brief_invalid", "input.invalid", f"{b_path}.goal", f"{b_path}.goal must be a non-empty string.")
            if not _text(brief.get("design_and_constraints")):
                record(
                    "plan_work_brief_invalid",
                    "input.invalid",
                    f"{b_path}.design_and_constraints",
                    f"{b_path}.design_and_constraints must be a non-empty string.",
                )
            ob_keys_val = brief.get("obligation_keys")
            if (
                not isinstance(ob_keys_val, list)
                or not ob_keys_val
                or not all(_text(item) for item in ob_keys_val)
                or len(ob_keys_val) != len(set(cast(list[str], ob_keys_val)))
            ):
                record(
                    "plan_gap_brief_closure_invalid",
                    "input.invalid",
                    f"{b_path}.obligation_keys",
                    f"{b_path}.obligation_keys must be a non-empty array of unique gap obligation keys.",
                )
            else:
                non_gap = [k for k in ob_keys_val if k not in gap_keys]
                if non_gap:
                    record(
                        "plan_gap_brief_closure_invalid",
                        "input.invalid",
                        f"{b_path}.obligation_keys",
                        f"{b_path}.obligation_keys references non-gap obligations: {non_gap!r}.",
                    )
            idea_refs = brief.get("idea_refs")
            if (
                not isinstance(idea_refs, list)
                or not all(_text(item) for item in idea_refs)
                or len(idea_refs) != len(set(cast(list[str], idea_refs)))
            ):
                record(
                    "plan_work_brief_invalid",
                    "input.invalid",
                    f"{b_path}.idea_refs",
                    f"{b_path}.idea_refs must be an array of unique Idea candidate keys.",
                )
            elif candidate_set:
                unknown_ideas = [ref for ref in idea_refs if ref not in candidate_set]
                if unknown_ideas:
                    record(
                        "plan_work_brief_invalid",
                        "reference.invalid",
                        f"{b_path}.idea_refs",
                        f"{b_path}.idea_refs references unknown Idea candidate key(s): {unknown_ideas!r}.",
                    )

        expected_disposition = "work_required" if work_briefs else "no_new_work_required"
        if document.get("bundle_disposition") != expected_disposition:
            record(
                "plan_bundle_disposition_invalid",
                "input.invalid",
                "$.bundle_disposition",
                f"$.bundle_disposition must be {expected_disposition!r} for {len(work_briefs)} work_brief(s).",
            )

    if first_error is not None:
        raise PlanContractError(
            first_error[0],
            detail_path=first_error[1],
            diagnostic=canonical_json(collector.as_stage_rejection(max_items=8)),
            issues=collector.issues,
        )
    return canonical_hash(document)


def validate_plan_review(review: dict[str, object], *, final_plan_hash: str, reviewed_draft_hash: str) -> str:
    """Bind draft and final bytes; review feedback is part of native execution."""
    if (
        not isinstance(review, dict)
        or set(review) != {"schema_ref", "reviewed_draft_hash", "final_plan_hash"}
        or review.get("schema_ref") != PLAN_REVIEW_SCHEMA_REF
        or review.get("final_plan_hash") != final_plan_hash
        or not isinstance(review.get("reviewed_draft_hash"), str)
        or len(review["reviewed_draft_hash"]) != 64
        or (reviewed_draft_hash is not None and review["reviewed_draft_hash"] != reviewed_draft_hash)
    ):
        raise PlanContractError("plan_review_binding_invalid")
    return canonical_hash(review)


def material_plan_hash(document: dict[str, object]) -> str:
    """Hash Plan meaning while ignoring invocation-only source identities."""
    return canonical_hash(_material_value(document))


def legacy_material_plan_hash(document: dict[str, object]) -> str:
    """Retained for historical AgentRuntime replay verification."""
    return canonical_hash(_legacy_material_value(document))


def _validate_idea_set_binding(
    binding: dict[str, object], *, question_ref: str
) -> None:
    _exact_keys(
        binding,
        {
            "outcome_ref",
            "outcome_kind",
            "content_ref",
            "payload_hash",
            "outcome_hash",
            "content_receipt",
            "outcome_receipt",
            "stage_commit_ref",
            "stage_commit_receipt",
            "idea_set",
        },
        "plan_idea_set_binding_invalid",
    )
    for field in ("outcome_ref", "content_ref", "stage_commit_ref"):
        _require_text(binding.get(field), "plan_idea_set_binding_invalid")
    for field in ("payload_hash", "outcome_hash"):
        _sha256(binding.get(field), "plan_idea_set_binding_invalid")
    if binding.get("outcome_kind") != "idea_set":
        raise PlanContractError("plan_idea_set_binding_invalid")
    idea_set = _object(binding.get("idea_set"), "plan_idea_set_binding_invalid")
    try:
        validated_hash = validate_idea_outcome(
            idea_set,
            question_ref=question_ref,
            context_pack_ref=cast(str, idea_set.get("context_pack_ref")),
            accepted_evidence_refs=None,
        )
    except (IdeaContractError, TypeError) as error:
        raise PlanContractError("plan_idea_set_binding_invalid") from error
    if validated_hash != binding.get("outcome_hash"):
        raise PlanContractError("plan_idea_set_binding_invalid")
    _validate_receipt(
        binding.get("content_receipt"),
        issuer="research_memory",
        kind="idea_outcome_content_acceptance",
        subject_ref=cast(str, binding["content_ref"]),
        code="plan_idea_set_binding_invalid",
    )
    _validate_receipt(
        binding.get("outcome_receipt"),
        issuer="research_graph",
        kind="idea_outcome_accepted",
        subject_ref=cast(str, binding["outcome_ref"]),
        code="plan_idea_set_binding_invalid",
    )
    _validate_receipt(
        binding.get("stage_commit_receipt"),
        issuer="advancement_engine",
        kind="stage_commit",
        subject_ref=cast(str, binding["stage_commit_ref"]),
        code="plan_idea_set_binding_invalid",
    )


def _accepted_candidate_refs(
    idea_set: dict[str, object], *, question_ref: str
) -> tuple[str, ...]:
    if idea_set.get("kind") != "IdeaSet" or idea_set.get("question_ref") != question_ref:
        raise PlanContractError("plan_accepted_idea_set_invalid")
    candidates = idea_set.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise PlanContractError("plan_accepted_idea_set_invalid")
    refs: list[str] = []
    for value in candidates:
        candidate = _object(value, "plan_accepted_idea_set_invalid")
        ref = candidate.get("key")
        if not _text(ref) or ref in refs:
            raise PlanContractError("plan_accepted_idea_set_invalid")
        refs.append(cast(str, ref))
    return tuple(refs)


def _validate_receipt(
    value: object,
    *,
    issuer: str,
    kind: str | None,
    subject_ref: str,
    code: str,
) -> dict[str, object]:
    receipt = _object(value, code)
    _exact_keys(
        receipt,
        {
            "status",
            "issuer",
            "kind",
            "receipt_ref",
            "subject_ref",
            "payload_hash",
        },
        code,
    )
    if (
        receipt.get("status") != "accepted"
        or receipt.get("issuer") != issuer
        or (kind is not None and receipt.get("kind") != kind)
        or receipt.get("subject_ref") != subject_ref
        or not _text(receipt.get("kind"))
        or not _text(receipt.get("receipt_ref"))
    ):
        raise PlanContractError(code)
    _sha256(receipt.get("payload_hash"), code)
    return receipt


def _material_value(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _material_value(item)
            for key, item in value.items()
            if key not in {"context_pack_ref", "context_pack_hash", "evidence_reference_revision"}
        }
    if isinstance(value, list):
        return [_material_value(item) for item in value]
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def _legacy_material_value(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _legacy_material_value(item)
            for key, item in value.items()
            if key not in {"context_pack_ref", "context_pack_hash", "evidence_reference_revision"}
        }
    if isinstance(value, list):
        return [_legacy_material_value(item) for item in value]
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    return value


def _object(
    value: object,
    code: str,
    *,
    diagnostic: str | None = None,
    path: str | None = None,
) -> dict[str, object]:
    if not isinstance(value, dict):
        effective = diagnostic or (
            f"{path} must be a JSON object, got {type(value).__name__}."
            if path
            else None
        )
        raise PlanContractError(code, detail_path=path, diagnostic=effective)
    return cast(dict[str, object], value)


def _exact_keys(
    value: dict[str, object],
    expected: set[str],
    code: str,
    *,
    diagnostic: str | None = None,
    path: str | None = None,
) -> None:
    if set(value) != expected:
        if diagnostic is not None:
            effective: str | None = diagnostic
        elif path is not None:
            missing = sorted(expected - set(value))
            extra = sorted(set(value) - expected)
            effective = f"{path} keys mismatch: missing={missing}, unexpected={extra}."
        else:
            effective = None
        raise PlanContractError(code, detail_path=path, diagnostic=effective)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= PLAN_TEXT_MAX_CHARS


def _require_text(
    value: object, code: str, *, field_name: str | None = None
) -> None:
    if not isinstance(value, str) or not value.strip():
        label = field_name or "text field"
        raise PlanContractError(code, detail_path=field_name, diagnostic=f"{label} must be a nonempty string.")
    if len(value) > PLAN_TEXT_MAX_CHARS:
        label = field_name or "text field"
        raise PlanContractError(
            code,
            detail_path=field_name,
            diagnostic=f"{label} exceeds PLAN_TEXT_MAX_CHARS ({PLAN_TEXT_MAX_CHARS} chars, got {len(value)}).",
        )


def _sha256(value: object, code: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise PlanContractError(code)
