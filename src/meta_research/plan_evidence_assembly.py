"""Assemble authoritative Plan selected_evidence_bindings from Owner records.

Mirrors ``bundle_output_assembly.py``: the model only needs to specify
``evidence_ref`` (leaving ``source_kind``, ``source_ref``, ``source_binding``,
and ``reader`` omitted or ``null``).  The assembly boundary resolves the exact
authoritative Owner record for this Quest, backfills missing fields, and
strictly rejects unknown, out-of-Quest, or conflicting manually supplied fields
rather than silently overwriting them.
"""
from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import cast

from meta_research.owners.common import OwnerConflict
from meta_research.plan_contract import (
    GENERIC_EVIDENCE_KINDS,
    PlanContractError,
    adoption_binding_with_reader_quest,
)
from meta_research.target_commit_evidence import target_adoption_binding


_ALLOWED_BINDING_KEYS = frozenset(
    {"evidence_ref", "source_kind", "source_ref", "source_binding", "reader"}
)
_OPTIONAL_BINDING_KEYS = ("source_kind", "source_ref", "source_binding", "reader")
_ALL_SOURCE_KINDS = frozenset({"TargetCommit", *GENERIC_EVIDENCE_KINDS})
_TARGET_COMMIT_LOOKUP_CONFLICT_CODES = frozenset(
    {
        "target_commit_evidence_query_invalid",
        "target_commit_query_invalid",
        "target_commit_evidence_authority_unavailable",
        "plan_evidence_catalog_pagination_required",
        "plan_evidence_catalog_invalid",
        "plan_evidence_source_invalid",
    }
)
_GENERIC_LOOKUP_CONFLICT_CODES = frozenset(
    {
        "plan_evidence_source_invalid",
        "asset_quest_scope_invalid",
    }
)


def _nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def normalize_selected_evidence_binding(
    raw: object, *, index: int,
) -> dict[str, object]:
    """Validate partial/full shape and strip explicit ``None`` optional fields."""

    if not isinstance(raw, dict):
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            diagnostic=f"selected_evidence_bindings[{index}] must be an object.",
        )
    extra = sorted(set(raw) - _ALLOWED_BINDING_KEYS)
    if extra:
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            diagnostic=(
                f"selected_evidence_bindings[{index}] has unexpected keys: {extra}."
            ),
        )
    evidence_ref = raw.get("evidence_ref")
    if not _nonempty_str(evidence_ref):
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            diagnostic=f"selected_evidence_bindings[{index}].evidence_ref must be a nonempty string.",
        )
    normalized: dict[str, object] = {"evidence_ref": cast(str, evidence_ref)}
    for key in _OPTIONAL_BINDING_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        if key == "source_kind":
            if not isinstance(value, str) or value not in _ALL_SOURCE_KINDS:
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=(
                        f"selected_evidence_bindings[{index}].source_kind={value!r} is invalid."
                    ),
                )
        elif key == "source_ref":
            if not _nonempty_str(value):
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=f"selected_evidence_bindings[{index}].source_ref must be a nonempty string.",
                )
        elif key == "source_binding":
            if not isinstance(value, dict) or not value:
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=f"selected_evidence_bindings[{index}].source_binding must be a nonempty object.",
                )
        elif key == "reader":
            if not isinstance(value, dict):
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=f"selected_evidence_bindings[{index}].reader must be {{operation, args}} or {{operation_id, arguments}}.",
                )
            keys = set(value)
            if (
                keys == {"operation", "args"}
                and _nonempty_str(value.get("operation"))
                and isinstance(value.get("args"), dict)
                and value["args"]
            ):
                normalized[key] = deepcopy(value)
            elif (
                keys == {"operation_id", "arguments"}
                and _nonempty_str(value.get("operation_id"))
                and isinstance(value.get("arguments"), dict)
                and value["arguments"]
            ):
                normalized[key] = {
                    "operation": value["operation_id"],
                    "args": deepcopy(value["arguments"]),
                }
            else:
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=f"selected_evidence_bindings[{index}].reader must be {{operation, args}} or {{operation_id, arguments}}.",
                )
            continue
        normalized[key] = deepcopy(value)
    return normalized


def is_complete_selected_evidence_binding(entry: dict[str, object]) -> bool:
    return (
        set(entry) == _ALLOWED_BINDING_KEYS
        and all(entry.get(key) is not None for key in _ALLOWED_BINDING_KEYS)
    )


