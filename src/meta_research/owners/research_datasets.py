"""RG's single-layer immutable Dataset snapshots, lineage edges and research references.

This mixin only uses the owning RG's database, feed and public issuer verifiers.
It never stores data bytes, creates RM versions, or changes experiment identity.
"""
from __future__ import annotations

import json
import time
from typing import Protocol

from sqlalchemy import text

from meta_research.dataset_contract import (
    DATASET_REFERENCE_SCHEMA,
    DATASET_SCHEMA,
    dataset_asset_binding,
    dataset_metadata,
    dataset_text,
)
from meta_research.owners.asset_lifecycle import _verified_lifecycle
from meta_research.owners.common import (
    AcceptanceReceipt,
    AcceptedAssetBinding,
    OwnerConflict,
    canonical_hash,
    canonical_json,
    new_ref,
)
from meta_research.owners.resource_snapshots import (
    lineage_summary,
    normalize_source_refs,
    raise_invalid_source_ref,
)
from meta_research.read_snapshot_cache import snapshot_cached
from meta_research.resource_selections import (
    index_resource_selections,
    resolve_selection_inputs,
    selection_readers,
    verify_resource_selections,
)
from meta_research.rg_semantic_search import (
    compact_one_line,
    extract_semantic_fields,
    parse_query,
    safe_json_dict,
    score_semantic_fields,
)
from meta_research.target_run_runtime_contract import receipt_proof


_FACTS = {
    "register": ("rg_datasets", "dataset_ref", DATASET_SCHEMA),
    "reference": ("rg_dataset_references", "dataset_reference_ref", DATASET_REFERENCE_SCHEMA),
}
_INDEXED_FIELDS = {
    "register": ("semantic_key", "origin_quest_ref"),
    "reference": ("dataset_ref", "question_ref"),
}
_RESEARCH_REF_QUEST_QUERY = """
    SELECT quest_ref FROM rg_experiment_baselines WHERE baseline_ref = :ref
    UNION ALL
    SELECT b.quest_ref FROM rg_experiment_variants v
        JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref
        WHERE v.variant_ref = :ref
    UNION ALL
    SELECT b.quest_ref FROM rg_variant_runs r
        JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref
        JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref
        WHERE r.variant_run_ref = :ref
    UNION ALL
    SELECT b.quest_ref FROM rg_evaluations e
        JOIN rg_experiment_variants v ON v.variant_ref = e.variant_ref
        JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref
        WHERE e.evaluation_ref = :ref
    UNION ALL
    SELECT b.quest_ref FROM rg_evaluation_attempts a
        JOIN rg_evaluations e ON e.evaluation_ref = a.evaluation_ref
        JOIN rg_variant_runs r ON r.variant_run_ref = a.variant_run_ref
            AND r.variant_ref = e.variant_ref
        JOIN rg_experiment_variants v ON v.variant_ref = e.variant_ref
        JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref
        WHERE a.evaluation_attempt_ref = :ref
    UNION ALL
    SELECT g.quest_ref FROM rg_targets t
        JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref
        WHERE t.target_ref = :ref
    UNION ALL
    SELECT g.quest_ref FROM rg_target_commits c
        JOIN rg_targets t ON t.target_ref = c.target_ref
        JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref
        WHERE c.commit_ref = :ref
"""


class ResearchDatasetOwnerInterface(Protocol):
    def register_dataset(self, **values) -> dict[str, object]: ...
    def reference_dataset(self, **values) -> dict[str, object]: ...
    def query_dataset(
        self, dataset_ref: str, *, quest_ref: str | None = None
    ) -> dict[str, object] | None: ...
    def query_dataset_reference(
        self, dataset_reference_ref: str, *, quest_ref: str | None = None
    ) -> dict[str, object] | None: ...
    def query_datasets(self, **values) -> dict[str, object]: ...
    def reconcile_dataset_operation(
        self, *, operation: str, idempotency_key: str
    ) -> dict[str, object] | None: ...
    def query_dataset_asset_references(self, asset_version_ref: str) -> tuple[str, ...]: ...
    def verify_dataset_quest_scope(self, dataset_ref: str, *, quest_ref: str) -> None: ...
    def verify_dataset_research_ref_scope(self, research_ref: str, *, quest_ref: str) -> None: ...


