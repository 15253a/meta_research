from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import cast

from meta_research.context_history import validate_history_page
from meta_research.errors import ContractViolation, ValidationIssueCollector
from meta_research.owners.common import OwnerConflict, canonical_hash, new_ref

HistoricalEvidenceResolver = Callable[[str], "dict[str, object] | None"]
EvidenceRefResolver = Callable[[str, str], "object"]


SCIENTIFIC_OUTCOME_SCHEMA_REF = "meta-research/scientific-outcome/v2"
REASONING_STAGE_OUTPUT_SCHEMA_REF = "meta-research/reasoning-stage-output/v2"
REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF = (
    "meta-research/reasoning-research-context/v3"
)
REASONING_REVIEW_SCHEMA_REF = "meta-research/reasoning-review/v1"
REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF = (
    "meta-research/reasoning-autonomous-checkpoint/v2"
)
AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF = (
    "meta-research/autonomous-question-scope/v2"
)
AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF = (
    "meta-research/autonomous-question-proposal/v2"
)
NEXT_CYCLE_PROPOSAL_SCHEMA_REF = "meta-research/next-cycle-proposal/v2"
CANDIDATE_COMPLETION_SCHEMA_REF = "meta-research/complete-quest/v2"
REASONING_SUCCESSOR_ENTRY_STAGES = ("idea", "plan", "reasoning")
NEW_QUESTION_ENTRY_STAGES = ("idea", "plan")
NEW_QUESTION_PLACEHOLDER = "$new_question"
ACQUISITION_MODES = frozenset({"direct", "deepfetch"})
TRANSITION_KINDS = frozenset({"next_cycle", "complete_quest"})
MAX_CRUXES = 5
MAX_DELIVERABLES = 64
FORMAL_QUESTION_FIELDS = (
    "title",
    "objective",
    "completion_criteria",
    "background",
    "scope_and_constraints",
)
REQUIRED_FORMAL_QUESTION_FIELDS = ("title", "objective", "completion_criteria")
SCIENTIFIC_OUTCOME_CONTENT_FIELDS = frozenset(
    {
        "essence",
        "key_findings",
        "cruxes",
        "big_picture",
        "reframing",
        "question_impacts",
    }
)
_OUTCOME_AUTHORITATIVE_FIELDS = frozenset(
    {
        "schema_ref",
        "kind",
        "outcome_ref",
        "stage_run_request_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
        "foreground_epoch",
        "is_authoritative",
    }
)
_OUTCOME_FIELDS = _OUTCOME_AUTHORITATIVE_FIELDS | SCIENTIFIC_OUTCOME_CONTENT_FIELDS
_NEW_QUESTION_WIRE_FIELDS = frozenset({"question", "why_separate", "acquisition_mode"})
_NEXT_CYCLE_WIRE_FIELDS = frozenset(
    {
        "kind",
        "cycle_focus",
        "entry_stage",
        "target_question_ref",
        "reuse_idea_set_ref",
    }
)
_COMPLETE_QUEST_WIRE_FIELDS = frozenset({"kind", "rationale", "deliverables"})
_WIRE_ROOT_FIELDS = frozenset({"outcome", "new_question", "transition"})
_LITERATURE_EVIDENCE_BASES = {
    "title_lead",
    "citation_context",
    "abstract",
    "verified_fulltext",
}
_SCIENTIFIC_FINDINGS = {"supporting", "negative", "partial", "context"}
from meta_research.plan_contract import UNIFIED_EVIDENCE_ENTITY_KINDS

_SUBSTANTIVE_EVIDENCE_KINDS = {
    "LiteratureRecord",
    "MetricResult",
    "WorkProduct",
    "HumanInput",
    *UNIFIED_EVIDENCE_ENTITY_KINDS,
}
_DIAGNOSTIC_EVIDENCE_KINDS = {"LogAsset", "AnalysisAsset", "CheckpointArtifact"}
VALID_CITATION_KINDS: tuple[str, ...] = (
    "LiteratureRecord",
    "MetricResult",
    "WorkProduct",
    "HumanInput",
    "LogAsset",
    "AnalysisAsset",
    "CheckpointArtifact",
    "ScientificOutcome",
    "AssetVersion",
    "LiteratureSnapshot",
    *sorted(UNIFIED_EVIDENCE_ENTITY_KINDS),
)
_EVIDENCE_REUSE_LEAF_FIELDS = {
    "schema_ref",
    "kind",
    "role",
    "evidence_ref",
    "evidence_item_ref",
    "source_role_ref",
    "source_variant_run_ref",
    "source_evaluation_attempt_ref",
    "source_subject_kind",
    "source_subject_ref",
    "target_commit_ref",
    "asset_version_ref",
    "evidence_catalog_entry_hash",
    "evidence_use_hashes",
    "evidence_asset_receipt",
    "evidence_role_receipt",
    "formal_measurement_acceptance_receipt",
    "target_commit_acceptance_receipt",
}
_REASONING_SOURCE_FIELDS = frozenset(
    {
        "source_quest_ref",
        "source_cycle_ref",
        "source_reasoning_stage_run_request_ref",
        "source_scientific_outcome_ref",
        "source_question_ref",
        "source_foreground_epoch",
    }
)
_AUTONOMOUS_PROPOSAL_FIELDS = _REASONING_SOURCE_FIELDS | {
    "schema_ref",
    "kind",
    "creation_mode",
    "question",
    "why_separate",
    "acquisition_mode",
    "is_authoritative",
}
_AUTONOMOUS_SCOPE_FIELDS = _REASONING_SOURCE_FIELDS | {
    "schema_ref",
    "kind",
    "creation_mode",
    "question_blueprint",
    "why_separate",
    "acquisition_mode",
    "entry_stage",
    "typed_skip_basis_refs_by_stage",
    "is_authoritative",
}
_NEXT_CYCLE_PROPOSAL_FIELDS = _REASONING_SOURCE_FIELDS | {
    "schema_ref",
    "kind",
    "cycle_focus",
    "target_question_ref",
    "target_question_anchor_ref",
    "created_question_ref",
    "entry_stage",
    "reuse_idea_set_ref",
    "typed_skip_basis_refs_by_stage",
    "is_authoritative",
}
CANDIDATE_COMPLETION_BASE_FIELDS = frozenset(
    _REASONING_SOURCE_FIELDS
    | {
        "schema_ref",
        "kind",
        "current_quest_ref",
        "current_goal_revision_ref",
        "completion_milestone_basis_refs",
        "rationale",
        "is_authoritative",
    }
)
CANDIDATE_COMPLETION_OPTIONAL_FIELDS = frozenset({"deliverables"})
CANDIDATE_COMPLETION_FIELDS = (
    CANDIDATE_COMPLETION_BASE_FIELDS | CANDIDATE_COMPLETION_OPTIONAL_FIELDS
)
_DELIVERABLE_ITEM_FIELDS = frozenset({"version_ref", "title", "path"})


def _raise_collected_violation(collector: ValidationIssueCollector) -> None:
    if not collector.issues:
        return
    primary_code = (
        "reference.invalid"
        if all(issue.code == "reference.invalid" for issue in collector.issues)
        else "input.invalid"
    )
    raise ContractViolation(
        primary_code,
        path=collector.issues[0].path,
        message=collector.issues[0].message,
        issues=collector.issues,
    )


def validate_candidate_completion_deliverables(
    deliverables: object,
    *,
    code: str = "complete_quest_deliverables_invalid",
) -> list[dict[str, object]]:
    """Validate optional complete_quest deliverable bindings."""

    if not isinstance(deliverables, list) or len(deliverables) > MAX_DELIVERABLES:
        raise ReasoningContractError(code)
    seen: set[tuple[str, str | None]] = set()
    validated: list[dict[str, object]] = []
    for item in deliverables:
        if not isinstance(item, dict) or set(item) != _DELIVERABLE_ITEM_FIELDS:
            raise ReasoningContractError(code)
        version_ref = _require_text(item.get("version_ref"), code)
        title = _require_text(item.get("title"), code)
        path = item.get("path")
        if path is not None:
            if (
                not isinstance(path, str)
                or not path.strip()
                or path.startswith("/")
                or "\\" in path
                or "\x00" in path
                or any(seg in {"", ".", ".."} for seg in path.split("/"))
            ):
                raise ReasoningContractError(code)
        pair = (version_ref, path)
        if pair in seen:
            raise ReasoningContractError(code)
        seen.add(pair)
        validated.append({"version_ref": version_ref, "title": title, "path": path})
    return validated


def validate_candidate_completion_fields(
    candidate: object,
    *,
    quest_ref: str | None = None,
    code: str = "complete_quest_invalid",
) -> None:
    """Validate complete_quest key bounds and optional deliverables."""
    del quest_ref
    if not isinstance(candidate, dict):
        raise ReasoningContractError(code)
    keys = set(candidate)
    if not (
        CANDIDATE_COMPLETION_BASE_FIELDS <= keys
        and keys <= CANDIDATE_COMPLETION_FIELDS
    ):
        raise ReasoningContractError(code)
    if "deliverables" in candidate:
        validate_candidate_completion_deliverables(
            candidate["deliverables"], code=code
        )


def material_reasoning_outcome_hash(output: dict[str, object]) -> str:
    """Hash Reasoning output cleanly (no volatile research_time_basis)."""

    return canonical_hash(output)


def bind_autonomous_checkpoint_outcome_ref(
    output: dict[str, object],
    checkpoint: dict[str, object],
) -> dict[str, object]:
    """Bind action='create' outcome_ref back to the original checkpoint outcome_ref."""

    checkpoint_outcome = checkpoint.get("scientific_outcome")
    expected_ref = (
        checkpoint_outcome.get("outcome_ref")
        if isinstance(checkpoint_outcome, dict)
        else None
    )
    if not isinstance(expected_ref, str) or not expected_ref:
        return output
    bound = deepcopy(output)
    outcome = bound.get("scientific_outcome")
    if isinstance(outcome, dict):
        outcome["outcome_ref"] = expected_ref
    scope = bound.get("autonomous_scope")
    if isinstance(scope, dict):
        scope["source_scientific_outcome_ref"] = expected_ref
        skip_basis = scope.get("typed_skip_basis_refs_by_stage")
        if isinstance(skip_basis, dict):
            scope["typed_skip_basis_refs_by_stage"] = {
                stage: [expected_ref] for stage in skip_basis
            }
    return bound


