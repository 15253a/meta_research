from __future__ import annotations

from collections import defaultdict
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.accepted_research import AcceptedResearchReader
from meta_research.target_result_summary import project_target_display_summary


STAGES = ("idea", "plan", "bundle", "reasoning")
SCHEMA = "meta-research/research-overview/v1"

_REASONING_DISPOSITION_LABELS: dict[str, str] = {
    "affirmed": "已证实",
    "supported": "已证实",
    "answered": "已形成回答",
    "denied": "已否定",
    "refuted": "已否定",
    "uncertain": "不确定",
    "inconclusive": "不确定",
    "insufficient_evidence": "证据不足",
    "insufficient": "证据不足",
}

_TRANSITION_KIND_LABELS: dict[str, str] = {
    "next_cycle_proposal": "建议进入下一轮",
    "candidate_completion": "达到结题候选条件",
    "autonomous_scope": "建议衍生子问题",
    "replan_required": "需要调整方案",
}


def _trim_text(value: object, max_chars: int) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) <= max_chars:
        return stripped
    return stripped[: max(1, max_chars - 1)].rstrip() + "…"


def _extract_idea_skeleton(artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    latest = next(
        (item for item in reversed(artifacts) if item.get("status") == "accepted" and isinstance(item.get("content"), dict)),
        None,
    )
    if latest is None:
        return {"kind": None, "candidates": [], "recommendation": None, "no_viable": None}
    content = latest["content"]
    candidates: list[dict[str, Any]] = []
    raw_candidates = content.get("candidates")
    if isinstance(raw_candidates, list):
        for idx, item in enumerate(raw_candidates[:12], start=1):
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or f"C{idx}")
            title = _trim_text(item.get("direction"), 140) or key
            summary = _trim_text(item.get("rationale"), 240) or None
            candidates.append({
                "key": key,
                "title": title,
                "summary": summary,
                "unknowns": _trim_text(item.get("unknowns"), 240) or "",
            })
    rec = content.get("recommendation")
    recommendation = _trim_text(rec, 260) if isinstance(rec, str) else None
    raw_nv = content.get("no_viable")
    no_viable = None
    if isinstance(raw_nv, dict):
        considered = [
            {
                "approach": _trim_text(c.get("approach"), 140) or "",
                "why_unviable": _trim_text(c.get("why_unviable"), 200) or "",
            }
            for c in (raw_nv.get("considered") if isinstance(raw_nv.get("considered"), list) else [])[:8]
            if isinstance(c, dict)
        ]
        no_viable = {
            "summary": _trim_text(raw_nv.get("summary"), 260) or "",
            "considered": considered,
        }
    return {
        "kind": content.get("kind"),
        "candidates": candidates,
        "recommendation": recommendation,
        "no_viable": no_viable,
    }


def _extract_metric_keys_from_brief(brief: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()

    def add_key(val: object) -> None:
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned and cleaned not in seen and len(cleaned) <= 64:
                seen.add(cleaned)
                keys.append(cleaned)

    for field in ("metric_keys", "target_metrics", "evaluation_metrics", "primary_metrics", "metrics"):
        raw = brief.get(field)
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, str):
                    add_key(entry)
                elif isinstance(entry, dict):
                    add_key(entry.get("key") or entry.get("name") or entry.get("metric"))
        elif isinstance(raw, dict):
            for k in raw:
                add_key(k)
    proto = brief.get("evaluation_protocol")
    if isinstance(proto, dict):
        for field in ("metric_keys", "metrics", "primary_metrics"):
            raw = proto.get(field)
            if isinstance(raw, list):
                for entry in raw:
                    add_key(entry if isinstance(entry, str) else (entry.get("key") if isinstance(entry, dict) else None))
    return keys[:12]


