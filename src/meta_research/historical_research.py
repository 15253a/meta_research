"""Bounded historical navigation, 7-layer Question search, and question_history.read (oneOf)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
import json
from typing import Any

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    bind_page,
    canonical_reader,
    carry_source_quest_ref,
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
    term_hits_for_fields,
)

QUESTION_HISTORY_OPERATION_ID = "research_graph.question_history.read"

_STAGE_ORDER = {"idea": 0, "plan": 1, "bundle": 2, "reasoning": 3}
_TARGET_STATUS_ENUM = (
    "committed",
    "semantic_barrier",
    "technical_blocker",
    "cancelled",
    "pending",
    "running",
)
# Tie-breaker priority before primary key for questions.page(query) and question_history.read(section="hits").
QUESTION_SEARCH_LEVEL_PRIORITY: dict[str, int] = {
    "reasoning": 0,
    "target": 1,
    "plan": 2,
    "bundle": 3,
    "idea": 4,
    "cycle": 5,
    "question": 6,
}

# Receipt verification needs identities, not the potentially large closure JSON.
_COMMIT_COLUMNS = (
    "commit_ref,request_ref,cycle_ref,stage,epoch,run_ref,outcome_ref,outcome_kind,disposition,"
    "run_completion_receipt_ref,run_completion_receipt_hash,outcome_receipt_ref,outcome_receipt_hash,"
    "basis_kind,basis_ref,basis_receipt_issuer,basis_receipt_kind,basis_receipt_subject_ref,"
    "basis_receipt_ref,basis_receipt_hash,closure_hash,receipt_hash"
)

_STAGE_SOURCES = {
    "idea": ("rg_idea_outcome_decisions", "outcome_ref", "idea_content_ref"),
    "plan": ("rg_formal_plan_decisions", "formal_plan_ref", "plan_content_ref"),
    "reasoning": ("rg_reasoning_outcome_decisions", "outcome_ref", "reasoning_content_ref"),
}


def _existing_tables(connection: Any) -> set[str]:
    rows = connection.execute(
        text("SELECT name FROM sqlite_master WHERE type='table'")
    ).scalars().all()
    return {str(name) for name in rows}


def _parse_cycle_position(raw: object, fallback_round: int) -> tuple[int, str | None]:
    """Tolerantly parse ae_cycles.cycle_position_json (handles NULL and legacy shapes)."""
    data = safe_json_dict(raw)
    raw_round = data.get("round")
    if isinstance(raw_round, int) and not isinstance(raw_round, bool) and raw_round >= 1:
        cycle_round = raw_round
    else:
        cycle_round = fallback_round
    raw_focus = data.get("cycle_focus")
    focus = raw_focus.strip() if isinstance(raw_focus, str) and raw_focus.strip() else None
    return cycle_round, focus


def _load_ordered_cycles(
    connection: Any,
    *,
    quest_ref: str,
    question_ref: str,
) -> list[dict[str, object]]:
    """Load cycles ordered by COALESCE(round, 0), created_at ASC, cycle_ref ASC with tolerant fallback."""
    rows = connection.execute(
        text(
            "SELECT cycle_ref, status, stage, cycle_position_json, created_at, updated_at, "
            "COALESCE(json_extract(cycle_position_json, '$.round'), 0) AS sort_round "
            "FROM ae_cycles "
            "WHERE quest_ref = :quest AND question_ref = :question "
            "ORDER BY sort_round ASC, created_at ASC, cycle_ref ASC"
        ),
        {"quest": quest_ref, "question": question_ref},
    ).all()
    # Compute chronological fallback rounds independent of json_extract.
    chrono = sorted(rows, key=lambda r: (float(r.created_at or 0.0), str(r.cycle_ref)))
    fallback_by_ref = {str(r.cycle_ref): idx + 1 for idx, r in enumerate(chrono)}
    out: list[dict[str, object]] = []
    for row in rows:
        c_ref = str(row.cycle_ref)
        c_round, c_focus = _parse_cycle_position(
            getattr(row, "cycle_position_json", None),
            fallback_by_ref[c_ref],
        )
        out.append({
            "cycle_ref": c_ref,
            "status": str(row.status),
            "stage": str(row.stage),
            "round": c_round,
            "cycle_focus": c_focus,
            "created_at": float(row.created_at or 0.0),
            "updated_at": float(row.updated_at or 0.0),
        })
    return out


def _cross_owner_question_revision(
    connection: Any,
    tables: set[str],
    *,
    quest_ref: str,
    question_ref: str,
) -> list[object]:
    """Build cross-Owner revision fingerprint for a single Question in the active read_snapshot."""
    params = {"quest": quest_ref, "question": question_ref}
    cycles = connection.execute(
        text(
            "SELECT cycle_ref, status, stage, updated_at FROM ae_cycles "
            "WHERE quest_ref = :quest AND question_ref = :question "
            "ORDER BY cycle_ref"
        ),
        params,
    ).all()
    parts: list[object] = [["cycle", str(r.cycle_ref), str(r.status), str(r.stage), r.updated_at] for r in cycles]
    if "ae_stage_commits" in tables:
        for r in connection.execute(
            text(
                "SELECT s.commit_ref, s.disposition, s.outcome_ref FROM ae_stage_commits s "
                "JOIN ae_cycles c ON c.cycle_ref = s.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY s.commit_ref"
            ),
            params,
        ).all():
            parts.append(["sc", str(r.commit_ref), str(r.disposition), str(r.outcome_ref or "")])
    if "ae_stage_run_requests" in tables:
        for r in connection.execute(
            text(
                "SELECT rr.request_ref, rr.epoch FROM ae_stage_run_requests rr "
                "JOIN ae_cycles c ON c.cycle_ref = rr.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY rr.request_ref"
            ),
            params,
        ).all():
            parts.append(["sr", str(r.request_ref), int(r.epoch or 0)])
    if {"rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT t.target_ref, t.accepted_at FROM rg_targets t "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY t.target_ref"
            ),
            params,
        ).all():
            parts.append(["t", str(r.target_ref), r.accepted_at])
    if {"rg_target_commits", "rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT tc.commit_ref, tc.target_ref FROM rg_target_commits tc "
                "JOIN rg_targets t ON t.target_ref = tc.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY tc.commit_ref"
            ),
            params,
        ).all():
            parts.append(["tc", str(r.commit_ref), str(r.target_ref)])
    if {"ar_target_launches", "rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT l.launch_ref, l.target_ref, l.status FROM ar_target_launches l "
                "JOIN rg_targets t ON t.target_ref = l.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY l.launch_ref"
            ),
            params,
        ).all():
            parts.append(["l", str(r.launch_ref), str(r.target_ref), str(r.status)])
    if {"ar_target_frontier_entries", "rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT f.target_ref, f.state, f.state_revision FROM ar_target_frontier_entries f "
                "JOIN rg_targets t ON t.target_ref = f.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY f.target_ref"
            ),
            params,
        ).all():
            parts.append(["f", str(r.target_ref), str(r.state), int(r.state_revision or 0)])
    if {"ar_target_handoff_manifests", "rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT m.manifest_ref, m.target_ref FROM ar_target_handoff_manifests m "
                "JOIN rg_targets t ON t.target_ref = m.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY m.manifest_ref"
            ),
            params,
        ).all():
            parts.append(["hm", str(r.manifest_ref), str(r.target_ref)])
    if {"ar_target_root_lifecycles", "rg_targets", "rg_target_graphs"} <= tables:
        for r in connection.execute(
            text(
                "SELECT lc.lifecycle_ref, lc.target_ref, lc.status, lc.updated_at "
                "FROM ar_target_root_lifecycles lc "
                "JOIN rg_targets t ON t.target_ref = lc.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY lc.lifecycle_ref"
            ),
            params,
        ).all():
            parts.append(["lc", str(r.lifecycle_ref), str(r.target_ref), str(r.status), r.updated_at])
    if "ar_bundle_reports" in tables:
        for r in connection.execute(
            text(
                "SELECT br.report_ref, br.ordinal FROM ar_bundle_reports br "
                "JOIN ae_stage_run_requests rr ON rr.request_ref = br.request_ref "
                "JOIN ae_cycles c ON c.cycle_ref = rr.cycle_ref "
                "WHERE c.quest_ref = :quest AND c.question_ref = :question ORDER BY br.report_ref"
            ),
            params,
        ).all():
            parts.append(["br", str(r.report_ref), int(r.ordinal or 0)])
    if "owner_human_requests" in tables:
        for r in connection.execute(
            text(
                "SELECT request_ref, status, revision, is_current FROM owner_human_requests "
                "WHERE quest_ref = :quest AND kind = 'capability_authorization' ORDER BY request_ref"
            ),
            {"quest": quest_ref},
        ).all():
            parts.append(["hr", str(r.request_ref), str(r.status), int(r.revision or 0), int(r.is_current or 0)])
    return parts


def _load_sorted_question_targets(
    connection: Any,
    tables: set[str],
    *,
    quest_ref: str,
    question_ref: str,
    cycle_rounds: Mapping[str, int],
    cycle_ref: str | None = None,
) -> list[dict[str, object]]:
    """Return targets sorted stably by (round ASC, accepted_at ASC, target_ref ASC)."""
    if not ({"rg_targets", "rg_target_graphs"} <= tables):
        return []
    where = "c.quest_ref = :quest AND c.question_ref = :question"
    params: dict[str, object] = {"quest": quest_ref, "question": question_ref}
    if cycle_ref is not None:
        where += " AND c.cycle_ref = :cycle"
        params["cycle"] = cycle_ref
    rows = connection.execute(
        text(
            "SELECT t.target_ref, t.target_key, t.spec_json, t.accepted_at, g.cycle_ref "
            "FROM rg_targets t "
            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
            "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
            f"WHERE {where}"
        ),
        params,
    ).all()
    items: list[dict[str, object]] = []
    for row in rows:
        c_ref = str(row.cycle_ref)
        spec = safe_json_dict(row.spec_json)
        items.append({
            "target_ref": str(row.target_ref),
            "target_key": str(row.target_key or ""),
            "spec": spec,
            "cycle_ref": c_ref,
            "round": int(cycle_rounds.get(c_ref, 0)),
            "accepted_at": float(row.accepted_at or 0.0),
        })
    items.sort(key=lambda item: (int(item["round"]), float(item["accepted_at"]), str(item["target_ref"])))
    return items


def _strip_pending_running_card(card: dict[str, object]) -> dict[str, object]:
    """Ensure pending/running target cards omit commit_ref/barrier/reader/detail_reader/runs*."""
    status = str(card.get("status") or "")
    if status in {"pending", "running"}:
        return {
            k: v
            for k, v in card.items()
            if k
            not in {
                "commit_ref",
                "barrier",
                "reader",
                "detail_reader",
                "runs",
                "runs_total",
                "runs_truncated",
            }
        }
    return card


def _project_target_cards_for_history(
    graph: Any,
    connection: Any,
    targets: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    from meta_research.target_outcome_card import project_target_outcome_card

    cards: list[dict[str, object]] = []
    for row in targets:
        spec = row.get("spec") if isinstance(row.get("spec"), Mapping) else {}
        label = spec.get("title") or spec.get("label") or row.get("target_key") or row["target_ref"]
        brief_keys = spec.get("brief_keys")
        card = project_target_outcome_card(
            graph,
            target_ref=str(row["target_ref"]),
            profile="summary",
            label=str(label) if label else None,
            brief_keys=brief_keys if isinstance(brief_keys, list) else None,
            connection=connection,
        )
        card = _strip_pending_running_card(dict(card))
        card["cycle_ref"] = row["cycle_ref"]
        card["round"] = row["round"]
        cards.append(card)
    return cards


def _batch_resolve_target_statuses(
    connection: Any,
    tables: set[str],
    target_refs: Sequence[str],
) -> dict[str, str]:
    """Batch-resolve canonical Target card status from authoritative status tables (zero manifest/disk IO)."""
    from meta_research.target_outcome_card import _RUNNING_ALIASES

    unique_refs = sorted({str(t) for t in target_refs if isinstance(t, str) and t})
    if not unique_refs:
        return {}
    statuses: dict[str, str] = {}

    if "rg_target_commits" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref FROM rg_target_commits "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": json.dumps(unique_refs)},
        ).all():
            statuses[str(row.target_ref)] = "committed"

    remaining = [t for t in unique_refs if t not in statuses]
    if remaining and "ar_target_handoff_manifests" in tables:
        latest_handoffs: dict[str, str] = {}
        for row in connection.execute(
            text(
                "SELECT target_ref, handoff_json FROM ar_target_handoff_manifests "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs)) "
                "ORDER BY rowid ASC"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            latest_handoffs[str(row.target_ref)] = str(row.handoff_json or "")
        for tref, hjson in latest_handoffs.items():
            handoff_obj = safe_json_dict(hjson)
            term = handoff_obj.get("terminal") if isinstance(handoff_obj, dict) else None
            if not isinstance(term, dict):
                continue
            tkind = str(term.get("kind") or "")
            if tkind == "SemanticBarrier" or "route_dispositions" in term:
                statuses[tref] = "semantic_barrier"
            elif (
                tkind in {"UnlaunchedTargetCancellation", "GoalWorkDisposition"}
                or "goal_work_intent_ref" in term
            ):
                statuses[tref] = "cancelled"
            elif tkind == "TechnicalBlocker" or "blocker_ref" in term:
                statuses[tref] = "technical_blocker"

    remaining = [t for t in unique_refs if t not in statuses]
    if remaining and "ar_target_root_lifecycles" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref, status FROM ar_target_root_lifecycles "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            tref = str(row.target_ref)
            if row.status in _RUNNING_ALIASES:
                statuses[tref] = "running"
            elif row.status == "cancelled":
                statuses[tref] = "cancelled"
            elif row.status == "failed":
                statuses[tref] = "technical_blocker"

    remaining = [t for t in unique_refs if t not in statuses]
    if remaining and "ar_target_frontier_entries" in tables:
        for row in connection.execute(
            text(
                "SELECT target_ref, state FROM ar_target_frontier_entries "
                "WHERE target_ref IN (SELECT value FROM json_each(:trefs))"
            ),
            {"trefs": json.dumps(remaining)},
        ).all():
            if str(row.state) == "running":
                statuses[str(row.target_ref)] = "running"

    remaining = [t for t in unique_refs if t not in statuses]
    if remaining and {"owner_human_requests", "owner_human_request_dispositions", "owner_human_request_evaluations"} <= tables:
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
            tref = str(row.target_ref or "")
            if not tref or tref in seen_auth:
                continue
            seen_auth.add(tref)
            if (
                str(row.status) == "declined"
                or str(row.decision or "") == "declined"
                or (
                    str(row.status) == "unsatisfied"
                    and str(row.reason_code or "")
                    in {"human_declined_exact_obligation", "target_authorization_declined"}
                )
            ):
                statuses[tref] = "cancelled"

    for tref in unique_refs:
        statuses.setdefault(tref, "pending")
    return statuses


def _empty_target_status_counts() -> dict[str, int]:
    return {status: 0 for status in _TARGET_STATUS_ENUM}


def _cycle_reasoning_summary(
    connection: Any,
    tables: set[str],
    *,
    cycle_ref: str,
    status: str,
    stage: str,
) -> tuple[str, dict[str, object] | None]:
    """Return (summary, reasoning_reader). Never falls back to cycle_focus when no accepted Reasoning exists."""
    if {"ae_stage_commits", "rg_reasoning_outcome_decisions", "rm_reasoning_contents"} <= tables:
        row = connection.execute(
            text(
                "SELECT d.scientific_outcome_ref, rc.scientific_outcome_json "
                "FROM ae_stage_commits sc "
                "JOIN rg_reasoning_outcome_decisions d "
                "  ON d.outcome_ref = sc.outcome_ref AND d.request_ref = sc.request_ref "
                "JOIN rm_reasoning_contents rc ON rc.content_ref = d.reasoning_content_ref "
                "WHERE sc.cycle_ref = :cycle AND sc.stage = 'reasoning' "
                "  AND sc.disposition = 'completed' AND d.decision = 'accepted' "
                "ORDER BY sc.epoch DESC, sc.commit_ref DESC LIMIT 1"
            ),
            {"cycle": cycle_ref},
        ).first()
        if row is not None and row.scientific_outcome_ref:
            outcome = safe_json_dict(row.scientific_outcome_json)
            summary = compact_summary(
                outcome.get("essence")
                or outcome.get("big_picture")
                or outcome.get("reframing")
                or f"Completed at {stage} stage",
                max_chars=200,
            )
            reader = canonical_reader(
                "research_memory.content.read",
                {"source_ref": str(row.scientific_outcome_ref)},
            )
            return summary, reader
    objective = f"{status.capitalize()} at {stage} stage"
    return objective, None


def search_question_seven_layers_scored(
    connection: Any,
    *,
    quest_ref: str,
    question_refs: Sequence[str],
    query: str,
    source_quest_ref: str | None = None,
) -> tuple[dict[str, list[dict[str, object]]], dict[str, tuple[object, ...]]]:
    """Search 7 accepted layers per Question (orthogonal to baselines.page) and return (hits_by_q, best_sort_key_by_q)."""
    parsed = parse_query(query)
    if parsed.is_empty or not question_refs:
        return {}, {}
    tables = _existing_tables(connection)
    q_set = {str(q) for q in question_refs}
    hits_by_q: dict[str, list[tuple[tuple[object, ...], dict[str, object]]]] = {}

    def _record_score(
        q_ref: str,
        level: str,
        ref: str,
        label: str,
        score: Any,
        reader: dict[str, object],
        *,
        cycle_ref: str | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        if q_ref not in q_set or score is None:
            return
        priority = QUESTION_SEARCH_LEVEL_PRIORITY.get(level, 9)
        sort_k = search_sort_key(score, ref, tie_priority=priority)
        hit: dict[str, object] = {
            "level": level,
            "ref": ref,
            "label": compact_summary(label, max_chars=80) or ref,
            "snippet": extract_snippet(score.best_text, parsed.terms, max_chars=140),
            "reader": reader,
        }
        if cycle_ref is not None:
            hit["cycle_ref"] = cycle_ref
        if extra:
            hit.update(extra)
        hits_by_q.setdefault(q_ref, []).append((sort_k, hit))

    def _record_hit(
        q_ref: str,
        level: str,
        ref: str,
        label: str,
        fields: list[tuple[str, str, int]],
        reader: dict[str, object],
        *,
        cycle_ref: str | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        if q_ref not in q_set:
            return
        score = score_semantic_fields(parsed, fields)
        if score is not None:
            _record_score(q_ref, level, ref, label, score, reader, cycle_ref=cycle_ref, extra=extra)

    # Layer 1: Question (5 fields across 3 tables)
    if "rg_question_lifecycle" in tables:
        for row in connection.execute(
            text(
                "SELECT l.question_ref, "
                "COALESCE(ac.content_json, bc.content_json, dc.question_json) AS body_json "
                "FROM rg_question_lifecycle l "
                "LEFT JOIN rg_questions a ON a.question_ref = l.question_ref "
                "LEFT JOIN rg_manual_questions b ON b.question_ref = l.question_ref "
                "LEFT JOIN rg_autonomous_questions d ON d.question_ref = l.question_ref "
                "LEFT JOIN rm_formal_question_contents ac ON ac.content_ref = a.content_ref "
                "LEFT JOIN rm_manual_question_contents bc ON bc.content_ref = b.content_ref "
                "LEFT JOIN rm_autonomous_question_contents dc ON dc.content_ref = d.content_ref "
                "WHERE l.quest_ref = :quest"
            ),
            {"quest": quest_ref},
        ).all():
            q_ref = str(row.question_ref)
            if q_ref not in q_set:
                continue
            body = safe_json_dict(row.body_json)
            fields = extract_semantic_fields(body) + [("question_ref", q_ref, 1)]
            _record_hit(
                q_ref,
                "question",
                q_ref,
                str(body.get("title") or q_ref),
                fields,
                canonical_reader("research_memory.content.read", {"source_ref": q_ref}),
            )

    # Layer 2: Cycle (cycle_focus)
    cycle_rounds_by_q: dict[str, dict[str, int]] = {}
    if "ae_cycles" in tables:
        all_cycles = connection.execute(
            text(
                "SELECT cycle_ref, question_ref, status, stage, cycle_position_json, created_at "
                "FROM ae_cycles WHERE quest_ref = :quest ORDER BY created_at ASC, cycle_ref ASC"
            ),
            {"quest": quest_ref},
        ).all()
        seq_by_q: dict[str, int] = {}
        for row in all_cycles:
            q_ref = str(row.question_ref)
            c_ref = str(row.cycle_ref)
            seq_by_q[q_ref] = seq_by_q.get(q_ref, 0) + 1
            c_round, c_focus = _parse_cycle_position(row.cycle_position_json, seq_by_q[q_ref])
            cycle_rounds_by_q.setdefault(q_ref, {})[c_ref] = c_round
            if q_ref not in q_set:
                continue
            fields = []
            if c_focus:
                fields.append(("cycle_focus", c_focus, 2))
            fields.append(("cycle_ref", c_ref, 1))
            _record_hit(
                q_ref,
                "cycle",
                c_ref,
                c_focus or f"Cycle {c_round}",
                fields,
                canonical_reader(
                    QUESTION_HISTORY_OPERATION_ID,
                    {"question_ref": q_ref, "cycle_ref": c_ref, "offset": 0, "limit": DEFAULT_LIST_PAGE_LIMIT},
                ),
                cycle_ref=c_ref,
            )

    # Layer 3: IdeaSet (accepted only, deduplicated per (question_ref, idea_content_ref))
    if {"rg_idea_outcome_decisions", "rm_idea_outcome_contents"} <= tables:
        seen_idea: set[tuple[str, str]] = set()
        for row in connection.execute(
            text(
                "SELECT d.question_ref, d.outcome_ref, d.idea_content_ref, c.outcome_json, c.payload_json "
                "FROM rg_idea_outcome_decisions d "
                "JOIN rm_idea_outcome_contents c ON c.content_ref = d.idea_content_ref "
                "WHERE d.quest_ref = :quest AND d.decision = 'accepted' "
                "ORDER BY d.idea_content_ref ASC, d.outcome_ref ASC"
            ),
            {"quest": quest_ref},
        ).all():
            q_ref = str(row.question_ref)
            c_ref = str(row.idea_content_ref)
            if (q_ref, c_ref) in seen_idea or q_ref not in q_set:
                continue
            seen_idea.add((q_ref, c_ref))
            payload = safe_json_dict(row.outcome_json) or safe_json_dict(row.payload_json)
            fields = extract_semantic_fields(payload) + [("idea_content_ref", c_ref, 1)]
            _record_hit(
                q_ref,
                "idea",
                str(row.outcome_ref),
                "IdeaSet",
                fields,
                canonical_reader("research_memory.content.read", {"source_ref": c_ref}),
            )

    # Layer 4: Plan (accepted only)
    if {"rg_formal_plan_decisions", "rm_plan_documents"} <= tables:
        for row in connection.execute(
            text(
                "SELECT d.question_ref, d.formal_plan_ref, d.plan_content_ref, p.plan_document_json "
                "FROM rg_formal_plan_decisions d "
                "JOIN rm_plan_documents p ON p.content_ref = d.plan_content_ref "
                "WHERE d.quest_ref = :quest AND d.decision = 'accepted' "
                "ORDER BY d.formal_plan_ref ASC"
            ),
            {"quest": quest_ref},
        ).all():
            q_ref = str(row.question_ref)
            if q_ref not in q_set:
                continue
            doc = safe_json_dict(row.plan_document_json)
            fields = extract_semantic_fields(doc) + [("formal_plan_ref", str(row.formal_plan_ref), 1)]
            _record_hit(
                q_ref,
                "plan",
                str(row.formal_plan_ref),
                "Plan",
                fields,
                canonical_reader("research_memory.content.read", {"source_ref": str(row.plan_content_ref)}),
            )

    # Layer 5: Bundle (completed ae_stage_commits -> ar_bundle_reports)
    if {"ae_stage_commits", "ae_cycles", "ar_bundle_reports"} <= tables:
        for row in connection.execute(
            text(
                "SELECT c.question_ref, c.cycle_ref, sc.commit_ref, br.report_ref, br.report_json "
                "FROM ae_stage_commits sc "
                "JOIN ae_cycles c ON c.cycle_ref = sc.cycle_ref "
                "JOIN ar_bundle_reports br ON br.report_ref = sc.outcome_ref "
                "WHERE c.quest_ref = :quest AND sc.stage = 'bundle' AND sc.disposition = 'completed' "
                "ORDER BY sc.commit_ref ASC"
            ),
            {"quest": quest_ref},
        ).all():
            q_ref = str(row.question_ref)
            if q_ref not in q_set:
                continue
            report = safe_json_dict(row.report_json)
            fields = extract_semantic_fields(report) + [("commit_ref", str(row.commit_ref), 1)]
            _record_hit(
                q_ref,
                "bundle",
                str(row.report_ref),
                "BundleReport",
                fields,
                canonical_reader("research_memory.content.read", {"source_ref": str(row.commit_ref)}),
                cycle_ref=str(row.cycle_ref),
            )

    # Layer 6: Reasoning (accepted only)
    if {"rg_reasoning_outcome_decisions", "rm_reasoning_contents", "ae_stage_run_requests"} <= tables:
        for row in connection.execute(
            text(
                "SELECT rr.question_ref, rr.cycle_ref, d.scientific_outcome_ref, rc.scientific_outcome_json "
                "FROM rg_reasoning_outcome_decisions d "
                "JOIN ae_stage_run_requests rr ON rr.request_ref = d.request_ref "
                "JOIN rm_reasoning_contents rc ON rc.content_ref = d.reasoning_content_ref "
                "WHERE rr.quest_ref = :quest AND d.decision = 'accepted' "
                "ORDER BY d.scientific_outcome_ref ASC"
            ),
            {"quest": quest_ref},
        ).all():
            q_ref = str(row.question_ref)
            if q_ref not in q_set:
                continue
            outcome = safe_json_dict(row.scientific_outcome_json)
            outcome_ref = str(row.scientific_outcome_ref)
            fields = extract_semantic_fields(outcome) + [("outcome_ref", outcome_ref, 1)]
            _record_hit(
                q_ref,
                "reasoning",
                outcome_ref,
                str(outcome.get("essence") or "ScientificOutcome"),
                fields,
                canonical_reader("research_memory.content.read", {"source_ref": outcome_ref}),
                cycle_ref=str(row.cycle_ref),
            )

    # Layer 7: Target (3-branch reader; streaming manifest extraction prevents OOM)
    if {"rg_targets", "rg_target_graphs", "ae_cycles"} <= tables:
        target_rows = connection.execute(
            text(
                "SELECT t.target_ref, t.target_key, t.spec_json, t.accepted_at, g.cycle_ref, c.question_ref "
                "FROM rg_targets t "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                "WHERE c.quest_ref = :quest"
            ),
            {"quest": quest_ref},
        ).all()
        targets_by_q: dict[str, list[Any]] = {}
        target_meta: dict[str, tuple[str, str, str, dict[str, object]]] = {}
        for row in target_rows:
            q_ref = str(row.question_ref)
            t_ref = str(row.target_ref)
            c_ref = str(row.cycle_ref)
            targets_by_q.setdefault(q_ref, []).append(row)
            target_meta[t_ref] = (q_ref, c_ref, str(row.target_key or t_ref), safe_json_dict(row.spec_json))
        # Exact sorted index for L3 offset fallback (idx // 20) * 20
        target_offset_by_ref: dict[str, int] = {}
        for q_ref, rows_for_q in targets_by_q.items():
            rounds = cycle_rounds_by_q.get(q_ref, {})
            ordered = sorted(
                rows_for_q,
                key=lambda r: (rounds.get(str(r.cycle_ref), 0), float(r.accepted_at or 0.0), str(r.target_ref)),
            )
            for idx, r in enumerate(ordered):
                target_offset_by_ref[str(r.target_ref)] = (idx // DEFAULT_LIST_PAGE_LIMIT) * DEFAULT_LIST_PAGE_LIMIT

        committed_targets: set[str] = set()
        if "rg_target_commits" in tables:
            committed_targets = {
                str(r)
                for r in connection.execute(
                    text(
                        "SELECT tc.target_ref FROM rg_target_commits tc "
                        "JOIN rg_targets t ON t.target_ref = tc.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                        "WHERE c.quest_ref = :quest"
                    ),
                    {"quest": quest_ref},
                ).scalars().all()
            }
        launched_handoff: dict[str, str] = {}
        if {"ar_target_handoff_manifests", "ar_target_launches"} <= tables:
            for r in connection.execute(
                text(
                    "SELECT m.target_ref, m.manifest_ref FROM ar_target_handoff_manifests m "
                    "JOIN ar_target_launches l ON l.target_ref = m.target_ref "
                    "WHERE l.quest_ref = :quest"
                ),
                {"quest": quest_ref},
            ).all():
                launched_handoff[str(r.target_ref)] = str(r.manifest_ref)

        def _target_reader(t_ref: str, q_ref: str) -> dict[str, object]:
            if t_ref in committed_targets:
                return canonical_reader("research_graph.target_formal_results.read", {"target_ref": t_ref})
            if t_ref in launched_handoff:
                return canonical_reader("research_memory.content.read", {"source_ref": launched_handoff[t_ref]})
            return canonical_reader(
                QUESTION_HISTORY_OPERATION_ID,
                {
                    "question_ref": q_ref,
                    "section": "targets",
                    "offset": target_offset_by_ref.get(t_ref, 0),
                    "limit": DEFAULT_LIST_PAGE_LIMIT,
                },
            )

        # Accumulate only compact per-term hit state per target_ref so streamed manifests are released immediately.
        target_hit_state: dict[str, tuple[dict[str, tuple[int, int, str]], int]] = {}

        def _merge_fields(t_ref: str, fields: Sequence[tuple[str, str, int]]) -> None:
            if t_ref not in target_hit_state or not fields:
                return
            term_hits, full_flag = term_hits_for_fields(parsed, fields)
            prev_hits, prev_full = target_hit_state[t_ref]
            if full_flag > prev_full:
                prev_full = full_flag
            for term, cand in term_hits.items():
                old = prev_hits.get(term)
                if old is None or (cand[0], cand[1]) > (old[0], old[1]):
                    prev_hits[term] = cand
            target_hit_state[t_ref] = (prev_hits, prev_full)

        for t_ref, (q_ref, c_ref, t_key, spec) in target_meta.items():
            if q_ref not in q_set:
                continue
            target_hit_state[t_ref] = ({}, 0)
            _merge_fields(t_ref, extract_semantic_fields(spec) + [("target_ref", t_ref, 1), ("target_key", t_key, 3)])

        # Stream completion manifests one chunk at a time so JSON dicts and extracted fields are freed immediately.
        if {"rm_target_root_completion_manifests", "rg_target_root_measurements"} <= tables:
            for row, doc in iter_target_manifests_streaming(
                connection,
                text(
                    "SELECT m.target_ref, m.result_document_json "
                    "FROM rm_target_root_completion_manifests m "
                    "JOIN rg_targets t ON t.target_ref = m.target_ref "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                    "WHERE c.quest_ref = :quest"
                ),
                {"quest": quest_ref},
            ):
                _merge_fields(str(row.target_ref), extract_semantic_fields(doc))

        if "ar_target_handoff_manifests" in tables:
            for row in connection.execute(
                text(
                    "SELECT m.target_ref, m.handoff_json "
                    "FROM ar_target_handoff_manifests m "
                    "JOIN rg_targets t ON t.target_ref = m.target_ref "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                    "WHERE c.quest_ref = :quest"
                ),
                {"quest": quest_ref},
            ).all():
                _merge_fields(str(row.target_ref), extract_semantic_fields(safe_json_dict(row.handoff_json)))

        if "rm_target_research_notes" in tables:
            for row in connection.execute(
                text(
                    "SELECT n.target_ref, n.note_json "
                    "FROM rm_target_research_notes n "
                    "JOIN rg_targets t ON t.target_ref = n.target_ref "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                    "WHERE c.quest_ref = :quest"
                ),
                {"quest": quest_ref},
            ).all():
                _merge_fields(str(row.target_ref), extract_semantic_fields(safe_json_dict(row.note_json)))

        for t_ref, (term_hits, full_flag) in target_hit_state.items():
            score = score_from_term_hits(parsed, term_hits, full_flag)
            if score is None:
                continue
            q_ref, c_ref, t_key, spec = target_meta[t_ref]
            label = str(spec.get("title") or spec.get("label") or t_key or t_ref)
            _record_score(
                q_ref,
                "target",
                t_ref,
                label,
                score,
                _target_reader(t_ref, q_ref),
                cycle_ref=c_ref,
            )

    out: dict[str, list[dict[str, object]]] = {}
    best_sort_key_by_q: dict[str, tuple[object, ...]] = {}
    for q_ref, entries in hits_by_q.items():
        entries.sort(key=lambda item: item[0])
        best_sort_key_by_q[q_ref] = entries[0][0]
        hits = [item[1] for item in entries]
        if source_quest_ref:
            hits = carry_source_quest_ref(hits, source_quest_ref)
        out[q_ref] = hits
    return out, best_sort_key_by_q


def search_question_seven_layers(
    connection: Any,
    *,
    quest_ref: str,
    question_refs: Sequence[str],
    query: str,
    source_quest_ref: str | None = None,
) -> dict[str, list[dict[str, object]]]:
    hits, _ = search_question_seven_layers_scored(
        connection,
        quest_ref=quest_ref,
        question_refs=question_refs,
        query=query,
        source_quest_ref=source_quest_ref,
    )
    return hits


def discover_question_cycles(
    graph,
    *,
    quest_ref,
    question_ref,
    offset=0,
    limit=DEFAULT_LIST_PAGE_LIMIT,
    query_revision=None,
    connection=None,
):
    """Page a Question's Cycles with current_stage, objective non-Reasoning summary, and NULL-safe cycle_position."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_history_page_invalid")

    def _run(conn):
        question = graph.query_question_history_by_ref(question_ref)
        if question is None or question.quest_ref != quest_ref:
            raise OwnerConflict("historical_question_not_visible")
        tables = _existing_tables(conn)
        cycles = _load_ordered_cycles(conn, quest_ref=quest_ref, question_ref=question_ref)
        rev_parts = _cross_owner_question_revision(conn, tables, quest_ref=quest_ref, question_ref=question_ref)
        token = bind_page(
            {"operation": "question_cycles", "quest_ref": quest_ref, "question_ref": question_ref},
            rev_parts,
            offset=offset,
            query_revision=query_revision,
        )
        cycle_rounds = {str(c["cycle_ref"]): int(c["round"]) for c in cycles}
        page_cycles = cycles[offset : offset + limit]
        page_cycle_refs = {str(c["cycle_ref"]) for c in page_cycles}
        targets_by_cycle: dict[str, list[dict[str, object]]] = {cref: [] for cref in page_cycle_refs}
        if page_cycle_refs:
            all_q_targets = _load_sorted_question_targets(
                conn,
                tables,
                quest_ref=quest_ref,
                question_ref=question_ref,
                cycle_rounds=cycle_rounds,
            )
            page_target_refs: list[str] = []
            for t in all_q_targets:
                cref = str(t["cycle_ref"])
                if cref in targets_by_cycle:
                    targets_by_cycle[cref].append(t)
                    page_target_refs.append(str(t["target_ref"]))
            target_statuses = _batch_resolve_target_statuses(conn, tables, page_target_refs)
        else:
            target_statuses = {}
        items = []
        for cycle in page_cycles:
            c_ref = str(cycle["cycle_ref"])
            c_status = str(cycle["status"])
            c_stage = str(cycle["stage"])
            c_round = int(cycle["round"])
            c_focus = cycle["cycle_focus"]
            summary, reasoning_reader = _cycle_reasoning_summary(
                conn, tables, cycle_ref=c_ref, status=c_status, stage=c_stage
            )
            status_counts = _empty_target_status_counts()
            for t in targets_by_cycle.get(c_ref, ()):
                st = target_statuses.get(str(t["target_ref"]), "pending")
                if st in status_counts:
                    status_counts[st] += 1
            reader = canonical_reader(
                QUESTION_HISTORY_OPERATION_ID,
                {
                    "question_ref": question_ref,
                    "cycle_ref": c_ref,
                    "offset": 0,
                    "limit": DEFAULT_LIST_PAGE_LIMIT,
                },
            )
            items.append({
                **summary_head(
                    ref=c_ref,
                    label=f"Cycle {c_round}",
                    kind="Cycle",
                    summary=summary,
                    reader=reader,
                ),
                "cycle_ref": c_ref,
                "question_ref": question_ref,
                "round": c_round,
                "status": c_status,
                "current_stage": c_stage,
                "cycle_focus": c_focus,
                "summary": summary,
                "target_status_counts": status_counts,
                "reader": reader,
                "reasoning_reader": reasoning_reader,
            })
        next_offset = offset + len(items) if items and offset + len(items) < len(cycles) else None
        return page_envelope(
            items=items,
            total=len(cycles),
            offset=offset,
            limit=limit,
            next_offset=next_offset,
            query_revision=token,
            section="cycles",
        )

    if connection is not None:
        return _run(connection)
    with graph._database.read_snapshot() as conn:
        return _run(conn)


