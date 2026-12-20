"""Stable method names and versions, independent of Target execution bindings.

Legacy byte-addressed Baselines stay immutable and remain explicitly selectable.
New method versions use an agent-selected name/version; their content hash checks
consistency and is only a discovery hint between independently named methods.
"""
from __future__ import annotations

import json

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research.research_pagination import (
    bind_page,
    canonical_reader,
    page_envelope,
    summary_head,
)
from meta_research.rg_semantic_search import (
    compact_one_line,
    extract_semantic_fields,
    extract_snippet,
    parse_query,
    score_from_term_hits,
    score_semantic_fields,
    summarize_structured_dict,
    term_hits_for_fields,
)

METHOD_SCHEMA = "meta-research/baseline-method-version/v1"
_IDENTITY_KEYS = {"baseline_ref", "method_key", "method_version", "method_contract"}
_ENVELOPE_KEYS = _IDENTITY_KEYS | {"schema_ref", "run_bindings", "notes", "research_note_ref"}

# Domain corrections only: integrity, receipt and execution-scope faults must
# continue to fail closed instead of becoming a revisable research proposal.
BASELINE_METHOD_REJECTION_FEEDBACK = {
    "baseline_method_identity_required": "Select an existing baseline_ref, or declare method_key, method_version and a nonempty method_contract. An unseen free-form contract cannot register a new method.",
    "baseline_method_envelope_invalid": "Keep stable semantics inside method_contract; place execution bindings and research notes in their separate fields. Select a baseline_ref or provide a complete named method version.",
    "baseline_reference_invalid": "Supply one exact nonempty baseline_ref from research_graph.baselines.page/read.",
    "baseline_reference_not_found": "The selected baseline_ref does not exist. Search research_graph.baselines.page/read and explicitly select a registered method, or register a named method version.",
    "baseline_method_key_required": "A new method requires a stable, nonempty method_key together with method_version and method_contract.",
    "baseline_method_version_required": "Declare a nonempty method_version for the named method, or select its existing baseline_ref.",
    "baseline_method_contract_required": "Declare a nonempty method_contract containing the stable method meaning and input/output semantics, or select an existing baseline_ref.",
    "baseline_method_version_conflict": "The selected baseline_ref does not match the supplied method name and version. Read the exact registered method and correct the selection.",
    "baseline_method_version_content_conflict": "The named method version already has different immutable semantics. Reuse its exact contract or explicitly declare a new method version when the input/output meaning changes.",
}


def _ref(value, code, *, path=None):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value) > 1024 or any(char in value for char in ("\x00", "\r", "\n"))):
        raise OwnerConflict(code, {"path": path} if path else None)
    return value


def _method_envelope(forward, *, allow_extra_keys: bool = False):
    # Historical free-form contracts already used method_key without an explicit
    # version envelope. Preserve that original byte-addressed meaning on replay.
    if not {"baseline_ref", "method_version", "method_contract"}.intersection(forward):
        return None
    extra = sorted(set(forward) - _ENVELOPE_KEYS)
    if extra and not allow_extra_keys:
        raise OwnerConflict(
            "baseline_method_envelope_invalid",
            {"path": f"baseline_forward_contract.{extra[0]}", "unexpected_keys": extra},
        )
    if "baseline_ref" in forward:
        _ref(forward["baseline_ref"], "baseline_reference_invalid", path="baseline_forward_contract.baseline_ref")
    named = "method_key" in forward or "method_version" in forward
    if named:
        _ref(forward.get("method_key"), "baseline_method_key_required", path="baseline_forward_contract.method_key")
        _ref(forward.get("method_version"), "baseline_method_version_required", path="baseline_forward_contract.method_version")
    if "baseline_ref" not in forward and not named:
        raise OwnerConflict(
            "baseline_method_identity_required",
            {"path": "baseline_forward_contract", "missing_keys": ["baseline_ref", "method_key", "method_version"]},
        )
    if "method_contract" in forward:
        if not isinstance(forward["method_contract"], dict) or not forward["method_contract"]:
            raise OwnerConflict(
                "baseline_method_contract_required",
                {"path": "baseline_forward_contract.method_contract"},
            )
    elif "baseline_ref" not in forward and not named:
        raise OwnerConflict(
            "baseline_method_contract_required",
            {"path": "baseline_forward_contract.method_contract"},
        )
    return forward


def _stored_method(forward):
    return {
        "schema_ref": METHOD_SCHEMA,
        "method_key": forward["method_key"],
        "method_version": forward["method_version"],
        "method_contract": forward["method_contract"],
    }


def verify_baseline_method_identity(forward, baseline_row, method_row=None, *, draft: bool = False):
    """Verify immutable native bytes and the selected identity independently."""
    if baseline_row is None:
        raise OwnerConflict(
            "baseline_reference_not_found",
            {"path": "baseline_forward_contract.baseline_ref", "baseline_ref": forward.get("baseline_ref")},
        )
    try:
        stored = json.loads(baseline_row.forward_contract_json)
    except (ValueError, TypeError) as error:
        raise OwnerConflict("target_measurement_native_identity_integrity_invalid") from error
    if (not isinstance(stored, dict) or not stored
            or baseline_row.forward_contract_json != canonical_json(stored)
            or baseline_row.forward_contract_hash != canonical_hash(stored)):
        raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
    if method_row is not None:
        try:
            semantic = json.loads(method_row.method_contract_json)
        except (ValueError, TypeError) as error:
            raise OwnerConflict("baseline_method_version_integrity_invalid") from error
        expected = _stored_method({"method_key": method_row.method_key,
            "method_version": method_row.method_version, "method_contract": semantic})
        if (not isinstance(semantic, dict) or not semantic
                or method_row.baseline_ref != baseline_row.baseline_ref
                or method_row.method_contract_json != canonical_json(semantic)
                or method_row.method_contract_hash != canonical_hash(semantic)
                or canonical_json(stored) != canonical_json(expected)):
            raise OwnerConflict("baseline_method_version_integrity_invalid")
    elif isinstance(stored, dict) and stored.get("schema_ref") == METHOD_SCHEMA:
        raise OwnerConflict("baseline_method_version_integrity_invalid")
    if method_row is None and canonical_json(forward) == canonical_json(stored):
        return
    envelope = _method_envelope(forward, allow_extra_keys=draft)
    if envelope is None:
        # The exact original contract remains authoritative for historical rows.
        if canonical_json(stored) != canonical_json(forward):
            raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
        return
    if "baseline_ref" in forward and forward["baseline_ref"] != baseline_row.baseline_ref:
        raise OwnerConflict(
            "baseline_reference_invalid",
            {"path": "baseline_forward_contract.baseline_ref"},
        )
    if "method_key" in forward and (method_row is None
            or forward["method_key"] != method_row.method_key
            or forward["method_version"] != method_row.method_version):
        raise OwnerConflict(
            "baseline_method_version_conflict",
            {"path": "baseline_forward_contract.method_version"},
        )
    if "method_contract" in forward and not draft:
        semantic = stored if method_row is None else json.loads(method_row.method_contract_json)
        submitted_contract = forward["method_contract"]
        if canonical_json(semantic) != canonical_json(submitted_contract):
            diff_keys = sorted(
                (set(semantic) ^ set(submitted_contract))
                | {
                    key
                    for key in set(semantic) & set(submitted_contract)
                    if canonical_json(semantic[key]) != canonical_json(submitted_contract[key])
                }
            )
            first_path = (
                f"baseline_forward_contract.method_contract.{diff_keys[0]}"
                if diff_keys
                else "baseline_forward_contract.method_contract"
            )
            raise OwnerConflict(
                "baseline_method_version_content_conflict",
                {"path": first_path, "diff_keys": diff_keys},
            )


