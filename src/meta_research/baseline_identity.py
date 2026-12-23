"""Stable method names and versions, independent of Target execution bindings.

Legacy byte-addressed Baselines stay immutable and remain explicitly selectable.
New method versions use an agent-selected name/version; their content hash checks
consistency and is only a discovery hint between independently named methods.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from meta_research.errors import ContractViolation
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    bind_page,
    canonical_reader,
    compact_summary,
    page_envelope,
    summary_head,
)
from meta_research.rg_semantic_search import (
    compact_one_line,
    extract_semantic_fields,
    extract_snippet,
    iter_target_manifests_streaming,
    parse_query,
    safe_json_dict,
    score_from_term_hits,
    score_semantic_fields,
    search_sort_key,
    summarize_structured_dict,
    term_hits_for_fields,
)

METHOD_SCHEMA = "meta-research/baseline-method-version/v1"
_IDENTITY_KEYS = {"baseline_ref", "method_key", "method_version", "method_contract"}
_ENVELOPE_KEYS = _IDENTITY_KEYS | {"schema_ref", "run_bindings", "notes", "research_note_ref"}

_ATTEMPT_METRICS_CAP = 12
_METRICS_SECTION_CAP = 64

_SHORT_ARTIFACT_ROLES = {
    "implementation_asset": "implementation",
    "checkpoint_artifact": "checkpoint",
    "log_asset": "log",
    "analysis_asset": "analysis",
    "data_asset": "data",
    "environment_asset": "environment",
    "literature_asset": "literature",
    "result_content": "result",
    "implementation": "implementation",
    "checkpoint": "checkpoint",
    "log": "log",
    "analysis": "analysis",
    "data": "data",
    "environment": "environment",
    "literature": "literature",
    "result": "result",
}

_SECTION_ORDER = ("variants", "runs", "evaluations", "attempts", "metrics", "artifacts")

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


def _short_role(raw_role: object) -> str:
    return _SHORT_ARTIFACT_ROLES.get(str(raw_role), str(raw_role))


def _public_attempt_status(raw_status: object) -> str:
    val = str(raw_status or "")
    return "executed" if val == "measurement_accepted" else val


def _ref(value, code, *, path=None):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value) > 1024 or any(char in value for char in ("\x00", "\r", "\n"))):
        raise OwnerConflict(code, {"path": path} if path else None)
    return value


def _method_envelope(forward, *, allow_extra_keys: bool = False):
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
    """Normalize r9 Baseline declaration into internal method envelope (no schema change)."""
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


def _bounded_exact_metrics(
    raw_metrics_json: str | None,
    *,
    raw_result_tokens: dict[str, str] | None = None,
    cap: int,
) -> tuple[dict[str, str], int]:
    """Return `(bounded_exact_metrics_dict, total_keys)` preserving trailing zeros."""
    from meta_research.target_result_summary import (
        _extract_exact_metric_pairs,
        _extract_raw_json_object_entries,
    )

    if not isinstance(raw_metrics_json, str) or not raw_metrics_json.strip():
        return {}, 0
    total_keys = 0
    fallback_dict: dict[str, object] | None = None
    try:
        raw_entries, _ = _extract_raw_json_object_entries(raw_metrics_json)
        total_keys = len(raw_entries)
    except ValueError:
        parsed = safe_json_dict(raw_metrics_json)
        total_keys = len(parsed)
        fallback_dict = parsed
    if total_keys == 0:
        return {}, 0
    pairs = _extract_exact_metric_pairs(
        raw_metrics_json,
        fallback_dict=fallback_dict,
        raw_result_tokens=raw_result_tokens,
        max_keys=cap,
    )
    return {p["key"]: p["value_text"] for p in pairs}, total_keys


def _extract_manifest_eval_summaries_and_tokens(
    raw_result_document_json: str | None,
) -> tuple[dict[tuple[str, str], dict[str, str]], dict[tuple[str, str], dict[str, str]]]:
    """Extract per-(run_key, attempt_key) qualitative summary/verdict and exact metric tokens."""
    from meta_research.target_result_summary import _extract_raw_result_metric_tokens

    if not isinstance(raw_result_document_json, str) or not raw_result_document_json.strip():
        return {}, {}
    tokens = _extract_raw_result_metric_tokens(raw_result_document_json)
    doc = safe_json_dict(raw_result_document_json)
    summaries: dict[tuple[str, str], dict[str, str]] = {}
    raw_runs = doc.get("runs") if isinstance(doc.get("runs"), list) else doc.get("formal_runs")
    if isinstance(raw_runs, list):
        for run in raw_runs:
            if not isinstance(run, dict):
                continue
            rk = run.get("run_key")
            if not isinstance(rk, str) or not rk.strip():
                continue
            rk = rk.strip()
            evals = run.get("evaluations")
            if not isinstance(evals, list):
                continue
            for idx, ev in enumerate(evals):
                if not isinstance(ev, dict):
                    continue
                raw_ak = ev.get("attempt_key")
                ak = raw_ak.strip() if isinstance(raw_ak, str) and raw_ak.strip() else f"eval_{idx}"
                entry: dict[str, str] = {}
                if isinstance(ev.get("summary"), str) and ev["summary"].strip():
                    entry["summary"] = ev["summary"].strip()
                if isinstance(ev.get("verdict"), str) and ev["verdict"].strip():
                    entry["verdict"] = ev["verdict"].strip()
                if entry:
                    summaries[(rk, ak)] = entry
                    if f"eval_{idx}" != ak:
                        summaries.setdefault((rk, f"eval_{idx}"), entry)
    return summaries, tokens


def _resolve_attempt_manifest_sources(
    connection: Any,
    attempt_inputs: dict[str, dict[str, object]],
) -> dict[str, tuple[str, str, str]]:
    """Resolve each evaluation_attempt_ref to its original `(manifest_ref, run_key, attempt_key)`.

    Follows the authoritative rule in `formal_entities.py`: an attempt's frozen
    `rg_experiment_input_bindings` pins the original `(manifest_ref, attempt_key)`
    (without `run_key`). When a later Target reuses the same `evaluation_attempt_ref`,
    `rg_target_root_formal_entities` holds multiple rows; matching on the frozen
    `(manifest_ref, attempt_key)` (ordered by `l.ordinal ASC, l.link_ref ASC`) ensures
    a reuse link never overwrites the original evaluation evidence source.
    """
    resolved: dict[str, tuple[str, str, str]] = {}
    need_lookup: dict[str, tuple[str | None, str | None]] = {}
    for aref, inp in attempt_inputs.items():
        raw_mref = inp.get("manifest_ref")
        raw_rk = inp.get("run_key")
        raw_ak = inp.get("attempt_key")
        mref = raw_mref.strip() if isinstance(raw_mref, str) and raw_mref.strip() else None
        rk = raw_rk.strip() if isinstance(raw_rk, str) and raw_rk.strip() else None
        ak = raw_ak.strip() if isinstance(raw_ak, str) and raw_ak.strip() else None
        if mref and rk and ak:
            resolved[aref] = (mref, rk, ak)
        else:
            need_lookup[aref] = (mref, ak)

    if not need_lookup:
        return resolved

    link_rows = connection.execute(
        text(
            "SELECT l.evaluation_attempt_ref, l.run_key, l.attempt_key, tm.manifest_ref "
            "FROM rg_target_root_formal_entities l "
            "JOIN rg_target_root_measurements tm ON tm.measurement_ref = l.measurement_ref "
            "WHERE l.evaluation_attempt_ref IN (SELECT value FROM json_each(:arefs)) "
            "ORDER BY l.evaluation_attempt_ref ASC, l.ordinal ASC, l.link_ref ASC"
        ),
        {"arefs": canonical_json(sorted(need_lookup))},
    ).all()
    rows_by_aref: dict[str, list[tuple[str, str, str]]] = {}
    for lr in link_rows:
        rows_by_aref.setdefault(str(lr.evaluation_attempt_ref), []).append(
            (str(lr.manifest_ref or ""), str(lr.run_key or ""), str(lr.attempt_key or ""))
        )

    for aref, (src_mref, src_ak) in need_lookup.items():
        candidates = rows_by_aref.get(aref)
        if not candidates:
            continue
        chosen = None
        if src_mref:
            if src_ak:
                chosen = next((c for c in candidates if c[0] == src_mref and c[2] == src_ak), None)
            if chosen is None:
                chosen = next((c for c in candidates if c[0] == src_mref), None)
        if chosen is None:
            chosen = candidates[0]
        resolved[aref] = chosen
    return resolved


def _read_result_asset_text_from_entries_json(
    asset_memory: Any,
    raw_entries_json: str | None,
) -> str | None:
    """Read raw UTF-8 text of the manifest's `role == 'result'` file asset directly via `entries_json`."""
    from meta_research.target_result_summary import _MAX_RAW_RESULT_ASSET_BYTES

    if asset_memory is None or not isinstance(raw_entries_json, str) or not raw_entries_json.strip():
        return None
    try:
        entries = json.loads(raw_entries_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(entries, list):
        return None
    result_entry = next(
        (
            entry
            for entry in entries
            if isinstance(entry, dict)
            and entry.get("role") == "result"
            and entry.get("artifact_kind") == "file"
        ),
        None,
    )
    if result_entry is None:
        return None
    byte_count = result_entry.get("byte_count")
    if isinstance(byte_count, int) and byte_count > _MAX_RAW_RESULT_ASSET_BYTES:
        return None
    binding = result_entry.get("binding")
    version_ref = binding.get("version_ref") if isinstance(binding, dict) else None
    if not isinstance(version_ref, str) or not version_ref:
        return None
    try:
        read_text = getattr(asset_memory, "read_asset_entry_text", None)
        if callable(read_text):
            body = read_text(version_ref, entry_path=None)
            if isinstance(body, str) and len(body.encode("utf-8")) <= _MAX_RAW_RESULT_ASSET_BYTES:
                return body
        materialize = getattr(asset_memory, "materialize_asset", None)
        if callable(materialize):
            raw = materialize(version_ref).content
            if isinstance(raw, (bytes, bytearray)) and len(raw) <= _MAX_RAW_RESULT_ASSET_BYTES:
                return raw.decode("utf-8")
    except Exception:
        return None
    return None


def _batch_load_manifest_metadata(
    connection: Any,
    manifest_refs: set[str],
    *,
    manifest_reader: Any = None,
) -> tuple[dict[str, dict[tuple[str, str], dict[str, str]]], dict[str, dict[tuple[str, str], dict[str, str]]]]:
    """Load Evaluation summaries and raw trailing-zero metric tokens for a set of manifest_refs in ONE SQL query."""
    from meta_research.target_result_summary import _extract_raw_result_metric_tokens

    if not manifest_refs:
        return {}, {}
    rows = connection.execute(
        text(
            "SELECT manifest_ref, result_document_json, entries_json "
            "FROM rm_target_root_completion_manifests "
            "WHERE manifest_ref IN (SELECT value FROM json_each(:mrefs))"
        ),
        {"mrefs": canonical_json(sorted(manifest_refs))},
    ).all()
    asset_memory = getattr(manifest_reader, "_asset_memory", None) if manifest_reader is not None else None
    summaries_by_mref: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    tokens_by_mref: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    for row in rows:
        mref = str(row.manifest_ref)
        summaries, tokens = _extract_manifest_eval_summaries_and_tokens(row.result_document_json)
        if asset_memory is not None:
            raw_asset_text = _read_result_asset_text_from_entries_json(asset_memory, row.entries_json)
            if raw_asset_text:
                asset_tokens = _extract_raw_result_metric_tokens(raw_asset_text)
                if asset_tokens:
                    tokens = asset_tokens
        summaries_by_mref[mref] = summaries
        tokens_by_mref[mref] = tokens
    return summaries_by_mref, tokens_by_mref


def _stream_manifest_hit_states(
    connection: Any,
    *,
    parsed: Any,
    quest_ref: str | None = None,
    baseline_ref: str | None = None,
) -> tuple[
    dict[str, tuple[dict[str, tuple[int, int, str]], int]],
    dict[tuple[str, str, str], tuple[dict[str, tuple[int, int, str]], int]],
    dict[tuple[str, str], tuple[str, dict[str, tuple[int, int, str]], int]],
]:
    """Stream unique rm_target_root_completion_manifests (incl. Run-only UNION) with strict sibling-Run isolation.

    The UNION carries only lightweight association keys (never `result_document_json`),
    then each unique `manifest_ref` is streamed and JSON-parsed exactly once.

    Returns:
      - run_hits: {variant_run_ref: (term_hits, full_phrase)}
      - eval_hits: {(manifest_ref, run_key, attempt_key): (term_hits, full_phrase)}
      - tc_hits: {(baseline_ref, target_commit_or_manifest_ref): (target_ref, term_hits, full_phrase)}
    """
    where = "WHERE (:quest IS NULL OR b.quest_ref = :quest) AND (:baseline IS NULL OR b.baseline_ref = :baseline)"
    params = {"quest": quest_ref, "baseline": baseline_ref}
    link_sql = text(
        "SELECT DISTINCT b.baseline_ref, l.target_commit_ref AS tc_ref, tm.target_ref, "
        "tm.manifest_ref, l.variant_run_ref, l.run_key "
        "FROM rg_target_root_formal_entities l "
        "JOIN rg_target_root_measurements tm ON tm.measurement_ref = l.measurement_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref = l.variant_run_ref AND r.status IN ('executed', 'failed') "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
        + where
        + " UNION "
        "SELECT DISTINCT b.baseline_ref, COALESCE(tc.commit_ref, u.manifest_ref) AS tc_ref, u.target_ref, "
        "u.manifest_ref, u.variant_run_ref, u.run_key "
        "FROM rg_target_root_unassessed_runs u "
        "LEFT JOIN rg_target_commits tc ON tc.target_ref = u.target_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref = u.variant_run_ref AND r.status IN ('executed', 'failed') "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
        + where
    )
    links_by_mref: dict[str, list[tuple[str, str, str, str, str]]] = {}
    for row in connection.execute(link_sql, params).all():
        links_by_mref.setdefault(str(row.manifest_ref), []).append(
            (str(row.baseline_ref), str(row.tc_ref), str(row.target_ref), str(row.variant_run_ref), str(row.run_key))
        )
    if not links_by_mref:
        return {}, {}, {}

    manifest_sql = text(
        "SELECT manifest_ref, result_document_json "
        "FROM rm_target_root_completion_manifests "
        "WHERE manifest_ref IN (SELECT value FROM json_each(:mrefs)) "
        "ORDER BY manifest_ref"
    )
    run_hits: dict[str, tuple[dict[str, tuple[int, int, str]], int]] = {}
    eval_hits: dict[tuple[str, str, str], tuple[dict[str, tuple[int, int, str]], int]] = {}
    tc_hits: dict[tuple[str, str], tuple[str, dict[str, tuple[int, int, str]], int]] = {}

    def _merge_hits(
        store: dict[Any, tuple[dict[str, tuple[int, int, str]], int]],
        key: Any,
        th: dict[str, tuple[int, int, str]],
        fp: int,
    ) -> None:
        if not th and not fp:
            return
        prev_hits, prev_fp = store.get(key, ({}, 0))
        if fp > prev_fp:
            prev_fp = fp
        for term, cand in th.items():
            old = prev_hits.get(term)
            if old is None or (cand[0], cand[1]) > (old[0], old[1]):
                prev_hits[term] = cand
        store[key] = (prev_hits, prev_fp)

    for mrow, doc in iter_target_manifests_streaming(
        connection, manifest_sql, {"mrefs": canonical_json(sorted(links_by_mref))}
    ):
        m_ref = str(mrow.manifest_ref)
        links = links_by_mref.get(m_ref, ())
        if not links:
            continue

        # Top-level target_commit fields: EXCLUDE both "runs" and "formal_runs" so sibling runs never mix!
        top_doc = {k: v for k, v in doc.items() if k not in {"runs", "formal_runs"}}
        top_fields = extract_semantic_fields(top_doc)
        if top_fields:
            top_th, top_fp = term_hits_for_fields(parsed, top_fields)
            if top_th or top_fp:
                seen_tc: set[tuple[str, str]] = set()
                for b_ref, tc_ref, t_ref, _, _ in links:
                    tc_key = (b_ref, tc_ref)
                    if tc_key in seen_tc:
                        continue
                    seen_tc.add(tc_key)
                    prev_t, prev_hits, prev_fp = tc_hits.get(tc_key, (t_ref, {}, 0))
                    if top_fp > prev_fp:
                        prev_fp = top_fp
                    for term, cand in top_th.items():
                        old = prev_hits.get(term)
                        if old is None or (cand[0], cand[1]) > (old[0], old[1]):
                            prev_hits[term] = cand
                    tc_hits[tc_key] = (prev_t, prev_hits, prev_fp)

        # Index Runs inside this manifest once, then isolate each requested Run strictly (NEVER mix sibling Runs!).
        raw_runs = doc.get("runs") if isinstance(doc.get("runs"), list) else doc.get("formal_runs")
        if not isinstance(raw_runs, list):
            continue
        runs_by_key: dict[str, list[dict[str, object]]] = {}
        for work in raw_runs:
            if isinstance(work, dict) and isinstance(work.get("run_key"), str):
                runs_by_key.setdefault(work["run_key"], []).append(work)

        rrefs_by_key: dict[str, set[str]] = {}
        for _, _, _, r_ref, r_key in links:
            rrefs_by_key.setdefault(r_key, set()).add(r_ref)

        for r_key, r_refs in rrefs_by_key.items():
            for work in runs_by_key.get(r_key, ()):
                run_only = {k: v for k, v in work.items() if k != "evaluations"}
                run_fields = extract_semantic_fields(run_only)
                if run_fields:
                    r_th, r_fp = term_hits_for_fields(parsed, run_fields)
                    if r_th or r_fp:
                        for r_ref in r_refs:
                            _merge_hits(run_hits, r_ref, r_th, r_fp)
                evals = work.get("evaluations")
                if isinstance(evals, list):
                    for idx, ev in enumerate(evals):
                        if not isinstance(ev, dict):
                            continue
                        raw_ak = ev.get("attempt_key")
                        ak = raw_ak.strip() if isinstance(raw_ak, str) and raw_ak.strip() else f"eval_{idx}"
                        ev_fields = extract_semantic_fields(ev)
                        if ev_fields:
                            ev_th, ev_fp = term_hits_for_fields(parsed, ev_fields)
                            if ev_th or ev_fp:
                                _merge_hits(eval_hits, (m_ref, r_key, ak), ev_th, ev_fp)
                                if f"eval_{idx}" != ak:
                                    _merge_hits(eval_hits, (m_ref, r_key, f"eval_{idx}"), ev_th, ev_fp)

    return run_hits, eval_hits, tc_hits


def _merge_term_hit_maps(
    base_hits: dict[str, tuple[int, int, str]],
    base_fp: int,
    extra_hits: dict[str, tuple[int, int, str]],
    extra_fp: int,
) -> tuple[dict[str, tuple[int, int, str]], int]:
    out = dict(base_hits)
    fp = max(base_fp, extra_fp)
    for term, cand in extra_hits.items():
        old = out.get(term)
        if old is None or (cand[0], cand[1]) > (old[0], old[1]):
            out[term] = cand
    return out, fp


class BaselineIdentityQueries:
    """Read-only discovery; selected refs still undergo graph admission checks."""

    def query_baseline(self, baseline_ref, *, quest_ref=None):
        _ref(baseline_ref, "baseline_reference_invalid")
        with self._database.read_snapshot() as connection:
            row = connection.execute(text(
                "SELECT * FROM rg_experiment_baselines WHERE baseline_ref = :ref"
            ), {"ref": baseline_ref}).first()
            if row is None or (quest_ref is not None and row.quest_ref != quest_ref):
                return None
            method = connection.execute(text(
                "SELECT * FROM rg_baseline_method_versions WHERE baseline_ref = :ref"
            ), {"ref": baseline_ref}).first()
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
            "identity_kind": "legacy_exact_contract" if method is None else "explicit_method_version",
            "selection": {"baseline_ref": baseline_ref},
        }

    def query_baseline_relations(
        self,
        baseline_ref,
        *,
        section="variants",
        relation=None,
        quest_ref=None,
        variant_ref=None,
        variant_run_ref=None,
        evaluation_ref=None,
        evaluation_attempt_ref=None,
        query="",
        offset=0,
        limit=DEFAULT_LIST_PAGE_LIMIT,
        query_revision=None,
    ):
        """Page one single-axis section under an accepted Baseline (returns None if missing/out-of-Quest)."""
        active_section = relation if relation is not None else section
        if active_section not in _BASELINE_SECTIONS:
            raise ContractViolation(
                "input.invalid",
                path="section",
                expected="|".join(_SECTION_ORDER),
                message=f"Unsupported baseline section: {active_section!r}.",
            )
        if (
            not isinstance(query, str)
            or len(query) > 1024
            or type(offset) is not int
            or offset < 0
            or type(limit) is not int
            or not 1 <= limit <= MAX_LIST_PAGE_LIMIT
        ):
            raise ContractViolation(
                "input.invalid",
                message="Invalid query, offset, or limit for baselines.read.",
            )
        _ref(baseline_ref, "baseline_reference_invalid")
        selected = {
            "variant_ref": variant_ref,
            "variant_run_ref": variant_run_ref,
            "evaluation_ref": evaluation_ref,
            "evaluation_attempt_ref": evaluation_attempt_ref,
        }
        allowed = {
            "variants": {"variant_ref"},
            "runs": {"variant_ref", "variant_run_ref"},
            "evaluations": {"variant_ref", "evaluation_ref"},
            "attempts": set(selected),
            "metrics": set(selected),
            "artifacts": set(selected),
        }
        for key, value in selected.items():
            if value is not None:
                if not isinstance(value, str) or not value.strip() or len(value) > 1024:
                    raise ContractViolation("input.invalid", path=key, message=f"Invalid {key}.")
                if key not in allowed[active_section]:
                    raise ContractViolation(
                        "input.invalid",
                        path=key,
                        message=f"{key} is not valid for section={active_section!r}.",
                    )
        parsed = parse_query(query)
        has_subfilter = any(v is not None for v in selected.values())
        scope = {
            "operation": "baseline_section",
            "baseline_ref": baseline_ref,
            "quest_ref": quest_ref,
            "section": active_section,
            **selected,
            "query": query,
        }
        manifest_reader = getattr(self, "_target_root_manifest_reader", None)

        with self._database.read_snapshot() as connection:
            if self.query_baseline(baseline_ref, quest_ref=quest_ref) is None:
                return None
            if not _verify_relation_selection(connection, baseline_ref, selected, quest_ref=quest_ref):
                return None

            if active_section == "artifacts":
                return _query_baseline_artifacts_section(
                    connection,
                    baseline_ref=baseline_ref,
                    quest_ref=quest_ref,
                    selected=selected,
                    has_subfilter=has_subfilter,
                    parsed=parsed,
                    scope=scope,
                    offset=offset,
                    limit=limit,
                    query_revision=query_revision,
                )

            source, fields, metadata, order = _BASELINE_SECTIONS[active_section]
            where = " WHERE b.baseline_ref=:baseline AND (:quest IS NULL OR b.quest_ref=:quest)"
            aliases = {
                "variant_ref": "v.variant_ref",
                "variant_run_ref": "r.variant_run_ref",
                "evaluation_ref": "e.evaluation_ref",
                "evaluation_attempt_ref": "a.evaluation_attempt_ref",
            }
            params = {
                "baseline": baseline_ref,
                "quest": quest_ref,
                **selected,
                "offset": offset,
                "limit": limit + 1,
            }
            for key, value in selected.items():
                if value is not None:
                    where += " AND " + aliases[key] + "=:" + key

            revision_rows = connection.execute(
                text("SELECT DISTINCT " + metadata + source + where + " ORDER BY 1"),
                params,
            ).all()
            revision_data: list[object] = [list(row) for row in revision_rows]
            if active_section == "runs":
                m_rows = connection.execute(
                    text(
                        "SELECT DISTINCT l.variant_run_ref, m.manifest_ref, d.result_document_hash "
                        + _RUNS
                        + " JOIN rg_target_root_formal_entities l ON l.variant_run_ref=r.variant_run_ref "
                        "JOIN rg_target_root_measurements m ON m.measurement_ref=l.measurement_ref "
                        "JOIN rm_target_root_completion_manifests d ON d.manifest_ref=m.manifest_ref "
                        + where
                        + " UNION "
                        "SELECT DISTINCT u.variant_run_ref, u.manifest_ref, d.result_document_hash "
                        + _RUNS
                        + " JOIN rg_target_root_unassessed_runs u ON u.variant_run_ref=r.variant_run_ref "
                        "JOIN rm_target_root_completion_manifests d ON d.manifest_ref=u.manifest_ref "
                        + where
                        + " ORDER BY 1, 2"
                    ),
                    params,
                ).all()
                if m_rows:
                    revision_data.append([list(row) for row in m_rows])
            elif active_section == "attempts":
                m_rows = connection.execute(
                    text(
                        "SELECT DISTINCT a.evaluation_attempt_ref, m.manifest_ref, d.result_document_hash "
                        + _ATTEMPTS
                        + " JOIN rg_target_root_formal_entities l ON l.evaluation_attempt_ref=a.evaluation_attempt_ref "
                        "JOIN rg_target_root_measurements m ON m.measurement_ref=l.measurement_ref "
                        "JOIN rm_target_root_completion_manifests d ON d.manifest_ref=m.manifest_ref "
                        + where
                        + " ORDER BY 1, 2"
                    ),
                    params,
                ).all()
                if m_rows:
                    revision_data.append([list(row) for row in m_rows])
            revision = bind_page(scope, revision_data, offset=offset, query_revision=query_revision)

            snippets_by_ref: dict[str, str] = {}
            if parsed.is_empty:
                total = int(connection.execute(
                    text("SELECT count(*) FROM (SELECT DISTINCT " + metadata + source + where + ")"),
                    params,
                ).scalar_one())
                rows = connection.execute(
                    text("SELECT DISTINCT " + fields + source + where + " ORDER BY " + order + " LIMIT :limit OFFSET :offset"),
                    params,
                ).all()
                page_rows = rows[:limit]
                has_more = len(rows) > limit
            else:
                all_rows = connection.execute(
                    text("SELECT DISTINCT " + fields + source + where + " ORDER BY " + order),
                    params,
                ).all()
                run_hits_map: dict[str, tuple[dict[str, tuple[int, int, str]], int]] = {}
                eval_hits_map: dict[tuple[str, str, str], tuple[dict[str, tuple[int, int, str]], int]] = {}
                attempt_sources: dict[str, tuple[str, str, str]] = {}
                if active_section in {"runs", "attempts"}:
                    run_hits_map, eval_hits_map, _ = _stream_manifest_hit_states(
                        connection, parsed=parsed, quest_ref=quest_ref, baseline_ref=baseline_ref
                    )
                    if active_section == "attempts" and all_rows:
                        attempt_sources = _resolve_attempt_manifest_sources(
                            connection,
                            {str(r.evaluation_attempt_ref): safe_json_dict(r.inputs_json) for r in all_rows},
                        )
                scored = []
                ref_key = _SECTION_REF_KEY[active_section]
                for row in all_rows:
                    ref_id = str(getattr(row, ref_key, ""))
                    sem_fields = _section_row_semantic_fields(active_section, row)
                    th, fp = term_hits_for_fields(parsed, sem_fields)
                    if active_section == "runs" and ref_id in run_hits_map:
                        th, fp = _merge_term_hit_maps(th, fp, *run_hits_map[ref_id])
                    elif active_section == "attempts":
                        src = attempt_sources.get(ref_id)
                        if src is not None and src in eval_hits_map:
                            th, fp = _merge_term_hit_maps(th, fp, *eval_hits_map[src])
                    match = score_from_term_hits(parsed, th, fp)
                    if match is None:
                        continue
                    scored.append((search_sort_key(match, ref_id), ref_id, match.best_text, row))
                scored.sort(key=lambda entry: entry[0])
                total = len(scored)
                page_entries = scored[offset : offset + limit]
                page_rows = [entry[3] for entry in page_entries]
                snippets_by_ref = {
                    entry[1]: extract_snippet(entry[2], parsed.terms, max_chars=140)
                    for entry in page_entries
                }
                has_more = offset + len(page_rows) < total

            items = _format_section_page_items(
                connection,
                section=active_section,
                rows=page_rows,
                baseline_ref=baseline_ref,
                exact_variant=variant_ref is not None,
                exact_evaluation=evaluation_ref is not None,
                snippets_by_ref=snippets_by_ref,
                manifest_reader=manifest_reader,
            )
            next_offset = offset + len(items) if items and has_more and offset + len(items) < total else None

        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=revision,
            section=active_section,
        )

    def query_baselines(
        self,
        *,
        query="",
        key=None,
        limit=DEFAULT_LIST_PAGE_LIMIT,
        offset=0,
        quest_ref=None,
        query_revision=None,
    ):
        if (
            not isinstance(query, str)
            or len(query) > 1024
            or type(limit) is not int
            or not 1 <= limit <= MAX_LIST_PAGE_LIMIT
            or type(offset) is not int
            or offset < 0
        ):
            raise ContractViolation("input.invalid", message="Invalid query, offset, or limit for baselines.page.")
        if key is not None:
            if not isinstance(key, str) or not key.strip() or len(key) > 1024:
                raise ContractViolation("input.invalid", path="key", message="key must be a non-empty string.")
            key = key.strip()
        parsed = parse_query(query)
        base_where = "WHERE (:quest IS NULL OR b.quest_ref = :quest) "
        if key is not None:
            base_where += "AND COALESCE(m.method_key, json_extract(b.forward_contract_json, '$.method_key')) = :key "
        with self._database.read_snapshot() as connection:
            revision = bind_page(
                {"operation": "baselines", "quest_ref": quest_ref, "query": query, "key": key},
                _baseline_metadata(connection, quest_ref=quest_ref),
                offset=offset,
                query_revision=query_revision,
            )
            hits_meta_by_baseline: dict[str, tuple[list[dict[str, object]], int, list[str]]] = {}
            if parsed.is_empty:
                total = int(connection.execute(text(
                    "SELECT count(*) FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
                    "ON m.baseline_ref = b.baseline_ref " + base_where),
                    {"quest": quest_ref, "key": key}).scalar_one())
                refs = connection.execute(text(
                    "SELECT b.baseline_ref FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
                    "ON m.baseline_ref = b.baseline_ref " + base_where +
                    "ORDER BY b.accepted_at DESC, b.baseline_ref LIMIT :limit OFFSET :offset"),
                    {"quest": quest_ref, "key": key, "limit": limit + 1, "offset": offset}).scalars().all()
                selected_refs = refs[:limit]
                next_offset = offset + limit if len(refs) > limit else None
            else:
                ranked = _search_baselines_seven_layers(
                    connection,
                    quest_ref=quest_ref,
                    method_key=key,
                    parsed=parsed,
                )
                total = len(ranked)
                page_entries = ranked[offset : offset + limit]
                selected_refs = [entry[1] for entry in page_entries]
                hits_meta_by_baseline = {
                    entry[1]: (entry[2], entry[3], entry[4]) for entry in page_entries
                }
                next_offset = offset + limit if offset + limit < len(ranked) else None

            items = []
            for ref in selected_refs:
                item = self.query_baseline(ref)
                if item is None:
                    continue
                contract = item.pop("method_contract")
                one_line = _baseline_one_line(item, contract)
                reader = canonical_reader("research_graph.baselines.read", {"baseline_ref": ref})
                label = str(item.get("method_key") or ref)
                if item.get("method_version"):
                    label = f"{label}@{item['method_version']}"
                headed: dict[str, object] = {
                    **summary_head(
                        ref=ref,
                        label=label,
                        kind="Baseline",
                        summary=one_line,
                        reader=reader,
                    ),
                    **item,
                    "one_line": one_line,
                }
                if ref in hits_meta_by_baseline:
                    top_hits, hit_count, matched_sections = hits_meta_by_baseline[ref]
                    headed["matched_hits"] = top_hits
                    headed["matched_hit_count"] = hit_count
                    headed["matched_sections"] = matched_sections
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
_RUNS = _VARIANTS + " JOIN rg_variant_runs r ON r.variant_ref=v.variant_ref AND r.status IN ('executed','failed')"
_EVALUATIONS = (
    _VARIANTS
    + " JOIN rg_evaluations e ON e.variant_ref=v.variant_ref"
    + " JOIN rg_protocol_versions p ON p.protocol_version_ref=e.protocol_version_ref"
)
_ATTEMPTS = (
    _RUNS
    + " JOIN rg_evaluation_attempts a ON a.variant_run_ref=r.variant_run_ref AND a.status IN ('measurement_accepted','failed')"
    + " JOIN rg_evaluations e ON e.evaluation_ref=a.evaluation_ref AND e.variant_ref=v.variant_ref"
)
_BASELINE_SECTIONS = {
    "variants": (
        _VARIANTS,
        "v.variant_ref,v.baseline_ref,v.recipe_json,v.recipe_hash,v.accepted_at",
        "v.variant_ref,v.recipe_hash,v.accepted_at",
        "v.accepted_at,v.variant_ref",
    ),
    "runs": (
        _RUNS + " JOIN rg_experiment_input_bindings i ON i.binding_ref=r.input_binding_ref",
        "r.variant_run_ref,r.variant_ref,r.status,r.input_binding_ref,r.created_at,r.updated_at,i.inputs_json,i.inputs_hash",
        "r.variant_run_ref,r.status,r.updated_at,i.inputs_hash",
        "r.created_at,r.variant_run_ref",
    ),
    "evaluations": (
        _EVALUATIONS,
        "e.evaluation_ref,e.variant_ref,e.accepted_at,p.protocol_version_ref,p.evaluation_protocol_ref,p.protocol_json,p.protocol_hash,p.required_metrics_json,p.required_metrics_hash",
        "e.evaluation_ref,p.protocol_hash,p.required_metrics_hash,e.accepted_at",
        "e.accepted_at,e.evaluation_ref",
    ),
    "attempts": (
        _ATTEMPTS
        + " JOIN rg_experiment_input_bindings i ON i.binding_ref=a.input_binding_ref"
        + " LEFT JOIN rg_metric_results m ON m.evaluation_attempt_ref=a.evaluation_attempt_ref",
        "a.evaluation_attempt_ref,a.evaluation_ref,a.variant_run_ref,a.status,a.input_binding_ref,a.formal_rejection_code,a.created_at,a.updated_at,i.inputs_json,i.inputs_hash,m.metric_result_ref,m.metrics_json",
        "a.evaluation_attempt_ref,a.status,a.updated_at,a.formal_rejection_code,i.inputs_hash,a.checkpoint_role_refs_hash,m.metric_result_ref",
        "a.created_at,a.evaluation_attempt_ref",
    ),
    "metrics": (
        _ATTEMPTS
        + " JOIN rg_experiment_input_bindings i ON i.binding_ref=a.input_binding_ref"
        + " JOIN rg_metric_results m ON m.evaluation_attempt_ref=a.evaluation_attempt_ref",
        "m.metric_result_ref,m.evaluation_attempt_ref,m.metrics_json,m.metrics_hash,m.receipt_hash,m.accepted_at,a.variant_run_ref,a.evaluation_ref,i.inputs_json",
        "m.metric_result_ref,m.metrics_hash,m.receipt_hash,m.accepted_at",
        "m.accepted_at,m.metric_result_ref",
    ),
    "artifacts": (
        "",
        "",
        "",
        "accepted_at,role_ref",
    ),
}
_SECTION_REF_KEY = {
    "variants": "variant_ref",
    "runs": "variant_run_ref",
    "evaluations": "evaluation_ref",
    "attempts": "evaluation_attempt_ref",
    "metrics": "metric_result_ref",
    "artifacts": "role_ref",
}


