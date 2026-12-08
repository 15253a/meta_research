"""Single read-only source of truth for full Target result summaries & candidate short IDs.

Serves Bundle (`bundle_source_projection`, `bundle_batch_view`), Reasoning
(`context_presentation`, `reasoning_stage`), on-demand discovery
(`target_commit_evidence`), and candidate promotion (`research_graph.candidates.promote`).
"""
from __future__ import annotations

from copy import deepcopy
import json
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
) -> list[dict[str, object]]:
    """Read ONLY immutable committed formal-entity tables (ZERO mutable attribution reads)."""
    from meta_research.formal_entities import _qualitative_evaluations_by_key

    qual_cache: dict[str, dict[tuple[str, str], dict[str, str]]] = {}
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
            "       eb.inputs_json AS eval_inputs_json "
            "FROM rg_target_root_formal_entities e "
            "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
            "LEFT JOIN rg_variant_runs vr ON vr.variant_run_ref = e.variant_run_ref "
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
        if run_key and attempt_key:
            qual_entry = local_qual.get((run_key, attempt_key))
            if qual_entry is None and row.eval_inputs_json:
                try:
                    eval_inputs = json.loads(str(row.eval_inputs_json))
                except (TypeError, ValueError):
                    eval_inputs = None
                src_manifest_ref = (
                    eval_inputs.get("manifest_ref")
                    if isinstance(eval_inputs, dict)
                    else None
                )
                if isinstance(src_manifest_ref, str) and src_manifest_ref:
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
                    src_run_key = str(eval_inputs.get("run_key") or run_key)
                    src_attempt_key = str(eval_inputs.get("attempt_key") or attempt_key)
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
            "SELECT u.run_key, u.variant_run_ref, vr.status AS run_status "
            "FROM rg_target_root_unassessed_runs u "
            "LEFT JOIN rg_variant_runs vr ON vr.variant_run_ref = u.variant_run_ref "
            "WHERE u.target_ref = :target_ref "
            "ORDER BY u.association_ref ASC"
        ),
        {"target_ref": target_ref},
    ).all()
    for urow in unassessed_rows:
        vr_ref = str(urow.variant_run_ref) if urow.variant_run_ref else None
        if vr_ref and vr_ref in seen_variant_runs:
            continue
        runs.append(
            {
                "ordinal": len(runs),
                "run_key": str(urow.run_key) if urow.run_key is not None else None,
                "attempt_key": None,
                "variant_run_ref": vr_ref,
                "evaluation_attempt_ref": None,
                "metric_result_ref": None,
                "run_status": str(urow.run_status) if urow.run_status else None,
                "evaluation_status": None,
            }
        )
    return runs


def _extract_non_executed_runs(
    result_document: dict[str, object] | None,
    *,
    reason_cap: int,
    max_items: int = 10,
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
            if len(non_executed) >= max_items:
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
                if len(non_executed) >= max_items:
                    break
            if len(non_executed) >= max_items:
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
