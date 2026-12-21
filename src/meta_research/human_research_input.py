"""Confirmed formal human guidance and treatment readers."""
from __future__ import annotations
import json
from sqlalchemy import text
from meta_research.owners.common import OwnerConflict, canonical_hash


_TREATMENT_JOIN = (
    " FROM hc_guidance_effects e JOIN hc_guidance_deliveries d USING(delivery_ref) "
    "JOIN hc_guidance_snapshots s USING(snapshot_ref) "
    "WHERE e.kind='feedback' AND s.quest_ref=:quest"
)
_TREATMENT_SELECT = (
    "SELECT e.*,d.constraint_ref,d.revision,d.guidance_hash,s.root_kind,s.run_ref,"
    "s.operation_ref,s.quest_ref,s.snapshot_ref,s.snapshot_hash" + _TREATMENT_JOIN
)


def _verified_treatment(row):
    try:
        receipt = json.loads(row.receipt_json)
        payload = {key: value for key, value in receipt.items() if key != "receipt"}
        binding = receipt["binding"]
        guide = receipt["guide_ref"]
        if (canonical_hash(receipt) != row.receipt_hash
                or receipt["receipt"]["payload_hash"] != canonical_hash(payload)
                or receipt["receipt"]["kind"] != "guidance_feedback"
                or receipt["delivery_ref"] != row.delivery_ref
                or binding != {"identity": {"root_kind": row.root_kind, "run_ref": row.run_ref,
                    "operation_ref": row.operation_ref}, "quest_ref": row.quest_ref,
                    "snapshot_ref": row.snapshot_ref, "snapshot_hash": row.snapshot_hash}
                or guide["constraint_ref"] != row.constraint_ref
                or guide["revision"] != row.revision or guide["guidance_hash"] != row.guidance_hash
                or any(not isinstance(receipt[key], str) or not receipt[key].strip()
                    for key in ("understanding", "reasons", "disposition", "goal_impact"))
                or any(not isinstance(receipt[key], str)
                    for key in ("changes", "continuing_work"))):
            raise ValueError("feedback identity mismatch")
    except (TypeError, ValueError, KeyError, AttributeError) as error:
        raise OwnerConflict("guidance_receipt_invalid") from error
    return receipt