def _stage_summary(connection, row):
    from meta_research.owners.advancement_engine import _stage_commit_receipt_hash

    if row.receipt_hash != _stage_commit_receipt_hash(row):
        raise OwnerConflict("content_drifted")
    if row.request_ref is not None:
        bound = connection.execute(
            text(
                "SELECT r.request_ref FROM ae_stage_run_requests r JOIN ae_cycles c ON c.cycle_ref=r.cycle_ref "
                "WHERE r.request_ref=:request AND r.cycle_ref=:cycle AND r.stage=:stage AND r.epoch=:epoch "
                "AND r.quest_ref=c.quest_ref AND r.question_ref=c.question_ref"
            ),
            {"request": row.request_ref, "cycle": row.cycle_ref, "stage": row.stage, "epoch": row.epoch},
        ).first()
        if bound is None:
            raise OwnerConflict("content_drifted")
    item = {
        key: getattr(row, key)
        for key in ("commit_ref", "request_ref", "stage", "epoch", "disposition", "outcome_ref", "outcome_kind")
    }
    # Zero 64-hex: read ae_stage_commits by unique commit_ref without receipt_hash.
    item["reader"] = canonical_reader(
        "research_memory.content.read",
        {"source_ref": row.commit_ref},
    )
    item["content_state"] = "available"
    if row.disposition == "completed" and row.stage in _STAGE_SOURCES:
        table, key, content_key = _STAGE_SOURCES[row.stage]
        scientific_ref = ",scientific_outcome_ref" if row.stage == "reasoning" else ""
        source = connection.execute(
            text(
                f"SELECT {content_key} AS content_ref{scientific_ref} FROM {table} "
                f"WHERE {key}=:outcome AND request_ref=:request AND decision='accepted'"
            ),
            {"outcome": row.outcome_ref, "request": row.request_ref},
        ).first()
        if source is None:
            item["content_state"] = "content_unavailable"
        elif row.stage == "reasoning":
            item["scientific_outcome_ref"] = source.scientific_outcome_ref
            item["reader"] = canonical_reader(
                "research_memory.content.read",
                {"source_ref": source.scientific_outcome_ref},
            )
        elif row.stage in {"idea", "plan"}:
            item["reader"] = canonical_reader(
                "research_memory.content.read",
                {"source_ref": source.content_ref},
            )
        else:
            item["reader"] = canonical_reader(
                "research_memory.content.read",
                {"source_ref": source.content_ref},
            )
    if row.basis_ref is not None:
        item["basis_kind"] = row.basis_kind
        item["basis_ref"] = row.basis_ref
        source = connection.execute(
            text("SELECT commit_ref FROM ae_stage_commits WHERE commit_ref=:ref"),
            {"ref": row.basis_ref},
        ).first()
        if source is not None:
            item["basis_reader"] = canonical_reader(
                "research_memory.content.read",
                {"source_ref": row.basis_ref},
            )
    return item


