"""Pure-SQL, pointer-free 13-count Research Graph overview map (hard floor <= 3,072 B)."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from meta_research.owners.common import canonical_json
from meta_research.work_materials import count_visible_quest_materials

RG_OVERVIEW_SCHEMA_REF = "meta-research/rg-overview/v1"
RG_OVERVIEW_MAX_BYTES = 3072

_GUIDE_SURFACES = (
    "questions(研究主线与Cycle/Target进度)与baselines(方法/Run/指标/产物)双视角正交;"
    "datasets/environments/literature为已转正资产柜;"
    "human_interaction含求助/指导/回复/材料"
)
_COMPANION_GUIDE_SURFACES = (
    "questions(研究主线与Cycle/Target进度)与baselines(方法/Run/指标/产物)双视角正交;"
    "datasets/environments/literature为已转正资产柜;"
    "Goal见current_context.quest;"
    "human_interaction含求助/指导/回复/材料(materials限本Quest)"
)
_GUIDE_FLOW = (
    "词法检索.page(query,非向量)→详情.read(section)→原文content.read;"
    "按next_reader原样调用tools.call"
)

_ENTRY_FOR = {
    "questions": "研究主线: Question/Cycle/Idea/Plan/Bundle/Reasoning及Target 4+2态",
    "baselines": "方法视角: Baseline/Variant/Run/Eval/指标与产物(含Run-only与源码)",
    "datasets": "被作用物: 已转正静态数据快照、选区、引用与派生血缘(未转正候选D1..在Target详情查)",
    "environments": "作用场: 已转正运行/仿真/接入/物理环境快照、选区、引用与演进血缘(未转正候选E1..在Target详情查)",
    "literature": "文献: 论文与DeepFetch快照、结构化判断、选区与笔记(未转正候选L1..在Target详情查)",
    "human_interaction": "人机协作: 授权/加时/求助、正式指导、答复与可见挂载材料(M1..)",
}
_COMPANION_HUMAN_INTERACTION_FOR = (
    "人机协作: 授权/加时/求助、正式指导、答复与本Quest可见挂载材料(M1..，materials限本Quest)"
)

_STATIC_NEXT_READERS: dict[str, dict[str, object]] = {
    "questions": {"operation_id": "research_graph.questions.page", "arguments": {"offset": 0, "limit": 20}},
    "baselines": {"operation_id": "research_graph.baselines.page", "arguments": {"offset": 0, "limit": 20}},
    "datasets": {"operation_id": "research_graph.datasets.page", "arguments": {"offset": 0, "limit": 20}},
    "environments": {"operation_id": "research_graph.environments.page", "arguments": {"offset": 0, "limit": 20}},
    "literature": {"operation_id": "research_graph.literature.page", "arguments": {"entry_kind": "papers", "offset": 0, "limit": 20}},
    "human_interaction": {"operation_id": "human_interaction.read", "arguments": {"entry_kind": "requests", "offset": 0, "limit": 20}},
}

_GOAL_READER: dict[str, object] = {"operation_id": "research_graph.quest_goal.read", "arguments": {}}
_QUESTS_READER: dict[str, object] = {
    "operation_id": "research_graph.questions.page",
    "arguments": {"entry_kind": "quests", "offset": 0, "limit": 20},
}


def _utf8_bytes(payload: dict[str, object]) -> int:
    return len(canonical_json(payload).encode("utf-8"))


def _loads(raw: object) -> dict[str, object]:
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _tables(connection: Any) -> set[str]:
    rows = connection.execute(
        text("SELECT name FROM sqlite_master WHERE type='table'")
    ).scalars().all()
    return {str(name) for name in rows}


def _assemble_overview(
    *,
    status: str,
    quest_ref: str,
    current_question_ref: str | None,
    counts: dict[str, int | None],
    reason: str | None = None,
    role: str = "stage",
) -> dict[str, object]:
    overview: dict[str, object] = {
        "schema_ref": RG_OVERVIEW_SCHEMA_REF,
        "status": status,
        "quest_ref": quest_ref,
        "current_question_ref": current_question_ref,
        "guide": {
            "surfaces": _COMPANION_GUIDE_SURFACES if role == "companion" else _GUIDE_SURFACES,
            "flow": _GUIDE_FLOW,
        },
        "questions": {
            "count": counts["questions_count"],
            "active": counts["questions_active"],
            "cycles": counts["cycles"],
            "for": _ENTRY_FOR["questions"],
            "next_reader": dict(_STATIC_NEXT_READERS["questions"]),
        },
        "baselines": {
            "count": counts["baselines_count"],
            "runs": counts["baseline_runs"],
            "for": _ENTRY_FOR["baselines"],
            "next_reader": dict(_STATIC_NEXT_READERS["baselines"]),
        },
        "datasets": {
            "count": counts["datasets_count"],
            "for": _ENTRY_FOR["datasets"],
            "next_reader": dict(_STATIC_NEXT_READERS["datasets"]),
        },
        "environments": {
            "count": counts["environments_count"],
            "for": _ENTRY_FOR["environments"],
            "next_reader": dict(_STATIC_NEXT_READERS["environments"]),
        },
        "literature": {
            "paper_count": counts["paper_count"],
            "snapshot_count": counts["snapshot_count"],
            "for": _ENTRY_FOR["literature"],
            "next_reader": dict(_STATIC_NEXT_READERS["literature"]),
        },
        "human_interaction": {
            "requests": counts["requests"],
            "open_requests": counts["open_requests"],
            "guidance": counts["guidance"],
            "materials": counts["materials"],
            "for": (
                _COMPANION_HUMAN_INTERACTION_FOR
                if role == "companion"
                else _ENTRY_FOR["human_interaction"]
            ),
            "next_reader": dict(_STATIC_NEXT_READERS["human_interaction"]),
        },
    }
    if reason is not None:
        overview["reason"] = reason
    if role == "companion":
        overview["quests_reader"] = dict(_QUESTS_READER)
    else:
        overview["goal_reader"] = dict(_GOAL_READER)
    return overview


_NULL_COUNTS: dict[str, int | None] = {
    "questions_count": None,
    "questions_active": None,
    "cycles": None,
    "baselines_count": None,
    "baseline_runs": None,
    "datasets_count": None,
    "environments_count": None,
    "paper_count": None,
    "snapshot_count": None,
    "requests": None,
    "open_requests": None,
    "guidance": None,
    "materials": None,
}


def unavailable_rg_overview(
    quest_ref: object,
    reason: str,
    *,
    current_question_ref: str | None = None,
    role: str = "stage",
) -> dict[str, object]:
    """Build isomorphic unavailable overview with all 13 counts set to None and intact manual."""
    return _assemble_overview(
        status="unavailable",
        quest_ref=quest_ref if isinstance(quest_ref, str) else "",
        current_question_ref=current_question_ref if isinstance(current_question_ref, str) else None,
        counts=dict(_NULL_COUNTS),
        reason=reason,
        role=role,
    )


def _count_scalar(conn: Any, sql: str, params: dict[str, object]) -> int:
    return int(conn.execute(text(sql), params).scalar_one() or 0)


def _count_literature_sql(conn: Any, tables: set[str], quest_ref: str) -> tuple[int, int]:
    """Pure SQL canonical paper_count & snapshot_count (zero disk IO, single scalar COUNT)."""
    union_parts: list[str] = []
    if "rg_literature_facts" in tables:
        union_parts.append(
            "SELECT lower(trim(json_extract(payload_json, '$.record_ref'))) AS pid "
            "FROM rg_literature_facts "
            "WHERE quest_ref = :quest AND kind = 'register' "
            "AND trim(COALESCE(json_extract(payload_json, '$.record_ref'), '')) != ''"
        )
    if "rm_question_literature_revisions" in tables:
        union_parts.append(
            "SELECT lower(trim(json_extract(e.value, '$.ref'))) AS pid "
            "FROM rm_question_literature_revisions r, json_each(r.records_json) e "
            "WHERE r.quest_ref = :quest "
            "AND r.revision_number = ("
            "  SELECT max(x.revision_number) FROM rm_question_literature_revisions x "
            "  WHERE x.question_ref = r.question_ref"
            ") "
            "AND trim(COALESCE(json_extract(e.value, '$.ref'), '')) != ''"
        )
    paper_count = (
        _count_scalar(conn, f"SELECT COUNT(*) FROM ({' UNION '.join(union_parts)})", {"quest": quest_ref})
        if union_parts
        else 0
    )
    snapshot_count = 0
    if "rm_literature_snapshots" in tables:
        if "rm_question_literature_revisions" in tables:
            snapshot_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rm_literature_snapshots s "
                "WHERE s.quest_ref = :quest OR (s.quest_ref IS NULL AND EXISTS ("
                "  SELECT 1 FROM rm_question_literature_revisions r "
                "  WHERE r.quest_ref = :quest AND r.source_snapshot_ref = s.snapshot_ref"
                "))",
                {"quest": quest_ref},
            )
        else:
            snapshot_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rm_literature_snapshots WHERE quest_ref = :quest",
                {"quest": quest_ref},
            )
    return paper_count, snapshot_count


def _collect_counts_sql(conn: Any, tables: set[str], quest_ref: str) -> dict[str, int | None]:
    params = {"quest": quest_ref}
    questions_count = 0
    questions_active = 0
    if "rg_question_lifecycle" in tables:
        row = conn.execute(
            text(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active "
                "FROM rg_question_lifecycle WHERE quest_ref = :quest"
            ),
            params,
        ).one()
        questions_count = int(row.total or 0)
        questions_active = int(row.active or 0)

    cycles = 0
    if "ae_cycles" in tables:
        cycles = _count_scalar(
            conn,
            "SELECT COUNT(*) FROM ae_cycles WHERE quest_ref = :quest",
            params,
        )

    baselines_count = 0
    baseline_runs = 0
    if "rg_experiment_baselines" in tables:
        baselines_count = _count_scalar(
            conn,
            "SELECT COUNT(*) FROM rg_experiment_baselines WHERE quest_ref = :quest",
            params,
        )
        if {"rg_experiment_variants", "rg_variant_runs"} <= tables:
            baseline_runs = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rg_variant_runs r "
                "JOIN rg_experiment_variants v ON v.variant_ref = r.variant_ref "
                "JOIN rg_experiment_baselines b ON b.baseline_ref = v.baseline_ref "
                "WHERE b.quest_ref = :quest AND r.status IN ('executed', 'failed')",
                params,
            )

    datasets_count = 0
    if "rg_datasets" in tables:
        if {"rg_dataset_references", "rg_question_lifecycle"} <= tables:
            datasets_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rg_datasets d "
                "WHERE d.origin_quest_ref = :quest OR EXISTS ("
                "  SELECT 1 FROM rg_dataset_references r "
                "  JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                "  WHERE r.dataset_ref = d.dataset_ref AND q.quest_ref = :quest"
                ")",
                params,
            )
        else:
            datasets_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rg_datasets WHERE origin_quest_ref = :quest",
                params,
            )

    environments_count = 0
    if "rg_environments" in tables:
        if {"rg_environment_references", "rg_question_lifecycle"} <= tables:
            environments_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rg_environments e "
                "WHERE e.origin_quest_ref = :quest OR EXISTS ("
                "  SELECT 1 FROM rg_environment_references r "
                "  JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
                "  WHERE r.environment_ref = e.environment_ref AND q.quest_ref = :quest"
                ")",
                params,
            )
        else:
            environments_count = _count_scalar(
                conn,
                "SELECT COUNT(*) FROM rg_environments WHERE origin_quest_ref = :quest",
                params,
            )

    paper_count, snapshot_count = _count_literature_sql(conn, tables, quest_ref)

    requests_count = 0
    open_requests = 0
    if "owner_human_requests" in tables:
        row = conn.execute(
            text(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_total "
                "FROM owner_human_requests WHERE quest_ref = :quest AND is_current = 1"
            ),
            params,
        ).one()
        requests_count = int(row.total or 0)
        open_requests = int(row.open_total or 0)

    guidance_count = 0
    if "hc_soft_constraints" in tables:
        guidance_count = _count_scalar(
            conn,
            "SELECT COUNT(*) FROM hc_soft_constraints WHERE scope_ref = :scope",
            {"scope": f"quest:{quest_ref}"},
        )

    materials_count = 0
    if {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
        materials_count = count_visible_quest_materials(conn, quest_ref)

    return {
        "questions_count": questions_count,
        "questions_active": questions_active,
        "cycles": cycles,
        "baselines_count": baselines_count,
        "baseline_runs": baseline_runs,
        "datasets_count": datasets_count,
        "environments_count": environments_count,
        "paper_count": paper_count,
        "snapshot_count": snapshot_count,
        "requests": requests_count,
        "open_requests": open_requests,
        "guidance": guidance_count,
        "materials": materials_count,
    }


def build_rg_overview(
    research_graph: Any,
    research_memory: Any = None,
    *,
    quest_ref: str,
    current_question_ref: str | None = None,
    human_collaboration: Any = None,
    role: str = "stage",
    max_bytes: int = RG_OVERVIEW_MAX_BYTES,
) -> dict[str, object]:
    """Build pure-SQL 13-count + compact manual rg_overview guaranteed <= 3,072 B."""
    del research_memory, human_collaboration  # Pure SQL zero disk IO; args kept for caller stability.
    if not isinstance(quest_ref, str) or not quest_ref.strip():
        return unavailable_rg_overview(
            quest_ref,
            "quest_ref_missing",
            current_question_ref=current_question_ref,
            role=role,
        )
    database = getattr(research_graph, "_database", None)
    if database is None or not callable(getattr(database, "read_snapshot", None)):
        return unavailable_rg_overview(
            quest_ref,
            "database_unavailable",
            current_question_ref=current_question_ref,
            role=role,
        )
    try:
        with database.read_snapshot() as conn:
            tables = _tables(conn)
            counts = _collect_counts_sql(conn, tables, quest_ref)
    except Exception as error:
        return unavailable_rg_overview(
            quest_ref,
            f"overview_build_failed:{type(error).__name__}",
            current_question_ref=current_question_ref,
            role=role,
        )
    overview = _assemble_overview(
        status="ready",
        quest_ref=quest_ref,
        current_question_ref=current_question_ref,
        counts=counts,
        role=role,
    )
    if _utf8_bytes(overview) > max_bytes:
        # Never exceed hard floor; return compact unavailable only if pathologically huge IDs overflow.
        return unavailable_rg_overview(
            quest_ref,
            "overview_exceeds_byte_floor",
            current_question_ref=current_question_ref,
            role=role,
        )
    return overview