class ReasoningContractError(ValueError):
    """A Reasoning candidate or one of its frozen bindings is invalid."""

    def __init__(self, message: str, *, feedback: str = "") -> None:
        super().__init__(message)
        self.feedback = feedback

    @property
    def detail_code(self) -> str:
        """The machine identifier before any field/value diagnostic."""
        return str(self).partition(":")[0]

    @property
    def diagnostic(self) -> str:
        return str(self) + (": " + self.feedback if self.feedback else "")


def validate_new_reasoning_successor_entry(output: dict[str, object]) -> None:
    """Apply current entry policy to new outputs, not immutable history reads."""

    for field in ("next_cycle_proposal", "autonomous_scope"):
        route = output.get(field)
        if not isinstance(route, dict):
            continue
        entry_stage = route.get("entry_stage")
        if entry_stage not in REASONING_SUCCESSOR_ENTRY_STAGES:
            raise ReasoningContractError("reasoning_next_cycle_entry_stage_forbidden")
        if (
            route.get("target_question_ref") == NEW_QUESTION_PLACEHOLDER
            and entry_stage not in NEW_QUESTION_ENTRY_STAGES
        ):
            raise ReasoningContractError("reasoning_next_cycle_entry_stage_forbidden")


def _normalize_formal_question_wire(
    question: object,
    *,
    path: str,
    collector: ValidationIssueCollector,
) -> dict[str, str] | None:
    if not isinstance(question, dict):
        collector.add("input.invalid", path, message="question must be an object with 5 fields")
        return None
    allowed = set(FORMAL_QUESTION_FIELDS)
    extra = sorted(set(question) - allowed)
    if extra:
        collector.add(
            "input.invalid",
            path,
            expected=",".join(FORMAL_QUESTION_FIELDS),
            message=f"unexpected question keys: {','.join(extra)}",
        )
    normalized: dict[str, str] = {}
    for field in REQUIRED_FORMAL_QUESTION_FIELDS:
        val = question.get(field)
        if not isinstance(val, str) or not val.strip():
            collector.add(
                "input.invalid",
                f"{path}.{field}",
                message=f"{field} must be a non-empty string",
            )
        else:
            normalized[field] = val
    for field in ("background", "scope_and_constraints"):
        val = question.get(field, "")
        if val is None:
            normalized[field] = ""
        elif not isinstance(val, str):
            collector.add(
                "input.invalid",
                f"{path}.{field}",
                message=f"{field} must be a string",
            )
        else:
            normalized[field] = val
    return normalized if len(normalized) == 5 else None


def _collect_wire_outcome_issues(
    outcome: object,
    *,
    collector: ValidationIssueCollector,
    current_question_ref: str,
    quest_question_refs: set[str] | None,
) -> dict[str, object] | None:
    if not isinstance(outcome, dict):
        collector.add("input.invalid", "outcome", message="outcome must be a JSON object")
        return None
    extra = sorted(set(outcome) - SCIENTIFIC_OUTCOME_CONTENT_FIELDS)
    missing = sorted(SCIENTIFIC_OUTCOME_CONTENT_FIELDS - set(outcome))
    if extra:
        collector.add(
            "input.invalid",
            "outcome",
            expected=",".join(sorted(SCIENTIFIC_OUTCOME_CONTENT_FIELDS)),
            message=f"unexpected outcome keys (outcome_ref and disposition are forbidden): {','.join(extra)}",
        )
    if missing:
        collector.add(
            "input.invalid",
            "outcome",
            expected=",".join(sorted(SCIENTIFIC_OUTCOME_CONTENT_FIELDS)),
            message=f"missing outcome keys: {','.join(missing)}",
        )

    essence = outcome.get("essence")
    if not isinstance(essence, str) or not essence.strip():
        collector.add("input.invalid", "outcome.essence", message="essence must be a non-empty string")

    big_picture = outcome.get("big_picture")
    if not isinstance(big_picture, str) or not big_picture.strip():
        collector.add("input.invalid", "outcome.big_picture", message="big_picture must be a non-empty string")

    reframing = outcome.get("reframing")
    if reframing is not None and (not isinstance(reframing, str) or not reframing.strip()):
        collector.add("input.invalid", "outcome.reframing", message="reframing must be null or a non-empty string")

    raw_findings = outcome.get("key_findings")
    findings: list[dict[str, object]] = []
    if not isinstance(raw_findings, list):
        collector.add("input.invalid", "outcome.key_findings", message="key_findings must be an array")
    else:
        for idx, item in enumerate(raw_findings):
            item_path = f"outcome.key_findings[{idx}]"
            if not isinstance(item, dict) or set(item) != {"statement", "evidence_refs"}:
                collector.add(
                    "input.invalid",
                    item_path,
                    expected="statement,evidence_refs",
                    message="each key_finding requires exactly statement and evidence_refs",
                )
                continue
            stmt = item.get("statement")
            if not isinstance(stmt, str) or not stmt.strip():
                collector.add("input.invalid", f"{item_path}.statement", message="statement must be non-empty")
            refs = item.get("evidence_refs")
            if not isinstance(refs, list) or not refs:
                collector.add(
                    "input.invalid",
                    f"{item_path}.evidence_refs",
                    message="each key_finding must cite at least one evidence_ref",
                )
                continue
            clean_refs: list[str] = []
            seen_refs: set[str] = set()
            for r_idx, ref in enumerate(refs):
                if not isinstance(ref, str) or not ref.strip():
                    collector.add(
                        "input.invalid",
                        f"{item_path}.evidence_refs[{r_idx}]",
                        message="evidence_ref must be a non-empty string",
                    )
                elif ref in seen_refs:
                    collector.add(
                        "input.invalid",
                        f"{item_path}.evidence_refs[{r_idx}]",
                        message="duplicate evidence_ref in key_finding",
                    )
                else:
                    seen_refs.add(ref)
                    clean_refs.append(ref)
            if isinstance(stmt, str) and stmt.strip() and clean_refs:
                findings.append({"statement": stmt, "evidence_refs": clean_refs})

    raw_cruxes = outcome.get("cruxes")
    cruxes: list[dict[str, str]] = []
    if not isinstance(raw_cruxes, list):
        collector.add("input.invalid", "outcome.cruxes", message="cruxes must be an array")
    else:
        if len(raw_cruxes) > MAX_CRUXES:
            collector.add(
                "input.invalid",
                "outcome.cruxes",
                expected=f"<= {MAX_CRUXES} items",
                message=f"cruxes allows at most {MAX_CRUXES} items",
            )
        for idx, item in enumerate(raw_cruxes):
            item_path = f"outcome.cruxes[{idx}]"
            if not isinstance(item, dict) or set(item) != {"problem", "why_critical"}:
                collector.add(
                    "input.invalid",
                    item_path,
                    expected="problem,why_critical",
                    message="each crux requires exactly problem and why_critical",
                )
                continue
            prob = item.get("problem")
            why = item.get("why_critical")
            if not isinstance(prob, str) or not prob.strip():
                collector.add("input.invalid", f"{item_path}.problem", message="problem must be non-empty")
            if not isinstance(why, str) or not why.strip():
                collector.add("input.invalid", f"{item_path}.why_critical", message="why_critical must be non-empty")
            if isinstance(prob, str) and prob.strip() and isinstance(why, str) and why.strip():
                cruxes.append({"problem": prob, "why_critical": why})

    if isinstance(raw_findings, list) and isinstance(raw_cruxes, list) and not raw_findings and not raw_cruxes:
        collector.add(
            "input.invalid",
            "outcome.key_findings",
            message="key_findings and cruxes cannot both be empty",
        )

    raw_impacts = outcome.get("question_impacts")
    impacts: list[dict[str, str]] = []
    if not isinstance(raw_impacts, list):
        collector.add("input.invalid", "outcome.question_impacts", message="question_impacts must be an array")
    else:
        seen_q: set[str] = set()
        for idx, item in enumerate(raw_impacts):
            item_path = f"outcome.question_impacts[{idx}]"
            if not isinstance(item, dict) or set(item) != {"question_ref", "statement"}:
                collector.add(
                    "input.invalid",
                    item_path,
                    expected="question_ref,statement",
                    message="each question_impact requires exactly question_ref and statement",
                )
                continue
            qref = item.get("question_ref")
            stmt = item.get("statement")
            if not isinstance(qref, str) or not qref.strip():
                collector.add("input.invalid", f"{item_path}.question_ref", message="question_ref must be non-empty")
            elif qref == current_question_ref:
                collector.add(
                    "input.invalid",
                    f"{item_path}.question_ref",
                    message="question_impacts must exclude the current question",
                )
            elif qref in seen_q:
                collector.add(
                    "input.invalid",
                    f"{item_path}.question_ref",
                    message="duplicate question_ref in question_impacts",
                )
            elif quest_question_refs is not None and qref not in quest_question_refs:
                collector.add(
                    "reference.invalid",
                    f"{item_path}.question_ref",
                    message="question_ref does not belong to the current Quest",
                )
            else:
                seen_q.add(qref)
            if not isinstance(stmt, str) or not stmt.strip():
                collector.add("input.invalid", f"{item_path}.statement", message="statement must be non-empty")
            if isinstance(qref, str) and qref.strip() and isinstance(stmt, str) and stmt.strip():
                impacts.append({"question_ref": qref, "statement": stmt})

    if collector.issues:
        return None
    return {
        "essence": cast(str, essence),
        "key_findings": findings,
        "cruxes": cruxes,
        "big_picture": cast(str, big_picture),
        "reframing": cast(str | None, reframing),
        "question_impacts": impacts,
    }


