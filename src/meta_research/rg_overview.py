"""O(1) output-bounded, strictly time-neutral Research Graph overview for all 5 stages.

Output bytes are strictly O(1) (<= 2.5 KB); Wave 2 intentionally retains
per-Quest SQL table reads and defers SQL aggregate/bounded-candidate pushdown
to Wave 3. Presentation-layer only: never written into immutable
context_pack_json or frozen_input_manifest_path, so Exact Replay
(context_pack_hash) stays byte-identical.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.rg_semantic_search import compact_one_line, summarize_structured_dict

RG_OVERVIEW_SCHEMA_REF = "meta-research/rg-overview/v1"
RG_OVERVIEW_MAX_BYTES = 2560
_OWNER_VERIFY_CANDIDATE_CAP = 16


def _loads(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _trim(value: object, max_chars: int) -> str:
    return compact_one_line(value, max_chars=max_chars)


def _utf8_bytes(payload: dict[str, object]) -> int:
    return len(canonical_json(payload).encode("utf-8"))


def _question_linkage_score(
    question_refs: set[str],
    *,
    current_question_ref: str | None,
    ancestors: set[str],
) -> int:
    if current_question_ref and current_question_ref in question_refs:
        return 100
    if question_refs & ancestors:
        return 50
    return 0


def _unavailable_overview(quest_ref: object, reason: str) -> dict[str, object]:
    return {
        "schema_ref": RG_OVERVIEW_SCHEMA_REF,
        "status": "unavailable",
        "reason": reason,
        "quest_ref": quest_ref if isinstance(quest_ref, str) else "",
    }


def build_rg_overview(
    research_graph: object,
    research_memory: object | None = None,
    *,
    quest_ref: str,
    current_question_ref: str | None = None,
    human_collaboration: object | None = None,
    max_bytes: int = RG_OVERVIEW_MAX_BYTES,
) -> dict[str, object]:
    """Build an output-O(1) (<= 2.5 KB) time-neutral map of all 6 RG entrypoints."""
    if not isinstance(quest_ref, str) or not quest_ref:
        return _unavailable_overview(quest_ref, "quest_ref_missing")
    database = getattr(research_graph, "_database", None)
    if database is None and research_memory is not None:
        database = getattr(research_memory, "_database", None)
    if database is None and human_collaboration is not None:
        database = getattr(human_collaboration, "_database", None)
    if database is None or not hasattr(database, "read_snapshot"):
        return _unavailable_overview(quest_ref, "database_unavailable")

    try:
        with database.read_snapshot() as conn:
            tables = {
                str(row[0])
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).all()
            }
            if "rg_question_lifecycle" not in tables:
                return _unavailable_overview(quest_ref, "research_graph_tables_missing")

            question_tree, ancestors = _build_question_tree(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
            )
            baselines = _build_baselines(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
                ancestors=ancestors,
            )
            datasets = _build_datasets(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
                ancestors=ancestors,
            )
            environments, env_candidates = _build_environments(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
                ancestors=ancestors,
            )
            literature = _build_literature(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
                ancestors=ancestors,
                research_memory=research_memory,
            )
            human_requests, hr_candidates = _build_human_requests(
                conn,
                tables,
                quest_ref=quest_ref,
                current_question_ref=current_question_ref,
                ancestors=ancestors,
                verify_inline=not callable(getattr(human_collaboration, "query_research_help_request", None)),
            )
            materials = _build_materials(
                conn,
                tables,
                quest_ref=quest_ref,
            )

            # Verify selected pointers inside the same read_snapshot (re-entrant ContextVar) so counts and pointers share one cut.
            query_environment = getattr(research_graph, "query_environment", None)
            if env_candidates and callable(query_environment):
                verified_envs: list[dict[str, object]] = []
                invalid_envs = 0
                for ptr in env_candidates:
                    try:
                        env_record = query_environment(str(ptr["ref"]), quest_ref=quest_ref)
                    except (OwnerConflict, ValueError, KeyError, TypeError):
                        env_record = None
                    if env_record is None:
                        invalid_envs += 1
                        continue
                    verified_envs.append(ptr)
                    if len(verified_envs) >= 2:
                        break
                environments["pointers"] = verified_envs
                environments["count"] = max(len(verified_envs), int(environments["count"]) - invalid_envs)

            query_help = getattr(human_collaboration, "query_research_help_request", None)
            if hr_candidates is not None and callable(query_help):
                verified_hrs: list[dict[str, object]] = []
                invalid_hrs = 0
                invalid_open_hrs = 0
                for ptr in hr_candidates:
                    try:
                        hr_record = query_help(str(ptr["ref"]), quest_ref=quest_ref)
                    except (OwnerConflict, ValueError, KeyError, TypeError):
                        hr_record = None
                    if hr_record is None:
                        invalid_hrs += 1
                        if ptr.get("status") == "open":
                            invalid_open_hrs += 1
                        continue
                    verified_hrs.append(ptr)
                    if len(verified_hrs) >= 2:
                        break
                human_requests["pointers"] = verified_hrs
                human_requests["count"] = max(len(verified_hrs), int(human_requests["count"]) - invalid_hrs)
                human_requests["open_count"] = max(0, int(human_requests["open_count"]) - invalid_open_hrs)

        overview: dict[str, object] = {
            "schema_ref": RG_OVERVIEW_SCHEMA_REF,
            "status": "ready",
            "quest_ref": quest_ref,
            "current_question_ref": current_question_ref,
            "time_neutral_note": (
                "Bounded structural map (never time-pruned); use next_reader+query for all cycles."
            ),
            "question_tree": question_tree,
            "baselines": baselines,
            "datasets": datasets,
            "environments": environments,
            "literature": literature,
            "human_requests": human_requests,
            "materials": materials,
        }
        return _enforce_budget(overview, max_bytes=max_bytes, current_question_ref=current_question_ref)
    except Exception as error:
        return _unavailable_overview(quest_ref, f"overview_build_failed:{type(error).__name__}")


def _build_question_tree(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
) -> tuple[dict[str, object], set[str]]:
    has_q = "rg_questions" in tables
    has_mq = "rg_manual_questions" in tables
    has_aq = "rg_autonomous_questions" in tables
    has_fc = "rm_formal_question_contents" in tables
    has_mc = "rm_manual_question_contents" in tables
    has_ac = "rm_autonomous_question_contents" in tables

    joins = []
    parent_parts = []
    json_parts = []
    if has_q:
        joins.append("LEFT JOIN rg_questions a ON a.question_ref = l.question_ref")
        if has_fc:
            joins.append("LEFT JOIN rm_formal_question_contents ac ON ac.content_ref = a.content_ref")
            json_parts.append("ac.content_json")
    if has_mq:
        joins.append("LEFT JOIN rg_manual_questions b ON b.question_ref = l.question_ref")
        parent_parts.append("b.parent_question_ref")
        if has_mc:
            joins.append("LEFT JOIN rm_manual_question_contents bc ON bc.content_ref = b.content_ref")
            json_parts.append("bc.content_json")
    if has_aq:
        joins.append("LEFT JOIN rg_autonomous_questions d ON d.question_ref = l.question_ref")
        parent_parts.append("d.parent_question_ref")
        if has_ac:
            joins.append("LEFT JOIN rm_autonomous_question_contents dc ON dc.content_ref = d.content_ref")
            json_parts.append("dc.question_json")

    parent_expr = (
        parent_parts[0]
        if len(parent_parts) == 1
        else (f"COALESCE({', '.join(parent_parts)})" if parent_parts else "NULL")
    )
    json_expr = (
        json_parts[0]
        if len(json_parts) == 1
        else (f"COALESCE({', '.join(json_parts)})" if json_parts else "NULL")
    )
    rows = conn.execute(
        text(
            f"SELECT l.question_ref, l.status, {parent_expr} AS parent_ref, {json_expr} AS body_json "
            f"FROM rg_question_lifecycle l {' '.join(joins)} "
            "WHERE l.quest_ref = :quest ORDER BY l.question_ref"
        ),
        {"quest": quest_ref},
    ).all()

    outcome_by_q: dict[str, str] = {}
    if "rg_reasoning_outcome_decisions" in tables and "rm_reasoning_contents" in tables:
        from meta_research.owners.research_graph import _scientific_outcome_one_line
        out_rows = conn.execute(
            text(
                "SELECT json_extract(d.transition_json,'$.source_question_ref') AS q_ref, "
                "d.scientific_disposition, c.scientific_outcome_json "
                "FROM rg_reasoning_outcome_decisions d "
                "LEFT JOIN rm_reasoning_contents c ON c.content_ref = d.reasoning_content_ref "
                "WHERE d.decision = 'accepted' "
                "AND json_extract(d.transition_json,'$.source_quest_ref') = :quest "
                "ORDER BY d.decided_at DESC, d.outcome_ref DESC"
            ),
            {"quest": quest_ref},
        ).all()
        for row in out_rows:
            q_ref = getattr(row, "q_ref", None)
            if not isinstance(q_ref, str) or not q_ref or q_ref in outcome_by_q:
                continue
            sci = _loads(row.scientific_outcome_json)
            line = _scientific_outcome_one_line(
                sci,
                fallback_disposition=row.scientific_disposition,
                max_chars=72,
            )
            if line:
                outcome_by_q[q_ref] = line

    by_ref: dict[str, dict[str, Any]] = {}
    children_count: dict[str, int] = {}
    active_count = 0
    for row in rows:
        q_ref = str(row.question_ref)
        parent_ref = str(row.parent_ref) if row.parent_ref else None
        status = str(row.status)
        if status == "active":
            active_count += 1
        body = _loads(row.body_json)
        title = _trim(body.get("title") or q_ref, 48)
        one_line = outcome_by_q.get(q_ref) or _trim(body.get("unknown_statement") or title, 72)
        by_ref[q_ref] = {
            "ref": q_ref,
            "parent_ref": parent_ref,
            "label": title,
            "status": status,
            "one_line": one_line,
        }
        if parent_ref:
            children_count[parent_ref] = children_count.get(parent_ref, 0) + 1

    # Ancestor chain from current_question_ref back to root (current first, root last)
    ancestors: set[str] = set()
    chain_order: list[str] = []
    cursor = current_question_ref
    seen: set[str] = set()
    while cursor and cursor in by_ref and cursor not in seen:
        seen.add(cursor)
        chain_order.append(cursor)
        parent = by_ref[cursor]["parent_ref"]
        if parent and parent in by_ref:
            ancestors.add(parent)
        cursor = parent
    if current_question_ref and current_question_ref in by_ref:
        ancestors.add(current_question_ref)

    roots = sorted(ref for ref, item in by_ref.items() if item["parent_ref"] is None)
    for root in roots:
        ancestors.add(root)

    # Pin current_question_ref and root(s) FIRST so depth >= 5 never drops current_question_ref!
    selected_set: list[str] = []
    def add_ref(ref: str | None) -> None:
        if ref and ref in by_ref and ref not in selected_set and len(selected_set) < 4:
            selected_set.append(ref)

    add_ref(current_question_ref)
    for root in roots:
        add_ref(root)
    # Next pin immediate parent of current_question_ref, then remaining ancestors from current upward
    for ref in chain_order[1:]:
        add_ref(ref)
    if current_question_ref:
        direct_children = sorted(
            (ref for ref, item in by_ref.items() if item["parent_ref"] == current_question_ref),
            key=lambda ref: (0 if by_ref[ref]["status"] == "active" else 1, -int(bool(outcome_by_q.get(ref))), ref),
        )
        for ref in direct_children:
            add_ref(ref)
    remaining = sorted(
        by_ref,
        key=lambda ref: (
            0 if by_ref[ref]["status"] == "active" else 1,
            -int(bool(outcome_by_q.get(ref))),
            -children_count.get(ref, 0),
            ref,
        ),
    )
    for ref in remaining:
        add_ref(ref)

    # Present selected nodes in intuitive root -> ancestor -> current -> child order
    chain_root_to_current = list(reversed(chain_order))
    chain_pos = {ref: idx for idx, ref in enumerate(chain_root_to_current)}
    selected_refs = sorted(
        selected_set,
        key=lambda ref: (
            0 if ref in chain_pos else 1,
            chain_pos.get(ref, 10**6),
            0 if by_ref[ref]["parent_ref"] is None else 1,
            ref,
        ),
    )

    return {
        "count": len(by_ref),
        "active_count": active_count,
        "nodes": [by_ref[ref] for ref in selected_refs],
        "next_reader": {"operation_id": "research_graph.questions.page", "arguments": {"limit": 25}},
    }, ancestors


def _build_baselines(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
    ancestors: set[str],
) -> dict[str, object]:
    next_reader = {"operation_id": "research_graph.baselines.page", "arguments": {"limit": 25}}
    if "rg_experiment_baselines" not in tables:
        return {"count": 0, "pointers": [], "next_reader": next_reader}
    has_mv = "rg_baseline_method_versions" in tables
    rows = conn.execute(
        text(
            "SELECT b.baseline_ref, b.forward_contract_json, "
            + ("m.method_key, m.method_version, m.method_contract_json " if has_mv else "NULL AS method_key, NULL AS method_version, NULL AS method_contract_json ")
            + "FROM rg_experiment_baselines b "
            + ("LEFT JOIN rg_baseline_method_versions m ON m.baseline_ref = b.baseline_ref " if has_mv else "")
            + "WHERE b.quest_ref = :quest ORDER BY b.baseline_ref"
        ),
        {"quest": quest_ref},
    ).all()
    if not rows:
        return {"count": 0, "pointers": [], "next_reader": next_reader}

    reuse_counts: dict[str, int] = {}
    completed_runs: dict[str, int] = {}
    linked_questions: dict[str, set[str]] = {}
    if "rg_experiment_variants" in tables:
        for row in conn.execute(
            text(
                "SELECT v.baseline_ref, count(*) AS cnt FROM rg_experiment_variants v "
                "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                "WHERE b.quest_ref = :quest GROUP BY v.baseline_ref"
            ),
            {"quest": quest_ref},
        ).all():
            reuse_counts[str(row.baseline_ref)] = reuse_counts.get(str(row.baseline_ref), 0) + int(row.cnt)
        if "rg_variant_runs" in tables:
            for row in conn.execute(
                text(
                    "SELECT v.baseline_ref, count(*) AS cnt, "
                    "sum(CASE WHEN r.status = 'executed' THEN 1 ELSE 0 END) AS done_cnt "
                    "FROM rg_variant_runs r "
                    "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
                    "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                    "WHERE b.quest_ref = :quest GROUP BY v.baseline_ref"
                ),
                {"quest": quest_ref},
            ).all():
                b_ref = str(row.baseline_ref)
                reuse_counts[b_ref] = reuse_counts.get(b_ref, 0) + int(row.cnt) * 2
                completed_runs[b_ref] = int(row.done_cnt or 0)
            if {"rg_target_root_formal_entities", "rg_target_root_measurements", "rg_targets", "rg_target_graphs", "ae_stage_run_requests"} <= tables:
                for row in conn.execute(
                    text(
                        "SELECT DISTINCT v.baseline_ref, req.question_ref "
                        "FROM rg_variant_runs r "
                        "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
                        "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                        "JOIN rg_target_root_formal_entities l ON l.variant_run_ref = r.variant_run_ref "
                        "JOIN rg_target_root_measurements tm ON tm.measurement_ref = l.measurement_ref "
                        "JOIN rg_targets t ON t.target_ref = tm.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "JOIN ae_stage_run_requests req ON req.request_ref = g.request_ref "
                        "WHERE b.quest_ref = :quest"
                    ),
                    {"quest": quest_ref},
                ).all():
                    linked_questions.setdefault(str(row.baseline_ref), set()).add(str(row.question_ref))

    scored: list[tuple[tuple[int, int, int, str], dict[str, object]]] = []
    for row in rows:
        b_ref = str(row.baseline_ref)
        contract = _loads(row.method_contract_json or row.forward_contract_json)
        method_key = row.method_key or contract.get("method_key") or b_ref
        label = _trim(f"{method_key}@{row.method_version}" if row.method_version else str(method_key), 48)
        one_line = summarize_structured_dict(contract, max_chars=72) or label
        q_score = _question_linkage_score(
            linked_questions.get(b_ref, set()),
            current_question_ref=current_question_ref,
            ancestors=ancestors,
        )
        reuse = reuse_counts.get(b_ref, 0)
        done = 1 if completed_runs.get(b_ref, 0) > 0 else 0
        status = "executed" if done else "registered"
        pointer = {
            "ref": b_ref,
            "label": label,
            "status": status,
            "one_line": one_line,
            "reader": {"operation_id": "research_graph.baselines.read", "arguments": {"baseline_ref": b_ref}},
        }
        scored.append(((-q_score, -reuse, -done, b_ref), pointer))
    scored.sort(key=lambda item: item[0])
    return {
        "count": len(rows),
        "pointers": [item[1] for item in scored[:2]],
        "next_reader": next_reader,
    }


def _build_datasets(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
    ancestors: set[str],
) -> dict[str, object]:
    next_reader = {"operation_id": "research_graph.datasets.page", "arguments": {"limit": 25}}
    if "rg_datasets" not in tables:
        return {"count": 0, "pointers": [], "next_reader": next_reader}
    if {"rg_dataset_versions", "rg_dataset_references"} <= tables:
        rows = conn.execute(
            text(
                "SELECT d.dataset_ref, d.semantic_key, d.payload_json FROM rg_datasets d "
                "WHERE d.origin_quest_ref = :quest OR EXISTS ("
                "SELECT 1 FROM rg_dataset_versions v JOIN rg_dataset_references r "
                "ON r.dataset_version_ref = v.dataset_version_ref "
                "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                "WHERE v.dataset_ref = d.dataset_ref AND q.quest_ref = :quest) "
                "ORDER BY d.dataset_ref"
            ),
            {"quest": quest_ref},
        ).all()
    else:
        rows = conn.execute(
            text(
                "SELECT d.dataset_ref, d.semantic_key, d.payload_json FROM rg_datasets d "
                "WHERE d.origin_quest_ref = :quest ORDER BY d.dataset_ref"
            ),
            {"quest": quest_ref},
        ).all()
    if not rows:
        return {"count": 0, "pointers": [], "next_reader": next_reader}

    ver_counts: dict[str, int] = {}
    ref_counts: dict[str, int] = {}
    deriv_counts: dict[str, int] = {}
    linked_questions: dict[str, set[str]] = {}
    if "rg_dataset_versions" in tables:
        if "rg_dataset_references" in tables:
            ver_sql = (
                "SELECT v.dataset_ref, count(*) AS cnt FROM rg_dataset_versions v "
                "WHERE v.origin_quest_ref = :quest OR EXISTS ("
                "SELECT 1 FROM rg_dataset_references r JOIN rg_question_lifecycle q "
                "ON q.question_ref = r.question_ref "
                "WHERE r.dataset_version_ref = v.dataset_version_ref AND q.quest_ref = :quest) "
                "GROUP BY v.dataset_ref"
            )
        else:
            ver_sql = (
                "SELECT v.dataset_ref, count(*) AS cnt FROM rg_dataset_versions v "
                "WHERE v.origin_quest_ref = :quest GROUP BY v.dataset_ref"
            )
        for row in conn.execute(text(ver_sql), {"quest": quest_ref}).all():
            ver_counts[str(row.dataset_ref)] = int(row.cnt)
        if "rg_dataset_references" in tables:
            for row in conn.execute(
                text(
                    "SELECT v.dataset_ref, r.question_ref FROM rg_dataset_references r "
                    "JOIN rg_dataset_versions v ON v.dataset_version_ref = r.dataset_version_ref "
                    "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                    "WHERE q.quest_ref = :quest"
                ),
                {"quest": quest_ref},
            ).all():
                d_ref = str(row.dataset_ref)
                ref_counts[d_ref] = ref_counts.get(d_ref, 0) + 1
                linked_questions.setdefault(d_ref, set()).add(str(row.question_ref))
        if "rg_dataset_derivations" in tables:
            for row in conn.execute(
                text(
                    "SELECT v.dataset_ref, count(*) AS cnt FROM rg_dataset_derivations dd "
                    "JOIN rg_dataset_versions v ON v.dataset_version_ref IN (dd.source_dataset_version_ref, dd.derived_dataset_version_ref) "
                    "JOIN rg_question_lifecycle q ON q.question_ref = dd.question_ref "
                    "WHERE q.quest_ref = :quest GROUP BY v.dataset_ref"
                ),
                {"quest": quest_ref},
            ).all():
                deriv_counts[str(row.dataset_ref)] = int(row.cnt)

    scored = []
    for row in rows:
        d_ref = str(row.dataset_ref)
        payload = _loads(row.payload_json)
        label = _trim(payload.get("name") or row.semantic_key or d_ref, 48)
        one_line = _trim(payload.get("meaning") or row.semantic_key or label, 72)
        q_score = _question_linkage_score(
            linked_questions.get(d_ref, set()),
            current_question_ref=current_question_ref,
            ancestors=ancestors,
        )
        reuse = ref_counts.get(d_ref, 0) * 3 + deriv_counts.get(d_ref, 0) * 2 + ver_counts.get(d_ref, 0)
        pointer = {
            "ref": d_ref,
            "label": label,
            "status": "referenced" if ref_counts.get(d_ref, 0) > 0 else "registered",
            "one_line": one_line,
            "reader": {"operation_id": "research_graph.datasets.read", "arguments": {"dataset_ref": d_ref}},
        }
        scored.append(((-q_score, -reuse, d_ref), pointer))
    scored.sort(key=lambda item: item[0])
    return {
        "count": len(rows),
        "pointers": [item[1] for item in scored[:2]],
        "next_reader": next_reader,
    }


def _build_environments(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
    ancestors: set[str],
) -> tuple[dict[str, object], list[dict[str, object]]]:
    next_reader = {"operation_id": "research_graph.environments.page", "arguments": {"limit": 25}}
    if "rg_environments" not in tables:
        return {"count": 0, "pointers": [], "next_reader": next_reader}, []
    if "rg_environment_references" in tables:
        rows = conn.execute(
            text(
                "SELECT e.environment_ref, e.semantic_key, e.payload_json FROM rg_environments e "
                "WHERE e.origin_quest_ref = :quest OR EXISTS ("
                "SELECT 1 FROM rg_environment_references r JOIN rg_question_lifecycle q "
                "ON q.question_ref = r.question_ref WHERE r.environment_ref = e.environment_ref "
                "AND q.quest_ref = :quest) ORDER BY e.environment_ref"
            ),
            {"quest": quest_ref},
        ).all()
    else:
        rows = conn.execute(
            text(
                "SELECT e.environment_ref, e.semantic_key, e.payload_json FROM rg_environments e "
                "WHERE e.origin_quest_ref = :quest ORDER BY e.environment_ref"
            ),
            {"quest": quest_ref},
        ).all()
    if not rows:
        return {"count": 0, "pointers": [], "next_reader": next_reader}, []

    ref_counts: dict[str, int] = {}
    linked_questions: dict[str, set[str]] = {}
    if "rg_environment_references" in tables:
        for row in conn.execute(
            text(
                "SELECT r.environment_ref, r.question_ref FROM rg_environment_references r "
                "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                "WHERE q.quest_ref = :quest"
            ),
            {"quest": quest_ref},
        ).all():
            e_ref = str(row.environment_ref)
            ref_counts[e_ref] = ref_counts.get(e_ref, 0) + 1
            linked_questions.setdefault(e_ref, set()).add(str(row.question_ref))

    scored = []
    for row in rows:
        e_ref = str(row.environment_ref)
        payload = _loads(row.payload_json)
        label = _trim(payload.get("name") or row.semantic_key or e_ref, 48)
        one_line = _trim(payload.get("meaning") or payload.get("source") or label, 72)
        q_score = _question_linkage_score(
            linked_questions.get(e_ref, set()),
            current_question_ref=current_question_ref,
            ancestors=ancestors,
        )
        reuse = ref_counts.get(e_ref, 0)
        pointer = {
            "ref": e_ref,
            "label": label,
            "status": "referenced" if reuse > 0 else "registered",
            "one_line": one_line,
            "reader": {"operation_id": "research_graph.environments.read", "arguments": {"environment_ref": e_ref}},
        }
        scored.append(((-q_score, -reuse, e_ref), pointer))
    scored.sort(key=lambda item: item[0])
    candidates = [item[1] for item in scored[:_OWNER_VERIFY_CANDIDATE_CAP]]
    return {
        "count": len(rows),
        "pointers": candidates[:2],
        "next_reader": next_reader,
    }, candidates


def _build_literature(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
    ancestors: set[str],
    research_memory=None,
) -> dict[str, object]:
    next_reader = {"operation_id": "research_graph.literature.page", "arguments": {"limit": 25}}
    from meta_research.research_content import query_quest_literature_snapshot_cards

    snapshot_cards, _, _, _ = query_quest_literature_snapshot_cards(
        conn,
        research_memory,
        quest_ref=quest_ref,
        limit=2,
        tables=tables,
    )
    snapshot_pointers = [
        {
            "snapshot_ref": card["snapshot_ref"],
            "paper_count": card["paper_count"],
            "fulltext_count": card["fulltext_count"],
            "completion": card["completion"],
            "one_line": _trim(str(card.get("one_line") or card["snapshot_ref"]), 96),
            "reader": card["reader"],
        }
        for card in snapshot_cards
    ]
    entries: dict[str, dict[str, Any]] = {}

    def ensure(canonical: str) -> dict[str, Any]:
        entry = entries.get(canonical)
        if entry is None:
            entry = {
                "ref": canonical,
                "label": canonical,
                "status": "indexed",
                "one_line": canonical,
                "questions": set(),
                "reuse": 0,
                "obtained": 0,
                "manual_seen": False,
                "reader": {"operation_id": "research_graph.literature.page", "arguments": {"record_ref": canonical}},
            }
            entries[canonical] = entry
        return entry

    if "rg_literature_facts" in tables:
        lit_to_canonical: dict[str, str] = {}
        for row in conn.execute(
            text(
                "SELECT ref, payload_json FROM rg_literature_facts "
                "WHERE quest_ref = :quest AND kind = 'register' ORDER BY ref"
            ),
            {"quest": quest_ref},
        ).all():
            payload = _loads(row.payload_json)
            raw_rec = str(payload.get("record_ref") or row.ref).strip()
            canonical = "doi:" + raw_rec[4:].strip().lower() if raw_rec.lower().startswith("doi:") else raw_rec
            lit_to_canonical[str(row.ref)] = canonical
            item = ensure(canonical)
            title = str(payload.get("title") or canonical)
            fulltext = str(payload.get("fulltext_status") or "registered")
            is_obtained = 1 if fulltext == "obtained" else 0
            # Preserve "obtained" precedence over "missing"/"waiting_user" for duplicate registrations
            if not item["manual_seen"] or (is_obtained and not item["obtained"]):
                item["label"] = _trim(title, 48)
                item["status"] = fulltext
                item["one_line"] = _trim(f"{title} ({fulltext})", 72)
                item["reader"] = {"operation_id": "research_graph.literature.read", "arguments": {"literature_ref": str(row.ref)}}
                item["manual_seen"] = True
            item["obtained"] = max(item["obtained"], is_obtained)
        for row in conn.execute(
            text(
                "SELECT payload_json FROM rg_literature_facts "
                "WHERE quest_ref = :quest AND kind = 'reference' ORDER BY ref"
            ),
            {"quest": quest_ref},
        ).all():
            payload = _loads(row.payload_json)
            canonical = lit_to_canonical.get(str(payload.get("literature_ref") or ""))
            if not canonical or canonical not in entries:
                continue
            item = entries[canonical]
            item["reuse"] += 2
            q_ref = payload.get("question_ref")
            if isinstance(q_ref, str) and q_ref:
                item["questions"].add(q_ref)
            summary = payload.get("reading_summary") or payload.get("purpose")
            if isinstance(summary, str) and summary.strip():
                item["one_line"] = _trim(f"{item['label']} | {summary}", 72)

    if "rm_question_literature_revisions" in tables:
        df_rows = conn.execute(
            text(
                "SELECT r.revision_ref, r.question_ref, json_extract(e.value,'$.ref') AS record_ref "
                "FROM rm_question_literature_revisions r, json_each(r.records_json) e "
                "WHERE r.quest_ref = :quest "
                "AND r.revision_number = (SELECT max(x.revision_number) FROM rm_question_literature_revisions x WHERE x.question_ref = r.question_ref) "
                "ORDER BY r.accepted_at DESC, r.revision_ref, record_ref"
            ),
            {"quest": quest_ref},
        ).all()
        for row in df_rows:
            raw_rec = str(row.record_ref or "").strip()
            if not raw_rec:
                continue
            canonical = "doi:" + raw_rec[4:].strip().lower() if raw_rec.lower().startswith("doi:") else raw_rec
            item = ensure(canonical)
            item["questions"].add(str(row.question_ref))
            item["reuse"] += 1
            if item["reader"]["operation_id"] == "research_graph.literature.page":
                item["reader"] = {
                    "operation_id": "research_memory.content.read",
                    "arguments": {"source_ref": raw_rec, "version_ref": str(row.revision_ref)},
                }

    if not entries:
        return {
            "count": 0,
            "pointers": [],
            **({"snapshots": snapshot_pointers} if snapshot_pointers else {}),
            "next_reader": next_reader,
        }

    scored = []
    for canonical, item in entries.items():
        q_score = _question_linkage_score(
            item["questions"],
            current_question_ref=current_question_ref,
            ancestors=ancestors,
        )
        pointer = {
            "ref": item["ref"],
            "label": item["label"],
            "status": item["status"],
            "one_line": item["one_line"],
            "reader": item["reader"],
        }
        scored.append(((-q_score, -item["reuse"], -item["obtained"], canonical), pointer))
    scored.sort(key=lambda pair: pair[0])
    return {
        "count": len(entries),
        "pointers": [pair[1] for pair in scored[:2]],
        **({"snapshots": snapshot_pointers} if snapshot_pointers else {}),
        "next_reader": next_reader,
    }


def _verify_human_request_row(conn, *, quest_ref: str, request_ref: str, has_evaluations: bool = False) -> bool:
    from meta_research.owners.human_requests import _public_request, _verify_request_state_integrity

    full_row = conn.execute(
        text("SELECT * FROM owner_human_requests WHERE request_ref = :ref AND quest_ref = :quest"),
        {"ref": request_ref, "quest": quest_ref},
    ).first()
    if full_row is None:
        return False
    evaluation = (
        conn.execute(
            text("SELECT * FROM owner_human_request_evaluations WHERE request_ref = :ref ORDER BY sequence DESC LIMIT 1"),
            {"ref": request_ref},
        ).first()
        if has_evaluations
        else None
    )
    disposition = conn.execute(
        text("SELECT * FROM owner_human_request_dispositions WHERE request_ref = :ref"),
        {"ref": request_ref},
    ).first()
    try:
        _verify_request_state_integrity(conn, full_row, disposition)
        _public_request(full_row, (), evaluation, disposition, {}, {}, (), ())
        return True
    except (OwnerConflict, ValueError, KeyError, TypeError):
        return False


def _build_human_requests(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
    current_question_ref: str | None,
    ancestors: set[str],
    verify_inline: bool = False,
) -> tuple[dict[str, object], list[dict[str, object]] | None]:
    next_reader = {
        "operation_id": "human_interaction.read",
        "arguments": {"entry_kind": "requests", "limit": 12},
    }
    if "owner_human_requests" not in tables:
        return {"count": 0, "open_count": 0, "pointers": [], "next_reader": next_reader}, None
    rows = conn.execute(
        text(
            "SELECT request_ref, kind, status, obligation, business_purpose, target_assertion_json "
            "FROM owner_human_requests WHERE quest_ref = :quest ORDER BY request_ref"
        ),
        {"quest": quest_ref},
    ).all()
    if not rows:
        return {"count": 0, "open_count": 0, "pointers": [], "next_reader": next_reader}, None

    latest_resp: dict[str, tuple[int, str, str]] = {}
    if "hc_human_request_responses" in tables:
        resp_rows = conn.execute(
            text(
                "SELECT s.request_ref, s.decision, s.note FROM hc_human_request_responses s "
                "JOIN owner_human_requests r ON r.request_ref = s.request_ref "
                "WHERE r.quest_ref = :quest ORDER BY s.created_at DESC, s.rowid DESC"
            ),
            {"quest": quest_ref},
        ).all()
        counts: dict[str, int] = {}
        first_seen: dict[str, tuple[str, str]] = {}
        for row in resp_rows:
            req_ref = str(row.request_ref)
            counts[req_ref] = counts.get(req_ref, 0) + 1
            if req_ref not in first_seen:
                first_seen[req_ref] = (str(row.decision or ""), str(row.note or ""))
        for req_ref, cnt in counts.items():
            dec, note = first_seen[req_ref]
            latest_resp[req_ref] = (cnt, dec, note)

    open_count = 0
    scored = []
    for row in rows:
        req_ref = str(row.request_ref)
        status = str(row.status)
        is_open = 1 if status == "open" else 0
        open_count += is_open
        cnt, dec, note = latest_resp.get(req_ref, (0, "", ""))
        asked = _trim(row.business_purpose or row.obligation or req_ref, 40)
        ans = f"答复:{dec} {_trim(note, 32)}".strip() if cnt else "待答复"
        one_line = _trim(f"[{status}] {asked} | {ans}", 72)
        target_text = str(row.target_assertion_json or "")
        q_score = 0
        if current_question_ref and current_question_ref in target_text:
            q_score = 100
        elif any(anc in target_text for anc in ancestors):
            q_score = 50
        pointer = {
            "ref": req_ref,
            "label": _trim(row.obligation or row.kind or req_ref, 44),
            "status": status,
            "one_line": one_line,
            "reader": {
                "operation_id": "human_interaction.read",
                "arguments": {"entry_kind": "requests", "request_ref": req_ref, "byte_limit": 8192},
            },
        }
        scored.append(((-is_open, -q_score, -int(cnt > 0), -cnt, req_ref), pointer))
    scored.sort(key=lambda pair: pair[0])
    candidates = [pair[1] for pair in scored[:_OWNER_VERIFY_CANDIDATE_CAP]]
    total_count = len(rows)
    if verify_inline and "owner_human_request_dispositions" in tables:
        verified: list[dict[str, object]] = []
        invalid = 0
        invalid_open = 0
        for ptr in candidates:
            if not _verify_human_request_row(
                conn,
                quest_ref=quest_ref,
                request_ref=str(ptr["ref"]),
                has_evaluations="owner_human_request_evaluations" in tables,
            ):
                invalid += 1
                if ptr.get("status") == "open":
                    invalid_open += 1
                continue
            verified.append(ptr)
            if len(verified) >= 2:
                break
        return {
            "count": max(len(verified), total_count - invalid),
            "open_count": max(0, open_count - invalid_open),
            "pointers": verified,
            "next_reader": next_reader,
        }, None
    return {
        "count": total_count,
        "open_count": open_count,
        "pointers": candidates[:2],
        "next_reader": next_reader,
    }, candidates


def _build_materials(
    conn,
    tables: set[str],
    *,
    quest_ref: str,
) -> dict[str, object]:
    next_reader = {
        "operation_id": "human_interaction.read",
        "arguments": {"entry_kind": "materials", "limit": 12},
    }
    if not {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
        return {"count": 0, "pointers": [], "next_reader": next_reader}
    quest_clauses = [
        "json_extract(s.receiver_json,'$.quest_ref')=:quest",
        "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root WHERE json_extract(root.value,'$.quest_ref')=:quest)",
    ]
    if "rg_quests" in tables:
        quest_clauses.append(
            "(s.anchor_kind='creation' AND EXISTS (SELECT 1 FROM rg_quests q WHERE q.initialization_id=s.anchor_ref AND q.quest_ref=:quest))"
        )
        req_clauses = [
            "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root JOIN rg_quests q ON q.initialization_id=json_extract(root.value,'$.initialization_id') WHERE q.quest_ref=:quest)"
        ]
        if {"ar_deepfetch_runs", "hc_deepfetch_requests"} <= tables:
            req_clauses.append(
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref JOIN rg_quests q ON q.initialization_id=d.initialization_id WHERE q.quest_ref=:quest)"
            )
        quest_clauses.append(f"(s.anchor_kind IN ('request','acquired') AND ({' OR '.join(req_clauses)}))")
    rows = conn.execute(
        text(
            "SELECT r.reference_ref, r.selection_json, s.command_json "
            "FROM hc_work_material_references r "
            "JOIN hc_work_material_submissions s USING(submission_ref) "
            "WHERE s.state='ready' AND r.visible_to_agents=1 AND s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
            "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') "
            f"AND ({' OR '.join(quest_clauses)}) "
            "ORDER BY s.created_at DESC, r.ordinal ASC, r.reference_ref ASC"
        ),
        {"quest": quest_ref},
    ).all()
    pointers: list[dict[str, object]] = []
    for row in rows[:2]:
        sel = _loads(row.selection_json)
        cmd = _loads(row.command_json)
        ref = str(row.reference_ref)
        kind = str(sel.get("kind") or "material")
        path = str(sel.get("absolute_path") or ref)
        desc = str(cmd.get("description") or "").strip()
        label = _trim(path.rsplit("/", 1)[-1] or path, 44)
        one_line = _trim(f"[{kind}] {desc or path}", 72)
        pointers.append(
            {
                "ref": ref,
                "label": label,
                "status": kind,
                "one_line": one_line,
                "reader": {
                    "operation_id": "human_interaction.read",
                    "arguments": {"entry_kind": "materials", "reference_ref": ref},
                },
            }
        )
    return {
        "count": len(rows),
        "pointers": pointers,
        "next_reader": next_reader,
    }


def _enforce_budget(
    overview: dict[str, object],
    *,
    max_bytes: int,
    current_question_ref: str | None,
) -> dict[str, object]:
    """Two-step deterministic trim <= max_bytes preserving all 6 entrypoint counts & next_readers."""
    overview["budget"] = {"max_bytes": max_bytes, "trimmed": False}
    if _utf8_bytes(overview) <= max_bytes:
        return overview

    overview["budget"] = {"max_bytes": max_bytes, "trimmed": True}
    cabinet_sections = ("baselines", "datasets", "environments", "literature", "materials")
    all_sections = (*cabinet_sections, "human_requests")

    # Step 1: shrink one_line; if still over budget, clear pointers across all 4 asset cabinets + materials.
    for limit_label, limit_line in ((36, 36), (24, 16), (20, 0)):
        for sec in all_sections:
            for ptr in overview[sec]["pointers"]:  # type: ignore[index]
                ptr["label"] = _trim(ptr.get("label", ""), limit_label)
                if limit_line:
                    ptr["one_line"] = _trim(ptr.get("one_line", ""), limit_line)
                else:
                    ptr.pop("one_line", None)
        for node in overview["question_tree"]["nodes"]:  # type: ignore[index]
            node["label"] = _trim(node.get("label", ""), limit_label)
            if limit_line:
                node["one_line"] = _trim(node.get("one_line", ""), limit_line)
            else:
                node.pop("one_line", None)
        lit_snaps = overview["literature"].get("snapshots")  # type: ignore[union-attr]
        if isinstance(lit_snaps, list):
            for snap in lit_snaps:
                if limit_line:
                    snap["one_line"] = _trim(snap.get("one_line", ""), limit_line)
                else:
                    snap.pop("one_line", None)
        if _utf8_bytes(overview) <= max_bytes:
            return overview

    for sec in cabinet_sections:
        overview[sec]["pointers"] = []  # type: ignore[index]
    lit_snaps = overview["literature"].get("snapshots")  # type: ignore[union-attr]
    if isinstance(lit_snaps, list) and len(lit_snaps) > 1 and _utf8_bytes(overview) > max_bytes:
        overview["literature"]["snapshots"] = lit_snaps[:1]  # type: ignore[index]
    if _utf8_bytes(overview) <= max_bytes:
        return overview

    # Step 2: keep only question_tree root + current_question_ref, and open human_requests + open next_reader.
    overview["time_neutral_note"] = "Bounded RG map; use next_reader."
    nodes = list(overview["question_tree"]["nodes"])  # type: ignore[index]
    kept_nodes = [
        node
        for node in nodes
        if node.get("ref") == current_question_ref or node.get("parent_ref") is None
    ]
    if not kept_nodes and nodes:
        kept_nodes = [nodes[0]]
    overview["question_tree"]["nodes"] = kept_nodes  # type: ignore[index]

    hr = overview["human_requests"]  # type: ignore[assignment]
    hr["next_reader"] = {  # type: ignore[index]
        "operation_id": "human_interaction.read",
        "arguments": {"entry_kind": "requests", "status": "open", "limit": 12},
    }
    open_ptrs = [ptr for ptr in hr["pointers"] if ptr.get("status") == "open"]  # type: ignore[index]
    hr["pointers"] = open_ptrs  # type: ignore[index]
    if _utf8_bytes(overview) <= max_bytes:
        return overview

    while open_ptrs and _utf8_bytes(overview) > max_bytes:
        open_ptrs.pop()
    if _utf8_bytes(overview) > max_bytes and isinstance(overview["literature"].get("snapshots"), list):  # type: ignore[union-attr]
        overview["literature"]["snapshots"] = []  # type: ignore[index]
    for node in overview["question_tree"]["nodes"]:  # type: ignore[index]
        if _utf8_bytes(overview) <= max_bytes:
            break
        node["label"] = _trim(node.get("label", ""), 16)
    return overview
