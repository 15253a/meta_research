from __future__ import annotations

import re

from meta_research.errors import ContractViolation, DomainRejected, InvariantViolation
from meta_research.human_guidance import GuidanceRuntimeScope
from meta_research.owners.common import OwnerConflict
from meta_research.quest_goal import (
    GOAL_OPERATION_IDS,
    ResearchRoot,
    evolution_input_schema,
    parse_evolution_submission,
)
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    canonical_reader,
    page_envelope,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

_HEX64_RE = re.compile(r"^(?:[A-Za-z0-9_-]+_)?[0-9a-f]{64}$")
_HASH_KEY_SUFFIXES = ("_hash", "_receipt", "_receipt_ref")
_HASH_KEYS = frozenset({
    "draft_hash",
    "decision_hash",
    "author_hash",
    "cause_hash",
    "receipt_hash",
    "source_hash",
    "snapshot_hash",
    "guidance_hash",
    "payload_hash",
    "manifest_hash",
    "content_hash",
    "work_hash",
    "runtime_binding_hash",
    "rg_quest_acceptance_receipt_ref",
    "receipt_ref",
    "receipt",
})


def _strip_hashes(value: object) -> object:
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for key, item in value.items():
            if key in _HASH_KEYS or key.endswith("_hash"):
                continue
            if isinstance(item, str) and _HEX64_RE.fullmatch(item):
                continue
            cleaned[key] = _strip_hashes(item)
        return cleaned
    if isinstance(value, list):
        return [_strip_hashes(item) for item in value]
    return value


def _project_goal_summary(item: dict[str, object], *, include_reader: bool = False) -> dict[str, object]:
    goal_doc = item.get("goal") if isinstance(item.get("goal"), dict) else {}
    rev_ref = str(item.get("goal_revision_ref") or "")
    out: dict[str, object] = {
        "goal_revision_ref": rev_ref,
        "sequence": int(item.get("sequence", 0)),
        "origin": item.get("origin", "initial"),
        "goal": goal_doc.get("goal", ""),
        "completion_criteria": goal_doc.get("completion_criteria", ""),
        "background": item.get("background") if isinstance(item.get("background"), str) else "",
    }
    if item.get("parent_ref"):
        out["parent_ref"] = item["parent_ref"]
    if item.get("accepted_at") is not None:
        out["accepted_at"] = item["accepted_at"]
    if include_reader and rev_ref:
        out["reader"] = canonical_reader(
            GOAL_OPERATION_IDS[0],
            {"goal_revision_ref": rev_ref},
        )
    return out


def _project_guide_ref_short(guide_ref: object) -> dict[str, object] | None:
    if not isinstance(guide_ref, dict):
        return None
    out: dict[str, object] = {}
    if guide_ref.get("constraint_ref") is not None:
        out["constraint_ref"] = guide_ref["constraint_ref"]
    if guide_ref.get("revision") is not None:
        out["revision"] = guide_ref["revision"]
    return out or None


def _project_condition_item(item: dict[str, object]) -> dict[str, object]:
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    clean_source: dict[str, object] = {}
    for key in ("kind", "delivery_ref", "original_text", "created_at"):
        if key in source:
            clean_source[key] = source[key]
    short_guide = _project_guide_ref_short(source.get("guide_ref"))
    if short_guide is not None:
        clean_source["guide_ref"] = short_guide
    out: dict[str, object] = {
        "condition_ref": item.get("condition_ref"),
        "source": clean_source,
        "source_text": item.get("source_text"),
        "meaning": item.get("meaning"),
        "status": item.get("status"),
    }
    sup = item.get("superseding_source")
    if isinstance(sup, dict):
        clean_sup: dict[str, object] = {}
        for key in ("kind", "delivery_ref", "original_text", "created_at"):
            if key in sup:
                clean_sup[key] = sup[key]
        sup_guide = _project_guide_ref_short(sup.get("guide_ref"))
        if sup_guide is not None:
            clean_sup["guide_ref"] = sup_guide
        out["superseding_source"] = clean_sup
    return out