def _artifacts_union_sql(*, selected: dict[str, str | None], has_subfilter: bool) -> str:
    """Build 3-part UNION deduplicated by role_ref (includes target_commit iff no sub-filter)."""
    base_cond = "b.baseline_ref=:baseline AND (:quest IS NULL OR b.quest_ref=:quest)"
    cols = (
        "x.role_ref, x.subject_kind, x.subject_ref, x.role, x.ordinal, "
        "x.asset_ref, x.version_ref, x.selection_path, x.content_hash, x.manifest_hash, "
        "x.asset_receipt_ref, x.asset_receipt_hash, x.receipt_ref, x.receipt_hash, x.accepted_at, "
        "av.display_name, av.provenance_json"
    )
    parts: list[str] = []

    # Part 1: variant_run artifacts (omitted if evaluation_ref or evaluation_attempt_ref filter is active)
    if selected["evaluation_ref"] is None and selected["evaluation_attempt_ref"] is None:
        w1 = base_cond
        if selected["variant_ref"] is not None:
            w1 += " AND v.variant_ref=:variant_ref"
        if selected["variant_run_ref"] is not None:
            w1 += " AND r.variant_run_ref=:variant_run_ref"
        parts.append(
            f"SELECT {cols} FROM rg_experiment_asset_roles x "
            "JOIN rm_asset_versions av ON av.version_ref=x.version_ref "
            "JOIN rg_variant_runs r ON x.subject_kind='variant_run' AND r.variant_run_ref=x.subject_ref AND r.status IN ('executed','failed') "
            "JOIN rg_experiment_variants v ON v.variant_ref=r.variant_ref "
            "JOIN rg_experiment_baselines b ON b.baseline_ref=v.baseline_ref "
            f"WHERE {w1}"
        )

    # Part 2: evaluation_attempt artifacts
    w2 = base_cond
    if selected["variant_ref"] is not None:
        w2 += " AND v.variant_ref=:variant_ref"
    if selected["variant_run_ref"] is not None:
        w2 += " AND r.variant_run_ref=:variant_run_ref"
    if selected["evaluation_ref"] is not None:
        w2 += " AND e.evaluation_ref=:evaluation_ref"
    if selected["evaluation_attempt_ref"] is not None:
        w2 += " AND a.evaluation_attempt_ref=:evaluation_attempt_ref"
    parts.append(
        f"SELECT {cols} FROM rg_experiment_asset_roles x "
        "JOIN rm_asset_versions av ON av.version_ref=x.version_ref "
        "JOIN rg_evaluation_attempts a ON x.subject_kind='evaluation_attempt' AND a.evaluation_attempt_ref=x.subject_ref AND a.status IN ('measurement_accepted','failed') "
        "JOIN rg_evaluations e ON e.evaluation_ref=a.evaluation_ref "
        "JOIN rg_variant_runs r ON r.variant_run_ref=a.variant_run_ref AND r.status IN ('executed','failed') "
        "JOIN rg_experiment_variants v ON v.variant_ref=r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref=v.baseline_ref "
        f"WHERE {w2}"
    )

    # Part 3: target_commit artifacts (ONLY when no sub-filter is passed; includes Run-only UNION)
    if not has_subfilter:
        parts.append(
            f"SELECT {cols} FROM rg_experiment_asset_roles x "
            "JOIN rm_asset_versions av ON av.version_ref=x.version_ref "
            "WHERE x.subject_kind='target_commit' AND x.subject_ref IN ("
            "  SELECT DISTINCT l.target_commit_ref FROM rg_target_root_formal_entities l "
            "  JOIN rg_variant_runs r ON r.variant_run_ref=l.variant_run_ref AND r.status IN ('executed','failed') "
            "  JOIN rg_experiment_variants v ON v.variant_ref=r.variant_ref "
            "  JOIN rg_experiment_baselines b ON b.baseline_ref=v.baseline_ref "
            f"  WHERE {base_cond} "
            "  UNION "
            "  SELECT DISTINCT c.commit_ref FROM rg_target_root_unassessed_runs u "
            "  JOIN rg_target_commits c ON c.target_ref=u.target_ref "
            "  JOIN rg_variant_runs r ON r.variant_run_ref=u.variant_run_ref AND r.status IN ('executed','failed') "
            "  JOIN rg_experiment_variants v ON v.variant_ref=r.variant_ref "
            "  JOIN rg_experiment_baselines b ON b.baseline_ref=v.baseline_ref "
            f"  WHERE {base_cond}"
            ")"
        )

    return " UNION ".join(parts)


