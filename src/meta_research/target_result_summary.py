"""Single read-only source of truth for full Target result summaries & candidate short IDs.

Serves Bundle (`bundle_source_projection`, `bundle_batch_view`), Reasoning
(`context_presentation`, `reasoning_stage`), on-demand discovery
(`target_commit_evidence`), and candidate promotion (`research_graph.candidates.promote`).
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from json.decoder import scanstring
import math
import re
import threading
from types import SimpleNamespace
from typing import Any, Sequence

from sqlalchemy import text


CANDIDATE_ID_PREFIXES: tuple[tuple[str, str, str], ...] = (
    ("dataset_candidates", "datasets", "D"),
    ("environment_candidates", "environments", "E"),
    ("literature_candidates", "literature", "L"),
)
DEFAULT_MAX_FORMAL_RUNS = 25
DEFAULT_NOTE_MAX_CHARS = 2000
DEFAULT_MAX_CANDIDATES_PER_KIND = 20
_COMPACT_MAX_UTF8_BYTES = 4096
_NON_EXECUTED_STATUSES = frozenset({"blocked", "cancelled", "not_executed"})
_MAX_RAW_RESULT_ASSET_BYTES = 4 * 1024 * 1024
_DISPLAY_SUMMARY_CACHE_MAX = 512
_DISPLAY_SUMMARY_CACHE: OrderedDict[tuple[object, ...], dict[str, object]] = OrderedDict()
_DISPLAY_SUMMARY_CACHE_LOCK = threading.Lock()


def _db_cache_identity(database: Any) -> tuple[int, str]:
    engine = getattr(database, "_engine", None)
    url = str(getattr(engine, "url", "")) if engine is not None else ""
    return (id(database), url)


def _display_cache_get(key: tuple[object, ...]) -> dict[str, object] | None:
    with _DISPLAY_SUMMARY_CACHE_LOCK:
        cached = _DISPLAY_SUMMARY_CACHE.get(key)
        if cached is None:
            return None
        _DISPLAY_SUMMARY_CACHE.move_to_end(key)
        return deepcopy(cached)


def _display_cache_put(key: tuple[object, ...], value: dict[str, object]) -> None:
    with _DISPLAY_SUMMARY_CACHE_LOCK:
        _DISPLAY_SUMMARY_CACHE[key] = deepcopy(value)
        _DISPLAY_SUMMARY_CACHE.move_to_end(key)
        while len(_DISPLAY_SUMMARY_CACHE) > _DISPLAY_SUMMARY_CACHE_MAX:
            _DISPLAY_SUMMARY_CACHE.popitem(last=False)


def _canonical_bytes(value: object) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )


def _trim_text(value: object, max_chars: int) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) <= max_chars:
        return stripped
    return stripped[: max(1, max_chars - 1)].rstrip() + "…"


def _bound_metric_value(value: object, *, max_bytes: int) -> object:
    """Keep exact numbers/bools/None untouched; bound oversized strings or nested values."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        if len(raw) <= max_bytes:
            return value
        preview = raw[: max(1, max_bytes - 3)].decode("utf-8", errors="ignore").rstrip() + "…"
        return {"truncated": True, "preview": preview, "source_utf8_bytes": len(raw)}
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    raw = serialized.encode("utf-8")
    if len(raw) <= max_bytes:
        return deepcopy(value)
    preview = raw[: max(1, max_bytes - 3)].decode("utf-8", errors="ignore").rstrip() + "…"
    return {"truncated": True, "preview": preview, "source_utf8_bytes": len(raw)}


def _bound_utf8_text(text_value: str, *, max_bytes: int) -> str:
    raw = text_value.encode("utf-8")
    if len(raw) <= max_bytes:
        return text_value
    return raw[: max(1, max_bytes - 3)].decode("utf-8", errors="ignore").rstrip() + "…"


