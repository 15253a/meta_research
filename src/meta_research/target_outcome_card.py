"""Shared `TargetOutcomeCard` projector across all 6 downstream consumers (r9 §1.3 / Δ1 / §7.2 / D14).

All 6 downstream consumers share ONE canonical card schema with two budget profiles:
  - Stage profile (`rolling_bundle` / `bundle_report` / `reasoning`):
    includes non-empty `candidates` + 2,000-char `research_notes` excerpt.
  - Summary profile (`writing` / `recorder` / `web`):
    omits `candidates` + 480-char `research_notes` excerpt.

Status taxonomy (locked by 01 §1.3 & 02 §0 Δ1 — no extra 7th status):
  - 4 terminal states: `committed`, `semantic_barrier`, `technical_blocker`, `cancelled`
  - 2 observation-only in-progress states: `pending`, `running`
Barrier attribution:
  - `origin` (`"agent" | "system"`) ALWAYS lives at `barrier.origin` (NEVER top-level).
  - `barrier.kind` enum: `semantic_barrier | technical_blocker | dependency_cancelled |
    goal_cancelled | authorization_declined`.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
import json
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

from sqlalchemy import text

from meta_research.bundle_protocol import (
    GoalWorkDisposition,
    UnlaunchedTargetCancellation,
    SemanticBarrier,
    TechnicalBlocker,
)
from meta_research.target_result_summary import (
    DEFAULT_MAX_CANDIDATES_PER_KIND,
    DEFAULT_MAX_FORMAL_RUNS,
    _extract_exact_metric_pairs,
    _extract_fallback_metrics_from_commit,
    _extract_non_executed_runs,
    _extract_raw_json_object_entries,
    _project_research_notes,
    _query_immutable_formal_runs,
    _read_immutable_result_asset_text,
    _trim_text,
    summarize_candidates_for_model,
)

TARGET_OUTCOME_TERMINAL_STATUSES = frozenset({
    "committed",
    "semantic_barrier",
    "technical_blocker",
    "cancelled",
})
TARGET_OUTCOME_OBSERVATION_STATUSES = frozenset({
    "pending",
    "running",
})
TARGET_OUTCOME_STATUSES = (
    TARGET_OUTCOME_TERMINAL_STATUSES | TARGET_OUTCOME_OBSERVATION_STATUSES
)

BARRIER_KINDS = frozenset({
    "semantic_barrier",
    "technical_blocker",
    "dependency_cancelled",
    "goal_cancelled",
    "authorization_declined",
})
BARRIER_ORIGINS = frozenset({"agent", "system"})

STAGE_NOTE_MAX_CHARS = 2000
SUMMARY_NOTE_MAX_CHARS = 480


@dataclass(frozen=True, slots=True)
class _CardBudgetProfile:
    name: str
    include_candidates: bool
    note_max_chars: int
    default_max_runs: int
    notes_cap: int
    summary_cap: int
    run_summary_cap: int


_STAGE_PROFILE = _CardBudgetProfile(
    name="stage",
    include_candidates=True,
    note_max_chars=STAGE_NOTE_MAX_CHARS,
    default_max_runs=DEFAULT_MAX_FORMAL_RUNS,
    notes_cap=1200,
    summary_cap=1200,
    run_summary_cap=600,
)
_SUMMARY_PROFILE = _CardBudgetProfile(
    name="summary",
    include_candidates=False,
    note_max_chars=SUMMARY_NOTE_MAX_CHARS,
    default_max_runs=DEFAULT_MAX_FORMAL_RUNS,
    notes_cap=480,
    summary_cap=360,
    run_summary_cap=300,
)

CARD_PROFILES: dict[str, _CardBudgetProfile] = {
    "stage": _STAGE_PROFILE,
    "rolling_bundle": _STAGE_PROFILE,
    "bundle_report": _STAGE_PROFILE,
    "reasoning": _STAGE_PROFILE,
    "summary": _SUMMARY_PROFILE,
    "writing": _SUMMARY_PROFILE,
    "recorder": _SUMMARY_PROFILE,
    "web": _SUMMARY_PROFILE,
}

_PENDING_ALIASES = frozenset({
    "pending",
    "queued",
    "ready",
    "admitted",
    "pending_authorization",
    "blocked_by_dependency",
})
_RUNNING_ALIASES = frozenset({"running", "finalizing"})


def _resolve_profile(profile: str) -> _CardBudgetProfile:
    resolved = CARD_PROFILES.get(profile)
    if resolved is None:
        raise ValueError(f"unknown_target_outcome_card_profile:{profile!r}")
    return resolved


def _detail_reader(target_ref: str) -> dict[str, object]:
    return {
        "operation_id": "research_graph.target_formal_results.read",
        "arguments": {"target_ref": target_ref},
    }


def _handoff_reader(handoff_manifest_ref: str | None) -> dict[str, object] | None:
    if not isinstance(handoff_manifest_ref, str) or not handoff_manifest_ref:
        return None
    return {
        "operation_id": "research_memory.content.read",
        "arguments": {
            "source_ref": handoff_manifest_ref,
        },
    }


def _normalize_run_status(raw: object) -> str:
    value = str(raw or "").strip().lower()
    if value in {"executed", "failed", "not_executed"}:
        return value
    if value in {"blocked", "cancelled", "planned", "not_instantiated"}:
        return "not_executed"
    return "executed"


def _normalize_eval_status(raw: object) -> str:
    value = str(raw or "").strip().lower()
    if value in {"failed"}:
        return "failed"
    if value in {"blocked", "cancelled", "not_executed"}:
        return "not_executed"
    return "executed"


def _exact_metrics_dict(pairs: Sequence[Mapping[str, object]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs:
        key = pair.get("key")
        val = pair.get("value_text")
        if isinstance(key, str) and isinstance(val, str):
            out[key] = val
    return out


def _group_formal_runs_for_card(
    formal_runs: Sequence[Mapping[str, object]],
    non_executed_runs: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    """Build neutral `runs[]` preserving exact trailing-zero metric strings and `runs[].label`."""
    grouped: OrderedDict[tuple[str | None, str | None], dict[str, object]] = OrderedDict()
    for idx, raw in enumerate(formal_runs):
        run_key = str(raw["run_key"]) if raw.get("run_key") is not None else None
        variant_run_ref = (
            str(raw["variant_run_ref"]) if raw.get("variant_run_ref") is not None else None
        )
        group_key = (variant_run_ref, run_key) if (variant_run_ref or run_key) else (f"__idx_{idx}", None)
        label = str(
            raw.get("_method_label")
            or run_key
            or raw.get("attempt_key")
            or "unnamed_run"
        )
        card_run = grouped.get(group_key)
        if card_run is None:
            card_run = {
                "run_key": run_key,
                "label": label,
                "status": _normalize_run_status(raw.get("run_status")),
                **({"variant_run_ref": variant_run_ref} if variant_run_ref is not None else {}),
                "evaluations": [],
                "metrics": {},
            }
            grouped[group_key] = card_run

        pairs = raw.get("_metrics_pairs")
        exact_metrics = (
            _exact_metrics_dict(pairs)
            if isinstance(pairs, Sequence)
            else {}
        )
        has_eval = (
            raw.get("evaluation_attempt_ref") is not None
            or raw.get("metric_result_ref") is not None
            or raw.get("evaluation_status") is not None
            or bool(exact_metrics)
            or raw.get("summary") is not None
        )
        if has_eval:
            eval_entry: dict[str, object] = {
                "status": _normalize_eval_status(raw.get("evaluation_status")),
                "metrics": exact_metrics,
            }
            if raw.get("attempt_key") is not None:
                eval_entry["attempt_key"] = str(raw["attempt_key"])
            if raw.get("evaluation_attempt_ref") is not None:
                eval_entry["evaluation_attempt_ref"] = str(raw["evaluation_attempt_ref"])
            if raw.get("metric_result_ref") is not None:
                eval_entry["metric_result_ref"] = str(raw["metric_result_ref"])
            if isinstance(raw.get("summary"), str) and raw["summary"].strip():
                eval_entry["summary"] = raw["summary"]
            if isinstance(raw.get("verdict"), str) and raw["verdict"].strip():
                eval_entry["verdict"] = raw["verdict"]
            evaluations = card_run["evaluations"]
            assert isinstance(evaluations, list)
            evaluations.append(eval_entry)
            merged_metrics = card_run["metrics"]
            assert isinstance(merged_metrics, dict)
            for mk, mv in exact_metrics.items():
                merged_metrics.setdefault(mk, mv)
            if "summary" not in card_run and "summary" in eval_entry:
                card_run["summary"] = eval_entry["summary"]

    runs = list(grouped.values())
    runs_by_key: dict[str, dict[str, object]] = {
        str(r["run_key"]): r for r in runs if isinstance(r.get("run_key"), str) and r["run_key"]
    }
    for non_exec in non_executed_runs:
        rk = non_exec.get("run_key")
        ak = non_exec.get("attempt_key")
        if isinstance(rk, str) and rk in runs_by_key:
            if isinstance(ak, str) and ak:
                parent_evals = runs_by_key[rk]["evaluations"]
                assert isinstance(parent_evals, list)
                blocked_eval: dict[str, object] = {
                    "attempt_key": ak,
                    "status": _normalize_eval_status(non_exec.get("status")),
                    "metrics": {},
                }
                if isinstance(non_exec.get("reason"), str) and non_exec["reason"].strip():
                    blocked_eval["summary"] = non_exec["reason"]
                parent_evals.append(blocked_eval)
            continue
        entry: dict[str, object] = {
            "run_key": str(rk) if isinstance(rk, str) else None,
            "label": str(rk) if isinstance(rk, str) else "not_executed_run",
            "status": _normalize_run_status(non_exec.get("status")),
            "evaluations": [],
            "metrics": {},
        }
        if isinstance(ak, str) and ak:
            blocked_eval = {
                "attempt_key": ak,
                "status": _normalize_eval_status(non_exec.get("status")),
                "metrics": {},
            }
            if isinstance(non_exec.get("reason"), str) and non_exec["reason"].strip():
                blocked_eval["summary"] = non_exec["reason"]
            entry["evaluations"] = [blocked_eval]
        elif isinstance(non_exec.get("reason"), str) and non_exec["reason"].strip():
            entry["summary"] = non_exec["reason"]
        runs.append(entry)
        if isinstance(rk, str) and rk:
            runs_by_key[rk] = entry
    return runs


def _normalize_candidates_for_card(doc: Mapping[str, object]) -> dict[str, object] | None:
    summarized = summarize_candidates_for_model(
        dict(doc), max_per_kind=DEFAULT_MAX_CANDIDATES_PER_KIND
    )
    counts = summarized.get("counts")
    if not isinstance(counts, dict) or not any(int(v) > 0 for v in counts.values()):
        return None
    return summarized


def _normalize_barrier(
    *,
    kind: str,
    origin: str,
    reason: str | None,
    attempted_work: str | None = None,
    evidence_refs: Sequence[str] | None = None,
    required_changes: Sequence[str] | None = None,
    diagnostics_summary: str | None = None,
    handoff_manifest_ref: str | None = None,
) -> dict[str, object]:
    if kind not in BARRIER_KINDS:
        raise ValueError(f"invalid_barrier_kind:{kind!r}")
    if origin not in BARRIER_ORIGINS:
        raise ValueError(f"invalid_barrier_origin:{origin!r}")
    barrier: dict[str, object] = {
        "kind": kind,
        "origin": origin,
        "reason": _trim_text(reason, 1200) or kind,
    }
    trimmed_work = _trim_text(attempted_work, 1200)
    if trimmed_work is not None:
        barrier["attempted_work"] = trimmed_work
    trimmed_diag = _trim_text(diagnostics_summary, 1200)
    if trimmed_diag is not None:
        barrier["diagnostics_summary"] = trimmed_diag
    if evidence_refs:
        barrier["evidence_refs"] = [str(ref) for ref in evidence_refs if isinstance(ref, str) and ref]
    if required_changes:
        barrier["required_changes"] = [str(item) for item in required_changes if isinstance(item, str) and item]
    reader = _handoff_reader(handoff_manifest_ref)
    if reader is not None:
        barrier["handoff_reader"] = reader
    return barrier


def _field(obj: object, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _str_list_or_none(raw: object) -> list[str] | None:
    if isinstance(raw, (list, tuple)):
        return [str(x) for x in raw if isinstance(x, str) and x]
    return None


def _extract_terminal_mapping(
    term: Mapping[str, object],
    *,
    default_handoff_ref: str | None = None,
) -> dict[str, object] | None:
    """Parse a Mapping/dict terminal record supporting both PascalCase and snake_case kinds."""
    raw_kind = str(term.get("kind") or term.get("status") or "").strip().lower()
    nested_barrier = term.get("barrier") if isinstance(term.get("barrier"), Mapping) else None

    def _pick(key: str, *aliases: str) -> Any:
        for name in (key, *aliases):
            val = term.get(name)
            if val is not None:
                return val
            if nested_barrier is not None and nested_barrier.get(name) is not None:
                return nested_barrier.get(name)
        return None

    if raw_kind in {"semanticbarrier", "semantic_barrier"} or "route_dispositions" in term:
        return {
            "status": "semantic_barrier",
            "barrier_kind": "semantic_barrier",
            "barrier_origin": "agent",
            "barrier_reason": _pick("reason"),
            "attempted_work": _pick("attempted_work"),
            "evidence_refs": _str_list_or_none(_pick("evidence_refs")),
            "required_changes": _str_list_or_none(_pick("required_changes")),
            "diagnostics_summary": _pick("diagnostics_summary", "diagnostics"),
            "handoff_manifest_ref": default_handoff_ref,
        }
    if raw_kind in {"technicalblocker", "technical_blocker"} or "blocker_ref" in term:
        raw_origin = _pick("origin")
        origin = str(raw_origin) if isinstance(raw_origin, str) and raw_origin in BARRIER_ORIGINS else "system"
        return {
            "status": "technical_blocker",
            "barrier_kind": "technical_blocker",
            "barrier_origin": origin,
            "barrier_reason": _pick("reason"),
            "attempted_work": _pick("attempted_work"),
            "evidence_refs": _str_list_or_none(_pick("evidence_refs")),
            "required_changes": _str_list_or_none(_pick("required_changes")),
            "diagnostics_summary": _pick("diagnostics_summary", "diagnostics", "diagnostic_summary"),
            "handoff_manifest_ref": default_handoff_ref,
        }
    if raw_kind in {"unlaunchedtargetcancellation", "unlaunched_target_cancellation"}:
        raw_bkind = str(_pick("barrier_kind") or "dependency_cancelled")
        bkind = raw_bkind if raw_bkind in BARRIER_KINDS else "dependency_cancelled"
        return {
            "status": "cancelled",
            "barrier_kind": bkind,
            "barrier_origin": "system",
            "barrier_reason": _pick("reason"),
            "attempted_work": None,
            "evidence_refs": None,
            "required_changes": None,
            "diagnostics_summary": None,
            "handoff_manifest_ref": None,
        }
    if raw_kind in {"goalworkdisposition", "goal_work_disposition", "goal_cancelled"} or "goal_work_intent_ref" in term:
        return {
            "status": "cancelled",
            "barrier_kind": "goal_cancelled",
            "barrier_origin": "system",
            "barrier_reason": _pick("reason"),
            "attempted_work": _pick("attempted_work"),
            "evidence_refs": _str_list_or_none(_pick("evidence_refs")),
            "required_changes": _str_list_or_none(_pick("required_changes")),
            "diagnostics_summary": _pick("diagnostics_summary", "diagnostics"),
            "handoff_manifest_ref": default_handoff_ref,
        }
    if raw_kind == "cancelled":
        raw_bkind = str(_pick("barrier_kind", "kind") if nested_barrier is not None else (_pick("barrier_kind") or "goal_cancelled"))
        bkind = raw_bkind if raw_bkind in BARRIER_KINDS else "goal_cancelled"
        raw_origin = _pick("origin")
        origin = str(raw_origin) if isinstance(raw_origin, str) and raw_origin in BARRIER_ORIGINS else "system"
        return {
            "status": "cancelled",
            "barrier_kind": bkind,
            "barrier_origin": origin,
            "barrier_reason": _pick("reason"),
            "attempted_work": _pick("attempted_work"),
            "evidence_refs": _str_list_or_none(_pick("evidence_refs")),
            "required_changes": _str_list_or_none(_pick("required_changes")),
            "diagnostics_summary": _pick("diagnostics_summary", "diagnostics"),
            "handoff_manifest_ref": None if bkind in {"authorization_declined", "dependency_cancelled"} else default_handoff_ref,
        }
    if raw_kind in {"acceptedmeasurementclosure", "accepted_measurement_closure", "committed", "target_commit"} or "target_commit_ref" in term:
        cref = term.get("target_commit_ref") or term.get("commit_ref")
        return {
            "status": "committed",
            "commit_ref": str(cref) if isinstance(cref, str) and cref else None,
        }
    return None


def _infer_terminal_card_state(
    *,
    status: str | None,
    terminal: object | None,
    commit_ref: str | None,
    barrier_kind: str | None,
    barrier_origin: str | None,
    barrier_reason: str | None,
    attempted_work: str | None,
    evidence_refs: Sequence[str] | None,
    required_changes: Sequence[str] | None,
    diagnostics_summary: str | None = None,
    handoff_manifest_ref: str | None,
) -> tuple[str, dict[str, object] | None]:
    if isinstance(terminal, Mapping):
        parsed = _extract_terminal_mapping(terminal, default_handoff_ref=handoff_manifest_ref)
        if parsed is not None:
            parsed_status = str(parsed["status"])
            if parsed_status == "committed":
                return "committed", None
            return (
                parsed_status,
                _normalize_barrier(
                    kind=barrier_kind or str(parsed["barrier_kind"]),
                    origin=barrier_origin or str(parsed["barrier_origin"]),
                    reason=barrier_reason or (str(parsed["barrier_reason"]) if parsed.get("barrier_reason") is not None else None),
                    attempted_work=attempted_work if attempted_work is not None else (
                        str(parsed["attempted_work"]) if parsed.get("attempted_work") is not None else None
                    ),
                    evidence_refs=evidence_refs if evidence_refs is not None else parsed.get("evidence_refs"),
                    required_changes=required_changes if required_changes is not None else parsed.get("required_changes"),
                    diagnostics_summary=diagnostics_summary if diagnostics_summary is not None else (
                        str(parsed["diagnostics_summary"]) if parsed.get("diagnostics_summary") is not None else None
                    ),
                    handoff_manifest_ref=parsed.get("handoff_manifest_ref"),
                ),
            )
    if isinstance(terminal, SemanticBarrier):
        return (
            "semantic_barrier",
            _normalize_barrier(
                kind="semantic_barrier",
                origin="agent",
                reason=barrier_reason or terminal.reason,
                attempted_work=attempted_work or terminal.attempted_work,
                evidence_refs=evidence_refs if evidence_refs is not None else terminal.evidence_refs,
                required_changes=required_changes if required_changes is not None else terminal.required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if isinstance(terminal, TechnicalBlocker):
        origin = barrier_origin or getattr(terminal, "origin", None) or "system"
        return (
            "technical_blocker",
            _normalize_barrier(
                kind="technical_blocker",
                origin=origin,
                reason=barrier_reason or terminal.reason,
                attempted_work=attempted_work or getattr(terminal, "attempted_work", None),
                evidence_refs=evidence_refs if evidence_refs is not None else getattr(terminal, "evidence_refs", ()),
                required_changes=required_changes if required_changes is not None else getattr(terminal, "required_changes", ()),
                diagnostics_summary=diagnostics_summary or getattr(terminal, "diagnostics_summary", None),
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if isinstance(terminal, UnlaunchedTargetCancellation):
        return (
            "cancelled",
            _normalize_barrier(
                kind=terminal.barrier_kind,
                origin="system",
                reason=barrier_reason or terminal.reason,
                attempted_work=None,
                evidence_refs=None,
                required_changes=None,
                # Pre-launch cancellation has no execution or artifacts: omit handoff_reader.
                handoff_manifest_ref=None,
            ),
        )
    if isinstance(terminal, GoalWorkDisposition):
        return (
            "cancelled",
            _normalize_barrier(
                kind="goal_cancelled",
                origin="system",
                reason=barrier_reason or terminal.reason,
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )

    raw_status = (status or "").strip().lower()
    if barrier_kind in {"authorization_declined", "dependency_cancelled", "goal_cancelled"}:
        return (
            "cancelled",
            _normalize_barrier(
                kind=barrier_kind,
                origin="system",
                reason=barrier_reason,
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status == "withdrawn":
        return (
            "cancelled",
            _normalize_barrier(
                kind=barrier_kind or "dependency_cancelled",
                origin="system",
                reason=barrier_reason or "Cancelled due to upstream dependency failure.",
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status in {"goal_disposition", "goal_work_disposition"}:
        return (
            "cancelled",
            _normalize_barrier(
                kind="goal_cancelled",
                origin="system",
                reason=barrier_reason or "Cancelled due to quest goal revision.",
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status == "cancelled":
        return (
            "cancelled",
            _normalize_barrier(
                kind=barrier_kind or "goal_cancelled",
                origin=barrier_origin or "system",
                reason=barrier_reason or "Target cancelled.",
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status == "semantic_barrier" or barrier_kind == "semantic_barrier":
        return (
            "semantic_barrier",
            _normalize_barrier(
                kind="semantic_barrier",
                origin="agent",
                reason=barrier_reason,
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status in {"technical_blocker", "failed"} or barrier_kind == "technical_blocker":
        return (
            "technical_blocker",
            _normalize_barrier(
                kind="technical_blocker",
                origin=barrier_origin or "system",
                reason=barrier_reason,
                attempted_work=attempted_work,
                evidence_refs=evidence_refs,
                required_changes=required_changes,
                diagnostics_summary=diagnostics_summary,
                handoff_manifest_ref=handoff_manifest_ref,
            ),
        )
    if raw_status in _RUNNING_ALIASES:
        return "running", None
    if raw_status in _PENDING_ALIASES:
        return "pending", None
    if raw_status in {"committed", "target_commit"} or commit_ref is not None:
        return "committed", None
    return "pending", None


def project_target_outcome_card(
    research_graph: Any | None,
    *,
    target_ref: str,
    profile: str = "stage",
    status: str | None = None,
    commit_ref: str | None = None,
    commit: Any | None = None,
    terminal: object | None = None,
    label: str | None = None,
    brief_keys: Sequence[str] | None = None,
    barrier_kind: str | None = None,
    barrier_origin: str | None = None,
    barrier_reason: str | None = None,
    attempted_work: str | None = None,
    evidence_refs: Sequence[str] | None = None,
    required_changes: Sequence[str] | None = None,
    handoff_manifest_ref: str | None = None,
    max_runs: int | None = None,
    connection: Any | None = None,
) -> dict[str, object]:
    """Project one canonical `TargetOutcomeCard` shared across all 6 downstream consumers."""
    budget = _resolve_profile(profile)
    effective_max_runs = budget.default_max_runs if max_runs is None else max(0, int(max_runs))

    if commit is not None:
        commit_target = _field(commit, "target_ref")
        if isinstance(commit_target, str) and commit_target and commit_target != target_ref:
            raise ValueError("target_outcome_card_target_mismatch")
        commit_obj_ref = _field(commit, "commit_ref") or _field(commit, "target_commit_ref")
        if commit_ref is not None and isinstance(commit_obj_ref, str) and commit_obj_ref and commit_ref != commit_obj_ref:
            raise ValueError("target_outcome_card_target_mismatch")
    if terminal is not None:
        terminal_target = _field(terminal, "target_ref")
        if isinstance(terminal_target, str) and terminal_target and terminal_target != target_ref:
            raise ValueError("target_outcome_card_target_mismatch")

    explicit_commit_ref = commit_ref
    resolved_commit_ref = commit_ref or (
        (_field(commit, "commit_ref") or _field(commit, "target_commit_ref"))
        if commit is not None
        else None
    )
    if resolved_commit_ref is None and isinstance(terminal, Mapping):
        term_commit = terminal.get("target_commit_ref") or terminal.get("commit_ref")
        if isinstance(term_commit, str) and term_commit:
            resolved_commit_ref = term_commit
    resolved_label = label
    resolved_brief_keys: list[str] = list(brief_keys) if brief_keys is not None else []
    formal_runs: list[dict[str, object]] = []
    result_document: dict[str, object] | None = None
    raw_result_document_json: str | None = None
    raw_research_notes: list[dict[str, object]] = []
    fallback_commit = (
        SimpleNamespace(
            commit_ref=str(_field(commit, "commit_ref") or _field(commit, "target_commit_ref") or ""),
            target_ref=target_ref,
            evaluation_attempt_ref=_field(commit, "evaluation_attempt_ref"),
            closure=_field(commit, "closure"),
        )
        if isinstance(commit, Mapping)
        else commit
    )
    raw_closure_json: str | None = None
    db_inferred_status: str | None = None
    db_inferred_barrier_kind: str | None = None
    db_inferred_barrier_origin: str | None = None
    db_inferred_barrier_reason: str | None = None
    db_inferred_attempted_work: str | None = None
    db_inferred_evidence_refs: list[str] | None = None
    db_inferred_required_changes: list[str] | None = None
    db_inferred_diagnostics_summary: str | None = None
    db_handoff_ref = handoff_manifest_ref

    def _load_db(conn: Any) -> None:
        nonlocal resolved_commit_ref, resolved_label, resolved_brief_keys
        nonlocal formal_runs, result_document, raw_result_document_json, raw_research_notes
        nonlocal fallback_commit, raw_closure_json
        nonlocal db_inferred_status, db_inferred_barrier_kind, db_inferred_barrier_origin
        nonlocal db_inferred_barrier_reason, db_inferred_attempted_work
        nonlocal db_inferred_evidence_refs, db_inferred_required_changes
        nonlocal db_inferred_diagnostics_summary, db_handoff_ref
        from meta_research.research_notes import manifest_research_notes

        target_row = conn.execute(
            text(
                "SELECT target_key, spec_json FROM rg_targets "
                "WHERE target_ref = :target_ref"
            ),
            {"target_ref": target_ref},
        ).first()
        if target_row is not None:
            parsed_spec: dict[str, object] = {}
            if target_row.spec_json:
                try:
                    raw_spec = json.loads(str(target_row.spec_json))
                    if isinstance(raw_spec, dict):
                        parsed_spec = raw_spec
                except (TypeError, ValueError):
                    parsed_spec = {}
            if resolved_label is None:
                spec_label = parsed_spec.get("label") or parsed_spec.get("local_label")
                if isinstance(spec_label, str) and spec_label.strip():
                    resolved_label = spec_label.strip()
                elif target_row.target_key:
                    resolved_label = str(target_row.target_key)
            if not resolved_brief_keys:
                raw_keys = parsed_spec.get("brief_keys") or parsed_spec.get("experiment_keys")
                if isinstance(raw_keys, list):
                    resolved_brief_keys = [str(k) for k in raw_keys if isinstance(k, str)]

        commit_row = conn.execute(
            text(
                "SELECT commit_ref, evaluation_attempt_ref, closure_json "
                "FROM rg_target_commits WHERE target_ref = :target_ref"
            ),
            {"target_ref": target_ref},
        ).first()
        meas_row = conn.execute(
            text(
                "SELECT manifest_ref FROM rg_target_root_measurements "
                "WHERE target_ref = :target_ref"
            ),
            {"target_ref": target_ref},
        ).first()

        if commit_row is not None:
            if explicit_commit_ref is not None and str(commit_row.commit_ref) != explicit_commit_ref:
                raise ValueError("target_outcome_card_target_mismatch")
            if resolved_commit_ref is None:
                resolved_commit_ref = str(commit_row.commit_ref)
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
                        closure=parsed_closure,
                    )
        elif explicit_commit_ref is not None:
            foreign_commit = conn.execute(
                text("SELECT target_ref FROM rg_target_commits WHERE commit_ref = :cref"),
                {"cref": explicit_commit_ref},
            ).first()
            if foreign_commit is not None and str(foreign_commit.target_ref) != target_ref:
                raise ValueError("target_outcome_card_target_mismatch")
            if target_row is not None:
                raise ValueError("target_outcome_card_target_mismatch")
        if meas_row is not None:
            manifest_meta_row = conn.execute(
                text(
                    "SELECT result_document_json FROM rm_target_root_completion_manifests "
                    "WHERE manifest_ref = :mref"
                ),
                {"mref": str(meas_row.manifest_ref)},
            ).first()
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
            formal_runs = _query_immutable_formal_runs(
                conn,
                target_ref,
                result_document=result_document,
                run_summary_cap=budget.run_summary_cap,
                metric_value_max_bytes=256,
                include_display_fields=True,
                raw_result_document_json=raw_result_document_json,
                manifest_reader=manifest_reader,
            )

        if status is None and terminal is None and resolved_commit_ref is None:
            handoff_row = conn.execute(
                text(
                    "SELECT manifest_ref, handoff_json "
                    "FROM ar_target_handoff_manifests "
                    "WHERE target_ref = :target_ref ORDER BY rowid DESC LIMIT 1"
                ),
                {"target_ref": target_ref},
            ).first()
            if handoff_row is not None:
                try:
                    handoff_obj = json.loads(str(handoff_row.handoff_json))
                except (TypeError, ValueError):
                    handoff_obj = {}
                term = handoff_obj.get("terminal") if isinstance(handoff_obj, dict) else None
                if isinstance(term, Mapping):
                    parsed_term = _extract_terminal_mapping(
                        term, default_handoff_ref=str(handoff_row.manifest_ref)
                    )
                    if parsed_term is not None:
                        db_inferred_status = str(parsed_term["status"])
                        if db_inferred_status == "committed":
                            if resolved_commit_ref is None and parsed_term.get("commit_ref"):
                                resolved_commit_ref = str(parsed_term["commit_ref"])
                        else:
                            db_inferred_barrier_kind = str(parsed_term["barrier_kind"])
                            db_inferred_barrier_origin = str(parsed_term["barrier_origin"])
                            db_inferred_barrier_reason = (
                                str(parsed_term["barrier_reason"])
                                if parsed_term.get("barrier_reason") is not None
                                else None
                            )
                            db_inferred_attempted_work = (
                                str(parsed_term["attempted_work"])
                                if parsed_term.get("attempted_work") is not None
                                else None
                            )
                            db_inferred_evidence_refs = parsed_term.get("evidence_refs")
                            db_inferred_required_changes = parsed_term.get("required_changes")
                            db_inferred_diagnostics_summary = (
                                str(parsed_term["diagnostics_summary"])
                                if parsed_term.get("diagnostics_summary") is not None
                                else None
                            )
                            db_handoff_ref = parsed_term.get("handoff_manifest_ref")
            if db_inferred_status is None:
                lc = conn.execute(
                    text(
                        "SELECT status FROM ar_target_root_lifecycles "
                        "WHERE target_ref = :target_ref "
                        "ORDER BY created_at DESC, lifecycle_ref DESC LIMIT 1"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if lc is not None:
                    if lc.status in _RUNNING_ALIASES:
                        db_inferred_status = "running"
                    elif lc.status == "cancelled":
                        db_inferred_status = "cancelled"
                    elif lc.status == "failed":
                        db_inferred_status = "technical_blocker"
            if db_inferred_status is None:
                fe = conn.execute(
                    text(
                        "SELECT state FROM ar_target_frontier_entries "
                        "WHERE target_ref = :target_ref"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if fe is not None and str(fe.state) == "running":
                    db_inferred_status = "running"
            if db_inferred_status is None:
                declined_auth = conn.execute(
                    text(
                        "SELECT r.request_ref, r.status, d.decision, e.reason_code, r.obligation, r.business_purpose "
                        "FROM owner_human_requests r "
                        "LEFT JOIN owner_human_request_dispositions d ON d.request_ref = r.request_ref "
                        "LEFT JOIN owner_human_request_evaluations e ON e.evaluation_ref = d.evaluation_ref "
                        "WHERE r.kind = 'capability_authorization' "
                        "AND ("
                        "  json_extract(r.target_assertion_json, '$.condition.target_ref') = :target_ref "
                        "  OR json_extract(r.target_assertion_json, '$.target_ref') = :target_ref"
                        ") "
                        "ORDER BY r.is_current DESC, r.revision DESC, r.created_at DESC LIMIT 1"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if declined_auth is not None and (
                    str(declined_auth.status) == "declined"
                    or str(declined_auth.decision or "") == "declined"
                    or (
                        str(declined_auth.status) == "unsatisfied"
                        and str(declined_auth.reason_code or "")
                        in {"human_declined_exact_obligation", "target_authorization_declined"}
                    )
                ):
                    db_inferred_status = "cancelled"
                    db_inferred_barrier_kind = "authorization_declined"
                    db_inferred_barrier_origin = "system"
                    db_inferred_barrier_reason = (
                        str(declined_auth.business_purpose or declined_auth.obligation or "")
                        or "High-risk authorization declined by human."
                    )

    if research_graph is not None and hasattr(research_graph, "_database"):
        if connection is not None:
            _load_db(connection)
        else:
            with research_graph._database.read_snapshot() as conn:
                _load_db(conn)

    final_status, barrier = _infer_terminal_card_state(
        status=status if status is not None else db_inferred_status,
        terminal=terminal,
        commit_ref=resolved_commit_ref,
        barrier_kind=barrier_kind if barrier_kind is not None else db_inferred_barrier_kind,
        barrier_origin=barrier_origin if barrier_origin is not None else db_inferred_barrier_origin,
        barrier_reason=barrier_reason if barrier_reason is not None else db_inferred_barrier_reason,
        attempted_work=attempted_work if attempted_work is not None else db_inferred_attempted_work,
        evidence_refs=evidence_refs if evidence_refs is not None else db_inferred_evidence_refs,
        required_changes=required_changes if required_changes is not None else db_inferred_required_changes,
        diagnostics_summary=db_inferred_diagnostics_summary,
        handoff_manifest_ref=db_handoff_ref,
    )

    if final_status == "committed":
        if not formal_runs and fallback_commit is not None:
            raw_fallback_metrics_json: str | None = None
            if isinstance(raw_closure_json, str) and raw_closure_json.strip():
                try:
                    closure_entries, _ = _extract_raw_json_object_entries(raw_closure_json)
                    for key, _vd, vs, _ve in closure_entries:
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
            fallback_runs = _extract_fallback_metrics_from_commit(
                fallback_commit, metric_value_max_bytes=256
            )
            for run in fallback_runs:
                run["_method_label"] = str(run.get("run_key") or "primary")
                run["_metrics_pairs"] = _extract_exact_metric_pairs(
                    raw_fallback_metrics_json,
                    fallback_dict=run.get("metrics") if isinstance(run.get("metrics"), dict) else None,
                )
            formal_runs = fallback_runs

        if result_document is None and fallback_commit is not None and isinstance(
            getattr(fallback_commit, "closure", None), dict
        ):
            result_content = fallback_commit.closure.get("result_content")
            if isinstance(result_content, dict):
                result_document = (
                    result_content["content"]
                    if isinstance(result_content.get("content"), dict)
                    else result_content
                )
            if not raw_research_notes and isinstance(fallback_commit.closure.get("research_notes"), list):
                raw_research_notes = [
                    item
                    for item in fallback_commit.closure["research_notes"]
                    if isinstance(item, dict)
                ]

    doc = result_document if isinstance(result_document, dict) else {}
    non_executed_runs = (
        _extract_non_executed_runs(doc, reason_cap=budget.run_summary_cap, max_items=None)
        if final_status == "committed"
        else []
    )
    all_runs = (
        _group_formal_runs_for_card(formal_runs, non_executed_runs)
        if final_status == "committed"
        else []
    )
    shown_runs = all_runs[:effective_max_runs]
    notes_text = _trim_text(doc.get("notes"), budget.notes_cap) if final_status == "committed" else None
    summary_text = _trim_text(doc.get("summary"), budget.summary_cap) if final_status == "committed" else None
    projected_notes = (
        _project_research_notes(raw_research_notes, note_max_chars=budget.note_max_chars)
        if final_status == "committed"
        else []
    )

    card: dict[str, object] = {
        "target_ref": target_ref,
        "status": final_status,
        **({"label": resolved_label} if resolved_label else {}),
        **({"brief_keys": resolved_brief_keys} if resolved_brief_keys else {}),
        **({"commit_ref": resolved_commit_ref} if resolved_commit_ref else {}),
        "runs": shown_runs,
        "runs_total": len(all_runs),
        "runs_truncated": len(all_runs) > len(shown_runs),
        "detail_reader": _detail_reader(target_ref),
    }
    if barrier is not None:
        card["barrier"] = barrier
    if notes_text is not None:
        card["notes"] = notes_text
    if summary_text is not None:
        card["summary"] = summary_text
    if projected_notes:
        card["research_notes"] = projected_notes
    if budget.include_candidates and final_status == "committed":
        candidates = _normalize_candidates_for_card(doc)
        if candidates is not None:
            card["candidates"] = candidates
    return card


def project_target_outcome_cards(
    research_graph: Any | None,
    target_specs: Sequence[Mapping[str, object]],
    *,
    profile: str = "stage",
    max_runs: int | None = None,
) -> list[dict[str, object]]:
    """Project all Target outcome cards without ever dropping any terminal state."""
    cards: list[dict[str, object]] = []
    if research_graph is not None and hasattr(research_graph, "_database"):
        with research_graph._database.read_snapshot() as conn:
            for spec in target_specs:
                cards.append(
                    project_target_outcome_card(
                        research_graph,
                        profile=profile,
                        max_runs=max_runs,
                        connection=conn,
                        **{k: v for k, v in spec.items() if k not in {"profile", "connection"}},
                    )
                )
    else:
        for spec in target_specs:
            cards.append(
                project_target_outcome_card(
                    None,
                    profile=profile,
                    max_runs=max_runs,
                    **{k: v for k, v in spec.items() if k not in {"profile", "connection"}},
                )
            )
    return cards


TARGET_STATUS_DISTRIBUTION_KEYS: tuple[str, ...] = (
    "committed",
    "semantic_barrier",
    "technical_blocker",
    "cancelled",
    "running",
    "pending",
)


def _strip_target_prefix(value: str) -> str:
    return value[len("target:") :] if value.startswith("target:") else value


def batch_resolve_target_statuses(
    connection: Any,
    target_refs: Sequence[str],
    *,
    quest_ref: str | None = None,
) -> dict[str, str]:
    """Batch-resolve authoritative 4+2 Target status strictly from SQLite tables (zero disk IO)."""
    unique_refs = sorted({str(ref) for ref in target_refs if isinstance(ref, str) and ref})
    if not unique_refs:
        return {}

    wanted_tables = (
        "rg_target_commits",
        "ar_target_handoff_manifests",
        "ar_target_root_lifecycles",
        "ar_target_frontier_entries",
        "owner_human_requests",
        "owner_human_request_dispositions",
        "owner_human_request_evaluations",
        "rg_goal_work_intents",
        "rg_quest_goal_revisions",
        "rg_quest_goal_heads",
        "ar_target_goal_admission_blocks",
    )
    placeholders = ",".join(f":t{i}" for i in range(len(wanted_tables)))
    tables = {
        str(row[0])
        for row in connection.execute(
            text(f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({placeholders})"),
            {f"t{i}": name for i, name in enumerate(wanted_tables)},
        ).all()
    }

    statuses: dict[str, str] = {}
    trefs_json = json.dumps(unique_refs)

    if "rg_target_commits" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref FROM rg_target_commits "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": trefs_json},
        ).all():
            statuses[str(row[0])] = "committed"

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and "ar_target_handoff_manifests" in tables:
        latest_handoffs: dict[str, tuple[str, str | None]] = {}
        for row in connection.execute(
            text(
                "SELECT target_ref, handoff_json, semantic_barrier_fact_ref "
                "FROM ar_target_handoff_manifests "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs)) "
                "ORDER BY rowid ASC"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            latest_handoffs[str(row[0])] = (
                str(row[1] or ""),
                str(row[2]) if row[2] else None,
            )
        for tref, (hjson, sem_ref) in latest_handoffs.items():
            if sem_ref:
                statuses[tref] = "semantic_barrier"
                continue
            try:
                handoff_obj = json.loads(hjson) if hjson else {}
            except (TypeError, ValueError):
                handoff_obj = {}
            term = handoff_obj.get("terminal") if isinstance(handoff_obj, dict) else None
            if isinstance(term, Mapping):
                parsed = _extract_terminal_mapping(term, default_handoff_ref=None)
                if parsed is not None:
                    parsed_status = str(parsed["status"])
                    if parsed_status in TARGET_OUTCOME_STATUSES:
                        statuses[tref] = parsed_status

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and "ar_target_root_lifecycles" in tables:
        latest_lc: dict[str, str] = {}
        for row in connection.execute(
            text(
                "SELECT target_ref, status FROM ar_target_root_lifecycles "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs)) "
                "ORDER BY created_at ASC, lifecycle_ref ASC"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            latest_lc[str(row[0])] = str(row[1] or "").lower()
        for tref, lc_status in latest_lc.items():
            if lc_status in _RUNNING_ALIASES:
                statuses[tref] = "running"
            elif lc_status == "cancelled":
                statuses[tref] = "cancelled"
            elif lc_status in {"failed", "interrupted"}:
                statuses[tref] = "technical_blocker"

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and "ar_target_frontier_entries" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref, state FROM ar_target_frontier_entries "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            if str(row[1] or "") == "running":
                statuses[str(row[0])] = "running"

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and {
        "owner_human_requests",
        "owner_human_request_dispositions",
        "owner_human_request_evaluations",
    } <= tables:
        seen_auth: set[str] = set()
        for row in connection.execute(
            text(
                "SELECT COALESCE("
                "  json_extract(r.target_assertion_json, '$.condition.target_ref'), "
                "  json_extract(r.target_assertion_json, '$.target_ref')"
                ") AS target_ref, r.status, d.decision, e.reason_code "
                "FROM owner_human_requests r "
                "LEFT JOIN owner_human_request_dispositions d ON d.request_ref = r.request_ref "
                "LEFT JOIN owner_human_request_evaluations e ON e.evaluation_ref = d.evaluation_ref "
                "WHERE r.kind = 'capability_authorization' "
                "AND ("
                "  json_extract(r.target_assertion_json, '$.condition.target_ref') IN (SELECT value FROM json_each(:trefs)) "
                "  OR json_extract(r.target_assertion_json, '$.target_ref') IN (SELECT value FROM json_each(:trefs))"
                ") "
                "ORDER BY r.is_current DESC, r.revision DESC, r.created_at DESC"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            tref = str(row[0] or "")
            if not tref or tref in seen_auth:
                continue
            seen_auth.add(tref)
            req_status = str(row[1] or "")
            decision = str(row[2] or "")
            reason_code = str(row[3] or "")
            if (
                req_status == "declined"
                or decision == "declined"
                or (
                    req_status == "unsatisfied"
                    and reason_code
                    in {"human_declined_exact_obligation", "target_authorization_declined"}
                )
            ):
                statuses[tref] = "cancelled"

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and "ar_target_goal_admission_blocks" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref FROM ar_target_goal_admission_blocks "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            statuses[str(row[0])] = "cancelled"

    remaining = [ref for ref in unique_refs if ref not in statuses]
    if remaining and quest_ref and {"rg_goal_work_intents", "rg_quest_goal_revisions"} <= tables:
        head_clause = (
            " AND (NOT EXISTS (SELECT 1 FROM rg_quest_goal_heads h WHERE h.quest_ref = r.quest_ref) "
            "      OR r.sequence <= (SELECT h.current_sequence FROM rg_quest_goal_heads h WHERE h.quest_ref = r.quest_ref))"
            if "rg_quest_goal_heads" in tables
            else ""
        )
        remaining_set = set(remaining)
        for row in connection.execute(
            text(
                "SELECT i.work_ref "
                "FROM rg_goal_work_intents i "
                "JOIN rg_quest_goal_revisions r ON r.revision_ref = i.revision_ref "
                f"WHERE r.quest_ref = :quest AND i.decision_kind = 'do_not_start'{head_clause}"
            ),
            {"quest": quest_ref},
        ).all():
            tref = _strip_target_prefix(str(row[0] or ""))
            if tref in remaining_set:
                statuses[tref] = "cancelled"

    for tref in unique_refs:
        statuses.setdefault(tref, "pending")
    return statuses


def summarize_target_status_counts(statuses: Iterable[str]) -> dict[str, int]:
    """Return authoritative 4+2 distribution counts (never a synthetic completion rate)."""
    counts = {key: 0 for key in TARGET_STATUS_DISTRIBUTION_KEYS}
    for raw in statuses:
        if raw in counts:
            counts[raw] += 1
        elif raw in _RUNNING_ALIASES:
            counts["running"] += 1
        else:
            counts["pending"] += 1
    return counts


def normalize_bundle_escalation(raw: object) -> dict[str, object] | None:
    """Normalize BundleReport.escalation cleanly without ever classifying it as failure."""
    if not isinstance(raw, Mapping):
        return None
    kind = _trim_text(raw.get("kind"), 120) or ""
    reason = _trim_text(raw.get("reason"), 320) or ""
    details = _trim_text(raw.get("details"), 400) or ""
    suggested = _trim_text(raw.get("suggested_changes"), 320)
    raw_refs = raw.get("evidence_refs")
    evidence_refs = (
        [str(item).strip() for item in raw_refs if isinstance(item, str) and item.strip()][:16]
        if isinstance(raw_refs, Sequence) and not isinstance(raw_refs, (str, bytes))
        else []
    )
    if not (kind or reason or details or suggested or evidence_refs):
        return None
    out: dict[str, object] = {
        "kind": kind,
        "reason": reason,
        "details": details,
    }
    if suggested:
        out["suggested_changes"] = suggested
    if evidence_refs:
        out["evidence_refs"] = evidence_refs
    return out


def build_bundle_summary(
    *,
    statuses: Iterable[str],
    report_accepted: bool = False,
    skipped: bool = False,
    escalation: object = None,
    notes: object = None,
) -> dict[str, object]:
    """Build the canonical homomorphic bundle_summary shared by runtime_status & research_overview."""
    counts = summarize_target_status_counts(statuses)
    return {
        "total": sum(counts.values()),
        "counts": counts,
        "report_accepted": bool(report_accepted),
        "skipped": bool(skipped),
        "escalation": normalize_bundle_escalation(escalation),
        "notes": _trim_text(notes, 320),
    }