def _query_baseline_artifacts_section(
    connection: Any,
    *,
    baseline_ref: str,
    quest_ref: str | None,
    selected: dict[str, str | None],
    has_subfilter: bool,
    parsed: Any,
    scope: dict[str, object],
    offset: int,
    limit: int,
    query_revision: str | None,
) -> dict[str, object]:
    from meta_research.owners.research_graph import (
        _accepted_experiment_asset_role_tolerant,
        _verify_resource_candidate_adjustments,
    )

    union_sql = _artifacts_union_sql(selected=selected, has_subfilter=has_subfilter)
    params = {"baseline": baseline_ref, "quest": quest_ref, **selected}
    all_rows = connection.execute(
        text(f"SELECT * FROM ({union_sql}) AS art ORDER BY accepted_at ASC, role_ref ASC"),
        params,
    ).all()
    # Deduplicate by role_ref deterministically preserving order
    dedup_rows = []
    seen_role_refs: set[str] = set()
    for row in all_rows:
        rref = str(row.role_ref)
        if rref in seen_role_refs:
            continue
        seen_role_refs.add(rref)
        dedup_rows.append(row)

    rev_data = [
        [str(r.role_ref), str(r.subject_kind), str(r.subject_ref), str(r.receipt_hash), str(r.display_name or "")]
        for r in dedup_rows
    ]
    revision = bind_page(scope, rev_data, offset=offset, query_revision=query_revision)

    snippets_by_ref: dict[str, str] = {}
    if parsed.is_empty:
        selected_rows = dedup_rows[offset : offset + limit]
        total = len(dedup_rows)
    else:
        scored = []
        for row in dedup_rows:
            role_short = _short_role(row.role)
            fields = [
                ("role", role_short, 3),
                ("raw_role", str(row.role), 2),
                ("display_name", str(row.display_name or ""), 3),
                ("role_ref", str(row.role_ref), 1),
            ]
            if row.selection_path:
                fields.append(("selection_path", str(row.selection_path), 2))
            fields.extend(extract_semantic_fields(safe_json_dict(row.provenance_json)))
            match = score_semantic_fields(parsed, fields)
            if match is not None:
                scored.append((search_sort_key(match, str(row.role_ref)), str(row.role_ref), match.best_text, row))
        scored.sort(key=lambda entry: entry[0])
        total = len(scored)
        page_entries = scored[offset : offset + limit]
        selected_rows = [entry[3] for entry in page_entries]
        snippets_by_ref = {
            entry[1]: extract_snippet(entry[2], parsed.terms, max_chars=140)
            for entry in page_entries
        }

    # Batch-load role adjustments for current page in ONE SQL query (zero N+1)
    page_role_refs = [str(r.role_ref) for r in selected_rows]
    adjustments_by_role: dict[str, list[Any]] = {}
    if page_role_refs:
        adj_rows = connection.execute(
            text(
                "SELECT * FROM rg_experiment_asset_role_adjustments "
                "WHERE role_ref IN (SELECT value FROM json_each(:rrefs)) "
                "ORDER BY role_ref, accepted_at, rowid"
            ),
            {"rrefs": canonical_json(sorted(page_role_refs))},
        ).mappings().all()
        for adj in adj_rows:
            adjustments_by_role.setdefault(str(adj["role_ref"]), []).append(adj)

    items = []
    for row in selected_rows:
        _accepted_experiment_asset_role_tolerant(connection, row)
        adjs = adjustments_by_role.get(str(row.role_ref), [])
        original = (
            (str(adjs[0]["from_subject_kind"]), str(adjs[0]["from_subject_ref"]))
            if adjs
            else (str(row.subject_kind), str(row.subject_ref))
        )
        _verify_resource_candidate_adjustments(row, adjs, original_subject=original)
        role_short = _short_role(row.role)
        sel_path = str(row.selection_path) if row.selection_path else None
        one_line = compact_one_line(
            row.display_name,
            f"role={role_short}",
            sel_path,
            f"{row.subject_kind}:{row.subject_ref}",
            max_chars=200,
        )
        reader_args: dict[str, object] = {
            "source_ref": str(row.version_ref),
            "version_ref": str(row.version_ref),
        }
        if sel_path:
            reader_args["selection_path"] = sel_path
        reader = canonical_reader("research_memory.content.read", reader_args)
        entry: dict[str, object] = {
            **summary_head(
                ref=str(row.role_ref),
                label=str(row.display_name or row.role_ref),
                kind="Artifact",
                summary=one_line,
                reader=reader,
            ),
            "role_ref": str(row.role_ref),
            "role": role_short,
            "subject_kind": str(row.subject_kind),
            "subject_ref": str(row.subject_ref),
            "asset_ref": str(row.asset_ref),
            "version_ref": str(row.version_ref),
            "display_name": str(row.display_name or ""),
            "one_line": one_line,
        }
        if sel_path is not None:
            entry["selection_path"] = sel_path
        if str(row.role_ref) in snippets_by_ref:
            entry["snippet"] = snippets_by_ref[str(row.role_ref)]
        items.append(entry)

    next_offset = offset + len(items) if items and offset + len(items) < total else None
    return page_envelope(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        query_revision=revision,
        section="artifacts",
    )