def read_historical_stage_content(memory, *, quest_ref, source_ref, version_ref=None):
    """Read an exact AE commit closure, independent of the current native root."""
    from meta_research.owners.advancement_engine import (
        _stage_commit,
        _stage_commit_receipt_hash,
        _stage_request,
    )

    with memory._database.read_snapshot() as connection:
        row = connection.execute(
            text("SELECT * FROM ae_stage_commits WHERE commit_ref=:ref"),
            {"ref": source_ref},
        ).first()
        if row is None:
            return None
        cycle = connection.execute(
            text("SELECT quest_ref,question_ref FROM ae_cycles WHERE cycle_ref=:ref"),
            {"ref": row.cycle_ref},
        ).first()
        if cycle is None or cycle.quest_ref != quest_ref:
            raise OwnerConflict("content_source_unbound")
        if version_ref is not None and version_ref != row.receipt_hash:
            raise OwnerConflict("content_version_unbound")
        if row.receipt_hash != _stage_commit_receipt_hash(row):
            raise OwnerConflict("content_drifted")
        try:
            commit = _stage_commit(row)
        except OwnerConflict as error:
            raise OwnerConflict("content_drifted") from error
        if row.request_ref is not None:
            request_row = connection.execute(
                text("SELECT * FROM ae_stage_run_requests WHERE request_ref=:ref"),
                {"ref": row.request_ref},
            ).first()
            if request_row is None:
                raise OwnerConflict("content_unavailable")
            try:
                request = _stage_request(request_row)
            except OwnerConflict as error:
                raise OwnerConflict("content_drifted") from error
            if (
                request.cycle_ref != row.cycle_ref
                or request.stage != row.stage
                or request.epoch != row.epoch
                or request.accepted_question.quest_ref != quest_ref
                or request.accepted_question.question_ref != cycle.question_ref
            ):
                raise OwnerConflict("content_drifted")
        if row.stage == "bundle" and row.disposition == "completed" and commit.closure is None:
            raise OwnerConflict("content_unavailable")
        if row.stage == "bundle":
            if not row.outcome_ref:
                raise OwnerConflict("content_unavailable")
            report_row = connection.execute(
                text("SELECT report_ref, formal_plan_ref, report_json FROM ar_bundle_reports WHERE report_ref = :ref"),
                {"ref": row.outcome_ref},
            ).first()
            if report_row is None:
                raise OwnerConflict("content_unavailable")
            from meta_research.bundle_protocol import BundleProtocolError, build_bundle_report_6

            raw_report = safe_json_dict(report_row.report_json)
            if not raw_report:
                raise OwnerConflict("content_unavailable")
            for required_key in ("formal_plan_ref", "target_outcomes", "brief_reports", "notes", "escalation"):
                if required_key not in raw_report:
                    raise OwnerConflict("content_unavailable")
            try:
                return build_bundle_report_6(
                    bundle_report_ref=str(report_row.report_ref),
                    formal_plan_ref=str(raw_report["formal_plan_ref"]),
                    target_outcomes=raw_report["target_outcomes"],
                    brief_reports=raw_report["brief_reports"],
                    notes=raw_report["notes"],
                    escalation=raw_report["escalation"],
                )
            except (BundleProtocolError, TypeError, ValueError) as error:
                raise OwnerConflict("content_unavailable") from error
        result = {
            "commit_ref": row.commit_ref,
            "cycle_ref": row.cycle_ref,
            "stage": row.stage,
            "disposition": row.disposition,
            "outcome_ref": row.outcome_ref,
        }
        if commit.closure is not None:
            result["closure"] = commit.closure
        if row.disposition == "completed" and row.stage in _STAGE_SOURCES:
            summary = _stage_summary(connection, row)
            result["content_state"] = summary["content_state"]
            reader_args = summary["reader"].get("arguments") or {}
            if reader_args.get("source_ref") != row.commit_ref:
                result["content_reader"] = summary["reader"]
        if commit.basis_ref is not None:
            result.update(basis_ref=commit.basis_ref, basis_kind=commit.basis_kind)
        return result