def normalize_baseline_declaration(
    raw: object,
    *,
    target_label: str | None = None,
    target_ref: str | None = None,
    run_key: str | None = None,
    field_path: str = "baseline",
) -> dict[str, object]:
    """Normalize r9 Baseline declaration into internal method envelope (no schema change).

    Accepted forms:
      - ``None``: lightweight Target-scoped anchor ``(target_label, run_key)`` scoped by ``target_ref``
      - ``"baseline_..."`` or ``{"baseline_ref": "baseline_..."}``
      - ``{"key": str, "version": str = "v1", "description": str}`` (new or reuse)
      - ``{"key": str, "version": str = "v1"}`` (reuse existing)
    """
    if raw is None:
        if not target_label or not run_key:
            raise OwnerConflict(
                "baseline_method_identity_required",
                {"path": field_path, "missing_keys": ["baseline_ref", "key"]},
            )
        anchor_key = f"target-anchor:{target_label}:{run_key}"
        return {
            "method_key": anchor_key,
            "method_version": target_ref or "v1",
            "method_contract": {
                "description": f"Target-scoped baseline anchor for {target_label}/{run_key}",
            },
        }
    if isinstance(raw, str):
        ref_val = _ref(raw, "baseline_reference_invalid", path=field_path)
        return {"baseline_ref": ref_val}
    if not isinstance(raw, dict) or not raw:
        raise OwnerConflict(
            "baseline_method_envelope_invalid",
            {"path": field_path},
        )
    allowed_keys = {"baseline_ref", "key", "version", "description"}
    extra = sorted(set(raw) - allowed_keys)
    if extra:
        raise OwnerConflict(
            "baseline_method_envelope_invalid",
            {"path": f"{field_path}.{extra[0]}", "unexpected_keys": extra},
        )
    if "baseline_ref" in raw:
        if set(raw) != {"baseline_ref"}:
            raise OwnerConflict(
                "baseline_method_envelope_invalid",
                {"path": field_path},
            )
        return {"baseline_ref": _ref(raw["baseline_ref"], "baseline_reference_invalid", path=f"{field_path}.baseline_ref")}
    method_key = _ref(raw.get("key"), "baseline_method_key_required", path=f"{field_path}.key")
    raw_version = raw.get("version", "v1")
    if raw_version is None:
        raw_version = "v1"
    method_version = _ref(raw_version, "baseline_method_version_required", path=f"{field_path}.version")
    envelope: dict[str, object] = {
        "method_key": method_key,
        "method_version": method_version,
    }
    if "description" in raw and raw["description"] is not None:
        desc = raw["description"]
        if (
            not isinstance(desc, str)
            or not desc.strip()
            or "\x00" in desc
            or len(desc) > 4000
        ):
            raise OwnerConflict(
                "baseline_method_contract_required",
                {"path": f"{field_path}.description"},
            )
        envelope["method_contract"] = {"description": desc.strip()}
    return envelope


def resolve_baseline_method_identity(connection, *, forward, quest_ref, accepted_at, draft: bool = False):
    """Register or select a Baseline inside the caller's RG transaction."""
    exact = connection.execute(text(
        "SELECT * FROM rg_experiment_baselines "
        "WHERE forward_contract_hash = :hash AND quest_ref = :quest_ref"),
        {"hash": canonical_hash(forward), "quest_ref": quest_ref}).first()
    if exact is not None:
        method = connection.execute(text(
            "SELECT * FROM rg_baseline_method_versions WHERE baseline_ref = :ref"),
            {"ref": exact.baseline_ref}).first()
        verify_baseline_method_identity(forward, exact, method, draft=draft)
        return exact.baseline_ref, False
    envelope = _method_envelope(forward, allow_extra_keys=draft)
    if envelope is None:
        # Only an already registered, byte-identical historical contract may use
        # legacy identity. Every new method must declare its identity explicitly.
        raise OwnerConflict(
            "baseline_method_identity_required",
            {
                "path": "baseline",
                "missing_keys": ["baseline_ref", "key", "version", "description"],
            },
        )
    method_row = None
    if "baseline_ref" in envelope:
        baseline_row = connection.execute(text(
            "SELECT * FROM rg_experiment_baselines "
            "WHERE baseline_ref = :ref AND quest_ref = :quest_ref"),
            {"ref": envelope["baseline_ref"], "quest_ref": quest_ref}).first()
        method_row = None if baseline_row is None else connection.execute(text(
            "SELECT * FROM rg_baseline_method_versions WHERE baseline_ref = :ref"),
            {"ref": envelope["baseline_ref"]}).first()
        verify_baseline_method_identity(forward, baseline_row, method_row, draft=draft)
        return baseline_row.baseline_ref, False
    method_row = connection.execute(text(
        "SELECT * FROM rg_baseline_method_versions WHERE method_key = :method_key "
        "AND method_version = :method_version"), envelope).first()
    if method_row is not None:
        baseline_row = connection.execute(text(
            "SELECT * FROM rg_experiment_baselines "
            "WHERE baseline_ref = :ref AND quest_ref = :quest_ref"),
            {"ref": method_row.baseline_ref, "quest_ref": quest_ref}).first()
        if baseline_row is not None:
            verify_baseline_method_identity(forward, baseline_row, method_row, draft=draft)
            return baseline_row.baseline_ref, False
        raise OwnerConflict(
            "baseline_reference_not_found",
            {"path": "baseline.key"},
        )
    if "method_contract" not in envelope:
        raise OwnerConflict(
            "baseline_method_contract_required",
            {"path": "baseline.description"},
        )
    stored = _stored_method(envelope)
    digest = canonical_hash(stored)
    existing = connection.execute(text(
        "SELECT * FROM rg_experiment_baselines "
        "WHERE forward_contract_hash = :hash AND quest_ref = :quest_ref"),
        {"hash": digest, "quest_ref": quest_ref}).first()
    if existing is not None:
        verify_baseline_method_identity(forward, existing, method_row, draft=draft)
        return existing.baseline_ref, False
    baseline_ref = new_ref("baseline")
    connection.execute(text(
        "INSERT INTO rg_experiment_baselines (baseline_ref, quest_ref, forward_contract_json, "
        "forward_contract_hash, accepted_at) VALUES (:ref, :quest, :document, :hash, :at)"),
        {"ref": baseline_ref, "quest": quest_ref, "document": canonical_json(stored), "hash": digest, "at": accepted_at})
    semantic = envelope["method_contract"]
    connection.execute(text(
        "INSERT INTO rg_baseline_method_versions (method_key, method_version, baseline_ref, "
        "method_contract_json, method_contract_hash, accepted_at) VALUES "
        "(:key, :version, :ref, :document, :hash, :at)"),
        {"key": envelope["method_key"], "version": envelope["method_version"], "ref": baseline_ref,
         "document": canonical_json(semantic), "hash": canonical_hash(semantic), "at": accepted_at})
    return baseline_ref, True