def _baseline_metadata(connection, *, quest_ref, baseline_ref=None):
    """Read only Owner identities in this scope for deterministic qrev_."""
    where = " WHERE (:quest IS NULL OR b.quest_ref=:quest) AND (:baseline IS NULL OR b.baseline_ref=:baseline)"
    params = {"quest": quest_ref, "baseline": baseline_ref}
    rows = connection.execute(text(
        "SELECT b.baseline_ref,b.forward_contract_hash,b.accepted_at,m.method_contract_hash "
        "FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m "
        "ON m.baseline_ref=b.baseline_ref" + where + " ORDER BY b.baseline_ref"
    ), params).all()
    revision: list[object] = [[list(row) for row in rows]]
    for sec in ("variants", "runs", "evaluations", "attempts", "metrics"):
        source, _, fields, _ = _BASELINE_SECTIONS[sec]
        r_rows = connection.execute(
            text("SELECT DISTINCT " + fields + source + where + " ORDER BY 1"),
            params,
        ).all()
        revision.append([list(row) for row in r_rows])
    m_rows = connection.execute(text(
        "SELECT DISTINCT l.link_ref,d.result_document_hash,d.payload_hash" + _RUNS
        + " JOIN rg_target_root_formal_entities l ON l.variant_run_ref=r.variant_run_ref"
        " JOIN rg_target_root_measurements m ON m.measurement_ref=l.measurement_ref"
        " JOIN rm_target_root_completion_manifests d ON d.manifest_ref=m.manifest_ref"
        + where + " ORDER BY l.link_ref"
    ), params).all()
    revision.append([list(row) for row in m_rows])
    u_rows = connection.execute(text(
        "SELECT DISTINCT u.association_ref,d.result_document_hash,d.payload_hash" + _RUNS
        + " JOIN rg_target_root_unassessed_runs u ON u.variant_run_ref=r.variant_run_ref"
        " JOIN rm_target_root_completion_manifests d ON d.manifest_ref=u.manifest_ref"
        + where + " ORDER BY u.association_ref"
    ), params).all()
    revision.append([list(row) for row in u_rows])
    return revision


