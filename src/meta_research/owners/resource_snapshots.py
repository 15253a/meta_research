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


def batch_snapshot_topology_counts(
    connection: Any,
    *,
    kind: str,
    refs: list[str],
    quest_ref: str | None,
) -> tuple[dict[str, int], dict[str, int]]:
    """Compute Quest-scoped (derived_count_by_ref, reference_count_by_ref) in exactly 2 batch GROUP BY SQL queries."""
    from sqlalchemy import text
    from meta_research.owners.common import canonical_json

    if not refs:
        return {}, {}
    if kind == "dataset":
        entity_table, ref_table, lineage_table = "rg_datasets", "rg_dataset_references", "rg_dataset_lineage"
        ref_col, src_col, drv_col = "dataset_ref", "source_dataset_ref", "derived_dataset_ref"
    else:
        entity_table, ref_table, lineage_table = "rg_environments", "rg_environment_references", "rg_environment_lineage"
        ref_col, src_col, drv_col = "environment_ref", "source_environment_ref", "derived_environment_ref"
    refs_json = canonical_json(sorted(set(refs)))
    if quest_ref is not None:
        derived_rows = connection.execute(
            text(
                f"SELECT l.{src_col} AS src_ref, COUNT(*) AS cnt "
                f"FROM {lineage_table} l "
                f"JOIN {entity_table} e ON e.{ref_col} = l.{drv_col} "
                f"WHERE l.{src_col} IN (SELECT value FROM json_each(:refs)) "
                f"AND (e.origin_quest_ref = :quest OR EXISTS ("
                f"  SELECT 1 FROM {ref_table} r JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                f"  WHERE r.{ref_col} = e.{ref_col} AND q.quest_ref = :quest"
                f")) GROUP BY l.{src_col}"
            ),
            {"refs": refs_json, "quest": quest_ref},
        ).all()
        reference_rows = connection.execute(
            text(
                f"SELECT r.{ref_col} AS ent_ref, COUNT(*) AS cnt "
                f"FROM {ref_table} r "
                f"JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                f"WHERE r.{ref_col} IN (SELECT value FROM json_each(:refs)) "
                f"AND q.quest_ref = :quest GROUP BY r.{ref_col}"
            ),
            {"refs": refs_json, "quest": quest_ref},
        ).all()
    else:
        derived_rows = connection.execute(
            text(
                f"SELECT {src_col} AS src_ref, COUNT(*) AS cnt FROM {lineage_table} "
                f"WHERE {src_col} IN (SELECT value FROM json_each(:refs)) GROUP BY {src_col}"
            ),
            {"refs": refs_json},
        ).all()
        reference_rows = connection.execute(
            text(
                f"SELECT {ref_col} AS ent_ref, COUNT(*) AS cnt FROM {ref_table} "
                f"WHERE {ref_col} IN (SELECT value FROM json_each(:refs)) GROUP BY {ref_col}"
            ),
            {"refs": refs_json},
        ).all()
    derived_map = {str(r.src_ref): int(r.cnt or 0) for r in derived_rows}
    reference_map = {str(r.ent_ref): int(r.cnt or 0) for r in reference_rows}
    return derived_map, reference_map