class BaselineIdentityQueries:
    """Read-only discovery; selected refs still undergo graph admission checks."""

    def query_baseline(self, baseline_ref, *, quest_ref=None):
        _ref(baseline_ref, "baseline_reference_invalid")
        with self._database.read_snapshot() as connection:
            row = connection.execute(text("SELECT * FROM rg_experiment_baselines WHERE baseline_ref = :ref"),
                {"ref": baseline_ref}).first()
            if row is None or (quest_ref is not None and row.quest_ref != quest_ref):
                return None
            method = connection.execute(text("SELECT * FROM rg_baseline_method_versions WHERE baseline_ref = :ref"),
                {"ref": baseline_ref}).first()
        verify_baseline_method_identity({"baseline_ref": baseline_ref}, row, method)
        contract = json.loads(row.forward_contract_json if method is None else method.method_contract_json)
        description = (
            contract.get("description")
            if isinstance(contract, dict) and isinstance(contract.get("description"), str)
            else None
        )
        return {
            "baseline_ref": baseline_ref,
            "method_key": contract.get("method_key") if method is None else method.method_key,
            **({"description": description} if description is not None else {}),
            "method_version": None if method is None else method.method_version,
            "method_contract": contract,
            "method_contract_hash": row.forward_contract_hash if method is None else method.method_contract_hash,
            "identity_kind": "legacy_exact_contract" if method is None else "explicit_method_version",
            "selection": {"baseline_ref": baseline_ref},
        }

    def query_baseline_relations(self, baseline_ref, *, relation, quest_ref=None,
            variant_ref=None, variant_run_ref=None, evaluation_ref=None,
            evaluation_attempt_ref=None, query="", offset=0, limit=20, query_revision=None):
        """Page one relationship independently; exact readers retain Owner custody."""
        if (relation not in _BASELINE_RELATIONS or not isinstance(query, str) or len(query) > 1024
                or type(offset) is not int or offset < 0
                or type(limit) is not int or not 1 <= limit <= 25):
            raise OwnerConflict("baseline_query_invalid")
        _ref(baseline_ref, "baseline_reference_invalid")
        selected = {"variant_ref": variant_ref, "variant_run_ref": variant_run_ref,
                    "evaluation_ref": evaluation_ref, "evaluation_attempt_ref": evaluation_attempt_ref}
        allowed = {"variants": {"variant_ref"}, "runs": {"variant_ref", "variant_run_ref"},
                   "evaluations": {"variant_ref", "evaluation_ref"},
                   "attempts": set(selected), "metrics": set(selected), "artifacts": set(selected)}
        for key, value in selected.items():
            if value is not None:
                _ref(value, "baseline_relation_unbound")
                if key not in allowed[relation]:
                    raise OwnerConflict("baseline_query_invalid")
        parsed = parse_query(query)
        scope = {"operation": "baseline_relations", "baseline_ref": baseline_ref,
                 "quest_ref": quest_ref, "relation": relation, **selected, "query": query}
        with self._database.read_snapshot() as connection:
            if self.query_baseline(baseline_ref, quest_ref=quest_ref) is None:
                raise OwnerConflict("baseline_reference_not_found")
            _verify_relation_selection(connection, baseline_ref, selected)
            source, fields, metadata, order = _BASELINE_RELATIONS[relation]
            where = " WHERE b.baseline_ref=:baseline AND (:quest IS NULL OR b.quest_ref=:quest)"
            aliases = {"variant_ref": "v.variant_ref", "variant_run_ref": "r.variant_run_ref",
                       "evaluation_ref": "e.evaluation_ref", "evaluation_attempt_ref": "a.evaluation_attempt_ref"}
            params = {"baseline": baseline_ref, "quest": quest_ref, **selected,
                      "offset": offset, "limit": limit + 1}
            for key, value in selected.items():
                if value is not None:
                    where += " AND " + aliases[key] + "=:" + key
            if relation == "artifacts" and (evaluation_ref is not None or evaluation_attempt_ref is not None):
                where += " AND x.subject_kind='evaluation_attempt'"
            revision_rows = connection.execute(text("SELECT DISTINCT " + metadata + source + where
                + " ORDER BY 1"), params).all()
            revision_data: list[object] = [list(row) for row in revision_rows]
            if relation == "runs":
                manifest_rows = connection.execute(
                    text(
                        "SELECT DISTINCT l.link_ref, l.variant_run_ref, m.manifest_ref, "
                        "d.result_document_hash, d.payload_hash"
                        + _RUNS
                        + " JOIN rg_target_root_formal_entities l ON l.variant_run_ref=r.variant_run_ref"
                        " JOIN rg_target_root_measurements m ON m.measurement_ref=l.measurement_ref"
                        " JOIN rm_target_root_completion_manifests d ON d.manifest_ref=m.manifest_ref"
                        + where
                        + " ORDER BY l.link_ref, m.manifest_ref"
                    ),
                    params,
                ).all()
                if manifest_rows:
                    revision_data.append([list(row) for row in manifest_rows])
            revision = bind_page(scope, revision_data, offset=offset, query_revision=query_revision)
            if parsed.is_empty:
                total = int(connection.execute(
                    text("SELECT count(*) FROM (SELECT DISTINCT " + metadata + source + where + ")"),
                    params,
                ).scalar_one())
                rows = connection.execute(text("SELECT DISTINCT " + fields + source + where
                    + " ORDER BY " + order + " LIMIT :limit OFFSET :offset"), params).all()
                items = [_baseline_relation_item(connection, relation, row, baseline_ref,
                                                 exact_evaluation=evaluation_ref is not None)
                         for row in rows[:limit]]
                next_offset = offset + len(items) if items and len(rows) > limit and offset + len(items) < total else None
            else:
                all_rows = connection.execute(text("SELECT DISTINCT " + fields + source + where
                    + " ORDER BY " + order), params).all()
                run_manifests = _run_manifest_fields(connection, baseline_ref=baseline_ref, quest_ref=quest_ref, allow_hex64=parsed.allow_hex64) if relation == "runs" else {}
                scored = []
                ref_key = _RELATION_REF_KEY[relation]
                for row in all_rows:
                    sem_fields = _relation_row_semantic_fields(relation, row, allow_hex64=parsed.allow_hex64, run_manifests=run_manifests)
                    match = score_semantic_fields(parsed, sem_fields)
                    if match is None:
                        continue
                    ref_id = str(getattr(row, ref_key, ""))
                    scored.append((match.sort_key, ref_id, match.best_text, row))
                scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
                total = len(scored)
                page_entries = scored[offset:offset + limit]
                items = []
                for _sort_key, _ref_id, best_text, row in page_entries:
                    item = _baseline_relation_item(connection, relation, row, baseline_ref,
                                                   exact_evaluation=evaluation_ref is not None)
                    item["snippet"] = extract_snippet(best_text, parsed.terms, max_chars=140)
                    items.append(item)
                next_offset = offset + len(items) if offset + len(items) < total else None
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
            relation=relation,
        )

    def query_baseline_variants(self, baseline_ref, *, variant_ref=None, query="", limit=20, offset=0, quest_ref=None, query_revision=None):
        """Page recipes, or read one selected recipe with a page of evaluations."""
        if (not isinstance(query, str) or len(query) > 1024
                or type(limit) is not int or not 1 <= limit <= 25 or type(offset) is not int or offset < 0):
            raise OwnerConflict("baseline_query_invalid")
        if variant_ref is not None:
            _ref(variant_ref, "variant_reference_invalid")
        parsed = parse_query(query)
        with self._database.read_snapshot() as connection:
            if self.query_baseline(baseline_ref, quest_ref=quest_ref) is None:
                raise OwnerConflict("baseline_reference_not_found")
            revision = bind_page({"operation": "baseline_variants", "baseline_ref": baseline_ref,
                "variant_ref": variant_ref, "query": query, "quest_ref": quest_ref},
                _baseline_metadata(connection, quest_ref=quest_ref, baseline_ref=baseline_ref),
                offset=offset, query_revision=query_revision)
            if parsed.is_empty or variant_ref is not None:
                total = int(connection.execute(text(
                    "SELECT count(*) FROM rg_experiment_variants WHERE baseline_ref = :baseline "
                    "AND (:variant IS NULL OR variant_ref = :variant)"),
                    {"baseline": baseline_ref, "variant": variant_ref}).scalar_one())
                rows = connection.execute(text(
                    "SELECT * FROM rg_experiment_variants WHERE baseline_ref = :baseline "
                    "AND (:variant IS NULL OR variant_ref = :variant) "
                    "ORDER BY accepted_at, variant_ref LIMIT :limit OFFSET :offset"),
                    {"baseline": baseline_ref, "variant": variant_ref,
                     "limit": limit + 1, "offset": offset if variant_ref is None else 0}).all()
                if variant_ref is not None and not rows:
                    raise OwnerConflict("variant_reference_invalid")
                selected_rows = rows[:limit]
                has_more_variants = variant_ref is None and len(rows) > limit
                snippets_by_variant = {}
            else:
                all_rows = connection.execute(text(
                    "SELECT * FROM rg_experiment_variants WHERE baseline_ref = :baseline "
                    "ORDER BY accepted_at, variant_ref"),
                    {"baseline": baseline_ref}).all()
                variant_scores = _score_variants_for_baseline(connection, baseline_ref=baseline_ref, quest_ref=quest_ref, parsed=parsed)
                by_ref = {row.variant_ref: row for row in all_rows}
                ranked_variants = sorted(
                    [(score, v_ref, snippet) for v_ref, (score, snippet) in variant_scores.items() if v_ref in by_ref],
                    key=lambda entry: (tuple(-x for x in entry[0]), entry[1]),
                )
                total = len(ranked_variants)
                page_slice = ranked_variants[offset:offset + limit]
                selected_rows = [by_ref[entry[1]] for entry in page_slice]
                snippets_by_variant = {entry[1]: entry[2] for entry in page_slice}
                has_more_variants = offset + limit < len(ranked_variants)
            variants = []
            for row in selected_rows:
                recipe = json.loads(row.recipe_json)
                if row.recipe_hash != canonical_hash(recipe) or row.recipe_json != canonical_json(recipe):
                    raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
                recipe_one_line = summarize_structured_dict(recipe, max_chars=200) or row.variant_ref
                item = {
                    **summary_head(
                        ref=row.variant_ref,
                        label=str(recipe.get("name") or row.variant_ref),
                        kind="Variant",
                        summary=recipe_one_line,
                        reader=canonical_reader(
                            "research_graph.baselines.read",
                            {"baseline_ref": baseline_ref, "variant_ref": row.variant_ref},
                        ),
                    ),
                    "variant_ref": row.variant_ref, "baseline_ref": baseline_ref,
                    "recipe_hash": row.recipe_hash, "one_line": recipe_one_line, "recipe_summary": recipe_one_line}
                if row.variant_ref in snippets_by_variant:
                    item["snippet"] = snippets_by_variant[row.variant_ref]
                if variant_ref is not None:
                    item["recipe"] = recipe
                    if parsed.is_empty:
                        runs = connection.execute(text(
                            "SELECT variant_run_ref FROM rg_variant_runs WHERE variant_ref=:variant "
                            "ORDER BY created_at DESC,variant_run_ref LIMIT :limit OFFSET :offset"),
                            {"variant":variant_ref,"limit":limit+1,"offset":offset}).scalars().all()
                        item["runs"] = [
                            {
                                "variant_run_ref": ref,
                                "reader": canonical_reader("research_graph.formal_results.read", {"ref": ref}),
                            }
                            for ref in runs[:limit]
                        ]
                        item["next_run_offset"] = offset+limit if len(runs)>limit else None
                        evaluations = connection.execute(text(
                            "SELECT e.evaluation_ref, p.* FROM rg_evaluations e "
                            "JOIN rg_protocol_versions p ON p.protocol_version_ref = e.protocol_version_ref "
                            "WHERE e.variant_ref = :variant ORDER BY e.accepted_at, e.evaluation_ref "
                            "LIMIT :limit OFFSET :offset"),
                            {"variant": variant_ref, "limit": limit + 1, "offset": offset}).all()
                        has_more_evals = len(evaluations) > limit
                        eval_slice = evaluations[:limit]
                    else:
                        run_rows = connection.execute(text(
                            "SELECT r.variant_run_ref, r.status, i.inputs_json FROM rg_variant_runs r "
                            "JOIN rg_experiment_input_bindings i ON i.binding_ref=r.input_binding_ref "
                            "WHERE r.variant_ref=:variant ORDER BY r.variant_run_ref"),
                            {"variant": variant_ref}).all()
                        run_manifests = _run_manifest_fields(connection, baseline_ref=baseline_ref, quest_ref=quest_ref, allow_hex64=parsed.allow_hex64)
                        matched_runs = []
                        for rrow in run_rows:
                            rfields = extract_semantic_fields(json.loads(rrow.inputs_json), allow_hex64=parsed.allow_hex64)
                            rfields.append(("status", str(rrow.status), 1))
                            rfields.append(("variant_run_ref", str(rrow.variant_run_ref), 1))
                            rfields.extend(run_manifests.get(rrow.variant_run_ref, ()))
                            rmatch = score_semantic_fields(parsed, rfields)
                            if rmatch is not None:
                                matched_runs.append((rmatch.sort_key, rrow.variant_run_ref, extract_snippet(rmatch.best_text, parsed.terms, max_chars=140)))
                        matched_runs.sort(key=lambda e: (tuple(-x for x in e[0]), e[1]))
                        item["runs"] = [
                            {
                                "variant_run_ref": ref,
                                "snippet": snip,
                                "reader": canonical_reader("research_graph.formal_results.read", {"ref": ref}),
                            }
                            for _, ref, snip in matched_runs[offset:offset + limit]
                        ]
                        item["next_run_offset"] = offset + limit if offset + limit < len(matched_runs) else None
                        eval_rows = connection.execute(text(
                            "SELECT e.evaluation_ref, p.* FROM rg_evaluations e "
                            "JOIN rg_protocol_versions p ON p.protocol_version_ref = e.protocol_version_ref "
                            "WHERE e.variant_ref = :variant ORDER BY e.evaluation_ref"),
                            {"variant": variant_ref}).all()
                        matched_evals = []
                        for erow in eval_rows:
                            efields = extract_semantic_fields(json.loads(erow.protocol_json), allow_hex64=parsed.allow_hex64)
                            efields.append(("evaluation_ref", str(erow.evaluation_ref), 1))
                            ematch = score_semantic_fields(parsed, efields)
                            if ematch is not None:
                                matched_evals.append((ematch.sort_key, erow.evaluation_ref, erow))
                        matched_evals.sort(key=lambda e: (tuple(-x for x in e[0]), e[1]))
                        eval_slice = [e[2] for e in matched_evals[offset:offset + limit]]
                        has_more_evals = offset + limit < len(matched_evals)
                    evaluated = []
                    for evaluation in eval_slice:
                        protocol = json.loads(evaluation.protocol_json)
                        metrics = json.loads(evaluation.required_metrics_json)
                        if (evaluation.protocol_hash != canonical_hash(protocol)
                                or evaluation.protocol_json != canonical_json(protocol)
                                or evaluation.required_metrics_hash != canonical_hash(metrics)):
                            raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
                        evaluated.append({"evaluation_ref": evaluation.evaluation_ref,
                            "protocol_version_ref": evaluation.protocol_version_ref,
                            "evaluation_protocol_ref": evaluation.evaluation_protocol_ref,
                            "protocol_hash": evaluation.protocol_hash, "protocol": protocol,
                            "required_metric_keys": metrics})
                    item["evaluations"] = evaluated
                    item["next_evaluation_offset"] = offset + limit if has_more_evals else None
                variants.append(item)
        next_offset = offset + limit if has_more_variants else None
        return page_envelope(
            items=variants,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
        )

    def query_baselines(self, *, query="", method_contract_hash=None, limit=20, offset=0, quest_ref=None, query_revision=None):
        if (not isinstance(query, str) or len(query) > 1024 or type(limit) is not int
                or not 1 <= limit <= 25 or type(offset) is not int or offset < 0):
            raise OwnerConflict("baseline_query_invalid")
        if method_contract_hash is not None and (not isinstance(method_contract_hash, str)
                or len(method_contract_hash) != 64 or any(c not in "0123456789abcdef" for c in method_contract_hash)):
            raise OwnerConflict("baseline_query_invalid")
        parsed = parse_query(query)
        base_where = "WHERE (:quest IS NULL OR b.quest_ref = :quest) "
        if method_contract_hash is not None:
            base_where += "AND COALESCE(m.method_contract_hash, b.forward_contract_hash) = :hash "
        with self._database.read_snapshot() as connection:
            revision = bind_page({"operation": "baselines", "quest_ref": quest_ref,
                "query": query, "method_contract_hash": method_contract_hash},
                _baseline_metadata(connection, quest_ref=quest_ref),
                offset=offset, query_revision=query_revision)
            hits_by_baseline: dict[str, list[dict[str, object]]] = {}
            if parsed.is_empty:
                # Fast path for unfiltered / method_contract_hash lookup: no child-table scan.
                total = int(connection.execute(text(
                    "SELECT count(*) FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
                    "ON m.baseline_ref = b.baseline_ref " + base_where),
                    {"quest": quest_ref, "hash": method_contract_hash}).scalar_one())
                refs = connection.execute(text(
                    "SELECT b.baseline_ref FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
                    "ON m.baseline_ref = b.baseline_ref " + base_where +
                    "ORDER BY b.accepted_at DESC, b.baseline_ref LIMIT :limit OFFSET :offset"),
                    {"quest": quest_ref, "hash": method_contract_hash, "limit": limit + 1, "offset": offset}).scalars().all()
                selected_refs = refs[:limit]
                next_offset = offset + limit if len(refs) > limit else None
            else:
                ranked = _search_baselines_seven_layers(
                    connection,
                    quest_ref=quest_ref,
                    method_contract_hash=method_contract_hash,
                    parsed=parsed,
                )
                total = len(ranked)
                page_entries = ranked[offset:offset + limit]
                selected_refs = [entry[1] for entry in page_entries]
                hits_by_baseline = {entry[1]: entry[2] for entry in page_entries}
                next_offset = offset + limit if offset + limit < len(ranked) else None
            items = []
            for ref in selected_refs:
                item = self.query_baseline(ref)
                contract = item.pop("method_contract")
                one_line = _baseline_one_line(item, contract)
                reader = canonical_reader("research_graph.baselines.read", {"baseline_ref": ref})
                label = str(item.get("method_key") or ref)
                if item.get("method_version"):
                    label = f"{label}@{item['method_version']}"
                headed = {
                    **summary_head(
                        ref=ref,
                        label=label,
                        kind="Baseline",
                        summary=one_line,
                        reader=reader,
                    ),
                    **item,
                    "one_line": one_line,
                    "match_kind": "exact_content_candidate" if method_contract_hash else "text_candidate",
                }
                if ref in hits_by_baseline:
                    headed["matched_hits"] = hits_by_baseline[ref]
                items.append(headed)
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
            offset_unit="items",
            selection_required=True,
            automatic_merge=False,
        )