def _verify_relation_selection(connection, baseline_ref, selected, *, quest_ref=None) -> bool:
    """Verify every supplied sub-filter exists under (baseline_ref, quest_ref) with accepted status."""
    sources = {
        "variant_ref": (_VARIANTS, "v.variant_ref"),
        "variant_run_ref": (_RUNS, "r.variant_run_ref"),
        "evaluation_ref": (_EVALUATIONS, "e.evaluation_ref"),
        "evaluation_attempt_ref": (_ATTEMPTS, "a.evaluation_attempt_ref"),
    }
    for key, value in selected.items():
        if value is None:
            continue
        source, column = sources[key]
        row = connection.execute(
            text(
                "SELECT 1" + source
                + " WHERE b.baseline_ref=:baseline AND (:quest IS NULL OR b.quest_ref=:quest)"
                + " AND " + column + "=:ref"
            ),
            {"baseline": baseline_ref, "quest": quest_ref, "ref": value},
        ).first()
        if row is None:
            return False
    return True


def _format_section_page_items(
    connection: Any,
    *,
    section: str,
    rows: list[Any],
    baseline_ref: str,
    exact_variant: bool,
    exact_evaluation: bool,
    snippets_by_ref: dict[str, str],
    manifest_reader: Any = None,
) -> list[dict[str, object]]:
    if not rows:
        return []

    # Preload batch metadata for attempts & metrics (zero N+1!)
    summaries_by_mref: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    tokens_by_mref: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    attempt_mref_map: dict[str, tuple[str, str, str]] = {}
    attempt_fallback_artifact: dict[str, tuple[str, dict[str, object]]] = {}

    if section == "attempts":
        parsed_inputs: dict[str, dict[str, object]] = {}
        for row in rows:
            aref = str(row.evaluation_attempt_ref)
            inp = json.loads(row.inputs_json)
            if canonical_hash(inp) != row.inputs_hash:
                raise OwnerConflict("target_formal_entity_integrity_invalid")
            parsed_inputs[aref] = inp
        attempt_mref_map = _resolve_attempt_manifest_sources(connection, parsed_inputs)
        mrefs = {src[0] for src in attempt_mref_map.values() if src[0]}
        summaries_by_mref, tokens_by_mref = _batch_load_manifest_metadata(
            connection, mrefs, manifest_reader=manifest_reader
        )
        # Find attempts lacking Evaluation.summary and batch-load their evaluation artifacts once
        need_art = []
        for row in rows:
            aref = str(row.evaluation_attempt_ref)
            m_info = attempt_mref_map.get(aref)
            qual = summaries_by_mref.get(m_info[0], {}).get((m_info[1], m_info[2])) if m_info else None
            if not (qual and qual.get("summary")):
                need_art.append(aref)
        if need_art:
            art_rows = connection.execute(
                text(
                    "SELECT x.subject_ref, x.version_ref, x.selection_path, av.display_name, av.provenance_json "
                    "FROM rg_experiment_asset_roles x "
                    "JOIN rm_asset_versions av ON av.version_ref = x.version_ref "
                    "WHERE x.subject_kind = 'evaluation_attempt' "
                    "AND x.role != 'result_content' "
                    "AND x.subject_ref IN (SELECT value FROM json_each(:arefs)) "
                    "ORDER BY x.subject_ref, x.accepted_at ASC, x.role_ref ASC"
                ),
                {"arefs": canonical_json(sorted(need_art))},
            ).all()
            for ar in art_rows:
                sref = str(ar.subject_ref)
                if sref in attempt_fallback_artifact:
                    continue
                sel_path = str(ar.selection_path) if ar.selection_path else None
                prov = safe_json_dict(ar.provenance_json)
                declared_path = prov.get("declared_relative_path")
                declared_str = (
                    declared_path.strip()
                    if isinstance(declared_path, str) and declared_path.strip()
                    else None
                )
                path_label = sel_path or declared_str or str(ar.display_name or ar.version_ref)
                r_args: dict[str, object] = {"source_ref": str(ar.version_ref), "version_ref": str(ar.version_ref)}
                if sel_path:
                    r_args["selection_path"] = sel_path
                attempt_fallback_artifact[sref] = (
                    path_label,
                    canonical_reader("research_memory.content.read", r_args),
                )

    elif section == "metrics":
        metric_attempt_inputs = {
            str(row.evaluation_attempt_ref): safe_json_dict(getattr(row, "inputs_json", None))
            for row in rows
        }
        attempt_mref_map = _resolve_attempt_manifest_sources(connection, metric_attempt_inputs)
        mrefs_m = {src[0] for src in attempt_mref_map.values() if src[0]}
        _, tokens_by_mref = _batch_load_manifest_metadata(
            connection, mrefs_m, manifest_reader=manifest_reader
        )

    items: list[dict[str, object]] = []
    for row in rows:
        if section == "variants":
            recipe = json.loads(row.recipe_json)
            if canonical_hash(recipe) != row.recipe_hash:
                raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
            one_line = summarize_structured_dict(recipe, max_chars=200) or str(row.variant_ref)
            reader = canonical_reader(
                "research_graph.baselines.read",
                {"baseline_ref": baseline_ref, "section": "variants", "variant_ref": str(row.variant_ref)},
            )
            entry: dict[str, object] = {
                **summary_head(
                    ref=str(row.variant_ref),
                    label=str(recipe.get("name") or row.variant_ref),
                    kind="Variant",
                    summary=one_line,
                    reader=reader,
                ),
                "variant_ref": str(row.variant_ref),
                "baseline_ref": baseline_ref,
                "one_line": one_line,
                "recipe_summary": one_line,
                **({"recipe": recipe} if exact_variant else {}),
            }
            if str(row.variant_ref) in snippets_by_ref:
                entry["snippet"] = snippets_by_ref[str(row.variant_ref)]
            items.append(entry)

        elif section == "evaluations":
            protocol = json.loads(row.protocol_json)
            req_metrics = json.loads(row.required_metrics_json)
            if canonical_hash(protocol) != row.protocol_hash or canonical_hash(req_metrics) != row.required_metrics_hash:
                raise OwnerConflict("target_measurement_native_identity_integrity_invalid")
            one_line = compact_one_line(
                summarize_structured_dict(protocol, max_chars=150),
                f"metrics={','.join(str(k) for k in req_metrics[:4])}" if req_metrics else None,
                max_chars=200,
            ) or str(row.evaluation_ref)
            reader = canonical_reader(
                "research_graph.baselines.read",
                {"baseline_ref": baseline_ref, "section": "evaluations", "evaluation_ref": str(row.evaluation_ref)},
            )
            entry = {
                **summary_head(
                    ref=str(row.evaluation_ref),
                    label=str(row.evaluation_ref),
                    kind="Evaluation",
                    summary=one_line,
                    reader=reader,
                ),
                "evaluation_ref": str(row.evaluation_ref),
                "variant_ref": str(row.variant_ref),
                "protocol_version_ref": str(row.protocol_version_ref),
                "evaluation_protocol_ref": str(row.evaluation_protocol_ref),
                "required_metric_keys": req_metrics,
                "one_line": one_line,
                **({"protocol": protocol} if exact_evaluation else {}),
            }
            if str(row.evaluation_ref) in snippets_by_ref:
                entry["snippet"] = snippets_by_ref[str(row.evaluation_ref)]
            items.append(entry)

        elif section == "runs":
            inputs = json.loads(row.inputs_json)
            if canonical_hash(inputs) != row.inputs_hash:
                raise OwnerConflict("target_formal_entity_integrity_invalid")
            run_key = str(inputs.get("run_key") or row.variant_run_ref)
            target_ref = inputs.get("target_ref") if isinstance(inputs.get("target_ref"), str) else None
            reader = canonical_reader(
                "research_graph.formal_results.read",
                {"ref": str(row.variant_run_ref)},
            )
            one_line = compact_one_line(
                f"[{row.status}] {run_key}",
                f"target={target_ref}" if target_ref else None,
                max_chars=200,
            )
            entry = {
                **summary_head(
                    ref=str(row.variant_run_ref),
                    label=run_key,
                    kind="VariantRun",
                    summary=one_line,
                    reader=reader,
                ),
                "variant_run_ref": str(row.variant_run_ref),
                "variant_ref": str(row.variant_ref),
                "run_key": run_key,
                "status": str(row.status),
                "target_ref": target_ref,
                "input_binding_ref": str(row.input_binding_ref),
                "one_line": one_line,
            }
            if str(row.variant_run_ref) in snippets_by_ref:
                entry["snippet"] = snippets_by_ref[str(row.variant_run_ref)]
            items.append(entry)

        elif section == "attempts":
            aref = str(row.evaluation_attempt_ref)
            inputs = parsed_inputs[aref]
            ak = str(inputs.get("attempt_key") or aref)
            pub_status = _public_attempt_status(row.status)
            m_info = attempt_mref_map.get(aref)
            qual = summaries_by_mref.get(m_info[0], {}).get((m_info[1], m_info[2])) if m_info else None
            raw_tokens = tokens_by_mref.get(m_info[0], {}).get((m_info[1], m_info[2])) if m_info else None

            eval_summary = qual.get("summary") if isinstance(qual, dict) else None
            eval_verdict = qual.get("verdict") if isinstance(qual, dict) else None
            fallback_art = attempt_fallback_artifact.get(aref)

            if eval_summary:
                summary_text = compact_summary(eval_summary, max_chars=600)
            elif fallback_art is not None:
                summary_text = compact_summary(f"[{pub_status}] {ak} (artifact: {fallback_art[0]})", max_chars=200)
            else:
                summary_text = f"[{pub_status}] {ak}"

            if pub_status == "failed":
                metrics_val: dict[str, str] | None = None
                total_metrics = 0
            else:
                metrics_map, total_metrics = _bounded_exact_metrics(
                    getattr(row, "metrics_json", None),
                    raw_result_tokens=raw_tokens,
                    cap=_ATTEMPT_METRICS_CAP,
                )
                metrics_val = metrics_map

            reader = canonical_reader("research_graph.formal_results.read", {"ref": aref})
            one_line = compact_one_line(f"[{pub_status}] {ak}", summary_text, max_chars=200)
            entry = {
                **summary_head(
                    ref=aref,
                    label=ak,
                    kind="EvaluationAttempt",
                    summary=one_line,
                    reader=reader,
                ),
                "evaluation_attempt_ref": aref,
                "variant_run_ref": str(row.variant_run_ref),
                "evaluation_ref": str(row.evaluation_ref),
                "attempt_key": ak,
                "status": pub_status,
                "input_binding_ref": str(row.input_binding_ref),
                "summary": summary_text,
                "one_line": one_line,
                "metrics": metrics_val,
            }
            if eval_verdict:
                entry["verdict"] = eval_verdict
            if getattr(row, "metric_result_ref", None):
                entry["metric_result_ref"] = str(row.metric_result_ref)
            if pub_status == "executed" and total_metrics > _ATTEMPT_METRICS_CAP:
                entry["metrics_truncated"] = True
                entry["metrics_total"] = total_metrics
            if not eval_summary and fallback_art is not None:
                entry["artifact_path"] = fallback_art[0]
                entry["artifact_reader"] = fallback_art[1]
            if aref in snippets_by_ref:
                entry["snippet"] = snippets_by_ref[aref]
            items.append(entry)

        elif section == "metrics":
            mref_id = str(row.metric_result_ref)
            aref = str(row.evaluation_attempt_ref)
            m_info = attempt_mref_map.get(aref)
            raw_tokens = tokens_by_mref.get(m_info[0], {}).get((m_info[1], m_info[2])) if m_info else None
            metrics_map, total_metrics = _bounded_exact_metrics(
                getattr(row, "metrics_json", None),
                raw_result_tokens=raw_tokens,
                cap=_METRICS_SECTION_CAP,
            )
            preview = ", ".join(f"{k}={v}" for k, v in list(metrics_map.items())[:5])
            one_line = compact_one_line(mref_id, preview, max_chars=200)
            reader = canonical_reader("research_graph.formal_results.read", {"ref": mref_id})
            entry = {
                **summary_head(
                    ref=mref_id,
                    label=mref_id,
                    kind="MetricResult",
                    summary=one_line,
                    reader=reader,
                ),
                "metric_result_ref": mref_id,
                "evaluation_attempt_ref": aref,
                "variant_run_ref": str(row.variant_run_ref),
                "evaluation_ref": str(row.evaluation_ref),
                "metrics": metrics_map,
                "one_line": one_line,
            }
            if total_metrics > _METRICS_SECTION_CAP:
                entry["metrics_truncated"] = True
                entry["metrics_total"] = total_metrics
            if mref_id in snippets_by_ref:
                entry["snippet"] = snippets_by_ref[mref_id]
            items.append(entry)

    return items


