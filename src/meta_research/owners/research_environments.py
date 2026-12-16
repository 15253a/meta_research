"""Reusable resource descriptions in RG; digital content remains in RM.

An environment_ref names an immutable index snapshot, not a frozen device or
service. A semantic_key can group successive descriptions of the same resource.
"""
from __future__ import annotations

import json
import time
from typing import Protocol

from sqlalchemy import text

from meta_research.dataset_contract import dataset_asset_binding, dataset_metadata, dataset_text
from meta_research.owners.common import AcceptanceReceipt, OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research.rg_semantic_search import compact_one_line, extract_semantic_fields, parse_query, safe_json_dict, score_semantic_fields


_FACTS = {
    "register": ("rg_environments", "environment_ref", ("semantic_key", "origin_quest_ref")),
    "reference": ("rg_environment_references", "environment_reference_ref", ("environment_ref", "question_ref")),
}


def _validate(validator, *args, **kwargs):
    # The accepted digital binding and JSON contracts are shared with Dataset.
    try:
        return validator(*args, **kwargs)
    except OwnerConflict as error:
        raise OwnerConflict(error.code.replace("dataset_", "environment_", 1)) from error


def _receipt(operation, ref, payload_hash, receipt_ref, accepted_at):
    return AcceptanceReceipt(issuer="research_graph", kind="environment_" + operation + "_acceptance",
        receipt_ref=receipt_ref, subject_ref=ref,
        payload_hash=canonical_hash({"operation": operation, "subject_ref": ref,
            "payload_hash": payload_hash, "receipt_ref": receipt_ref, "accepted_at": accepted_at})).as_public_dict()


class ResearchEnvironmentOwnerInterface(Protocol):
    def register_environment(self, **values) -> dict[str, object]: ...
    def reference_environment(self, **values) -> dict[str, object]: ...
    def query_environment(self, environment_ref: str, *, quest_ref=None) -> dict[str, object] | None: ...
    def query_environment_reference(self, environment_reference_ref: str, *, quest_ref=None) -> dict[str, object] | None: ...
    def query_environments(self, **values) -> dict[str, object]: ...
    def reconcile_environment_operation(self, *, operation, idempotency_key) -> dict[str, object] | None: ...
    def query_environment_asset_references(self, asset_version_ref: str) -> tuple[str, ...]: ...
    def verify_environment_quest_scope(self, environment_ref: str, *, quest_ref: str) -> None: ...