_VARIANTS = " FROM rg_experiment_baselines b JOIN rg_experiment_variants v ON v.baseline_ref=b.baseline_ref"
_RUNS = _VARIANTS + " JOIN rg_variant_runs r ON r.variant_ref=v.variant_ref"
_EVALUATIONS = _VARIANTS + " JOIN rg_evaluations e ON e.variant_ref=v.variant_ref JOIN rg_protocol_versions p ON p.protocol_version_ref=e.protocol_version_ref"
_ATTEMPTS = _RUNS + " JOIN rg_evaluation_attempts a ON a.variant_run_ref=r.variant_run_ref JOIN rg_evaluations e ON e.evaluation_ref=a.evaluation_ref AND e.variant_ref=v.variant_ref"
_ARTIFACTS = (_RUNS + " LEFT JOIN rg_evaluation_attempts a ON a.variant_run_ref=r.variant_run_ref"
    " LEFT JOIN rg_evaluations e ON e.evaluation_ref=a.evaluation_ref AND e.variant_ref=v.variant_ref"
    " JOIN rg_experiment_asset_roles x ON (x.subject_kind='variant_run' AND x.subject_ref=r.variant_run_ref)"
    " OR (x.subject_kind='evaluation_attempt' AND x.subject_ref=a.evaluation_attempt_ref)"
    " JOIN rm_asset_versions av ON av.version_ref=x.version_ref")