def _baseline_one_line(item: dict, contract: dict) -> str:
    label = item.get("method_key") or item["baseline_ref"]
    if item.get("method_version"):
        label = f"{label}@{item['method_version']}"
    body = summarize_structured_dict(contract, max_chars=160)
    return compact_one_line(label, body, max_chars=200) or str(item["baseline_ref"])


def _section_row_semantic_fields(section: str, row: Any) -> list[tuple[str, str, int]]:
    if section == "variants":
        return extract_semantic_fields(safe_json_dict(row.recipe_json)) + [("variant_ref", str(row.variant_ref), 1)]
    if section == "evaluations":
        req_metrics = []
        try:
            parsed_req = json.loads(row.required_metrics_json) if row.required_metrics_json else []
            if isinstance(parsed_req, list):
                req_metrics = [(f"required_metric_{idx}", str(k), 2) for idx, k in enumerate(parsed_req)]
        except (TypeError, ValueError):
            req_metrics = []
        return (
            extract_semantic_fields(safe_json_dict(row.protocol_json))
            + req_metrics
            + [("evaluation_ref", str(row.evaluation_ref), 1)]
        )
    if section == "runs":
        fields = extract_semantic_fields(safe_json_dict(row.inputs_json))
        fields.append(("status", str(row.status), 1))
        fields.append(("variant_run_ref", str(row.variant_run_ref), 1))
        return fields
    if section == "attempts":
        fields = extract_semantic_fields(safe_json_dict(row.inputs_json))
        fields.append(("status", _public_attempt_status(row.status), 1))
        fields.append(("evaluation_attempt_ref", str(row.evaluation_attempt_ref), 1))
        if getattr(row, "formal_rejection_code", None):
            fields.append(("formal_rejection_code", str(row.formal_rejection_code), 2))
        if getattr(row, "metrics_json", None):
            fields.extend(extract_semantic_fields(safe_json_dict(row.metrics_json), metric_map=True))
        return fields
    if section == "metrics":
        return (
            extract_semantic_fields(safe_json_dict(row.metrics_json), metric_map=True)
            + [("metric_result_ref", str(row.metric_result_ref), 1)]
        )
    return []