def _value_to_exact_text(value: object, *, max_bytes: int = 256) -> str:
    """Format a pre-parsed or raw-token metric value as an exact display string without float rounding."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _bound_utf8_text(value, max_bytes=max_bytes)
    if isinstance(value, (int, float)):
        return str(value)
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _bound_utf8_text(serialized, max_bytes=max_bytes)


_JSON_WS_RE = re.compile(r"[ \t\n\r]*")
_JSON_NUMBER_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _skip_ws(raw: str, idx: int) -> int:
    match = _JSON_WS_RE.match(raw, idx)
    return match.end() if match is not None else idx


def _parse_raw_json_value(
    raw: str, idx: int, *, top_level: bool = False
) -> tuple[str, int]:
    """Compact one raw JSON value starting at `idx`, preserving numeric tokens verbatim.

    Unlike `json.loads(..., parse_float=str)`, numbers inside arrays and objects stay
    unquoted JSON numbers (e.g. `[1,2.5]`, `{"lo":0.3340}`) while scalar strings at
    top level return their decoded text.
    """
    idx = _skip_ws(raw, idx)
    if idx >= len(raw):
        raise ValueError("unexpected_eof")
    ch = raw[idx]
    if ch == '"':
        decoded, end = scanstring(raw, idx + 1)
        return (decoded if top_level else raw[idx:end]), end
    if ch == "[":
        idx = _skip_ws(raw, idx + 1)
        items: list[str] = []
        if idx < len(raw) and raw[idx] == "]":
            return "[]", idx + 1
        while True:
            item_raw, idx = _parse_raw_json_value(raw, idx, top_level=False)
            items.append(item_raw)
            idx = _skip_ws(raw, idx)
            if idx >= len(raw):
                raise ValueError("unterminated_array")
            if raw[idx] == "]":
                return "[" + ",".join(items) + "]", idx + 1
            if raw[idx] != ",":
                raise ValueError("expected_comma_in_array")
            idx += 1
    if ch == "{":
        idx = _skip_ws(raw, idx + 1)
        pairs: list[str] = []
        if idx < len(raw) and raw[idx] == "}":
            return "{}", idx + 1
        while True:
            idx = _skip_ws(raw, idx)
            if idx >= len(raw) or raw[idx] != '"':
                raise ValueError("expected_object_key")
            key_start = idx
            _, idx = scanstring(raw, idx + 1)
            key_raw = raw[key_start:idx]
            idx = _skip_ws(raw, idx)
            if idx >= len(raw) or raw[idx] != ":":
                raise ValueError("expected_colon")
            val_raw, idx = _parse_raw_json_value(raw, idx + 1, top_level=False)
            pairs.append(f"{key_raw}:{val_raw}")
            idx = _skip_ws(raw, idx)
            if idx >= len(raw):
                raise ValueError("unterminated_object")
            if raw[idx] == "}":
                return "{" + ",".join(pairs) + "}", idx + 1
            if raw[idx] != ",":
                raise ValueError("expected_comma_in_object")
            idx += 1
    if raw.startswith("true", idx):
        return "true", idx + 4
    if raw.startswith("false", idx):
        return "false", idx + 5
    if raw.startswith("null", idx):
        return "null", idx + 4
    num_match = _JSON_NUMBER_RE.match(raw, idx)
    if num_match is not None:
        return num_match.group(0), num_match.end()
    raise ValueError("invalid_json_token")


def _extract_raw_json_object_entries(
    raw: str, idx: int = 0
) -> tuple[list[tuple[str, str, int, int]], int]:
    """Parse a raw JSON object into ordered `(decoded_key, raw_display_val, val_start, val_end)`."""
    idx = _skip_ws(raw, idx)
    if idx >= len(raw) or raw[idx] != "{":
        raise ValueError("expected_object")
    idx = _skip_ws(raw, idx + 1)
    entries: list[tuple[str, str, int, int]] = []
    if idx < len(raw) and raw[idx] == "}":
        return entries, idx + 1
    while True:
        idx = _skip_ws(raw, idx)
        if idx >= len(raw) or raw[idx] != '"':
            raise ValueError("expected_object_key")
        key, idx = scanstring(raw, idx + 1)
        idx = _skip_ws(raw, idx)
        if idx >= len(raw) or raw[idx] != ":":
            raise ValueError("expected_colon")
        val_start = _skip_ws(raw, idx + 1)
        val_display, val_end = _parse_raw_json_value(raw, val_start, top_level=True)
        entries.append((key, val_display, val_start, val_end))
        idx = _skip_ws(raw, val_end)
        if idx >= len(raw):
            raise ValueError("unterminated_object")
        if raw[idx] == "}":
            return entries, idx + 1
        if raw[idx] != ",":
            raise ValueError("expected_comma")
        idx += 1


def _extract_raw_json_array_spans(raw: str, idx: int) -> tuple[list[tuple[int, int]], int]:
    """Return `(start, end)` character spans for each element of a raw JSON array."""
    idx = _skip_ws(raw, idx)
    if idx >= len(raw) or raw[idx] != "[":
        raise ValueError("expected_array")
    idx = _skip_ws(raw, idx + 1)
    spans: list[tuple[int, int]] = []
    if idx < len(raw) and raw[idx] == "]":
        return spans, idx + 1
    while True:
        elem_start = _skip_ws(raw, idx)
        _, elem_end = _parse_raw_json_value(raw, elem_start, top_level=False)
        spans.append((elem_start, elem_end))
        idx = _skip_ws(raw, elem_end)
        if idx >= len(raw):
            raise ValueError("unterminated_array")
        if raw[idx] == "]":
            return spans, idx + 1
        if raw[idx] != ",":
            raise ValueError("expected_comma")
        idx += 1


def _tokens_represent_same_value(raw_token: str, stored_token: str) -> bool:
    """Return True when a verified raw JSON token represents the same value as a stored token.

    Handles trailing zeros (`0.3340` vs `0.334`), IEEE-754 float64 rounding of long decimals
    (`0.12345678901234567890` vs `0.12345678901234568`), scientific notation, large integers,
    and structured JSON arrays/objects (`[1,2.50]` vs `[1,2.5]`).
    """
    if raw_token == stored_token:
        return True
    try:
        dec_raw = Decimal(raw_token)
        dec_stored = Decimal(stored_token)
        if dec_raw == dec_stored:
            return True
        f_raw = float(dec_raw)
        f_stored = float(dec_stored)
        if math.isfinite(f_raw) and math.isfinite(f_stored) and f_raw == f_stored:
            return True
        return False
    except (InvalidOperation, ValueError, OverflowError):
        pass
    if (
        (raw_token.startswith("[") and stored_token.startswith("["))
        or (raw_token.startswith("{") and stored_token.startswith("{"))
    ):
        try:
            return json.loads(raw_token) == json.loads(stored_token)
        except (TypeError, ValueError):
            return False
    return False


def _extract_raw_result_metric_tokens(
    raw_result_document_json: str | None,
    *,
    max_value_bytes: int = 256,
) -> dict[tuple[str, str], dict[str, str]]:
    """Extract exact raw JSON tokens for each `(run_key, attempt_key)` evaluation metric."""
    if not isinstance(raw_result_document_json, str) or not raw_result_document_json.strip():
        return {}
    try:
        top_entries, _ = _extract_raw_json_object_entries(raw_result_document_json)
    except ValueError:
        return {}
    formal_runs_span = next(
        ((vs, ve) for k, _vd, vs, ve in top_entries if k == "formal_runs"),
        None,
    )
    if formal_runs_span is None:
        return {}
    try:
        run_spans, _ = _extract_raw_json_array_spans(raw_result_document_json, formal_runs_span[0])
    except ValueError:
        return {}
    tokens: dict[tuple[str, str], dict[str, str]] = {}
    for run_start, _run_end in run_spans:
        try:
            run_entries, _ = _extract_raw_json_object_entries(raw_result_document_json, run_start)
        except ValueError:
            continue
        run_key: str | None = None
        evals_start: int | None = None
        for k, vd, vs, _ve in run_entries:
            if k == "run_key" and raw_result_document_json[vs : vs + 1] == '"' and vd.strip():
                run_key = vd.strip()
            elif k == "evaluations":
                evals_start = vs
        if not run_key or evals_start is None:
            continue
        try:
            eval_spans, _ = _extract_raw_json_array_spans(raw_result_document_json, evals_start)
        except ValueError:
            continue
        for eval_start, _eval_end in eval_spans:
            try:
                eval_entries, _ = _extract_raw_json_object_entries(
                    raw_result_document_json, eval_start
                )
            except ValueError:
                continue
            attempt_key: str | None = None
            metrics_start: int | None = None
            for k, vd, vs, _ve in eval_entries:
                if k == "attempt_key" and raw_result_document_json[vs : vs + 1] == '"' and vd.strip():
                    attempt_key = vd.strip()
                elif k == "metrics":
                    metrics_start = vs
            if not attempt_key or metrics_start is None:
                continue
            try:
                metric_entries, _ = _extract_raw_json_object_entries(
                    raw_result_document_json, metrics_start
                )
            except ValueError:
                continue
            tokens[(run_key, attempt_key)] = {
                k: _bound_utf8_text(vd, max_bytes=max_value_bytes)
                for k, vd, _vs, _ve in metric_entries
            }
    return tokens


def _extract_exact_metric_pairs(
    raw_metrics_json: str | None,
    *,
    fallback_dict: dict[str, object] | None = None,
    raw_result_tokens: dict[str, str] | None = None,
    max_keys: int = 64,
    max_value_bytes: int = 256,
) -> list[dict[str, str]]:
    """Return ordered `[{key, value_text}]` preserving exact raw JSON tokens without float rounding."""
    ordered_items: list[tuple[str, str]] = []
    if isinstance(raw_metrics_json, str) and raw_metrics_json.strip():
        try:
            raw_entries, _ = _extract_raw_json_object_entries(raw_metrics_json)
            for key, val_display, _vs, _ve in raw_entries[:max_keys]:
                ordered_items.append((key, _bound_utf8_text(val_display, max_bytes=max_value_bytes)))
        except ValueError:
            ordered_items = []
    if not ordered_items and isinstance(fallback_dict, dict):
        for key, val in list(fallback_dict.items())[:max_keys]:
            ordered_items.append((str(key), _value_to_exact_text(val, max_bytes=max_value_bytes)))
    pairs: list[dict[str, str]] = []
    for key_str, value_text in ordered_items:
        if raw_result_tokens and key_str in raw_result_tokens:
            candidate = raw_result_tokens[key_str]
            if _tokens_represent_same_value(candidate, value_text):
                value_text = candidate
        pairs.append({"key": key_str, "value_text": value_text})
    return pairs


def _read_immutable_result_asset_text(manifest_reader: Any, manifest: Any) -> str | None:
    """Read hash-verified raw UTF-8 JSON bytes of the immutable `role == 'result'` asset."""
    asset_memory = getattr(manifest_reader, "_asset_memory", None)
    if asset_memory is None or manifest is None:
        return None
    result_entry = next(
        (
            entry
            for entry in (getattr(manifest, "entries", ()) or ())
            if getattr(entry, "role", None) == "result"
            and getattr(entry, "artifact_kind", None) == "file"
        ),
        None,
    )
    if result_entry is None:
        return None
    byte_count = getattr(result_entry, "byte_count", None)
    if isinstance(byte_count, int) and byte_count > _MAX_RAW_RESULT_ASSET_BYTES:
        return None
    binding = getattr(result_entry, "binding", None)
    version_ref = getattr(binding, "version_ref", None)
    expected_hash = getattr(binding, "content_hash", None)
    if not isinstance(version_ref, str) or not version_ref:
        return None
    try:
        read_text = getattr(asset_memory, "read_asset_entry_text", None)
        describe = getattr(asset_memory, "describe_asset_export", None)
        if callable(read_text) and callable(describe):
            desc = describe(version_ref)
            desc_size = getattr(desc, "byte_count", None)
            if (
                getattr(desc, "kind", None) == "file"
                and (not expected_hash or getattr(desc, "content_hash", None) == expected_hash)
                and (not isinstance(desc_size, int) or desc_size <= _MAX_RAW_RESULT_ASSET_BYTES)
            ):
                body = read_text(version_ref, entry_path=None)
                if isinstance(body, str) and (
                    not expected_hash
                    or hashlib.sha256(body.encode("utf-8")).hexdigest() == expected_hash
                ):
                    return body
        materialize = getattr(asset_memory, "materialize_asset", None)
        if callable(materialize):
            raw = materialize(version_ref).content
            if isinstance(raw, (bytes, bytearray)) and len(raw) <= _MAX_RAW_RESULT_ASSET_BYTES:
                if not expected_hash or hashlib.sha256(raw).hexdigest() == expected_hash:
                    return raw.decode("utf-8")
    except Exception:
        return None
    return None


def _resolve_method_label(
    *,
    run_key: str | None,
    attempt_key: str | None,
    recipe_json: str | None,
    forward_contract_json: str | None,
    doc_run: dict[str, object] | None,
) -> str:
    """Resolve a human-readable method/variant label deterministically from immutable records."""
    candidates: list[str] = []
    if isinstance(doc_run, dict):
        for field in ("method_label", "label", "variant_label"):
            val = _trim_text(doc_run.get(field), 120)
            if val:
                candidates.append(val)
        vr = doc_run.get("variant_recipe")
        if isinstance(vr, dict):
            for field in ("variant_key", "label", "name", "method_key"):
                val = _trim_text(vr.get(field), 120)
                if val:
                    candidates.append(val)
    if isinstance(recipe_json, str) and recipe_json.strip():
        try:
            recipe = json.loads(recipe_json)
        except (TypeError, ValueError):
            recipe = None
        if isinstance(recipe, dict):
            for field in ("variant_key", "label", "name", "method_key"):
                val = _trim_text(recipe.get(field), 120)
                if val:
                    candidates.append(val)
    if isinstance(forward_contract_json, str) and forward_contract_json.strip():
        try:
            fc = json.loads(forward_contract_json)
        except (TypeError, ValueError):
            fc = None
        if isinstance(fc, dict):
            mk = _trim_text(fc.get("method_key") or fc.get("baseline_key") or fc.get("name"), 100)
            mv = _trim_text(fc.get("method_version"), 40)
            if mk and mv:
                candidates.append(f"{mk} ({mv})")
            elif mk:
                candidates.append(mk)
    if attempt_key and attempt_key not in {"primary", "default"}:
        if run_key and run_key != attempt_key:
            candidates.append(attempt_key)
        else:
            candidates.append(attempt_key)
    if run_key:
        candidates.append(run_key)
    return candidates[0] if candidates else (attempt_key or "未命名运行")


def _bound_metrics_dict(metrics: dict[str, object], *, max_value_bytes: int, max_keys: int = 64) -> dict[str, object]:
    bounded: dict[str, object] = {}
    items = list(metrics.items())
    for key, val in items[:max_keys]:
        bounded[str(key)] = _bound_metric_value(val, max_bytes=max_value_bytes)
    if len(items) > max_keys:
        bounded["_truncated_metric_count"] = len(items) - max_keys
    return bounded


def assign_candidate_short_ids(
    source: dict[str, object] | None,
) -> dict[str, list[dict[str, object]]]:
    """Deterministically assign D1..Dn / E1..En / L1..Ln in exact manifest declaration order.

    Generated `candidate_id` ALWAYS overrides any declaration-supplied key.
    Both T2-D3 (display projection) and T2-D4 (research_graph.candidates.promote)
    MUST call this function so short IDs are 100% identical across display and write.
    """
    payload = source if isinstance(source, dict) else {}
    indexed: dict[str, list[dict[str, object]]] = {
        "datasets": [],
        "environments": [],
        "literature": [],
    }
    for source_field, output_key, prefix in CANDIDATE_ID_PREFIXES:
        raw_items = payload.get(source_field)
        if not isinstance(raw_items, (list, tuple)):
            continue
        entries: list[dict[str, object]] = []
        for idx, item in enumerate(raw_items, start=1):
            if not isinstance(item, dict):
                continue
            entries.append({**item, "candidate_id": f"{prefix}{idx}"})
        indexed[output_key] = entries
    return indexed


def summarize_candidates_for_model(
    source: dict[str, object] | None,
    *,
    max_per_kind: int = DEFAULT_MAX_CANDIDATES_PER_KIND,
) -> dict[str, object]:
    """Return bounded, noise-free (zero hash/receipt/asset_binding) candidate short cards."""
    indexed = assign_candidate_short_ids(source)
    counts = {key: len(items) for key, items in indexed.items()}
    truncated = any(count > max_per_kind for count in counts.values())

    datasets = [
        {
            "candidate_id": item["candidate_id"],
            "name": _trim_text(item.get("name"), 160) or "",
            "artifact_path": str(item.get("artifact_path") or ""),
            "purpose": _trim_text(item.get("purpose"), 240) or "",
        }
        for item in indexed["datasets"][:max_per_kind]
    ]
    environments = [
        {
            "candidate_id": item["candidate_id"],
            "name": _trim_text(item.get("name"), 160) or "",
            "artifact_path": str(item.get("artifact_path") or ""),
            "purpose": _trim_text(item.get("purpose"), 240) or "",
        }
        for item in indexed["environments"][:max_per_kind]
    ]
    literature: list[dict[str, object]] = []
    for item in indexed["literature"][:max_per_kind]:
        card: dict[str, object] = {
            "candidate_id": item["candidate_id"],
            "title": _trim_text(item.get("title"), 180) or "",
            "source": _trim_text(item.get("source"), 160) or "",
            "fulltext_status": str(item.get("fulltext_status") or ""),
            "reading_summary": _trim_text(item.get("reading_summary"), 240) or "",
        }
        if isinstance(item.get("artifact_path"), str) and item["artifact_path"].strip():
            card["artifact_path"] = item["artifact_path"]
        if isinstance(item.get("record_ref"), str) and item["record_ref"].strip():
            card["record_ref"] = item["record_ref"]
        literature.append(card)

    return {
        "datasets": datasets,
        "environments": environments,
        "literature": literature,
        "counts": counts,
        "truncated": truncated,
        "promote_operation": "research_graph.candidates.promote",
    }


def _project_research_notes(
    raw_notes: Sequence[dict[str, object]] | None,
    *,
    note_max_chars: int,
    max_notes: int = 2,
) -> list[dict[str, object]]:
    if not raw_notes:
        return []
    ordered = sorted(
        (item for item in raw_notes if isinstance(item, dict)),
        key=lambda item: (
            0 if item.get("entry_path") == "research-note.md" else 1,
            0 if item.get("kind") == "research_note" else 1,
            str(item.get("declared_relative_path") or ""),
        ),
    )
    projected: list[dict[str, object]] = []
    for note in ordered[:max_notes]:
        summary_block = note.get("summary") if isinstance(note.get("summary"), dict) else {}
        raw_text = summary_block.get("text") if isinstance(summary_block.get("text"), str) else ""
        excerpt = _trim_text(raw_text, note_max_chars) or ""
        source_truncated = bool(summary_block.get("truncated")) or len(raw_text.strip()) > note_max_chars
        card: dict[str, object] = {
            "kind": note.get("kind"),
            "declared_relative_path": note.get("declared_relative_path"),
            "entry_path": note.get("entry_path"),
            "excerpt": excerpt,
            "source_utf8_bytes": note.get("source_utf8_bytes"),
            "truncated": source_truncated,
        }
        version_ref = note.get("version_ref")
        if isinstance(version_ref, str) and version_ref:
            args: dict[str, object] = {
                "source_ref": version_ref,
                "version_ref": version_ref,
            }
            entry_path = note.get("entry_path")
            if isinstance(entry_path, str) and entry_path:
                args["entry_path"] = entry_path
            card["reader"] = {
                "operation_id": "research_memory.content.read",
                "arguments": args,
            }
        projected.append(card)
    return projected


def _query_immutable_formal_runs(
    connection,
    target_ref: str,
    *,
    result_document: dict[str, object] | None,
    run_summary_cap: int,
    metric_value_max_bytes: int,
    include_display_fields: bool = False,
    raw_result_document_json: str | None = None,
    manifest_reader: Any | None = None,
) -> list[dict[str, object]]:
    """Read ONLY immutable committed formal-entity tables (ZERO mutable attribution reads)."""
    from meta_research.formal_entities import _qualitative_evaluations_by_key

    qual_cache: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    src_tokens_cache: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
    raw_tokens_by_key = (
        _extract_raw_result_metric_tokens(raw_result_document_json)
        if include_display_fields
        else {}
    )
    doc_runs_by_key: dict[str, dict[str, object]] = {}
    if include_display_fields and isinstance(result_document, dict):
        for raw_run in result_document.get("formal_runs") or ():
            if isinstance(raw_run, dict) and isinstance(raw_run.get("run_key"), str):
                doc_runs_by_key[raw_run["run_key"].strip()] = raw_run
    local_qual = (
        _qualitative_evaluations_by_key(json.dumps(result_document, ensure_ascii=False))
        if isinstance(result_document, dict)
        else {}
    )

    linked_rows = connection.execute(
        text(
            "SELECT e.ordinal, e.run_key, e.attempt_key, e.variant_run_ref, "
            "       e.evaluation_attempt_ref, e.metric_result_ref, "
            "       vr.status AS run_status, ea.status AS eval_status, "
            "       mr.metrics_json AS metrics_json, "
            "       eb.inputs_json AS eval_inputs_json, "
            "       ev.recipe_json AS recipe_json, "
            "       bl.forward_contract_json AS forward_contract_json "
            "FROM rg_target_root_formal_entities e "
            "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
            "LEFT JOIN rg_variant_runs vr ON vr.variant_run_ref = e.variant_run_ref "
            "LEFT JOIN rg_experiment_variants ev ON ev.variant_ref = vr.variant_ref "
            "LEFT JOIN rg_experiment_baselines bl ON bl.baseline_ref = ev.baseline_ref "
            "LEFT JOIN rg_evaluation_attempts ea ON ea.evaluation_attempt_ref = e.evaluation_attempt_ref "
            "LEFT JOIN rg_metric_results mr ON mr.metric_result_ref = e.metric_result_ref "
            "LEFT JOIN rg_experiment_input_bindings eb ON eb.binding_ref = ea.input_binding_ref "
            "WHERE m.target_ref = :target_ref "
            "ORDER BY e.ordinal ASC, e.link_ref ASC"
        ),
        {"target_ref": target_ref},
    ).all()

    runs: list[dict[str, object]] = []
    seen_variant_runs: set[str] = set()
    for row in linked_rows:
        if row.variant_run_ref:
            seen_variant_runs.add(str(row.variant_run_ref))
        metrics_dict = None
        if row.metrics_json:
            try:
                parsed_metrics = json.loads(str(row.metrics_json))
                if isinstance(parsed_metrics, dict):
                    metrics_dict = _bound_metrics_dict(
                        parsed_metrics, max_value_bytes=metric_value_max_bytes
                    )
            except (TypeError, ValueError):
                metrics_dict = None

        qual_entry: dict[str, str] | None = None
        run_key = str(row.run_key) if row.run_key is not None else None
        attempt_key = str(row.attempt_key) if row.attempt_key is not None else None
        eval_inputs: dict[str, object] | None = None
        if row.eval_inputs_json:
            try:
                parsed_ei = json.loads(str(row.eval_inputs_json))
                if isinstance(parsed_ei, dict):
                    eval_inputs = parsed_ei
            except (TypeError, ValueError):
                eval_inputs = None
        src_manifest_ref = (
            eval_inputs.get("manifest_ref")
            if isinstance(eval_inputs, dict)
            else None
        )
        src_run_key = str(eval_inputs.get("run_key") or run_key) if isinstance(eval_inputs, dict) and run_key else run_key
        src_attempt_key = str(eval_inputs.get("attempt_key") or attempt_key) if isinstance(eval_inputs, dict) and attempt_key else attempt_key

        if run_key and attempt_key:
            qual_entry = local_qual.get((run_key, attempt_key))
            if qual_entry is None and isinstance(src_manifest_ref, str) and src_manifest_ref:
                if src_manifest_ref not in qual_cache:
                    src_json = connection.execute(
                        text(
                            "SELECT result_document_json FROM rm_target_root_completion_manifests "
                            "WHERE manifest_ref = :mref"
                        ),
                        {"mref": src_manifest_ref},
                    ).scalar_one_or_none()
                    qual_cache[src_manifest_ref] = (
                        _qualitative_evaluations_by_key(str(src_json))
                        if isinstance(src_json, str)
                        else {}
                    )
                if src_run_key and src_attempt_key:
                    qual_entry = qual_cache[src_manifest_ref].get((src_run_key, src_attempt_key))

        entry: dict[str, object] = {
            "ordinal": int(row.ordinal) if row.ordinal is not None else None,
            "run_key": run_key,
            "attempt_key": attempt_key,
            "variant_run_ref": str(row.variant_run_ref) if row.variant_run_ref else None,
            "evaluation_attempt_ref": str(row.evaluation_attempt_ref) if row.evaluation_attempt_ref else None,
            "metric_result_ref": str(row.metric_result_ref) if row.metric_result_ref else None,
            "run_status": str(row.run_status) if row.run_status else None,
            "evaluation_status": str(row.eval_status) if row.eval_status else None,
        }
        if metrics_dict is not None:
            entry["metrics"] = metrics_dict
        if include_display_fields:
            raw_tokens_for_eval = (
                raw_tokens_by_key.get((run_key, attempt_key))
                if run_key and attempt_key
                else None
            )
            if (
                raw_tokens_for_eval is None
                and isinstance(src_manifest_ref, str)
                and src_manifest_ref
                and src_run_key
                and src_attempt_key
            ):
                if src_manifest_ref not in src_tokens_cache:
                    src_raw_text: str | None = None
                    if manifest_reader is not None:
                        src_manifest = manifest_reader.query(src_manifest_ref)
                        if src_manifest is not None:
                            src_raw_text = _read_immutable_result_asset_text(
                                manifest_reader, src_manifest
                            )
                    if src_raw_text is None:
                        src_raw_json = connection.execute(
                            text(
                                "SELECT result_document_json FROM rm_target_root_completion_manifests "
                                "WHERE manifest_ref = :mref"
                            ),
                            {"mref": src_manifest_ref},
                        ).scalar_one_or_none()
                        if isinstance(src_raw_json, str):
                            src_raw_text = src_raw_json
                    src_tokens_cache[src_manifest_ref] = _extract_raw_result_metric_tokens(
                        src_raw_text
                    )
                raw_tokens_for_eval = src_tokens_cache[src_manifest_ref].get(
                    (src_run_key, src_attempt_key)
                )
            entry["_method_label"] = _resolve_method_label(
                run_key=run_key,
                attempt_key=attempt_key,
                recipe_json=str(row.recipe_json) if row.recipe_json else None,
                forward_contract_json=(
                    str(row.forward_contract_json) if row.forward_contract_json else None
                ),
                doc_run=doc_runs_by_key.get(run_key) if run_key else None,
            )
            entry["_metrics_pairs"] = _extract_exact_metric_pairs(
                str(row.metrics_json) if row.metrics_json else None,
                fallback_dict=metrics_dict,
                raw_result_tokens=raw_tokens_for_eval,
                max_value_bytes=min(metric_value_max_bytes, 256),
            )
        if isinstance(qual_entry, dict):
            summary = _trim_text(qual_entry.get("summary"), run_summary_cap)
            if summary is not None:
                entry["summary"] = summary
            verdict = _trim_text(qual_entry.get("verdict"), 128)
            if verdict is not None:
                entry["verdict"] = verdict
        runs.append(entry)

    # Immutable run-only formal runs (without evaluations).
    unassessed_rows = connection.execute(
        text(
            "SELECT u.run_key, u.variant_run_ref, vr.status AS run_status, "
            "       ev.recipe_json AS recipe_json, bl.forward_contract_json AS forward_contract_json "
            "FROM rg_target_root_unassessed_runs u "
            "LEFT JOIN rg_variant_runs vr ON vr.variant_run_ref = u.variant_run_ref "
            "LEFT JOIN rg_experiment_variants ev ON ev.variant_ref = vr.variant_ref "
            "LEFT JOIN rg_experiment_baselines bl ON bl.baseline_ref = ev.baseline_ref "
            "WHERE u.target_ref = :target_ref "
            "ORDER BY u.association_ref ASC"
        ),
        {"target_ref": target_ref},
    ).all()
    for urow in unassessed_rows:
        vr_ref = str(urow.variant_run_ref) if urow.variant_run_ref else None
        if vr_ref and vr_ref in seen_variant_runs:
            continue
        u_run_key = str(urow.run_key) if urow.run_key is not None else None
        unassessed_entry: dict[str, object] = {
            "ordinal": len(runs),
            "run_key": u_run_key,
            "attempt_key": None,
            "variant_run_ref": vr_ref,
            "evaluation_attempt_ref": None,
            "metric_result_ref": None,
            "run_status": str(urow.run_status) if urow.run_status else None,
            "evaluation_status": None,
        }
        if include_display_fields:
            unassessed_entry["_method_label"] = _resolve_method_label(
                run_key=u_run_key,
                attempt_key=None,
                recipe_json=str(urow.recipe_json) if urow.recipe_json else None,
                forward_contract_json=(
                    str(urow.forward_contract_json) if urow.forward_contract_json else None
                ),
                doc_run=doc_runs_by_key.get(u_run_key) if u_run_key else None,
            )
            unassessed_entry["_metrics_pairs"] = []
        runs.append(unassessed_entry)
    return runs


def _extract_non_executed_runs(
    result_document: dict[str, object] | None,
    *,
    reason_cap: int,
    max_items: int | None = 10,
) -> list[dict[str, object]]:
    if not isinstance(result_document, dict):
        return []
    raw_runs = result_document.get("formal_runs")
    if not isinstance(raw_runs, list):
        return []
    non_executed: list[dict[str, object]] = []
    for item in raw_runs:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status in _NON_EXECUTED_STATUSES:
            entry: dict[str, object] = {"status": str(status)}
            if isinstance(item.get("run_key"), str) and item["run_key"].strip():
                entry["run_key"] = item["run_key"].strip()
            reason = _trim_text(
                item.get("reason") or item.get("summary") or item.get("notes"),
                reason_cap,
            )
            if reason is not None:
                entry["reason"] = reason
            non_executed.append(entry)
            if max_items is not None and len(non_executed) >= max_items:
                break
            continue
        raw_evals = item.get("evaluations")
        if isinstance(raw_evals, list):
            for ev in raw_evals:
                if not isinstance(ev, dict):
                    continue
                ev_status = ev.get("status")
                if ev_status not in _NON_EXECUTED_STATUSES:
                    continue
                ev_entry: dict[str, object] = {"status": str(ev_status)}
                if isinstance(item.get("run_key"), str) and item["run_key"].strip():
                    ev_entry["run_key"] = item["run_key"].strip()
                if isinstance(ev.get("attempt_key"), str) and ev["attempt_key"].strip():
                    ev_entry["attempt_key"] = ev["attempt_key"].strip()
                ev_reason = _trim_text(
                    ev.get("reason") or ev.get("summary") or ev.get("notes"),
                    reason_cap,
                )
                if ev_reason is not None:
                    ev_entry["reason"] = ev_reason
                non_executed.append(ev_entry)
                if max_items is not None and len(non_executed) >= max_items:
                    break
            if max_items is not None and len(non_executed) >= max_items:
                break
    return non_executed


def _extract_fallback_metrics_from_commit(
    commit: Any,
    *,
    metric_value_max_bytes: int,
) -> list[dict[str, object]]:
    """Handle native v3 (`formal_metric`) and synthetic commits cleanly without raising."""
    closure = getattr(commit, "closure", None)
    if not isinstance(closure, dict):
        return []
    metrics_doc = None
    try:
        from meta_research.target_commit_evidence import _target_commit_metric_document

        metrics_doc = _target_commit_metric_document(commit)
    except Exception:
        metrics_doc = None
    if metrics_doc is None:
        raw_fm = closure.get("formal_metric")
        if isinstance(raw_fm, dict) and isinstance(raw_fm.get("metrics"), dict):
            metrics_doc = raw_fm
        elif isinstance(closure.get("metric_result"), dict) and isinstance(
            closure["metric_result"].get("metrics"), dict
        ):
            metrics_doc = closure["metric_result"]
        elif isinstance(closure.get("root_measurement"), dict) and isinstance(
            closure["root_measurement"].get("metrics"), dict
        ):
            metrics_doc = closure["root_measurement"]
    if not isinstance(metrics_doc, dict) or not isinstance(metrics_doc.get("metrics"), dict):
        return []
    return [
        {
            "ordinal": 0,
            "run_key": "primary",
            "attempt_key": "primary",
            "variant_run_ref": None,
            "evaluation_attempt_ref": getattr(commit, "evaluation_attempt_ref", None),
            "metric_result_ref": metrics_doc.get("metric_result_ref"),
            "run_status": "executed",
            "evaluation_status": "measurement_accepted",
            "metrics": _bound_metrics_dict(
                metrics_doc["metrics"], max_value_bytes=metric_value_max_bytes
            ),
        }
    ]


def project_target_result_summary(
    research_graph: Any | None,
    *,
    target_ref: str,
    commit_ref: str | None = None,
    commit: Any | None = None,
    max_runs: int = DEFAULT_MAX_FORMAL_RUNS,
    note_max_chars: int = DEFAULT_NOTE_MAX_CHARS,
    compact: bool = False,
) -> dict[str, object]:
    """Build a deterministic, bounded, noise-free summary of a Target's committed results.

    Reads ONLY immutable committed tables (`rg_target_root_measurements`,
    `rg_target_root_formal_entities`, `rg_variant_runs`, `rg_evaluation_attempts`,
    `rg_metric_results`, `rg_target_root_unassessed_runs`, `rg_target_commits`,
    and the immutable RM completion manifest) — NEVER mutable attribution tables.
    """
    if compact:
        max_runs = min(max_runs, 12)
        note_max_chars = min(note_max_chars, 600)
        max_cands = 6
        notes_cap = 400
        summary_cap = 300
        run_summary_cap = 240
        metric_value_max_bytes = 256
    else:
        max_cands = DEFAULT_MAX_CANDIDATES_PER_KIND
        notes_cap = 1200
        summary_cap = 1200
        run_summary_cap = 600
        metric_value_max_bytes = 1024

    formal_runs: list[dict[str, object]] = []
    result_document: dict[str, object] | None = None
    raw_research_notes: list[dict[str, object]] = []
    resolved_commit_ref = commit_ref or (getattr(commit, "commit_ref", None) if commit is not None else None)
    result_disposition = getattr(commit, "result_disposition", None) if commit is not None else None
    fallback_commit = commit

    if research_graph is not None and hasattr(research_graph, "_database"):
        from meta_research.research_notes import manifest_research_notes

        with research_graph._database.read_snapshot():
            with research_graph._database.read() as connection:
                meas_row = connection.execute(
                    text(
                        "SELECT manifest_ref FROM rg_target_root_measurements "
                        "WHERE target_ref = :target_ref"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if resolved_commit_ref is None or result_disposition is None or (meas_row is None and fallback_commit is None):
                    commit_row = connection.execute(
                        text(
                            "SELECT commit_ref, evaluation_attempt_ref, result_disposition, closure_json "
                            "FROM rg_target_commits WHERE target_ref = :target_ref"
                        ),
                        {"target_ref": target_ref},
                    ).first()
                    if commit_row is not None:
                        if resolved_commit_ref is None:
                            resolved_commit_ref = str(commit_row.commit_ref)
                        if result_disposition is None and commit_row.result_disposition is not None:
                            result_disposition = str(commit_row.result_disposition)
                        if fallback_commit is None and commit_row.closure_json:
                            try:
                                parsed_closure = json.loads(str(commit_row.closure_json))
                            except (TypeError, ValueError):
                                parsed_closure = None
                            if isinstance(parsed_closure, dict):
                                fallback_commit = SimpleNamespace(
                                    commit_ref=str(commit_row.commit_ref),
                                    target_ref=target_ref,
                                    evaluation_attempt_ref=commit_row.evaluation_attempt_ref,
                                    result_disposition=commit_row.result_disposition,
                                    closure=parsed_closure,
                                )
                if meas_row is not None:
                    manifest_reader = getattr(research_graph, "_target_root_manifest_reader", None)
                    manifest = None if manifest_reader is None else manifest_reader.query(str(meas_row.manifest_ref))
                    if manifest is not None:
                        result_document = manifest.result_document.as_dict()
                        raw_research_notes = list(manifest_research_notes(manifest))
                    formal_runs = _query_immutable_formal_runs(
                        connection,
                        target_ref,
                        result_document=result_document,
                        run_summary_cap=run_summary_cap,
                        metric_value_max_bytes=metric_value_max_bytes,
                    )

    # Fallback for native v3 / synthetic TargetCommits without rg_target_root_measurements.
    if not formal_runs and fallback_commit is not None:
        formal_runs = _extract_fallback_metrics_from_commit(
            fallback_commit, metric_value_max_bytes=metric_value_max_bytes
        )
    if result_document is None and fallback_commit is not None and isinstance(getattr(fallback_commit, "closure", None), dict):
        result_content = fallback_commit.closure.get("result_content")
        if isinstance(result_content, dict):
            result_document = (
                result_content["content"]
                if isinstance(result_content.get("content"), dict)
                else result_content
            )
        if not raw_research_notes and isinstance(fallback_commit.closure.get("research_notes"), list):
            raw_research_notes = [
                item for item in fallback_commit.closure["research_notes"] if isinstance(item, dict)
            ]

    doc = result_document if isinstance(result_document, dict) else {}
    notes_text = _trim_text(doc.get("notes"), notes_cap)
    summary_text = _trim_text(doc.get("summary"), summary_cap)
    non_executed_runs = _extract_non_executed_runs(doc, reason_cap=run_summary_cap)
    if result_disposition is None and isinstance(doc.get("result_disposition"), str):
        result_disposition = doc["result_disposition"]

    shown_runs = formal_runs[:max_runs]
    result: dict[str, object] = {
        "schema_ref": "meta-research/target-result-summary/v1",
        "target_ref": target_ref,
        **({"commit_ref": resolved_commit_ref} if resolved_commit_ref else {}),
        **({"result_disposition": result_disposition} if result_disposition is not None else {}),
        "formal_runs": shown_runs,
        "formal_runs_total": len(formal_runs),
        "formal_runs_truncated": len(formal_runs) > len(shown_runs),
        **({"non_executed_runs": non_executed_runs} if non_executed_runs else {}),
        **({"notes": notes_text} if notes_text is not None else {}),
        **({"summary": summary_text} if summary_text is not None else {}),
        "research_notes": _project_research_notes(
            raw_research_notes,
            note_max_chars=note_max_chars,
        ),
        "candidates": summarize_candidates_for_model(doc, max_per_kind=max_cands),
        "reader": {
            "operation_id": "research_graph.target_formal_results.read",
            "arguments": {"target_ref": target_ref},
        },
    }
    if compact and _canonical_bytes(result) > _COMPACT_MAX_UTF8_BYTES:
        # Enforce strict compact byte budget so no single commit can ever overflow
        # TargetCommitEvidenceCatalog's 24 KiB page cap.
        while len(shown_runs) > 1 and _canonical_bytes(result) > _COMPACT_MAX_UTF8_BYTES:
            shown_runs.pop()
            result["formal_runs"] = shown_runs
            result["formal_runs_truncated"] = True
        if _canonical_bytes(result) > _COMPACT_MAX_UTF8_BYTES:
            result["research_notes"] = [
                {k: v for k, v in item.items() if k != "excerpt"}
                for item in result["research_notes"]
                if isinstance(item, dict)
            ]
        if _canonical_bytes(result) > _COMPACT_MAX_UTF8_BYTES:
            result["candidates"] = {
                "counts": result["candidates"]["counts"],
                "truncated": True,
                "promote_operation": "research_graph.candidates.promote",
            }
        if _canonical_bytes(result) > _COMPACT_MAX_UTF8_BYTES and shown_runs:
            result["formal_runs"] = []
            result["formal_runs_truncated"] = True
    return result


def project_target_display_summary(
    research_graph: Any | None,
    *,
    target_ref: str,
    commit_ref: str | None = None,
    commit: Any | None = None,
    max_runs: int = DEFAULT_MAX_FORMAL_RUNS,
    note_max_chars: int = 480,
    connection: Any | None = None,
) -> dict[str, object]:
    """Build exact-string display rows & note excerpt for Research Overview & Recorder.

    Reuses the exact same immutable committed tables and single SQL helper as
    `project_target_result_summary`, reading hash-verified raw result asset bytes
    so numeric tokens (`0.3340`, long decimals, 64-bit ints) and structured arrays
    (`"[1,2.5]"`) are preserved verbatim without float rounding.
    """
    formal_runs: list[dict[str, object]] = []
    result_document: dict[str, object] | None = None
    raw_result_document_json: str | None = None
    raw_research_notes: list[dict[str, object]] = []
    result_asset_version_ref: str | None = None
    resolved_commit_ref = commit_ref or (getattr(commit, "commit_ref", None) if commit is not None else None)
    result_disposition = getattr(commit, "result_disposition", None) if commit is not None else None
    fallback_commit = commit
    raw_closure_json: str | None = None
    cache_key: tuple[object, ...] | None = None

    def _load_from_connection(conn: Any) -> dict[str, object] | None:
        nonlocal formal_runs, result_document, raw_result_document_json, raw_research_notes
        nonlocal result_asset_version_ref, resolved_commit_ref, result_disposition
        nonlocal fallback_commit, raw_closure_json, cache_key
        from meta_research.research_notes import manifest_research_notes

        meas_row = conn.execute(
            text(
                "SELECT manifest_ref FROM rg_target_root_measurements "
                "WHERE target_ref = :target_ref"
            ),
            {"target_ref": target_ref},
        ).first()
        commit_row = conn.execute(
            text(
                "SELECT commit_ref, evaluation_attempt_ref, result_disposition, closure_json "
                "FROM rg_target_commits WHERE target_ref = :target_ref"
            ),
            {"target_ref": target_ref},
        ).first()
        manifest_meta_row = None
        if meas_row is not None:
            manifest_meta_row = conn.execute(
                text(
                    "SELECT result_document_json, result_document_hash "
                    "FROM rm_target_root_completion_manifests "
                    "WHERE manifest_ref = :mref"
                ),
                {"mref": str(meas_row.manifest_ref)},
            ).first()
        if commit is None and commit_row is not None and meas_row is not None:
            cache_key = (
                _db_cache_identity(research_graph._database),
                target_ref,
                str(commit_row.commit_ref),
                str(meas_row.manifest_ref),
                str(manifest_meta_row.result_document_hash) if manifest_meta_row is not None else "",
                max_runs,
                note_max_chars,
            )
            cached = _display_cache_get(cache_key)
            if cached is not None:
                return cached
        if commit_row is not None:
            if resolved_commit_ref is None:
                resolved_commit_ref = str(commit_row.commit_ref)
            if result_disposition is None and commit_row.result_disposition is not None:
                result_disposition = str(commit_row.result_disposition)
            if isinstance(commit_row.closure_json, str):
                raw_closure_json = commit_row.closure_json
            if fallback_commit is None and commit_row.closure_json:
                try:
                    parsed_closure = json.loads(str(commit_row.closure_json))
                except (TypeError, ValueError):
                    parsed_closure = None
                if isinstance(parsed_closure, dict):
                    fallback_commit = SimpleNamespace(
                        commit_ref=str(commit_row.commit_ref),
                        target_ref=target_ref,
                        evaluation_attempt_ref=commit_row.evaluation_attempt_ref,
                        result_disposition=commit_row.result_disposition,
                        closure=parsed_closure,
                    )
        if meas_row is not None:
            if manifest_meta_row is not None and isinstance(manifest_meta_row.result_document_json, str):
                raw_result_document_json = manifest_meta_row.result_document_json
            manifest_reader = getattr(research_graph, "_target_root_manifest_reader", None)
            manifest = None if manifest_reader is None else manifest_reader.query(str(meas_row.manifest_ref))
            if manifest is not None:
                result_document = manifest.result_document.as_dict()
                raw_research_notes = list(manifest_research_notes(manifest))
                raw_asset_text = _read_immutable_result_asset_text(manifest_reader, manifest)
                if raw_asset_text is not None:
                    raw_result_document_json = raw_asset_text
                for entry in getattr(manifest, "entries", ()) or ():
                    if getattr(entry, "role", None) == "result":
                        binding = getattr(entry, "binding", None)
                        vref = getattr(binding, "version_ref", None)
                        if isinstance(vref, str) and vref:
                            result_asset_version_ref = vref
                            break
            formal_runs = _query_immutable_formal_runs(
                conn,
                target_ref,
                result_document=result_document,
                run_summary_cap=300,
                metric_value_max_bytes=256,
                include_display_fields=True,
                raw_result_document_json=raw_result_document_json,
            )
        return None

    if research_graph is not None and hasattr(research_graph, "_database"):
        if connection is not None:
            hit = _load_from_connection(connection)
            if hit is not None:
                return hit
        else:
            with research_graph._database.read_snapshot():
                with research_graph._database.read() as conn:
                    hit = _load_from_connection(conn)
                    if hit is not None:
                        return hit

    if not formal_runs and fallback_commit is not None:
        raw_fallback_metrics_json: str | None = None
        if isinstance(raw_closure_json, str) and raw_closure_json.strip():
            try:
                closure_entries, _ = _extract_raw_json_object_entries(raw_closure_json)
                for key, _vd, vs, ve in closure_entries:
                    if key in ("formal_metric", "metric_result", "root_measurement"):
                        sub_entries, _ = _extract_raw_json_object_entries(raw_closure_json, vs)
                        for sub_k, _sub_vd, sub_vs, sub_ve in sub_entries:
                            if sub_k == "metrics":
                                raw_fallback_metrics_json = raw_closure_json[sub_vs:sub_ve]
                                break
                        if raw_fallback_metrics_json is not None:
                            break
            except ValueError:
                raw_fallback_metrics_json = None
        fallback_runs = _extract_fallback_metrics_from_commit(fallback_commit, metric_value_max_bytes=256)
        for run in fallback_runs:
            run["_method_label"] = str(run.get("run_key") or "primary")
            run["_metrics_pairs"] = _extract_exact_metric_pairs(
                raw_fallback_metrics_json,
                fallback_dict=run.get("metrics") if isinstance(run.get("metrics"), dict) else None,
            )
        formal_runs = fallback_runs

    if result_document is None and fallback_commit is not None and isinstance(getattr(fallback_commit, "closure", None), dict):
        result_content = fallback_commit.closure.get("result_content")
        if isinstance(result_content, dict):
            result_document = (
                result_content["content"]
                if isinstance(result_content.get("content"), dict)
                else result_content
            )
        if not raw_research_notes and isinstance(fallback_commit.closure.get("research_notes"), list):
            raw_research_notes = [
                item for item in fallback_commit.closure["research_notes"] if isinstance(item, dict)
            ]
        if result_asset_version_ref is None:
            rm_block = fallback_commit.closure.get("root_measurement")
            if isinstance(rm_block, dict) and isinstance(rm_block.get("result_asset"), dict):
                vref = rm_block["result_asset"].get("version_ref")
                if isinstance(vref, str) and vref:
                    result_asset_version_ref = vref

    doc = result_document if isinstance(result_document, dict) else {}
    notes_text = _trim_text(doc.get("notes"), 480)
    summary_text = _trim_text(doc.get("summary"), 360)
    non_executed_runs = _extract_non_executed_runs(doc, reason_cap=240)
    if result_disposition is None and isinstance(doc.get("result_disposition"), str):
        result_disposition = doc["result_disposition"]

    projected_notes = _project_research_notes(raw_research_notes, note_max_chars=note_max_chars, max_notes=2)
    primary_note = projected_notes[0] if projected_notes else None
    note_excerpt = primary_note.get("excerpt") if isinstance(primary_note, dict) and primary_note.get("excerpt") else None
    note_reader_args = (
        primary_note.get("reader", {}).get("arguments")
        if isinstance(primary_note, dict) and isinstance(primary_note.get("reader"), dict)
        else None
    )
    note_version_ref = (
        note_reader_args.get("version_ref")
        if isinstance(note_reader_args, dict) and isinstance(note_reader_args.get("version_ref"), str)
        else None
    )
    note_entry_path = (
        primary_note.get("entry_path")
        if isinstance(primary_note, dict) and isinstance(primary_note.get("entry_path"), str)
        else None
    )

    metrics_rows: list[dict[str, object]] = []
    for run in formal_runs[:max_runs]:
        row: dict[str, object] = {
            "run_key": run.get("run_key"),
            "method_label": run.get("_method_label") or run.get("run_key") or run.get("attempt_key") or "未命名运行",
            "attempt_key": run.get("attempt_key"),
            "metrics": run.get("_metrics_pairs") or [],
            "summary": run.get("summary"),
            "verdict": run.get("verdict"),
            "run_status": run.get("run_status"),
            "evaluation_status": run.get("evaluation_status"),
        }
        metrics_rows.append(row)

    summary_payload: dict[str, object] = {
        "target_ref": target_ref,
        "commit_ref": resolved_commit_ref,
        "result_disposition": result_disposition,
        "metrics_rows": metrics_rows,
        "metrics_rows_total": len(formal_runs),
        "metrics_rows_truncated": len(formal_runs) > len(metrics_rows),
        "research_note_excerpt": note_excerpt,
        "research_note_version_ref": note_version_ref,
        "research_note_entry_path": note_entry_path,
        "result_asset_version_ref": result_asset_version_ref,
        "notes": notes_text,
        "summary": summary_text,
        "non_executed_runs": non_executed_runs,
    }
    if cache_key is not None:
        _display_cache_put(cache_key, summary_payload)
    return summary_payload


def compact_target_commit_card(record: dict[str, object]) -> dict[str, object]:
    """Build a noise-free compact Target outcome card for Bundle retry/continuation views.

    Strips all internal receipt / hash fields and bulky raw blobs while retaining
    full structured `result_summary` (metrics, notes, research_notes, candidate short IDs).
    """
    card: dict[str, object] = {}
    for key in ("commit_ref", "target_ref", "result_disposition"):
        if key in record and record[key] is not None:
            card[key] = deepcopy(record[key])
    if isinstance(record.get("result_summary"), dict):
        card["result_summary"] = deepcopy(record["result_summary"])
    else:
        metric_result = record.get("metric_result")
        if isinstance(metric_result, dict) and isinstance(metric_result.get("metrics"), dict):
            card["metrics"] = deepcopy(metric_result["metrics"])
    return card


def project_target_result_summaries_for_commits(
    research_graph: Any | None,
    commit_refs: Sequence[str],
    *,
    quest_ref: str | None = None,
    limit: int = 12,
    compact: bool = False,
) -> dict[str, dict[str, object]]:
    """Batch-project Target result summaries keyed by `commit_ref`, Quest-scoped when provided."""
    if research_graph is None or not hasattr(research_graph, "_database") or not commit_refs:
        return {}
    unique_refs = list(dict.fromkeys(ref for ref in commit_refs if isinstance(ref, str) and ref))[:limit]
    if not unique_refs:
        return {}
    summaries: dict[str, dict[str, object]] = {}
    rows: list[tuple[str, str]] = []
    with research_graph._database.read() as connection:
        for ref in unique_refs:
            if quest_ref is not None:
                row = connection.execute(
                    text(
                        "SELECT c.commit_ref, c.target_ref "
                        "FROM rg_target_commits c "
                        "JOIN rg_targets t ON t.target_ref = c.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE c.commit_ref = :ref AND g.quest_ref = :quest"
                    ),
                    {"ref": ref, "quest": quest_ref},
                ).first()
            else:
                row = connection.execute(
                    text(
                        "SELECT commit_ref, target_ref "
                        "FROM rg_target_commits WHERE commit_ref = :ref"
                    ),
                    {"ref": ref},
                ).first()
            if row is not None:
                rows.append((str(row.commit_ref), str(row.target_ref)))
    for resolved_commit_ref, resolved_target_ref in rows:
        summaries[resolved_commit_ref] = project_target_result_summary(
            research_graph,
            target_ref=resolved_target_ref,
            commit_ref=resolved_commit_ref,
            compact=compact,
        )
    return summaries


def project_target_outcome_card(*args, **kwargs) -> dict[str, object]:
    """Convenience re-export of the shared 6-consumer `TargetOutcomeCard` projector."""
    from meta_research.target_outcome_card import project_target_outcome_card as _project

    return _project(*args, **kwargs)


def project_target_outcome_cards(*args, **kwargs) -> list[dict[str, object]]:
    """Convenience re-export of the shared batch `TargetOutcomeCard` projector."""
    from meta_research.target_outcome_card import project_target_outcome_cards as _project_many

    return _project_many(*args, **kwargs)