def _merge_and_verify_binding(
    supplied: dict[str, object],
    authoritative: dict[str, object],
    *,
    index: int,
    quest_ref: str | None,
) -> dict[str, object]:
    """Backfill omitted fields from authoritative Owner data; reject any conflict."""

    evidence_ref = cast(str, supplied["evidence_ref"])
    for key in ("source_kind", "source_ref", "source_binding"):
        if key in supplied and supplied[key] != authoritative[key]:
            raise PlanContractError(
                "plan_selected_evidence_conflict",
                diagnostic=(
                    f"selected_evidence_bindings[{index}].{key} for evidence_ref="
                    f"{evidence_ref!r} conflicts with the authoritative Owner record."
                ),
            )
    result = deepcopy(authoritative)
    if "reader" in supplied:
        allowed_readers = [authoritative["reader"]]
        if quest_ref:
            allowed_readers.append(
                adoption_binding_with_reader_quest(authoritative, quest_ref)["reader"]
            )
        if supplied["reader"] not in allowed_readers:
            raise PlanContractError(
                "plan_selected_evidence_conflict",
                diagnostic=(
                    f"selected_evidence_bindings[{index}].reader for evidence_ref="
                    f"{evidence_ref!r} conflicts with the authoritative Owner record."
                ),
            )
        result["reader"] = deepcopy(supplied["reader"])
    return result


def _resolve_target_commit_bindings(
    research_graph: object,
    *,
    quest_ref: str,
    wanted_refs: set[str],
    source_ref_hints: dict[str, str],
) -> dict[str, dict[str, object]]:
    resolved: dict[str, dict[str, object]] = {}
    if not wanted_refs:
        return resolved
    catalog_query = getattr(research_graph, "query_plan_evidence_catalog", None)
    hinted_commits = tuple(dict.fromkeys(source_ref_hints.values()))
    if hinted_commits and callable(catalog_query):
        for offset in range(0, len(hinted_commits), 256):
            batch = hinted_commits[offset : offset + 256]
            try:
                _rev, catalog = catalog_query(
                    quest_ref=quest_ref,
                    target_commit_refs=batch,
                    current_only=True,
                )
            except OwnerConflict as error:
                if error.code not in _TARGET_COMMIT_LOOKUP_CONFLICT_CODES:
                    raise
                catalog = ()
            for item in catalog:
                if not isinstance(item, dict):
                    continue
                ref = item.get("evidence_ref")
                if isinstance(ref, str) and ref in wanted_refs:
                    resolved[ref] = target_adoption_binding(deepcopy(item))
    remaining = wanted_refs - set(resolved)
    page_query = getattr(research_graph, "query_plan_evidence_page", None)
    if not remaining or not callable(page_query):
        return resolved
    offset = 0
    while remaining:
        try:
            page, catalog = page_query(quest_ref=quest_ref, offset=offset, limit=256)
        except OwnerConflict as error:
            if error.code not in _TARGET_COMMIT_LOOKUP_CONFLICT_CODES:
                raise
            break
        for item in catalog:
            if not isinstance(item, dict):
                continue
            ref = item.get("evidence_ref")
            if isinstance(ref, str) and ref in remaining:
                resolved[ref] = target_adoption_binding(deepcopy(item))
                remaining.discard(ref)
        next_offset = page.get("next_offset") if isinstance(page, dict) else None
        if not isinstance(next_offset, int) or next_offset <= offset:
            break
        offset = next_offset
    return resolved


def _resolve_generic_binding(
    research_graph: object,
    *,
    quest_ref: str,
    evidence_ref: str,
) -> dict[str, object] | None:
    if not callable(getattr(research_graph, "resolve_reasoning_historical_evidence_leaf", None)):
        return None
    from meta_research.research_content import adopted_source_binding

    try:
        return adopted_source_binding(
            research_graph, quest_ref=quest_ref, source_ref=evidence_ref
        )
    except OwnerConflict as error:
        if error.code not in _GENERIC_LOOKUP_CONFLICT_CODES:
            raise
        return None


