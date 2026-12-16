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
import re
from typing import cast

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.plan_contract import (
    GENERIC_EVIDENCE_KINDS,
    PlanContractError,
    adoption_binding_with_reader_quest,
)
from meta_research.target_commit_evidence import (
    target_adoption_binding,
    target_commit_metric_result,
)


_ALLOWED_BINDING_KEYS = frozenset(
    {"evidence_ref", "source_kind", "source_ref", "source_binding", "reader"}
)
_OPTIONAL_BINDING_KEYS = ("source_kind", "source_ref", "source_binding", "reader")
_ALL_SOURCE_KINDS = frozenset({"TargetCommit", *GENERIC_EVIDENCE_KINDS})
_TARGET_COMMIT_LOOKUP_CONFLICT_CODES = frozenset(
    {
        "target_commit_evidence_query_invalid",
        "target_commit_query_invalid",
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
                keys == {"operation_id", "arguments"}
                and _nonempty_str(value.get("operation_id"))
                and isinstance(value.get("arguments"), dict)
                and value["arguments"]
            ):
                normalized[key] = deepcopy(value)
            elif (
                keys == {"operation", "args"}
                and _nonempty_str(value.get("operation"))
                and isinstance(value.get("args"), dict)
                and value["args"]
            ):
                normalized[key] = {
                    "operation_id": value["operation"],
                    "arguments": deepcopy(value["args"]),
                }
            else:
                raise PlanContractError(
                    "plan_selected_evidence_invalid",
                    diagnostic=f"selected_evidence_bindings[{index}].reader must be {{operation, args}} or {{operation_id, arguments}}.",
                )
            continue
        normalized[key] = deepcopy(value)
    return normalized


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
        from meta_research.research_pagination import with_reader_quest
        allowed_readers = [with_reader_quest(authoritative["reader"])]
        if quest_ref:
            allowed_readers.append(
                with_reader_quest(
                    adoption_binding_with_reader_quest(authoritative, quest_ref)["reader"]
                )
            )
        normalized_supplied = with_reader_quest(supplied["reader"])
        if normalized_supplied not in allowed_readers:
            raise PlanContractError(
                "plan_selected_evidence_conflict",
                diagnostic=(
                    f"selected_evidence_bindings[{index}].reader for evidence_ref="
                    f"{evidence_ref!r} conflicts with the authoritative Owner record."
                ),
            )
        result["reader"] = deepcopy(normalized_supplied)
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


def _resolve_raw_target_commit_ref(
    research_graph: object | None,
    *,
    quest_ref: str | None,
    target_commit_ref: str,
    frozen_catalog: Sequence[dict[str, object]],
    index: int,
) -> dict[str, object]:
    """Resolve a raw ``target_commit_...`` ref to its unique ``evidence_...`` binding."""

    by_ev_ref: dict[str, dict[str, object]] = {}
    for item in frozen_catalog:
        if (
            isinstance(item, dict)
            and item.get("target_commit_root_ref") == target_commit_ref
            and _nonempty_str(item.get("evidence_ref"))
        ):
            by_ev_ref[cast(str, item["evidence_ref"])] = deepcopy(item)
    catalog_query = getattr(research_graph, "query_plan_evidence_catalog", None)
    if research_graph is not None and quest_ref and callable(catalog_query):
        try:
            _rev, catalog = catalog_query(
                quest_ref=quest_ref,
                target_commit_refs=(target_commit_ref,),
                current_only=True,
            )
        except OwnerConflict as error:
            if error.code not in _TARGET_COMMIT_LOOKUP_CONFLICT_CODES:
                raise
            catalog = ()
        for item in catalog:
            if (
                isinstance(item, dict)
                and _nonempty_str(item.get("evidence_ref"))
                and item.get("target_commit_root_ref") in (None, target_commit_ref)
            ):
                by_ev_ref.setdefault(cast(str, item["evidence_ref"]), deepcopy(item))
    if len(by_ev_ref) == 1:
        return target_adoption_binding(next(iter(by_ev_ref.values())))
    reason = (
        f"maps to {len(by_ev_ref)} evidence items (ambiguous)"
        if len(by_ev_ref) > 1
        else "does not resolve to a current TargetCommit evidence item in this Quest"
    )
    raise PlanContractError(
        "plan_selected_evidence_unknown",
        diagnostic=(
            f"selected_evidence_bindings[{index}].evidence_ref={target_commit_ref!r} "
            f"is a raw target_commit_... ref that {reason}; query TargetCommit discovery/readback "
            "(research_graph.baselines.page / research_graph.formal_results.read / "
            "research_graph.target_formal_results.read) and supply the exact "
            "'evidence_<32hex>' evidence_ref instead."
        ),
    )


def _apply_evidence_ref_remap(
    document: dict[str, object],
    remap: dict[str, str],
    bindings: Sequence[dict[str, object]],
) -> None:
    """Propagate canonical ``evidence_ref`` remaps across Plan document sections."""

    if not remap:
        return
    coverage = document.get("coverage")
    if isinstance(coverage, list):
        reused: list[dict[str, object]] = []
        for item in coverage:
            if not isinstance(item, dict):
                continue
            uses = item.get("evidence_uses")
            if not isinstance(uses, list):
                continue
            seen_uses: set[str] = set()
            rewritten_uses: list[dict[str, object]] = []
            for use in uses:
                if not isinstance(use, dict):
                    continue
                new_use = deepcopy(use)
                ref = new_use.get("evidence_ref")
                if isinstance(ref, str):
                    new_use["evidence_ref"] = remap.get(ref, ref)
                use_key = canonical_hash(new_use)
                if use_key in seen_uses:
                    continue
                seen_uses.add(use_key)
                rewritten_uses.append(new_use)
            item["evidence_uses"] = rewritten_uses
            reused.extend(deepcopy(rewritten_uses))
        if "evidence_reuse_set" in document:
            document["evidence_reuse_set"] = reused

    briefs = document.get("experiment_briefs")
    if isinstance(briefs, list):
        for brief in briefs:
            if not isinstance(brief, dict):
                continue
            refs = brief.get("reuse_material_refs")
            if isinstance(refs, list):
                brief["reuse_material_refs"] = list(
                    dict.fromkeys(remap.get(r, r) if isinstance(r, str) else r for r in refs)
                )

    accounting = document.get("evidence_accounting")
    if isinstance(accounting, list):
        kept_by_ev = {
            cast(str, entry["evidence_ref"]): entry
            for entry in bindings
            if entry.get("source_kind") == "TargetCommit"
            and _nonempty_str(entry.get("evidence_ref"))
        }
        rewritten_acc: list[object] = []
        seen_acc_ev: set[str] = set()
        for row in accounting:
            if not isinstance(row, dict):
                rewritten_acc.append(row)
                continue
            new_row = dict(row)
            ev = new_row.get("evidence_ref")
            if isinstance(ev, str) and ev in remap:
                mapped_ev = remap[ev]
                new_row["evidence_ref"] = mapped_ev
                if mapped_ev in kept_by_ev and _nonempty_str(kept_by_ev[mapped_ev].get("source_ref")):
                    new_row["target_commit_ref"] = kept_by_ev[mapped_ev]["source_ref"]
            ev_key = new_row.get("evidence_ref")
            if isinstance(ev_key, str):
                if ev_key in seen_acc_ev:
                    continue
                seen_acc_ev.add(ev_key)
            rewritten_acc.append(new_row)
        document["evidence_accounting"] = rewritten_acc


def _assemble_selected_evidence_binding_list_with_remap(
    raw_bindings: object,
    *,
    frozen_catalog: Sequence[dict[str, object]] = (),
    research_graph: object | None = None,
    quest_ref: str | None = None,
) -> tuple[list[dict[str, object]], dict[str, str]]:
    """Normalize, backfill, and return ``(bindings, raw_ref_to_canonical_remap)``."""

    if not isinstance(raw_bindings, list):
        raise PlanContractError(
            "plan_selected_evidence_invalid",
            diagnostic="selected_evidence_bindings must be a JSON array.",
        )
    frozen_by_ref: dict[str, dict[str, object]] = {
        str(item["evidence_ref"]): target_adoption_binding(deepcopy(item))
        for item in frozen_catalog
        if isinstance(item, dict)
        and _nonempty_str(item.get("evidence_ref"))
        and item.get("source_kind") in (None, "TargetCommit")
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
            if ref in frozen_by_ref or ref.startswith("target_commit_"):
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
    assembled_by_ev: dict[str, dict[str, object]] = {}
    remap: dict[str, str] = {}
    for index, entry in enumerate(normalized_entries):
        ref = cast(str, entry["evidence_ref"])
        if ref in frozen_by_ref:
            merged = _merge_and_verify_binding(
                entry, frozen_by_ref[ref], index=index, quest_ref=quest_ref
            )
            if ref not in assembled_by_ev:
                assembled_by_ev[ref] = merged
                assembled.append(merged)
            continue
        if ref.startswith("target_commit_"):
            if research_graph is None or not quest_ref:
                frozen_matches = [
                    item
                    for item in frozen_catalog
                    if isinstance(item, dict)
                    and item.get("target_commit_root_ref") == ref
                    and _nonempty_str(item.get("evidence_ref"))
                ]
                if len(frozen_matches) == 1:
                    authoritative = target_adoption_binding(deepcopy(frozen_matches[0]))
                    canonical_ref = cast(str, authoritative["evidence_ref"])
                    remap[ref] = canonical_ref
                    merged = _merge_and_verify_binding(
                        {**entry, "evidence_ref": canonical_ref},
                        authoritative,
                        index=index,
                        quest_ref=quest_ref,
                    )
                    if canonical_ref not in assembled_by_ev:
                        assembled_by_ev[canonical_ref] = merged
                        assembled.append(merged)
                    continue
                assembled.append(entry)
                continue
            authoritative = _resolve_raw_target_commit_ref(
                research_graph,
                quest_ref=quest_ref,
                target_commit_ref=ref,
                frozen_catalog=frozen_catalog,
                index=index,
            )
            canonical_ref = cast(str, authoritative["evidence_ref"])
            remap[ref] = canonical_ref
            merged = _merge_and_verify_binding(
                {**entry, "evidence_ref": canonical_ref},
                authoritative,
                index=index,
                quest_ref=quest_ref,
            )
            if canonical_ref not in assembled_by_ev:
                assembled_by_ev[canonical_ref] = merged
                assembled.append(merged)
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
        merged = _merge_and_verify_binding(
            entry, authoritative, index=index, quest_ref=quest_ref
        )
        if ref not in assembled_by_ev:
            assembled_by_ev[ref] = merged
            assembled.append(merged)
    return assembled, remap


def assemble_selected_evidence_binding_list(
    raw_bindings: object,
    *,
    frozen_catalog: Sequence[dict[str, object]] = (),
    research_graph: object | None = None,
    quest_ref: str | None = None,
) -> list[dict[str, object]]:
    """Normalize and backfill one ``selected_evidence_bindings`` list."""

    assembled, _ = _assemble_selected_evidence_binding_list_with_remap(
        raw_bindings,
        frozen_catalog=frozen_catalog,
        research_graph=research_graph,
        quest_ref=quest_ref,
    )
    return assembled


def _deduplicate_metric_result_bindings(
    document: dict[str, object],
    bindings: list[dict[str, object]],
    *,
    research_graph: object | None,
    quest_ref: str | None,
) -> list[dict[str, object]]:
    if research_graph is None or not quest_ref:
        return bindings
    tc_query = getattr(research_graph, "query_target_commits_for_quest", None)
    if not callable(tc_query):
        return bindings
    selected_commit_refs = tuple(
        dict.fromkeys(
            cast(str, entry["source_ref"])
            for entry in bindings
            if entry.get("source_kind") == "TargetCommit"
            and _nonempty_str(entry.get("source_ref"))
        )
    )
    if not selected_commit_refs:
        return bindings
    commits: list[object] = []
    for offset in range(0, len(selected_commit_refs), 256):
        batch = selected_commit_refs[offset : offset + 256]
        try:
            commits.extend(tc_query(quest_ref, target_commit_refs=batch))
        except TypeError:
            commits.extend(tc_query(quest_ref))
            break
    metric_by_commit: dict[str, str] = {}
    for commit in commits:
        metric = target_commit_metric_result(commit)
        if isinstance(metric, dict) and _nonempty_str(metric.get("metric_result_ref")):
            metric_by_commit[commit.commit_ref] = cast(str, metric["metric_result_ref"])
    if not metric_by_commit:
        return bindings

    seen_metric: dict[str, str] = {}
    remap: dict[str, str] = {}
    deduped: list[dict[str, object]] = []
    for entry in bindings:
        ev_ref = cast(str, entry["evidence_ref"])
        if entry.get("source_kind") == "TargetCommit":
            tc_ref = entry.get("source_ref")
            m_ref = metric_by_commit.get(cast(str, tc_ref)) if isinstance(tc_ref, str) else None
            if m_ref is not None:
                if m_ref in seen_metric:
                    remap[ev_ref] = seen_metric[m_ref]
                    continue
                seen_metric[m_ref] = ev_ref
        deduped.append(entry)

    if not remap:
        return bindings

    _apply_evidence_ref_remap(document, remap, deduped)
    return deduped


_CANONICAL_TARGET_COMMIT_EVIDENCE_REF_RE = re.compile(r"^evidence_(?:[0-9a-z]{12}|[0-9a-f]{32})$")
_NON_TARGET_COMMIT_PREFIXES = (
    "asset_version_",
    "literature_snapshot_",
    "reasoning_outcome_",
    "human_response_",
    "metric_result_",
    "variant_run_",
    "baseline_",
    "evaluation_",
)


def _align_evidence_accounting(
    document: dict[str, object],
    bindings: Sequence[dict[str, object]],
    *,
    frozen_catalog: Sequence[dict[str, object]],
    research_graph: object | None,
    quest_ref: str | None,
    defer_unresolved_target_commits: bool = False,
) -> None:
    accounting = document.get("evidence_accounting")
    if not isinstance(accounting, list):
        return
    tc_by_ev: dict[str, str] = {}
    ev_by_tc: dict[str, list[str]] = {}
    non_tc_refs: set[str] = set()

    def _register_tc_pair(ev: str, tc: str) -> None:
        tc_by_ev[ev] = tc
        bucket = ev_by_tc.setdefault(tc, [])
        if ev not in bucket:
            bucket.append(ev)

    for item in frozen_catalog:
        if not isinstance(item, dict):
            continue
        source_kind = item.get("source_kind")
        if source_kind is not None and source_kind != "TargetCommit":
            for key in ("evidence_ref", "source_ref", "asset_version_ref"):
                val = item.get(key)
                if _nonempty_str(val):
                    non_tc_refs.add(cast(str, val))
            continue
        tc_root = item.get("target_commit_root_ref")
        if not _nonempty_str(tc_root) and source_kind == "TargetCommit":
            tc_root = item.get("source_ref")
        if _nonempty_str(item.get("evidence_ref")) and _nonempty_str(tc_root):
            _register_tc_pair(cast(str, item["evidence_ref"]), cast(str, tc_root))

    selected_tcs: list[tuple[str, str]] = []
    for entry in bindings:
        if not isinstance(entry, dict):
            continue
        source_kind = entry.get("source_kind")
        if (
            source_kind == "TargetCommit"
            and _nonempty_str(entry.get("evidence_ref"))
            and _nonempty_str(entry.get("source_ref"))
        ):
            ev = cast(str, entry["evidence_ref"])
            tc = cast(str, entry["source_ref"])
            _register_tc_pair(ev, tc)
            selected_tcs.append((ev, tc))
        elif source_kind is not None and source_kind != "TargetCommit":
            for key in ("evidence_ref", "source_ref"):
                val = entry.get(key)
                if _nonempty_str(val):
                    non_tc_refs.add(cast(str, val))
            src_binding = entry.get("source_binding")
            if isinstance(src_binding, dict):
                for key in ("asset_version_ref", "version_ref", "ref"):
                    val = src_binding.get(key)
                    if _nonempty_str(val):
                        non_tc_refs.add(cast(str, val))

    # First pass: reject known non-TargetCommit refs early, resolve raw target_commit_* refs,
    # and collect evidence_* refs missing target_commit_ref.
    catalog_query = (
        getattr(research_graph, "query_plan_evidence_catalog", None)
        if research_graph is not None and quest_ref
        else None
    )
    missing_lookup: set[str] = set()
    for index, row in enumerate(accounting):
        if not isinstance(row, dict) or not _nonempty_str(row.get("evidence_ref")):
            continue
        raw_ref = cast(str, row["evidence_ref"])
        if raw_ref.startswith("target_commit_"):
            matches = list(ev_by_tc.get(raw_ref, ()))
            if not matches and callable(catalog_query):
                try:
                    _rev, catalog = catalog_query(
                        quest_ref=quest_ref,
                        target_commit_refs=(raw_ref,),
                        current_only=True,
                    )
                except OwnerConflict as error:
                    if error.code not in _TARGET_COMMIT_LOOKUP_CONFLICT_CODES:
                        raise
                    catalog = ()
                for item in catalog:
                    if (
                        isinstance(item, dict)
                        and _nonempty_str(item.get("evidence_ref"))
                        and item.get("target_commit_root_ref") in (None, raw_ref)
                    ):
                        ev_candidate = cast(str, item["evidence_ref"])
                        if ev_candidate not in matches:
                            matches.append(ev_candidate)
            if len(matches) == 1:
                _register_tc_pair(matches[0], raw_ref)
            elif len(matches) > 1 or not defer_unresolved_target_commits:
                reason = (
                    f"maps to {len(matches)} evidence items (ambiguous)"
                    if len(matches) > 1
                    else "does not resolve to a current TargetCommit evidence item in this Quest"
                )
                raise PlanContractError(
                    "plan_evidence_accounting_invalid",
                    diagnostic=(
                        f"$.evidence_accounting[{index}].evidence_ref={raw_ref!r} is a raw "
                        f"target_commit_* ref that {reason}; supply the exact 'evidence_<32hex>' "
                        "evidence_ref from TargetCommit discovery/readback or remove the unknown entry."
                    ),
                )
            continue
        if raw_ref not in tc_by_ev and (
            raw_ref in non_tc_refs or raw_ref.startswith(_NON_TARGET_COMMIT_PREFIXES)
        ):
            raise PlanContractError(
                "plan_evidence_accounting_invalid",
                diagnostic=(
                    f"$.evidence_accounting[{index}].evidence_ref={raw_ref!r} is not a "
                    "TargetCommit source; evidence_accounting only tracks TargetCommit sources. "
                    "Remove this entry from evidence_accounting."
                ),
            )
        if not _nonempty_str(row.get("target_commit_ref")) and raw_ref not in tc_by_ev:
            missing_lookup.add(raw_ref)

    if missing_lookup and research_graph is not None and quest_ref:
        resolved = _resolve_target_commit_bindings(
            research_graph,
            quest_ref=quest_ref,
            wanted_refs=missing_lookup,
            source_ref_hints={},
        )
        for ev, binding in resolved.items():
            if _nonempty_str(binding.get("source_ref")):
                _register_tc_pair(ev, cast(str, binding["source_ref"]))

    selected_tc_by_ev = dict(selected_tcs)
    aligned: list[object] = []
    seen_ev: set[str] = set()
    for index, row in enumerate(accounting):
        if not isinstance(row, dict):
            aligned.append(row)
            continue
        new_row = dict(row)
        ev = new_row.get("evidence_ref")
        if isinstance(ev, str):
            if ev.startswith("target_commit_"):
                matches = ev_by_tc.get(ev, ())
                if len(matches) == 1:
                    raw_tc = ev
                    ev = matches[0]
                    new_row["evidence_ref"] = ev
                    new_row["target_commit_ref"] = raw_tc
            if ev in selected_tc_by_ev:
                new_row["target_commit_ref"] = selected_tc_by_ev[ev]
                new_row["status"] = "adopted"
            elif not _nonempty_str(new_row.get("target_commit_ref")) and ev in tc_by_ev:
                new_row["target_commit_ref"] = tc_by_ev[ev]
            elif (
                ev.strip()
                and not _nonempty_str(new_row.get("target_commit_ref"))
                and ev not in tc_by_ev
            ):
                can_defer = defer_unresolved_target_commits and (
                    ev.startswith("target_commit_")
                    or bool(_CANONICAL_TARGET_COMMIT_EVIDENCE_REF_RE.fullmatch(ev))
                )
                if not can_defer:
                    raise PlanContractError(
                        "plan_evidence_accounting_invalid",
                        diagnostic=(
                            f"$.evidence_accounting[{index}].evidence_ref={ev!r} is not a "
                            "known TargetCommit evidence reference; evidence_accounting only "
                            "tracks TargetCommit sources (use an authorized TargetCommit "
                            "evidence_ref or target_commit_* ref, or remove non-TargetCommit "
                            "references)."
                        ),
                    )
            seen_ev.add(ev)
        aligned.append(new_row)

    for ev, tc in selected_tcs:
        if ev not in seen_ev:
            aligned.append(
                {
                    "evidence_ref": ev,
                    "target_commit_ref": tc,
                    "status": "adopted",
                    "reason": "Adopted in Plan selected_evidence_bindings.",
                }
            )
            seen_ev.add(ev)
    document["evidence_accounting"] = aligned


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
        assembled, tc_remap = _assemble_selected_evidence_binding_list_with_remap(
            source_bindings["selected_evidence_bindings"],
            frozen_catalog=frozen_catalog,
            research_graph=research_graph,
            quest_ref=quest_ref,
        )
        _apply_evidence_ref_remap(result, tc_remap, assembled)
        assembled = _deduplicate_metric_result_bindings(
            result, assembled, research_graph=research_graph, quest_ref=quest_ref
        )
        _align_evidence_accounting(
            result,
            assembled,
            frozen_catalog=frozen_catalog,
            research_graph=research_graph,
            quest_ref=quest_ref,
        )
        source_bindings["selected_evidence_bindings"] = assembled
        return result
    if "selected_evidence_bindings" in result:
        assembled, tc_remap = _assemble_selected_evidence_binding_list_with_remap(
            result["selected_evidence_bindings"],
            frozen_catalog=frozen_catalog,
            research_graph=research_graph,
            quest_ref=quest_ref,
        )
        _apply_evidence_ref_remap(result, tc_remap, assembled)
        assembled = _deduplicate_metric_result_bindings(
            result, assembled, research_graph=research_graph, quest_ref=quest_ref
        )
        _align_evidence_accounting(
            result,
            assembled,
            frozen_catalog=frozen_catalog,
            research_graph=research_graph,
            quest_ref=quest_ref,
        )
        result["selected_evidence_bindings"] = assembled
    return result