def _resolve_snapshot_reference_reader(
    connection: Any,
    graph: Any,
    *,
    quest_ref: str,
    research_ref: str,
    fallback_reader: dict[str, object],
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Resolve every Quest-scoped research_ref legal in *.reference to its detail ReaderRef."""
    from sqlalchemy import text
    from meta_research.evidence_resolution import resolve_quest_evidence_ref
    from meta_research.owners.common import OwnerConflict

    if research_ref.startswith("target_"):
        row = connection.execute(
            text(
                "SELECT t.target_ref FROM rg_targets t "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE t.target_ref = :ref AND c.quest_ref = :quest LIMIT 1"
            ),
            {"ref": research_ref, "quest": quest_ref},
        ).first()
        if row is not None:
            return canonical_reader(
                "research_graph.target_formal_results.read",
                {"target_ref": research_ref},
                source_quest_ref=source_quest_ref,
            )
    elif research_ref.startswith("variant_"):
        row = connection.execute(
            text(
                "SELECT b.baseline_ref FROM rg_experiment_variants v "
                "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                "WHERE v.variant_ref = :ref AND b.quest_ref = :quest LIMIT 1"
            ),
            {"ref": research_ref, "quest": quest_ref},
        ).first()
        if row is not None:
            return canonical_reader(
                "research_graph.baselines.read",
                {
                    "baseline_ref": str(row.baseline_ref),
                    "section": "variants",
                    "variant_ref": research_ref,
                },
                source_quest_ref=source_quest_ref,
            )
    elif research_ref.startswith("evaluation_"):
        row = connection.execute(
            text(
                "SELECT b.baseline_ref FROM rg_evaluations e "
                "JOIN rg_experiment_variants v ON v.variant_ref = e.variant_ref "
                "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                "WHERE e.evaluation_ref = :ref AND b.quest_ref = :quest LIMIT 1"
            ),
            {"ref": research_ref, "quest": quest_ref},
        ).first()
        if row is not None:
            return canonical_reader(
                "research_graph.baselines.read",
                {
                    "baseline_ref": str(row.baseline_ref),
                    "section": "evaluations",
                    "evaluation_ref": research_ref,
                },
                source_quest_ref=source_quest_ref,
            )
    try:
        resolved = resolve_quest_evidence_ref(
            quest_ref,
            research_ref,
            research_graph=graph,
        )
        if resolved is not None:
            reader = resolved.reader
            if source_quest_ref is not None and isinstance(reader, dict):
                return with_reader_quest(reader, source_quest_ref)
            return reader
    except (ContractViolation, OwnerConflict):
        pass
    return fallback_reader


def read_snapshot_drawer_view(
    graph: Any,
    *,
    kind: str,
    ref: str,
    quest_ref: str,
    section: str = "selections",
    offset: int = 0,
    limit: int = 20,
    query_revision: str | None = None,
    source_quest_ref: str | None = None,
) -> dict[str, object] | None:
    """Shared symmetric 3-drawer .read projection (selections | references | derived) for Dataset & Environment."""
    from sqlalchemy import text
    from meta_research.evidence_resolution import resolve_quest_evidence_ref
    from meta_research.owners.common import OwnerConflict
    from meta_research.research_pagination import bind_page, carry_source_quest_ref, page_envelope

    if section not in {"selections", "references", "derived"}:
        raise OwnerConflict("research_library_page_invalid")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 25:
        raise OwnerConflict("research_library_page_invalid")

    if kind == "dataset":
        ref_key, source_refs_key, read_op = "dataset_ref", "source_dataset_refs", "research_graph.datasets.read"
        entity_table, ref_table, lineage_table = "rg_datasets", "rg_dataset_references", "rg_dataset_lineage"
        ref_pk, src_col, drv_col = "dataset_reference_ref", "source_dataset_ref", "derived_dataset_ref"
        query_fn = graph.query_dataset
        record_fn = graph._dataset_record
    else:
        ref_key, source_refs_key, read_op = "environment_ref", "source_environment_refs", "research_graph.environments.read"
        entity_table, ref_table, lineage_table = "rg_environments", "rg_environment_references", "rg_environment_lineage"
        ref_pk, src_col, drv_col = "environment_reference_ref", "source_environment_ref", "derived_environment_ref"
        query_fn = graph.query_environment
        record_fn = graph._environment_record

    with graph._database.read_snapshot() as connection:
        record = query_fn(ref, quest_ref=quest_ref)
        if record is None:
            return None
        # Count raw declared parent refs BEFORE visibility filtering (honest source_count).
        raw_parent_count = int(record.get("source_count") or 0)
        visible_sources = _carry_lineage_list(record.get("sources") or [], source_quest_ref)

        sel_items = public_selection_readers(record, source_quest_ref=source_quest_ref)
        ref_rows = connection.execute(
            text(
                f"SELECT r.* FROM {ref_table} r "
                f"JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                f"WHERE r.{ref_key} = :ref AND q.quest_ref = :quest "
                f"ORDER BY r.accepted_at ASC, r.{ref_pk} ASC"
            ),
            {"ref": ref, "quest": quest_ref},
        ).all()
        drv_rows = connection.execute(
            text(
                f"SELECT e.* FROM {lineage_table} l "
                f"JOIN {entity_table} e ON e.{ref_key} = l.{drv_col} "
                f"WHERE l.{src_col} = :ref "
                f"AND (e.origin_quest_ref = :quest OR EXISTS ("
                f"  SELECT 1 FROM {ref_table} r JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                f"  WHERE r.{ref_key} = e.{ref_key} AND q.quest_ref = :quest"
                f")) ORDER BY e.accepted_at ASC, e.{ref_key} ASC"
            ),
            {"ref": ref, "quest": quest_ref},
        ).all()

        rev_parts: list[object] = [
            ["sel", len(sel_items)],
            *[["ref", str(r._mapping[ref_pk]), str(r.payload_hash)] for r in ref_rows],
            *[["drv", str(r._mapping[ref_key]), str(r.payload_hash)] for r in drv_rows],
        ]
        token = bind_page(
            {"entry": f"{kind}_read", "quest_ref": quest_ref, ref_key: ref, "section": section},
            rev_parts,
            offset=offset,
            query_revision=query_revision,
        )

        counts = {
            "selections": len(sel_items),
            "references": len(ref_rows),
            "derived": len(drv_rows),
        }
        if section == "selections":
            total = len(sel_items)
            page_items = sel_items[offset : offset + limit]
        elif section == "references":
            total = len(ref_rows)
            page_items = []
            for r in ref_rows[offset : offset + limit]:
                rec = record_fn("reference", r)
                pub = public_reference_record(rec, kind=kind, source_quest_ref=source_quest_ref)
                res_ref = pub.get("research_ref")
                fallback_reader = canonical_reader(
                    "research_graph.question_history.read",
                    {"question_ref": str(pub.get("question_ref") or "")},
                    source_quest_ref=source_quest_ref,
                )
                if isinstance(res_ref, str) and res_ref.strip():
                    pub["reader"] = _resolve_snapshot_reference_reader(
                        connection,
                        graph,
                        quest_ref=quest_ref,
                        research_ref=res_ref.strip(),
                        fallback_reader=fallback_reader,
                        source_quest_ref=source_quest_ref,
                    )
                else:
                    pub["reader"] = fallback_reader
                page_items.append(pub)
        else:
            total = len(drv_rows)
            page_items = []
            for r in drv_rows[offset : offset + limit]:
                rec = record_fn("register", r)
                page_items.append(
                    lineage_summary(rec, ref_key=ref_key, read_operation_id=read_op)
                )

        next_offset = offset + len(page_items) if page_items and offset + len(page_items) < total else None
        header_skip = _PRIVATE_FIELDS | {
            "selections",
            "selection_readers",
            "derived",
            "derived_count",
            "reference_count",
            source_refs_key,
            "sources",
            "source_count",
        }
        header = {k: v for k, v in record.items() if k not in header_skip}
        header[source_refs_key] = [str(s["ref"]) for s in visible_sources]
        header["source_count"] = raw_parent_count
        header["sources"] = visible_sources
        header["counts"] = counts
        header["section"] = section
        header["reader"] = canonical_reader(read_op, {ref_key: ref}, source_quest_ref=source_quest_ref)
        result = {
            **header,
            **page_envelope(
                items=page_items,
                total=total,
                offset=offset,
                limit=limit,
                next_offset=next_offset,
                query_revision=token,
            ),
        }
        return carry_source_quest_ref(result, source_quest_ref)