def assemble_selected_evidence_binding_list(
    raw_bindings: object,
    *,
    frozen_catalog: Sequence[dict[str, object]] = (),
    research_graph: object | None = None,
    quest_ref: str | None = None,
) -> list[dict[str, object]]:
    """Normalize and backfill one ``selected_evidence_bindings`` list."""

    if not isinstance(raw_bindings, list):
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            diagnostic="selected_evidence_bindings must be a JSON array.",
        )
    frozen_by_ref: dict[str, dict[str, object]] = {
        str(item["evidence_ref"]): target_adoption_binding(deepcopy(item))
        for item in frozen_catalog
        if isinstance(item, dict) and _nonempty_str(item.get("evidence_ref"))
    }
    normalized_entries: list[dict[str, object]] = []
    seen_refs: set[str] = set()
    for index, raw in enumerate(raw_bindings):
        entry = normalize_selected_evidence_binding(raw, index=index)
        ref = cast(str, entry["evidence_ref"])
        if ref in seen_refs:
            raise PlanContractError(
                "plan_selected_evidence_invalid",
                diagnostic=f"Duplicate selected_evidence_bindings entry for evidence_ref={ref!r}.",
            )
        seen_refs.add(ref)
        normalized_entries.append(entry)

    # Identify refs needing live Owner resolution (all entries not covered by frozen_catalog).
    target_wanted: set[str] = set()
    source_ref_hints: dict[str, str] = {}
    if research_graph is not None and quest_ref:
        for entry in normalized_entries:
            ref = cast(str, entry["evidence_ref"])
            if ref in frozen_by_ref:
                continue
            if ref.startswith("evidence_") or entry.get("source_kind") == "TargetCommit":
                target_wanted.add(ref)
                if _nonempty_str(entry.get("source_ref")):
                    source_ref_hints[ref] = cast(str, entry["source_ref"])

    resolved_targets = (
        _resolve_target_commit_bindings(
            research_graph,
            quest_ref=quest_ref,
            wanted_refs=target_wanted,
            source_ref_hints=source_ref_hints,
        )
        if research_graph is not None and quest_ref and target_wanted
        else {}
    )

    assembled: list[dict[str, object]] = []
    for index, entry in enumerate(normalized_entries):
        ref = cast(str, entry["evidence_ref"])
        if ref in frozen_by_ref:
            assembled.append(
                _merge_and_verify_binding(
                    entry, frozen_by_ref[ref], index=index, quest_ref=quest_ref
                )
            )
            continue
        if research_graph is None or not quest_ref:
            # Adapter-only boundary without live RG: preserve normalized entry
            # so PlanStageWorker resolves it (and validate_plan_document fails closed if skipped).
            assembled.append(entry)
            continue
        authoritative = resolved_targets.get(ref)
        if authoritative is None:
            authoritative = _resolve_generic_binding(
                research_graph, quest_ref=quest_ref, evidence_ref=ref
            )
        if authoritative is None:
            raise PlanContractError(
                "plan_selected_evidence_unknown",
                diagnostic=(
                    f"selected_evidence_bindings[{index}].evidence_ref={ref!r} "
                    "does not resolve to an accepted current source in this Quest."
                ),
            )
        assembled.append(
            _merge_and_verify_binding(
                entry, authoritative, index=index, quest_ref=quest_ref
            )
        )
    return assembled


def assemble_plan_selected_evidence_bindings(
    plan: dict[str, object],
    *,
    frozen_catalog: Sequence[dict[str, object]] = (),
    research_graph: object | None = None,
    quest_ref: str | None = None,
) -> dict[str, object]:
    """Return a PlanDocument copy with ``selected_evidence_bindings`` backfilled."""

    if not isinstance(plan, dict):
        return plan
    result = deepcopy(plan)
    source_bindings = result.get("source_bindings")
    if isinstance(source_bindings, dict) and "selected_evidence_bindings" in source_bindings:
        source_bindings["selected_evidence_bindings"] = (
            assemble_selected_evidence_binding_list(
                source_bindings["selected_evidence_bindings"],
                frozen_catalog=frozen_catalog,
                research_graph=research_graph,
                quest_ref=quest_ref,
            )
        )
        return result
    if "selected_evidence_bindings" in result:
        result["selected_evidence_bindings"] = assemble_selected_evidence_binding_list(
            result["selected_evidence_bindings"],
            frozen_catalog=frozen_catalog,
            research_graph=research_graph,
            quest_ref=quest_ref,
        )
    return result