_BASELINE_RELATIONS = {
    "variants": (_VARIANTS, "v.*", "v.variant_ref,v.recipe_hash,v.accepted_at", "v.accepted_at,v.variant_ref"),
    "runs": (_RUNS + " JOIN rg_experiment_input_bindings i ON i.binding_ref=r.input_binding_ref",
        "r.*,i.inputs_json,i.inputs_hash", "r.variant_run_ref,r.status,r.updated_at,r.implementation_revision_ref,i.inputs_hash",
        "r.created_at,r.variant_run_ref"),
    "evaluations": (_EVALUATIONS, "e.evaluation_ref,e.variant_ref,p.*",
        "e.evaluation_ref,p.protocol_hash,p.required_metrics_hash,e.accepted_at", "e.accepted_at,e.evaluation_ref"),
    "attempts": (_ATTEMPTS + " JOIN rg_experiment_input_bindings i ON i.binding_ref=a.input_binding_ref",
        "a.*,i.inputs_json,i.inputs_hash", "a.evaluation_attempt_ref,a.status,a.updated_at,a.formal_rejection_code,i.inputs_hash,a.checkpoint_role_refs_hash",
        "a.created_at,a.evaluation_attempt_ref"),
    "metrics": (_ATTEMPTS + " JOIN rg_metric_results m ON m.evaluation_attempt_ref=a.evaluation_attempt_ref",
        "m.metric_result_ref,m.evaluation_attempt_ref,m.metrics_json,m.metrics_hash,m.receipt_hash,m.accepted_at",
        "m.metric_result_ref,m.metrics_hash,m.receipt_hash,m.accepted_at", "m.accepted_at,m.metric_result_ref"),
    "artifacts": (_ARTIFACTS, "x.*,av.display_name,av.provenance_json", "x.role_ref,x.subject_kind,x.subject_ref,x.receipt_hash,av.content_hash,av.manifest_hash,av.provenance_hash,av.display_name",
        "x.accepted_at,x.role_ref"),
}
_RELATION_REF_KEY = {
    "variants": "variant_ref",
    "runs": "variant_run_ref",
    "evaluations": "evaluation_ref",
    "attempts": "evaluation_attempt_ref",
    "metrics": "metric_result_ref",
    "artifacts": "role_ref",
}


def _baseline_metadata(connection, *, quest_ref, baseline_ref=None):
    """Read only the existing Owner identities in this research scope.

    Child insertions/deletions change this cut, including changes that alter a
    text match. No global Owner counter or unrelated Quest is consulted and no
    result or asset body is assembled to validate continuation.
    """
    where = " WHERE (:quest IS NULL OR b.quest_ref=:quest) AND (:baseline IS NULL OR b.baseline_ref=:baseline)"
    params = {"quest": quest_ref, "baseline": baseline_ref}
    rows = connection.execute(text("SELECT b.baseline_ref,b.forward_contract_hash,b.accepted_at,"
        "m.method_contract_hash FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
        "ON m.baseline_ref=b.baseline_ref" + where + " ORDER BY b.baseline_ref"), params).all()
    revision = [[list(row) for row in rows]]
    for source, _, fields, _ in _BASELINE_RELATIONS.values():
        rows = connection.execute(text("SELECT DISTINCT " + fields + source + where + " ORDER BY 1"), params).all()
        revision.append([list(row) for row in rows])
    rows = connection.execute(text("SELECT DISTINCT l.link_ref,d.result_document_hash,d.payload_hash" + _RUNS
        + " JOIN rg_target_root_formal_entities l ON l.variant_run_ref=r.variant_run_ref"
        " JOIN rg_target_root_measurements m ON m.measurement_ref=l.measurement_ref"
        " JOIN rm_target_root_completion_manifests d ON d.manifest_ref=m.manifest_ref"
        + where + " ORDER BY l.link_ref"), params).all()
    revision.append([list(row) for row in rows])
    return revision


def _verify_relation_selection(connection, baseline_ref, selected):
    sources = {"variant_ref": (_VARIANTS, "v.variant_ref"),
               "variant_run_ref": (_RUNS, "r.variant_run_ref"),
               "evaluation_ref": (_EVALUATIONS, "e.evaluation_ref"),
               "evaluation_attempt_ref": (_ATTEMPTS, "a.evaluation_attempt_ref")}
    for key, value in selected.items():
        if value is None:
            continue
        source, column = sources[key]
        row = connection.execute(text("SELECT 1" + source
            + " WHERE b.baseline_ref=:baseline AND " + column + "=:ref"),
            {"baseline": baseline_ref, "ref": value}).first()
        if row is None:
            raise OwnerConflict("baseline_relation_unbound")