class HumanResearchInputMixin:
    def query_research_guidance(self, *, quest_ref, query="", offset=0, limit=20,
                                query_revision=None):
        """Discover confirmed guidance without claiming delivery or reading it."""
        from meta_research.research_pagination import (
            bind_page,
            canonical_reader,
            page_envelope,
            summary_head,
        )
        from meta_research.owners.human_collaboration_ladder import guidance_binding_from_row
        from meta_research.rg_semantic_search import (
            extract_semantic_fields,
            parse_query,
            score_semantic_fields,
            search_sort_key,
        )
        if (type(offset) is not int or offset < 0 or type(limit) is not int
                or not 1 <= limit <= 25 or not isinstance(query, str) or len(query) > 1024):
            raise OwnerConflict("human_input_page_invalid")
        parsed = parse_query(query)
        with self._database.read_snapshot() as connection:
            revisions = connection.execute(text(
                "SELECT constraint_ref,revision,guidance_hash,status,receipt_hash FROM hc_soft_constraints "
                "WHERE scope_ref=:scope ORDER BY constraint_ref"
            ), {"scope": "quest:" + quest_ref}).all()
            treatments = connection.execute(text(
                "SELECT e.effect_key,e.receipt_hash FROM hc_guidance_effects e "
                "JOIN hc_guidance_deliveries d USING(delivery_ref) "
                "JOIN hc_soft_constraints g ON g.constraint_ref=d.constraint_ref "
                "WHERE g.scope_ref=:scope AND e.kind='feedback' ORDER BY e.effect_key"
            ), {"scope": "quest:" + quest_ref}).all()
            revision = bind_page({"entry": "guidance", "quest_ref": quest_ref, "query": query},
                [list(row) for row in (*revisions, *treatments)], offset=offset, query_revision=query_revision)
            if parsed.is_empty:
                total = int(connection.execute(text(
                    "SELECT count(*) FROM hc_soft_constraints WHERE scope_ref=:scope"
                ), {"scope": "quest:" + quest_ref}).scalar_one())
                rows = connection.execute(text(
                    "SELECT * FROM hc_soft_constraints WHERE scope_ref=:scope "
                    "ORDER BY created_at DESC,constraint_ref LIMIT :limit OFFSET :offset"
                ), {"scope": "quest:" + quest_ref, "limit": limit + 1, "offset": offset}).all()
                selected_rows = rows[:limit]
                has_more = len(rows) > limit
            else:
                all_rows = connection.execute(text(
                    "SELECT * FROM hc_soft_constraints WHERE scope_ref=:scope ORDER BY constraint_ref"
                ), {"scope": "quest:" + quest_ref}).all()
                scored = []
                for row in all_rows:
                    binding = guidance_binding_from_row(row)
                    guide = binding["guidance"]
                    fields = [
                        ("constraint_ref", str(row.constraint_ref), 1),
                        ("status", str(row.status or ""), 1),
                        *extract_semantic_fields(guide),
                    ]
                    match = score_semantic_fields(parsed, fields)
                    if match is not None:
                        scored.append((search_sort_key(match, str(row.constraint_ref)), row))
                scored.sort(key=lambda entry: entry[0])
                total = len(scored)
                selected_rows = [entry[1] for entry in scored[offset : offset + limit]]
                has_more = offset + len(selected_rows) < total
            items = []
            for row in selected_rows:
                binding = guidance_binding_from_row(row)
                guide = binding["guidance"]
                reader = canonical_reader(
                    "human_interaction.read",
                    {"entry_kind": "guidance", "constraint_ref": row.constraint_ref,
                     "revision": int(row.revision)},
                )
                content_reader = canonical_reader(
                    "research_memory.content.read",
                    {"source_ref": row.constraint_ref},
                )
                text_val = guide.get("text", "")
                items.append({
                    **summary_head(
                        ref=row.constraint_ref,
                        label=str(text_val[:80] or row.constraint_ref),
                        kind="HumanGuidance",
                        summary=text_val,
                        reader=reader,
                    ),
                    "constraint_ref": row.constraint_ref,
                    "name": text_val[:80],
                    "summary": text_val[:1200], "strength": guide.get("strength", 3),
                    "semantic_scope": guide.get("semantic_scope"), "status": row.status,
                    "meaning": "formally_submitted_guidance", "revision": row.revision,
                    "content_reader": content_reader,
                    "reader": reader,
                })
            next_offset = offset + len(items) if items and has_more and offset + len(items) < total else None
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
        )

    def read_research_guidance(self, constraint_ref, *, quest_ref, version_ref=None, revision=None):
        """Read the retained formal instruction; current status is explicit."""
        from meta_research.owners.human_collaboration_ladder import guidance_binding_from_row
        from meta_research.work_materials import material_submissions_for
        with self._database.read_snapshot() as connection:
            row = connection.execute(text(
                "SELECT * FROM hc_soft_constraints WHERE constraint_ref=:ref AND scope_ref=:scope"
            ), {"ref": constraint_ref, "scope": "quest:" + quest_ref}).first()
            if row is None:
                raise OwnerConflict("content_source_unbound")
            binding = guidance_binding_from_row(row)
            if revision is not None and int(row.revision) != revision:
                raise OwnerConflict("content_version_unbound")
            if version_ref is not None and version_ref != binding["guidance_hash"]:
                raise OwnerConflict("content_version_unbound")
            count = connection.execute(text(
                "SELECT count(*) FROM hc_guidance_effects e JOIN hc_guidance_deliveries d USING(delivery_ref) "
                "WHERE e.kind='feedback' AND d.constraint_ref=:ref AND d.guidance_hash=:version"
            ), {"ref": constraint_ref, "version": binding["guidance_hash"]}).scalar_one()
            return {**binding, "status": row.status, "meaning": "formally_submitted_guidance",
                    "treatment_count": count, "treatment_state": "recorded" if count else "not_processed",
                    "treatments_reader": {"operation_id": "human_interaction.read", "arguments": {
                        "entry_kind": "treatments", "constraint_ref": constraint_ref,
                        "revision": int(row.revision)}},
                    "work_materials": material_submissions_for(self._database, "guidance", row.constraint_ref)}

    def query_research_guidance_treatments(self, constraint_ref, *, quest_ref, version_ref=None,
                                          revision=None, query="", offset=0, limit=20, query_revision=None):
        """Discover every retained feedback, including assessments later resolved."""
        from meta_research.research_pagination import (
            bind_page,
            canonical_reader,
            page_envelope,
            summary_head,
        )
        from meta_research.rg_semantic_search import (
            compact_one_line,
            extract_semantic_fields,
            parse_query,
            score_semantic_fields,
        )
        if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 25
                or not isinstance(query, str) or len(query) > 1024):
            raise OwnerConflict("human_input_page_invalid")
        parsed = parse_query(query)
        with self._database.read_snapshot() as connection:
            resolved_guidance = self.read_research_guidance(
                constraint_ref, quest_ref=quest_ref, version_ref=version_ref, revision=revision
            )
            resolved_hash = resolved_guidance["guidance_hash"]
            params = {"quest": quest_ref, "ref": constraint_ref, "version": resolved_hash}
            selection = " AND d.constraint_ref=:ref AND d.guidance_hash=:version"
            revisions = connection.execute(text(
                "SELECT e.effect_key,e.receipt_hash" + _TREATMENT_JOIN + selection + " ORDER BY e.effect_key"
            ), params).all()
            page_rev = bind_page({"entry": "guidance_treatments", "quest_ref": quest_ref,
                "constraint_ref": constraint_ref, "revision": int(resolved_guidance["revision"]), "query": query},
                [[row.effect_key, row.receipt_hash] for row in revisions], offset=offset,
                query_revision=query_revision)
            if parsed.is_empty:
                total = len(revisions)
                rows = connection.execute(text(_TREATMENT_SELECT + selection
                    + " ORDER BY e.created_at DESC,e.effect_key LIMIT :limit OFFSET :offset"),
                    {**params, "limit": limit + 1, "offset": offset}).all()
                selected_rows = rows[:limit]
            else:
                all_rows = connection.execute(text(_TREATMENT_SELECT + selection
                    + " ORDER BY e.created_at DESC,e.effect_key"), params).all()
                scored = []
                for row in all_rows:
                    receipt = _verified_treatment(row)
                    fields = [
                        ("treatment_ref", str(row.effect_key), 1),
                        ("root_kind", str(row.root_kind), 1),
                        ("run_ref", str(row.run_ref), 1),
                        *extract_semantic_fields(receipt),
                    ]
                    match = score_semantic_fields(parsed, fields)
                    if match is not None:
                        scored.append((match.sort_key, str(row.effect_key), row))
                scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
                total = len(scored)
                selected_rows = [entry[2] for entry in scored[offset:offset + limit]]
            items = []
            for row in selected_rows:
                receipt = _verified_treatment(row)
                reader = canonical_reader(
                    "human_interaction.read",
                    {"entry_kind": "treatments", "constraint_ref": constraint_ref,
                     "treatment_ref": row.effect_key},
                )
                content_reader = canonical_reader(
                    "research_memory.content.read",
                    {"source_ref": row.effect_key},
                )
                summary_text = compact_one_line(
                    f"[{receipt['disposition']}] {receipt['goal_impact']}",
                    receipt.get("understanding"),
                    max_chars=200,
                )
                items.append({
                    **summary_head(
                        ref=row.effect_key,
                        label=f"{row.root_kind}:{row.disposition if hasattr(row, 'disposition') else receipt['disposition']}",
                        kind="GuidanceTreatment",
                        summary=summary_text,
                        reader=reader,
                    ),
                    "treatment_ref": row.effect_key,
                    "root_kind": row.root_kind, "run_ref": row.run_ref, "operation_ref": row.operation_ref,
                    "disposition": receipt["disposition"], "goal_impact": receipt["goal_impact"],
                    "created_at": row.created_at,
                    "reader": reader,
                    "content_reader": content_reader,
                })
            next_offset = offset + len(items) if items and offset + len(items) < total else None
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=page_rev,
        )

    def read_research_guidance_treatment(self, treatment_ref, *, quest_ref, version_ref=None, constraint_ref=None):
        with self._database.read_snapshot() as connection:
            row = connection.execute(text(_TREATMENT_SELECT + " AND e.effect_key=:ref"),
                {"quest": quest_ref, "ref": treatment_ref}).first()
            if row is None or constraint_ref is not None and constraint_ref != row.constraint_ref:
                raise OwnerConflict("content_source_unbound")
            if version_ref is not None and version_ref != row.receipt_hash:
                raise OwnerConflict("content_version_unbound")
            return _verified_treatment(row)