def _collect_wire_new_question_issues(
    new_question: object,
    *,
    collector: ValidationIssueCollector,
) -> dict[str, object] | None:
    if new_question is None:
        return None
    if not isinstance(new_question, dict):
        collector.add("input.invalid", "new_question", message="new_question must be null or an object")
        return None
    extra = sorted(set(new_question) - _NEW_QUESTION_WIRE_FIELDS)
    missing = sorted(_NEW_QUESTION_WIRE_FIELDS - set(new_question))
    if extra:
        collector.add(
            "input.invalid",
            "new_question",
            expected="question,why_separate,acquisition_mode",
            message=f"unexpected new_question keys: {','.join(extra)}",
        )
    if missing:
        collector.add(
            "input.invalid",
            "new_question",
            expected="question,why_separate,acquisition_mode",
            message=f"missing new_question keys: {','.join(missing)}",
        )
    question = _normalize_formal_question_wire(
        new_question.get("question"), path="new_question.question", collector=collector
    )
    why = new_question.get("why_separate")
    if not isinstance(why, str) or not why.strip():
        collector.add("input.invalid", "new_question.why_separate", message="why_separate must be non-empty")
    mode = new_question.get("acquisition_mode")
    if mode not in ACQUISITION_MODES:
        collector.add(
            "input.invalid",
            "new_question.acquisition_mode",
            expected="direct|deepfetch",
            message="acquisition_mode must be 'direct' or 'deepfetch'",
        )
    if question is None or not isinstance(why, str) or not why.strip() or mode not in ACQUISITION_MODES:
        return None
    return {
        "question": question,
        "why_separate": why,
        "acquisition_mode": mode,
    }


def _collect_wire_transition_issues(
    transition: object,
    *,
    collector: ValidationIssueCollector,
    new_question: dict[str, object] | None,
    current_question_ref: str,
    current_cycle_idea_set_ref: str | None,
    path_prefix: str = "transition",
) -> dict[str, object] | None:
    if not isinstance(transition, dict):
        collector.add("input.invalid", path_prefix, message="transition must be a JSON object")
        return None
    kind = transition.get("kind")
    if kind == "next_cycle":
        extra = sorted(set(transition) - _NEXT_CYCLE_WIRE_FIELDS)
        if extra:
            collector.add(
                "input.invalid",
                path_prefix,
                expected=",".join(sorted(_NEXT_CYCLE_WIRE_FIELDS)),
                message=f"unexpected transition keys: {','.join(extra)}",
            )
        cycle_focus = transition.get("cycle_focus")
        if not isinstance(cycle_focus, str) or not cycle_focus.strip():
            collector.add("input.invalid", f"{path_prefix}.cycle_focus", message="cycle_focus must be non-empty")
        entry_stage = transition.get("entry_stage")
        if entry_stage not in REASONING_SUCCESSOR_ENTRY_STAGES:
            collector.add(
                "input.invalid",
                f"{path_prefix}.entry_stage",
                expected="idea|plan|reasoning",
                message="entry_stage must be one of idea, plan, reasoning",
            )
        target_q = transition.get("target_question_ref")
        if target_q is not None and (not isinstance(target_q, str) or not target_q.strip()):
            collector.add(
                "input.invalid",
                f"{path_prefix}.target_question_ref",
                message="target_question_ref must be null or a non-empty string",
            )
        if target_q == NEW_QUESTION_PLACEHOLDER:
            if new_question is None:
                collector.add(
                    "input.invalid",
                    f"{path_prefix}.target_question_ref",
                    message="$new_question requires non-null new_question",
                )
            if entry_stage not in NEW_QUESTION_ENTRY_STAGES:
                collector.add(
                    "input.invalid",
                    f"{path_prefix}.entry_stage",
                    expected="idea|plan",
                    message="$new_question only allows entry_stage 'idea' or 'plan'",
                )
        reuse_ref = transition.get("reuse_idea_set_ref")
        if reuse_ref is not None and (not isinstance(reuse_ref, str) or not reuse_ref.strip()):
            collector.add(
                "input.invalid",
                f"{path_prefix}.reuse_idea_set_ref",
                message="reuse_idea_set_ref must be null or a non-empty string",
            )
        resolved_target = (
            current_question_ref
            if target_q is None
            else (target_q if isinstance(target_q, str) else current_question_ref)
        )
        same_question = resolved_target == current_question_ref
        resolved_reuse: str | None = reuse_ref if isinstance(reuse_ref, str) and reuse_ref.strip() else None
        if entry_stage == "plan":
            if resolved_reuse is None:
                if same_question and current_cycle_idea_set_ref:
                    resolved_reuse = current_cycle_idea_set_ref
                else:
                    collector.add(
                        "input.invalid",
                        f"{path_prefix}.reuse_idea_set_ref",
                        message=(
                            "reuse_idea_set_ref is required when switching questions, targeting "
                            "$new_question, or when the current cycle has no bound accepted IdeaSet"
                        ),
                    )
        elif resolved_reuse is not None:
            collector.add(
                "input.invalid",
                f"{path_prefix}.reuse_idea_set_ref",
                message="reuse_idea_set_ref is only allowed when entry_stage is 'plan'",
            )
        return {
            "kind": "next_cycle",
            "cycle_focus": cycle_focus,
            "entry_stage": entry_stage,
            "target_question_ref": resolved_target,
            "reuse_idea_set_ref": resolved_reuse,
        }
    if kind == "complete_quest":
        extra = sorted(set(transition) - _COMPLETE_QUEST_WIRE_FIELDS)
        if extra:
            collector.add(
                "input.invalid",
                path_prefix,
                expected=",".join(sorted(_COMPLETE_QUEST_WIRE_FIELDS)),
                message=f"unexpected transition keys: {','.join(extra)}",
            )
        if new_question is not None:
            collector.add(
                "input.invalid",
                "new_question",
                expected="null",
                message="complete_quest requires new_question to be null",
            )
        rationale = transition.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            collector.add("input.invalid", f"{path_prefix}.rationale", message="rationale must be non-empty")
        raw_deliverables = transition.get("deliverables", [])
        try:
            deliverables = validate_candidate_completion_deliverables(
                raw_deliverables, code="complete_quest_deliverables_invalid"
            )
        except ReasoningContractError:
            collector.add(
                "input.invalid",
                f"{path_prefix}.deliverables",
                message="deliverables must be <= 64 unique {version_ref, path, title} entries with clean relative POSIX paths",
            )
            deliverables = []
        return {
            "kind": "complete_quest",
            "rationale": rationale,
            "deliverables": deliverables,
        }
    collector.add(
        "input.invalid",
        f"{path_prefix}.kind",
        expected="next_cycle|complete_quest",
        message="transition.kind must be 'next_cycle' or 'complete_quest'",
    )
    return None


def validate_deepfetch_decision_wire(
    decision: object,
    *,
    has_snapshot: bool,
    status: str | None = None,
    current_question_ref: str = "question_current",
    current_cycle_idea_set_ref: str | None = None,
) -> dict[str, object]:
    """Validate flat 1-turn DeepFetch decision: {action, revised_question, transition}."""
    collector = ValidationIssueCollector()
    if not isinstance(decision, dict):
        collector.add("input.invalid", "$", message="decision must be a JSON object")
        _raise_collected_violation(collector)
    assert isinstance(decision, dict)
    expected = {"action", "revised_question", "transition"}
    extra = sorted(set(decision) - expected)
    missing = sorted(expected - set(decision))
    if extra or missing:
        collector.add(
            "input.invalid",
            "$",
            expected="action,revised_question,transition",
            message=f"unexpected={extra} missing={missing}",
        )
    action = decision.get("action")
    revised_q = decision.get("revised_question")
    transition = decision.get("transition")

    if action == "retry":
        if has_snapshot or status not in {"failed", "cancelled"}:
            collector.add(
                "input.invalid",
                "action",
                message="retry is only allowed when DeepFetch failed or was cancelled without a snapshot",
            )
        if revised_q is not None:
            collector.add("input.invalid", "revised_question", expected="null", message="retry requires revised_question=null")
        if transition is not None:
            collector.add("input.invalid", "transition", expected="null", message="retry requires transition=null")
        _raise_collected_violation(collector)
        return {"action": "retry", "revised_question": None, "transition": None}

    if action == "decline":
        if revised_q is not None:
            collector.add("input.invalid", "revised_question", expected="null", message="decline requires revised_question=null")
        if transition is None:
            collector.add("input.invalid", "transition", message="decline requires a transition")
        else:
            normalized_t = _collect_wire_transition_issues(
                transition,
                collector=collector,
                new_question=None,
                current_question_ref=current_question_ref,
                current_cycle_idea_set_ref=current_cycle_idea_set_ref,
            )
            if isinstance(transition, dict) and transition.get("target_question_ref") == NEW_QUESTION_PLACEHOLDER:
                collector.add(
                    "input.invalid",
                    "transition.target_question_ref",
                    message="decline cannot target $new_question",
                )
            _raise_collected_violation(collector)
            return {"action": "decline", "revised_question": None, "transition": normalized_t}
        _raise_collected_violation(collector)

    if action == "create":
        if not has_snapshot:
            collector.add(
                "input.invalid",
                "action",
                message="create requires an accepted DeepFetch literature snapshot",
            )
        norm_q = (
            _normalize_formal_question_wire(revised_q, path="revised_question", collector=collector)
            if revised_q is not None
            else None
        )
        if transition is None:
            collector.add("input.invalid", "transition", message="create requires a next_cycle transition")
            _raise_collected_violation(collector)
        if isinstance(transition, dict) and transition.get("kind") != "next_cycle":
            collector.add(
                "input.invalid",
                "transition.kind",
                expected="next_cycle",
                message="create requires transition.kind='next_cycle'",
            )
        dummy_new_q = {"question": norm_q or {}, "why_separate": "deepfetch", "acquisition_mode": "deepfetch"}
        normalized_t = _collect_wire_transition_issues(
            transition,
            collector=collector,
            new_question=dummy_new_q,
            current_question_ref=current_question_ref,
            current_cycle_idea_set_ref=current_cycle_idea_set_ref,
        )
        _raise_collected_violation(collector)
        return {"action": "create", "revised_question": norm_q, "transition": normalized_t}

    collector.add(
        "input.invalid",
        "action",
        expected="create|retry|decline",
        message="action must be create, retry, or decline",
    )
    _raise_collected_violation(collector)
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class VerifiedReasoningCompletionLineage:
    """RM-verified immutable lineage for one completion transition."""

    request_ref: str
    content_ref: str
    content_receipt_ref: str
    context_pack_ref: str
    context_pack_hash: str
    source_outcome_ref: str
    transition_ref: str
    transition_hash: str
    quest_ref: str
    goal_revision_ref: str
    completion_milestone_basis_refs: tuple[str, ...]