def _project_conditions_block(conditions: object) -> dict[str, object] | None:
    if not isinstance(conditions, dict):
        return None
    runtime_raw = conditions.get("runtime_conditions")
    runtime_clean = _strip_hashes(runtime_raw) if isinstance(runtime_raw, dict) else runtime_raw
    if isinstance(runtime_clean, dict):
        runtime_clean = {k: v for k, v in runtime_clean.items() if k != "revision"}
    enduring_raw = conditions.get("enduring")
    enduring = (
        [_project_condition_item(entry) for entry in enduring_raw if isinstance(entry, dict)]
        if isinstance(enduring_raw, list)
        else []
    )
    return {
        "runtime_conditions": runtime_clean,
        "enduring": enduring,
    }


def _project_active_work_item(item: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key in ("work_ref", "kind", "cycle_ref", "run_ref", "target_ref", "state", "workspace_ref"):
        val = item.get(key)
        if val is not None:
            out[key] = val
    return out


def _project_intent_item(item: dict[str, object]) -> dict[str, object]:
    decision = item.get("decision") if isinstance(item.get("decision"), dict) else {}
    work = decision.get("work") if isinstance(decision.get("work"), dict) else {}
    out: dict[str, object] = {
        "intent_ref": item.get("intent_ref"),
        "goal_revision_ref": item.get("revision_ref"),
        "work_ref": work.get("work_ref"),
        "decision_kind": decision.get("kind"),
        "reason": decision.get("reason"),
        "actual_status": item.get("actual_status"),
    }
    if work.get("target_ref") is not None:
        out["target_ref"] = work["target_ref"]
    if work.get("cycle_ref") is not None:
        out["cycle_ref"] = work["cycle_ref"]
    if decision.get("retention") is not None:
        out["retention"] = _strip_hashes(decision["retention"])
    if item.get("source_intent_ref") is not None:
        out["source_intent_ref"] = item["source_intent_ref"]
    return out


def _project_alignment_item(item: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {
        "status": item.get("status"),
        "reason": item.get("reason"),
        "scope_confirmation": item.get("scope_confirmation"),
        "aligned_revision": item.get("aligned_revision"),
        "current_revision": item.get("current_revision"),
    }
    short_guide = _project_guide_ref_short(item.get("guide_ref"))
    if short_guide is not None:
        out["guide_ref"] = short_guide
    if isinstance(item.get("authored_by"), dict):
        out["authored_by"] = _strip_hashes(item["authored_by"])
    return out


def _project_goal_revision_detail_public(detail: dict[str, object]) -> dict[str, object]:
    summary = _project_goal_summary(detail, include_reader=False)
    out: dict[str, object] = {
        **summary,
        "conditions": _project_conditions_block(detail.get("conditions")),
    }
    for key in ("cause", "criteria_review", "judgment", "following_direction", "author"):
        if detail.get(key) is not None:
            out[key] = _strip_hashes(detail[key])
    if isinstance(detail.get("intents"), list):
        out["intents"] = [
            _project_intent_item(entry) for entry in detail["intents"] if isinstance(entry, dict)
        ]
    return out


def _project_operation_basis_diff(cut_diff: object) -> dict[str, object] | None:
    if not isinstance(cut_diff, dict):
        return None
    goal_changed = bool(cut_diff.get("goal_changed"))
    conditions_changed = bool(cut_diff.get("conditions_changed"))
    work_changed = bool(cut_diff.get("work_changed"))
    if not goal_changed and not conditions_changed and not work_changed:
        return None
    out: dict[str, object] = {}
    if goal_changed:
        frozen_goal = cut_diff.get("frozen_goal") if isinstance(cut_diff.get("frozen_goal"), dict) else {}
        frozen_ref = str(frozen_goal.get("goal_revision_ref") or "")
        out["goal"] = {
            "goal_revision_ref": frozen_ref,
            "sequence": int(frozen_goal.get("sequence", 0)),
            "changed_fields": list(cut_diff.get("changed_fields") or []),
            "reader": canonical_reader(
                GOAL_OPERATION_IDS[0],
                {"goal_revision_ref": frozen_ref},
            ),
        }
    if conditions_changed:
        out["conditions_changed"] = True
    if work_changed:
        out["work_changed"] = True
    return out


def _minimal_evolve_result(raw: dict[str, object]) -> dict[str, object]:
    goal = raw.get("goal") if isinstance(raw.get("goal"), dict) else {}
    work = raw.get("work") if isinstance(raw.get("work"), dict) else {}
    intents = work.get("intents") if isinstance(work.get("intents"), list) else []
    counts: dict[str, int] = {
        "total": len(intents),
        "continue": 0,
        "stop": 0,
        "do_not_start": 0,
    }
    for entry in intents:
        if not isinstance(entry, dict):
            continue
        decision = entry.get("decision") if isinstance(entry.get("decision"), dict) else {}
        kind = decision.get("kind")
        if kind in counts:
            counts[kind] += 1
        elif kind == "finish_stage_boundary":
            counts["finish_stage_boundary"] = counts.get("finish_stage_boundary", 0) + 1
    return {
        "status": "accepted",
        "goal_revision_ref": goal.get("goal_revision_ref"),
        "sequence": int(goal.get("sequence", 0)),
        "intents_summary": counts,
    }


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
    return _minimal_evolve_result(result)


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
        args = arguments or {}
        if not isinstance(args, dict):
            raise ContractViolation(
                "input.invalid",
                expected="object",
                message="research_graph.quest_goal.read arguments must be an object.",
                legacy_code="quest_goal_read_invalid",
            )
        pagination_keys = {"history_offset", "history_limit", "intents_offset", "intents_limit"}
        if "goal_revision_ref" in args and (set(args) & pagination_keys):
            raise ContractViolation(
                "input.invalid",
                message="goal_revision_ref cannot be combined with pagination parameters.",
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
            if "goal_revision_ref" in args:
                detail = research_graph.query_quest_goal_revision_detail(
                    str(args["goal_revision_ref"]),
                    quest_ref=cut.binding.quest_ref,
                )
                if detail is None:
                    return {"status": "not_found", "result": None}
                return {
                    "status": "ready",
                    "result": _project_goal_revision_detail_public(detail),
                }
            history_offset = args.get("history_offset", 0)
            history_limit = args.get("history_limit", DEFAULT_LIST_PAGE_LIMIT)
            intents_offset = args.get("intents_offset", 0)
            intents_limit = args.get("intents_limit", DEFAULT_LIST_PAGE_LIMIT)
            author = ResearchRoot(
                kind=context.root_kind,
                run_ref=context.run_ref,
                attempt_ref=context.attempt_ref,
                root_session_ref=context.root_session_ref,
                fence_ref=context.fence_ref,
                runtime_binding_hash=context.capability_binding_hash,
                operation_ref=context.guidance_binding.identity.operation_ref,
            )
            raw = research_graph.query_quest_goal_view(
                cut.binding.quest_ref,
                direction_cut=cut.direction_cut,
                author=author,
                history_offset=history_offset,
                history_limit=history_limit,
                intents_offset=intents_offset,
                intents_limit=intents_limit,
            )
            work_raw = raw.get("work") if isinstance(raw.get("work"), dict) else {}
            intent_items = [
                _project_intent_item(entry)
                for entry in (work_raw.get("intents") or [])
                if isinstance(entry, dict)
            ]
            intents_page = page_envelope(
                items=intent_items,
                total=int(work_raw.get("intents_total", len(intent_items))),
                offset=int(work_raw.get("intents_offset", intents_offset)),
                limit=int(work_raw.get("intents_limit", intents_limit)),
                next_offset=work_raw.get("intents_next_offset"),
            )
            history_raw = raw.get("history") if isinstance(raw.get("history"), dict) else {}
            history_items = [
                _project_goal_summary(entry, include_reader=True)
                for entry in (history_raw.get("items") or [])
                if isinstance(entry, dict)
            ]
            history_page = page_envelope(
                items=history_items,
                total=int(history_raw.get("total", len(history_items))),
                offset=int(history_raw.get("offset", history_offset)),
                limit=int(history_raw.get("limit", history_limit)),
                next_offset=history_raw.get("next_offset"),
            )
            projected: dict[str, object] = {
                "status": "ready",
                "current": _project_goal_summary(
                    raw["current"] if isinstance(raw.get("current"), dict) else {},
                    include_reader=False,
                ),
                "conditions": _project_conditions_block(raw.get("conditions")),
                "work": {
                    "active": [
                        _project_active_work_item(entry)
                        for entry in (raw.get("_live_work") or [])
                        if isinstance(entry, dict)
                    ],
                    "intents": intents_page,
                },
                "guidance_alignment": [
                    _project_alignment_item(entry)
                    for entry in (raw.get("guidance_alignment") or [])
                    if isinstance(entry, dict)
                ],
                "history": history_page,
            }
            basis_diff = _project_operation_basis_diff(raw.get("_direction_cut_diff"))
            if basis_diff is not None:
                projected["operation_basis"] = basis_diff
            return projected
        except OwnerConflict as error:
            if error.code.endswith("_not_found"):
                raise DomainRejected(
                    "resource.not_found",
                    message="Quest goal resource was not found.",
                    legacy_code=error.code,
                ) from error
            if error.code.endswith("_stale"):
                raise DomainRejected(
                    "fence.stale",
                    message="Quest goal session binding is stale.",
                    legacy_code=error.code,
                ) from error
            if error.code.endswith("_unauthorized"):
                raise DomainRejected(
                    "access.denied",
                    detail_kind="unauthorized",
                    message="Quest goal operation is not authorized.",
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
                message="Quest goal read precondition failed.",
                legacy_code=error.code,
            ) from error

    def evolve(context, arguments, *, reconcile: bool):
        cut, author = authorized(context, reconcile=reconcile)
        try:
            decision = parse_evolution_submission(arguments.get("decision"))
            result = research_graph.evolve_quest_goal(
                author=author,
                quest_ref=cut.binding.quest_ref,
                direction_cut=cut.direction_cut,
                effect_id=arguments.get("effect_id"),
                decision=decision,
                reconcile=reconcile,
            )
            return _minimal_evolve_result(result)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    read_schema = {
        "type": "object",
        "properties": {
            "goal_revision_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "history_offset": {"type": "integer", "minimum": 0},
            "history_limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_PAGE_LIMIT,
                "default": DEFAULT_LIST_PAGE_LIMIT,
            },
            "intents_offset": {"type": "integer", "minimum": 0},
            "intents_limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_PAGE_LIMIT,
                "default": DEFAULT_LIST_PAGE_LIMIT,
            },
        },
        "additionalProperties": False,
    }
    return (
        SemanticOperation(
            semantic_operation_id=GOAL_OPERATION_IDS[0],
            owning_module="research_graph",
            description=(
                "Read the current whole-Quest goal, completion criteria, background, "
                "enduring conditions, active work and paginated work intents (intents_offset/intents_limit), "
                "guidance alignment, and paginated history (history_offset/history_limit, default 20, max 25, "
                "next_offset == null ends). Pass goal_revision_ref alone to inspect one exact revision "
                "(including initial seq=0; missing or cross-Quest returns status='not_found'). "
                "operation_basis is omitted when all 3 frozen direction_cut dimensions (goal, conditions, work) "
                "still match; otherwise it reports only the changed dimensions (goal pointer without inline old text, "
                "conditions_changed: true, and/or work_changed: true)."
            ),
            input_schema=read_schema,
            output_schema={"type": "object"},
            handler=read,
        ),
        SemanticOperation(
            semantic_operation_id=GOAL_OPERATION_IDS[1],
            owning_module="research_graph",
            description=(
                "Append one authenticated Quest goal revision. Replace goal and completion_criteria together; "
                "background is optional (omit to inherit parent revision, pass '' to clear, max 12000 chars). "
                "conditions is optional (unmentioned active enduring conditions are preserved automatically), "
                "and arrangements is optional delta work intents by work_ref from quest_goal.read.work.active. "
                "Returns compact {status, goal_revision_ref, sequence, intents_summary}. Use "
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