def question_creation_basis_descriptor(
    research_graph,
    research_memory,
    *,
    quest_ref,
    question_ref,
    source_quest_ref=None,
):
    basis_ref_info = None
    creation_bases = getattr(research_memory, "creation_bases", None) if research_memory is not None else None
    if creation_bases is not None:
        basis = creation_bases.for_question(question_ref, quest_ref)
        if basis is not None:
            basis_ref_info = creation_bases.reference(basis)
    else:
        with research_graph._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT binding_json FROM rm_question_creation_bases "
                    "WHERE question_ref=:question AND quest_ref=:quest"
                ),
                {"question": question_ref, "quest": quest_ref},
            ).first()
        if row is not None:
            basis_ref_info = json.loads(row.binding_json).get("basis")
    if basis_ref_info is None:
        return None
    reader = canonical_reader(
        "research_memory.creation_basis.read",
        {"basis_ref": basis_ref_info["basis_ref"], "view": "understanding"},
        source_quest_ref=source_quest_ref,
    )
    return {
        "basis_ref": basis_ref_info["basis_ref"],
        "kind": basis_ref_info["kind"],
        "reader": reader,
    }


def _public_question_dict(question) -> dict[str, object]:
    data = asdict(question)
    data.pop("content_hash", None)
    data.pop("content_receipt", None)
    data.pop("confirmation_hash", None)
    data.pop("receipt", None)
    data.pop("receipt_hash", None)
    return data