def _baseline_relation_item(connection, relation, row, baseline_ref, *, exact_evaluation=False):
    if relation == "variants":
        recipe = json.loads(row.recipe_json)
        if canonical_hash(recipe) != row.recipe_hash:
            raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
        one_line = summarize_structured_dict(recipe, max_chars=200) or row.variant_ref
        reader = canonical_reader(
            "research_graph.baselines.read",
            {"baseline_ref": baseline_ref, "variant_ref": row.variant_ref},
        )
        return {
            **summary_head(ref=row.variant_ref, label=str(recipe.get("name") or row.variant_ref), kind="Variant", summary=one_line, reader=reader),
            "variant_ref": row.variant_ref, "baseline_ref": baseline_ref,
            "recipe_hash": row.recipe_hash, "one_line": one_line,
        }
    if relation == "evaluations":
        protocol, metrics = json.loads(row.protocol_json), json.loads(row.required_metrics_json)
        if canonical_hash(protocol) != row.protocol_hash or canonical_hash(metrics) != row.required_metrics_hash:
            raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
        one_line = compact_one_line(
            summarize_structured_dict(protocol, max_chars=150),
            f"metrics={','.join(str(k) for k in metrics[:4])}" if metrics else None,
            max_chars=200,
        ) or row.evaluation_ref
        reader = canonical_reader(
            "research_graph.baselines.read",
            {"baseline_ref": baseline_ref, "relation": "evaluations", "evaluation_ref": row.evaluation_ref},
        )
        return {
            **summary_head(ref=row.evaluation_ref, label=row.evaluation_ref, kind="Evaluation", summary=one_line, reader=reader),
            "evaluation_ref": row.evaluation_ref, "variant_ref": row.variant_ref,
            "protocol_version_ref": row.protocol_version_ref, "protocol_hash": row.protocol_hash,
            "one_line": one_line,
            **({"protocol": protocol, "required_metric_keys": metrics} if exact_evaluation else {}),
        }
    if relation == "artifacts":
        from meta_research.owners.research_graph import (
            _accepted_experiment_asset_role_tolerant, _role_adjustment_original_subject,
            _verify_resource_candidate_adjustments,
        )
        _accepted_experiment_asset_role_tolerant(connection, row)
        adjustments = connection.execute(text("SELECT * FROM rg_experiment_asset_role_adjustments "
            "WHERE role_ref=:ref ORDER BY accepted_at,rowid"), {"ref": row.role_ref}).mappings().all()
        original = _role_adjustment_original_subject(connection, row.role_ref) or (row.subject_kind, row.subject_ref)
        _verify_resource_candidate_adjustments(row, adjustments, original_subject=original)
        one_line = compact_one_line(row.display_name, f"role={row.role}", f"{row.subject_kind}:{row.subject_ref}", max_chars=200)
        reader = canonical_reader(
            "research_memory.content.read",
            {"source_ref": row.version_ref, "version_ref": row.version_ref},
        )
        return {
            **summary_head(ref=row.role_ref, label=str(row.display_name or row.role_ref), kind="Artifact", summary=one_line, reader=reader),
            "role_ref": row.role_ref, "role": row.role, "subject_kind": row.subject_kind,
            "subject_ref": row.subject_ref, "asset_ref": row.asset_ref, "version_ref": row.version_ref,
            "content_hash": row.content_hash, "display_name": row.display_name, "one_line": one_line,
        }
    key = {"runs": "variant_run_ref", "attempts": "evaluation_attempt_ref", "metrics": "metric_result_ref"}[relation]
    ref_val = getattr(row, key)
    # Native measurement readers resolve their one exact MetricResult
    # through its accepted EvaluationAttempt, just like root results.
    reader = canonical_reader(
        "research_graph.formal_results.read",
        {"ref": row.evaluation_attempt_ref if relation == "metrics" else ref_val},
    )
    kind_label = {"runs": "VariantRun", "attempts": "EvaluationAttempt", "metrics": "MetricResult"}[relation]
    result = {key: ref_val, "reader": reader}
    one_line = ref_val
    label = ref_val
    if relation in {"runs", "attempts"}:
        inputs = json.loads(row.inputs_json)
        if canonical_hash(inputs) != row.inputs_hash:
            raise OwnerConflict("target_formal_entity_integrity_invalid")
        run_or_attempt = inputs.get("run_key") or inputs.get("attempt_key") or ref_val
        label = str(run_or_attempt)
        one_line = compact_one_line(f"[{row.status}] {run_or_attempt}", summarize_structured_dict(inputs, max_chars=120), max_chars=200)
        result.update(status=row.status, input_binding_ref=row.input_binding_ref,
                      one_line=one_line,
                      summary=str(inputs.get("run_key") or inputs.get("attempt_key") or row.status)[:600])
    if relation == "metrics":
        metrics_obj = _safe_json(getattr(row, "metrics_json", None))
        metric_summary = ", ".join(f"{k}={v}" for k, v in list(metrics_obj.items())[:5]) if isinstance(metrics_obj, dict) else ""
        one_line = compact_one_line(row.metric_result_ref, metric_summary, max_chars=200)
        result["one_line"] = one_line
    if relation == "runs":
        result["variant_ref"] = row.variant_ref
    if relation in {"attempts", "metrics"}:
        result["evaluation_attempt_ref" if relation == "metrics" else "variant_run_ref"] = (
            row.evaluation_attempt_ref if relation == "metrics" else row.variant_run_ref)
    return {**summary_head(ref=ref_val, label=label, kind=kind_label, summary=one_line, reader=reader), **result}


def _safe_json(raw):
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _baseline_one_line(item: dict, contract: dict) -> str:
    label = item.get("method_key") or item["baseline_ref"]
    if item.get("method_version"):
        label = f"{label}@{item['method_version']}"
    body = summarize_structured_dict(contract, max_chars=160)
    return compact_one_line(label, body, max_chars=200) or str(item["baseline_ref"])


def _run_manifest_fields(connection, *, baseline_ref=None, quest_ref=None, allow_hex64=False):
    rows = connection.execute(text(
        "SELECT DISTINCT l.variant_run_ref, l.run_key, d.result_document_json "
        "FROM rg_target_root_formal_entities l "
        "JOIN rg_target_root_measurements tm ON tm.measurement_ref = l.measurement_ref "
        "JOIN rm_target_root_completion_manifests d ON d.manifest_ref = tm.manifest_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref = l.variant_run_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
        "WHERE (:quest IS NULL OR b.quest_ref = :quest) "
        "AND (:baseline IS NULL OR b.baseline_ref = :baseline)"
    ), {"quest": quest_ref, "baseline": baseline_ref}).all()
    by_run: dict[str, list[tuple[str, str, int]]] = {}
    for row in rows:
        doc = _safe_json(row.result_document_json)
        if not isinstance(doc, dict):
            continue
        fields = by_run.setdefault(str(row.variant_run_ref), [])
        top = {k: v for k, v in doc.items() if k != "formal_runs"}
        fields.extend(extract_semantic_fields(top, allow_hex64=allow_hex64))
        formal_runs = doc.get("formal_runs")
        if isinstance(formal_runs, list):
            for work in formal_runs:
                if isinstance(work, dict) and work.get("run_key") == row.run_key:
                    fields.extend(extract_semantic_fields(work, allow_hex64=allow_hex64))
    return by_run


def _relation_row_semantic_fields(relation, row, *, allow_hex64=False, run_manifests=None):
    if relation == "variants":
        return extract_semantic_fields(_safe_json(row.recipe_json), allow_hex64=allow_hex64) + [("variant_ref", str(row.variant_ref), 1)]
    if relation == "evaluations":
        return extract_semantic_fields(_safe_json(row.protocol_json), allow_hex64=allow_hex64) + [("evaluation_ref", str(row.evaluation_ref), 1)]
    if relation == "runs":
        fields = extract_semantic_fields(_safe_json(row.inputs_json), allow_hex64=allow_hex64)
        fields.append(("status", str(row.status), 1))
        fields.append(("variant_run_ref", str(row.variant_run_ref), 1))
        if run_manifests and row.variant_run_ref in run_manifests:
            fields.extend(run_manifests[row.variant_run_ref])
        return fields
    if relation == "attempts":
        fields = extract_semantic_fields(_safe_json(row.inputs_json), allow_hex64=allow_hex64)
        fields.append(("status", str(row.status), 1))
        fields.append(("evaluation_attempt_ref", str(row.evaluation_attempt_ref), 1))
        if getattr(row, "formal_rejection_code", None):
            fields.append(("formal_rejection_code", str(row.formal_rejection_code), 2))
        return fields
    if relation == "metrics":
        return extract_semantic_fields(_safe_json(row.metrics_json), allow_hex64=allow_hex64, metric_map=True) + [("metric_result_ref", str(row.metric_result_ref), 1)]
    if relation == "artifacts":
        fields = [
            ("role", str(row.role), 3),
            ("display_name", str(row.display_name), 3),
            ("role_ref", str(row.role_ref), 1),
        ]
        fields.extend(extract_semantic_fields(_safe_json(getattr(row, "provenance_json", None)), allow_hex64=allow_hex64))
        return fields
    return []


