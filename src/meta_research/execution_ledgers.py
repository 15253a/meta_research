"""Durable execution ledgers, formal rejection queries, revocation checks, and CAS authoritative blocks.

Single source of truth shared by execution authorities, runtime_status, and Web API.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from meta_research.errors import ContractViolation, DomainRejected, InvariantViolation
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.rejection_backoff import evaluate_rejection_backoff


TARGET_REJECTION_LIMIT_ACK_EVENT = "target_root_lifecycle.rejection_limit_acknowledged"
STAGE_REJECTION_LIMIT_ACK_EVENT = "agent_runtime.stage_rejection_limit_acknowledged"

DEFAULT_MAX_RETRY_BACKOFF_SECONDS = 300.0
DEFAULT_COMPANION_RETRY_BASE_SECONDS = 10.0
DEFAULT_COMPANION_RETRY_MAX_SECONDS = 300.0
DEFAULT_DEEPFETCH_RETRY_BASE_SECONDS = 10.0
DEFAULT_DEEPFETCH_RETRY_MAX_SECONDS = 300.0
DEFAULT_RESOURCE_CIRCUIT_BASE_SECONDS = 30.0
DEFAULT_RESOURCE_CIRCUIT_MAX_SECONDS = 300.0


def stage_max_extra_rotations() -> int:
    return max(0, int(os.environ.get("META_RESEARCH_STAGE_MAX_ROTATIONS", "3")))


def target_max_extra_rotations() -> int:
    return max(0, int(os.environ.get("META_RESEARCH_TARGET_MAX_ROTATIONS", "3")))


def deepfetch_max_extra_retries() -> int:
    return max(0, int(os.environ.get("META_RESEARCH_DEEPFETCH_MAX_RETRIES", "3")))


def resource_circuit_threshold() -> int:
    return max(1, int(os.environ.get("META_RESEARCH_RESOURCE_CIRCUIT_THRESHOLD", "3")))


def companion_retry_config() -> tuple[float, float]:
    base = max(
        0.0,
        float(
            os.environ.get(
                "META_RESEARCH_COMPANION_RETRY_BASE_SECONDS",
                str(DEFAULT_COMPANION_RETRY_BASE_SECONDS),
            )
        ),
    )
    maximum = max(
        base,
        float(
            os.environ.get(
                "META_RESEARCH_COMPANION_RETRY_MAX_SECONDS",
                str(DEFAULT_COMPANION_RETRY_MAX_SECONDS),
            )
        ),
    )
    return base, maximum


def clamp_retry_deadline(
    next_retry_at: float | None,
    *,
    now: float,
    max_delay_seconds: float = DEFAULT_MAX_RETRY_BACKOFF_SECONDS,
    anchor_at: float | None = None,
) -> float | None:
    """Bound a persisted retry deadline against NTP backward clock jumps."""
    if next_retry_at is None:
        return None
    base = min(float(anchor_at), float(now)) if anchor_at is not None else float(now)
    ceiling = base + max(0.0, float(max_delay_seconds))
    if float(next_retry_at) > ceiling:
        return ceiling
    return float(next_retry_at)


def clamp_all_retry_deadlines_on_startup(
    connection,
    *,
    now: float | None = None,
    max_delay_seconds: float = DEFAULT_MAX_RETRY_BACKOFF_SECONDS,
) -> None:
    """Clamp persisted next_retry_at values on daemon startup so NTP jumps never stall queues."""
    current = time.time() if now is None else float(now)
    ceiling = current + max(0.0, float(max_delay_seconds))
    tables = {
        str(r[0])
        for r in connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).all()
    }
    if "ar_technical_retry_ledgers" in tables:
        connection.execute(
            text(
                "UPDATE ar_technical_retry_ledgers SET updated_at = :now "
                "WHERE updated_at > :now"
            ),
            {"now": current},
        )
        connection.execute(
            text(
                "UPDATE ar_technical_retry_ledgers SET next_retry_at = :ceiling, updated_at = :now "
                "WHERE next_retry_at IS NOT NULL AND next_retry_at > :ceiling"
            ),
            {"ceiling": ceiling, "now": current},
        )
    if "hc_companion_turns" in tables:
        comp_cols = {
            str(row[1])
            for row in connection.execute(text("PRAGMA table_info(hc_companion_turns)")).all()
        }
        _, comp_max = companion_retry_config()
        comp_ceiling = current + comp_max
        if "updated_at" in comp_cols:
            connection.execute(
                text(
                    "UPDATE hc_companion_turns SET updated_at = :now WHERE updated_at > :now"
                ),
                {"now": current},
            )
        if "next_retry_at" in comp_cols:
            connection.execute(
                text(
                    "UPDATE hc_companion_turns SET next_retry_at = :ceiling, updated_at = :now "
                    "WHERE next_retry_at IS NOT NULL AND next_retry_at > :ceiling"
                ),
                {"ceiling": comp_ceiling, "now": current},
            )


@dataclass(frozen=True, slots=True)
class FormalRejectionState:
    consecutive_rejections: int
    decision: str | None
    next_retry_at: float | None
    ack_gen: int
    latest_at: float | None
    last_code: str | None
    last_detail_code: str | None
    last_feedback: object | None


def _table_set(connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).all()
    }


_NON_FORMAL_CORRECTION_SCHEMAS = frozenset(
    {
        "meta-research/provider-native-turn-terminal/v1",
        "meta-research/provider-hard-ceiling/v1",
        "meta-research/provider-native-session-unavailable/v1",
    }
)


def _load_stage_formal_correction_events(
    connection,
    *,
    run_ref: str,
    tables: set[str],
) -> dict[str, tuple[float, str, str | None, object]]:
    """Map retired_attempt_ref -> (ts, code, detail, diag) for formal contract corrections."""
    events: dict[str, tuple[float, str, str | None, object]] = {}
    if not ({"ar_stage_attempt_replacements", "ar_safe_points"} <= tables):
        return events
    rep_rows = connection.execute(
        text(
            "SELECT replacement_attempt_ref, retired_attempt_ref, created_at "
            "FROM ar_stage_attempt_replacements "
            "WHERE run_ref = :run_ref AND reason_code = 'provider_result_correction' "
            "ORDER BY created_at DESC, replacement_attempt_ref DESC"
        ),
        {"run_ref": run_ref},
    ).mappings().all()
    for rep in rep_rows:
        ret_att_ref = str(rep["retired_attempt_ref"]) if rep["retired_attempt_ref"] else ""
        if not ret_att_ref or ret_att_ref in events:
            continue
        sp_rows = connection.execute(
            text(
                "SELECT checkpoint_json FROM ar_safe_points "
                "WHERE run_ref = :run_ref AND attempt_ref = :attempt_ref "
                "ORDER BY created_at DESC, safe_point_ref DESC LIMIT 8"
            ),
            {"run_ref": run_ref, "attempt_ref": ret_att_ref},
        ).mappings().all()
        cp: dict[str, Any] = {}
        for sp_row in sp_rows:
            raw_cp = sp_row["checkpoint_json"]
            if not raw_cp:
                continue
            try:
                parsed = json.loads(str(raw_cp))
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, dict) and parsed.get("action") == "provider_result_correction":
                cp = parsed
                break
        provider_exit = cp.get("provider_exit") if isinstance(cp.get("provider_exit"), dict) else {}
        if provider_exit.get("schema_ref") in _NON_FORMAL_CORRECTION_SCHEMAS:
            continue
        ts = float(rep["created_at"] or 0.0)
        failure = cp.get("failure") if isinstance(cp.get("failure"), dict) else {}
        code = str(failure.get("code") or "provider_result_correction")
        detail = provider_exit.get("contract_failure_detail_code")
        diag = provider_exit.get("contract_failure_diagnostics")
        events[ret_att_ref] = (ts, code, detail, diag)
    return events


def query_stage_formal_rejection_watermark(connection, *, run_ref: str) -> int:
    """Return max attempt generation across ordinary + formal correction rejections."""
    tables = _table_set(connection)
    max_gen = 0
    attempt_gen_by_ref: dict[str, int] = {}
    if "ar_stage_attempts" in tables:
        for row in connection.execute(
            text("SELECT attempt_ref, generation, status FROM ar_stage_attempts WHERE run_ref = :run_ref"),
            {"run_ref": run_ref},
        ).all():
            gen = int(row.generation)
            attempt_gen_by_ref[str(row.attempt_ref)] = gen
            if row.status == "rejected":
                max_gen = max(max_gen, gen)
    if "ar_stage_completion_rejections" in tables:
        for row in connection.execute(
            text("SELECT attempt_ref FROM ar_stage_completion_rejections WHERE run_ref = :run_ref"),
            {"run_ref": run_ref},
        ).all():
            if row.attempt_ref and str(row.attempt_ref) in attempt_gen_by_ref:
                max_gen = max(max_gen, attempt_gen_by_ref[str(row.attempt_ref)])
    correction_events = _load_stage_formal_correction_events(
        connection, run_ref=run_ref, tables=tables
    )
    for att_ref in correction_events:
        if att_ref in attempt_gen_by_ref:
            max_gen = max(max_gen, attempt_gen_by_ref[att_ref])
    if "rg_target_graph_rejections" in tables:
        for row in connection.execute(
            text("SELECT attempt_ref FROM rg_target_graph_rejections WHERE run_ref = :run_ref"),
            {"run_ref": run_ref},
        ).all():
            if row.attempt_ref and str(row.attempt_ref) in attempt_gen_by_ref:
                max_gen = max(max_gen, attempt_gen_by_ref[str(row.attempt_ref)])
    return max_gen


def query_stage_formal_rejection_state(
    connection,
    *,
    run_ref: str,
    current_attempt_ref: str | None = None,
    request_ref: str | None = None,
    stage_key: str | None = None,
    now: float | None = None,
) -> FormalRejectionState:
    """Single source of truth for Stage consecutive formal rejections (Ledger 1).

    Technical rotations (attempts retired by ar_stage_attempt_replacements with
    reason_code != 'provider_result_correction', or closed without formal
    submission acceptance) neither increment nor reset the formal rejection streak.
    Acknowledged generation is checked strictly by attempt generation > ack_gen.
    """
    current_now = time.time() if now is None else float(now)
    tables = _table_set(connection)
    ack_gen = 0
    if "durable_feed" in tables:
        feed_cols = {
            str(r[1])
            for r in connection.execute(text("PRAGMA table_info(durable_feed)")).all()
        }
        if {"event_type", "payload_json"} <= feed_cols:
            ack_row = connection.execute(
                text(
                    "SELECT json_extract(payload_json, '$.acknowledged_up_to_generation') AS ack_gen "
                    "FROM durable_feed WHERE event_type = :event_type "
                    "AND json_extract(payload_json, '$.run_ref') = :run_ref "
                    "ORDER BY revision DESC LIMIT 1"
                ),
                {"event_type": STAGE_REJECTION_LIMIT_ACK_EVENT, "run_ref": run_ref},
            ).first()
            if ack_row is not None and ack_row.ack_gen is not None:
                try:
                    ack_gen = int(ack_row.ack_gen)
                except (TypeError, ValueError):
                    ack_gen = 0

    attempt_gen_by_ref: dict[str, int] = {}
    technical_retired_attempts: set[str] = set()
    if "ar_stage_attempt_replacements" in tables:
        rep_all = connection.execute(
            text(
                "SELECT retired_attempt_ref, reason_code FROM ar_stage_attempt_replacements "
                "WHERE run_ref = :run_ref"
            ),
            {"run_ref": run_ref},
        ).all()
        for rep in rep_all:
            if rep.retired_attempt_ref and str(rep.reason_code) not in {
                "provider_result_correction",
                "root_completion_rejected",
            }:
                technical_retired_attempts.add(str(rep.retired_attempt_ref))

    retired_fence_attempts: set[str] = set()
    if "ar_execution_fences" in tables:
        fen_rows = connection.execute(
            text(
                "SELECT attempt_ref, status FROM ar_execution_fences WHERE run_ref = :run_ref"
            ),
            {"run_ref": run_ref},
        ).all()
        for frow in fen_rows:
            if frow.attempt_ref and str(frow.status) == "retired":
                retired_fence_attempts.add(str(frow.attempt_ref))

    formal_corrections = _load_stage_formal_correction_events(
        connection, run_ref=run_ref, tables=tables
    )

    rejected_keys: set[tuple[int, str]] = set()
    anchor_at: float | None = None
    streak_floor_gen = ack_gen
    if "ar_stage_attempts" in tables:
        attempt_rows = connection.execute(
            text(
                "SELECT attempt_ref, generation, status, submission_ref, closed_at "
                "FROM ar_stage_attempts WHERE run_ref = :run_ref ORDER BY generation DESC"
            ),
            {"run_ref": run_ref},
        ).all()
        for row in attempt_rows:
            attempt_gen_by_ref[str(row.attempt_ref)] = int(row.generation)
        for row in attempt_rows:
            att_ref = str(row.attempt_ref)
            gen = int(row.generation)
            if current_attempt_ref is not None and att_ref == current_attempt_ref:
                continue
            is_formal_correction = att_ref in formal_corrections
            is_technical_retirement = (
                att_ref in technical_retired_attempts
                or att_ref in retired_fence_attempts
                or (row.status in {"failed", "superseded", "retired", "replaced"})
                or (row.status == "completed" and row.submission_ref is None)
            )
            if (
                row.status in {"running", "active", "pending"}
                and not is_formal_correction
                and not is_technical_retirement
            ):
                continue
            if gen <= ack_gen:
                break
            if row.status == "rejected" or is_formal_correction:
                rejected_keys.add((gen, att_ref))
                if anchor_at is None:
                    if row.closed_at is not None:
                        anchor_at = float(row.closed_at)
                    elif is_formal_correction:
                        anchor_at = formal_corrections[att_ref][0]
                continue
            if is_technical_retirement:
                continue
            # Formal acceptance ('completed' with submission_ref or 'executed' accepted) breaks streak
            streak_floor_gen = max(streak_floor_gen, gen)
            break

    def _is_post_ack(att_ref: str | None) -> bool:
        if not att_ref:
            return streak_floor_gen == 0
        gen = attempt_gen_by_ref.get(att_ref)
        if gen is None:
            return False
        return gen > streak_floor_gen

    latest_event: tuple[float, str, str | None, object] | None = None

    if "ar_stage_completion_rejections" in tables:
        sc_rows = connection.execute(
            text(
                "SELECT rejection_ref, attempt_ref, reason_code, detail_code, feedback_json, rejected_at "
                "FROM ar_stage_completion_rejections WHERE run_ref = :run_ref "
                "ORDER BY rejected_at DESC, rejection_ref DESC"
            ),
            {"run_ref": run_ref},
        ).mappings().all()
        for row in sc_rows:
            att = str(row["attempt_ref"]) if row["attempt_ref"] else None
            if not _is_post_ack(att):
                continue
            if att:
                rejected_keys.add((attempt_gen_by_ref[att], att))
            else:
                rejected_keys.add((0, f"sc:{row['rejection_ref']}"))
            ts = float(row["rejected_at"] or 0.0)
            fb = row["feedback_json"]
            if fb:
                try:
                    fb = json.loads(str(fb))
                except (TypeError, ValueError):
                    pass
            if latest_event is None or ts >= latest_event[0]:
                latest_event = (ts, str(row["reason_code"] or ""), row["detail_code"], fb)

    for ret_att_ref, (ts, code, detail, diag) in formal_corrections.items():
        if not _is_post_ack(ret_att_ref):
            continue
        rejected_keys.add((attempt_gen_by_ref[ret_att_ref], ret_att_ref))
        if latest_event is None or ts >= latest_event[0]:
            latest_event = (ts, code, detail, diag)

    if stage_key == "bundle" and request_ref and "rg_target_graph_rejections" in tables:
        tg_rows = connection.execute(
            text(
                "SELECT rejection_ref, attempt_ref, reason_code, feedback_json, rejected_at "
                "FROM rg_target_graph_rejections WHERE request_ref = :req OR run_ref = :run_ref "
                "ORDER BY rejected_at DESC"
            ),
            {"req": request_ref, "run_ref": run_ref},
        ).mappings().all()
        for row in tg_rows:
            att = str(row["attempt_ref"]) if row["attempt_ref"] else None
            if not _is_post_ack(att):
                continue
            if att:
                rejected_keys.add((attempt_gen_by_ref[att], att))
            else:
                rejected_keys.add((0, f"tg:{row['rejection_ref']}"))
            ts = float(row["rejected_at"] or 0.0)
            fb = row["feedback_json"]
            if fb:
                try:
                    fb = json.loads(str(fb))
                except (TypeError, ValueError):
                    pass
            if latest_event is None or ts >= latest_event[0]:
                latest_event = (ts, str(row["reason_code"] or "target_graph_rejected"), None, fb)

    total_count = len(rejected_keys)
    if total_count <= 0:
        return FormalRejectionState(
            consecutive_rejections=0,
            decision=None,
            next_retry_at=None,
            ack_gen=ack_gen,
            latest_at=None,
            last_code=None,
            last_detail_code=None,
            last_feedback=None,
        )
    ts, code, detail_code, feedback = latest_event or (
        0.0,
        "stage_completion_rejected",
        None,
        None,
    )
    effective_anchor = anchor_at if anchor_at is not None else (ts if ts > 0 else current_now)
    effective_anchor = min(effective_anchor, current_now)
    decision, next_retry_at = evaluate_rejection_backoff(
        consecutive_rejections=total_count,
        anchor_at=effective_anchor,
        now=current_now,
    )
    return FormalRejectionState(
        consecutive_rejections=total_count,
        decision=decision,
        next_retry_at=next_retry_at,
        ack_gen=ack_gen,
        latest_at=ts if ts > 0 else effective_anchor,
        last_code=code,
        last_detail_code=detail_code,
        last_feedback=feedback,
    )


def query_target_formal_rejection_state(
    connection,
    *,
    target_ref: str,
    target_run_ref: str,
    now: float | None = None,
) -> FormalRejectionState:
    """Single source of truth for Target consecutive formal rejections (Ledger 1)."""
    current_now = time.time() if now is None else float(now)
    tables = _table_set(connection)
    ack_gen = 0
    if "durable_feed" in tables:
        feed_cols = {
            str(r[1])
            for r in connection.execute(text("PRAGMA table_info(durable_feed)")).all()
        }
        if {"event_type", "payload_json"} <= feed_cols:
            ack_row = connection.execute(
                text(
                    "SELECT json_extract(payload_json, '$.acknowledged_up_to_generation') AS ack_gen "
                    "FROM durable_feed WHERE event_type = :event_type "
                    "AND json_extract(payload_json, '$.target_ref') = :target_ref "
                    "AND json_extract(payload_json, '$.target_run_ref') = :target_run_ref "
                    "ORDER BY revision DESC LIMIT 1"
                ),
                {
                    "event_type": TARGET_REJECTION_LIMIT_ACK_EVENT,
                    "target_ref": target_ref,
                    "target_run_ref": target_run_ref,
                },
            ).first()
            if ack_row is not None and ack_row.ack_gen is not None:
                try:
                    ack_gen = int(ack_row.ack_gen)
                except (TypeError, ValueError):
                    ack_gen = 0

    if not {"ar_target_root_completions", "ar_target_root_completion_rejections"} <= tables:
        return FormalRejectionState(0, None, None, ack_gen, None, None, None, None)

    comp_rows = connection.execute(
        text(
            "SELECT c.generation, c.accepted_at, c.candidate_rejection_code, c.candidate_rejection_feedback, "
            "       r.code AS rej_code, r.feedback AS rej_feedback, r.rejected_at AS rej_at "
            "FROM ar_target_root_completions c "
            "LEFT JOIN ar_target_root_completion_rejections r ON r.completion_ref = c.completion_ref "
            "WHERE c.target_ref = :target_ref AND c.target_run_ref = :target_run_ref "
            "ORDER BY c.generation DESC"
        ),
        {"target_ref": target_ref, "target_run_ref": target_run_ref},
    ).mappings().all()

    count = 0
    latest = None
    for row in comp_rows:
        gen = int(row["generation"])
        is_rejected = row["rej_code"] is not None or row["candidate_rejection_code"] is not None
        if not is_rejected or gen <= ack_gen:
            break
        count += 1
        if latest is None:
            latest = row

    if count <= 0 or latest is None:
        return FormalRejectionState(0, None, None, ack_gen, None, None, None, None)

    anchor_raw = latest["rej_at"] or latest["accepted_at"]
    anchor_at = float(anchor_raw) if isinstance(anchor_raw, (int, float)) else current_now
    anchor_at = min(anchor_at, current_now)
    decision, next_retry_at = evaluate_rejection_backoff(
        consecutive_rejections=count,
        anchor_at=anchor_at,
        now=current_now,
    )
    last_code = str(latest["rej_code"] or latest["candidate_rejection_code"] or "target_completion_rejected")
    last_feedback = latest["rej_feedback"] or latest["candidate_rejection_feedback"]
    return FormalRejectionState(
        consecutive_rejections=count,
        decision=decision,
        next_retry_at=next_retry_at,
        ack_gen=ack_gen,
        latest_at=anchor_at,
        last_code=last_code,
        last_detail_code=None,
        last_feedback=last_feedback,
    )


# ---------------------------------------------------------------------------
# Ledger 2 & Ledger 3: Technical retries & Resource circuit breakers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TechnicalRetryState:
    ledger_key: str
    ledger_kind: str
    scope_kind: str
    scope_ref: str
    resource_key: str | None
    retry_count: int
    max_retries: int
    generation: int
    next_retry_at: float | None
    exhausted: bool
    last_error_code: str | None
    last_detail_kind: str | None


def read_technical_retry_ledger(
    connection,
    ledger_key: str,
    *,
    now: float | None = None,
    max_delay_seconds: float = DEFAULT_MAX_RETRY_BACKOFF_SECONDS,
) -> TechnicalRetryState | None:
    current_now = time.time() if now is None else float(now)
    row = connection.execute(
        text("SELECT * FROM ar_technical_retry_ledgers WHERE ledger_key = :k"),
        {"k": ledger_key},
    ).first()
    if row is None:
        return None
    clamped = clamp_retry_deadline(
        row.next_retry_at,
        now=current_now,
        max_delay_seconds=max_delay_seconds,
        anchor_at=row.updated_at,
    )
    return TechnicalRetryState(
        ledger_key=str(row.ledger_key),
        ledger_kind=str(row.ledger_kind),
        scope_kind=str(row.scope_kind),
        scope_ref=str(row.scope_ref),
        resource_key=str(row.resource_key) if row.resource_key is not None else None,
        retry_count=int(row.retry_count),
        max_retries=int(row.max_retries),
        generation=int(row.generation),
        next_retry_at=clamped,
        exhausted=bool(row.exhausted),
        last_error_code=str(row.last_error_code) if row.last_error_code is not None else None,
        last_detail_kind=str(row.last_detail_kind) if row.last_detail_kind is not None else None,
    )


def record_technical_retry_attempt(
    connection,
    *,
    ledger_key: str,
    ledger_kind: str,
    scope_kind: str,
    scope_ref: str,
    max_retries: int,
    now: float | None = None,
    error_code: str | None = None,
    detail_kind: str | None = None,
    resource_key: str | None = None,
    base_delay_seconds: float = 10.0,
    max_delay_seconds: float = DEFAULT_MAX_RETRY_BACKOFF_SECONDS,
    block_scope_kind: str | None = None,
    block_run_ref: str | None = None,
    block_target_ref: str | None = None,
    block_reason: str | None = None,
    block_summary: str | None = None,
    block_summary_zh: str | None = None,
    block_action_hint_zh: str | None = None,
    block_allowed_actions: tuple[str, ...] = ("reset_retry_budget",),
) -> tuple[bool, bool, TechnicalRetryState]:
    """Consume one extra technical retry or mark exhausted + open authoritative block.

    Returns ``(allowed, exhausted, state)``. Must be called inside caller's write tx.
    """
    current_now = time.time() if now is None else float(now)
    existing = connection.execute(
        text("SELECT * FROM ar_technical_retry_ledgers WHERE ledger_key = :k"),
        {"k": ledger_key},
    ).first()
    if existing is None:
        current_count = 0
        generation = 1
        already_exhausted = False
    else:
        current_count = int(existing.retry_count)
        generation = int(existing.generation)
        already_exhausted = bool(existing.exhausted)

    if already_exhausted or current_count >= max_retries:
        # Exhausted: block further retries and open authoritative block if requested
        if existing is None:
            connection.execute(
                text(
                    "INSERT INTO ar_technical_retry_ledgers "
                    "(ledger_key, ledger_kind, scope_kind, scope_ref, resource_key, "
                    "retry_count, max_retries, generation, next_retry_at, last_error_code, "
                    "last_detail_kind, exhausted, updated_at) VALUES "
                    "(:k, :lk, :sk, :sref, :rkey, :cnt, :max_r, :gen, NULL, :ec, :dk, 1, :now)"
                ),
                {
                    "k": ledger_key,
                    "lk": ledger_kind,
                    "sk": scope_kind,
                    "sref": scope_ref,
                    "rkey": resource_key,
                    "cnt": current_count,
                    "max_r": max_retries,
                    "gen": generation,
                    "ec": error_code,
                    "dk": detail_kind,
                    "now": current_now,
                },
            )
        else:
            connection.execute(
                text(
                    "UPDATE ar_technical_retry_ledgers SET exhausted = 1, max_retries = :max_r, "
                    "next_retry_at = NULL, last_error_code = :ec, last_detail_kind = :dk, "
                    "updated_at = :now WHERE ledger_key = :k"
                ),
                {
                    "k": ledger_key,
                    "max_r": max_retries,
                    "ec": error_code,
                    "dk": detail_kind,
                    "now": current_now,
                },
            )
        if block_reason is not None:
            eff_scope_kind = block_scope_kind or ("resource" if scope_kind == "resource" else ("target" if scope_kind == "target" else "stage"))
            upsert_authoritative_block(
                connection,
                block_id=f"{eff_scope_kind}:{scope_ref}:{block_reason}",
                scope_kind=eff_scope_kind,
                scope_ref=scope_ref,
                run_ref=block_run_ref,
                target_ref=block_target_ref,
                resource_key=resource_key,
                block_reason=block_reason,
                allowed_actions=block_allowed_actions,
                summary=block_summary or block_reason,
                summary_zh=block_summary_zh or f"技术恢复重试已耗尽（{block_reason}）",
                action_hint_zh=block_action_hint_zh or "请核查运行环境或上游状态后重置重试配额继续。",
                details={"retry_count": current_count, "max_retries": max_retries, "last_error_code": error_code},
                now=current_now,
            )
        state = read_technical_retry_ledger(
            connection, ledger_key, now=current_now, max_delay_seconds=max_delay_seconds
        )
        assert state is not None
        return False, True, state

    new_count = current_count + 1
    delay = (
        min(base_delay_seconds * (2 ** min(new_count - 1, 20)), max_delay_seconds)
        if base_delay_seconds > 0.0
        else 0.0
    )
    next_retry_at = current_now + delay if delay > 0.0 else None
    if existing is None:
        connection.execute(
            text(
                "INSERT INTO ar_technical_retry_ledgers "
                "(ledger_key, ledger_kind, scope_kind, scope_ref, resource_key, "
                "retry_count, max_retries, generation, next_retry_at, last_error_code, "
                "last_detail_kind, exhausted, updated_at) VALUES "
                "(:k, :lk, :sk, :sref, :rkey, :cnt, :max_r, 1, :next_at, :ec, :dk, 0, :now)"
            ),
            {
                "k": ledger_key,
                "lk": ledger_kind,
                "sk": scope_kind,
                "sref": scope_ref,
                "rkey": resource_key,
                "cnt": new_count,
                "max_r": max_retries,
                "next_at": next_retry_at,
                "ec": error_code,
                "dk": detail_kind,
                "now": current_now,
            },
        )
    else:
        connection.execute(
            text(
                "UPDATE ar_technical_retry_ledgers SET retry_count = :cnt, max_retries = :max_r, "
                "next_retry_at = :next_at, last_error_code = :ec, last_detail_kind = :dk, "
                "exhausted = 0, updated_at = :now WHERE ledger_key = :k"
            ),
            {
                "k": ledger_key,
                "cnt": new_count,
                "max_r": max_retries,
                "next_at": next_retry_at,
                "ec": error_code,
                "dk": detail_kind,
                "now": current_now,
            },
        )
    state = read_technical_retry_ledger(
        connection, ledger_key, now=current_now, max_delay_seconds=max_delay_seconds
    )
    assert state is not None
    return True, False, state


def reset_technical_retry_ledger(
    connection,
    ledger_key: str,
    *,
    now: float | None = None,
) -> None:
    current_now = time.time() if now is None else float(now)
    connection.execute(
        text(
            "UPDATE ar_technical_retry_ledgers SET retry_count = 0, exhausted = 0, "
            "next_retry_at = NULL, generation = generation + 1, updated_at = :now "
            "WHERE ledger_key = :k"
        ),
        {"k": ledger_key, "now": current_now},
    )


# ---------------------------------------------------------------------------
# Authoritative Blocks & Single-Row CAS Unlock
# ---------------------------------------------------------------------------


def upsert_authoritative_block(
    connection,
    *,
    block_id: str,
    scope_kind: str,
    scope_ref: str,
    block_reason: str,
    allowed_actions: tuple[str, ...] | list[str],
    summary: str,
    summary_zh: str,
    action_hint_zh: str,
    run_ref: str | None = None,
    target_ref: str | None = None,
    resource_key: str | None = None,
    details: dict[str, object] | None = None,
    now: float | None = None,
) -> None:
    current_now = time.time() if now is None else float(now)
    actions_json = json.dumps(list(allowed_actions), ensure_ascii=False)
    details_json = None if details is None else json.dumps(details, ensure_ascii=False)
    existing = connection.execute(
        text("SELECT status, generation FROM ar_authoritative_blocks WHERE block_id = :bid"),
        {"bid": block_id},
    ).first()
    if existing is not None:
        if existing.status == "terminated":
            return
        if existing.status == "active":
            connection.execute(
                text(
                    "UPDATE ar_authoritative_blocks SET allowed_actions_json = :actions, "
                    "summary = :sum, summary_zh = :sum_zh, action_hint_zh = :hint, "
                    "details_json = :det, updated_at = :now WHERE block_id = :bid"
                ),
                {
                    "bid": block_id,
                    "actions": actions_json,
                    "sum": summary,
                    "sum_zh": summary_zh,
                    "hint": action_hint_zh,
                    "det": details_json,
                    "now": current_now,
                },
            )
            return
        # Re-activating a previously resolved block increments generation
        connection.execute(
            text(
                "UPDATE ar_authoritative_blocks SET status = 'active', generation = generation + 1, "
                "allowed_actions_json = :actions, summary = :sum, summary_zh = :sum_zh, "
                "action_hint_zh = :hint, details_json = :det, resolved_at = NULL, "
                "resolved_action = NULL, updated_at = :now WHERE block_id = :bid"
            ),
            {
                "bid": block_id,
                "actions": actions_json,
                "sum": summary,
                "sum_zh": summary_zh,
                "hint": action_hint_zh,
                "det": details_json,
                "now": current_now,
            },
        )
        return

    connection.execute(
        text(
            "INSERT INTO ar_authoritative_blocks "
            "(block_id, scope_kind, scope_ref, run_ref, target_ref, resource_key, "
            "block_reason, status, generation, allowed_actions_json, summary, summary_zh, "
            "action_hint_zh, details_json, created_at, updated_at) VALUES "
            "(:bid, :sk, :sref, :rref, :tref, :rkey, :reason, 'active', 1, "
            ":actions, :sum, :sum_zh, :hint, :det, :now, :now)"
        ),
        {
            "bid": block_id,
            "sk": scope_kind,
            "sref": scope_ref,
            "rref": run_ref,
            "tref": target_ref,
            "rkey": resource_key,
            "reason": block_reason,
            "actions": actions_json,
            "sum": summary,
            "sum_zh": summary_zh,
            "hint": action_hint_zh,
            "det": details_json,
            "now": current_now,
        },
    )


def mark_target_blocks_terminated(
    connection,
    *,
    target_ref: str,
    now: float | None = None,
) -> None:
    """Terminate any authoritative blocks bound to a Target inside its terminal commit."""
    current_now = time.time() if now is None else float(now)
    tables = _table_set(connection)
    if "ar_authoritative_blocks" not in tables:
        return
    connection.execute(
        text(
            "UPDATE ar_authoritative_blocks SET status = 'terminated', "
            "generation = generation + 1, updated_at = :now "
            "WHERE target_ref = :target_ref AND status != 'terminated'"
        ),
        {"target_ref": target_ref, "now": current_now},
    )


def mark_stage_blocks_terminated(
    connection,
    *,
    run_ref: str,
    now: float | None = None,
) -> None:
    current_now = time.time() if now is None else float(now)
    tables = _table_set(connection)
    if "ar_authoritative_blocks" not in tables:
        return
    connection.execute(
        text(
            "UPDATE ar_authoritative_blocks SET status = 'terminated', "
            "generation = generation + 1, updated_at = :now "
            "WHERE scope_kind = 'stage' AND run_ref = :run_ref AND status != 'terminated'"
        ),
        {"run_ref": run_ref, "now": current_now},
    )


def _is_target_terminal(connection, target_ref: str) -> bool:
    tables = _table_set(connection)
    if "ar_target_root_lifecycles" in tables:
        lc = connection.execute(
            text("SELECT status FROM ar_target_root_lifecycles WHERE target_ref = :t"),
            {"t": target_ref},
        ).first()
        if lc is not None and lc.status in {"completed", "cancelled", "failed"}:
            return True
    if "ar_target_frontier_entries" in tables:
        fr = connection.execute(
            text("SELECT state FROM ar_target_frontier_entries WHERE target_ref = :t"),
            {"t": target_ref},
        ).first()
        if fr is not None and fr.state == "terminal":
            return True
    return False


def _is_stage_terminal(connection, run_ref: str) -> bool:
    tables = _table_set(connection)
    if "ar_stage_runs" in tables:
        sr = connection.execute(
            text("SELECT status FROM ar_stage_runs WHERE run_ref = :r"),
            {"r": run_ref},
        ).first()
        if sr is not None and sr.status in {"completed", "cancelled", "terminated"}:
            return True
    if "ar_run_controls" in tables:
        rc = connection.execute(
            text("SELECT status FROM ar_run_controls WHERE run_ref = :r"),
            {"r": run_ref},
        ).first()
        if rc is not None and rc.status in {"completed", "terminated"}:
            return True
    return False


def list_active_authoritative_blocks(connection) -> list[dict[str, object]]:
    tables = _table_set(connection)
    if "ar_authoritative_blocks" not in tables:
        return []
    rows = connection.execute(
        text(
            "SELECT * FROM ar_authoritative_blocks WHERE status = 'active' "
            "ORDER BY updated_at DESC, block_id ASC"
        )
    ).all()
    items: list[dict[str, object]] = []
    for row in rows:
        if row.target_ref and _is_target_terminal(connection, str(row.target_ref)):
            continue
        if row.scope_kind == "stage" and row.run_ref and _is_stage_terminal(connection, str(row.run_ref)):
            continue
        try:
            actions = json.loads(row.allowed_actions_json)
        except (TypeError, ValueError):
            actions = []
        items.append(
            {
                "block_id": str(row.block_id),
                "scope_kind": str(row.scope_kind),
                "scope_ref": str(row.scope_ref),
                "run_ref": str(row.run_ref) if row.run_ref is not None else None,
                "target_ref": str(row.target_ref) if row.target_ref is not None else None,
                "resource_key": str(row.resource_key) if row.resource_key is not None else None,
                "block_reason": str(row.block_reason),
                "generation": int(row.generation),
                "allowed_actions": [str(a) for a in actions] if isinstance(actions, list) else [],
                "summary": str(row.summary),
                "summary_zh": str(row.summary_zh),
                "action_hint_zh": str(row.action_hint_zh),
            }
        )
    return items


def apply_authoritative_block_action(
    database,
    feed,
    *,
    idempotency_key: str,
    action: str,
    expected_generation: int,
    block_id: str | None = None,
    scope_kind: str | None = None,
    scope_ref: str | None = None,
    run_ref: str | None = None,
    target_ref: str | None = None,
    resource_key: str | None = None,
    operator_note: str | None = None,
) -> dict[str, object]:
    """Resolve one authoritative block in a single fenced_write CAS + terminal mutex transaction."""
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
        raise ContractViolation(
            "input.invalid",
            path="headers.Idempotency-Key",
            message="Idempotency-Key header is required.",
        )
    if not isinstance(action, str) or not action or len(action) > 64:
        raise ContractViolation(
            "input.invalid",
            path="action",
            message="Action is required.",
        )
    if isinstance(expected_generation, bool) or not isinstance(expected_generation, int) or expected_generation < 1:
        raise ContractViolation(
            "input.invalid",
            path="expected_generation",
            message="Valid expected_generation >= 1 is required.",
        )

    now = time.time()
    req_material = {
        "block_id": block_id,
        "scope_kind": scope_kind,
        "scope_ref": scope_ref,
        "run_ref": run_ref,
        "target_ref": target_ref,
        "resource_key": resource_key,
        "action": action,
        "expected_generation": expected_generation,
    }
    request_hash = canonical_hash(req_material)

    with database.fenced_write() as connection:
        replay = connection.execute(
            text(
                "SELECT request_hash, response_json FROM ar_authoritative_block_actions "
                "WHERE idempotency_key = :k"
            ),
            {"k": idempotency_key},
        ).first()
        if replay is not None:
            if str(replay.request_hash) != request_hash:
                raise DomainRejected(
                    "idempotency.conflict",
                    message="Idempotency-Key was already used with a different authoritative block action.",
                )
            return json.loads(str(replay.response_json))

        row = None
        if block_id is not None:
            row = connection.execute(
                text("SELECT * FROM ar_authoritative_blocks WHERE block_id = :bid"),
                {"bid": block_id},
            ).first()
        else:
            clauses = ["status = 'active'"]
            params: dict[str, object] = {}
            if scope_kind is not None:
                clauses.append("scope_kind = :sk")
                params["sk"] = scope_kind
            if scope_ref is not None:
                clauses.append("scope_ref = :sref")
                params["sref"] = scope_ref
            if run_ref is not None:
                clauses.append("run_ref = :rref")
                params["rref"] = run_ref
            if target_ref is not None:
                clauses.append("target_ref = :tref")
                params["tref"] = target_ref
            if resource_key is not None:
                clauses.append("resource_key = :rkey")
                params["rkey"] = resource_key
            candidates = connection.execute(
                text(
                    "SELECT * FROM ar_authoritative_blocks WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY updated_at DESC"
                ),
                params,
            ).all()
            if len(candidates) == 1:
                row = candidates[0]
            elif len(candidates) > 1:
                raise DomainRejected(
                    "resource.conflict",
                    message="Multiple active authoritative blocks match; specify block_id.",
                )

        if row is None:
            raise DomainRejected("resource.not_found", message="Authoritative block not found.")

        if block_id is not None:
            for field_name, supplied, actual in (
                ("scope_kind", scope_kind, row.scope_kind),
                ("scope_ref", scope_ref, row.scope_ref),
                ("run_ref", run_ref, row.run_ref),
                ("target_ref", target_ref, row.target_ref),
                ("resource_key", resource_key, row.resource_key),
            ):
                if supplied is not None and supplied != actual:
                    raise ContractViolation(
                        "input.invalid",
                        path=field_name,
                        message=f"{field_name} does not match authoritative block {row.block_id}.",
                    )

        resolved_block_id = str(row.block_id)
        if row.status == "terminated" or (
            row.target_ref and _is_target_terminal(connection, str(row.target_ref))
        ) or (
            row.scope_kind == "stage" and row.run_ref and _is_stage_terminal(connection, str(row.run_ref))
        ):
            raise DomainRejected(
                "precondition.failed",
                message="Target or stage is already terminal and cannot be reopened.",
            )

        if row.status != "active" or int(row.generation) != expected_generation:
            raise DomainRejected(
                "resource.conflict",
                detail_kind="version_stale",
                message="Authoritative block generation is stale; refresh state and retry.",
            )

        try:
            allowed_actions = json.loads(row.allowed_actions_json)
        except (TypeError, ValueError):
            allowed_actions = []
        if action not in allowed_actions:
            raise DomainRejected(
                "access.denied",
                message=f"Action {action!r} is not permitted for block {resolved_block_id}.",
            )

        # Perform domain-specific authoritative unlock inside this same fenced_write()
        reason = str(row.block_reason)
        if reason == "stage_rejection_limit_reached" and row.run_ref:
            run_row = connection.execute(
                text(
                    "SELECT run_ref, stage, current_attempt_ref FROM ar_stage_runs WHERE run_ref = :r"
                ),
                {"r": row.run_ref},
            ).first()
            max_gen = query_stage_formal_rejection_watermark(
                connection, run_ref=str(row.run_ref)
            )
            feed.record(
                connection,
                STAGE_REJECTION_LIMIT_ACK_EVENT,
                {
                    "run_ref": str(row.run_ref),
                    "stage": str(run_row.stage) if run_row is not None else "unknown",
                    "attempt_ref": None if run_row is None else run_row.current_attempt_ref,
                    "acknowledged_up_to_generation": int(max_gen or 0),
                    "acknowledged_at": now,
                    "operator_note": operator_note,
                },
            )
        elif reason == "target_rejection_limit_reached" and row.target_ref and row.run_ref:
            max_gen = connection.execute(
                text(
                    "SELECT COALESCE(MAX(c.generation), 0) "
                    "FROM ar_target_root_completions c "
                    "LEFT JOIN ar_target_root_completion_rejections r ON r.completion_ref = c.completion_ref "
                    "WHERE c.target_ref = :t AND c.target_run_ref = :tr "
                    "AND (r.completion_ref IS NOT NULL OR c.candidate_rejection_code IS NOT NULL)"
                ),
                {"t": row.target_ref, "tr": row.run_ref},
            ).scalar_one()
            feed.record(
                connection,
                TARGET_REJECTION_LIMIT_ACK_EVENT,
                {
                    "target_ref": str(row.target_ref),
                    "target_run_ref": str(row.run_ref),
                    "acknowledged_up_to_generation": int(max_gen or 0),
                    "acknowledged_at": now,
                    "operator_note": operator_note,
                },
            )
        elif reason == "stage_rotation_limit_exhausted" and row.run_ref:
            reset_technical_retry_ledger(connection, f"stage_rotation:{row.run_ref}", now=now)
        elif reason == "target_rotation_limit_exhausted" and row.target_ref:
            if row.run_ref:
                reset_technical_retry_ledger(
                    connection, f"target_rotation:{row.target_ref}:{row.run_ref}", now=now
                )
            else:
                connection.execute(
                    text(
                        "UPDATE ar_technical_retry_ledgers SET retry_count = 0, exhausted = 0, "
                        "next_retry_at = NULL, generation = generation + 1, updated_at = :now "
                        "WHERE ledger_kind = 'target_rotation' AND scope_ref = :t"
                    ),
                    {"t": row.target_ref, "now": now},
                )
        elif reason == "deepfetch_retry_limit_exhausted":
            reset_technical_retry_ledger(connection, f"deepfetch_retry:{row.scope_ref}", now=now)
            tables = _table_set(connection)
            for table_name in (
                "hc_deepfetch_requests",
                "hc_manual_deepfetch_requests",
                "ae_autonomous_deepfetch_requests",
            ):
                if table_name not in tables:
                    continue
                cols = {
                    str(r[1])
                    for r in connection.execute(text(f"PRAGMA table_info({table_name})")).all()
                }
                set_clauses = ["status = 'queued'"]
                if "failure_code" in cols:
                    set_clauses.append("failure_code = NULL")
                if "completed_at" in cols:
                    set_clauses.append("completed_at = NULL")
                if "updated_at" in cols:
                    set_clauses.append("updated_at = :now")
                connection.execute(
                    text(
                        f"UPDATE {table_name} SET {', '.join(set_clauses)} "
                        "WHERE request_ref = :req AND status = 'failed'"
                    ),
                    {"req": str(row.scope_ref), "now": now},
                )
        elif row.scope_kind == "resource" and row.resource_key:
            reset_technical_retry_ledger(
                connection, f"resource_circuit:{row.resource_key}", now=now
            )

        updated = connection.execute(
            text(
                "UPDATE ar_authoritative_blocks SET status = 'resolved', generation = generation + 1, "
                "resolved_at = :now, resolved_action = :action, updated_at = :now "
                "WHERE block_id = :bid AND status = 'active' AND generation = :gen"
            ),
            {
                "bid": resolved_block_id,
                "action": action,
                "gen": expected_generation,
                "now": now,
            },
        )
        if updated.rowcount != 1:
            raise DomainRejected(
                "resource.conflict",
                detail_kind="version_stale",
                message="Authoritative block changed concurrently; refresh state.",
            )

        new_generation = expected_generation + 1
        if "agent_runtime_state" in _table_set(connection):
            connection.execute(
                text(
                    "UPDATE agent_runtime_state SET revision = revision + 1 WHERE singleton = 'owner'"
                )
            )
        feed.record(
            connection,
            "agent_runtime.authoritative_block_resolved",
            {
                "block_id": resolved_block_id,
                "scope_kind": str(row.scope_kind),
                "scope_ref": str(row.scope_ref),
                "run_ref": row.run_ref,
                "target_ref": row.target_ref,
                "resource_key": row.resource_key,
                "block_reason": reason,
                "action": action,
                "generation": new_generation,
            },
        )
        response: dict[str, object] = {
            "status": "resolved",
            "block_id": resolved_block_id,
            "scope_kind": str(row.scope_kind),
            "scope_ref": str(row.scope_ref),
            "run_ref": str(row.run_ref) if row.run_ref is not None else None,
            "target_ref": str(row.target_ref) if row.target_ref is not None else None,
            "resource_key": str(row.resource_key) if row.resource_key is not None else None,
            "block_reason": reason,
            "action": action,
            "previous_generation": expected_generation,
            "generation": new_generation,
            "resolved_at": now,
        }
        connection.execute(
            text(
                "INSERT INTO ar_authoritative_block_actions "
                "(idempotency_key, block_id, action, expected_generation, request_hash, response_json, created_at) "
                "VALUES (:k, :bid, :action, :gen, :rhash, :resp, :now)"
            ),
            {
                "k": idempotency_key,
                "bid": resolved_block_id,
                "action": action,
                "gen": expected_generation,
                "rhash": request_hash,
                "resp": json.dumps(response, ensure_ascii=False),
                "now": now,
            },
        )
        return response


# ---------------------------------------------------------------------------
# Revocation Race Defense: Shared read-only inspection on active connection
# ---------------------------------------------------------------------------


def find_effective_target_revocation(
    connection,
    *,
    target_ref: str,
    target_run_ref: str | None = None,
) -> dict[str, object] | None:
    """Inspect active Goal/AR revocation state on an open SQLite connection.

    Checks:
    1. ``ar_target_goal_admission_blocks``
    2. ``ar_target_root_lifecycles`` (cancelled or pending cancel)
    3. ``rg_goal_work_intents`` across ALL committed Goal revisions up to the
       current head sequence (``r.sequence <= h.current_sequence``) for
       ``decision_kind IN ('do_not_start', 'stop')`` so historical revocations
       cannot be bypassed before reconciler sync or by a later revision.
    """
    tables = _table_set(connection)
    if "ar_target_goal_admission_blocks" in tables:
        adm = connection.execute(
            text(
                "SELECT intent_ref, target_run_ref FROM ar_target_goal_admission_blocks "
                "WHERE target_ref = :t"
            ),
            {"t": target_ref},
        ).first()
        if adm is not None:
            return {
                "kind": "admission_block",
                "intent_ref": str(adm.intent_ref),
                "target_ref": target_ref,
                "target_run_ref": str(adm.target_run_ref),
            }

    if "ar_target_root_lifecycles" in tables:
        lc = connection.execute(
            text(
                "SELECT status, cancel_ref, cancel_goal_intent_ref, target_run_ref "
                "FROM ar_target_root_lifecycles WHERE target_ref = :t"
            ),
            {"t": target_ref},
        ).first()
        if lc is not None and (
            lc.status == "cancelled"
            or lc.cancel_ref is not None
            or lc.cancel_goal_intent_ref is not None
        ):
            return {
                "kind": "lifecycle_cancel",
                "status": str(lc.status),
                "cancel_ref": str(lc.cancel_ref) if lc.cancel_ref is not None else None,
                "intent_ref": (
                    str(lc.cancel_goal_intent_ref)
                    if lc.cancel_goal_intent_ref is not None
                    else None
                ),
                "target_ref": target_ref,
                "target_run_ref": str(lc.target_run_ref),
            }

    if {"rg_goal_work_intents", "rg_quest_goal_revisions", "rg_quest_goal_heads"} <= tables:
        rows = connection.execute(
            text(
                "SELECT i.intent_ref, i.decision_kind, i.decision_json, i.decision_hash, "
                "       r.quest_ref, r.sequence "
                "FROM rg_goal_work_intents i "
                "JOIN rg_quest_goal_revisions r ON r.revision_ref = i.revision_ref "
                "JOIN rg_quest_goal_heads h ON h.quest_ref = r.quest_ref "
                "WHERE r.sequence <= h.current_sequence "
                "AND i.decision_kind IN ('do_not_start', 'stop') "
                "ORDER BY r.sequence DESC, i.created_at DESC, i.intent_ref DESC"
            )
        ).all()
        for row in rows:
            try:
                decision = json.loads(str(row.decision_json))
            except (TypeError, ValueError) as error:
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="Corrupted Goal work intent JSON.",
                ) from error
            if not isinstance(decision, dict) or canonical_hash(decision) != row.decision_hash:
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="Corrupted Goal work intent hash.",
                )
            work = decision.get("work")
            if not isinstance(work, dict):
                continue
            if work.get("target_ref") != target_ref:
                continue
            intent_run = work.get("run_ref")
            if target_run_ref is not None and isinstance(intent_run, str) and intent_run and intent_run != target_run_ref:
                continue
            return {
                "kind": "goal_work_intent",
                "decision_kind": str(row.decision_kind),
                "intent_ref": str(row.intent_ref),
                "quest_ref": str(row.quest_ref),
                "target_ref": target_ref,
                "target_run_ref": intent_run,
            }
    return None