def question_history_operations(
    *,
    research_graph,
    agent_runtime,
    human_collaboration=None,
    research_memory=None,
):
    from meta_research.research_content import _reading_quest
    from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

    def read(context, arguments):
        try:
            source_quest_ref = arguments.get("source_quest_ref")
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=source_quest_ref,
                human_collaboration=human_collaboration,
            )
            question_ref = arguments["question_ref"]
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT)
            query_revision = arguments.get("query_revision")
            cycle_ref = arguments.get("cycle_ref")

            with research_graph._database.read_snapshot() as conn:
                question = research_graph.query_question_history_by_ref(question_ref)
                if question is None or question.quest_ref != quest_ref:
                    return {"status": "not_found", "result": None}
                tables = _existing_tables(conn)
                creation_basis = question_creation_basis_descriptor(
                    research_graph,
                    research_memory,
                    quest_ref=question.quest_ref,
                    question_ref=question.question_ref,
                    source_quest_ref=quest_ref if source_quest_ref is not None else None,
                )
                question_dict = _public_question_dict(question)

                # Branch 2: Single-cycle L3 detail (omit `section`)
                if cycle_ref is not None:
                    cycles = _load_ordered_cycles(conn, quest_ref=quest_ref, question_ref=question_ref)
                    cycle_map = {str(c["cycle_ref"]): c for c in cycles}
                    target_cycle = cycle_map.get(str(cycle_ref))
                    if target_cycle is None:
                        return {"status": "not_found", "result": None}
                    rev_parts = _cross_owner_question_revision(
                        conn, tables, quest_ref=quest_ref, question_ref=question_ref
                    )
                    token = bind_page(
                        {
                            "operation": "question_cycle_detail",
                            "quest_ref": quest_ref,
                            "question_ref": question_ref,
                            "cycle_ref": str(cycle_ref),
                        },
                        rev_parts,
                        offset=offset,
                        query_revision=query_revision,
                    )
                    commits = conn.execute(
                        text(
                            "SELECT " + _COMMIT_COLUMNS + " FROM ae_stage_commits "
                            "WHERE cycle_ref = :cycle"
                        ),
                        {"cycle": str(cycle_ref)},
                    ).all()
                    stages = [_stage_summary(conn, row) for row in commits]
                    pending_reqs = conn.execute(
                        text(
                            "SELECT request_ref, stage, epoch FROM ae_stage_run_requests r "
                            "WHERE cycle_ref = :cycle "
                            "AND NOT EXISTS (SELECT 1 FROM ae_stage_commits c WHERE c.request_ref = r.request_ref)"
                        ),
                        {"cycle": str(cycle_ref)},
                    ).all()
                    for r in pending_reqs:
                        stages.append({
                            "request_ref": r.request_ref,
                            "stage": r.stage,
                            "epoch": r.epoch,
                            "disposition": "requested",
                            "content_state": "not_committed",
                        })
                    stages.sort(
                        key=lambda s: (
                            int(s.get("epoch") or 0),
                            _STAGE_ORDER.get(str(s.get("stage")), 99),
                            str(s.get("commit_ref") or s.get("request_ref") or ""),
                        )
                    )
                    cycle_rounds = {str(c["cycle_ref"]): int(c["round"]) for c in cycles}
                    cycle_targets = _load_sorted_question_targets(
                        conn,
                        tables,
                        quest_ref=quest_ref,
                        question_ref=question_ref,
                        cycle_rounds=cycle_rounds,
                        cycle_ref=str(cycle_ref),
                    )
                    page_targets = cycle_targets[offset : offset + limit]
                    target_cards = _project_target_cards_for_history(research_graph, conn, page_targets)
                    total_targets = len(cycle_targets)
                    next_offset = (
                        offset + len(target_cards)
                        if target_cards and offset + len(target_cards) < total_targets
                        else None
                    )
                    summary, reasoning_reader = _cycle_reasoning_summary(
                        conn,
                        tables,
                        cycle_ref=str(cycle_ref),
                        status=str(target_cycle["status"]),
                        stage=str(target_cycle["stage"]),
                    )
                    payload: dict[str, object] = {
                        "status": "accepted",
                        "question": question_dict,
                        "creation_basis": creation_basis,
                        "cycle": {
                            "cycle_ref": target_cycle["cycle_ref"],
                            "round": target_cycle["round"],
                            "status": target_cycle["status"],
                            "current_stage": target_cycle["stage"],
                            "cycle_focus": target_cycle["cycle_focus"],
                            "summary": summary,
                            "reasoning_reader": reasoning_reader,
                        },
                        "stages": stages,
                        **page_envelope(
                            items=target_cards,
                            total=total_targets,
                            offset=offset,
                            limit=limit,
                            next_offset=next_offset,
                            query_revision=token,
                        ),
                    }
                    return carry_source_quest_ref(payload, quest_ref if source_quest_ref is not None else None)

                # Branch 1: section = "cycles" (default) | "targets" | "hits"
                section = arguments.get("section", "cycles")
                if section == "cycles":
                    history = discover_question_cycles(
                        research_graph,
                        quest_ref=question.quest_ref,
                        question_ref=question.question_ref,
                        offset=offset,
                        limit=limit,
                        query_revision=query_revision,
                        connection=conn,
                    )
                    payload = {
                        "status": "accepted",
                        "question": question_dict,
                        "creation_basis": creation_basis,
                        **history,
                    }
                    return carry_source_quest_ref(payload, quest_ref if source_quest_ref is not None else None)

                if section == "targets":
                    status_filter = arguments.get("status")
                    cycles = _load_ordered_cycles(conn, quest_ref=quest_ref, question_ref=question_ref)
                    cycle_rounds = {str(c["cycle_ref"]): int(c["round"]) for c in cycles}
                    rev_parts = _cross_owner_question_revision(
                        conn, tables, quest_ref=quest_ref, question_ref=question_ref
                    )
                    token = bind_page(
                        {
                            "operation": "question_targets",
                            "quest_ref": quest_ref,
                            "question_ref": question_ref,
                            "status": status_filter,
                        },
                        rev_parts,
                        offset=offset,
                        query_revision=query_revision,
                    )
                    all_targets = _load_sorted_question_targets(
                        conn, tables, quest_ref=quest_ref, question_ref=question_ref, cycle_rounds=cycle_rounds
                    )
                    if status_filter is not None:
                        statuses_by_tref = _batch_resolve_target_statuses(
                            conn, tables, [str(t["target_ref"]) for t in all_targets]
                        )
                        filtered_targets = [
                            t for t in all_targets if statuses_by_tref.get(str(t["target_ref"])) == status_filter
                        ]
                    else:
                        filtered_targets = all_targets
                    total_targets = len(filtered_targets)
                    page_targets = filtered_targets[offset : offset + limit]
                    page_cards = _project_target_cards_for_history(research_graph, conn, page_targets)
                    next_offset = (
                        offset + len(page_cards)
                        if page_cards and offset + len(page_cards) < total_targets
                        else None
                    )
                    extra: dict[str, object] = {"section": "targets"}
                    if status_filter is not None:
                        extra["status_filter"] = status_filter
                    payload = {
                        "status": "accepted",
                        "question": question_dict,
                        "creation_basis": creation_basis,
                        **page_envelope(
                            items=page_cards,
                            total=total_targets,
                            offset=offset,
                            limit=limit,
                            next_offset=next_offset,
                            query_revision=token,
                            **extra,
                        ),
                    }
                    return carry_source_quest_ref(payload, quest_ref if source_quest_ref is not None else None)

                # section == "hits"
                query_text = str(arguments.get("query") or "")
                rev_parts = _cross_owner_question_revision(
                    conn, tables, quest_ref=quest_ref, question_ref=question_ref
                )
                token = bind_page(
                    {
                        "operation": "question_hits",
                        "quest_ref": quest_ref,
                        "question_ref": question_ref,
                        "query": query_text,
                    },
                    rev_parts,
                    offset=offset,
                    query_revision=query_revision,
                )
                hits_map = search_question_seven_layers(
                    conn,
                    quest_ref=quest_ref,
                    question_refs=[question_ref],
                    query=query_text,
                    source_quest_ref=quest_ref if source_quest_ref is not None else None,
                )
                all_hits = hits_map.get(question_ref, [])
                page_hits = all_hits[offset : offset + limit]
                next_offset = (
                    offset + len(page_hits)
                    if page_hits and offset + len(page_hits) < len(all_hits)
                    else None
                )
                payload = {
                    "status": "accepted",
                    "question": question_dict,
                    "creation_basis": creation_basis,
                    **page_envelope(
                        items=page_hits,
                        total=len(all_hits),
                        offset=offset,
                        limit=limit,
                        next_offset=next_offset,
                        query_revision=token,
                        section="hits",
                    ),
                }
                return carry_source_quest_ref(payload, quest_ref if source_quest_ref is not None else None)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    common_props = {
        "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
        "question_ref": {"type": "string", "minLength": 1, "maxLength": 96},
        "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_LIST_PAGE_LIMIT,
            "default": DEFAULT_LIST_PAGE_LIMIT,
        },
    }
    input_schema = {
        "type": "object",
        "oneOf": [
            {
                "type": "object",
                "properties": {
                    **common_props,
                    "section": {"type": "string", "enum": ["cycles", "targets", "hits"]},
                    "status": {"type": "string", "enum": list(_TARGET_STATUS_ENUM)},
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 1024,
                        "description": "词法关键词检索（非语义向量）；仅在 section='hits' 必传；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。",
                    },
                },
                "required": ["question_ref"],
                "additionalProperties": False,
                "allOf": [
                    {
                        "if": {"properties": {"section": {"const": "hits"}}, "required": ["section"]},
                        "then": {"required": ["query"]},
                        "else": {"not": {"required": ["query"]}},
                    },
                    {
                        "if": {"properties": {"section": {"const": "targets"}}, "required": ["section"]},
                        "then": {},
                        "else": {"not": {"required": ["status"]}},
                    },
                ],
            },
            {
                "type": "object",
                "properties": {
                    **common_props,
                    "cycle_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                },
                "required": ["question_ref", "cycle_ref"],
                "additionalProperties": False,
            },
        ]
    }
    return SemanticOperation(
        semantic_operation_id=QUESTION_HISTORY_OPERATION_ID,
        owning_module="research_graph",
        description=(
            "Companion may select another HC-authorized source_quest_ref and carry it when following returned readers. "
            "Two mutually exclusive modes: "
            "(1) without cycle_ref: section='cycles'(default, summary+current_stage+target_status_counts) | "
            "'targets'(cross-cycle 4+2 Target cards, optional status filter) | "
            "'hits'(requires query; lexical keyword search across 7 accepted layers, not vector search; 2-5 keywords CN/EN mixed ok; \"...\" for exact phrases; >32 terms truncated to first 32). "
            "(2) with cycle_ref (forbids section/query/status): single-cycle L3 detail with stages[] and paginated targets[]. "
            "Missing or cross-Quest question_ref/cycle_ref returns {status:'not_found', result:null}. "
            "On version_stale, omit query_revision and restart at offset=0."
        ),
        input_schema=input_schema,
        output_schema={"type": "object"},
        access_mode="read",
        handler=lambda context, arguments: read(context, arguments),
    )