_LEVEL_SPECIFICITY = {
    "baseline": 1,
    "variant": 2,
    "evaluation": 3,
    "variant_run": 4,
    "evaluation_attempt": 5,
    "metric_result": 6,
    "artifact": 6,
}


def _merge_branch_hits(nodes):
    merged: dict[str, tuple[int, int, str]] = {}
    full_phrase = 0
    for node in nodes:
        if node["full_phrase"]:
            full_phrase = 1
        for term, entry in node["hits"].items():
            prev = merged.get(term)
            if prev is None or (entry[0], entry[1]) > (prev[0], prev[1]):
                merged[term] = entry
    return merged, full_phrase


def _select_matched_hits(nodes, parsed):
    contributing = [n for n in nodes if n["hits"]]
    if not contributing:
        return []
    # Deduplicate by (level, ref)
    unique = {}
    for n in contributing:
        key = (n["level"], n["ref"])
        if key not in unique:
            unique[key] = n
    pool = list(unique.values())
    selected = []
    covered: set[str] = set()
    while pool and len(selected) < 3:
        pool.sort(
            key=lambda n: (
                -len(set(n["hits"]) - covered),
                -_LEVEL_SPECIFICITY.get(n["level"], 0),
                -sum(v[0] for v in n["hits"].values()),
                n["ref"],
            )
        )
        best = pool.pop(0)
        covered.update(best["hits"])
        best_val = max(best["hits"].values(), key=lambda item: (item[0], item[1], -len(item[2])))[2]
        selected.append({
            "level": best["level"],
            "ref": best["ref"],
            "parent_variant_ref": best["parent_variant_ref"],
            "granularity_note": compact_one_line(best["granularity_note"], max_chars=140),
            "snippet": extract_snippet(best_val, list(best["hits"]), max_chars=140),
            "reader": best["reader"],
        })
    return selected


