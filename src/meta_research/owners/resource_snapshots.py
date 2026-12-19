"""Shared Route-B single-layer snapshot helpers for Dataset and Environment."""
from __future__ import annotations

from typing import Any, NoReturn

from meta_research.errors import ContractViolation
from meta_research.research_pagination import canonical_reader, with_reader_quest
from meta_research.resource_selections import public_selection_items, public_selection_readers


_INVALID_SOURCE_MESSAGE = "Source reference is not valid or not accessible in this Quest."
_MAX_SOURCE_REFS = 64


def raise_invalid_source_ref(field: str) -> NoReturn:
    """Anti-Oracle rejection for malformed, cross-type, missing, or out-of-Quest parent refs."""
    raise ContractViolation(
        "reference.invalid",
        path=field,
        message=_INVALID_SOURCE_MESSAGE,
    )


def normalize_source_refs(values: object, *, field: str, prefix: str) -> list[str]:
    """Validate, deduplicate, and lexicographically sort same-type parent snapshot refs."""
    if values is None:
        return []
    if not isinstance(values, (list, tuple)) or len(values) > _MAX_SOURCE_REFS:
        raise ContractViolation(
            "input.invalid",
            path=field,
            message=f"{field} must be a list of at most {_MAX_SOURCE_REFS} unique references.",
        )
    normalized: set[str] = set()
    for item in values:
        if (
            not isinstance(item, str)
            or not item
            or item != item.strip()
            or "\x00" in item
            or len(item.encode("utf-8")) > 1024
            or not item.startswith(prefix)
        ):
            raise_invalid_source_ref(field)
        normalized.add(item)
    return sorted(normalized)


def lineage_summary(record: dict[str, Any], *, ref_key: str, read_operation_id: str) -> dict[str, object]:
    """Compact 1-hop lineage pointer card (safe for cross-Quest authorized display)."""
    ref = str(record[ref_key])
    return {
        "ref": ref,
        "label": str(record.get("name") or record.get("semantic_key") or ref),
        "semantic_key": str(record.get("semantic_key") or ""),
        "reader": canonical_reader(read_operation_id, {ref_key: ref}),
    }


def _carry_reader(reader: object, source_quest_ref: str | None) -> object:
    if not isinstance(reader, dict):
        return reader
    return with_reader_quest(reader, source_quest_ref) if source_quest_ref is not None else dict(reader)


def _carry_lineage_list(items: object, source_quest_ref: str | None) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    if not isinstance(items, (list, tuple)):
        return out
    for entry in items:
        if not isinstance(entry, dict):
            continue
        out.append({
            **entry,
            "reader": _carry_reader(entry.get("reader"), source_quest_ref),
        })
    return out


_PRIVATE_FIELDS = frozenset({"payload_hash", "receipt", "receipt_hash", "asset_bindings"})


def public_snapshot_record(
    record: dict[str, object],
    *,
    kind: str,
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Project an internal Dataset/Environment snapshot record to its zero-hash MCP view."""
    if kind == "dataset":
        ref_key, read_op = "dataset_ref", "research_graph.datasets.read"
    else:
        ref_key, read_op = "environment_ref", "research_graph.environments.read"
    out = {key: value for key, value in record.items() if key not in _PRIVATE_FIELDS}
    if "selections" in out:
        out["selections"] = public_selection_items(record.get("selections"))
    if "selection_readers" in out:
        out["selection_readers"] = public_selection_readers(
            record, source_quest_ref=source_quest_ref
        )
    if ref_key in out:
        out["reader"] = _carry_reader(
            canonical_reader(read_op, {ref_key: str(out[ref_key])}),
            source_quest_ref,
        )
    if "sources" in out:
        out["sources"] = _carry_lineage_list(out["sources"], source_quest_ref)
    if "derived" in out:
        out["derived"] = _carry_lineage_list(out["derived"], source_quest_ref)
    return out


def public_reference_record(
    record: dict[str, object],
    *,
    kind: str,
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Project an internal Dataset/Environment reference record to its zero-hash MCP view."""
    if kind == "dataset":
        ref_key, read_op = "dataset_reference_ref", "research_graph.datasets.read"
    else:
        ref_key, read_op = "environment_reference_ref", "research_graph.environments.read"
    out = {key: value for key, value in record.items() if key not in _PRIVATE_FIELDS}
    if ref_key in out:
        out["reader"] = _carry_reader(
            canonical_reader(read_op, {ref_key: str(out[ref_key])}),
            source_quest_ref,
        )
    return out