def plan_evidence_reuse_leaves(
    context_pack: dict[str, object],
) -> list[dict[str, object]]:
    """Validate and normalize a Plan-selected Target evidence closure.

    The ContextPack carries the exact accepted FormalPlan uses and a typed
    issuer-owned leaf for every role selected from each EvidenceRef's exact
    TargetCommit.  Consumers cite the role identity, never the catalog
    identity. Source types locate their Owner and do not limit scientific use.
    """

    plan_input = context_pack.get("plan_evidence_input")
    if not isinstance(plan_input, dict) or plan_input.get("kind") not in {
        "none",
        "accepted",
    }:
        raise ReasoningContractError("reasoning_plan_evidence_binding_invalid")
    if plan_input.get("kind") == "none":
        if set(plan_input) != {"kind", "basis_stage_commit_refs"}:
            raise ReasoningContractError(
                "reasoning_plan_evidence_binding_invalid"
            )
        return []
    _exact_keys(
        plan_input,
        {
            "kind",
            "formal_plan_binding",
            "evidence_reuse_set",
            "evidence_reuse_closure",
        },
        "reasoning_plan_evidence_binding_invalid",
    )
    if not isinstance(plan_input.get("formal_plan_binding"), dict):
        raise ReasoningContractError("reasoning_plan_evidence_binding_invalid")
    uses = plan_input.get("evidence_reuse_set")
    leaves = plan_input.get("evidence_reuse_closure")
    if not isinstance(uses, list) or not isinstance(leaves, list):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    uses_by_ref: dict[str, list[dict[str, object]]] = {}
    for value in uses:
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        evidence_ref = _require_text(
            value.get("evidence_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        uses_by_ref.setdefault(evidence_ref, []).append(value)

    normalized: list[dict[str, object]] = []
    evidence_refs: list[str] = []
    item_refs: list[str] = []
    roles_by_evidence_ref: dict[str, list[str]] = {}
    adopted_by_ref: dict[str, dict[str, object]] | None = None
    for value in leaves:
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        _exact_keys(
            value,
            _EVIDENCE_REUSE_LEAF_FIELDS | ({"source_binding"} if "source_binding" in value else set()),
            "reasoning_plan_evidence_closure_invalid",
        )
        if (
            value.get("schema_ref")
            != "meta-research/evidence-reuse-leaf/v1"
            or value.get("kind") != "EvidenceReuseLeaf"
            or not isinstance(value.get("role"), str)
            or not value.get("role")
        ):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        evidence_ref = _require_text(
            value.get("evidence_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        role = cast(str, value["role"])
        item_ref = _require_text(
            value.get("evidence_item_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        if "source_binding" in value:
            from meta_research.plan_contract import (
                GENERIC_EVIDENCE_KINDS,
                PlanContractError,
                selected_plan_evidence_catalog,
            )
            source = value["source_binding"]
            if not isinstance(source, dict) or role not in (GENERIC_EVIDENCE_KINDS | UNIFIED_EVIDENCE_ENTITY_KINDS):
                raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            _validated_closure_leaf(source)
            if adopted_by_ref is None:
                formal = cast(dict[str, object], plan_input["formal_plan_binding"])
                plan_document = formal.get("plan_document")
                if not isinstance(plan_document, dict):
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
                try:
                    selected_list = selected_plan_evidence_catalog(plan_document, [])
                    adopted_by_ref = {
                        str(item.get("canonical_ref") or item.get("evidence_ref")): item
                        for item in selected_list
                    }
                except PlanContractError as error:
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid") from error
            selected = adopted_by_ref.get(evidence_ref)
            if role in UNIFIED_EVIDENCE_ENTITY_KINDS:
                if (
                    source.get("kind") != role
                    or source.get("ref") != item_ref
                    or evidence_ref != item_ref
                    or value.get("source_subject_kind") != role
                    or value.get("source_subject_ref") != source.get("source_subject_ref", item_ref)
                    or value.get("asset_version_ref") != (item_ref if role == "asset_version" else None)
                    or selected is None
                    or selected.get("entity_kind") != role
                    or selected.get("canonical_ref") != item_ref
                    or value.get("evidence_catalog_entry_hash") != canonical_hash(selected)
                    or value.get("evidence_use_hashes") != [canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])]
                    or not uses_by_ref.get(evidence_ref)
                    or any(value.get(key) is not None for key in (
                        "source_role_ref", "source_variant_run_ref", "source_evaluation_attempt_ref",
                        "target_commit_ref", "evidence_asset_receipt", "evidence_role_receipt",
                        "formal_measurement_acceptance_receipt", "target_commit_acceptance_receipt"))
                ):
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            elif (source.get("kind") != role or source.get("ref") != item_ref or evidence_ref != item_ref
                    or value.get("source_subject_kind") != role
                    or value.get("source_subject_ref") != source.get("source_subject_ref", item_ref)
                    or value.get("asset_version_ref") != (item_ref if role == "AssetVersion" else None)
                    or selected is None or selected.get("source_kind") != role
                    or selected.get("source_ref") != item_ref
                    or value.get("evidence_catalog_entry_hash") != canonical_hash(selected)
                    or value.get("evidence_use_hashes") != [canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])]
                    or not uses_by_ref.get(evidence_ref)
                    or any(value.get(key) is not None for key in (
                        "source_role_ref", "source_variant_run_ref", "source_evaluation_attempt_ref",
                        "target_commit_ref", "evidence_asset_receipt", "evidence_role_receipt",
                        "formal_measurement_acceptance_receipt", "target_commit_acceptance_receipt"))):
                raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            normalized.append(source)
            evidence_refs.append(evidence_ref)
            item_refs.append(item_ref)
            roles_by_evidence_ref.setdefault(evidence_ref, []).append(role)
            continue
        role_ref = _require_text(
            value.get("source_role_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        variant_run_ref = _require_text(
            value.get("source_variant_run_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        attempt_ref_value = value.get("source_evaluation_attempt_ref")
        if role == "WorkProduct":
            if attempt_ref_value is not None:
                raise ReasoningContractError(
                    "reasoning_plan_evidence_closure_invalid"
                )
            attempt_ref = None
        else:
            attempt_ref = _require_text(
                attempt_ref_value,
                "reasoning_plan_evidence_closure_invalid",
            )
        target_commit_ref = _require_text(
            value.get("target_commit_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        asset_version_ref = _require_text(
            value.get("asset_version_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        _require_text(
            value.get("evidence_catalog_entry_hash"),
            "reasoning_plan_evidence_closure_invalid",
        )
        use_hashes = _require_text_list(
            value.get("evidence_use_hashes"),
            "reasoning_plan_evidence_closure_invalid",
        )
        expected_use_hashes = [
            canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])
        ]
        if not expected_use_hashes or use_hashes != expected_use_hashes:
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        asset_receipt = _validate_reasoning_owner_receipt(
            value.get("evidence_asset_receipt"),
            issuer="research_memory",
            kind="asset_acceptance",
            subject_ref=asset_version_ref,
        )
        role_receipt = _validate_reasoning_owner_receipt(
            value.get("evidence_role_receipt"),
            issuer="research_graph",
            kind=frozenset(
                {"asset_role_acceptance", "experiment_asset_role_acceptance"}
            ),
            subject_ref=role_ref,
        )
        if role == "WorkProduct":
            if value.get("formal_measurement_acceptance_receipt") is not None:
                raise ReasoningContractError(
                    "reasoning_plan_evidence_closure_invalid"
                )
            formal_receipt = None
        else:
            formal_receipt = _validate_reasoning_owner_receipt(
                value.get("formal_measurement_acceptance_receipt"),
                issuer="research_graph",
                kind="formal_measurement_acceptance",
                subject_ref=attempt_ref,
            )
        target_receipt = _validate_reasoning_owner_receipt(
            value.get("target_commit_acceptance_receipt"),
            issuer="research_graph",
            kind=frozenset({"target_commit", "target_commit_accepted"}),
            subject_ref=target_commit_ref,
        )
        source_subject_kind = value.get("source_subject_kind")
        source_subject_ref = _require_text(
            value.get("source_subject_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        expected_subject_ref = (
            variant_run_ref
            if source_subject_kind == "VariantRun"
            else attempt_ref
            if source_subject_kind == "EvaluationAttempt"
            else None
        )
        if (
            source_subject_ref != expected_subject_ref
            or role == "MetricResult"
            and source_subject_kind != "EvaluationAttempt"
            or role in {"WorkProduct", "CheckpointArtifact"}
            and source_subject_kind != "VariantRun"
            or role in {"LogAsset", "AnalysisAsset"}
            and source_subject_kind not in {"VariantRun", "EvaluationAttempt"}
        ):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )

        evidence_refs.append(evidence_ref)
        item_refs.append(item_ref)
        roles_by_evidence_ref.setdefault(evidence_ref, []).append(role)
        if role == "MetricResult":
            normalized.append(
                {
                    "kind": "MetricResult",
                    "ref": item_ref,
                    "source_evaluation_attempt_ref": attempt_ref,
                    "research_graph_acceptance_receipt_ref": target_receipt[
                        "receipt_ref"
                    ],
                    "formal_measurement_acceptance_receipt_ref": formal_receipt[
                        "receipt_ref"
                    ],
                }
            )
        else:
            normalized.append(
                {
                    "kind": role,
                    "ref": item_ref,
                    "source_subject_ref": source_subject_ref,
                    "owner_acceptance_receipt_ref": (
                        target_receipt["receipt_ref"]
                        if role == "WorkProduct"
                        else role_receipt["receipt_ref"]
                    ),
                }
            )
        # Both receipt layers are deliberately consumed above.  The normalized
        # candidate-facing closure exposes only stable role identities and
        # receipt refs; it cannot be used to mutate or relabel an Owner fact.
        del asset_receipt
    if (
        evidence_refs != sorted(evidence_refs)
        or len(item_refs) != len(set(item_refs))
        or set(evidence_refs) != set(uses_by_ref)
        or any(
            sum(
                roles.count(kind)
                for kind in (
                    "MetricResult",
                    "WorkProduct",
                    "HumanInput",
                    "ScientificOutcome",
                    "AssetVersion",
                    "LiteratureSnapshot",
                    *UNIFIED_EVIDENCE_ENTITY_KINDS,
                )
            )
            != 1
            for roles in roles_by_evidence_ref.values()
        )
    ):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    return normalized


# Internal compatibility for code written during the same feature branch.
# The returned closure is no longer MetricResult-only.
plan_evidence_reuse_metric_leaves = plan_evidence_reuse_leaves


def current_target_evidence_leaves(
    context_pack: dict[str, object],
) -> list[dict[str, object]]:
    """Validate the issuer-closed evidence roles of this Cycle's TargetCommits."""

    target_closures = context_pack.get("accepted_target_commit_closures")
    frozen_leaves = context_pack.get("current_target_evidence_closure")
    if not isinstance(target_closures, list) or not isinstance(
        frozen_leaves, list
    ):
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")
    all_target_refs = {
        value.get("target_commit_ref")
        for value in target_closures
        if isinstance(value, dict)
        and isinstance(value.get("target_commit_ref"), str)
    }
    if len(all_target_refs) != len(target_closures):
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")
    # Every accepted TargetCommit of this Cycle contributes evidence: a
    # measured commit through its MetricResult leaf, an unmeasured one through
    # its WorkProduct leaf (ADR 0005).
    expected_target_refs = {
        value["target_commit_ref"] for value in target_closures
    }
    if not frozen_leaves:
        if expected_target_refs:
            raise ReasoningContractError(
                "reasoning_target_evidence_closure_invalid"
            )
        return []

    copied: list[dict[str, object]] = []
    actual_target_refs: set[object] = set()
    evidence_refs: set[str] = set()
    for value in frozen_leaves:
        if (
            not isinstance(value, dict)
            or value.get("evidence_use_hashes") != []
            or not isinstance(value.get("evidence_ref"), str)
            or not isinstance(value.get("target_commit_ref"), str)
        ):
            raise ReasoningContractError(
                "reasoning_target_evidence_closure_invalid"
            )
        actual_target_refs.add(cast(str, value["target_commit_ref"]))
        evidence_refs.add(cast(str, value["evidence_ref"]))
        copied.append(dict(value))
    if actual_target_refs != expected_target_refs:
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")

    synthetic_uses = [
        {"evidence_ref": evidence_ref} for evidence_ref in sorted(evidence_refs)
    ]
    use_hashes = {
        cast(str, use["evidence_ref"]): canonical_hash(use)
        for use in synthetic_uses
    }
    for value in copied:
        value["evidence_use_hashes"] = [
            use_hashes[cast(str, value["evidence_ref"])]
        ]
    # Current Targets are frozen in Target order. Normalize only this adapter's
    # copy to the evidence order required by the shared Plan reuse validator.
    copied.sort(key=lambda value: cast(str, value["evidence_ref"]))
    try:
        return plan_evidence_reuse_leaves(
            {
                "plan_evidence_input": {
                    "kind": "accepted",
                    "formal_plan_binding": {"kind": "current-target-closure"},
                    "evidence_reuse_set": synthetic_uses,
                    "evidence_reuse_closure": copied,
                }
            }
        )
    except ReasoningContractError as error:
        raise ReasoningContractError(
            "reasoning_target_evidence_closure_invalid"
        ) from error


def _validate_reasoning_owner_receipt(
    value: object,
    *,
    issuer: str,
    kind: str | frozenset[str],
    subject_ref: str | None = None,
) -> dict[str, str]:
    fields = {
        "status",
        "issuer",
        "kind",
        "receipt_ref",
        "subject_ref",
        "payload_hash",
    }
    if (
        not isinstance(value, dict)
        or set(value) != fields
        or value.get("status") != "accepted"
        or value.get("issuer") != issuer
        or (
            value.get("kind") not in kind
            if isinstance(kind, frozenset)
            else value.get("kind") != kind
        )
        or subject_ref is not None
        and value.get("subject_ref") != subject_ref
        or any(
            not isinstance(value.get(field), str) or not value[field]
            for field in fields - {"status"}
        )
    ):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    return cast(dict[str, str], value)


def completion_milestone_basis_refs(
    context_pack: dict[str, object],
) -> tuple[str, ...]:
    """Return the exact ordered StageCommit basis frozen for Reasoning."""

    closure = context_pack.get("upstream_stage_closure")
    if not isinstance(closure, list) or not closure:
        raise ReasoningContractError("reasoning_context_pack_invalid")
    refs: list[str] = []
    for item in closure:
        if not isinstance(item, dict):
            raise ReasoningContractError("reasoning_context_pack_invalid")
        refs.append(
            _require_text(item.get("commit_ref"), "reasoning_context_pack_invalid")
        )
    if len(refs) != len(set(refs)):
        raise ReasoningContractError("reasoning_context_pack_invalid")
    return tuple(refs)


def validate_reasoning_stage_output(
    output: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    expected_completion_milestone_basis_refs: tuple[str, ...] | None = None,
    enforce_typed_skip_prefixes: bool = False,
    historical_resolver: HistoricalEvidenceResolver | None = None,
    evidence_ref_resolver: EvidenceRefResolver | None = None,
) -> tuple[str, str, str]:
    """Validate the one closed execution document emitted by Reasoning."""
    del enforce_typed_skip_prefixes
    allowed_keys = {
        "schema_ref",
        "scientific_outcome",
        "new_question",
        "next_cycle_proposal",
        "candidate_completion",
    }
    if not isinstance(output, dict) or set(output) - allowed_keys or not (
        {"schema_ref", "scientific_outcome", "next_cycle_proposal", "candidate_completion"} <= set(output)
    ):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    if output.get("schema_ref") != REASONING_STAGE_OUTPUT_SCHEMA_REF:
        raise ReasoningContractError("reasoning_stage_output_invalid")
    scientific_outcome = output.get("scientific_outcome")
    if not isinstance(scientific_outcome, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    new_question = output.get("new_question")
    if new_question is not None:
        collector = ValidationIssueCollector()
        _collect_wire_new_question_issues(new_question, collector=collector)
        _raise_collected_violation(collector)
    next_cycle = output.get("next_cycle_proposal")
    completion = output.get("candidate_completion")
    if next_cycle is not None and not isinstance(next_cycle, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    if completion is not None and not isinstance(completion, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    if completion is not None and new_question is not None:
        raise ContractViolation(
            "input.invalid",
            path="new_question",
            expected="null",
            message="complete_quest requires new_question to be null",
        )
    outcome_hash = validate_scientific_outcome(
        scientific_outcome,
        frozen_evidence_closure=frozen_evidence_closure,
        frozen_research_context=frozen_research_context,
        historical_resolver=historical_resolver,
        evidence_ref_resolver=evidence_ref_resolver,
    )
    transition_hash = validate_reasoning_transition(
        scientific_outcome,
        next_cycle=cast(dict[str, object] | None, next_cycle),
        candidate_completion=cast(dict[str, object] | None, completion),
        expected_completion_milestone_basis_refs=expected_completion_milestone_basis_refs,
        enforce_typed_skip_prefixes=False,
        has_new_question=new_question is not None,
    )
    return canonical_hash(output), outcome_hash, transition_hash


def validate_reasoning_autonomous_checkpoint(
    checkpoint: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    historical_resolver: HistoricalEvidenceResolver | None = None,
    evidence_ref_resolver: EvidenceRefResolver | None = None,
) -> tuple[str, str, str]:
    """Validate the non-terminal Reasoning checkpoint used by deepfetch new_question."""

    _exact_keys(
        checkpoint,
        {"schema_ref", "scientific_outcome", "autonomous_scope"},
        "reasoning_autonomous_checkpoint_invalid",
    )
    if checkpoint.get("schema_ref") != REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF:
        raise ReasoningContractError("reasoning_autonomous_checkpoint_invalid")
    outcome = checkpoint.get("scientific_outcome")
    scope = checkpoint.get("autonomous_scope")
    if not isinstance(outcome, dict) or not isinstance(scope, dict):
        raise ReasoningContractError("reasoning_autonomous_checkpoint_invalid")
    outcome_hash = validate_scientific_outcome(
        outcome,
        frozen_evidence_closure=frozen_evidence_closure,
        frozen_research_context=frozen_research_context,
        historical_resolver=historical_resolver,
        evidence_ref_resolver=evidence_ref_resolver,
    )
    scope_hash = validate_autonomous_question_scope(scope, source_outcome=outcome)
    return canonical_hash(checkpoint), outcome_hash, scope_hash


def validate_autonomous_question_scope(
    scope: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> str:
    """Validate Reasoning's internal, non-authoritative deepfetch creation scope."""

    _exact_keys(scope, set(_AUTONOMOUS_SCOPE_FIELDS), "autonomous_question_scope_invalid")
    if (
        scope.get("schema_ref") != AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF
        or scope.get("kind") != "AutonomousQuestionScope"
        or scope.get("creation_mode") != "AutonomousCreation"
        or scope.get("is_authoritative") is not False
        or scope.get("acquisition_mode") not in ACQUISITION_MODES
        or scope.get("entry_stage") not in NEW_QUESTION_ENTRY_STAGES
    ):
        raise ReasoningContractError("autonomous_question_scope_invalid")
    _validate_reasoning_source_bindings(scope, source_outcome)
    _require_text(scope.get("why_separate"), "autonomous_question_scope_invalid")

    blueprint = scope.get("question_blueprint")
    if not isinstance(blueprint, dict):
        raise ReasoningContractError("autonomous_question_six_fields_incomplete")
    _validate_formal_question(blueprint)

    skip_basis = scope.get("typed_skip_basis_refs_by_stage")
    if not isinstance(skip_basis, dict):
        raise ReasoningContractError("autonomous_question_skip_basis_invalid")
    return canonical_hash(scope)


def autonomous_question_proposal_from_scope(
    scope: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> dict[str, object]:
    """Form the internal 5-field proposal from autonomous_scope."""

    validate_autonomous_question_scope(scope, source_outcome=source_outcome)
    proposal: dict[str, object] = {
        "schema_ref": AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF,
        "kind": "QuestionProposal",
        "creation_mode": "AutonomousCreation",
        **{field: scope[field] for field in _REASONING_SOURCE_FIELDS},
        "question": dict(cast(dict[str, object], scope["question_blueprint"])),
        "why_separate": scope["why_separate"],
        "acquisition_mode": scope["acquisition_mode"],
        "is_authoritative": False,
    }
    validate_autonomous_question_proposal(proposal, source_outcome=source_outcome)
    return proposal


def validate_reasoning_transition(
    source_outcome: dict[str, object],
    *,
    next_cycle: dict[str, object] | None = None,
    candidate_completion: dict[str, object] | None = None,
    expected_completion_milestone_basis_refs: tuple[str, ...] | None = None,
    enforce_typed_skip_prefixes: bool = False,
    has_new_question: bool = False,
) -> str:
    """Validate and hash exactly one non-authoritative Reasoning transition."""

    _require_source_outcome(source_outcome)
    if (next_cycle is None) == (candidate_completion is None):
        raise ReasoningContractError("reasoning_transition_xor_invalid")
    chosen = next_cycle if next_cycle is not None else candidate_completion
    if not isinstance(chosen, dict):
        raise ReasoningContractError("reasoning_transition_invalid")
    _validate_reasoning_source_bindings(chosen, source_outcome)

    if next_cycle is not None:
        optional = {"target_question_anchor_ref", "created_question_ref", "reuse_idea_set_ref"}
        base = _NEXT_CYCLE_PROPOSAL_FIELDS - optional
        if not (base <= set(next_cycle) <= _NEXT_CYCLE_PROPOSAL_FIELDS):
            raise ReasoningContractError("next_cycle_proposal_invalid")
        if (
            next_cycle.get("schema_ref") != NEXT_CYCLE_PROPOSAL_SCHEMA_REF
            or next_cycle.get("kind") != "next_cycle"
            or next_cycle.get("is_authoritative") is not False
        ):
            raise ReasoningContractError("next_cycle_proposal_invalid")
        _require_text(next_cycle.get("cycle_focus"), "next_cycle_focus_invalid")
        target_q = _require_text(next_cycle.get("target_question_ref"), "next_cycle_proposal_invalid")
        anchor_ref = next_cycle.get("target_question_anchor_ref")
        if anchor_ref is not None:
            _require_text(anchor_ref, "next_cycle_proposal_invalid")
        created_ref = next_cycle.get("created_question_ref")
        if created_ref is not None:
            _require_text(created_ref, "next_cycle_proposal_invalid")
        if target_q == NEW_QUESTION_PLACEHOLDER and not has_new_question and created_ref is None:
            raise ReasoningContractError("next_cycle_proposal_invalid")
        if (
            (target_q == NEW_QUESTION_PLACEHOLDER or created_ref == target_q)
            and next_cycle.get("entry_stage") not in NEW_QUESTION_ENTRY_STAGES
        ):
            raise ReasoningContractError("reasoning_next_cycle_entry_stage_forbidden")
        _validate_successor_route(
            next_cycle,
            invalid_code="next_cycle_proposal_invalid",
            skip_code="next_cycle_proposal_skip_basis_invalid",
            enforce_typed_skip_prefixes=enforce_typed_skip_prefixes,
        )
        return canonical_hash(next_cycle)

    completion = cast(dict[str, object], candidate_completion)
    validate_candidate_completion_fields(completion, code="complete_quest_invalid")
    if (
        completion.get("schema_ref") != CANDIDATE_COMPLETION_SCHEMA_REF
        or completion.get("kind") != "complete_quest"
        or completion.get("is_authoritative") is not False
        or completion.get("current_quest_ref") != source_outcome.get("quest_ref")
        or completion.get("current_goal_revision_ref") != source_outcome.get("goal_revision_ref")
    ):
        raise ReasoningContractError("complete_quest_current_binding_invalid")
    _require_text(completion.get("rationale"), "complete_quest_invalid")
    basis_refs = _require_text_list(
        completion.get("completion_milestone_basis_refs"),
        "complete_quest_basis_invalid",
    )
    if (
        not basis_refs
        or len(basis_refs) != len(set(basis_refs))
        or (
            expected_completion_milestone_basis_refs is not None
            and tuple(basis_refs) != expected_completion_milestone_basis_refs
        )
    ):
        raise ReasoningContractError("complete_quest_basis_invalid")
    return canonical_hash(completion)


def validate_autonomous_question_proposal(
    proposal: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> str:
    """Validate an internal 5-field proposal against its exact Reasoning source."""

    _exact_keys(proposal, set(_AUTONOMOUS_PROPOSAL_FIELDS), "autonomous_question_proposal_invalid")
    if (
        proposal.get("schema_ref") != AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF
        or proposal.get("kind") != "QuestionProposal"
        or proposal.get("creation_mode") != "AutonomousCreation"
        or proposal.get("acquisition_mode") not in ACQUISITION_MODES
        or proposal.get("is_authoritative") is not False
    ):
        raise ReasoningContractError("autonomous_question_proposal_invalid")
    _require_source_outcome(source_outcome)
    _require_text(proposal.get("why_separate"), "autonomous_question_proposal_invalid")
    expected_bindings = {
        "source_quest_ref": source_outcome["quest_ref"],
        "source_cycle_ref": source_outcome["cycle_ref"],
        "source_reasoning_stage_run_request_ref": source_outcome["stage_run_request_ref"],
        "source_scientific_outcome_ref": source_outcome["outcome_ref"],
        "source_question_ref": source_outcome["question_ref"],
        "source_foreground_epoch": source_outcome["foreground_epoch"],
    }
    for field, expected in expected_bindings.items():
        if proposal.get(field) != expected:
            raise ReasoningContractError("autonomous_question_source_binding_invalid")

    question = proposal.get("question")
    if not isinstance(question, dict):
        raise ReasoningContractError("autonomous_question_six_fields_incomplete")
    _validate_formal_question(question)
    return canonical_hash(proposal)


def _validate_formal_question(question: dict[str, object]) -> None:
    _exact_keys(
        question,
        set(FORMAL_QUESTION_FIELDS),
        "autonomous_question_six_fields_incomplete",
    )
    for field in FORMAL_QUESTION_FIELDS:
        value = question.get(field)
        if field in {"background", "scope_and_constraints"}:
            if not isinstance(value, str):
                raise ReasoningContractError("autonomous_question_six_fields_incomplete")
        else:
            _require_text(value, "autonomous_question_six_fields_incomplete")


def _validated_closure_leaf(value: dict[str, object]) -> str:
    """Validate one closure leaf shape and return its citation ref."""

    kind = value.get("kind")
    from meta_research.plan_contract import UNIFIED_EVIDENCE_ENTITY_KINDS
    if kind in UNIFIED_EVIDENCE_ENTITY_KINDS:
        _exact_keys(
            value,
            {"kind", "ref", "source_subject_ref", "reader", "metadata"},
            "reasoning_evidence_closure_invalid",
        )
        _require_text(value.get("ref"), "reasoning_evidence_closure_invalid")
        _require_text(value.get("source_subject_ref"), "reasoning_evidence_closure_invalid")
        if not isinstance(value.get("reader"), dict) or not isinstance(value.get("metadata"), dict):
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        return cast(str, value["ref"])
    if kind == "LiteratureRecord":
        _exact_keys(
            value,
            {"kind", "ref", "evidence_basis", "evidence_basis_ref"},
            "reasoning_evidence_closure_invalid",
        )
        if value.get("evidence_basis") not in _LITERATURE_EVIDENCE_BASES:
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        _require_text(
            value.get("evidence_basis_ref"),
            "reasoning_evidence_closure_invalid",
        )
    elif kind == "MetricResult":
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "source_evaluation_attempt_ref",
                "research_graph_acceptance_receipt_ref",
                "formal_measurement_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        for field in (
            "source_evaluation_attempt_ref",
            "research_graph_acceptance_receipt_ref",
            "formal_measurement_acceptance_receipt_ref",
        ):
            _require_text(
                value.get(field), "reasoning_evidence_closure_invalid"
            )
    elif kind == "HumanInput":
        # An answered HumanRequest response is adoptable professional
        # opinion: the citation identity is the response itself, bound to
        # its verified content hash; no attempt or measurement fields apply.
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "response_ref",
                "request_ref",
                "content_hash",
                "owner_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        for field in (
            "response_ref",
            "request_ref",
            "content_hash",
            "owner_acceptance_receipt_ref",
        ):
            _require_text(
                value.get(field), "reasoning_evidence_closure_invalid"
            )
        if value.get("ref") != value.get("response_ref"):
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
    elif isinstance(kind, str) and kind:
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "source_subject_ref",
                "owner_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        _require_text(
            value.get("source_subject_ref"),
            "reasoning_evidence_closure_invalid",
        )
        _require_text(
            value.get("owner_acceptance_receipt_ref"),
            "reasoning_evidence_closure_invalid",
        )
    else:
        raise ReasoningContractError("reasoning_evidence_closure_invalid")
    return _require_text(
        value.get("ref"), "reasoning_evidence_closure_invalid"
    )


def _validate_supplied_authoritative_refs(
    value: object, frozen_refs: list[str], *, conflict_code: str,
) -> None:
    supplied = _require_text_list(value, conflict_code)
    conflicts = [ref for ref in supplied if ref not in frozen_refs or supplied.count(ref) > 1]
    if conflicts:
        raise ReasoningContractError(f"{conflict_code}:{','.join(conflicts)}")


def _bind_or_verify_identity(
    target: dict[str, object],
    field: str,
    expected: object,
    *,
    prefix: str,
) -> None:
    if field in target:
        if target[field] != expected:
            raise ReasoningContractError(
                "scientific_outcome_authoritative_metadata_conflict:"
                f"{prefix}.{field}:supplied={target[field]}:expected={expected}"
            )
    else:
        target[field] = expected


def _assemble_transition_metadata(
    assembled: dict[str, object],
    *,
    outcome: dict[str, object],
    frozen_research_context: dict[str, object],
    completion_milestone_basis_refs: tuple[str, ...] | None,
) -> None:
    outcome_ref = outcome.get("outcome_ref")
    source_defaults = {
        "source_quest_ref": outcome.get("quest_ref"),
        "source_cycle_ref": outcome.get("cycle_ref"),
        "source_reasoning_stage_run_request_ref": outcome.get("stage_run_request_ref"),
        "source_scientific_outcome_ref": outcome_ref,
        "source_question_ref": outcome.get("question_ref"),
        "source_foreground_epoch": outcome.get("foreground_epoch"),
        "is_authoritative": False,
    }
    for key in ("next_cycle_proposal", "candidate_completion", "autonomous_scope"):
        transition = assembled.get(key)
        if not isinstance(transition, dict):
            continue
        for field, value in source_defaults.items():
            if value is not None:
                transition.setdefault(field, value)

    next_cycle = assembled.get("next_cycle_proposal")
    if isinstance(next_cycle, dict):
        next_cycle.setdefault("schema_ref", NEXT_CYCLE_PROPOSAL_SCHEMA_REF)
        next_cycle["kind"] = "next_cycle"
        if "typed_skip_basis_refs_by_stage" not in next_cycle:
            entry_stage = next_cycle.get("entry_stage")
            if entry_stage == "idea":
                next_cycle["typed_skip_basis_refs_by_stage"] = {}
            elif entry_stage == "plan":
                reuse_ref = next_cycle.get("reuse_idea_set_ref")
                if not isinstance(reuse_ref, str) or not reuse_ref.strip():
                    raise ReasoningContractError("next_cycle_proposal_skip_basis_invalid")
                next_cycle["typed_skip_basis_refs_by_stage"] = {"idea": [reuse_ref]}
            elif entry_stage == "reasoning":
                if not isinstance(outcome_ref, str) or not outcome_ref.strip():
                    raise ReasoningContractError("next_cycle_proposal_invalid")
                next_cycle["typed_skip_basis_refs_by_stage"] = {
                    "idea": [outcome_ref],
                    "plan": [outcome_ref],
                    "bundle": [outcome_ref],
                }

    completion = assembled.get("candidate_completion")
    if isinstance(completion, dict):
        completion.setdefault("schema_ref", CANDIDATE_COMPLETION_SCHEMA_REF)
        completion["kind"] = "complete_quest"
        completion.setdefault("current_quest_ref", outcome.get("quest_ref"))
        completion.setdefault("current_goal_revision_ref", outcome.get("goal_revision_ref"))
        completion.setdefault("deliverables", [])
        if "completion_milestone_basis_refs" not in completion:
            basis_list = (
                list(completion_milestone_basis_refs)
                if completion_milestone_basis_refs is not None
                else frozen_research_context.get("upstream_stage_commit_refs")
            )
            if isinstance(basis_list, list) and basis_list:
                completion["completion_milestone_basis_refs"] = list(basis_list)

    scope = assembled.get("autonomous_scope")
    if isinstance(scope, dict):
        scope.setdefault("schema_ref", AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF)
        scope.setdefault("kind", "AutonomousQuestionScope")
        scope.setdefault("creation_mode", "AutonomousCreation")
        if "typed_skip_basis_refs_by_stage" not in scope:
            stage_order = ("idea", "plan", "bundle", "reasoning")
            entry_stage = scope.get("entry_stage")
            if entry_stage in stage_order and isinstance(outcome_ref, str) and outcome_ref.strip():
                skipped = stage_order[: stage_order.index(cast(str, entry_stage))]
                scope["typed_skip_basis_refs_by_stage"] = {
                    stage: [outcome_ref] for stage in skipped
                }


def assemble_reasoning_authoritative_metadata(
    output: dict[str, object],
    *,
    frozen_research_context: dict[str, object],
    stage_run_request_ref: str | None = None,
    foreground_epoch: int | None = None,
    completion_milestone_basis_refs: tuple[str, ...] | None = None,
    research_time_snapshot: dict[str, object] | None = None,
    current_cycle_idea_set_ref: str | None = None,
    issued_outcome_ref: str | None = None,
    quest_question_refs: set[str] | None = None,
) -> dict[str, object]:
    """Normalize flat wire {outcome, new_question, transition} and stamp system metadata."""
    del research_time_snapshot
    if not isinstance(output, dict):
        raise ContractViolation("input.invalid", path="$", message="Reasoning output must be a JSON object")

    collector = ValidationIssueCollector()
    if "provider_output" in output:
        collector.add(
            "input.invalid",
            "provider_output",
            message="provider_output wrapper is forbidden; return flat {outcome, new_question, transition}",
        )
        _raise_collected_violation(collector)
    if "schema_ref" in output:
        collector.add(
            "input.invalid",
            "schema_ref",
            message="schema_ref must not be supplied on the wire",
        )
        _raise_collected_violation(collector)

    extra_root = sorted(set(output) - _WIRE_ROOT_FIELDS)
    missing_root = sorted(_WIRE_ROOT_FIELDS - set(output))
    if extra_root or missing_root:
        collector.add(
            "input.invalid",
            "$",
            expected="outcome,new_question,transition",
            message=f"unexpected={extra_root} missing={missing_root}",
        )
        _raise_collected_violation(collector)

    current_question_ref = str(frozen_research_context.get("question_ref") or "")
    allowed_questions: set[str] | None = quest_question_refs
    if allowed_questions is None:
        gb = frozen_research_context.get("graph_binding")
        if isinstance(gb, dict) and isinstance(gb.get("active_question_refs"), list):
            allowed_questions = {
                str(q) for q in gb["active_question_refs"] if isinstance(q, str) and q
            }

    outcome_content = _collect_wire_outcome_issues(
        output.get("outcome"),
        collector=collector,
        current_question_ref=current_question_ref,
        quest_question_refs=allowed_questions,
    )
    new_question = _collect_wire_new_question_issues(
        output.get("new_question"),
        collector=collector,
    )
    normalized_transition = _collect_wire_transition_issues(
        output.get("transition"),
        collector=collector,
        new_question=new_question,
        current_question_ref=current_question_ref,
        current_cycle_idea_set_ref=current_cycle_idea_set_ref,
    )
    _raise_collected_violation(collector)

    assert outcome_content is not None and normalized_transition is not None
    outcome_ref = issued_outcome_ref or new_ref("reasoning_outcome")
    outcome: dict[str, object] = {
        "schema_ref": SCIENTIFIC_OUTCOME_SCHEMA_REF,
        "kind": "ScientificOutcomeCandidate",
        "outcome_ref": outcome_ref,
        "stage_run_request_ref": stage_run_request_ref or "",
        "cycle_ref": frozen_research_context.get("cycle_ref"),
        "question_ref": frozen_research_context.get("question_ref"),
        "quest_ref": frozen_research_context.get("quest_ref"),
        "goal_revision_ref": frozen_research_context.get("goal_revision_ref"),
        "foreground_epoch": foreground_epoch if foreground_epoch is not None else 1,
        "is_authoritative": False,
        **outcome_content,
    }
    _validate_frozen_research_context(
        frozen_research_context,
        cycle_ref=cast(str, outcome["cycle_ref"]),
        question_ref=cast(str, outcome["question_ref"]),
        quest_ref=cast(str, outcome["quest_ref"]),
        goal_revision_ref=cast(str, outcome["goal_revision_ref"]),
    )

    if new_question is not None and new_question.get("acquisition_mode") == "deepfetch":
        assembled: dict[str, object] = {
            "schema_ref": REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF,
            "scientific_outcome": outcome,
            "autonomous_scope": {
                "question_blueprint": new_question["question"],
                "why_separate": new_question["why_separate"],
                "acquisition_mode": "deepfetch",
                "entry_stage": (
                    normalized_transition["entry_stage"]
                    if normalized_transition["kind"] == "next_cycle"
                    and normalized_transition.get("entry_stage") in NEW_QUESTION_ENTRY_STAGES
                    else "idea"
                ),
            },
        }
    else:
        assembled = {
            "schema_ref": REASONING_STAGE_OUTPUT_SCHEMA_REF,
            "scientific_outcome": outcome,
            "new_question": new_question,
            "next_cycle_proposal": (
                normalized_transition if normalized_transition["kind"] == "next_cycle" else None
            ),
            "candidate_completion": (
                normalized_transition if normalized_transition["kind"] == "complete_quest" else None
            ),
        }

    _assemble_transition_metadata(
        assembled,
        outcome=outcome,
        frozen_research_context=frozen_research_context,
        completion_milestone_basis_refs=completion_milestone_basis_refs,
    )
    return assembled


def validate_scientific_outcome(
    outcome: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    historical_resolver: HistoricalEvidenceResolver | None = None,
    evidence_ref_resolver: EvidenceRefResolver | None = None,
) -> str:
    """Validate the 6-field ScientificOutcome against the 4 objective rules."""
    del frozen_evidence_closure, historical_resolver
    _exact_keys(outcome, set(_OUTCOME_FIELDS), "scientific_outcome_invalid")
    if (
        outcome.get("schema_ref") != SCIENTIFIC_OUTCOME_SCHEMA_REF
        or outcome.get("kind") != "ScientificOutcomeCandidate"
        or outcome.get("is_authoritative") is not False
    ):
        raise ReasoningContractError("scientific_outcome_invalid")
    for field in (
        "outcome_ref",
        "stage_run_request_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
    ):
        _require_text(outcome.get(field), "scientific_outcome_binding_invalid")
    epoch = outcome.get("foreground_epoch")
    if type(epoch) is not int or cast(int, epoch) < 1:
        raise ReasoningContractError("scientific_outcome_binding_invalid")

    _validate_frozen_research_context(
        frozen_research_context,
        cycle_ref=cast(str, outcome["cycle_ref"]),
        question_ref=cast(str, outcome["question_ref"]),
        quest_ref=cast(str, outcome["quest_ref"]),
        goal_revision_ref=cast(str, outcome["goal_revision_ref"]),
    )

    gb = frozen_research_context.get("graph_binding")
    allowed_questions: set[str] | None = None
    if isinstance(gb, dict) and isinstance(gb.get("active_question_refs"), list):
        allowed_questions = {
            str(q) for q in gb["active_question_refs"] if isinstance(q, str) and q
        }
    content_payload = {k: outcome.get(k) for k in SCIENTIFIC_OUTCOME_CONTENT_FIELDS}
    collector = ValidationIssueCollector()
    _collect_wire_outcome_issues(
        content_payload,
        collector=collector,
        current_question_ref=cast(str, outcome["question_ref"]),
        quest_question_refs=allowed_questions,
    )
    if evidence_ref_resolver is not None and isinstance(outcome.get("key_findings"), list):
        for f_idx, finding in enumerate(cast(list[object], outcome["key_findings"])):
            if not isinstance(finding, dict):
                continue
            refs = finding.get("evidence_refs")
            if not isinstance(refs, list):
                continue
            for r_idx, ref in enumerate(refs):
                if not isinstance(ref, str) or not ref.strip():
                    continue
                ref_path = f"outcome.key_findings[{f_idx}].evidence_refs[{r_idx}]"
                try:
                    evidence_ref_resolver(ref, ref_path)
                except ContractViolation as error:
                    collector.add(
                        "reference.invalid",
                        ref_path,
                        message=error.message or "evidence reference is invalid or inaccessible",
                    )
    _raise_collected_violation(collector)
    return canonical_hash(outcome)


def validate_scientific_evidence_selection(
    evidence: object,
    *,
    frozen_evidence_closure: list[dict[str, object]] | tuple[dict[str, object], ...],
    historical_resolver: HistoricalEvidenceResolver | None = None,
) -> set[str]:
    """Legacy helper retained for callers checking closure leaves."""
    del frozen_evidence_closure, historical_resolver
    if not isinstance(evidence, list):
        return set()
    refs: set[str] = set()
    for item in evidence:
        if isinstance(item, dict) and isinstance(item.get("ref"), str):
            refs.add(cast(str, item["ref"]))
        elif isinstance(item, str) and item.strip():
            refs.add(item)
    return refs


def _validate_frozen_research_context(
    context: dict[str, object],
    *,
    cycle_ref: str,
    question_ref: str,
    quest_ref: str,
    goal_revision_ref: str,
) -> dict[str, object]:
    _exact_keys(
        context,
        {
            "schema_ref",
            "cycle_ref",
            "quest_ref",
            "question_ref",
            "goal_revision_ref",
            "quest_goal_revision",
            "graph_binding",
            "causal_context",
            "upstream_stage_commit_refs",
        },
        "reasoning_research_context_invalid",
    )
    if (
        context.get("schema_ref")
        not in {
            "meta-research/reasoning-research-context/v2",
            REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
        }
        or context.get("cycle_ref") != cycle_ref
        or context.get("question_ref") != question_ref
        or context.get("quest_ref") != quest_ref
        or context.get("goal_revision_ref") != goal_revision_ref
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    goal = context.get("quest_goal_revision")
    graph = context.get("graph_binding")
    if (
        not isinstance(goal, dict)
        or goal.get("kind") != "QuestGoalRevision"
        or goal.get("quest_ref") != quest_ref
        or goal.get("goal_revision_ref") != goal_revision_ref
        or not isinstance(graph, dict)
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    _exact_keys(
        graph,
        {
            "schema_ref",
            "issuer",
            "quest_ref",
            "question_ref",
            "graph_revision_ref",
            "active_question_refs",
            "parent_question_bindings",
            "prior_current_question_outcomes",
            "binding_ref",
            "binding_hash",
        }
        | (
            {"history_page"}
            if graph.get("schema_ref") == "meta-research/reasoning-graph-context/v2"
            else set()
        ),
        "reasoning_research_context_invalid",
    )
    if (
        graph.get("schema_ref")
        not in {
            "meta-research/reasoning-graph-context/v1",
            "meta-research/reasoning-graph-context/v2",
        }
        or graph.get("issuer") != "research_graph"
        or graph.get("quest_ref") != quest_ref
        or graph.get("question_ref") != question_ref
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    for field in ("graph_revision_ref", "binding_ref", "binding_hash"):
        _require_text(graph.get(field), "reasoning_research_context_invalid")
    active = _require_text_list(
        graph.get("active_question_refs"), "reasoning_research_context_invalid"
    )
    if active != sorted(set(active)) or question_ref not in active:
        raise ReasoningContractError("reasoning_research_context_invalid")
    parents = graph.get("parent_question_bindings")
    prior = graph.get("prior_current_question_outcomes")
    if not isinstance(parents, list) or not isinstance(prior, list):
        raise ReasoningContractError("reasoning_research_context_invalid")
    if graph.get("schema_ref") == "meta-research/reasoning-graph-context/v2":
        try:
            validate_history_page(graph)
        except (OwnerConflict, KeyError, TypeError) as error:
            raise ReasoningContractError("reasoning_research_context_invalid") from error
    causal = context.get("causal_context")
    if not isinstance(causal, dict):
        raise ReasoningContractError("reasoning_research_context_invalid")
    _exact_keys(
        causal,
        {"target_commit_refs", "changed_axis_fact_refs", "held_fixed_fact_refs", "provenance_refs"},
        "reasoning_research_context_invalid",
    )
    causal_expected: dict[str, list[str]] = {}
    for field in ("target_commit_refs", "changed_axis_fact_refs", "held_fixed_fact_refs", "provenance_refs"):
        values = _require_text_list(causal.get(field), "reasoning_research_context_invalid")
        if values != sorted(set(values)):
            raise ReasoningContractError("reasoning_research_context_invalid")
        causal_expected[field] = values
    parent_refs: list[str] = []
    for parent in parents:
        if not isinstance(parent, dict):
            raise ReasoningContractError("reasoning_research_context_invalid")
        parent_refs.append(_require_text(parent.get("question_ref"), "reasoning_research_context_invalid"))
    prior_refs: list[str] = []
    for accepted in prior:
        if not isinstance(accepted, dict):
            raise ReasoningContractError("reasoning_research_context_invalid")
        for field in ("cycle_ref", "request_ref", "outcome_ref", "outcome_receipt_ref"):
            _require_text(accepted.get(field), "reasoning_research_context_invalid")
        accepted_ref = cast(str, accepted["outcome_ref"])
        if accepted_ref in prior_refs:
            raise ReasoningContractError("reasoning_research_context_invalid")
        prior_refs.append(accepted_ref)
    commits = _require_text_list(
        context.get("upstream_stage_commit_refs"),
        "reasoning_research_context_invalid",
    )
    if not commits or len(commits) != len(set(commits)):
        raise ReasoningContractError("reasoning_research_context_invalid")
    return {
        "parent_question_refs": parent_refs,
        "prior_outcome_refs": prior_refs,
        "graph_revision_ref": graph["graph_revision_ref"],
        "causal_context": causal_expected,
    }


validate_frozen_research_context = _validate_frozen_research_context


def _exact_keys(
    value: dict[str, object],
    expected: set[str],
    code: str,
    *,
    feedback: str = "",
) -> None:
    if set(value) != expected:
        raise ReasoningContractError(code, feedback=feedback)


def _validate_successor_route(
    value: dict[str, object],
    *,
    invalid_code: str,
    skip_code: str,
    enforce_typed_skip_prefixes: bool = False,
) -> None:
    stage_order = ("idea", "plan", "bundle", "reasoning")
    entry_stage = value.get("entry_stage")
    skip_basis = value.get("typed_skip_basis_refs_by_stage")
    if entry_stage not in REASONING_SUCCESSOR_ENTRY_STAGES or not isinstance(skip_basis, dict):
        raise ReasoningContractError(invalid_code)
    expected_stages = set(stage_order[: stage_order.index(cast(str, entry_stage))])
    if set(skip_basis) != expected_stages:
        raise ReasoningContractError(skip_code)
    for stage, refs in skip_basis.items():
        normalized = _require_text_list(refs, skip_code)
        if not normalized or len(normalized) != len(set(normalized)):
            raise ReasoningContractError(skip_code)
        if (
            enforce_typed_skip_prefixes
            and entry_stage != "reasoning"
            and stage in {"idea", "plan"}
        ):
            expected_prefix = "idea_outcome_" if stage == "idea" else "formal_plan_"
            if any(not ref.startswith(expected_prefix) for ref in normalized):
                raise ReasoningContractError(
                    skip_code,
                    feedback=(
                        f"Expected {expected_prefix}* ref for skipped stage {stage!r}."
                    ),
                )


def _require_text(value: object, code: str, *, feedback: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReasoningContractError(code, feedback=feedback)
    return value


def _require_text_list(
    value: object, code: str, *, feedback: str = ""
) -> list[str]:
    if not isinstance(value, list):
        raise ReasoningContractError(code, feedback=feedback)
    normalized: list[str] = []
    for item in value:
        normalized.append(_require_text(item, code, feedback=feedback))
    return normalized


def _require_source_outcome(outcome: dict[str, object]) -> None:
    if (
        not isinstance(outcome, dict)
        or outcome.get("kind") != "ScientificOutcomeCandidate"
    ):
        raise ReasoningContractError("scientific_outcome_source_invalid")
    for field in (
        "outcome_ref",
        "stage_run_request_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
    ):
        _require_text(outcome.get(field), "scientific_outcome_source_invalid")
    epoch = outcome.get("foreground_epoch")
    if type(epoch) is not int or cast(int, epoch) < 1:
        raise ReasoningContractError("scientific_outcome_source_invalid")


def _validate_reasoning_source_bindings(
    candidate: dict[str, object],
    source_outcome: dict[str, object],
) -> None:
    expected = {
        "source_quest_ref": source_outcome["quest_ref"],
        "source_cycle_ref": source_outcome["cycle_ref"],
        "source_reasoning_stage_run_request_ref": source_outcome["stage_run_request_ref"],
        "source_scientific_outcome_ref": source_outcome["outcome_ref"],
        "source_question_ref": source_outcome["question_ref"],
        "source_foreground_epoch": source_outcome["foreground_epoch"],
    }
    for field, value in expected.items():
        if candidate.get(field) != value:
            raise ReasoningContractError("reasoning_transition_source_binding_invalid")
