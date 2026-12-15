"""RG's global Dataset identities, semantic versions and research references.

This mixin only uses the owning RG's database, feed and public issuer verifiers.
It never stores data bytes, creates RM versions, or changes experiment identity.
"""
from __future__ import annotations

import json
import time
from typing import Protocol

from sqlalchemy import text
from meta_research.owners.asset_lifecycle import _verified_lifecycle

from meta_research.dataset_contract import (
    DATASET_SCHEMA, DATASET_VERSION_SCHEMA, DATASET_REFERENCE_SCHEMA, DATASET_DERIVATION_SCHEMA,
    dataset_text, dataset_metadata, dataset_asset_binding,
)
from meta_research.owners.common import AcceptanceReceipt, OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research.target_run_runtime_contract import receipt_proof
from meta_research.read_snapshot_cache import snapshot_cached
from meta_research.rg_semantic_search import compact_one_line, extract_semantic_fields, parse_query, safe_json_dict, score_semantic_fields


_FACTS = {
    "register": ("rg_datasets", "dataset_ref", DATASET_SCHEMA),
    "register_version": ("rg_dataset_versions", "dataset_version_ref", DATASET_VERSION_SCHEMA),
    "reference": ("rg_dataset_references", "dataset_reference_ref", DATASET_REFERENCE_SCHEMA),
    "derive": ("rg_dataset_derivations", "dataset_derivation_ref", DATASET_DERIVATION_SCHEMA),
}
_INDEXED_FIELDS = {
    "register": ("semantic_key", "origin_quest_ref"),
    "register_version": ("dataset_ref", "version_label", "origin_quest_ref"),
    "reference": ("dataset_version_ref", "question_ref"),
    "derive": ("source_dataset_version_ref", "derived_dataset_version_ref", "question_ref"),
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
    def register_dataset_version(self, **values) -> dict[str, object]: ...
    def reference_dataset(self, **values) -> dict[str, object]: ...
    def derive_dataset(self, **values) -> dict[str, object]: ...
    def query_dataset(self, dataset_ref: str) -> dict[str, object] | None: ...
    def query_dataset_version(self, dataset_version_ref: str) -> dict[str, object] | None: ...
    def query_dataset_reference(self, dataset_reference_ref: str) -> dict[str, object] | None: ...
    def query_dataset_derivation(self, dataset_derivation_ref: str) -> dict[str, object] | None: ...
    def query_datasets(self, **values) -> dict[str, object]: ...
    def reconcile_dataset_operation(self, *, operation: str, idempotency_key: str) -> dict[str, object] | None: ...
    def query_dataset_asset_references(self, asset_version_ref: str) -> tuple[str, ...]: ...
    def verify_dataset_research_ref_scope(self, research_ref: str, *, quest_ref: str) -> None: ...


class ResearchDatasetOwnerMixin:
    def register_dataset(self, *, semantic_key, name, meaning, metadata=None, notes="", quest_ref=None, idempotency_key, effect_scope=None):
        if quest_ref is not None:
            dataset_text(quest_ref, "quest_ref")
        payload = {
            "semantic_key": dataset_text(semantic_key, "semantic_key"),
            "name": dataset_text(name, "name"),
            "meaning": dataset_text(meaning, "meaning"),
            "metadata": dataset_metadata(metadata),
            "notes": dataset_text(notes, "notes", optional=True),
            "origin_quest_ref": quest_ref,
        }
        return self._accept_dataset_fact("register", payload, idempotency_key,
            {"payload_hash": canonical_hash(payload)}, effect_scope=effect_scope)

    def register_dataset_version(self, *, dataset_ref, version_label, meaning,
                                 selections, metadata=None, notes="", quest_ref=None, idempotency_key, effect_scope=None):
        dataset_text(dataset_ref, "ref")
        if quest_ref is not None:
            dataset_text(quest_ref, "quest_ref")
        from meta_research.resource_selections import resource_selections
        selected, bindings = resource_selections(selections)
        if not selected:
            raise OwnerConflict("dataset_asset_bindings_invalid")
        payload = {
            "dataset_ref": dataset_ref,
            "version_label": dataset_text(version_label, "version_label"),
            "meaning": dataset_text(meaning, "meaning"),
            "asset_bindings": [item.as_dict() for item in sorted(bindings, key=lambda item: item.version_ref)],
            "selections": [item.as_dict() for item in selected],
            "metadata": dataset_metadata(metadata),
            "notes": dataset_text(notes, "notes", optional=True),
            "origin_quest_ref": quest_ref,
        }
        def verify_current():
            from meta_research.resource_selections import verify_resource_selections
            verify_resource_selections(self._asset_verifier, payload["selections"],
                                       asset_bindings=payload["asset_bindings"], current=True)
        return self._accept_dataset_fact("register_version", payload, idempotency_key,
            {"dataset_ref": dataset_ref, "version_label": payload["version_label"]},
            verify_new=verify_current, effect_scope=effect_scope)

    def reference_dataset(self, *, dataset_version_ref, question_ref, purpose="",
                          research_ref=None, notes="", idempotency_key, effect_scope=None):
        dataset_text(dataset_version_ref, "version_ref")
        dataset_text(question_ref, "question_ref")
        version = self.query_dataset_version(dataset_version_ref)
        if version is None:
            raise OwnerConflict("dataset_version_not_found")
        payload = {
            "dataset_version_ref": dataset_version_ref, "question_ref": question_ref,
            "research_ref": research_ref, "purpose": dataset_text(purpose, "purpose", optional=True),
            "notes": dataset_text(notes, "notes", optional=True),
        }
        return self._accept_dataset_fact("reference", payload, idempotency_key,
            {"payload_hash": canonical_hash(payload)}, effect_scope=effect_scope)

    def derive_dataset(self, *, source_dataset_version_ref, derived_dataset_version_ref,
                       question_ref, processing, research_ref=None, notes="", idempotency_key,
                       effect_scope=None):
        """Record a retained data transformation without copying any data bytes."""
        for ref in (source_dataset_version_ref, derived_dataset_version_ref):
            dataset_text(ref, "version_ref")
            if self.query_dataset_version(ref) is None:
                raise OwnerConflict("dataset_version_not_found")
        if source_dataset_version_ref == derived_dataset_version_ref:
            raise OwnerConflict("dataset_derivation_cycle_invalid")
        payload = {
            "source_dataset_version_ref": source_dataset_version_ref,
            "derived_dataset_version_ref": derived_dataset_version_ref,
            "question_ref": question_ref, "research_ref": research_ref,
            "processing": dataset_text(processing, "processing"),
            "notes": dataset_text(notes, "notes", optional=True),
        }
        def verify_new():
            # Run after acquiring the writer: concurrent A->B and B->A cannot
            # each validate against the same old graph and introduce a cycle.
            with self._database.read() as connection:
                cycle = connection.execute(text(
                    "WITH RECURSIVE descendants(ref) AS ("
                    "SELECT derived_dataset_version_ref FROM rg_dataset_derivations "
                    "WHERE source_dataset_version_ref = :derived UNION "
                    "SELECT d.derived_dataset_version_ref FROM rg_dataset_derivations d "
                    "JOIN descendants p ON p.ref = d.source_dataset_version_ref) "
                    "SELECT 1 FROM descendants WHERE ref = :source LIMIT 1"),
                    {"source": source_dataset_version_ref, "derived": derived_dataset_version_ref}).first()
            if cycle is not None:
                raise OwnerConflict("dataset_derivation_cycle_invalid")
        return self._accept_dataset_fact("derive", payload, idempotency_key,
            {"payload_hash": canonical_hash(payload)}, verify_new=verify_new, effect_scope=effect_scope)

    def query_dataset(self, dataset_ref, *, quest_ref=None):
        return self._query_dataset_fact("register", dataset_ref, quest_ref=quest_ref)

    def query_dataset_version(self, dataset_version_ref, *, quest_ref=None):
        return self._query_dataset_fact("register_version", dataset_version_ref, quest_ref=quest_ref)

    def query_dataset_reference(self, dataset_reference_ref, *, quest_ref=None):
        return self._query_dataset_fact("reference", dataset_reference_ref, quest_ref=quest_ref)

    def query_dataset_derivation(self, dataset_derivation_ref, *, quest_ref=None):
        return self._query_dataset_fact("derive", dataset_derivation_ref, quest_ref=quest_ref)

    @snapshot_cached
    def verify_asset_quest_scope(self, version_ref, *, quest_ref):
        """Use accepted source facts, never the reference that is being written."""
        roles = self.query_asset_roles(quest_ref=quest_ref, version_refs=(version_ref,))
        if roles:
            role=roles[0]
            from meta_research.owners.common import AcceptedAssetBinding
            return AcceptedAssetBinding(asset_ref=role.asset_ref,version_ref=role.version_ref,
                content_hash=role.asset_hash,manifest_hash=role.manifest_hash,receipt=role.asset_receipt)
        with self._database.read_snapshot() as connection:
            asset = connection.execute(text("SELECT * FROM rm_asset_versions WHERE version_ref=:ref"), {"ref": version_ref}).first()
            if asset is not None:
                _, changes, _ = _verified_lifecycle(connection, asset.asset_ref)
                family_roles = connection.execute(text("SELECT version_ref FROM rg_asset_roles WHERE asset_ref=:asset AND quest_ref=:quest ORDER BY role_ref"),
                    {"asset": asset.asset_ref, "quest": quest_ref}).scalars().all()
                origin = any(change["kind"] == "initial" and change.get("origin_quest_ref") == quest_ref for change in changes)
                if origin or family_roles and self.query_asset_roles(quest_ref=quest_ref, version_refs=(family_roles[0],)):
                    from meta_research.owners.common import AcceptanceReceipt, AcceptedAssetBinding
                    binding = AcceptedAssetBinding(asset.asset_ref, version_ref, asset.content_hash, asset.manifest_hash,
                        AcceptanceReceipt("research_memory", asset.acceptance_kind, asset.receipt_ref, version_ref, asset.receipt_hash))
                    self._verify_dataset_asset(binding, current=False)
                    return binding
            rows = connection.execute(text(
                "SELECT DISTINCT t.target_ref,m.manifest_ref FROM rm_target_root_completion_manifests m "
                "JOIN rg_targets t ON t.target_ref=m.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
                "JOIN rg_target_commits c ON c.target_ref=t.target_ref, json_each(m.entries_json) e "
                "WHERE g.quest_ref=:quest AND json_extract(e.value,'$.binding.version_ref')=:version"),
                {"quest": quest_ref, "version": version_ref}).all()
            for row in rows:
                transition = self.query_target_root_commit_transition(row.target_ref)
                if transition is None or row.manifest_ref != transition.canonical_terminal.asset_manifest_ref:
                    continue
                manifest = self._target_root_manifest_reader.query(row.manifest_ref)
                if (manifest is not None and manifest.target_ref == row.target_ref
                        and manifest.target_run_ref == transition.target_run_ref
                        and receipt_proof(manifest.receipt, subject_ref=manifest.manifest_ref)
                        == transition.canonical_terminal.rm_asset_receipt
                        and any(entry.binding.version_ref == version_ref for entry in manifest.entries)):
                    return next(entry.binding for entry in manifest.entries if entry.binding.version_ref==version_ref)
        raise OwnerConflict("asset_quest_scope_invalid")

    def verify_dataset_version_quest_scope(self, version_ref, *, quest_ref):
        version = self.query_dataset_version(version_ref)
        if version is None:
            raise OwnerConflict("dataset_version_not_found")
        for binding in version["asset_bindings"]:
            self.verify_asset_quest_scope(binding["version_ref"], quest_ref=quest_ref)

    @staticmethod
    def _dataset_scope_clause(operation, table):
        if operation in {"reference", "derive"}:
            return f"EXISTS (SELECT 1 FROM rg_question_lifecycle q WHERE q.question_ref={table}.question_ref AND q.quest_ref=:quest_scope)"
        if operation == "register":
            return (f"({table}.origin_quest_ref=:quest_scope OR EXISTS ("
                    "SELECT 1 FROM rg_dataset_versions v JOIN rg_dataset_references r "
                    "ON r.dataset_version_ref=v.dataset_version_ref JOIN rg_question_lifecycle q "
                    f"ON q.question_ref=r.question_ref WHERE v.dataset_ref={table}.dataset_ref AND q.quest_ref=:quest_scope))")
        return (f"({table}.origin_quest_ref=:quest_scope OR EXISTS ("
                "SELECT 1 FROM rg_dataset_references r JOIN rg_question_lifecycle q "
                f"ON q.question_ref=r.question_ref WHERE r.dataset_version_ref={table}.dataset_version_ref AND q.quest_ref=:quest_scope))")

    def reconcile_dataset_operation(self, *, operation, idempotency_key):
        if operation not in _FACTS:
            raise OwnerConflict("dataset_operation_invalid")
        self._dataset_effect_key(idempotency_key)
        with self._database.read() as connection:
            row = connection.execute(text("SELECT * FROM rg_dataset_commands WHERE idempotency_key = :key"),
                                     {"key": idempotency_key}).first()
        if row is None:
            return None
        if row.operation != operation:
            raise OwnerConflict("dataset_idempotency_conflict")
        result = self._query_dataset_fact(operation, row.result_ref)
        if result is None or row.request_hash != result["payload_hash"]:
            raise OwnerConflict("dataset_command_invalid")
        return result

    def query_datasets(self, *, query="", semantic_key=None, dataset_ref=None, question_ref=None,
                       dataset_version_ref=None, direction="both", offset=0, limit=20, quest_ref=None, query_revision=None):
        """Page identities, versions, Question usage, or exact version lineage."""
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
            raise OwnerConflict("dataset_page_invalid")
        dataset_text(query, "query", optional=True)
        filters = (semantic_key, dataset_ref, question_ref, dataset_version_ref)
        non_question_filters = (semantic_key, dataset_ref, dataset_version_ref)
        if (sum(value is not None for value in filters) > 1
                or (query and any(value is not None for value in non_question_filters))
                or direction not in {"sources", "derived", "both"}
                or dataset_version_ref is None and direction != "both"):
            raise OwnerConflict("dataset_page_filter_invalid", {
                "message": "Use query (optionally with question_ref) or one of semantic_key, dataset_ref, question_ref, dataset_version_ref. direction=sources/derived requires dataset_version_ref.",
                "correction": "Keep one filter (query may combine with question_ref); use direction=both unless reading version lineage."})
        parsed = parse_query(query)
        operation, clauses, params = "register", [], {"offset": offset, "limit": limit}
        if semantic_key is not None:
            dataset_text(semantic_key, "semantic_key")
            clauses, params["filter"] = ["semantic_key = :filter"], semantic_key
        elif dataset_ref is not None:
            dataset_text(dataset_ref, "ref")
            operation, clauses, params["filter"] = "register_version", ["dataset_ref = :filter"], dataset_ref
        elif question_ref is not None:
            dataset_text(question_ref, "question_ref")
            operation, clauses, params["filter"] = "reference", ["question_ref = :filter"], question_ref
        elif dataset_version_ref is not None:
            dataset_text(dataset_version_ref, "version_ref")
            if self.query_dataset_version(dataset_version_ref) is None:
                raise OwnerConflict("dataset_version_not_found")
            operation, params["filter"] = "derive", dataset_version_ref
            clauses = [{
                "sources": "derived_dataset_version_ref = :filter",
                "derived": "source_dataset_version_ref = :filter",
                "both": "(source_dataset_version_ref = :filter OR derived_dataset_version_ref = :filter)",
            }[direction]]
        table, key, _schema = _FACTS[operation]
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
                with_reader_quest,
            )
            if parsed.is_empty:
                identities = connection.execute(text(f"SELECT {key},payload_hash FROM {table}{where} ORDER BY {key}"), params).all()
                revision = bind_page({"entry":"datasets","quest_ref":quest_ref,"query":query,"semantic_key":semantic_key,
                    "dataset_ref":dataset_ref,"question_ref":question_ref,"dataset_version_ref":dataset_version_ref,
                    "direction":direction},[list(row) for row in identities],offset=offset,query_revision=query_revision)
                total = len(identities)
                rows = connection.execute(text(f"SELECT * FROM {table}{where} ORDER BY accepted_at, {key} LIMIT :limit OFFSET :offset"), params).all()
                items = [self._dataset_record(operation, row) for row in rows]
            else:
                all_rows = connection.execute(text(f"SELECT * FROM {table}{where} ORDER BY accepted_at, {key}"), params).all()
                revision_identities = [[row._mapping[key], row.payload_hash] for row in all_rows]
                if operation == "register":
                    ver_where = ""
                    ver_params = {}
                    if quest_ref is not None:
                        ver_where = " WHERE " + self._dataset_scope_clause("register_version", "rg_dataset_versions")
                        ver_params["quest_scope"] = quest_ref
                    ver_rows = connection.execute(
                        text("SELECT dataset_ref, dataset_version_ref, payload_json, payload_hash FROM rg_dataset_versions" + ver_where + " ORDER BY dataset_version_ref"),
                        ver_params,
                    ).all()
                    versions_by_dataset: dict[str, list] = {}
                    for vrow in ver_rows:
                        versions_by_dataset.setdefault(str(vrow.dataset_ref), []).append(vrow)
                        revision_identities.append([str(vrow.dataset_version_ref), str(vrow.payload_hash)])
                    scored = []
                    for row in all_rows:
                        d_ref = str(row.dataset_ref)
                        fields = extract_semantic_fields(safe_json_dict(row.payload_json), allow_hex64=parsed.allow_hex64)
                        fields.append(("dataset_ref", d_ref, 1))
                        for vrow in versions_by_dataset.get(d_ref, ()):
                            fields.extend(extract_semantic_fields(safe_json_dict(vrow.payload_json), allow_hex64=parsed.allow_hex64))
                            fields.append(("dataset_version_ref", str(vrow.dataset_version_ref), 1))
                        match = score_semantic_fields(parsed, fields)
                        if match is not None:
                            scored.append((match.sort_key, d_ref, row))
                else:
                    # operation == "reference" (query + question_ref combined!)
                    ver_map = {}
                    ds_map = {}
                    if all_rows:
                        ver_refs = sorted({str(row.dataset_version_ref) for row in all_rows})
                        v_rows = connection.execute(
                            text(
                                "SELECT dataset_version_ref, dataset_ref, payload_json, payload_hash "
                                "FROM rg_dataset_versions "
                                "WHERE dataset_version_ref IN (SELECT value FROM json_each(:refs)) "
                                "ORDER BY dataset_version_ref"
                            ),
                            {"refs": canonical_json(ver_refs)},
                        ).all()
                        ver_map = {str(v.dataset_version_ref): v for v in v_rows}
                        ds_refs = sorted({str(v.dataset_ref) for v in v_rows})
                        if ds_refs:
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
                        r_ref = str(row.dataset_reference_ref)
                        fields = extract_semantic_fields(safe_json_dict(row.payload_json), allow_hex64=parsed.allow_hex64)
                        fields.append(("dataset_reference_ref", r_ref, 1))
                        vrow = ver_map.get(str(row.dataset_version_ref))
                        if vrow is not None:
                            revision_identities.append([str(vrow.dataset_version_ref), str(vrow.payload_hash)])
                            fields.extend(extract_semantic_fields(safe_json_dict(vrow.payload_json), allow_hex64=parsed.allow_hex64))
                            drow = ds_map.get(str(vrow.dataset_ref))
                            if drow is not None:
                                revision_identities.append([str(drow.dataset_ref), str(drow.payload_hash)])
                                fields.extend(extract_semantic_fields(safe_json_dict(drow.payload_json), allow_hex64=parsed.allow_hex64))
                        match = score_semantic_fields(parsed, fields)
                        if match is not None:
                            scored.append((match.sort_key, r_ref, row))
                dedup_identities = [list(pair) for pair in sorted({(str(a), str(b)) for a, b in revision_identities})]
                revision = bind_page({"entry":"datasets","quest_ref":quest_ref,"query":query,"semantic_key":semantic_key,
                    "dataset_ref":dataset_ref,"question_ref":question_ref,"dataset_version_ref":dataset_version_ref,
                    "direction":direction}, dedup_identities, offset=offset, query_revision=query_revision)
                # Time-neutral relevance ranking: score DESC, deterministic stable ref ASC
                scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
                total = len(scored)
                items = [self._dataset_record(operation, entry[2]) for entry in scored[offset:offset + limit]]
        kind_map = {
            "register": "Dataset",
            "register_version": "DatasetVersion",
            "reference": "DatasetReference",
            "derive": "DatasetDerivation",
        }
        headed = []
        for item in items:
            ref_id = str(item[key])
            label = str(item.get("name") or item.get("version_label") or item.get("dataset_version_ref") or ref_id)
            sel_readers = item.get("selection_readers")
            if isinstance(sel_readers, list) and sel_readers:
                reader = with_reader_quest(sel_readers[0]["reader"])
            else:
                reader = canonical_reader("research_graph.datasets.read", {key: ref_id})
            headed.append({
                **summary_head(
                    ref=ref_id,
                    label=label,
                    kind=kind_map[operation],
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
        verify = self._asset_verifier.verify_asset_binding if current else self._asset_verifier.verify_asset_receipt
        verify(asset_ref=binding.asset_ref, version_ref=binding.version_ref,
               content_hash=binding.content_hash, manifest_hash=binding.manifest_hash, receipt=binding.receipt)

    def _verify_dataset_research_scope(self, question_ref, research_ref):
        dataset_text(question_ref, "question_ref")
        question = self.query_question_history_by_ref(question_ref)
        if question is None:
            raise OwnerConflict("dataset_question_not_found")
        if research_ref is not None:
            self.verify_dataset_research_ref_scope(research_ref, quest_ref=question.quest_ref)

    def verify_dataset_research_ref_scope(self, research_ref, *, quest_ref):
        """Resolve the accepted research object's own lineage within one Quest."""
        dataset_text(research_ref, "research_ref")
        dataset_text(quest_ref, "quest_ref")
        with self._database.read() as connection:
            quests = connection.execute(text(_RESEARCH_REF_QUEST_QUERY),
                {"ref": research_ref}).scalars().all()
        if not quests:
            raise OwnerConflict("dataset_research_ref_not_found")
        if any(owner_quest != quest_ref for owner_quest in quests):
            raise OwnerConflict("dataset_research_ref_scope_invalid")

    def _dataset_effect_key(self, value):
        dataset_text(value, "idempotency_key")
        if len(value) > 128:
            raise OwnerConflict("dataset_idempotency_key_invalid")

    def _accept_dataset_fact(self, operation, payload, idempotency_key, unique, verify_new=None, effect_scope=None):
        self._dataset_effect_key(idempotency_key)
        table, key, schema = _FACTS[operation]
        payload_hash = canonical_hash(payload)
        with self._database.fenced_write() as connection:
            # The bound MCP gateway supplies the AR authority check. Revalidate
            # after acquiring SQLite's writer so retirement cannot interleave
            # between scope validation and this effect (including its replay).
            if effect_scope is not None:
                if not callable(effect_scope):
                    raise OwnerConflict("dataset_effect_scope_invalid")
                effect_scope()
            if operation in {"register", "register_version"} and payload.get("origin_quest_ref") is not None:
                origin_quest = payload["origin_quest_ref"]
                quest_exists = connection.execute(
                    text("SELECT 1 FROM rg_quests WHERE quest_ref = :ref"),
                    {"ref": origin_quest},
                ).first()
                if quest_exists is None:
                    raise OwnerConflict("dataset_quest_not_found")
                if operation == "register_version":
                    for binding in payload["asset_bindings"]:
                        self.verify_asset_quest_scope(binding["version_ref"], quest_ref=origin_quest)
            if operation == "register_version":
                dataset = self.query_dataset(payload["dataset_ref"])
                if dataset is None:
                    raise OwnerConflict("dataset_not_found")
                origin_quest = payload.get("origin_quest_ref")
                if (
                    origin_quest is not None
                    and dataset.get("origin_quest_ref") is not None
                    and self.query_dataset(payload["dataset_ref"], quest_ref=origin_quest) is None
                ):
                    raise OwnerConflict("dataset_quest_scope_invalid")
            if operation in {"reference", "derive"}:
                # Direct Owner callers and idempotent replays receive the same
                # lineage check as the bound gateway, under this writer fence.
                self._verify_dataset_research_scope(payload["question_ref"], payload["research_ref"])
            command = connection.execute(text("SELECT * FROM rg_dataset_commands WHERE idempotency_key = :key"),
                                         {"key": idempotency_key}).first()
            if command is not None:
                if command.operation != operation or command.request_hash != payload_hash:
                    raise OwnerConflict("dataset_idempotency_conflict")
                row = connection.execute(text(f"SELECT * FROM {table} WHERE {key} = :ref"), {"ref": command.result_ref}).first()
                if row is None:
                    raise OwnerConflict("dataset_command_invalid")
                result = self._dataset_record(operation, row)
                if result["payload_hash"] != payload_hash:
                    raise OwnerConflict("dataset_command_invalid")
                return result
            where = " AND ".join(f"{column} = :{column}" for column in unique)
            row = connection.execute(text(f"SELECT * FROM {table} WHERE {where}"), unique).first()
            if row is not None:
                result = self._dataset_record(operation, row)
                if row.payload_hash != payload_hash:
                    raise OwnerConflict("dataset_semantic_identity_conflict")
                ref = result[key]
            else:
                if verify_new is not None:
                    verify_new()
                ref = new_ref(key.removesuffix("_ref"))
                now, receipt_ref = time.time(), new_ref("rg_dataset_receipt")
                payload_json = canonical_json(payload)
                values = {key: ref, "payload_json": payload_json, "payload_hash": payload_hash,
                          "accepted_at": now, "receipt_ref": receipt_ref,
                          "receipt_hash": _receipt_hash(schema, ref, payload_hash, receipt_ref, now)}
                for column in _INDEXED_FIELDS[operation]:
                    values[column] = payload[column]
                columns = ", ".join(values)
                connection.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({', '.join(':' + column for column in values)})"), values)
                if operation == "register_version":
                    for binding in payload["asset_bindings"]:
                        connection.execute(text("INSERT INTO rg_dataset_version_assets (dataset_version_ref, asset_version_ref) VALUES (:dataset, :asset)"),
                                           {"dataset": ref, "asset": binding["version_ref"]})
                    from meta_research.resource_selections import index_resource_selections
                    index_resource_selections(connection, "dataset_version", ref, payload["selections"])
                connection.execute(text("UPDATE research_graph_state SET revision = revision + 1 WHERE singleton = 'owner'"))
                self._feed.record(connection, f"research_graph.dataset_{operation}_accepted", {key: ref, "payload_hash": payload_hash})
                canonical_payload = json.loads(payload_json)
                result = {"schema_ref": schema, key: ref, **canonical_payload, "payload_hash": payload_hash,
                          "accepted_at": now, "receipt": _receipt(schema, ref, payload_hash, receipt_ref, now),
                          "one_line": _dataset_one_line(operation, canonical_payload, ref)}
                if operation == "register_version":
                    from meta_research.resource_selections import selection_readers
                    result.update(selection_readers(canonical_payload, ref))
            connection.execute(text("INSERT INTO rg_dataset_commands (idempotency_key, operation, request_hash, result_ref, recorded_at) VALUES (:key, :operation, :hash, :ref, :now)"),
                               {"key": idempotency_key, "operation": operation, "hash": payload_hash, "ref": ref, "now": time.time()})
        return result

    def _query_dataset_fact(self, operation, ref, *, quest_ref=None):
        dataset_text(ref, "ref")
        table, key, _schema = _FACTS[operation]
        where = f"{key} = :ref"
        if quest_ref is not None:
            where += " AND " + self._dataset_scope_clause(operation, table)
        with self._database.read_snapshot() as connection:
            row = connection.execute(text(f"SELECT * FROM {table} WHERE {where}"), {"ref": ref, "quest_scope": quest_ref}).first()
            return None if row is None else self._dataset_record(operation, row)

    def _dataset_record(self, operation, row):
        _table, key, schema = _FACTS[operation]
        mapping = row._mapping
        try:
            payload = json.loads(row.payload_json)
            if not isinstance(payload, dict) or canonical_hash(payload) != row.payload_hash or row.receipt_hash != _receipt_hash(schema, mapping[key], row.payload_hash, row.receipt_ref, row.accepted_at):
                raise ValueError
            indexed = _INDEXED_FIELDS[operation]
            if any(
                (payload.get(field) if field == "origin_quest_ref" else payload[field]) != mapping[field]
                for field in indexed
            ):
                raise ValueError
            if operation == "register_version" and not isinstance(payload["selections"], list):
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise OwnerConflict("dataset_receipt_invalid") from error
        if operation == "register_version":
            if self.query_dataset(payload["dataset_ref"]) is None:
                raise OwnerConflict("dataset_receipt_invalid")
            bindings = [dataset_asset_binding(value) for value in payload["asset_bindings"]]
            with self._database.read() as connection:
                assets = connection.execute(text("SELECT asset_version_ref FROM rg_dataset_version_assets WHERE dataset_version_ref = :ref"), {"ref": mapping[key]}).scalars().all()
            if sorted(assets) != sorted(binding.version_ref for binding in bindings):
                raise OwnerConflict("dataset_asset_reference_invalid")
            from meta_research.resource_selections import verify_resource_selections
            verify_resource_selections(self._asset_verifier, payload["selections"],
                                       asset_bindings=payload["asset_bindings"])
        elif operation == "reference":
            if self.query_dataset_version(payload["dataset_version_ref"]) is None or self.query_question_history_by_ref(payload["question_ref"]) is None:
                raise OwnerConflict("dataset_reference_invalid")
            self._verify_dataset_research_scope(payload["question_ref"], payload["research_ref"])
        elif operation == "derive":
            if (payload["source_dataset_version_ref"] == payload["derived_dataset_version_ref"]
                    or any(self.query_dataset_version(payload[field]) is None for field in
                           ("source_dataset_version_ref", "derived_dataset_version_ref"))):
                raise OwnerConflict("dataset_derivation_invalid")
            self._verify_dataset_research_scope(payload["question_ref"], payload["research_ref"])
        result = {"schema_ref": schema, key: mapping[key], **payload, "payload_hash": row.payload_hash,
                  "accepted_at": row.accepted_at,
                  "receipt": _receipt(schema, mapping[key], row.payload_hash, row.receipt_ref, row.accepted_at),
                  "one_line": _dataset_one_line(operation, payload, mapping[key])}
        if operation in {"register", "register_version"} and "origin_quest_ref" not in result:
            result["origin_quest_ref"] = mapping["origin_quest_ref"]
        if operation == "register_version":
            from meta_research.resource_selections import selection_readers
            result.update(selection_readers(payload, mapping[key]))
        return result

    def query_dataset_asset_references(self, asset_version_ref):
        with self._database.read_snapshot() as connection:
            refs = connection.execute(text("SELECT dataset_version_ref FROM rg_dataset_version_assets WHERE asset_version_ref = :ref ORDER BY dataset_version_ref"),
                                      {"ref": asset_version_ref}).scalars().all()
            for ref in refs:
                if self.query_dataset_version(ref) is None:
                    raise OwnerConflict("dataset_asset_reference_invalid")
        return tuple(f"dataset-version:{ref}" for ref in refs)


def _dataset_one_line(operation: str, payload: dict, ref: str) -> str:
    if operation == "register":
        return compact_one_line(payload.get("name"), payload.get("semantic_key"), payload.get("meaning"), max_chars=200) or ref
    if operation == "register_version":
        return compact_one_line(payload.get("version_label"), payload.get("meaning"), max_chars=200) or ref
    if operation == "reference":
        return compact_one_line(
            f"ref:{payload.get('dataset_version_ref')}",
            payload.get("purpose") or payload.get("notes") or f"question:{payload.get('question_ref')}",
            max_chars=200,
        ) or ref
    return compact_one_line(
        f"{payload.get('source_dataset_version_ref')} -> {payload.get('derived_dataset_version_ref')}",
        payload.get("processing"),
        max_chars=200,
    ) or ref


def _receipt_hash(schema, ref, payload_hash, receipt_ref, accepted_at):
    return canonical_hash({"schema_ref": schema, "subject_ref": ref, "payload_hash": payload_hash,
                           "receipt_ref": receipt_ref, "accepted_at": accepted_at})


def _receipt(schema, ref, payload_hash, receipt_ref, accepted_at):
    return AcceptanceReceipt(issuer="research_graph", kind=schema.split("/")[1].replace("-", "_") + "_acceptance",
        receipt_ref=receipt_ref, subject_ref=ref,
        payload_hash=_receipt_hash(schema, ref, payload_hash, receipt_ref, accepted_at)).as_public_dict()