def _build_seven_layer_nodes(connection, *, quest_ref=None, baseline_ref=None, method_contract_hash=None, parsed):
    where = " WHERE (:quest IS NULL OR b.quest_ref = :quest)"
    params = {"quest": quest_ref, "baseline": baseline_ref, "hash": method_contract_hash}
    if baseline_ref is not None:
        where += " AND b.baseline_ref = :baseline"
    if method_contract_hash is not None:
        where += " AND COALESCE(m.method_contract_hash, b.forward_contract_hash) = :hash"

    b_rows = connection.execute(text(
        "SELECT b.baseline_ref, b.forward_contract_json, m.method_key, m.method_version, m.method_contract_json "
        "FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m ON m.baseline_ref = b.baseline_ref"
        + where + " ORDER BY b.baseline_ref"
    ), params).all()
    if not b_rows:
        return {}, {}, {}, {}, {}, {}, {}

    def make_node(level, ref, parent_variant_ref, granularity_note, reader, fields):
        hits, full_phrase = term_hits_for_fields(parsed, fields)
        return {
            "level": level,
            "ref": ref,
            "parent_variant_ref": parent_variant_ref,
            "granularity_note": granularity_note,
            "reader": reader,
            "hits": hits,
            "full_phrase": full_phrase,
        }

    baselines = {}
    for row in b_rows:
        b_ref = str(row.baseline_ref)
        contract = _safe_json(row.method_contract_json or row.forward_contract_json)
        fields = extract_semantic_fields(contract, allow_hex64=parsed.allow_hex64)
        fields.append(("baseline_ref", b_ref, 1))
        m_key = row.method_key or (contract.get("method_key") if isinstance(contract, dict) else None)
        if m_key:
            fields.append(("method_key", str(m_key), 3))
        if row.method_version:
            fields.append(("method_version", str(row.method_version), 3))
        label = f"{m_key}@{row.method_version}" if (m_key and row.method_version) else str(m_key or b_ref)
        baselines[b_ref] = make_node(
            "baseline", b_ref, None, f"Baseline {label}",
            {"operation_id": "research_graph.baselines.read", "arguments": {"baseline_ref": b_ref}},
            fields,
        )

    child_where = " WHERE (:quest IS NULL OR b.quest_ref = :quest)"
    if baseline_ref is not None:
        child_where += " AND b.baseline_ref = :baseline"
    if method_contract_hash is not None:
        child_where += " AND EXISTS (SELECT 1 FROM rg_experiment_baselines b2 LEFT JOIN rg_baseline_method_versions m2 ON m2.baseline_ref = b2.baseline_ref WHERE b2.baseline_ref = b.baseline_ref AND COALESCE(m2.method_contract_hash, b2.forward_contract_hash) = :hash)"

    variants_by_b: dict[str, list[dict]] = {}
    variant_brief: dict[str, str] = {}
    for row in connection.execute(text(
        "SELECT v.variant_ref, v.baseline_ref, v.recipe_json "
        "FROM rg_experiment_variants v JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY v.variant_ref"
    ), params).all():
        v_ref, b_ref = str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        recipe = _safe_json(row.recipe_json)
        brief = summarize_structured_dict(recipe, max_chars=80) or v_ref
        variant_brief[v_ref] = brief
        fields = extract_semantic_fields(recipe, allow_hex64=parsed.allow_hex64) + [("variant_ref", v_ref, 1)]
        node = make_node(
            "variant", v_ref, v_ref, f"Variant {v_ref}: {brief}",
            {"operation_id": "research_graph.baselines.read", "arguments": {"baseline_ref": b_ref, "variant_ref": v_ref}},
            fields,
        )
        variants_by_b.setdefault(b_ref, []).append(node)

    evals_by_v: dict[str, dict[str, dict]] = {}
    for row in connection.execute(text(
        "SELECT e.evaluation_ref, e.variant_ref, v.baseline_ref, p.protocol_json "
        "FROM rg_evaluations e JOIN rg_protocol_versions p ON p.protocol_version_ref = e.protocol_version_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = e.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY e.evaluation_ref"
    ), params).all():
        e_ref, v_ref, b_ref = str(row.evaluation_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        protocol = _safe_json(row.protocol_json)
        fields = extract_semantic_fields(protocol, allow_hex64=parsed.allow_hex64) + [("evaluation_ref", e_ref, 1)]
        node = make_node(
            "evaluation", e_ref, v_ref, f"Evaluation {e_ref} on variant {v_ref}",
            {"operation_id": "research_graph.baselines.read", "arguments": {"baseline_ref": b_ref, "relation": "evaluations", "evaluation_ref": e_ref}},
            fields,
        )
        evals_by_v.setdefault(v_ref, {})[e_ref] = node

    run_manifests = _run_manifest_fields(connection, baseline_ref=baseline_ref, quest_ref=quest_ref, allow_hex64=parsed.allow_hex64)
    runs_by_v: dict[str, list[dict]] = {}
    run_label: dict[str, str] = {}
    for row in connection.execute(text(
        "SELECT r.variant_run_ref, r.variant_ref, v.baseline_ref, r.status, i.inputs_json "
        "FROM rg_variant_runs r JOIN rg_experiment_input_bindings i ON i.binding_ref = r.input_binding_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY r.variant_run_ref"
    ), params).all():
        r_ref, v_ref, b_ref = str(row.variant_run_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        inputs = _safe_json(row.inputs_json)
        rk = str(inputs.get("run_key") or r_ref) if isinstance(inputs, dict) else r_ref
        run_label[r_ref] = rk
        fields = extract_semantic_fields(inputs, allow_hex64=parsed.allow_hex64)
        fields.append(("status", str(row.status), 1))
        fields.append(("variant_run_ref", r_ref, 1))
        if r_ref in run_manifests:
            fields.extend(run_manifests[r_ref])
        node = make_node(
            "variant_run", r_ref, v_ref, f"Run {rk} [{row.status}] on variant {v_ref}",
            {"operation_id": "research_graph.formal_results.read", "arguments": {"ref": r_ref}},
            fields,
        )
        runs_by_v.setdefault(v_ref, []).append(node)

    attempts_by_r: dict[str, list[tuple[dict, str]]] = {}
    attempt_label: dict[str, str] = {}
    for row in connection.execute(text(
        "SELECT a.evaluation_attempt_ref, a.variant_run_ref, a.evaluation_ref, r.variant_ref, v.baseline_ref, "
        "a.status, a.formal_rejection_code, i.inputs_json "
        "FROM rg_evaluation_attempts a JOIN rg_experiment_input_bindings i ON i.binding_ref = a.input_binding_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref = a.variant_run_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY a.evaluation_attempt_ref"
    ), params).all():
        a_ref, r_ref, e_ref, v_ref, b_ref = (
            str(row.evaluation_attempt_ref), str(row.variant_run_ref), str(row.evaluation_ref),
            str(row.variant_ref), str(row.baseline_ref),
        )
        if b_ref not in baselines:
            continue
        inputs = _safe_json(row.inputs_json)
        ak = str(inputs.get("attempt_key") or a_ref) if isinstance(inputs, dict) else a_ref
        attempt_label[a_ref] = ak
        fields = extract_semantic_fields(inputs, allow_hex64=parsed.allow_hex64)
        fields.append(("status", str(row.status), 1))
        fields.append(("evaluation_attempt_ref", a_ref, 1))
        if row.formal_rejection_code:
            fields.append(("formal_rejection_code", str(row.formal_rejection_code), 2))
        node = make_node(
            "evaluation_attempt", a_ref, v_ref, f"Attempt {ak} [{row.status}] on run {run_label.get(r_ref, r_ref)}",
            {"operation_id": "research_graph.formal_results.read", "arguments": {"ref": a_ref}},
            fields,
        )
        attempts_by_r.setdefault(r_ref, []).append((node, e_ref))

    metrics_by_a: dict[str, list[dict]] = {}
    for row in connection.execute(text(
        "SELECT mr.metric_result_ref, mr.evaluation_attempt_ref, r.variant_ref, v.baseline_ref, mr.metrics_json "
        "FROM rg_metric_results mr JOIN rg_evaluation_attempts a ON a.evaluation_attempt_ref = mr.evaluation_attempt_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref = a.variant_run_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY mr.metric_result_ref"
    ), params).all():
        m_ref, a_ref, v_ref, b_ref = str(row.metric_result_ref), str(row.evaluation_attempt_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        metrics_obj = _safe_json(row.metrics_json)
        fields = extract_semantic_fields(metrics_obj, allow_hex64=parsed.allow_hex64, metric_map=True)
        fields.append(("metric_result_ref", m_ref, 1))
        node = make_node(
            "metric_result", m_ref, v_ref, f"Metrics on attempt {attempt_label.get(a_ref, a_ref)}",
            {"operation_id": "research_graph.formal_results.read", "arguments": {"ref": a_ref}},
            fields,
        )
        metrics_by_a.setdefault(a_ref, []).append(node)

    artifacts_by_subject: dict[tuple[str, str], list[dict]] = {}
    for row in connection.execute(text(
        "SELECT DISTINCT x.role_ref, x.role, x.subject_kind, x.subject_ref, x.version_ref, "
        "av.display_name, av.provenance_json, r.variant_ref, v.baseline_ref "
        "FROM rg_experiment_asset_roles x JOIN rm_asset_versions av ON av.version_ref = x.version_ref "
        "LEFT JOIN rg_evaluation_attempts a ON x.subject_kind = 'evaluation_attempt' AND a.evaluation_attempt_ref = x.subject_ref "
        "JOIN rg_variant_runs r ON (x.subject_kind = 'variant_run' AND r.variant_run_ref = x.subject_ref) "
        "OR (x.subject_kind = 'evaluation_attempt' AND r.variant_run_ref = a.variant_run_ref) "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY x.role_ref"
    ), params).all():
        role_ref, v_ref, b_ref = str(row.role_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        fields = [
            ("role", str(row.role), 3),
            ("display_name", str(row.display_name), 3),
            ("role_ref", role_ref, 1),
        ]
        fields.extend(extract_semantic_fields(_safe_json(row.provenance_json), allow_hex64=parsed.allow_hex64))
        node = make_node(
            "artifact", role_ref, v_ref,
            f"Artifact {row.display_name} (role={row.role}) on {row.subject_kind} {row.subject_ref}",
            {"operation_id": "research_memory.content.read", "arguments": {"source_ref": str(row.version_ref), "version_ref": str(row.version_ref)}},
            fields,
        )
        artifacts_by_subject.setdefault((str(row.subject_kind), str(row.subject_ref)), []).append(node)

    return baselines, variants_by_b, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject


def _iter_variant_branches(b_node, v_node, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject):
    v_ref = v_node["ref"]
    v_evals = evals_by_v.get(v_ref, {})
    v_runs = runs_by_v.get(v_ref, [])
    yielded = False
    for e_node in v_evals.values():
        yielded = True
        yield [b_node, v_node, e_node]
    for r_node in v_runs:
        r_ref = r_node["ref"]
        r_arts = artifacts_by_subject.get(("variant_run", r_ref), [])
        r_attempts = attempts_by_r.get(r_ref, [])
        base_run_branch = [b_node, v_node, r_node, *r_arts]
        if not r_attempts:
            yielded = True
            yield base_run_branch
            continue
        for a_node, e_ref in r_attempts:
            a_ref = a_node["ref"]
            e_node = v_evals.get(e_ref)
            a_arts = artifacts_by_subject.get(("evaluation_attempt", a_ref), [])
            a_metrics = metrics_by_a.get(a_ref, [])
            prefix = [b_node, v_node, *([e_node] if e_node is not None else []), r_node, *r_arts, a_node]
            if not a_metrics and not a_arts:
                yielded = True
                yield prefix
            else:
                yielded = True
                yield [*prefix, *a_metrics, *a_arts]
    if not yielded:
        yield [b_node, v_node]


def _search_baselines_seven_layers(connection, *, quest_ref=None, method_contract_hash=None, parsed):
    baselines, variants_by_b, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject = _build_seven_layer_nodes(
        connection, quest_ref=quest_ref, method_contract_hash=method_contract_hash, parsed=parsed
    )
    ranked = []
    for b_ref, b_node in baselines.items():
        v_nodes = variants_by_b.get(b_ref, [])
        branches = []
        if not v_nodes:
            branches.append([b_node])
        else:
            for v_node in v_nodes:
                branches.extend(_iter_variant_branches(
                    b_node, v_node, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject
                ))
        best_score = None
        best_branch = None
        for branch in branches:
            hits, full_phrase = _merge_branch_hits(branch)
            score = score_from_term_hits(parsed, hits, full_phrase)
            if score is None:
                continue
            if best_score is None or score.sort_key > best_score.sort_key:
                best_score = score
                best_branch = branch
        if best_score is not None and best_branch is not None:
            ranked.append((best_score.sort_key, b_ref, _select_matched_hits(best_branch, parsed)))
    # Strictly time-neutral ranking: relevance score DESC, deterministic baseline_ref ASC
    ranked.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
    return ranked


def _score_variants_for_baseline(connection, *, baseline_ref, quest_ref=None, parsed):
    baselines, variants_by_b, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject = _build_seven_layer_nodes(
        connection, quest_ref=quest_ref, baseline_ref=baseline_ref, parsed=parsed
    )
    b_node = baselines.get(baseline_ref)
    if b_node is None:
        return {}
    # For variant-level search under a chosen baseline, match terms within each variant's own subtree (V + children)
    results = {}
    for v_node in variants_by_b.get(baseline_ref, []):
        v_ref = v_node["ref"]
        best = None
        for branch in _iter_variant_branches(
            b_node, v_node, evals_by_v, runs_by_v, attempts_by_r, metrics_by_a, artifacts_by_subject
        ):
            sub_branch = branch[1:]  # exclude baseline node so we only match variants actually matching query
            hits, full_phrase = _merge_branch_hits(sub_branch)
            score = score_from_term_hits(parsed, hits, full_phrase)
            if score is None:
                continue
            if best is None or score.sort_key > best[0]:
                best = (score.sort_key, extract_snippet(score.best_text, parsed.terms, max_chars=140))
        if best is not None:
            results[v_ref] = best
    return results