_LEVEL_SPECIFICITY = {
    "baseline": 1,
    "target_commit": 2,
    "variant": 2,
    "evaluation": 3,
    "variant_run": 4,
    "evaluation_attempt": 5,
    "metric_result": 6,
    "artifact": 6,
}

_LEVEL_TO_SECTION = {
    "variant": "variants",
    "variant_run": "runs",
    "evaluation": "evaluations",
    "evaluation_attempt": "attempts",
    "metric_result": "metrics",
    "artifact": "artifacts",
    "target_commit": "artifacts",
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


def _select_matched_hits(nodes, parsed) -> tuple[list[dict[str, object]], int, list[str]]:
    contributing = [n for n in nodes if n["hits"]]
    if not contributing:
        return [], 0, []
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for n in contributing:
        key = (n["level"], n["ref"])
        if key not in unique:
            unique[key] = n
    pool = list(unique.values())
    total_unique = len(pool)
    matched_sec_set = {
        _LEVEL_TO_SECTION[n["level"]]
        for n in pool
        if n["level"] in _LEVEL_TO_SECTION
    }
    matched_sections = [s for s in _SECTION_ORDER if s in matched_sec_set]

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
    return selected, total_unique, matched_sections


def _build_seven_layer_nodes(connection, *, quest_ref=None, baseline_ref=None, method_key=None, parsed):
    where = " WHERE (:quest IS NULL OR b.quest_ref = :quest)"
    params = {"quest": quest_ref, "baseline": baseline_ref, "key": method_key}
    if baseline_ref is not None:
        where += " AND b.baseline_ref = :baseline"
    if method_key is not None:
        where += " AND COALESCE(m.method_key, json_extract(b.forward_contract_json, '$.method_key')) = :key"

    b_rows = connection.execute(text(
        "SELECT b.baseline_ref, b.forward_contract_json, m.method_key, m.method_version, m.method_contract_json "
        "FROM rg_experiment_baselines b LEFT JOIN rg_baseline_method_versions m ON m.baseline_ref = b.baseline_ref"
        + where + " ORDER BY b.baseline_ref"
    ), params).all()
    if not b_rows:
        return {}, {}, {}, {}, {}, {}, {}, {}

    def make_node(level, ref, parent_variant_ref, granularity_note, reader, fields, *, extra_hits=None, extra_fp=0):
        hits, full_phrase = term_hits_for_fields(parsed, fields)
        if extra_hits:
            hits, full_phrase = _merge_term_hit_maps(hits, full_phrase, extra_hits, extra_fp)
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
        contract = safe_json_dict(row.method_contract_json or row.forward_contract_json)
        fields = extract_semantic_fields(contract)
        fields.append(("baseline_ref", b_ref, 1))
        m_key = row.method_key or (contract.get("method_key") if isinstance(contract, dict) else None)
        if m_key:
            fields.append(("method_key", str(m_key), 3))
        if row.method_version:
            fields.append(("method_version", str(row.method_version), 3))
        label = f"{m_key}@{row.method_version}" if (m_key and row.method_version) else str(m_key or b_ref)
        baselines[b_ref] = make_node(
            "baseline", b_ref, None, f"Baseline {label}",
            canonical_reader("research_graph.baselines.read", {"baseline_ref": b_ref}),
            fields,
        )

    child_where = " WHERE (:quest IS NULL OR b.quest_ref = :quest)"
    if baseline_ref is not None:
        child_where += " AND b.baseline_ref = :baseline"
    if method_key is not None:
        child_where += (
            " AND EXISTS (SELECT 1 FROM rg_experiment_baselines b2 "
            "LEFT JOIN rg_baseline_method_versions m2 ON m2.baseline_ref = b2.baseline_ref "
            "WHERE b2.baseline_ref = b.baseline_ref "
            "AND COALESCE(m2.method_key, json_extract(b2.forward_contract_json, '$.method_key')) = :key)"
        )

    variants_by_b: dict[str, list[dict]] = {}
    for row in connection.execute(text(
        "SELECT v.variant_ref, v.baseline_ref, v.recipe_json "
        "FROM rg_experiment_variants v JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY v.variant_ref"
    ), params).all():
        v_ref, b_ref = str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        recipe = safe_json_dict(row.recipe_json)
        brief = summarize_structured_dict(recipe, max_chars=80) or v_ref
        fields = extract_semantic_fields(recipe) + [("variant_ref", v_ref, 1)]
        node = make_node(
            "variant", v_ref, v_ref, f"Variant {v_ref}: {brief}",
            canonical_reader("research_graph.baselines.read", {"baseline_ref": b_ref, "section": "variants", "variant_ref": v_ref}),
            fields,
        )
        variants_by_b.setdefault(b_ref, []).append(node)

    evals_by_v: dict[str, dict[str, dict]] = {}
    for row in connection.execute(text(
        "SELECT e.evaluation_ref, e.variant_ref, v.baseline_ref, p.protocol_json, p.required_metrics_json "
        "FROM rg_evaluations e JOIN rg_protocol_versions p ON p.protocol_version_ref = e.protocol_version_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = e.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY e.evaluation_ref"
    ), params).all():
        e_ref, v_ref, b_ref = str(row.evaluation_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        protocol = safe_json_dict(row.protocol_json)
        fields = extract_semantic_fields(protocol) + [("evaluation_ref", e_ref, 1)]
        node = make_node(
            "evaluation", e_ref, v_ref, f"Evaluation {e_ref} on variant {v_ref}",
            canonical_reader("research_graph.baselines.read", {"baseline_ref": b_ref, "section": "evaluations", "evaluation_ref": e_ref}),
            fields,
        )
        evals_by_v.setdefault(v_ref, {})[e_ref] = node

    # Stream manifests once (incl. Run-only UNION), keeping sibling Runs strictly isolated!
    run_hits_map, eval_hits_map, tc_hits_map = _stream_manifest_hit_states(
        connection, parsed=parsed, quest_ref=quest_ref, baseline_ref=baseline_ref
    )

    runs_by_v: dict[str, list[dict]] = {}
    run_label: dict[str, str] = {}
    for row in connection.execute(text(
        "SELECT r.variant_run_ref, r.variant_ref, v.baseline_ref, r.status, i.inputs_json "
        "FROM rg_variant_runs r JOIN rg_experiment_input_bindings i ON i.binding_ref = r.input_binding_ref "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " AND r.status IN ('executed', 'failed') ORDER BY r.variant_run_ref"
    ), params).all():
        r_ref, v_ref, b_ref = str(row.variant_run_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        inputs = safe_json_dict(row.inputs_json)
        rk = str(inputs.get("run_key") or r_ref)
        run_label[r_ref] = rk
        fields = extract_semantic_fields(inputs)
        fields.append(("status", str(row.status), 1))
        fields.append(("variant_run_ref", r_ref, 1))
        extra_h, extra_fp = run_hits_map.get(r_ref, ({}, 0))
        node = make_node(
            "variant_run", r_ref, v_ref, f"Run {rk} [{row.status}] on variant {v_ref}",
            canonical_reader("research_graph.formal_results.read", {"ref": r_ref}),
            fields,
            extra_hits=extra_h,
            extra_fp=extra_fp,
        )
        runs_by_v.setdefault(v_ref, []).append(node)

    attempts_by_r: dict[str, list[tuple[dict, str]]] = {}
    attempt_label: dict[str, str] = {}
    attempt_rows = [
        row
        for row in connection.execute(text(
            "SELECT a.evaluation_attempt_ref, a.variant_run_ref, a.evaluation_ref, r.variant_ref, v.baseline_ref, "
            "a.status, a.formal_rejection_code, i.inputs_json "
            "FROM rg_evaluation_attempts a JOIN rg_experiment_input_bindings i ON i.binding_ref = a.input_binding_ref "
            "JOIN rg_variant_runs r ON r.variant_run_ref = a.variant_run_ref AND r.status IN ('executed', 'failed') "
            "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
            "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
            + child_where + " AND a.status IN ('measurement_accepted', 'failed') ORDER BY a.evaluation_attempt_ref"
        ), params).all()
        if str(row.baseline_ref) in baselines
    ]
    attempt_inputs_by_ref = {str(row.evaluation_attempt_ref): safe_json_dict(row.inputs_json) for row in attempt_rows}
    attempt_sources_by_ref = (
        _resolve_attempt_manifest_sources(connection, attempt_inputs_by_ref)
        if attempt_inputs_by_ref
        else {}
    )
    for row in attempt_rows:
        a_ref, r_ref, e_ref, v_ref, b_ref = (
            str(row.evaluation_attempt_ref), str(row.variant_run_ref), str(row.evaluation_ref),
            str(row.variant_ref), str(row.baseline_ref),
        )
        inputs = attempt_inputs_by_ref[a_ref]
        ak = str(inputs.get("attempt_key") or a_ref)
        pub_status = _public_attempt_status(row.status)
        attempt_label[a_ref] = ak
        fields = extract_semantic_fields(inputs)
        fields.append(("status", pub_status, 1))
        fields.append(("evaluation_attempt_ref", a_ref, 1))
        if row.formal_rejection_code:
            fields.append(("formal_rejection_code", str(row.formal_rejection_code), 2))
        src = attempt_sources_by_ref.get(a_ref)
        if src is not None:
            extra_h, extra_fp = eval_hits_map.get(src, ({}, 0))
        else:
            mref = str(inputs.get("manifest_ref") or "")
            rk = str(inputs.get("run_key") or run_label.get(r_ref, ""))
            extra_h, extra_fp = eval_hits_map.get((mref, rk, ak), ({}, 0))
        node = make_node(
            "evaluation_attempt", a_ref, v_ref, f"Attempt {ak} [{pub_status}] on run {run_label.get(r_ref, r_ref)}",
            canonical_reader("research_graph.formal_results.read", {"ref": a_ref}),
            fields,
            extra_hits=extra_h,
            extra_fp=extra_fp,
        )
        attempts_by_r.setdefault(r_ref, []).append((node, e_ref))

    metrics_by_a: dict[str, list[dict]] = {}
    for row in connection.execute(text(
        "SELECT mr.metric_result_ref, mr.evaluation_attempt_ref, r.variant_ref, v.baseline_ref, mr.metrics_json "
        "FROM rg_metric_results mr "
        "JOIN rg_evaluation_attempts a ON a.evaluation_attempt_ref = mr.evaluation_attempt_ref AND a.status IN ('measurement_accepted', 'failed') "
        "JOIN rg_variant_runs r ON r.variant_run_ref = a.variant_run_ref AND r.status IN ('executed', 'failed') "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY mr.metric_result_ref"
    ), params).all():
        m_ref, a_ref, v_ref, b_ref = str(row.metric_result_ref), str(row.evaluation_attempt_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        metrics_obj = safe_json_dict(row.metrics_json)
        fields = extract_semantic_fields(metrics_obj, metric_map=True)
        fields.append(("metric_result_ref", m_ref, 1))
        node = make_node(
            "metric_result", m_ref, v_ref, f"Metrics on attempt {attempt_label.get(a_ref, a_ref)}",
            canonical_reader("research_graph.formal_results.read", {"ref": m_ref}),
            fields,
        )
        metrics_by_a.setdefault(a_ref, []).append(node)

    # VariantRun + EvaluationAttempt artifacts (incl. implementation_asset!)
    artifacts_by_subject: dict[tuple[str, str], list[dict]] = {}
    for row in connection.execute(text(
        "SELECT DISTINCT x.role_ref, x.role, x.subject_kind, x.subject_ref, x.version_ref, x.selection_path, "
        "av.display_name, av.provenance_json, r.variant_ref, v.baseline_ref "
        "FROM rg_experiment_asset_roles x JOIN rm_asset_versions av ON av.version_ref = x.version_ref "
        "LEFT JOIN rg_evaluation_attempts a ON x.subject_kind = 'evaluation_attempt' AND a.evaluation_attempt_ref = x.subject_ref AND a.status IN ('measurement_accepted', 'failed') "
        "JOIN rg_variant_runs r ON ("
        "  (x.subject_kind = 'variant_run' AND r.variant_run_ref = x.subject_ref) "
        "  OR (x.subject_kind = 'evaluation_attempt' AND r.variant_run_ref = a.variant_run_ref)"
        ") AND r.status IN ('executed', 'failed') "
        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where + " ORDER BY x.role_ref"
    ), params).all():
        role_ref, v_ref, b_ref = str(row.role_ref), str(row.variant_ref), str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        role_short = _short_role(row.role)
        sel_path = str(row.selection_path) if row.selection_path else None
        fields = [
            ("role", role_short, 3),
            ("raw_role", str(row.role), 2),
            ("display_name", str(row.display_name or ""), 3),
            ("role_ref", role_ref, 1),
        ]
        if sel_path:
            fields.append(("selection_path", sel_path, 2))
        fields.extend(extract_semantic_fields(safe_json_dict(row.provenance_json)))
        r_args: dict[str, object] = {"source_ref": str(row.version_ref), "version_ref": str(row.version_ref)}
        if sel_path:
            r_args["selection_path"] = sel_path
        node = make_node(
            "artifact", role_ref, v_ref,
            f"Artifact {row.display_name} (role={role_short}) on {row.subject_kind} {row.subject_ref}",
            canonical_reader("research_memory.content.read", r_args),
            fields,
        )
        artifacts_by_subject.setdefault((str(row.subject_kind), str(row.subject_ref)), []).append(node)

    # Top-level target_commit nodes & target_commit artifacts attached directly to Baseline (never mixed across sibling Runs!)
    top_level_by_b: dict[str, list[dict]] = {}
    for (b_ref, tc_ref), (t_ref, th, fp) in tc_hits_map.items():
        if b_ref not in baselines or (not th and not fp):
            continue
        top_level_by_b.setdefault(b_ref, []).append({
            "level": "target_commit",
            "ref": tc_ref,
            "parent_variant_ref": None,
            "granularity_note": f"Target commit {tc_ref} on target {t_ref}",
            "reader": canonical_reader("research_graph.target_formal_results.read", {"target_ref": t_ref}),
            "hits": th,
            "full_phrase": fp,
        })

    for row in connection.execute(text(
        "SELECT DISTINCT x.role_ref, x.role, x.subject_ref, x.version_ref, x.selection_path, "
        "av.display_name, av.provenance_json, tc_link.baseline_ref "
        "FROM rg_experiment_asset_roles x "
        "JOIN rm_asset_versions av ON av.version_ref = x.version_ref "
        "JOIN ("
        "  SELECT DISTINCT l.target_commit_ref AS commit_ref, b.baseline_ref "
        "  FROM rg_target_root_formal_entities l "
        "  JOIN rg_variant_runs r ON r.variant_run_ref = l.variant_run_ref AND r.status IN ('executed', 'failed') "
        "  JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "  JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where
        + "  UNION "
        "  SELECT DISTINCT c.commit_ref AS commit_ref, b.baseline_ref "
        "  FROM rg_target_root_unassessed_runs u "
        "  JOIN rg_target_commits c ON c.target_ref = u.target_ref "
        "  JOIN rg_variant_runs r ON r.variant_run_ref = u.variant_run_ref AND r.status IN ('executed', 'failed') "
        "  JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
        "  JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref"
        + child_where
        + ") tc_link ON tc_link.commit_ref = x.subject_ref "
        "WHERE x.subject_kind = 'target_commit' ORDER BY x.role_ref"
    ), params).all():
        b_ref = str(row.baseline_ref)
        if b_ref not in baselines:
            continue
        role_ref = str(row.role_ref)
        role_short = _short_role(row.role)
        sel_path = str(row.selection_path) if row.selection_path else None
        fields = [
            ("role", role_short, 3),
            ("raw_role", str(row.role), 2),
            ("display_name", str(row.display_name or ""), 3),
            ("role_ref", role_ref, 1),
        ]
        if sel_path:
            fields.append(("selection_path", sel_path, 2))
        fields.extend(extract_semantic_fields(safe_json_dict(row.provenance_json)))
        r_args = {"source_ref": str(row.version_ref), "version_ref": str(row.version_ref)}
        if sel_path:
            r_args["selection_path"] = sel_path
        node = make_node(
            "artifact", role_ref, None,
            f"Artifact {row.display_name} (role={role_short}) on target_commit {row.subject_ref}",
            canonical_reader("research_memory.content.read", r_args),
            fields,
        )
        if node["hits"]:
            top_level_by_b.setdefault(b_ref, []).append(node)

    return (
        baselines,
        variants_by_b,
        evals_by_v,
        runs_by_v,
        attempts_by_r,
        metrics_by_a,
        artifacts_by_subject,
        top_level_by_b,
    )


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


def _search_baselines_seven_layers(connection, *, quest_ref=None, method_key=None, parsed):
    (
        baselines,
        variants_by_b,
        evals_by_v,
        runs_by_v,
        attempts_by_r,
        metrics_by_a,
        artifacts_by_subject,
        top_level_by_b,
    ) = _build_seven_layer_nodes(
        connection, quest_ref=quest_ref, method_key=method_key, parsed=parsed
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
        for tc_node in top_level_by_b.get(b_ref, ()):
            branches.append([b_node, tc_node])

        best_score = None
        qualifying_nodes: list[dict[str, Any]] = []
        for branch in branches:
            hits, full_phrase = _merge_branch_hits(branch)
            score = score_from_term_hits(parsed, hits, full_phrase)
            if score is None:
                continue
            qualifying_nodes.extend(branch)
            if best_score is None or score.sort_key > best_score.sort_key:
                best_score = score
        if best_score is not None:
            top_hits, hit_count, matched_sections = _select_matched_hits(qualifying_nodes, parsed)
            ranked.append((search_sort_key(best_score, b_ref), b_ref, top_hits, hit_count, matched_sections))
    ranked.sort(key=lambda entry: entry[0])
    return ranked