class ResearchDatasetOwnerMixin:
    def register_dataset(
        self,
        *,
        semantic_key,
        name,
        meaning,
        selections,
        source="",
        source_dataset_refs=(),
        processing="",
        metadata=None,
        notes="",
        quest_ref=None,
        idempotency_key,
        effect_scope=None,
    ):
        if quest_ref is not None:
            dataset_text(quest_ref, "quest_ref")
        validated_key = dataset_text(semantic_key, "semantic_key")
        validated_name = dataset_text(name, "name")
        validated_meaning = dataset_text(meaning, "meaning")
        validated_source = dataset_text(source, "source", optional=True)
        validated_processing = dataset_text(processing, "processing", optional=True)
        validated_metadata = dataset_metadata(metadata)
        validated_notes = dataset_text(notes, "notes", optional=True)
        normalized_sources = normalize_source_refs(
            source_dataset_refs,
            field="source_dataset_refs",
            prefix="dataset_",
        )

        # Reject empty selections immediately before taking the writer lock.
        from meta_research.resource_selections import parse_selection_inputs

        parse_selection_inputs(selections, min_items=1, max_items=256)

        def build_and_verify() -> dict[str, object]:
            selected, bindings = resolve_selection_inputs(
                self, selections, quest_ref=quest_ref, min_items=1, max_items=256
            )
            for src_ref in normalized_sources:
                try:
                    parent = self._query_dataset_fact(
                        "register", src_ref, quest_ref=quest_ref, include_lineage_views=False
                    )
                except OwnerConflict as error:
                    if error.code in {"dataset_quest_scope_invalid", "asset_quest_scope_invalid"}:
                        raise_invalid_source_ref("source_dataset_refs")
                    raise
                if parent is None:
                    raise_invalid_source_ref("source_dataset_refs")
            return {
                "semantic_key": validated_key,
                "name": validated_name,
                "meaning": validated_meaning,
                "source": validated_source,
                "processing": validated_processing,
                "source_dataset_refs": normalized_sources,
                "selections": [item.as_dict() for item in selected],
                "asset_bindings": [
                    item.as_dict() for item in sorted(bindings, key=lambda item: item.version_ref)
                ],
                "metadata": validated_metadata,
                "notes": validated_notes,
                "origin_quest_ref": quest_ref,
            }

        def verify_current(payload: dict[str, object]) -> None:
            verify_resource_selections(
                self._asset_verifier,
                payload["selections"],
                asset_bindings=payload["asset_bindings"],
                current=True,
            )

        return self._accept_dataset_fact(
            "register",
            build_and_verify,
            idempotency_key,
            verify_new=verify_current,
            effect_scope=effect_scope,
            quest_ref=quest_ref,
        )

    def reference_dataset(
        self,
        *,
        dataset_ref,
        question_ref,
        purpose="",
        research_ref=None,
        notes="",
        idempotency_key,
        effect_scope=None,
    ):
        payload = {
            "dataset_ref": dataset_text(dataset_ref, "ref"),
            "question_ref": dataset_text(question_ref, "question_ref"),
            "research_ref": research_ref,
            "purpose": dataset_text(purpose, "purpose", optional=True),
            "notes": dataset_text(notes, "notes", optional=True),
        }
        return self._accept_dataset_fact(
            "reference",
            lambda: payload,
            idempotency_key,
            effect_scope=effect_scope,
        )

    def query_dataset(self, dataset_ref, *, quest_ref=None, include_lineage_views=True):
        return self._query_dataset_fact(
            "register",
            dataset_ref,
            quest_ref=quest_ref,
            include_lineage_views=include_lineage_views,
        )

    def query_dataset_reference(self, dataset_reference_ref, *, quest_ref=None):
        return self._query_dataset_fact("reference", dataset_reference_ref, quest_ref=quest_ref)

    @snapshot_cached
    def verify_asset_quest_scope(self, version_ref, *, quest_ref, allow_terminal_diagnostics: bool = False):
        """Use accepted source facts, never the reference that is being written.

        Terminal barrier/blocker diagnostic assets are read-only visible ONLY when
        ``allow_terminal_diagnostics=True``; rejected drafts are never admitted.
        """
        roles = self.query_asset_roles(quest_ref=quest_ref, version_refs=(version_ref,))
        if roles:
            role = roles[0]
            return AcceptedAssetBinding(
                asset_ref=role.asset_ref,
                version_ref=role.version_ref,
                content_hash=role.asset_hash,
                manifest_hash=role.manifest_hash,
                receipt=role.asset_receipt,
            )
        with self._database.read_snapshot() as connection:
            asset = connection.execute(
                text("SELECT * FROM rm_asset_versions WHERE version_ref=:ref"),
                {"ref": version_ref},
            ).first()
            if asset is not None:
                _, changes, _ = _verified_lifecycle(connection, asset.asset_ref)
                family_roles = connection.execute(
                    text(
                        "SELECT version_ref FROM rg_asset_roles "
                        "WHERE asset_ref=:asset AND quest_ref=:quest ORDER BY role_ref"
                    ),
                    {"asset": asset.asset_ref, "quest": quest_ref},
                ).scalars().all()
                origin = any(
                    change["kind"] == "initial" and change.get("origin_quest_ref") == quest_ref
                    for change in changes
                )
                if origin or (
                    family_roles
                    and self.query_asset_roles(quest_ref=quest_ref, version_refs=(family_roles[0],))
                ):
                    binding = AcceptedAssetBinding(
                        asset.asset_ref,
                        version_ref,
                        asset.content_hash,
                        asset.manifest_hash,
                        AcceptanceReceipt(
                            "research_memory",
                            asset.acceptance_kind,
                            asset.receipt_ref,
                            version_ref,
                            asset.receipt_hash,
                        ),
                    )
                    self._verify_dataset_asset(binding, current=False)
                    return binding
            # Avoid full json_each scan: look up provenance_json target_ref/completion_ref first.
            prov_target_ref = None
            prov_completion_ref = None
            if asset is not None and getattr(asset, "provenance_json", None):
                try:
                    prov = json.loads(asset.provenance_json)
                except (TypeError, ValueError):
                    prov = None
                if isinstance(prov, dict):
                    raw_t = prov.get("target_ref")
                    raw_c = prov.get("completion_ref")
                    if isinstance(raw_t, str) and raw_t:
                        prov_target_ref = raw_t
                    if isinstance(raw_c, str) and raw_c:
                        prov_completion_ref = raw_c
            candidate_rows = []
            if prov_target_ref is not None or prov_completion_ref is not None:
                candidate_rows = connection.execute(
                    text(
                        "SELECT DISTINCT t.target_ref, m.manifest_ref, "
                        "CASE WHEN c.commit_ref IS NOT NULL THEN 1 ELSE 0 END AS is_committed "
                        "FROM rm_target_root_completion_manifests m "
                        "JOIN rg_targets t ON t.target_ref = m.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "LEFT JOIN rg_target_commits c ON c.target_ref = t.target_ref "
                        "WHERE g.quest_ref = :quest "
                        "AND (:tref IS NULL OR t.target_ref = :tref) "
                        "AND (:cref IS NULL OR m.completion_ref = :cref)"
                    ),
                    {"quest": quest_ref, "tref": prov_target_ref, "cref": prov_completion_ref},
                ).all()
            if not candidate_rows:
                candidate_rows = connection.execute(
                    text(
                        "SELECT DISTINCT m.target_ref, m.manifest_ref, 1 AS is_committed "
                        "FROM rg_experiment_asset_roles r "
                        "JOIN rg_target_root_formal_entities l ON "
                        "(r.subject_kind = 'variant_run' AND l.variant_run_ref = r.subject_ref) "
                        "OR (r.subject_kind = 'evaluation_attempt' AND l.evaluation_attempt_ref = r.subject_ref) "
                        "OR (r.subject_kind = 'target_commit' AND l.target_commit_ref = r.subject_ref) "
                        "JOIN rg_target_root_measurements m USING (measurement_ref) "
                        "JOIN rg_targets t ON t.target_ref = m.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE g.quest_ref = :quest AND r.version_ref = :version "
                        "UNION "
                        "SELECT DISTINCT u.target_ref, u.manifest_ref, 1 AS is_committed "
                        "FROM rg_experiment_asset_roles r "
                        "JOIN rg_target_root_unassessed_runs u ON u.variant_run_ref = r.subject_ref "
                        "JOIN rg_targets t ON t.target_ref = u.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE r.subject_kind = 'variant_run' AND g.quest_ref = :quest AND r.version_ref = :version "
                        "UNION "
                        "SELECT DISTINCT c.target_ref, m.manifest_ref, 1 AS is_committed "
                        "FROM rg_experiment_asset_roles r "
                        "JOIN rg_target_commits c ON c.commit_ref = r.subject_ref "
                        "JOIN rm_target_root_completion_manifests m ON m.target_ref = c.target_ref "
                        "JOIN rg_targets t ON t.target_ref = c.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE r.subject_kind = 'target_commit' AND g.quest_ref = :quest AND r.version_ref = :version"
                    ),
                    {"quest": quest_ref, "version": version_ref},
                ).all()
            for row in candidate_rows:
                if row.is_committed:
                    transition = self.query_target_root_commit_transition(row.target_ref)
                    if transition is None or row.manifest_ref != transition.canonical_terminal.asset_manifest_ref:
                        continue
                    manifest = self._target_root_manifest_reader.query(row.manifest_ref)
                    if (
                        manifest is not None
                        and manifest.target_ref == row.target_ref
                        and manifest.target_run_ref == transition.target_run_ref
                        and receipt_proof(manifest.receipt, subject_ref=manifest.manifest_ref)
                        == transition.canonical_terminal.rm_asset_receipt
                        and any(entry.binding.version_ref == version_ref for entry in manifest.entries)
                    ):
                        return next(
                            entry.binding
                            for entry in manifest.entries
                            if entry.binding.version_ref == version_ref
                        )
                elif allow_terminal_diagnostics:
                    # Only admit published canonical terminal barrier/blocker manifests (never rejected or mid-flight drafts).
                    rej_row = connection.execute(
                        text(
                            "SELECT 1 FROM rm_target_root_completion_manifests m "
                            "JOIN ar_target_root_completions c ON c.completion_ref = m.completion_ref "
                            "LEFT JOIN ar_target_root_completion_rejections r ON r.completion_ref = m.completion_ref "
                            "WHERE m.manifest_ref = :mref "
                            "AND (c.candidate_rejection_code IS NOT NULL OR r.completion_ref IS NOT NULL) LIMIT 1"
                        ),
                        {"mref": row.manifest_ref},
                    ).first()
                    if rej_row is not None:
                        continue
                    handoff_row = connection.execute(
                        text(
                            "SELECT handoff_json FROM ar_target_handoff_manifests "
                            "WHERE target_ref = :tref LIMIT 1"
                        ),
                        {"tref": row.target_ref},
                    ).first()
                    if handoff_row is None:
                        continue
                    try:
                        handoff_doc = json.loads(handoff_row.handoff_json)
                    except (TypeError, ValueError):
                        continue
                    term_doc = handoff_doc.get("terminal") if isinstance(handoff_doc, dict) else None
                    if not isinstance(term_doc, dict) or term_doc.get("asset_manifest_ref") != row.manifest_ref:
                        continue
                    manifest = self._target_root_manifest_reader.query(row.manifest_ref)
                    if manifest is None or manifest.target_ref != row.target_ref:
                        continue
                    res_doc = getattr(manifest, "result_document", None)
                    is_diag_terminal = bool(
                        res_doc is not None
                        and (
                            getattr(res_doc, "is_semantic_barrier", False)
                            or getattr(res_doc, "is_technical_blocker", False)
                        )
                    )
                    if not is_diag_terminal:
                        continue
                    for entry in manifest.entries:
                        if entry.binding.version_ref == version_ref:
                            return entry.binding
        raise OwnerConflict("asset_quest_scope_invalid")

    def verify_dataset_quest_scope(self, dataset_ref, *, quest_ref):
        record = self.query_dataset(dataset_ref, include_lineage_views=False)
        if record is None:
            raise OwnerConflict("dataset_quest_scope_invalid")
        for binding in record["asset_bindings"]:
            self.verify_asset_quest_scope(binding["version_ref"], quest_ref=quest_ref)

    @staticmethod
    def _dataset_scope_clause(operation, table):
        if operation == "reference":
            return (
                f"EXISTS (SELECT 1 FROM rg_question_lifecycle q "
                f"WHERE q.question_ref={table}.question_ref AND q.quest_ref=:quest_scope)"
            )
        return (
            f"({table}.origin_quest_ref=:quest_scope OR EXISTS ("
            "SELECT 1 FROM rg_dataset_references r JOIN rg_question_lifecycle q "
            f"ON q.question_ref=r.question_ref WHERE r.dataset_ref={table}.dataset_ref "
            "AND q.quest_ref=:quest_scope))"
        )

    def _verify_dataset_visibility(self, dataset, *, quest_ref):
        if dataset["origin_quest_ref"] == quest_ref:
            return
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT r.* FROM rg_dataset_references r "
                    "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                    "WHERE r.dataset_ref = :ref AND q.quest_ref = :quest "
                    "ORDER BY r.accepted_at, r.dataset_reference_ref LIMIT 1"
                ),
                {"ref": dataset["dataset_ref"], "quest": quest_ref},
            ).first()
        if row is None:
            raise OwnerConflict("dataset_quest_scope_invalid")
        self._dataset_record("reference", row)

    def _attach_dataset_lineage_views(
        self,
        connection,
        result: dict[str, object],
        *,
        quest_ref: str | None,
        include_derived_and_counts: bool,
    ) -> dict[str, object]:
        all_sources = list(result.get("source_dataset_refs") or ())
        result["source_count"] = len(all_sources)
        visible_sources: list[dict[str, object]] = []
        for src_ref in all_sources:
            try:
                parent = self._query_dataset_fact(
                    "register", src_ref, quest_ref=quest_ref, include_lineage_views=False
                )
            except OwnerConflict as error:
                if error.code in {"dataset_quest_scope_invalid", "asset_quest_scope_invalid"}:
                    parent = None
                else:
                    raise
            if parent is not None:
                visible_sources.append(
                    lineage_summary(
                        parent,
                        ref_key="dataset_ref",
                        read_operation_id="research_graph.datasets.read",
                    )
                )
        result["sources"] = visible_sources
        if quest_ref is not None:
            result["source_dataset_refs"] = [entry["ref"] for entry in visible_sources]
        if include_derived_and_counts:
            dataset_ref = str(result["dataset_ref"])
            child_refs = connection.execute(
                text(
                    "SELECT derived_dataset_ref FROM rg_dataset_lineage "
                    "WHERE source_dataset_ref = :ref ORDER BY derived_dataset_ref"
                ),
                {"ref": dataset_ref},
            ).scalars().all()
            visible_children: list[tuple[float, str, dict[str, object]]] = []
            for child_ref in child_refs:
                try:
                    child = self._query_dataset_fact(
                        "register",
                        str(child_ref),
                        quest_ref=quest_ref,
                        include_lineage_views=False,
                    )
                except OwnerConflict as error:
                    if error.code in {"dataset_quest_scope_invalid", "asset_quest_scope_invalid"}:
                        child = None
                    else:
                        raise
                if child is not None:
                    visible_children.append((
                        float(child["accepted_at"]),
                        str(child["dataset_ref"]),
                        lineage_summary(
                            child,
                            ref_key="dataset_ref",
                            read_operation_id="research_graph.datasets.read",
                        ),
                    ))
            visible_children.sort(key=lambda item: (item[0], item[1]))
            result["derived"] = [item[2] for item in visible_children]
            result["derived_count"] = len(visible_children)
            if quest_ref is not None:
                ref_count = connection.execute(
                    text(
                        "SELECT count(*) FROM rg_dataset_references r "
                        "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                        "WHERE r.dataset_ref = :ref AND q.quest_ref = :quest"
                    ),
                    {"ref": dataset_ref, "quest": quest_ref},
                ).scalar_one()
            else:
                ref_count = connection.execute(
                    text("SELECT count(*) FROM rg_dataset_references WHERE dataset_ref = :ref"),
                    {"ref": dataset_ref},
                ).scalar_one()
            result["reference_count"] = int(ref_count)
        return result

    def reconcile_dataset_operation(self, *, operation, idempotency_key):
        if operation not in _FACTS:
            raise OwnerConflict("dataset_operation_invalid")
        self._dataset_effect_key(idempotency_key)
        with self._database.read() as connection:
            row = connection.execute(
                text("SELECT * FROM rg_dataset_commands WHERE idempotency_key = :key"),
                {"key": idempotency_key},
            ).first()
        if row is None:
            return None
        if row.operation != operation:
            raise OwnerConflict("dataset_idempotency_conflict")
        result = self._query_dataset_fact(
            operation,
            row.result_ref,
            include_lineage_views=(operation == "register"),
            include_derived_and_counts=False,
        )
        if result is None or row.request_hash != result["payload_hash"]:
            raise OwnerConflict("dataset_command_invalid")
        return result

    def query_datasets(
        self,
        *,
        query="",
        semantic_key=None,
        dataset_ref=None,
        question_ref=None,
        offset=0,
        limit=20,
        quest_ref=None,
        query_revision=None,
    ):
        """Page single-layer Dataset snapshots or Question/Dataset references."""
        if (
            isinstance(offset, bool)
            or not isinstance(offset, int)
            or offset < 0
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 25
        ):
            raise OwnerConflict("dataset_page_invalid")
        dataset_text(query, "query", optional=True)
        filters = {
            field: value
            for field, value in (
                ("dataset_ref", dataset_ref),
                ("question_ref", question_ref),
                ("semantic_key", semantic_key),
            )
            if value is not None
        }
        non_question_filters = {k: v for k, v in filters.items() if k != "question_ref"}
        if len(filters) > 1 or (query and non_question_filters):
            raise OwnerConflict(
                "dataset_page_filter_invalid",
                {
                    "message": "Use query (optionally with question_ref) or one of semantic_key, dataset_ref, question_ref.",
                    "correction": "Keep one filter (query may combine with question_ref) and remove conflicting fields.",
                },
            )
        parsed = parse_query(query)
        operation = "reference" if dataset_ref is not None or question_ref is not None else "register"
        table, key, _schema = _FACTS[operation]
        clauses, params = [], {"offset": offset, "limit": limit}
        for field, value in filters.items():
            dataset_text(value, field)
            clauses.append(f"{field} = :filter")
            params["filter"] = value
        if quest_ref is not None:
            clauses.append(self._dataset_scope_clause(operation, table))
            params["quest_scope"] = quest_ref
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._database.read_snapshot() as connection:
            from meta_research.research_pagination import (
                bind_page,
                canonical_reader,
                page_envelope,
                summary_head,
            )

            if parsed.is_empty:
                identities = connection.execute(
                    text(f"SELECT {key}, payload_hash FROM {table}{where} ORDER BY {key}"),
                    params,
                ).all()
                revision = bind_page(
                    {
                        "entry": "datasets",
                        "quest_ref": quest_ref,
                        "query": query,
                        "filters": filters,
                    },
                    [list(row) for row in identities],
                    offset=offset,
                    query_revision=query_revision,
                )
                total = len(identities)
                rows = connection.execute(
                    text(
                        f"SELECT * FROM {table}{where} ORDER BY accepted_at, {key} "
                        "LIMIT :limit OFFSET :offset"
                    ),
                    params,
                ).all()
                items = [self._dataset_record(operation, row) for row in rows]
            else:
                all_rows = connection.execute(
                    text(f"SELECT * FROM {table}{where} ORDER BY accepted_at, {key}"),
                    params,
                ).all()
                revision_identities = [[row._mapping[key], row.payload_hash] for row in all_rows]
                ds_map = {}
                if operation == "reference" and all_rows:
                    ds_refs = sorted({str(row.dataset_ref) for row in all_rows})
                    d_rows = connection.execute(
                        text(
                            "SELECT dataset_ref, payload_json, payload_hash "
                            "FROM rg_datasets "
                            "WHERE dataset_ref IN (SELECT value FROM json_each(:refs)) "
                            "ORDER BY dataset_ref"
                        ),
                        {"refs": canonical_json(ds_refs)},
                    ).all()
                    ds_map = {str(d.dataset_ref): d for d in d_rows}
                scored = []
                for row in all_rows:
                    ref_id = str(row._mapping[key])
                    searchable_payload = safe_json_dict(row.payload_json)
                    if operation == "register":
                        searchable_payload.pop("source_dataset_refs", None)
                    fields = extract_semantic_fields(searchable_payload)
                    fields.append((key, ref_id, 1))
                    if operation == "reference":
                        drow = ds_map.get(str(row.dataset_ref))
                        if drow is not None:
                            revision_identities.append([str(drow.dataset_ref), str(drow.payload_hash)])
                            ds_searchable = safe_json_dict(drow.payload_json)
                            ds_searchable.pop("source_dataset_refs", None)
                            fields.extend(
                                extract_semantic_fields(ds_searchable)
                            )
                    match = score_semantic_fields(parsed, fields)
                    if match is not None:
                        scored.append((match.sort_key, ref_id, row))
                dedup_identities = [
                    list(pair) for pair in sorted({(str(a), str(b)) for a, b in revision_identities})
                ]
                revision = bind_page(
                    {
                        "entry": "datasets",
                        "quest_ref": quest_ref,
                        "query": query,
                        "filters": filters,
                    },
                    dedup_identities,
                    offset=offset,
                    query_revision=query_revision,
                )
                scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
                total = len(scored)
                items = [
                    self._dataset_record(operation, entry[2])
                    for entry in scored[offset : offset + limit]
                ]
            if operation == "register" and items:
                from meta_research.owners.resource_snapshots import batch_snapshot_topology_counts

                derived_map, reference_map = batch_snapshot_topology_counts(
                    connection,
                    kind="dataset",
                    refs=[str(it["dataset_ref"]) for it in items],
                    quest_ref=quest_ref,
                )
                visible_parents: set[str] | None = None
                if quest_ref is not None:
                    all_parent_refs = sorted({
                        str(p)
                        for it in items
                        for p in (it.get("source_dataset_refs") or ())
                        if isinstance(p, str) and p
                    })
                    if all_parent_refs:
                        visible_parents = {
                            str(r[0])
                            for r in connection.execute(
                                text(
                                    "SELECT dataset_ref FROM rg_datasets "
                                    "WHERE dataset_ref IN (SELECT value FROM json_each(:refs)) "
                                    "AND " + self._dataset_scope_clause("register", "rg_datasets")
                                ),
                                {"refs": canonical_json(all_parent_refs), "quest_scope": quest_ref},
                            ).all()
                        }
                    else:
                        visible_parents = set()
                for item in items:
                    ref_id = str(item["dataset_ref"])
                    raw_sources = list(item.get("source_dataset_refs") or ())
                    item["source_count"] = len(raw_sources)
                    if visible_parents is not None:
                        item["source_dataset_refs"] = [s for s in raw_sources if s in visible_parents]
                    item["derived_count"] = derived_map.get(ref_id, 0)
                    item["reference_count"] = reference_map.get(ref_id, 0)
        kind_name = "Dataset" if operation == "register" else "DatasetReference"
        headed = []
        for item in items:
            ref_id = str(item[key])
            label = str(item.get("name") or item.get("dataset_ref") or ref_id)
            reader = canonical_reader("research_graph.datasets.read", {key: ref_id})
            headed.append({
                **summary_head(
                    ref=ref_id,
                    label=label,
                    kind=kind_name,
                    summary=item.get("one_line") or item.get("meaning") or item.get("purpose") or "",
                    reader=reader,
                ),
                **item,
                "reader": reader,
            })
        next_offset = offset + len(headed) if headed and offset + len(headed) < total else None
        return page_envelope(
            items=headed,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
            kind=operation,
            offset_unit="items",
        )

    def _verify_dataset_asset(self, binding, *, current):
        verify = (
            self._asset_verifier.verify_asset_binding
            if current
            else self._asset_verifier.verify_asset_receipt
        )
        verify(
            asset_ref=binding.asset_ref,
            version_ref=binding.version_ref,
            content_hash=binding.content_hash,
            manifest_hash=binding.manifest_hash,
            receipt=binding.receipt,
        )

    def _verify_dataset_research_scope(self, question_ref, research_ref):
        dataset_text(question_ref, "question_ref")
        question = self.query_question_history_by_ref(question_ref)
        if question is None:
            raise OwnerConflict("dataset_question_not_found")
        if research_ref is not None:
            self.verify_dataset_research_ref_scope(research_ref, quest_ref=question.quest_ref)
        return question

    def verify_dataset_research_ref_scope(self, research_ref, *, quest_ref):
        """Resolve the accepted research object's own lineage within one Quest."""
        dataset_text(research_ref, "research_ref")
        dataset_text(quest_ref, "quest_ref")
        with self._database.read() as connection:
            quests = connection.execute(
                text(_RESEARCH_REF_QUEST_QUERY), {"ref": research_ref}
            ).scalars().all()
        if not quests:
            raise OwnerConflict("dataset_research_ref_not_found")
        if any(owner_quest != quest_ref for owner_quest in quests):
            raise OwnerConflict("dataset_research_ref_scope_invalid")

    def _dataset_effect_key(self, value):
        dataset_text(value, "idempotency_key")
        if len(value) > 128:
            raise OwnerConflict("dataset_idempotency_key_invalid")

    def _accept_dataset_fact(
        self,
        operation,
        build_payload,
        idempotency_key,
        *,
        verify_new=None,
        effect_scope=None,
        quest_ref=None,
    ):
        self._dataset_effect_key(idempotency_key)
        table, key, schema = _FACTS[operation]
        with self._database.fenced_write() as connection:
            if effect_scope is not None:
                if not callable(effect_scope):
                    raise OwnerConflict("dataset_effect_scope_invalid")
                effect_scope()
            if operation == "register" and quest_ref is not None:
                quest_exists = connection.execute(
                    text("SELECT 1 FROM rg_quests WHERE quest_ref = :ref"),
                    {"ref": quest_ref},
                ).first()
                if quest_exists is None:
                    raise OwnerConflict("dataset_quest_not_found")
            payload = build_payload()
            payload_hash = canonical_hash(payload)
            if operation == "reference":
                question = self._verify_dataset_research_scope(
                    payload["question_ref"], payload["research_ref"]
                )
                dataset = self.query_dataset(payload["dataset_ref"], include_lineage_views=False)
                if dataset is None:
                    raise OwnerConflict("dataset_not_found")
                for binding in dataset["asset_bindings"]:
                    self.verify_asset_quest_scope(binding["version_ref"], quest_ref=question.quest_ref)
            command = connection.execute(
                text("SELECT * FROM rg_dataset_commands WHERE idempotency_key = :key"),
                {"key": idempotency_key},
            ).first()
            if command is not None:
                if command.operation != operation or command.request_hash != payload_hash:
                    raise OwnerConflict("dataset_idempotency_conflict")
                row = connection.execute(
                    text(f"SELECT * FROM {table} WHERE {key} = :ref"),
                    {"ref": command.result_ref},
                ).first()
                if row is None:
                    raise OwnerConflict("dataset_command_invalid")
                result = self._dataset_record(operation, row)
                if result["payload_hash"] != payload_hash:
                    raise OwnerConflict("dataset_command_invalid")
                if operation == "register":
                    self._attach_dataset_lineage_views(
                        connection, result, quest_ref=quest_ref, include_derived_and_counts=False
                    )
                return result
            row = connection.execute(
                text(f"SELECT * FROM {table} WHERE payload_hash = :hash"),
                {"hash": payload_hash},
            ).first()
            if row is not None:
                result = self._dataset_record(operation, row)
                ref = result[key]
            else:
                if verify_new is not None:
                    verify_new(payload)
                ref = new_ref(key.removesuffix("_ref"))
                if operation == "register" and ref in payload["source_dataset_refs"]:
                    raise_invalid_source_ref("source_dataset_refs")
                now, receipt_ref = time.time(), new_ref("rg_dataset_receipt")
                payload_json = canonical_json(payload)
                values = {
                    key: ref,
                    "payload_json": payload_json,
                    "payload_hash": payload_hash,
                    "accepted_at": now,
                    "receipt_ref": receipt_ref,
                    "receipt_hash": _receipt_hash(schema, ref, payload_hash, receipt_ref, now),
                }
                for column in _INDEXED_FIELDS[operation]:
                    values[column] = payload[column]
                columns = ", ".join(values)
                connection.execute(
                    text(
                        f"INSERT INTO {table} ({columns}) "
                        f"VALUES ({', '.join(':' + column for column in values)})"
                    ),
                    values,
                )
                if operation == "register":
                    for binding in payload["asset_bindings"]:
                        connection.execute(
                            text(
                                "INSERT INTO rg_dataset_assets (dataset_ref, asset_version_ref) "
                                "VALUES (:dataset, :asset)"
                            ),
                            {"dataset": ref, "asset": binding["version_ref"]},
                        )
                    index_resource_selections(connection, "dataset", ref, payload["selections"])
                    for src_ref in payload["source_dataset_refs"]:
                        connection.execute(
                            text(
                                "INSERT INTO rg_dataset_lineage (source_dataset_ref, derived_dataset_ref) "
                                "VALUES (:source, :derived)"
                            ),
                            {"source": src_ref, "derived": ref},
                        )
                connection.execute(
                    text("UPDATE research_graph_state SET revision = revision + 1 WHERE singleton = 'owner'")
                )
                self._feed.record(
                    connection,
                    f"research_graph.dataset_{operation}_accepted",
                    {key: ref, "payload_hash": payload_hash},
                )
                canonical_payload = json.loads(payload_json)
                result = {
                    "schema_ref": schema,
                    key: ref,
                    **canonical_payload,
                    "payload_hash": payload_hash,
                    "accepted_at": now,
                    "receipt": _receipt(schema, ref, payload_hash, receipt_ref, now),
                    "one_line": _dataset_one_line(operation, canonical_payload, ref),
                }
                if operation == "register":
                    result.update(selection_readers(canonical_payload, ref))
            connection.execute(
                text(
                    "INSERT INTO rg_dataset_commands "
                    "(idempotency_key, operation, request_hash, result_ref, recorded_at) "
                    "VALUES (:key, :operation, :hash, :ref, :now)"
                ),
                {
                    "key": idempotency_key,
                    "operation": operation,
                    "hash": payload_hash,
                    "ref": ref,
                    "now": time.time(),
                },
            )
            if operation == "register":
                self._attach_dataset_lineage_views(
                    connection, result, quest_ref=quest_ref, include_derived_and_counts=False
                )
        return result

    def _query_dataset_fact(
        self,
        operation,
        ref,
        *,
        quest_ref=None,
        include_lineage_views=True,
        include_derived_and_counts=True,
    ):
        dataset_text(ref, "ref")
        table, key, _schema = _FACTS[operation]
        where = f"{key} = :ref"
        if quest_ref is not None:
            where += " AND " + self._dataset_scope_clause(operation, table)
        with self._database.read_snapshot() as connection:
            row = connection.execute(
                text(f"SELECT * FROM {table} WHERE {where}"),
                {"ref": ref, "quest_scope": quest_ref},
            ).first()
            if row is None:
                return None
            result = self._dataset_record(operation, row)
            if operation == "register":
                if quest_ref is not None:
                    self._verify_dataset_visibility(result, quest_ref=quest_ref)
                if include_lineage_views:
                    self._attach_dataset_lineage_views(
                        connection,
                        result,
                        quest_ref=quest_ref,
                        include_derived_and_counts=include_derived_and_counts,
                    )
            return result

    def _dataset_record(self, operation, row):
        _table, key, schema = _FACTS[operation]
        mapping = row._mapping
        try:
            payload = json.loads(row.payload_json)
            if (
                not isinstance(payload, dict)
                or canonical_hash(payload) != row.payload_hash
                or row.receipt_hash
                != _receipt_hash(schema, mapping[key], row.payload_hash, row.receipt_ref, row.accepted_at)
            ):
                raise ValueError
            indexed = _INDEXED_FIELDS[operation]
            if any(
                (payload.get(field) if field == "origin_quest_ref" else payload[field])
                != mapping[field]
                for field in indexed
            ):
                raise ValueError
            if operation == "register" and (
                not isinstance(payload.get("selections"), list)
                or not isinstance(payload.get("source_dataset_refs", []), list)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise OwnerConflict("dataset_receipt_invalid") from error
        if operation == "register":
            bindings = [dataset_asset_binding(value) for value in payload["asset_bindings"]]
            with self._database.read() as connection:
                assets = connection.execute(
                    text("SELECT asset_version_ref FROM rg_dataset_assets WHERE dataset_ref = :ref"),
                    {"ref": mapping[key]},
                ).scalars().all()
                lineage = connection.execute(
                    text(
                        "SELECT source_dataset_ref FROM rg_dataset_lineage "
                        "WHERE derived_dataset_ref = :ref ORDER BY source_dataset_ref"
                    ),
                    {"ref": mapping[key]},
                ).scalars().all()
            if sorted(assets) != sorted(binding.version_ref for binding in bindings):
                raise OwnerConflict("dataset_asset_reference_invalid")
            if lineage != sorted(set(payload.get("source_dataset_refs", []))):
                raise OwnerConflict("dataset_lineage_invalid")
            verify_resource_selections(
                self._asset_verifier,
                payload["selections"],
                asset_bindings=payload["asset_bindings"],
            )
        else:
            parent = self.query_dataset(payload["dataset_ref"], include_lineage_views=False)
            if (
                parent is None
                or self.query_question_history_by_ref(payload["question_ref"]) is None
            ):
                raise OwnerConflict("dataset_reference_invalid")
            question = self._verify_dataset_research_scope(
                payload["question_ref"], payload["research_ref"]
            )
            for binding in parent["asset_bindings"]:
                self.verify_asset_quest_scope(binding["version_ref"], quest_ref=question.quest_ref)
        result = {
            "schema_ref": schema,
            key: mapping[key],
            **payload,
            "payload_hash": row.payload_hash,
            "accepted_at": row.accepted_at,
            "receipt": _receipt(schema, mapping[key], row.payload_hash, row.receipt_ref, row.accepted_at),
            "one_line": _dataset_one_line(operation, payload, mapping[key]),
        }
        if operation == "register":
            result.setdefault("origin_quest_ref", mapping["origin_quest_ref"])
            result.setdefault("source", "")
            result.setdefault("processing", "")
            result.setdefault("source_dataset_refs", [])
            result.update(selection_readers(payload, mapping[key]))
        return result

    def query_dataset_asset_references(self, asset_version_ref):
        with self._database.read_snapshot() as connection:
            refs = connection.execute(
                text(
                    "SELECT dataset_ref FROM rg_dataset_assets "
                    "WHERE asset_version_ref = :ref ORDER BY dataset_ref"
                ),
                {"ref": asset_version_ref},
            ).scalars().all()
            for ref in refs:
                if self.query_dataset(ref, include_lineage_views=False) is None:
                    raise OwnerConflict("dataset_asset_reference_invalid")
        return tuple(f"dataset:{ref}" for ref in refs)


def _dataset_one_line(operation: str, payload: dict, ref: str) -> str:
    if operation == "register":
        return (
            compact_one_line(
                payload.get("name"),
                payload.get("semantic_key"),
                payload.get("meaning"),
                max_chars=200,
            )
            or ref
        )
    return (
        compact_one_line(
            f"ref:{payload.get('dataset_ref')}",
            payload.get("purpose") or payload.get("notes") or f"question:{payload.get('question_ref')}",
            max_chars=200,
        )
        or ref
    )


def _receipt_hash(schema, ref, payload_hash, receipt_ref, accepted_at):
    return canonical_hash({
        "schema_ref": schema,
        "subject_ref": ref,
        "payload_hash": payload_hash,
        "receipt_ref": receipt_ref,
        "accepted_at": accepted_at,
    })


def _receipt(schema, ref, payload_hash, receipt_ref, accepted_at):
    return AcceptanceReceipt(
        issuer="research_graph",
        kind=schema.split("/")[1].replace("-", "_") + "_acceptance",
        receipt_ref=receipt_ref,
        subject_ref=ref,
        payload_hash=_receipt_hash(schema, ref, payload_hash, receipt_ref, accepted_at),
    ).as_public_dict()