class ResearchEnvironmentOwnerMixin:
    def register_environment(self, *, semantic_key, name, meaning, source, selections=(),
                             metadata=None, notes="", source_environment_ref=None, quest_ref=None,
                             idempotency_key, effect_scope=None):
        payload = {field: _validate(dataset_text, value, field, optional=field == "notes")
            for field, value in (("semantic_key", semantic_key), ("name", name),
                                 ("meaning", meaning), ("source", source), ("notes", notes))}
        from meta_research.resource_selections import resource_selections
        selected, bindings = resource_selections(selections)
        payload["selections"] = [item.as_dict() for item in selected]
        payload.update(asset_bindings=[item.as_dict() for item in sorted(bindings, key=lambda item: item.version_ref)],
                       metadata=_validate(dataset_metadata, metadata), origin_quest_ref=quest_ref,
                       source_environment_ref=source_environment_ref)
        if quest_ref is not None:
            _validate(dataset_text, quest_ref, "quest_ref")
        if source_environment_ref is not None:
            _validate(dataset_text, source_environment_ref, "source_environment_ref")
        def verify_new():
            from meta_research.resource_selections import verify_resource_selections
            verify_resource_selections(self._asset_verifier, payload["selections"],
                                       asset_bindings=payload["asset_bindings"], current=True)

        return self._accept_environment_fact("register", payload, idempotency_key,
                                             effect_scope=effect_scope, verify_new=verify_new)

    def reference_environment(self, *, environment_ref, question_ref, purpose="", research_ref=None,
                              notes="", idempotency_key, effect_scope=None):
        payload = {field: _validate(dataset_text, value, field, optional=field in {"purpose", "notes"})
            for field, value in (("environment_ref", environment_ref), ("question_ref", question_ref),
                                 ("purpose", purpose), ("notes", notes))}
        payload["research_ref"] = research_ref
        return self._accept_environment_fact("reference", payload, idempotency_key, effect_scope=effect_scope)

    def _verify_environment_sources(self, operation, payload):
        if operation == "register":
            quest_ref = payload["origin_quest_ref"]
            if quest_ref is not None:
                with self._database.read() as connection:
                    exists = connection.execute(text("SELECT 1 FROM rg_quests WHERE quest_ref=:ref"),
                                                {"ref": quest_ref}).first()
                if exists is None:
                    raise OwnerConflict("environment_quest_not_found")
                for binding in payload["asset_bindings"]:
                    self.verify_asset_quest_scope(binding["version_ref"], quest_ref=quest_ref)
            source_ref = payload["source_environment_ref"]
            if source_ref is not None and self.query_environment(source_ref, quest_ref=quest_ref) is None:
                raise OwnerConflict("environment_source_not_found")
        else:
            question = self.query_question_history_by_ref(payload["question_ref"])
            if question is None:
                raise OwnerConflict("environment_question_not_found")
            environment = self.query_environment(payload["environment_ref"])
            if environment is None:
                raise OwnerConflict("environment_not_found")
            # Origin records provenance, not an exclusive resource owner. An
            # exact snapshot may be adopted by another Quest, but its digital
            # bindings must already have independent accepted source facts there.
            for binding in environment["asset_bindings"]:
                self.verify_asset_quest_scope(binding["version_ref"], quest_ref=question.quest_ref)
            if payload["research_ref"] is not None:
                self.verify_dataset_research_ref_scope(payload["research_ref"], quest_ref=question.quest_ref)

    def verify_environment_quest_scope(self, environment_ref, *, quest_ref):
        record = self.query_environment(environment_ref)
        if record is None:
            raise OwnerConflict("environment_quest_scope_invalid")
        for binding in record["asset_bindings"]:
            self.verify_asset_quest_scope(binding["version_ref"], quest_ref=quest_ref)

    def _accept_environment_fact(self, operation, payload, idempotency_key, *, effect_scope=None, verify_new=None):
        _validate(dataset_text, idempotency_key, "idempotency_key")
        if len(idempotency_key) > 128:
            raise OwnerConflict("environment_idempotency_key_invalid")
        table, key, indexed = _FACTS[operation]
        digest = canonical_hash(payload)
        with self._database.fenced_write() as connection:
            if effect_scope is not None:
                if not callable(effect_scope):
                    raise OwnerConflict("environment_effect_scope_invalid")
                effect_scope()
            self._verify_environment_sources(operation, payload)
            command = connection.execute(text("SELECT * FROM rg_environment_commands WHERE idempotency_key=:key"),
                                         {"key": idempotency_key}).first()
            if command is not None:
                if command.operation != operation or command.request_hash != digest:
                    raise OwnerConflict("environment_idempotency_conflict")
                result = self._query_environment_fact(operation, command.result_ref)
                if result is None or result["payload_hash"] != digest:
                    raise OwnerConflict("environment_command_invalid")
                return result
            row = connection.execute(text(f"SELECT * FROM {table} WHERE payload_hash=:hash"), {"hash": digest}).first()
            if row is None:
                if verify_new is not None:
                    verify_new()
                ref, now, receipt_ref = new_ref(key.removesuffix("_ref")), time.time(), new_ref("rg_environment_receipt")
                receipt = _receipt(operation, ref, digest, receipt_ref, now)
                values = {key: ref, "payload_json": canonical_json(payload), "payload_hash": digest,
                          "receipt_ref": receipt_ref, "receipt_hash": receipt["payload_hash"], "accepted_at": now,
                          **{field: payload[field] for field in indexed}}
                connection.execute(text(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(':' + field for field in values)})"), values)
                if operation == "register":
                    for binding in payload["asset_bindings"]:
                        connection.execute(text("INSERT INTO rg_environment_assets (environment_ref,asset_version_ref) VALUES (:ref,:asset)"),
                                           {"ref": ref, "asset": binding["version_ref"]})
                    from meta_research.resource_selections import index_resource_selections
                    index_resource_selections(connection, "environment", ref, payload["selections"])
                connection.execute(text("UPDATE research_graph_state SET revision=revision+1 WHERE singleton='owner'"))
                self._feed.record(connection, f"research_graph.environment_{operation}_accepted", {key: ref, "payload_hash": digest})
                result = {key: ref, **payload, "schema_ref": f"meta-research/environment-{operation}/v2",
                          "payload_hash": digest, "receipt": receipt, "accepted_at": now,
                          "one_line": _environment_one_line(operation, payload, ref)}
                if operation == "register":
                    from meta_research.resource_selections import selection_readers
                    result.update(selection_readers(payload, ref))
            else:
                result = self._environment_record(operation, row)
                ref = result[key]
            connection.execute(text("INSERT INTO rg_environment_commands (idempotency_key,operation,request_hash,result_ref,recorded_at) "
                                    "VALUES (:key,:op,:hash,:ref,:now)"),
                               {"key": idempotency_key, "op": operation, "hash": digest, "ref": ref, "now": time.time()})
        return result

    @staticmethod
    def _environment_scope_clause(operation):
        if operation == "reference":
            return "EXISTS (SELECT 1 FROM rg_question_lifecycle q WHERE q.question_ref=rg_environment_references.question_ref AND q.quest_ref=:quest)"
        return ("(origin_quest_ref=:quest OR EXISTS (SELECT 1 FROM rg_environment_references r "
                "JOIN rg_question_lifecycle q ON q.question_ref=r.question_ref "
                "WHERE r.environment_ref=rg_environments.environment_ref AND q.quest_ref=:quest))")

    def _query_environment_fact(self, operation, ref, *, quest_ref=None):
        _validate(dataset_text, ref, "ref")
        table, key, _ = _FACTS[operation]
        clause = " AND " + self._environment_scope_clause(operation) if quest_ref is not None else ""
        with self._database.read_snapshot() as connection:
            row = connection.execute(text(f"SELECT * FROM {table} WHERE {key}=:ref{clause}"),
                                     {"ref": ref, "quest": quest_ref}).first()
            if row is None:
                return None
            result = self._environment_record(operation, row)
            if operation == "register" and quest_ref is not None:
                self._verify_environment_visibility(result, quest_ref=quest_ref)
            return result

    def _verify_environment_visibility(self, environment, *, quest_ref):
        if environment["origin_quest_ref"] == quest_ref:
            return
        # The SQL index only finds a candidate. Verify the accepting reference
        # before letting it make another Quest's resource visible to a reader.
        with self._database.read() as connection:
            row = connection.execute(text("SELECT r.* FROM rg_environment_references r "
                "JOIN rg_question_lifecycle q ON q.question_ref=r.question_ref "
                "WHERE r.environment_ref=:ref AND q.quest_ref=:quest "
                "ORDER BY r.accepted_at,r.environment_reference_ref LIMIT 1"),
                {"ref": environment["environment_ref"], "quest": quest_ref}).first()
        if row is None:
            raise OwnerConflict("environment_quest_scope_invalid")
        self._environment_record("reference", row)

    def _environment_record(self, operation, row):
        _, key, indexed = _FACTS[operation]
        ref = row._mapping[key]
        receipt = _receipt(operation, ref, row.payload_hash, row.receipt_ref, row.accepted_at)
        try:
            payload = json.loads(row.payload_json)
            if (not isinstance(payload, dict) or canonical_hash(payload) != row.payload_hash
                    or receipt["payload_hash"] != row.receipt_hash
                    or any(payload[field] != row._mapping[field] for field in indexed)
                    or (operation == "register" and not isinstance(payload["selections"], list))):
                raise ValueError
        except (ValueError, TypeError, KeyError) as error:
            raise OwnerConflict("environment_receipt_invalid") from error
        if operation == "register":
            bindings = [_validate(dataset_asset_binding, item) for item in payload["asset_bindings"]]
            with self._database.read() as connection:
                assets = connection.execute(text("SELECT asset_version_ref FROM rg_environment_assets WHERE environment_ref=:ref"),
                                            {"ref": ref}).scalars().all()
            if sorted(assets) != sorted(item.version_ref for item in bindings):
                raise OwnerConflict("environment_asset_reference_invalid")
            from meta_research.resource_selections import verify_resource_selections
            verify_resource_selections(self._asset_verifier, payload["selections"],
                                       asset_bindings=payload["asset_bindings"])
        else:
            self._verify_environment_sources(operation, payload)
        result = {key: ref, **payload, "schema_ref": f"meta-research/environment-{operation}/v2",
                  "payload_hash": row.payload_hash, "receipt": receipt, "accepted_at": row.accepted_at,
                  "one_line": _environment_one_line(operation, payload, ref)}
        if operation == "register":
            from meta_research.resource_selections import selection_readers
            result.update(selection_readers(payload, ref))
        return result

    def resolve_resource_selection(self, selection_ref, *, quest_ref):
        """Resolve a logical input only from a verified resource visible to this Quest."""
        from meta_research.content_selection import ContentSelection
        from meta_research.resource_selections import content_selection_ref
        if not isinstance(selection_ref, str) or not selection_ref.startswith("content_selection_"):
            return None
        with self._database.read_snapshot() as connection:
            matches = connection.execute(text("SELECT resource_kind, resource_ref FROM rg_resource_selections "
                "WHERE selection_ref=:ref ORDER BY resource_kind, resource_ref"), {"ref": selection_ref}).all()
            readers = {"environment": self.query_environment, "dataset_version": self.query_dataset_version}
            resolved: ContentSelection | None = None
            for match in matches:
                record = readers[match.resource_kind](match.resource_ref, quest_ref=quest_ref)
                if record is None:
                    continue
                matched_in_record = False
                for value in record["selections"]:
                    if content_selection_ref(value) == selection_ref:
                        selection = ContentSelection.from_dict(value)
                        self.verify_asset_quest_scope(selection.asset_binding.version_ref, quest_ref=quest_ref)
                        if resolved is not None and resolved != selection:
                            raise OwnerConflict("resource_selection_ambiguous")
                        resolved = selection
                        matched_in_record = True
                if not matched_in_record:
                    raise OwnerConflict("resource_selection_index_invalid")
            if resolved is not None:
                return resolved
        return None

    def query_environment(self, environment_ref, *, quest_ref=None):
        return self._query_environment_fact("register", environment_ref, quest_ref=quest_ref)

    def query_environment_reference(self, environment_reference_ref, *, quest_ref=None):
        return self._query_environment_fact("reference", environment_reference_ref, quest_ref=quest_ref)

    def query_environments(self, *, query="", environment_ref=None, question_ref=None, semantic_key=None,
                           offset=0, limit=20, quest_ref=None, query_revision=None):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 25:
            raise OwnerConflict("environment_page_invalid")
        _validate(dataset_text, query, "query", optional=True)
        filters = {field: value for field, value in (("environment_ref", environment_ref),
                    ("question_ref", question_ref), ("semantic_key", semantic_key)) if value is not None}
        non_question_filters = {k: v for k, v in filters.items() if k != "question_ref"}
        if len(filters) > 1 or (query and non_question_filters):
            raise OwnerConflict("environment_page_filter_invalid", {
                "message": "Use query (optionally with question_ref) or one of environment_ref, question_ref, semantic_key.",
                "correction": "Keep one filter (query may combine with question_ref) and remove the conflicting fields."})
        parsed = parse_query(query)
        operation = "reference" if environment_ref is not None or question_ref is not None else "register"
        table, key, _ = _FACTS[operation]
        clauses, params = [], {"limit": limit, "offset": offset, "quest": quest_ref}
        for field, value in filters.items():
            _validate(dataset_text, value, field)
            clauses.append(f"{field}=:filter")
            params["filter"] = value
        if quest_ref is not None:
            clauses.append(self._environment_scope_clause(operation))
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
                revision = bind_page({"entry":"environments","quest_ref":quest_ref,"query":query,
                    "filters":filters},[list(row) for row in identities],offset=offset,query_revision=query_revision)
                total = len(identities)
                rows = connection.execute(text(f"SELECT * FROM {table}{where} ORDER BY accepted_at,{key} LIMIT :limit OFFSET :offset"), params).all()
                items = [self._environment_record(operation, row) for row in rows]
            else:
                all_rows = connection.execute(text(f"SELECT * FROM {table}{where} ORDER BY accepted_at,{key}"), params).all()
                revision_identities = [[row._mapping[key], row.payload_hash] for row in all_rows]
                env_map = {}
                if operation == "reference" and all_rows:
                    env_refs = sorted({str(row.environment_ref) for row in all_rows})
                    env_rows = connection.execute(
                        text(
                            "SELECT environment_ref, payload_json, payload_hash "
                            "FROM rg_environments "
                            "WHERE environment_ref IN (SELECT value FROM json_each(:refs)) "
                            "ORDER BY environment_ref"
                        ),
                        {"refs": canonical_json(env_refs)},
                    ).all()
                    env_map = {str(erow.environment_ref): erow for erow in env_rows}
                scored = []
                for row in all_rows:
                    ref_id = str(row._mapping[key])
                    fields = extract_semantic_fields(safe_json_dict(row.payload_json), allow_hex64=parsed.allow_hex64)
                    fields.append((key, ref_id, 1))
                    if operation == "reference":
                        erow = env_map.get(str(row.environment_ref))
                        if erow is not None:
                            revision_identities.append([str(erow.environment_ref), str(erow.payload_hash)])
                            fields.extend(extract_semantic_fields(safe_json_dict(erow.payload_json), allow_hex64=parsed.allow_hex64))
                    match = score_semantic_fields(parsed, fields)
                    if match is not None:
                        scored.append((match.sort_key, ref_id, row))
                dedup_identities = [list(pair) for pair in sorted({(str(a), str(b)) for a, b in revision_identities})]
                revision = bind_page({"entry":"environments","quest_ref":quest_ref,"query":query,
                    "filters":filters}, dedup_identities, offset=offset, query_revision=query_revision)
                # Time-neutral relevance ranking: score DESC, deterministic stable ref ASC
                scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
                total = len(scored)
                items = [self._environment_record(operation, entry[2]) for entry in scored[offset:offset + limit]]
            if operation == "register" and quest_ref is not None:
                for item in items:
                    self._verify_environment_visibility(item, quest_ref=quest_ref)
        kind_name = "Environment" if operation == "register" else "EnvironmentReference"
        headed = []
        for item in items:
            ref_id = str(item[key])
            label = str(item.get("name") or item.get("environment_ref") or ref_id)
            sel_readers = item.get("selection_readers")
            if isinstance(sel_readers, list) and sel_readers:
                reader = with_reader_quest(sel_readers[0]["reader"])
            else:
                reader = canonical_reader("research_graph.environments.read", {key: ref_id})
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

    def reconcile_environment_operation(self, *, operation, idempotency_key):
        if operation not in _FACTS:
            raise OwnerConflict("environment_operation_invalid")
        _validate(dataset_text, idempotency_key, "idempotency_key")
        with self._database.read() as connection:
            command = connection.execute(text("SELECT * FROM rg_environment_commands WHERE idempotency_key=:key"),
                                         {"key": idempotency_key}).first()
        if command is None:
            return None
        if command.operation != operation:
            raise OwnerConflict("environment_idempotency_conflict")
        result = self._query_environment_fact(operation, command.result_ref)
        if result is None or result["payload_hash"] != command.request_hash:
            raise OwnerConflict("environment_command_invalid")
        return result

    def query_environment_asset_references(self, asset_version_ref):
        with self._database.read_snapshot() as connection:
            refs = connection.execute(text("SELECT environment_ref FROM rg_environment_assets WHERE asset_version_ref=:ref ORDER BY environment_ref"),
                                      {"ref": asset_version_ref}).scalars().all()
            for ref in refs:
                if self.query_environment(ref) is None:
                    raise OwnerConflict("environment_asset_reference_invalid")
        return tuple(f"environment:{ref}" for ref in refs)


def _environment_one_line(operation: str, payload: dict, ref: str) -> str:
    if operation == "register":
        return compact_one_line(
            payload.get("name"),
            payload.get("semantic_key"),
            payload.get("source"),
            payload.get("meaning"),
            max_chars=200,
        ) or ref
    return compact_one_line(
        f"ref:{payload.get('environment_ref')}",
        payload.get("purpose") or payload.get("notes") or f"question:{payload.get('question_ref')}",
        max_chars=200,
    ) or ref