def _extract_plan_skeleton(artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    latest = next(
        (item for item in reversed(artifacts) if item.get("status") == "accepted" and isinstance(item.get("content"), dict)),
        None,
    )
    if latest is None:
        return {"rationale": None, "obligations": [], "work_briefs": [], "bundle_disposition": None}
    content = latest["content"]
    obligations: list[dict[str, Any]] = []
    raw_obs = content.get("obligations")
    if isinstance(raw_obs, list):
        for item in raw_obs[:16]:
            if not isinstance(item, dict):
                continue
            obligations.append({
                "key": str(item.get("key") or ""),
                "statement": _trim_text(item.get("statement"), 200) or "",
                "status": item.get("status"),
            })
    briefs: list[dict[str, Any]] = []
    raw_briefs = content.get("work_briefs")
    if isinstance(raw_briefs, list):
        for idx, item in enumerate(raw_briefs[:16], start=1):
            if not isinstance(item, dict):
                continue
            brief_key = str(item.get("key") or f"W{idx}")
            title = _trim_text(item.get("goal"), 140) or brief_key
            goal = _trim_text(item.get("goal"), 240)
            briefs.append({
                "key": brief_key,
                "title": title,
                "goal": goal,
                "obligation_keys": list(item.get("obligation_keys") or [])[:8],
                "metric_keys": _extract_metric_keys_from_brief(item),
            })
    disp = content.get("bundle_disposition")
    return {
        "rationale": _trim_text(content.get("rationale"), 260),
        "obligations": obligations,
        "work_briefs": briefs,
        "bundle_disposition": str(disp) if isinstance(disp, str) and disp else None,
    }


def _extract_reasoning_skeleton(artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    latest = next(
        (item for item in reversed(artifacts) if item.get("status") == "accepted" and isinstance(item.get("content"), dict)),
        None,
    )
    if latest is None:
        return {
            "disposition": None,
            "disposition_label": None,
            "claim": None,
            "cycle_impact": None,
            "transition_kind": None,
            "transition_label": None,
        }
    content = latest["content"]
    disp = content.get("disposition") if isinstance(content.get("disposition"), str) else None
    synthesis = content.get("research_synthesis")
    cycle_block = synthesis.get("cycle") if isinstance(synthesis, dict) else None
    cycle_impact = _trim_text(cycle_block.get("impact"), 320) if isinstance(cycle_block, dict) else None
    claim = _trim_text(content.get("claim"), 320)
    transition = latest.get("transition") if isinstance(latest.get("transition"), dict) else {}
    t_kind = transition.get("transition_kind") or transition.get("kind")
    t_kind_str = str(t_kind) if isinstance(t_kind, str) and t_kind else None
    return {
        "disposition": disp,
        "disposition_label": _REASONING_DISPOSITION_LABELS.get(disp, disp) if disp else None,
        "claim": claim,
        "cycle_impact": cycle_impact,
        "transition_kind": t_kind_str,
        "transition_label": _TRANSITION_KIND_LABELS.get(t_kind_str, t_kind_str) if t_kind_str else None,
    }


class ResearchOverviewReader(AcceptedResearchReader):
    """Read accepted research artifacts through the existing receipt verifiers.

    No model, Owner write, or provider is invoked. An unavailable historical
    artifact remains a visible bounded gap.
    """

    def writing_context(self, quest_ref: str, *, question_ref=None):
        """Keep the initial writing basis in one existing Owner read snapshot.

        Scientific fields are exact excerpts, not generated summaries. Large
        fields and full records stay behind their existing accurate readers.
        Later discovery is still live; this is not an as-of query for all assets.
        """
        with self._research_graph._database.read_snapshot():
            return self._writing_context(quest_ref, question_ref=question_ref)

    def _writing_context(self, quest_ref: str, *, question_ref=None):
        quest = self._research_graph.query_quest_by_ref(quest_ref)
        if quest is None:
            raise OwnerConflict("research_overview_quest_not_found")
        # The first Owner read establishes the WAL snapshot. Persist this
        # observation with the exact sources in the ordinary queued message.
        basis_observed_at = datetime.now(timezone.utc).isoformat()
        foreground = self._advancement_engine.query_foreground(quest_ref)
        if question_ref is None and foreground is not None:
            question_ref = foreground["question_ref"]
        history = [cycle for cycle in self._advancement_engine.query_quest_stage_history_display(quest_ref)
            if question_ref is None or cycle.question_ref == question_ref]
        selected = history[-1:] + [cycle for cycle in reversed(history[:-1])
            if any(commit.stage == "reasoning" for commit in cycle.commits)][:1]
        artifacts = []
        for cycle in selected:
            requests = {request.request_ref: request for request in cycle.requests}
            commits = {commit.stage: commit for commit in cycle.commits}
            for stage in ("plan", "bundle", "reasoning"):
                commit = commits.get(stage)
                if commit is not None:
                    artifact = self._artifact(quest_ref, cycle, requests.get(commit.request_ref), commit)
                    if artifact is not None:
                        artifacts.append(self._writing_artifact(artifact, commit))
        query_goal = getattr(self._research_graph, "query_current_quest_goal_revision", None)
        goal_binding = query_goal(quest_ref) if callable(query_goal) else None
        goal_doc = (
            goal_binding.get("goal")
            if isinstance(goal_binding, dict) and isinstance(goal_binding.get("goal"), dict)
            else quest.draft
        )
        goal_revision_ref = (
            goal_binding.get("goal_revision_ref")
            if isinstance(goal_binding, dict)
            else None
        )
        return {"quest_ref": quest_ref, "question_ref": question_ref,
            "basis_observed_at": basis_observed_at,
            "goal": goal_doc.get("goal"),
            "completion_criteria": goal_doc.get("completion_criteria"),
            "goal_revision_ref": goal_revision_ref,
            "scientific_artifacts": artifacts,
            "availability": ("accepted_scientific_content" if any(
                artifact["status"] == "accepted" for artifact in artifacts) else "no_accepted_scientific_result"),
            "instruction": "scientific_fields 是原文的完整字段，非全文或生成摘要；deferred_fields 尚未展开，成稿前沿 reader 读取所需内容，不能把未展开解释为没有反证或限制。保持实际结论、结果与适用范围；未完成日志不当作已完成结果。"}

    @staticmethod
    def _writing_artifact(artifact, commit):
        result = {key: value for key, value in artifact.items() if key != "content"}
        content = artifact["content"]
        if content is None:
            return result
        source = artifact["source"]
        # Bundle's accepted report is retained in its immutable StageCommit
        # closure; Plan and Reasoning already have exact RM content readers.
        from meta_research.research_pagination import canonical_reader
        reader_args = {
            "source_ref": commit.commit_ref if artifact["stage"] == "bundle" else source["content_ref"],
        }
        if artifact["stage"] != "plan" and not str(reader_args["source_ref"]).startswith(("idea_content_", "plan_content_")):
            reader_args["version_ref"] = (
                commit.receipt.payload_hash if artifact["stage"] == "bundle" else source["content_hash"]
            )
        result["reader"] = canonical_reader("research_memory.content.read", reader_args)
        fields = {
            "plan": ("bundle_disposition", "rationale", "obligations", "gap_set",
                     "work_briefs", "selected_evidence_bindings"),
            "bundle": ("disposition", "formal_plan_ref", "brief_reports", "notes", "escalation",
                "target_outcomes", "realized_experiment_keys", "blocker_refs",
                "replan_synthesis", "accepted_target_commit_refs", "metric_result_refs", "evidence_refs"),
            "reasoning": ("disposition", "claim", "support_scope", "limitations", "missing_evidence",
                "uncertainty_basis", "causal_interpretation", "research_synthesis", "evidence"),
        }[artifact["stage"]]
        result.update(scientific_fields={}, deferred_fields=[], content_delivery="selected_fields")
        # A display budget never rejects an accepted scientific record or cuts
        # prose/JSON. Oversized semantic fields remain whole in the exact reader.
        remaining = 16 * 1024
        for field in fields:
            if field not in content:
                continue
            size = len(canonical_json(content[field]))
            if size <= remaining:
                result["scientific_fields"][field] = content[field]
                remaining -= size
            else:
                result["deferred_fields"].append(field)
        return result

    def query(self, quest_ref: str) -> dict[str, Any]:
        for _attempt in range(3):
            candidate = self._query_once(quest_ref)
            verified = self._query_once(quest_ref)
            if verified == candidate:
                return verified
        raise OwnerConflict("research_overview_consistency_unavailable")

    def _query_once(self, quest_ref: str) -> dict[str, Any]:
        quest = self._research_graph.query_quest_by_ref(quest_ref)
        if quest is None:
            raise OwnerConflict("research_overview_quest_not_found")
        foreground = self._advancement_engine.query_foreground(quest_ref)
        question_ref = None if foreground is None else foreground["question_ref"]
        cycle_ref = None if foreground is None else foreground["cycle_ref"]
        if foreground is not None and foreground["quest_ref"] != quest_ref:
            raise OwnerConflict("research_overview_foreground_binding_invalid")
        cycles: list[dict[str, Any]] = []
        findings: dict[str, list[dict[str, Any]]] = {
            "quest": [], "question": [], "cycle": []
        }
        limited = False
        # Owner order is created_at, cycle_ref; do not use foreground epoch or
        # question-tree order as a cycle number, including revisited questions.
        targets_by_cycle = self._query_cycle_targets(quest_ref)
        stage_sessions_by_cycle = self._query_cycle_stage_sessions(quest_ref)
        for ordinal, cycle in enumerate(
            self._advancement_engine.query_quest_stage_history_display(quest_ref), 1
        ):
            stages: dict[str, list[dict[str, Any]]] = {stage: [] for stage in STAGES}
            requests = {item.request_ref: item for item in cycle.requests}
            committed = {item.request_ref for item in cycle.commits}
            entries = [(requests.get(item.request_ref), item) for item in cycle.commits]
            entries.extend(
                (request, None) for request in cycle.requests
                if request.stage == "bundle" and request.request_ref not in committed
            )
            entries.sort(key=self._history_entry_order)
            for request, commit in entries:
                fact = commit or request
                if fact is None or fact.stage not in STAGES:
                    raise OwnerConflict("research_overview_stage_invalid")
                artifact = self._artifact(quest_ref, cycle, request, commit)
                if artifact is None:
                    continue
                stages[fact.stage].append(artifact)
                limited = limited or artifact["status"] == "unavailable"
                if artifact["stage"] == "reasoning" and artifact["status"] == "accepted":
                    for scope in findings:
                        if scope == "question" and cycle.question_ref != question_ref:
                            continue
                        if scope == "cycle" and cycle.cycle_ref != cycle_ref:
                            continue
                        finding = self._finding(quest_ref, cycle, ordinal, artifact, scope)
                        if finding is not None:
                            findings[scope].append(finding)
            cycles.append({
                "cycle_ref": cycle.cycle_ref,
                "question_ref": cycle.question_ref,
                "ordinal": ordinal,
                "stages": stages,
                "idea": _extract_idea_skeleton(stages["idea"]),
                "plan": _extract_plan_skeleton(stages["plan"]),
                "targets": targets_by_cycle.get(cycle.cycle_ref, []),
                "reasoning": _extract_reasoning_skeleton(stages["reasoning"]),
                "stage_sessions": stage_sessions_by_cycle.get(cycle.cycle_ref, {}),
            })
        current = next((item for item in cycles if item["cycle_ref"] == cycle_ref), None)
        if foreground is not None and (
            current is None or current["question_ref"] != question_ref
        ):
            raise OwnerConflict("research_overview_foreground_binding_invalid")
        # Newest first, retaining every exact finding and its original source.
        for items in findings.values():
            items.reverse()
        payload: dict[str, Any] = {
            "schema_ref": SCHEMA,
            "status": "limited" if limited else "idle" if foreground is None else "ready",
            "quest_ref": quest_ref,
            "question_ref": question_ref,
            "cycle_ref": cycle_ref,
            "cycle_ordinal": None if current is None else current["ordinal"],
            "foreground": foreground,
            "findings": findings,
            "cycles": cycles,
            "reason": {"code": "research_overview_artifact_unavailable"} if limited else None,
        }
        # Equality/ETag-like identity contains only this exact read cut.
        payload["projection_hash"] = canonical_hash(payload)
        return payload

    def _query_cycle_stage_sessions(self, quest_ref: str) -> dict[str, dict[str, str]]:
        """Batch-read latest stage root_session_ref per (cycle_ref, stage) for persistent drilldown."""
        db = getattr(self._research_graph, "_database", None)
        if db is None:
            return {}
        with db.read() as connection:
            tables = {
                str(r[0])
                for r in connection.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name IN ('ar_stage_runs', 'ae_stage_run_requests')"
                    )
                ).all()
            }
            if not {"ar_stage_runs", "ae_stage_run_requests"} <= tables:
                return {}
            rows = connection.execute(
                text(
                    "SELECT r.cycle_ref, r.stage, r.root_session_ref "
                    "FROM ar_stage_runs r "
                    "JOIN ae_stage_run_requests q ON q.request_ref = r.request_ref "
                    "WHERE q.quest_ref = :quest AND r.root_session_ref IS NOT NULL "
                    "ORDER BY r.created_at ASC, r.run_ref ASC"
                ),
                {"quest": quest_ref},
            ).mappings().all()
        by_cycle: dict[str, dict[str, str]] = defaultdict(dict)
        for row in rows:
            stage = str(row["stage"] or "").lower()
            if stage in STAGES and row["root_session_ref"]:
                by_cycle[str(row["cycle_ref"])][stage] = str(row["root_session_ref"])
        return dict(by_cycle)

    def _query_cycle_targets(self, quest_ref: str) -> dict[str, list[dict[str, Any]]]:
        """Batch-project persistent Target cards & exact string metrics across ALL cycles of a Quest.

        Strictly scoped to `quest_ref` (cross-Quest isolated) and reuses
        `target_result_summary.project_target_display_summary` as the single source of truth.
        """
        db = getattr(self._research_graph, "_database", None)
        if db is None:
            return {}
        with db.read() as connection:
            tables = {
                str(r[0])
                for r in connection.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name IN ("
                        "'rg_targets','rg_target_graphs','rg_target_commits','ae_cycles',"
                        "'ar_target_launches','ar_target_root_lifecycles',"
                        "'ar_target_handoff_manifests','ar_target_work_notices'"
                        ")"
                    )
                ).all()
            }
            if not {"rg_targets", "rg_target_graphs", "ae_cycles"} <= tables:
                return {}
            target_rows = connection.execute(
                text(
                    "SELECT t.target_ref, t.target_key, t.ordinal, g.cycle_ref, c.question_ref "
                    "FROM rg_targets t "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                    "WHERE g.quest_ref = :quest AND c.quest_ref = :quest "
                    "ORDER BY c.created_at ASC, t.ordinal ASC, t.target_ref ASC"
                ),
                {"quest": quest_ref},
            ).mappings().all()
            if not target_rows:
                return {}

            commits_by_target: dict[str, dict[str, Any]] = {}
            if "rg_target_commits" in tables:
                for row in connection.execute(
                    text(
                        "SELECT tc.target_ref, tc.commit_ref, tc.target_run_ref "
                        "FROM rg_target_commits tc "
                        "JOIN rg_targets t ON t.target_ref = tc.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE g.quest_ref = :quest"
                    ),
                    {"quest": quest_ref},
                ).mappings().all():
                    commits_by_target[str(row["target_ref"])] = dict(row)

            launches_by_target: dict[str, dict[str, Any]] = {}
            if "ar_target_launches" in tables:
                for row in connection.execute(
                    text(
                        "SELECT target_ref, target_run_ref, root_session_ref, status "
                        "FROM ar_target_launches WHERE quest_ref = :quest "
                        "ORDER BY launch_ref ASC"
                    ),
                    {"quest": quest_ref},
                ).mappings().all():
                    launches_by_target[str(row["target_ref"])] = dict(row)

            lifecycles_by_target: dict[str, dict[str, Any]] = {}
            if "ar_target_root_lifecycles" in tables and "ar_target_launches" in tables:
                for row in connection.execute(
                    text(
                        "SELECT r.target_ref, r.target_run_ref, r.root_session_ref, r.status, r.cancel_reason "
                        "FROM ar_target_root_lifecycles r "
                        "JOIN ar_target_launches l ON l.launch_ref = r.launch_ref "
                        "WHERE l.quest_ref = :quest "
                        "ORDER BY r.created_at ASC, r.lifecycle_ref ASC"
                    ),
                    {"quest": quest_ref},
                ).mappings().all():
                    lifecycles_by_target[str(row["target_ref"])] = dict(row)

            handoffs_by_target: dict[str, dict[str, Any]] = {}
            if "ar_target_handoff_manifests" in tables:
                for row in connection.execute(
                    text(
                        "SELECT hm.target_ref, hm.handoff_json, hm.semantic_barrier_fact_ref "
                        "FROM ar_target_handoff_manifests hm "
                        "JOIN rg_targets t ON t.target_ref = hm.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE g.quest_ref = :quest"
                    ),
                    {"quest": quest_ref},
                ).mappings().all():
                    handoffs_by_target[str(row["target_ref"])] = dict(row)

            by_cycle: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in target_rows:
                target_ref = str(row["target_ref"])
                cycle_ref = str(row["cycle_ref"])
                question_ref = str(row["question_ref"])
                commit_info = commits_by_target.get(target_ref)
                lifecycle_info = lifecycles_by_target.get(target_ref)
                launch_info = launches_by_target.get(target_ref)
                handoff_info = handoffs_by_target.get(target_ref)

                commit_ref = str(commit_info["commit_ref"]) if commit_info and commit_info.get("commit_ref") else None
                target_run_ref = (
                    (str(commit_info["target_run_ref"]) if commit_info and commit_info.get("target_run_ref") else None)
                    or (str(lifecycle_info["target_run_ref"]) if lifecycle_info and lifecycle_info.get("target_run_ref") else None)
                    or (str(launch_info["target_run_ref"]) if launch_info and launch_info.get("target_run_ref") else None)
                )
                root_session_ref = (
                    (str(lifecycle_info["root_session_ref"]) if lifecycle_info and lifecycle_info.get("root_session_ref") else None)
                    or (str(launch_info["root_session_ref"]) if launch_info and launch_info.get("root_session_ref") else None)
                )

                blocker: dict[str, str] | None = None
                if handoff_info is not None and commit_ref is None:
                    term_kind = None
                    term_summary = None
                    try:
                        parsed_ho = json.loads(str(handoff_info.get("handoff_json") or "{}"))
                        term = parsed_ho.get("terminal") if isinstance(parsed_ho, dict) else None
                        if isinstance(term, dict):
                            term_kind = term.get("kind")
                            term_summary = _trim_text(term.get("summary") or term.get("reason"), 200)
                    except (TypeError, ValueError):
                        pass
                    if (
                        handoff_info.get("semantic_barrier_fact_ref")
                        or term_kind in {"semantic_barrier", "SemanticBarrier"}
                        or (isinstance(term, dict) and "route_dispositions" in term)
                    ):
                        blocker = {
                            "code": "semantic_barrier",
                            "summary_zh": term_summary or "遇到科学或数据障碍，需调整方案",
                        }
                    elif (
                        term_kind in {"technical_blocker", "TechnicalBlocker"}
                        or (isinstance(term, dict) and "blocker_ref" in term)
                    ):
                        blocker = {
                            "code": "technical_blocker",
                            "summary_zh": term_summary or "执行遇到局部故障已终止",
                        }
                    elif (
                        term_kind in {"goal_work_disposition", "GoalWorkDisposition", "UnlaunchedTargetCancellation"}
                        or (isinstance(term, dict) and ("goal_work_intent_ref" in term or "barrier_kind" in term))
                    ):
                        blocker = {
                            "code": str(term.get("barrier_kind") or "goal_work_disposition") if isinstance(term, dict) else "goal_work_disposition",
                            "summary_zh": term_summary or "已按研究目标或授权决定取消",
                        }

                lc_status = str(lifecycle_info.get("status") or "").lower() if lifecycle_info else ""
                if commit_ref is not None:
                    status = "committed"
                elif blocker is not None:
                    if blocker["code"] == "semantic_barrier":
                        status = "semantic_barrier"
                    elif blocker["code"] == "technical_blocker":
                        status = "technical_blocker"
                    elif blocker["code"] in {"authorization_declined", "dependency_cancelled", "goal_cancelled", "goal_work_disposition"}:
                        status = "cancelled"
                    else:
                        status = "blocked"
                elif lc_status in {"running", "finalizing"}:
                    status = "running"
                elif lc_status in {"failed", "interrupted"}:
                    status = "failed"
                elif lc_status == "cancelled":
                    status = "cancelled"
                elif lc_status == "completed":
                    status = "completed"
                elif launch_info is not None:
                    status = str(launch_info.get("status") or "pending")
                else:
                    status = "pending"

                display: dict[str, Any] = {}
                if commit_ref is not None:
                    display = project_target_display_summary(
                        self._research_graph,
                        target_ref=target_ref,
                        commit_ref=commit_ref,
                        note_max_chars=480,
                        connection=connection,
                    )

                by_cycle[cycle_ref].append({
                    "target_ref": target_ref,
                    "target_key": str(row["target_key"]),
                    "ordinal": int(row["ordinal"]) if row["ordinal"] is not None else len(by_cycle[cycle_ref]) + 1,
                    "status": status,
                    "commit_ref": commit_ref,
                    "target_run_ref": target_run_ref,
                    "root_session_ref": root_session_ref,
                    "metrics_rows": display.get("metrics_rows", []),
                    "metrics_rows_total": int(display.get("metrics_rows_total", 0)),
                    "metrics_rows_truncated": bool(display.get("metrics_rows_truncated", False)),
                    "research_note_excerpt": display.get("research_note_excerpt"),
                    "notes": display.get("notes"),
                    "summary": display.get("summary"),
                    "blocker": blocker,
                    "drilldown": {
                        "cycle_ref": cycle_ref,
                        "question_ref": question_ref,
                        "target_ref": target_ref,
                        "run_ref": target_run_ref,
                        "session_ref": root_session_ref,
                        "research_note_version_ref": display.get("research_note_version_ref"),
                        "research_note_entry_path": display.get("research_note_entry_path"),
                        "result_asset_version_ref": display.get("result_asset_version_ref"),
                    },
                })
        return dict(by_cycle)

    def _stage_value(self, request: Any, commit: Any) -> dict[str, Any]:
        """Display the accepted text; retain its local identity and custody checks."""
        stage = request.stage
        run = (self._agent_runtime.query_idea_stage_run(request.request_ref) if stage == 'idea'
               else self._agent_runtime.query_plan_stage_run(request.request_ref))
        if run is None or run.execution is None or run.completion is None:
            raise OwnerConflict('research_stage_result_missing')
        if (run.run_ref != commit.run_ref or run.request_ref != request.request_ref
            or run.cycle_ref != request.cycle_ref or run.epoch != request.epoch
            or run.completion.receipt != commit.run_completion_receipt
            or run.completion.outcome_ref != commit.outcome_ref
            or run.completion.decision_receipt != commit.outcome_receipt):
            raise OwnerConflict('research_stage_result_invalid')
        content = (self._research_memory.query_idea_outcome_content(run.execution.submission_ref) if stage == 'idea'
                   else self._research_memory.query_plan_document(run.execution.submission_ref))
        if content is None:
            raise OwnerConflict('research_stage_result_invalid')
        decision = self._research_graph.query_stage_decision_display(request, commit, run.execution, content)
        if (decision is None or decision.decision != 'accepted'
            or decision.receipt != commit.outcome_receipt
            or decision.content_ref != content.content_ref
            or (decision.outcome_ref if stage == 'idea' else decision.formal_plan_ref)
            != commit.outcome_ref):
            raise OwnerConflict('research_stage_result_invalid')
        if stage == 'idea':
            if content.outcome_hash != decision.outcome_hash:
                raise OwnerConflict('research_stage_result_invalid')
            result = {'content_ref': content.content_ref, 'content_hash': content.payload_hash,
                      'outcome_hash': content.outcome_hash, 'outcome': content.outcome,
                      'content_receipt': content.receipt.as_public_dict(),
                      'acceptance_receipt': decision.receipt.as_public_dict()}
        else:
            if content.plan_document_hash != decision.plan_document_hash:
                raise OwnerConflict('research_stage_result_invalid')
            result = {'content_ref': content.content_ref, 'content_hash': content.payload_hash,
                      'plan_document_hash': content.plan_document_hash, 'plan_document': content.plan_document,
                      'content_receipt': content.receipt.as_public_dict(),
                      'acceptance_receipt': decision.receipt.as_public_dict()}
        return {**self._commit_value(commit), 'result': result}

    def _reasoning_stage_value(self, request: Any, commit: Any) -> dict[str, Any]:
        run = self._agent_runtime.query_reasoning_completion_display(request)
        if run is None:
            raise OwnerConflict("research_reasoning_result_missing")
        completion = run["completion"]
        result = self._research_graph.query_reasoning_result_display(run["submission_ref"])
        if (
            result is None
            or run["run_ref"] != commit.run_ref
            or completion.receipt != commit.run_completion_receipt
            or completion.request_ref != request.request_ref
            or completion.outcome_ref != commit.outcome_ref
            or completion.decision_receipt != commit.outcome_receipt
            or any(result[key] != run[key] for key in (
                "run_ref", "attempt_ref", "fence_ref", "submission_ref"))
            or result["request_ref"] != request.request_ref
            or result["cycle_ref"] != request.cycle_ref
            or result["outcome_ref"] != commit.outcome_ref
            or result["receipt"] != commit.outcome_receipt
            or result["scientific_outcome"].get("foreground_epoch") != request.epoch
        ):
            raise OwnerConflict("research_reasoning_result_invalid")
        return {"result": {"content_ref": result["content_ref"],
                           "content_hash": result["payload_hash"],
                           "transition": self._transition_summary(commit.outcome_ref, result.get("transition")),
                           "outcome": {"scientific_outcome": result["scientific_outcome"]}}}

    def _transition_summary(self, outcome_ref: str, transition: Any) -> dict[str, Any] | None:
        if not isinstance(transition, dict):
            return None
        summary: dict[str, Any] = {}
        for key in ("kind", "transition_kind", "research_time_basis", "rationale", "summary", "deliverables"):
            if key in transition and transition[key] is not None:
                summary[key] = transition[key]
        candidate = transition.get("candidate_completion")
        if isinstance(candidate, dict):
            for key in ("deliverables", "research_time_basis", "rationale", "summary"):
                if key in candidate and candidate[key] is not None and key not in summary:
                    summary[key] = candidate[key]
        db = getattr(self._research_graph, "_database", None)
        if db is not None:
            with db.read() as connection:
                ctx = connection.execute(
                    text(
                        "SELECT context_ref, decision, decided_at FROM hc_quest_completion_contexts "
                        "WHERE json_extract(source_json, '$.scientific_outcome_ref')=:ref ORDER BY decided_at DESC LIMIT 1"
                    ),
                    {"ref": outcome_ref},
                ).first()
                if ctx is not None and ctx.decision is not None:
                    reason = None
                    feed_rows = connection.execute(
                        text(
                            "SELECT payload_json FROM durable_feed "
                            "WHERE event_type='human_collaboration.quest_completion_decided' ORDER BY revision DESC LIMIT 20"
                        )
                    ).all()
                    for fr in feed_rows:
                        try:
                            payload = json.loads(fr.payload_json)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(payload, dict) and payload.get("context_ref") == ctx.context_ref:
                            if isinstance(payload.get("reason"), str):
                                reason = payload["reason"]
                            break
                    summary["human_decision"] = {
                        "decision": ctx.decision,
                        "decided_at": ctx.decided_at,
                        **({"reason": reason} if reason is not None else {}),
                    }
        return summary or None

    def _bundle_stage_value(self, request: Any, commit: Any) -> dict[str, Any] | None:
        report = self._agent_runtime.query_bundle_report_display(request)
        if report is None:
            if commit is not None:
                raise OwnerConflict("research_bundle_result_invalid")
            return None
        if commit is not None:
            completion = report["completion"]
            if (
                commit.run_ref != report["run_ref"]
                or commit.outcome_ref != report["report_ref"]
                or commit.outcome_kind != "bundle_report"
                or commit.outcome_receipt != report["receipt"]
                or completion is None
                or commit.run_completion_receipt != completion.receipt
                or completion.request_ref != request.request_ref
            ):
                raise OwnerConflict("research_bundle_result_invalid")
        return {"report": report}

    def _artifact(self, quest_ref: str, cycle: Any, request: Any, commit: Any) -> dict[str, Any] | None:
        fact = commit or request
        source = {
            "commit_ref": None if commit is None else commit.commit_ref,
            "request_ref": fact.request_ref,
            "run_ref": None if commit is None else commit.run_ref,
            "outcome_ref": None if commit is None else commit.outcome_ref,
            "content_ref": None,
            "content_hash": None,
        }
        artifact: dict[str, Any] = {
            "stage": fact.stage, "epoch": fact.epoch,
            "status": "unavailable", "source": source, "content": None, "reason": None,
        }
        try:
            if fact.cycle_ref != cycle.cycle_ref or (
                request is not None and (
                    request.cycle_ref != cycle.cycle_ref
                    or request.accepted_question.quest_ref != quest_ref
                    or request.accepted_question.question_ref != cycle.question_ref
                    or (commit is not None and (
                        commit.request_ref != request.request_ref
                        or commit.stage != request.stage or commit.epoch != request.epoch
                    ))
                )
            ):
                raise OwnerConflict("research_overview_artifact_binding_invalid")
            if commit is not None and commit.disposition != "completed":
                artifact["status"] = commit.disposition
                artifact["source"]["basis_ref"] = commit.basis_ref
                if commit.stage == "bundle" and commit.outcome_kind == "bundle_skip":
                    accepted = None if request is None else request.accepted_formal_plan
                    if (
                        accepted is None or commit.disposition != "skipped"
                        or accepted.formal_plan_ref != commit.outcome_ref
                        or accepted.formal_plan_receipt != commit.outcome_receipt
                        or not isinstance(commit.closure, dict)
                        or commit.closure.get("formal_plan_ref") != accepted.formal_plan_ref
                        or accepted.plan_document.get("work_briefs") != []
                        or accepted.plan_document.get("bundle_disposition") != "no_new_work_required"
                    ):
                        raise OwnerConflict("research_overview_bundle_skip_binding_invalid")
                    # Link to the exact accepted Plan artifact already exposed
                    # by this reader. A skip supplies no scientific conclusion.
                    artifact["source"]["formal_plan_ref"] = accepted.formal_plan_ref
                return artifact
            if request is None:
                raise OwnerConflict("research_overview_stage_request_missing")
            if fact.stage == "bundle":
                value = self._bundle_stage_value(request, commit)
                if value is None or value.get("report") is None:
                    return None
                report = value["report"]
                content = report["report"]
                source.update({
                    "run_ref": report["run_ref"],
                    "outcome_ref": report["report_ref"],
                    "content_ref": report["report_ref"],
                    "content_hash": report["report_hash"],
                })
                artifact["status"] = "report_accepted" if commit is None else "accepted"
            else:
                value = (
                    self._reasoning_stage_value(request, commit)
                    if fact.stage == "reasoning" else self._stage_value(request, commit)
                )
                result = value["result"]
                source.update({"content_ref": result["content_ref"], "content_hash": result["content_hash"]})
                if fact.stage == "plan":
                    content = result["plan_document"]
                elif fact.stage == "reasoning":
                    content = result["outcome"]["scientific_outcome"]
                    if result.get("transition") is not None:
                        artifact["transition"] = result["transition"]
                else:
                    content = result["outcome"]
                if content.get("question_ref") != cycle.question_ref:
                    raise OwnerConflict("research_overview_content_binding_invalid")
                if fact.stage == "reasoning" and (
                    content.get("cycle_ref") != cycle.cycle_ref
                    or content.get("quest_ref") != quest_ref
                    or content.get("outcome_ref") != commit.outcome_ref
                ):
                    raise OwnerConflict("research_overview_content_binding_invalid")
                artifact["status"] = "accepted"
            artifact["content"] = content
            return artifact
        except (OwnerConflict, KeyError, TypeError, AttributeError) as error:
            artifact["status"] = "unavailable"
            artifact["content"] = None
            artifact["reason"] = {"code": (
                error.code if isinstance(error, OwnerConflict)
                else "research_overview_artifact_shape_invalid"
            )}
            return artifact

    @staticmethod
    def _finding(quest_ref: str, cycle: Any, ordinal: int, artifact: dict[str, Any], scope: str) -> dict[str, Any] | None:
        content = artifact["content"]
        synthesis = content.get("research_synthesis")
        section_name, field, identity_name, identity = {
            "quest": ("quest", "impact", "quest_ref", quest_ref),
            "question": ("current_question", "progress", "question_ref", cycle.question_ref),
            "cycle": ("cycle", "impact", "cycle_ref", cycle.cycle_ref),
        }[scope]
        section = synthesis.get(section_name) if isinstance(synthesis, dict) else None
        text_field = "claim"
        text = content.get("claim")
        if isinstance(section, dict):
            if section.get(identity_name) != identity:
                return None
            if isinstance(section.get(field), str) and section[field].strip():
                text = section[field]
                text_field = f"research_synthesis.{section_name}.{field}"
        if not isinstance(text, str) or not text.strip():
            return None
        return {
            "text": text, "text_field": text_field,
            "disposition": content["disposition"],
            "quest_ref": quest_ref, "question_ref": cycle.question_ref,
            "cycle_ref": cycle.cycle_ref, "cycle_ordinal": ordinal,
            "stage": "reasoning", "epoch": artifact["epoch"],
            "source": dict(artifact["source"]),
        }
