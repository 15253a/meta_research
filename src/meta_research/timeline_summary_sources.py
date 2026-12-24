"""Verified, read-only inputs for the timeline's separate summarizing agent.

Research facts come from Owner history, never from the bounded conversation
index. Public root messages are optional observations, not accepted results.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from types import SimpleNamespace

from sqlalchemy import text

from meta_research.cycle_position import validate_cycle_position
from meta_research.errors import InvariantViolation
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.recorder_sources import READ_SOURCE
from meta_research.research_notes import manifest_research_notes, read_note_body
from meta_research.research_overview import ResearchOverviewReader, STAGES
from meta_research.root_session_observations import RootSessionObservations
from meta_research.runtime_status import RuntimeStatusReader, project_worker_health
from meta_research.target_outcome_card import project_target_outcome_card
from meta_research.work_materials import scope_material_alias_map


_PUBLIC_BYTES = 65536
_TRANSITION_KIND_LABELS: dict[str, str] = {
    "next_cycle": "建议进入下一轮",
    "complete_quest": "建议结题确认",
    "replan_required": "需要调整方案",
}


def _sqlite_tables(db) -> set[str]:
    return {
        str(row[0])
        for row in db.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).all()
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


def _logical_material_name(selection: dict) -> str | None:
    rel = selection.get("relative_path")
    if isinstance(rel, str) and rel.strip():
        return rel.strip()
    name = selection.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    raw = selection.get("absolute_path")
    if isinstance(raw, str) and raw.strip():
        cleaned = raw.strip().rstrip("/\\")
        if cleaned:
            return cleaned.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return None


def _strip_target_prefix(work_ref: str) -> str:
    if work_ref.startswith("target:"):
        return work_ref[len("target:") :]
    return work_ref


def _recorder_reader(node_key: str, source_ref: str) -> dict[str, object]:
    return {
        "operation_id": READ_SOURCE,
        "arguments": {"node_key": node_key, "source_ref": source_ref},
    }


def _strip_non_recorder_readers(value):
    """Recursively strip any ReaderRef whose operation_id != recorder_sources.read."""
    if isinstance(value, dict):
        cleaned = {}
        for k, v in value.items():
            if isinstance(v, dict) and isinstance(v.get("operation_id"), str) and v["operation_id"] != READ_SOURCE:
                continue
            cleaned[k] = _strip_non_recorder_readers(v)
        return cleaned
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("operation_id"), str) and item["operation_id"] != READ_SOURCE:
                continue
            out.append(_strip_non_recorder_readers(item))
        return out
    return value


def _sanitize_recorder_card(
    card: dict,
    *,
    node_key: str,
    allowed_source_refs: set[str],
    target_source_ref: str | None = None,
    handoff_source_ref: str | None = None,
    commit_source_ref: str | None = None,
) -> dict:
    """Lock card to frozen status (no post-scan commit_ref) & isolate all ReaderRefs to recorder_sources.read."""
    out = dict(card)
    if out.get("status") != "committed":
        out.pop("commit_ref", None)
    if target_source_ref and target_source_ref in allowed_source_refs:
        out["detail_reader"] = _recorder_reader(node_key, target_source_ref)
    else:
        out.pop("detail_reader", None)
    if isinstance(out.get("barrier"), dict):
        barrier = dict(out["barrier"])
        if handoff_source_ref and handoff_source_ref in allowed_source_refs:
            barrier["handoff_reader"] = _recorder_reader(node_key, handoff_source_ref)
        else:
            barrier.pop("handoff_reader", None)
        out["barrier"] = barrier
    if isinstance(out.get("research_notes"), list):
        notes = []
        for note in out["research_notes"]:
            if not isinstance(note, dict):
                continue
            item = dict(note)
            if commit_source_ref and commit_source_ref in allowed_source_refs:
                item["reader"] = _recorder_reader(node_key, commit_source_ref)
            else:
                item.pop("reader", None)
            notes.append(item)
        out["research_notes"] = notes
    return _strip_non_recorder_readers(out)


def _classify_handoff_terminal(term: object, semantic_barrier_fact_ref: object = None) -> str:
    if semantic_barrier_fact_ref is not None:
        return "semantic_barrier"
    if not isinstance(term, dict):
        return "unknown"
    raw_kind = str(term.get("kind") or term.get("status") or "").strip().lower()
    if raw_kind in {"semanticbarrier", "semantic_barrier"} or "route_dispositions" in term:
        return "semantic_barrier"
    if raw_kind in {"technicalblocker", "technical_blocker"} or "blocker_ref" in term:
        return "technical_blocker"
    if raw_kind in {"goalworkdisposition", "goal_work_disposition", "goal_cancelled"} or "goal_work_intent_ref" in term:
        return "goal_disposition"
    if (
        raw_kind in {"unlaunchedtargetcancellation", "unlaunched_target_cancellation", "cancelled"}
        or "barrier_kind" in term
    ):
        return "cancelled"
    if raw_kind in {"acceptedmeasurementclosure", "accepted_measurement_closure", "committed", "target_commit"} or "target_commit_ref" in term:
        return "committed"
    return "unknown"


def _extract_frozen_idea_facts(artifact: dict | None, *, reader: dict | None = None) -> dict | None:
    if not isinstance(artifact, dict) or artifact.get("status") != "accepted":
        return None
    content = artifact.get("content")
    if not isinstance(content, dict):
        return None
    candidates = []
    raw_candidates = [item for item in (content.get("candidates") or []) if isinstance(item, dict)] if isinstance(content.get("candidates"), list) else []
    for idx, item in enumerate(raw_candidates[:12], start=1):
        key = str(item.get("key") or f"C{idx}")
        candidates.append({
            "key": key,
            "direction": _trim_text(item.get("direction"), 160) or key,
            "rationale": _trim_text(item.get("rationale"), 240),
            "unknowns": _trim_text(item.get("unknowns"), 240) or "",
        })
    no_viable = None
    raw_nv = content.get("no_viable")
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
    out: dict = {
        "kind": content.get("kind"),
        "candidates": candidates,
        "recommendation": _trim_text(content.get("recommendation"), 260),
        "no_viable": no_viable,
    }
    if len(raw_candidates) > len(candidates):
        out["candidates_total"] = len(raw_candidates)
        out["candidates_truncated"] = True
        if reader is not None:
            out["detail_reader"] = reader
    return out


def _extract_frozen_plan_facts(artifact: dict | None, *, reader: dict | None = None) -> dict | None:
    """Project 3-block PlanDocument (`rationale`, `obligations`, `work_briefs`, `bundle_disposition`)."""
    if not isinstance(artifact, dict) or artifact.get("status") != "accepted":
        return None
    content = artifact.get("content")
    if not isinstance(content, dict):
        return None
    raw_obligations = (
        [item for item in content.get("obligations") if isinstance(item, dict)]
        if isinstance(content.get("obligations"), list)
        else []
    )
    obligations = []
    for item in raw_obligations[:64]:
        ob = {
            "key": str(item.get("key") or ""),
            "statement": _trim_text(item.get("statement"), 200) or "",
            "status": item.get("status"),
        }
        gap_reason = _trim_text(item.get("gap_reason"), 160)
        if gap_reason is not None:
            ob["gap_reason"] = gap_reason
        obligations.append(ob)
    raw_briefs = (
        [item for item in content.get("work_briefs") if isinstance(item, dict)]
        if isinstance(content.get("work_briefs"), list)
        else []
    )
    briefs = []
    for idx, item in enumerate(raw_briefs[:64], start=1):
        brief_key = str(item.get("key") or f"W{idx}")
        brief_entry = {
            "key": brief_key,
            "goal": _trim_text(item.get("goal"), 240) or brief_key,
            "obligation_keys": [str(k) for k in (item.get("obligation_keys") or [])[:8] if isinstance(k, str)],
        }
        design = _trim_text(item.get("design_and_constraints"), 200)
        if design is not None:
            brief_entry["design_and_constraints"] = design
        idea_refs = [str(r) for r in (item.get("idea_refs") or [])[:8] if isinstance(r, str)]
        if idea_refs:
            brief_entry["idea_refs"] = idea_refs
        briefs.append(brief_entry)
    disp = content.get("bundle_disposition")
    out: dict = {
        "rationale": _trim_text(content.get("rationale"), 260),
        "obligations": obligations,
        "work_briefs": briefs,
        "bundle_disposition": str(disp) if isinstance(disp, str) and disp else None,
    }
    truncated = False
    if len(raw_obligations) > len(obligations):
        out["obligations_total"] = len(raw_obligations)
        out["obligations_truncated"] = True
        truncated = True
    if len(raw_briefs) > len(briefs):
        out["work_briefs_total"] = len(raw_briefs)
        out["work_briefs_truncated"] = True
        truncated = True
    if truncated and reader is not None:
        out["detail_reader"] = reader
    return out


def _extract_frozen_bundle_facts(artifact: dict | None, *, reader: dict | None = None) -> dict | None:
    """Project BundleReport (`brief_reports`, `notes`, `escalation` {kind, reason, details}).

    NEVER treats `escalation != null` as a failure.
    """
    if not isinstance(artifact, dict):
        return None
    status = artifact.get("status")
    if status == "skipped":
        src = artifact.get("source") if isinstance(artifact.get("source"), dict) else {}
        return {
            "status": "skipped",
            "formal_plan_ref": src.get("formal_plan_ref"),
        }
    if status not in {"accepted", "report_accepted"}:
        return None
    content = artifact.get("content")
    if not isinstance(content, dict):
        return None
    raw_reports = (
        [item for item in content.get("brief_reports") if isinstance(item, dict)]
        if isinstance(content.get("brief_reports"), list)
        else []
    )
    brief_reports = [
        {
            "brief_key": str(item.get("brief_key") or ""),
            "execution": str(item.get("execution") or ""),
            "note": _trim_text(item.get("note"), 240) or "",
        }
        for item in raw_reports[:64]
    ]
    escalation = None
    raw_esc = content.get("escalation")
    if isinstance(raw_esc, dict):
        escalation = {
            "kind": str(raw_esc.get("kind") or ""),
            "reason": _trim_text(raw_esc.get("reason"), 320) or "",
            "details": _trim_text(raw_esc.get("details"), 400) or "",
        }
    out: dict = {
        "disposition": content.get("disposition"),
        "formal_plan_ref": content.get("formal_plan_ref"),
        "brief_reports": brief_reports,
        "notes": _trim_text(content.get("notes"), 600) or "",
        "escalation": escalation,
    }
    if len(raw_reports) > len(brief_reports):
        out["brief_reports_total"] = len(raw_reports)
        out["brief_reports_truncated"] = True
        if reader is not None:
            out["detail_reader"] = reader
    return out


def _extract_frozen_reasoning_facts(artifact: dict | None, *, reader: dict | None = None) -> dict | None:
    """Project 6-field ScientificOutcome (`essence`, `key_findings`, `cruxes`, `big_picture`, `reframing`, `question_impacts`)."""
    if not isinstance(artifact, dict) or artifact.get("status") != "accepted":
        return None
    content = artifact.get("content")
    if not isinstance(content, dict):
        return None
    raw_kf = [item for item in content.get("key_findings") if isinstance(item, dict)] if isinstance(content.get("key_findings"), list) else []
    key_findings = [
        {
            "statement": _trim_text(item.get("statement"), 240) or "",
            "evidence_refs": [str(r) for r in (item.get("evidence_refs") or [])[:6] if isinstance(r, str)],
        }
        for item in raw_kf[:8]
    ]
    raw_cruxes = [item for item in content.get("cruxes") if isinstance(item, dict)] if isinstance(content.get("cruxes"), list) else []
    cruxes = [
        {
            "problem": _trim_text(item.get("problem"), 200) or "",
            "why_critical": _trim_text(item.get("why_critical"), 200) or "",
        }
        for item in raw_cruxes[:5]
    ]
    raw_impacts = [item for item in content.get("question_impacts") if isinstance(item, dict)] if isinstance(content.get("question_impacts"), list) else []
    question_impacts = [
        {
            "question_ref": str(item.get("question_ref") or ""),
            "statement": _trim_text(item.get("statement"), 200) or "",
        }
        for item in raw_impacts[:6]
    ]
    transition = artifact.get("transition") if isinstance(artifact.get("transition"), dict) else {}
    t_kind = transition.get("transition_kind") or transition.get("kind")
    t_kind_str = str(t_kind) if isinstance(t_kind, str) and t_kind else None
    out: dict = {
        "essence": _trim_text(content.get("essence"), 360),
        "big_picture": _trim_text(content.get("big_picture"), 360),
        "reframing": _trim_text(content.get("reframing"), 320),
        "key_findings": key_findings,
        "key_findings_count": len(raw_kf),
        "cruxes": cruxes,
        "cruxes_count": len(raw_cruxes),
        "question_impacts": question_impacts,
        "transition_kind": t_kind_str,
        "transition_label": _TRANSITION_KIND_LABELS.get(t_kind_str, t_kind_str) if t_kind_str else None,
    }
    truncated = False
    if len(raw_kf) > len(key_findings):
        out["key_findings_truncated"] = True
        truncated = True
    if len(raw_cruxes) > len(cruxes):
        out["cruxes_truncated"] = True
        truncated = True
    if len(raw_impacts) > len(question_impacts):
        out["question_impacts_total"] = len(raw_impacts)
        out["question_impacts_truncated"] = True
        truncated = True
    if truncated and reader is not None:
        out["detail_reader"] = reader
    return out


def _compact_target_cut(target_ref: str, sources: list[dict]) -> dict:
    """Extract minimal frozen target cut descriptor for parent bundle/cycle/reasoning nodes."""
    cut: dict = {"target_ref": target_ref, "live_status": "pending"}
    for s in sources:
        b = s.get("binding") or {}
        kind = b.get("kind")
        if kind == "target" and isinstance(b.get("_live_status"), str):
            cut["live_status"] = b["_live_status"]
        elif kind == "result":
            cut["commit_ref"] = s["ref"]
            cut["manifest_ref"] = b.get("manifest_ref")
            cut["result_hash"] = b.get("result_hash")
        elif kind in {"barrier", "goal_disposition", "cancelled"}:
            cut["terminal_source_kind"] = kind
            cut["terminal_source_ref"] = s["ref"]
            for field in (
                "handoff_manifest_ref",
                "handoff_hash",
                "intent_ref",
                "decision_kind",
                "decision_hash",
                "auth_request_ref",
                "barrier_kind",
                "barrier_reason",
                "lifecycle_ref",
                "lifecycle_status",
                "terminal_status",
            ):
                if b.get(field) is not None:
                    cut[field] = b[field]
        elif kind == "session" and b.get("status") is None and cut["live_status"] == "pending":
            cut["live_status"] = "running"
    return cut


def _quests_for_material_submission_row(db, rec, tables: set[str]) -> set[str]:
    quests: set[str] = set()
    if rec is None:
        return quests
    try:
        recv = json.loads(rec.receiver_json) if rec.receiver_json else {}
    except (TypeError, ValueError):
        recv = {}
    if isinstance(recv, dict):
        q = recv.get("quest_ref")
        if isinstance(q, str) and q:
            quests.add(q)
        roots = recv.get("roots")
        if isinstance(roots, list):
            for root in roots:
                if not isinstance(root, dict):
                    continue
                rq = root.get("quest_ref")
                if isinstance(rq, str) and rq:
                    quests.add(rq)
                init_id = root.get("initialization_id")
                if isinstance(init_id, str) and init_id and "rg_quests" in tables:
                    q_row = db.execute(
                        text("SELECT quest_ref FROM rg_quests WHERE initialization_id=:init"),
                        {"init": init_id},
                    ).scalar_one_or_none()
                    if isinstance(q_row, str) and q_row:
                        quests.add(q_row)
                work_ref = root.get("work_ref")
                if (
                    isinstance(work_ref, str)
                    and work_ref
                    and {"ar_deepfetch_runs", "hc_deepfetch_requests", "rg_quests"} <= tables
                ):
                    q_row = db.execute(
                        text(
                            "SELECT q.quest_ref FROM ar_deepfetch_runs dr "
                            "JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref "
                            "JOIN rg_quests q ON q.initialization_id=d.initialization_id "
                            "WHERE dr.run_ref=:wref"
                        ),
                        {"wref": work_ref},
                    ).scalar_one_or_none()
                    if isinstance(q_row, str) and q_row:
                        quests.add(q_row)
    anchor_kind = getattr(rec, "anchor_kind", None)
    anchor_ref = getattr(rec, "anchor_ref", None)
    if isinstance(anchor_ref, str) and anchor_ref:
        if anchor_kind == "quest":
            quests.add(anchor_ref)
        elif anchor_kind == "creation" and "rg_quests" in tables:
            q_row = db.execute(
                text("SELECT quest_ref FROM rg_quests WHERE initialization_id=:init"),
                {"init": anchor_ref},
            ).scalar_one_or_none()
            if isinstance(q_row, str) and q_row:
                quests.add(q_row)
        elif anchor_kind == "manual" and "hc_manual_question_creations" in tables:
            q_row = db.execute(
                text("SELECT quest_ref FROM hc_manual_question_creations WHERE context_ref=:ref"),
                {"ref": anchor_ref},
            ).scalar_one_or_none()
            if isinstance(q_row, str) and q_row:
                quests.add(q_row)
        elif anchor_kind == "guidance" and "hc_soft_constraints" in tables:
            c_row = db.execute(
                text("SELECT scope_ref, guidance_json FROM hc_soft_constraints WHERE constraint_ref=:ref"),
                {"ref": anchor_ref},
            ).first()
            if c_row is not None:
                sref = str(c_row.scope_ref or "")
                if sref.startswith("quest:"):
                    quests.add(sref[len("quest:") :])
                elif sref:
                    quests.add(sref)
                try:
                    gobj = json.loads(c_row.guidance_json)
                except (TypeError, ValueError):
                    gobj = {}
                scope = gobj.get("semantic_scope") if isinstance(gobj, dict) else None
                if isinstance(scope, dict) and isinstance(scope.get("quest_ref"), str) and scope["quest_ref"]:
                    quests.add(scope["quest_ref"])
    return quests


def _public_messages(page: dict) -> list[dict]:
    """Extract only complete public messages of the transport-verified root.

    Tail reads discard their first partial record and any unfinished last line.
    Explicit actor conflicts, children, tools and analysis never enter inputs.
    """
    root = page.get("root_native_session_ref")
    if not isinstance(root, str) or not root or page.get("exact") is False:
        return []
    raw = page.get("text", "")
    if not isinstance(raw, str):
        return []
    lines = raw.splitlines(keepends=True)
    if page.get("offset", 0) > 0:
        lines = lines[1:]
    messages = {}
    for line in lines:
        if not line.endswith(("\n", "\r")):
            continue
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "thread.started" and event.get("thread_id") != root:
            return []
        item = event.get("item")
        if event.get("type") != "item.completed" or not isinstance(item, dict) or item.get("type") != "agent_message":
            continue
        actors = {
            value
            for value in (
                event.get("thread_id"),
                event.get("sender_thread_id"),
                item.get("thread_id"),
                item.get("sender_thread_id"),
            )
            if value is not None
        }
        if actors - {root}:
            continue
        if any(
            value.get("parent_thread_id") not in (None, "")
            or value.get("channel") in {"analysis", "reasoning"}
            or value.get("visibility") == "hidden"
            for value in (event, item)
        ):
            continue
        body = item.get("text", item.get("content"))
        if not isinstance(body, str) or not body.strip():
            continue
        digest = canonical_hash(body)
        key = item.get("id") if isinstance(item.get("id"), str) else digest
        messages.pop(key, None)
        messages[key] = {"text": body, "content_hash": digest, "native_session_ref": root}
    return list(messages.values())[-2:]


def _source(ref, label, kind, **facts):
    return {"ref": ref, "label": label, "binding": {"kind": kind, **facts}}


def _node(key, kind, quest, question, sources, children=(), *, gaps=(), **position):
    node = {
        "node_key": key,
        "kind": kind,
        "quest_ref": quest,
        "question_ref": question,
        **position,
        "sources": list(sources),
    }
    if gaps:
        node["source_gaps"] = list(gaps)
    formal_revisions = [
        (
            s["ref"],
            {
                k: v
                for k, v in s["binding"].items()
                if k not in {"start", "end"} and not str(k).startswith("_")
            },
        )
        for s in sources
        if s["binding"].get("kind") not in {"public", "session", "gap"}
    ]
    all_revisions = [
        (
            s["ref"],
            {
                k: v
                for k, v in s["binding"].items()
                if k not in {"start", "end"} and not str(k).startswith("_")
            },
        )
        for s in sources
    ]
    child_formal_hashes = [child["_formal_hash"] for child in children]
    formal_hash = canonical_hash([key, position, formal_revisions, child_formal_hashes])
    node["_formal_hash"] = formal_hash
    if kind in {"cycle", "question"}:
        node["source_hash"] = formal_hash
    else:
        node["source_hash"] = canonical_hash([key, position, all_revisions, child_formal_hashes])
    return node


def _strip_internal(nodes: list[dict]) -> list[dict]:
    for node in nodes:
        node.pop("_formal_hash", None)
    return nodes


class TimelineSummarySourceReader:
    def __init__(self, runtime, *, health_provider=None):
        self.runtime = runtime
        self._health_provider = health_provider
        self.database = runtime._database
        self.owners = runtime.owners
        self.overview = ResearchOverviewReader(
            self.owners.research_graph,
            self.owners.advancement_engine,
            self.owners.research_memory,
            self.owners.agent_runtime,
        )
        self.observations = RootSessionObservations(runtime)

    def quest_refs(self) -> list[str]:
        with self.database.read_snapshot() as connection:
            return list(
                connection.execute(text("SELECT quest_ref FROM rg_quests ORDER BY accepted_at, quest_ref")).scalars()
            )

    def is_quest_active(self, quest_ref: str) -> bool:
        foreground = self.owners.advancement_engine.query_foreground(quest_ref)
        if foreground is None or foreground.get("quest_ref") != quest_ref:
            return False
        if foreground.get("status") in {"paused", "suspended", "completed", "closed"}:
            return False
        if foreground.get("grant_status") == "suspended":
            return False
        return True

    def milestone_quests_since(self, last_revision: int | None) -> tuple[int, set[str]]:
        milestone_events = {
            "advancement_engine.stage_committed",
            "advancement_engine.bundle_report_disposition_recorded",
            "advancement_engine.reasoning_successor_activated",
            "research_graph.target_root_committed",
            "agent_runtime.target_root_lifecycle_completed",
            "agent_runtime.target_root_semantic_barrier_published",
            "agent_runtime.target_root_failed",
            "agent_runtime.target_root_cancelled",
            "research_graph.quest_goal_evolved",
            "human_collaboration.guidance_submitted",
            "human_collaboration.work_materials_submitted",
            "human_collaboration.work_material_visibility_updated",
            "human_collaboration.quest_completion_decided",
            "research_graph.quest_completion_accepted",
            "advancement_engine.quest_ended",
            "advancement_engine.foreground_control_completed",
            "agent_runtime.human_request_task_resumed",
            "agent_runtime.paused_bundle_checkpoint_resumed",
        }
        with self.database.read_snapshot() as db:
            tables = _sqlite_tables(db)
            max_rev = int(db.execute(text("SELECT COALESCE(MAX(revision), 0) FROM durable_feed")).scalar_one())
            if last_revision is None:
                return max_rev, set()
            rows = db.execute(
                text(
                    "SELECT revision, event_type, payload_json FROM durable_feed "
                    "WHERE revision > :rev ORDER BY revision"
                ),
                {"rev": last_revision},
            ).all()
            quests: set[str] = set()
            for row in rows:
                if row.event_type not in milestone_events:
                    continue
                try:
                    payload = json.loads(row.payload_json)
                except (TypeError, ValueError):
                    continue
                if not isinstance(payload, dict):
                    continue
                if isinstance(payload.get("quest_ref"), str) and payload["quest_ref"]:
                    quests.add(payload["quest_ref"])
                elif isinstance(payload.get("cycle_ref"), str) and payload["cycle_ref"]:
                    q = db.execute(
                        text("SELECT quest_ref FROM ae_cycles WHERE cycle_ref=:ref"),
                        {"ref": payload["cycle_ref"]},
                    ).scalar_one_or_none()
                    if isinstance(q, str) and q:
                        quests.add(q)
                elif isinstance(payload.get("target_ref"), str) and payload["target_ref"]:
                    q = db.execute(
                        text(
                            "SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g "
                            "ON g.graph_ref=t.graph_ref WHERE t.target_ref=:ref"
                        ),
                        {"ref": payload["target_ref"]},
                    ).scalar_one_or_none()
                    if isinstance(q, str) and q:
                        quests.add(q)
                elif isinstance(payload.get("context_ref"), str) and payload["context_ref"]:
                    q = db.execute(
                        text("SELECT quest_ref FROM hc_quest_completion_contexts WHERE context_ref=:ref"),
                        {"ref": payload["context_ref"]},
                    ).scalar_one_or_none()
                    if isinstance(q, str) and q:
                        quests.add(q)
                elif isinstance(payload.get("reference_ref"), str) and payload["reference_ref"]:
                    if {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
                        rec = db.execute(
                            text(
                                "SELECT s.receiver_json, s.anchor_kind, s.anchor_ref "
                                "FROM hc_work_material_references r "
                                "JOIN hc_work_material_submissions s USING (submission_ref) "
                                "WHERE r.reference_ref=:ref"
                            ),
                            {"ref": payload["reference_ref"]},
                        ).first()
                        quests.update(_quests_for_material_submission_row(db, rec, tables))
                elif isinstance(payload.get("submission_ref"), str) and payload["submission_ref"]:
                    if "hc_work_material_submissions" in tables:
                        rec = db.execute(
                            text(
                                "SELECT receiver_json, anchor_kind, anchor_ref "
                                "FROM hc_work_material_submissions WHERE submission_ref=:ref"
                            ),
                            {"ref": payload["submission_ref"]},
                        ).first()
                        quests.update(_quests_for_material_submission_row(db, rec, tables))
                elif isinstance(payload.get("anchor_ref"), str) and payload["anchor_ref"]:
                    if payload.get("anchor_kind") == "quest":
                        quests.add(payload["anchor_ref"])
                    elif payload["anchor_ref"].startswith("quest:"):
                        quests.add(payload["anchor_ref"][len("quest:") :])
            return max_rev, quests

    def read(self, quest_ref: str) -> list[dict]:
        """Locate the cut from immutable Owner identities and revisions. No RM body reads."""
        if not isinstance(quest_ref, str) or not quest_ref or len(quest_ref) > 256:
            raise OwnerConflict("timeline_summary_quest_invalid")
        with self.database.read_snapshot() as db:
            if (
                db.execute(text("SELECT 1 FROM rg_quests WHERE quest_ref=:quest"), {"quest": quest_ref}).first()
                is None
            ):
                raise OwnerConflict("timeline_summary_quest_not_found")
            tables = _sqlite_tables(db)
            cycles = _rows(
                db,
                "SELECT cycle_ref,question_ref,cycle_position_json FROM ae_cycles "
                "WHERE quest_ref=:quest ORDER BY created_at,cycle_ref",
                quest_ref,
            )
            foreground = self.owners.advancement_engine.query_foreground(quest_ref)
            if foreground and (
                foreground["quest_ref"] != quest_ref
                or not any(
                    (c["cycle_ref"], c["question_ref"]) == (foreground["cycle_ref"], foreground["question_ref"])
                    for c in cycles
                )
            ):
                raise OwnerConflict("timeline_summary_foreground_binding_invalid")
            artifacts, reassessment_cycles = _artifact_bindings(db, quest_ref, foreground)
            targets = _target_bindings(db, quest_ref, tables=tables)
            progress, gaps = self._progress(quest_ref, foreground) if foreground else ({}, {})
            question_sources = _question_bindings(db, quest_ref)
            goal_revisions = _goal_revision_bindings(db, quest_ref)
            human_guidances = _human_guidance_bindings(db, quest_ref, tables=tables)
            completion_decisions = _completion_decision_bindings(db, quest_ref)

            def _latest_artifact_binding(cycle_ref: str, stage_name: str) -> dict | None:
                stage_refs = artifacts[cycle_ref, stage_name]
                if not stage_refs:
                    return None
                return dict(stage_refs[-1]["binding"])

            grouped = defaultdict(list)
            question_reasoning_cuts: dict[str, list[dict]] = defaultdict(list)
            for ordinal, cycle in enumerate(cycles, 1):
                c, q = cycle["cycle_ref"], cycle["question_ref"]
                position = None
                if cycle["cycle_position_json"] is not None:
                    try:
                        position = json.loads(cycle["cycle_position_json"])
                        validate_cycle_position(position, cycle_ref=c)
                    except (ValueError, TypeError) as error:
                        raise OwnerConflict("timeline_summary_cycle_position_invalid") from error
                target_nodes = []
                target_cuts = []
                for target, sources in targets[c]:
                    full_target_sources = [*sources, *progress.get(("target", target), [])]
                    target_cuts.append(_compact_target_cut(target, full_target_sources))
                    target_nodes.append(
                        _node(
                            f"target:{c}:{target}",
                            "target",
                            quest_ref,
                            q,
                            full_target_sources,
                            gaps=gaps.get(("target", target), ()),
                            cycle_ref=c,
                            stage="bundle",
                            target_ref=target,
                        )
                    )
                latest_idea = _latest_artifact_binding(c, "idea")
                latest_plan = _latest_artifact_binding(c, "plan")
                latest_bundle = _latest_artifact_binding(c, "bundle")
                latest_reasoning = _latest_artifact_binding(c, "reasoning")
                if latest_reasoning is not None and latest_reasoning.get("disposition") == "completed":
                    question_reasoning_cuts[q].append({
                        "cycle_ordinal": ordinal,
                        "cycle_ref": c,
                        "binding": latest_reasoning,
                    })
                identity = _source(
                    c,
                    "本轮研究重点",
                    "cycle",
                    cycle_ref=c,
                    question_ref=q,
                    ordinal=ordinal,
                    cycle_position=position,
                    _frozen_cut={
                        "idea_artifact": latest_idea,
                        "plan_artifact": latest_plan,
                        "bundle_artifact": latest_bundle,
                        "targets": target_cuts[:6],
                        "targets_total": len(target_cuts),
                    },
                )
                stage_nodes = []
                reassessment_pending = c in reassessment_cycles
                for stage in STAGES:
                    current = None
                    if foreground and (foreground["cycle_ref"], foreground["stage"]) == (c, stage):
                        current = {k: foreground.get(k) for k in ("stage", "epoch", "status", "grant_status")}
                    key = f"stage:{c}:{stage}"
                    refs = artifacts[c, stage]
                    stage_extra: dict = {}
                    if stage == "bundle":
                        stage_extra["_frozen_cut"] = {
                            "targets": target_cuts[:8],
                            "targets_total": len(target_cuts),
                            "plan_artifact": latest_plan,
                        }
                    elif stage == "reasoning":
                        stage_extra["_frozen_cut"] = {
                            "targets": target_cuts[:6],
                            "targets_total": len(target_cuts),
                            "bundle_artifact": latest_bundle,
                        }
                    stage_cut = _source(
                        key,
                        "阶段运行状态",
                        "stage",
                        cycle_ref=c,
                        question_ref=q,
                        stage=stage,
                        artifacts=[s["ref"] for s in refs],
                        target_count=len(target_nodes) if stage == "bundle" else 0,
                        current=current,
                        **stage_extra,
                    )
                    extra_sources = []
                    if stage == "reasoning":
                        extra_sources.extend(completion_decisions.get(c, ()))
                    if current is not None or stage == "idea":
                        extra_sources.extend(goal_revisions)
                        extra_sources.extend(human_guidances)
                    stage_sources = (
                        [identity, stage_cut, *refs, *extra_sources, *progress.get(("stage", stage), [])]
                        if current is not None
                        else [identity, stage_cut, *refs, *extra_sources]
                    )
                    stage_kwargs = {"cycle_ref": c, "stage": stage}
                    if stage == "reasoning" and reassessment_pending:
                        stage_kwargs["reassessment_pending"] = True
                    stage_nodes.append(
                        _node(
                            key,
                            "stage",
                            quest_ref,
                            q,
                            stage_sources,
                            target_nodes if stage == "bundle" else (),
                            gaps=gaps.get(("stage", stage), ()) if current is not None else (),
                            **stage_kwargs,
                        )
                    )
                cycle_sources = [
                    identity,
                    *artifacts[c, "reasoning"],
                    *goal_revisions,
                    *human_guidances,
                    *completion_decisions.get(c, ()),
                ]
                cycle_kwargs = {"cycle_ref": c}
                if reassessment_pending:
                    cycle_kwargs["reassessment_pending"] = True
                cycle_node = _node("cycle:" + c, "cycle", quest_ref, q, cycle_sources, stage_nodes, **cycle_kwargs)
                grouped[q].append([cycle_node, *stage_nodes[:3], *target_nodes, stage_nodes[3]])
            if grouped.keys() - question_sources.keys():
                raise OwnerConflict("timeline_summary_question_binding_invalid")
            questions = {}
            for q, source in question_sources.items():
                enriched_source = {
                    **source,
                    "binding": {
                        **source["binding"],
                        "_frozen_cut": {
                            "cycle_count": len(grouped[q]),
                            "reasoning_artifacts": list(reversed(question_reasoning_cuts.get(q, [])))[:3],
                        },
                    },
                }
                questions[q] = _node("question:" + q, "question", quest_ref, q, [enriched_source], [g[0] for g in grouped[q]])
            nodes = []
            by_cycle = {g[0]["cycle_ref"]: g for groups in grouped.values() for g in groups}
            for cycle in cycles:
                question = questions.pop(cycle["question_ref"], None)
                if question:
                    nodes.append(question)
                nodes.extend(by_cycle[cycle["cycle_ref"]])
            nodes.extend(questions.values())  # Accepted Questions that have no Cycle yet.
            return _strip_internal(nodes)

    def _project_frozen_target_card(
        self,
        db,
        target_cut: dict,
        *,
        node_key: str,
        allowed_source_refs: set[str],
        active_revision: dict | None = None,
    ) -> dict:
        """Project one frozen Target strictly via shared `project_target_outcome_card(..., profile='recorder')`."""
        target_ref = target_cut["target_ref"]
        rg = self.owners.research_graph
        conn_arg = db if hasattr(rg, "_database") else None
        commit_ref = target_cut.get("commit_ref")
        handoff_manifest_ref = target_cut.get("handoff_manifest_ref")
        intent_ref = target_cut.get("intent_ref")
        auth_request_ref = target_cut.get("auth_request_ref")
        lifecycle_status = target_cut.get("lifecycle_status")

        if isinstance(commit_ref, str) and commit_ref:
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status="committed",
                commit_ref=commit_ref,
                connection=conn_arg,
            )
            detail_ref = commit_ref if commit_ref in allowed_source_refs else (
                target_ref if target_ref in allowed_source_refs else None
            )
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
                commit_source_ref=commit_ref,
            )
        elif isinstance(handoff_manifest_ref, str) and handoff_manifest_ref:
            hm = db.execute(
                text(
                    "SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                    "WHERE manifest_ref=:ref AND target_ref=:target"
                ),
                {"ref": handoff_manifest_ref, "target": target_ref},
            ).first()
            if hm is None or (target_cut.get("handoff_hash") and hm.handoff_hash != target_cut["handoff_hash"]):
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_summary_target_handoff_binding_invalid",
                    legacy_code="timeline_summary_target_handoff_binding_invalid",
                )
            handoff = json.loads(hm.handoff_json)
            term = handoff.get("terminal") if isinstance(handoff, dict) else None
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                terminal=term,
                handoff_manifest_ref=handoff_manifest_ref,
                connection=conn_arg,
            )
            detail_ref = handoff_manifest_ref if handoff_manifest_ref in allowed_source_refs else (
                target_ref if target_ref in allowed_source_refs else None
            )
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
                handoff_source_ref=handoff_manifest_ref,
            )
        elif isinstance(intent_ref, str) and intent_ref and target_cut.get("decision_kind") == "do_not_start":
            intent = db.execute(
                text(
                    "SELECT decision_json, decision_hash FROM rg_goal_work_intents "
                    "WHERE intent_ref=:ref AND work_ref IN (:target, :prefixed)"
                ),
                {"ref": intent_ref, "target": target_ref, "prefixed": f"target:{target_ref}"},
            ).first()
            if intent is None or (target_cut.get("decision_hash") and intent.decision_hash != target_cut["decision_hash"]):
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_summary_target_disposition_binding_invalid",
                    legacy_code="timeline_summary_target_disposition_binding_invalid",
                )
            decision = json.loads(intent.decision_json) if intent.decision_json else {}
            reason = decision.get("reason") if isinstance(decision, dict) else None
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status="cancelled",
                barrier_kind="goal_cancelled",
                barrier_origin="system",
                barrier_reason=reason if isinstance(reason, str) else "Cancelled by quest goal revision.",
                connection=conn_arg,
            )
            detail_ref = intent_ref if intent_ref in allowed_source_refs else (
                target_ref if target_ref in allowed_source_refs else None
            )
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
            )
        elif isinstance(auth_request_ref, str) and auth_request_ref:
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status="cancelled",
                barrier_kind="authorization_declined",
                barrier_origin="system",
                barrier_reason=target_cut.get("barrier_reason") or "High-risk authorization declined by human.",
                connection=conn_arg,
            )
            detail_ref = auth_request_ref if auth_request_ref in allowed_source_refs else (
                target_ref if target_ref in allowed_source_refs else None
            )
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
            )
        elif lifecycle_status == "cancelled":
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status="cancelled",
                barrier_kind="goal_cancelled",
                barrier_origin="system",
                barrier_reason=target_cut.get("barrier_reason") or "Target cancelled.",
                connection=conn_arg,
            )
            detail_ref = target_ref if target_ref in allowed_source_refs else None
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
            )
        elif lifecycle_status == "failed":
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status="technical_blocker",
                barrier_kind="technical_blocker",
                barrier_origin="system",
                barrier_reason=target_cut.get("barrier_reason") or "Target execution failed.",
                connection=conn_arg,
            )
            detail_ref = target_ref if target_ref in allowed_source_refs else None
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
            )
        else:
            live_status = target_cut.get("live_status")
            frozen_status = "running" if live_status == "running" else "pending"
            card = project_target_outcome_card(
                rg,
                target_ref=target_ref,
                profile="recorder",
                status=frozen_status,
                connection=conn_arg,
            )
            detail_ref = target_ref if target_ref in allowed_source_refs else None
            sanitized = _sanitize_recorder_card(
                card,
                node_key=node_key,
                allowed_source_refs=allowed_source_refs,
                target_source_ref=detail_ref,
            )

        if active_revision and active_revision.get("target_ref") == target_ref:
            sanitized["submission_revision"] = active_revision
        return sanitized

    def inline_research_facts(self, quest_ref: str, nodes: list[dict]) -> dict[str, dict]:
        """Build bounded deterministic `research_facts` strictly from each node's frozen scan cut.

        Never calls live `ResearchOverviewReader._query_once()` (preventing post-scan time travel),
        never silently swallows projection bugs, reuses shared `project_target_outcome_card`
        for all 4+2 Target states, and strips/rewrites non-recorder `ReaderRef`s.
        """
        if not nodes:
            return {}
        with self.database.read_snapshot() as db:
            tables = _sqlite_tables(db)
            runtime_status: dict | None = None
            if {"ae_foreground_heads", "ar_stage_runs"} <= tables:
                runtime_status = RuntimeStatusReader(self.database).query()

            health_fn = self._health_provider or getattr(self.runtime, "_worker_health_provider", None)
            health_payload = None
            if callable(health_fn):
                health_payload = health_fn()
            elif hasattr(self.runtime, "query_target_root_readiness"):
                readiness_check = self.runtime.query_target_root_readiness()
                if isinstance(readiness_check, dict):
                    health_payload = {"checks": [readiness_check]}
            if isinstance(runtime_status, dict) and isinstance(health_payload, dict):
                project_worker_health(runtime_status, health_payload)

            fg = runtime_status.get("foreground") if isinstance(runtime_status, dict) else None
            same_quest_fg = isinstance(fg, dict) and fg.get("quest_ref") == quest_ref
            active_revision = runtime_status.get("submission_revision") if same_quest_fg else None
            active_blocks = runtime_status.get("authoritative_blocks") if same_quest_fg else None
            runtime_blocker = (
                {
                    "state": runtime_status.get("state"),
                    "waiting_reason": runtime_status.get("waiting_reason"),
                    "authoritative_blocks": active_blocks or [],
                    "health_alerts": runtime_status.get("health_alerts") or [],
                    "submission_revision": active_revision,
                }
                if same_quest_fg
                and (
                    runtime_status.get("state") == "failed"
                    or bool(active_blocks)
                    or bool(runtime_status.get("health_alerts"))
                    or active_revision
                )
                else None
            )

            artifact_cache: dict[str, dict | None] = {}

            def _read_frozen_artifact(binding: dict | None) -> dict | None:
                if not isinstance(binding, dict) or binding.get("kind") != "artifact":
                    return None
                cache_key = canonical_hash(binding)
                if cache_key in artifact_cache:
                    return artifact_cache[cache_key]
                try:
                    art = self._read_artifact(quest_ref, binding, db)
                except (OwnerConflict, InvariantViolation):
                    art = None
                artifact_cache[cache_key] = art
                return art

            def _latest_node_artifact_with_ref(node_sources: list[dict], stage_name: str) -> tuple[dict | None, str | None]:
                matching = [
                    (s.get("ref"), s["binding"])
                    for s in node_sources
                    if isinstance(s, dict)
                    and isinstance(s.get("binding"), dict)
                    and s["binding"].get("kind") == "artifact"
                    and s["binding"].get("stage") == stage_name
                ]
                if not matching:
                    return None, None
                ref, binding = matching[-1]
                return _read_frozen_artifact(binding), (ref if isinstance(ref, str) else None)

            def _binding_reader(node_key: str, binding: dict | None, allowed_refs: set[str]) -> dict | None:
                if not isinstance(binding, dict):
                    return None
                candidate = (
                    binding.get("outcome_ref")
                    if binding.get("disposition") == "completed" or binding.get("commit_ref") is None
                    else binding.get("commit_ref")
                )
                if isinstance(candidate, str) and candidate in allowed_refs:
                    return _recorder_reader(node_key, candidate)
                return None

            facts_by_key: dict[str, dict] = {}
            for node in nodes:
                key = node.get("node_key")
                kind = node.get("kind")
                if not isinstance(key, str) or not key:
                    continue
                node_sources = node.get("sources") if isinstance(node.get("sources"), list) else []
                allowed_refs = {
                    s["ref"]
                    for s in node_sources
                    if isinstance(s, dict)
                    and isinstance(s.get("ref"), str)
                    and (s.get("binding") or {}).get("kind") != "gap"
                }
                cycle_ref = node.get("cycle_ref")
                is_fg_cycle = bool(same_quest_fg and fg.get("cycle_ref") == cycle_ref)

                if kind == "question":
                    q_source = next(
                        (s for s in node_sources if (s.get("binding") or {}).get("kind") == "question"),
                        None,
                    )
                    frozen_cut = (q_source.get("binding") or {}).get("_frozen_cut") if isinstance(q_source, dict) else None
                    cycle_count = int(frozen_cut.get("cycle_count", 0)) if isinstance(frozen_cut, dict) else 0
                    raw_entries = frozen_cut.get("reasoning_artifacts", []) if isinstance(frozen_cut, dict) else []
                    latest_findings = []
                    for item in raw_entries[:3]:
                        if not isinstance(item, dict):
                            continue
                        art = _read_frozen_artifact(item.get("binding"))
                        r_facts = _extract_frozen_reasoning_facts(art)
                        if r_facts is None:
                            continue
                        text_summary = r_facts.get("big_picture") or r_facts.get("essence")
                        if text_summary:
                            finding: dict = {
                                "cycle_ordinal": item.get("cycle_ordinal"),
                                "text": text_summary,
                            }
                            if r_facts.get("transition_kind"):
                                finding["transition_kind"] = r_facts["transition_kind"]
                            latest_findings.append(finding)
                    facts_by_key[key] = {
                        "cycle_count": cycle_count,
                        "latest_findings": latest_findings,
                    }

                elif kind == "cycle":
                    identity = next(
                        (s for s in node_sources if (s.get("binding") or {}).get("kind") == "cycle"),
                        None,
                    )
                    id_binding = identity.get("binding") if isinstance(identity, dict) else {}
                    frozen_cut = id_binding.get("_frozen_cut") if isinstance(id_binding, dict) else {}
                    if not isinstance(frozen_cut, dict):
                        frozen_cut = {}
                    entry: dict = {}
                    if id_binding.get("ordinal") is not None:
                        entry["ordinal"] = id_binding["ordinal"]
                    idea_facts = _extract_frozen_idea_facts(
                        _read_frozen_artifact(frozen_cut.get("idea_artifact")),
                        reader=_binding_reader(key, frozen_cut.get("idea_artifact"), allowed_refs),
                    )
                    if idea_facts is not None:
                        entry["idea"] = idea_facts
                    plan_facts = _extract_frozen_plan_facts(
                        _read_frozen_artifact(frozen_cut.get("plan_artifact")),
                        reader=_binding_reader(key, frozen_cut.get("plan_artifact"), allowed_refs),
                    )
                    if plan_facts is not None:
                        entry["plan"] = plan_facts
                    bundle_facts = _extract_frozen_bundle_facts(
                        _read_frozen_artifact(frozen_cut.get("bundle_artifact")),
                        reader=_binding_reader(key, frozen_cut.get("bundle_artifact"), allowed_refs),
                    )
                    if bundle_facts is not None:
                        entry["bundle"] = bundle_facts
                    raw_targets = frozen_cut.get("targets") if isinstance(frozen_cut.get("targets"), list) else []
                    projected_targets = [
                        self._project_frozen_target_card(
                            db,
                            t_cut,
                            node_key=key,
                            allowed_source_refs=allowed_refs,
                            active_revision=active_revision,
                        )
                        for t_cut in raw_targets[:6]
                        if isinstance(t_cut, dict) and isinstance(t_cut.get("target_ref"), str)
                    ]
                    if projected_targets:
                        entry["targets"] = projected_targets
                    targets_total = int(frozen_cut.get("targets_total", len(raw_targets)))
                    if targets_total > len(projected_targets):
                        entry["targets_total"] = targets_total
                        entry["targets_truncated"] = True
                    r_art, r_ref = _latest_node_artifact_with_ref(node_sources, "reasoning")
                    r_reader = _recorder_reader(key, r_ref) if r_ref and r_ref in allowed_refs else None
                    reasoning_facts = _extract_frozen_reasoning_facts(r_art, reader=r_reader)
                    if reasoning_facts is not None:
                        entry["reasoning"] = reasoning_facts
                    if is_fg_cycle and runtime_blocker:
                        entry["active_blocker"] = runtime_blocker
                    if entry:
                        facts_by_key[key] = entry

                elif kind == "stage":
                    stage = node.get("stage")
                    stage_src = next(
                        (s for s in node_sources if s.get("ref") == key and (s.get("binding") or {}).get("kind") == "stage"),
                        None,
                    )
                    stage_binding = stage_src.get("binding") if isinstance(stage_src, dict) else {}
                    frozen_cut = stage_binding.get("_frozen_cut") if isinstance(stage_binding, dict) else {}
                    if not isinstance(frozen_cut, dict):
                        frozen_cut = {}
                    entry = {}
                    if stage == "idea":
                        art, art_ref = _latest_node_artifact_with_ref(node_sources, "idea")
                        art_reader = _recorder_reader(key, art_ref) if art_ref and art_ref in allowed_refs else None
                        idea_facts = _extract_frozen_idea_facts(art, reader=art_reader)
                        if idea_facts is not None:
                            entry["idea"] = idea_facts
                    elif stage == "plan":
                        art, art_ref = _latest_node_artifact_with_ref(node_sources, "plan")
                        art_reader = _recorder_reader(key, art_ref) if art_ref and art_ref in allowed_refs else None
                        plan_facts = _extract_frozen_plan_facts(art, reader=art_reader)
                        if plan_facts is not None:
                            entry["plan"] = plan_facts
                    elif stage == "bundle":
                        art, art_ref = _latest_node_artifact_with_ref(node_sources, "bundle")
                        art_reader = _recorder_reader(key, art_ref) if art_ref and art_ref in allowed_refs else None
                        bundle_facts = _extract_frozen_bundle_facts(art, reader=art_reader)
                        if bundle_facts is not None:
                            entry["bundle"] = bundle_facts
                        raw_targets = frozen_cut.get("targets") if isinstance(frozen_cut.get("targets"), list) else []
                        projected_targets = [
                            self._project_frozen_target_card(
                                db,
                                t_cut,
                                node_key=key,
                                allowed_source_refs=allowed_refs,
                                active_revision=active_revision,
                            )
                            for t_cut in raw_targets[:8]
                            if isinstance(t_cut, dict) and isinstance(t_cut.get("target_ref"), str)
                        ]
                        if projected_targets:
                            entry["targets"] = projected_targets
                        targets_total = int(frozen_cut.get("targets_total", len(raw_targets)))
                        if targets_total > len(projected_targets):
                            entry["targets_total"] = targets_total
                            entry["targets_truncated"] = True
                            if art_reader is not None:
                                entry["targets_reader"] = art_reader
                        plan_facts = _extract_frozen_plan_facts(_read_frozen_artifact(frozen_cut.get("plan_artifact")))
                        if plan_facts is not None and plan_facts.get("work_briefs"):
                            all_briefs = plan_facts["work_briefs"]
                            entry["plan_work_briefs"] = all_briefs[:6]
                            total_briefs = int(plan_facts.get("work_briefs_total", len(all_briefs)))
                            if total_briefs > len(entry["plan_work_briefs"]):
                                entry["plan_work_briefs_total"] = total_briefs
                                entry["plan_work_briefs_truncated"] = True
                                plan_reader = _binding_reader(key, frozen_cut.get("plan_artifact"), allowed_refs)
                                if plan_reader is not None:
                                    entry["plan_work_briefs_reader"] = plan_reader
                    elif stage == "reasoning":
                        art, art_ref = _latest_node_artifact_with_ref(node_sources, "reasoning")
                        art_reader = _recorder_reader(key, art_ref) if art_ref and art_ref in allowed_refs else None
                        reasoning_facts = _extract_frozen_reasoning_facts(art, reader=art_reader)
                        if reasoning_facts is not None:
                            entry["reasoning"] = reasoning_facts
                        bundle_facts = _extract_frozen_bundle_facts(
                            _read_frozen_artifact(frozen_cut.get("bundle_artifact")),
                            reader=_binding_reader(key, frozen_cut.get("bundle_artifact"), allowed_refs),
                        )
                        if bundle_facts is not None:
                            entry["bundle"] = bundle_facts
                        raw_targets = frozen_cut.get("targets") if isinstance(frozen_cut.get("targets"), list) else []
                        projected_targets = [
                            self._project_frozen_target_card(
                                db,
                                t_cut,
                                node_key=key,
                                allowed_source_refs=allowed_refs,
                                active_revision=active_revision,
                            )
                            for t_cut in raw_targets[:6]
                            if isinstance(t_cut, dict) and isinstance(t_cut.get("target_ref"), str)
                        ]
                        if projected_targets:
                            entry["targets"] = projected_targets
                        targets_total = int(frozen_cut.get("targets_total", len(raw_targets)))
                        if targets_total > len(projected_targets):
                            entry["targets_total"] = targets_total
                            entry["targets_truncated"] = True
                            bundle_reader = _binding_reader(key, frozen_cut.get("bundle_artifact"), allowed_refs)
                            if bundle_reader is not None:
                                entry["targets_reader"] = bundle_reader
                    if is_fg_cycle and runtime_blocker and str(fg.get("stage") or "").lower() == stage:
                        entry["active_blocker"] = runtime_blocker
                    if entry:
                        facts_by_key[key] = entry

                elif kind == "target":
                    t_ref = node.get("target_ref")
                    if isinstance(t_ref, str) and t_ref:
                        target_cut = _compact_target_cut(t_ref, node_sources)
                        tfacts = self._project_frozen_target_card(
                            db,
                            target_cut,
                            node_key=key,
                            allowed_source_refs=allowed_refs,
                            active_revision=active_revision,
                        )
                        if is_fg_cycle and runtime_blocker and (
                            any(
                                b.get("target_ref") == t_ref or b.get("scope_kind") == "resource"
                                for b in (runtime_blocker.get("authoritative_blocks") or [])
                                if isinstance(b, dict)
                            )
                            or bool(runtime_blocker.get("health_alerts"))
                            or (active_revision and active_revision.get("target_ref") == t_ref)
                        ):
                            tfacts["active_blocker"] = runtime_blocker
                        facts_by_key[key] = tfacts

            return _strip_non_recorder_readers(facts_by_key)

    def _progress(self, quest, foreground):
        result = {}
        gaps = {}
        for key, session, status, operations in self.observations.research_sessions(quest, foreground):
            sources = [
                _source(
                    session,
                    "研究根会话状态",
                    "session",
                    session_ref=session,
                    status=status if status in {"completed", "failed", "paused"} else None,
                )
            ]
            node_gaps = []
            for op_ref in operations:
                try:
                    binding = self._public_binding(quest, session, op_ref)
                    if binding is not None:
                        sources.append(_source(op_ref, "研究公开进展", "public", **binding))
                except (KeyError, ValueError, OwnerConflict, OSError):
                    node_gaps.append({"ref": op_ref, "reason": "timeline_public_messages_unavailable"})
            result[key] = sources
            if node_gaps:
                gaps[key] = node_gaps
        return result, gaps

    def _page(self, quest, session, operation, start, limit):
        p = self.observations.query_output(quest, session, operation_ref=operation, after=start, limit=limit)
        if (
            (p.get("quest_ref"), p.get("session_ref"), p.get("operation_ref")) != (quest, session, operation)
            or not p.get("exact")
            or not p.get("root_native_session_ref")
            or p.get("transport_caught_up") is False
        ):
            raise OwnerConflict("timeline_public_message_binding_invalid")
        return p

    def _public_binding(self, quest, session, operation):
        first = self._page(quest, session, operation, 0, 4)
        end = int(first["source_bytes"])
        start = max(0, end - _PUBLIC_BYTES)
        args = dict(
            session_ref=session,
            operation_ref=operation,
            native=first["root_native_session_ref"],
            stream_ref=first.get("stream_ref"),
            start=start,
            end=end,
        )
        raw = self._public_text(quest, args)
        # Complete the line crossing the tail boundary if it may be one of
        # the last two messages; a single explanation may exceed one page.
        original_lines = len(raw.splitlines())
        tail = _public_messages({"root_native_session_ref": args["native"], "offset": start, "text": raw})
        while start and len(tail) < 2 and len(raw.splitlines()) <= original_lines:
            start = max(0, end - 2 * (end - start))
            args["start"] = start
            raw = self._public_text(quest, args)
        messages = _public_messages({"root_native_session_ref": args["native"], "offset": start, "text": raw})
        return {**args, "hashes": [m["content_hash"] for m in messages]} if messages else None

    def _read_public(self, quest, b):
        raw = self._public_text(quest, b)
        return _public_messages({"root_native_session_ref": b["native"], "offset": b["start"], "text": raw})

    def _public_text(self, quest, b):
        start, end = b["start"], b["end"]
        parts = []
        cursor = start
        while cursor < end:
            try:
                limit = max(4, min(_PUBLIC_BYTES, end - cursor))
                p = self._page(quest, b["session_ref"], b["operation_ref"], cursor, limit)
            except ValueError:
                # A byte-addressed tail can start in the middle of UTF-8.
                if start and cursor < start + 3:
                    cursor += 1
                    continue
                raise
            if (
                p["root_native_session_ref"] != b["native"]
                or p["source_bytes"] < end
                or p.get("stream_ref") != b["stream_ref"]
                or p["offset"] != cursor
                or not cursor < p["next_offset"] <= cursor + limit
            ):
                raise OwnerConflict("timeline_public_output_drift")
            if p["next_offset"] > end:
                # query_output requires at least four bytes. An append after the cut
                # may fill that last page; discard it, even if its UTF-8 is multibyte.
                parts.append(p["text"].encode("utf-8")[: end - cursor].decode("utf-8", errors="ignore"))
                break
            parts.append(p["text"])
            cursor = p["next_offset"]
        return "".join(parts)

    def read_source(self, quest_ref: str, node: dict, source_ref: str) -> dict:
        """Resolve only a source of the requested node, against its frozen binding."""
        source = next((s for s in node["sources"] if s["ref"] == source_ref), None)
        if node.get("quest_ref") != quest_ref or source is None:
            raise OwnerConflict("timeline_summary_source_not_granted")
        b = source["binding"]
        with self.database.read_snapshot() as db:
            if not db.execute(text("SELECT 1 FROM rg_quests WHERE quest_ref=:q"), {"q": quest_ref}).first():
                raise OwnerConflict("timeline_summary_quest_not_found")
            kind = b["kind"]
            if kind in {"cycle", "stage"}:
                if not db.execute(
                    text("SELECT 1 FROM ae_cycles WHERE quest_ref=:q AND cycle_ref=:c AND question_ref=:r"),
                    {"q": quest_ref, "c": b["cycle_ref"], "r": b["question_ref"]},
                ).first():
                    raise OwnerConflict("timeline_summary_source_not_granted")
                return {k: v for k, v in b.items() if k != "kind" and not str(k).startswith("_")}
            if kind == "question":
                fact = self.owners.research_graph.query_question_history_by_ref(b["question_ref"])
                if fact is None or (fact.quest_ref, fact.content_ref, fact.content_hash) != (
                    quest_ref,
                    source_ref,
                    b["hash"],
                ):
                    raise OwnerConflict("timeline_summary_question_binding_invalid")
                return self.owners.research_memory.read_question_content(source_ref, b["hash"])
            if kind == "artifact":
                return self._read_artifact(quest_ref, b, db)
            if kind in {"target", "result", "barrier", "goal_disposition", "cancelled"}:
                return self._read_target(quest_ref, node, source_ref, b, db)
            if kind == "goal_revision":
                row = db.execute(
                    text("SELECT sequence, decision_json, cause_json, decision_hash FROM rg_quest_goal_revisions "
                         "WHERE revision_ref=:ref AND quest_ref=:q"),
                    {"ref": b["revision_ref"], "q": quest_ref},
                ).first()
                if row is None or row.decision_hash != b["decision_hash"]:
                    raise OwnerConflict("timeline_summary_goal_revision_invalid")
                return {
                    "revision_ref": b["revision_ref"],
                    "sequence": row.sequence,
                    "decision": json.loads(row.decision_json),
                    "cause": json.loads(row.cause_json),
                }
            if kind == "human_guidance":
                row = db.execute(
                    text(
                        "SELECT guidance_json, guidance_hash, revision, status FROM hc_soft_constraints "
                        "WHERE constraint_ref=:ref "
                        "AND (scope_ref=:q OR scope_ref=:scoped_q "
                        "     OR (json_valid(guidance_json) AND json_extract(guidance_json, '$.semantic_scope.quest_ref')=:q))"
                    ),
                    {"ref": b["constraint_ref"], "q": quest_ref, "scoped_q": f"quest:{quest_ref}"},
                ).first()
                if row is None or row.guidance_hash != b["guidance_hash"]:
                    raise OwnerConflict("timeline_summary_human_guidance_invalid")
                guidance = json.loads(row.guidance_json)
                alias_map = scope_material_alias_map(db, quest_ref=quest_ref)
                frozen_material_refs = (
                    set(b["material_refs"])
                    if isinstance(b.get("material_refs"), list)
                    else None
                )
                mat_rows = db.execute(
                    text(
                        "SELECT r.reference_ref, r.selection_json FROM hc_work_material_references r "
                        "JOIN hc_work_material_submissions s USING (submission_ref) "
                        "WHERE s.anchor_kind='guidance' AND s.anchor_ref=:ref "
                        "AND s.state='ready' AND r.visible_to_agents=1 "
                        "AND json_valid(s.receiver_json) "
                        "AND (json_extract(s.receiver_json, '$.quest_ref')=:q "
                        "     OR EXISTS (SELECT 1 FROM json_each(s.receiver_json, '$.roots') root "
                        "                WHERE json_extract(root.value, '$.quest_ref')=:q)) "
                        "ORDER BY s.created_at, r.ordinal, r.reference_ref"
                    ),
                    {"ref": b["constraint_ref"], "q": quest_ref},
                ).all()
                materials = []
                for mr in mat_rows:
                    alias = alias_map.get(str(mr.reference_ref))
                    if alias is None:
                        continue
                    if frozen_material_refs is not None and alias not in frozen_material_refs:
                        continue
                    sel = json.loads(mr.selection_json) if mr.selection_json else {}
                    materials.append({
                        "material_key": alias,
                        "reference_ref": alias,
                        "kind": sel.get("kind"),
                        "name": _logical_material_name(sel),
                    })
                return {
                    "constraint_ref": b["constraint_ref"],
                    "revision": row.revision,
                    "status": row.status,
                    "text": guidance.get("text"),
                    "semantic_scope": guidance.get("semantic_scope"),
                    "strength": guidance.get("strength"),
                    "materials": materials,
                }
            if kind == "completion_decision":
                row = db.execute(
                    text("SELECT decision, decided_at, candidate_completion_json FROM hc_quest_completion_contexts "
                         "WHERE context_ref=:ref AND quest_ref=:q"),
                    {"ref": b["context_ref"], "q": quest_ref},
                ).first()
                if row is None:
                    raise OwnerConflict("timeline_summary_completion_decision_invalid")
                return {
                    "context_ref": b["context_ref"],
                    "decision": row.decision,
                    "decided_at": row.decided_at,
                    "reason": b.get("reason"),
                    "candidate_completion": json.loads(row.candidate_completion_json),
                }
            if kind == "public":
                messages = self._read_public(quest_ref, b)
                if [m["content_hash"] for m in messages] != b["hashes"]:
                    raise OwnerConflict("timeline_public_output_drift")
                return {"public_messages": messages}
            if kind == "session":
                return {"session_ref": b["session_ref"], "status": b["status"]}
            raise OwnerConflict(b.get("reason", "timeline_summary_source_unavailable"))

    def _read_artifact(self, quest, b, db):
        ae = self.owners.advancement_engine
        request = None if b["request_ref"] is None else ae.query_stage_request_by_ref(b["request_ref"])
        if request is None and b["request_ref"] is not None:
            raise OwnerConflict("timeline_summary_request_unavailable")
        if request and (
            request.accepted_question.quest_ref,
            request.accepted_question.question_ref,
            request.cycle_ref,
            request.stage,
        ) != (quest, b["question_ref"], b["cycle_ref"], b["stage"]):
            raise OwnerConflict("timeline_summary_request_binding_invalid")
        commit = None
        if b["commit_ref"]:
            # A typed route skip can have no StageRunRequest. Keep the exact verified
            # commit from this cut, including its disposition and original basis.
            row = db.execute(
                text("SELECT * FROM ae_stage_commits WHERE commit_ref=:ref AND cycle_ref=:cycle"),
                {"ref": b["commit_ref"], "cycle": b["cycle_ref"]},
            ).first()
            if row is None or row.receipt_hash != b["receipt_hash"]:
                raise OwnerConflict("timeline_summary_commit_binding_invalid")
            commit = ae._stage_commit_from_row(row)
        artifact = self.overview._artifact(
            quest, SimpleNamespace(cycle_ref=b["cycle_ref"], question_ref=b["question_ref"]), request, commit
        )
        if (
            b["stage"] == "bundle"
            and commit is None
            and isinstance(b.get("outcome_ref"), str)
            and (
                artifact is None
                or artifact["status"] == "unavailable"
                or artifact["source"]["outcome_ref"] != b["outcome_ref"]
            )
        ):
            # Stay strictly locked to the frozen BundleReport ordinal from the scan cut.
            report_row = db.execute(
                text(
                    "SELECT run_ref, report_ref, report_json, report_hash FROM ar_bundle_reports "
                    "WHERE report_ref=:ref AND request_ref=:req"
                ),
                {"ref": b["outcome_ref"], "req": b["request_ref"]},
            ).first()
            if report_row is None or (b.get("report_hash") and report_row.report_hash != b["report_hash"]):
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_stage_artifact_drift",
                    legacy_code="timeline_stage_artifact_drift",
                )
            content = json.loads(report_row.report_json)
            return {
                "stage": "bundle",
                "epoch": None if request is None else request.epoch,
                "status": "report_accepted",
                "source": {
                    "commit_ref": None,
                    "request_ref": b["request_ref"],
                    "run_ref": report_row.run_ref,
                    "outcome_ref": report_row.report_ref,
                    "content_ref": report_row.report_ref,
                    "content_hash": report_row.report_hash,
                },
                "content": content,
                "reason": None,
            }
        if artifact is None or artifact["status"] == "unavailable":
            raise OwnerConflict(
                ((artifact or {}).get("reason") or {}).get("code", "timeline_stage_artifact_unavailable")
            )
        if artifact["source"]["outcome_ref"] != b["outcome_ref"] or (
            b.get("report_hash") and artifact["source"]["content_hash"] != b["report_hash"]
        ):
            raise OwnerConflict("timeline_stage_artifact_drift")
        if isinstance(artifact.get("transition"), dict) and "human_decision" in artifact["transition"]:
            # Strip live human completion decisions attached by overview._artifact;
            # Recorder reads completion decisions strictly from scan-frozen bindings.
            transition = {k: v for k, v in artifact["transition"].items() if k != "human_decision"}
            artifact = {**artifact, "transition": transition}
        return artifact

    def _read_target(self, quest, node, source_ref, b, db):
        target = b["target_ref"]
        node_key = str(node.get("node_key") or "")
        allowed_refs = {
            s["ref"]
            for s in (node.get("sources") or ())
            if isinstance(s, dict)
            and isinstance(s.get("ref"), str)
            and (s.get("binding") or {}).get("kind") != "gap"
        }
        row = db.execute(
            text(
                "SELECT t.spec_hash, g.plan_document_hash FROM rg_targets t "
                "JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
                "JOIN ae_cycles c ON c.cycle_ref=g.cycle_ref WHERE g.quest_ref=:quest AND c.quest_ref=:quest "
                "AND c.question_ref=:question AND t.target_ref=:target"
            ),
            {"quest": quest, "question": b["question_ref"], "target": target},
        ).first()
        if row is None or row.spec_hash != b["spec_hash"]:
            raise OwnerConflict("timeline_summary_target_binding_invalid")
        rg = self.owners.research_graph
        conn_arg = db if hasattr(rg, "_database") else None
        if b["kind"] == "target":
            if row.plan_document_hash != b["plan_hash"]:
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_summary_target_context_binding_invalid",
                    legacy_code="timeline_summary_target_context_binding_invalid",
                )
            context = self.runtime.target_run_authorities.research_graph.query_target_research_context(
                target_ref=target
            )
            ctx_plan_hash = context.get("plan_document_hash")
            if (
                context.get("target_ref"),
                context.get("question_ref"),
                context.get("graph_ref"),
                context.get("stage_request_ref"),
            ) != (target, b["question_ref"], b["graph_ref"], b["request_ref"]) or (
                ctx_plan_hash is not None and ctx_plan_hash != b["plan_hash"]
            ):
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_summary_target_context_binding_invalid",
                    legacy_code="timeline_summary_target_context_binding_invalid",
                )
            return {
                k: context[k]
                for k in (
                    "target_ref",
                    "question",
                    "formal_plan_ref",
                    "obligations",
                    "work_briefs",
                    "plan_notes",
                    "bundle_notes",
                    "selection_boundary",
                )
                if k in context
            }
        if b["kind"] == "barrier":
            if b.get("handoff_manifest_ref"):
                hm = db.execute(
                    text(
                        "SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                        "WHERE manifest_ref=:ref AND target_ref=:target"
                    ),
                    {"ref": b["handoff_manifest_ref"], "target": target},
                ).first()
                if hm is None or hm.handoff_hash != b["handoff_hash"]:
                    raise OwnerConflict("timeline_summary_target_barrier_binding_invalid")
                handoff = json.loads(hm.handoff_json)
                term = handoff.get("terminal") if isinstance(handoff, dict) else None
                card = _sanitize_recorder_card(
                    project_target_outcome_card(
                        rg,
                        target_ref=target,
                        profile="recorder",
                        terminal=term,
                        handoff_manifest_ref=b["handoff_manifest_ref"],
                        connection=conn_arg,
                    ),
                    node_key=node_key,
                    allowed_source_refs=allowed_refs,
                    target_source_ref=source_ref,
                    handoff_source_ref=b["handoff_manifest_ref"],
                )
                payload: dict = {
                    "target_ref": target,
                    "handoff_manifest_ref": b["handoff_manifest_ref"],
                    "outcome_card": card,
                }
                if isinstance(term, dict) and isinstance(term.get("route_dispositions"), list):
                    payload["route_dispositions"] = [
                        {
                            k: item[k]
                            for k in ("route_ref", "experiment_keys", "outcome", "required_changes", "evidence_refs")
                            if k in item
                        }
                        for item in term["route_dispositions"]
                        if isinstance(item, dict)
                    ]
                return payload
            card = _sanitize_recorder_card(
                project_target_outcome_card(
                    rg,
                    target_ref=target,
                    profile="recorder",
                    status="technical_blocker",
                    barrier_kind="technical_blocker",
                    barrier_origin="system",
                    barrier_reason=b.get("barrier_reason") or "Target execution failed.",
                    connection=conn_arg,
                ),
                node_key=node_key,
                allowed_source_refs=allowed_refs,
                target_source_ref=source_ref,
            )
            return {
                "target_ref": target,
                "lifecycle_ref": b.get("lifecycle_ref"),
                "outcome_card": card,
            }
        if b["kind"] == "goal_disposition":
            if b.get("handoff_manifest_ref"):
                hm = db.execute(
                    text(
                        "SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                        "WHERE manifest_ref=:ref AND target_ref=:target"
                    ),
                    {"ref": b["handoff_manifest_ref"], "target": target},
                ).first()
                if hm is None or hm.handoff_hash != b["handoff_hash"]:
                    raise InvariantViolation(
                        "invariant.violated",
                        detail_kind="corrupt_ledger",
                        message="timeline_summary_target_disposition_binding_invalid",
                        legacy_code="timeline_summary_target_disposition_binding_invalid",
                    )
                handoff = json.loads(hm.handoff_json)
                term = handoff.get("terminal") if isinstance(handoff, dict) else None
                card = _sanitize_recorder_card(
                    project_target_outcome_card(
                        rg,
                        target_ref=target,
                        profile="recorder",
                        terminal=term,
                        handoff_manifest_ref=b["handoff_manifest_ref"],
                        connection=conn_arg,
                    ),
                    node_key=node_key,
                    allowed_source_refs=allowed_refs,
                    target_source_ref=source_ref,
                    handoff_source_ref=b["handoff_manifest_ref"],
                )
                payload = {
                    "target_ref": target,
                    "handoff_manifest_ref": b["handoff_manifest_ref"],
                    "outcome_card": card,
                }
                if isinstance(term, dict) and isinstance(term.get("decision_kind"), str):
                    payload["decision_kind"] = term["decision_kind"]
                return payload
            intent = db.execute(
                text(
                    "SELECT decision_kind, decision_json, decision_hash FROM rg_goal_work_intents "
                    "WHERE intent_ref=:ref AND work_ref IN (:target, :prefixed)"
                ),
                {"ref": b["intent_ref"], "target": target, "prefixed": f"target:{target}"},
            ).first()
            if intent is None or intent.decision_hash != b["decision_hash"]:
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="timeline_summary_target_disposition_binding_invalid",
                    legacy_code="timeline_summary_target_disposition_binding_invalid",
                )
            decision = json.loads(intent.decision_json)
            card = _sanitize_recorder_card(
                project_target_outcome_card(
                    rg,
                    target_ref=target,
                    profile="recorder",
                    status="cancelled",
                    barrier_kind="goal_cancelled",
                    barrier_origin="system",
                    barrier_reason=decision.get("reason") if isinstance(decision, dict) else None,
                    connection=conn_arg,
                ),
                node_key=node_key,
                allowed_source_refs=allowed_refs,
                target_source_ref=source_ref,
            )
            clean_decision = (
                {k: decision[k] for k in ("kind", "reason", "work") if k in decision}
                if isinstance(decision, dict)
                else {}
            )
            return {
                "target_ref": target,
                "intent_ref": b["intent_ref"],
                "decision_kind": intent.decision_kind,
                "decision": clean_decision,
                "outcome_card": card,
            }
        if b["kind"] == "cancelled":
            if b.get("handoff_manifest_ref"):
                hm = db.execute(
                    text(
                        "SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                        "WHERE manifest_ref=:ref AND target_ref=:target"
                    ),
                    {"ref": b["handoff_manifest_ref"], "target": target},
                ).first()
                if hm is None or hm.handoff_hash != b["handoff_hash"]:
                    raise InvariantViolation(
                        "invariant.violated",
                        detail_kind="corrupt_ledger",
                        message="timeline_summary_target_cancellation_binding_invalid",
                        legacy_code="timeline_summary_target_cancellation_binding_invalid",
                    )
                handoff = json.loads(hm.handoff_json)
                term = handoff.get("terminal") if isinstance(handoff, dict) else None
                card = _sanitize_recorder_card(
                    project_target_outcome_card(
                        rg,
                        target_ref=target,
                        profile="recorder",
                        terminal=term,
                        handoff_manifest_ref=b["handoff_manifest_ref"],
                        connection=conn_arg,
                    ),
                    node_key=node_key,
                    allowed_source_refs=allowed_refs,
                    target_source_ref=source_ref,
                    handoff_source_ref=b["handoff_manifest_ref"],
                )
                return {
                    "target_ref": target,
                    "handoff_manifest_ref": b["handoff_manifest_ref"],
                    "outcome_card": card,
                }
            bkind = b.get("barrier_kind") or "goal_cancelled"
            card = _sanitize_recorder_card(
                project_target_outcome_card(
                    rg,
                    target_ref=target,
                    profile="recorder",
                    status="cancelled",
                    barrier_kind=bkind,
                    barrier_origin="system",
                    barrier_reason=b.get("barrier_reason") or "Target cancelled.",
                    connection=conn_arg,
                ),
                node_key=node_key,
                allowed_source_refs=allowed_refs,
                target_source_ref=source_ref,
            )
            return {
                "target_ref": target,
                **({"auth_request_ref": b["auth_request_ref"]} if b.get("auth_request_ref") else {}),
                **({"lifecycle_ref": b["lifecycle_ref"]} if b.get("lifecycle_ref") else {}),
                "outcome_card": card,
            }
        transition = self.owners.research_graph.query_target_root_commit_transition(target)
        if transition is None or (
            transition.target_ref,
            transition.target_commit_ref,
            transition.canonical_terminal.asset_manifest_ref,
        ) != (target, source_ref, b["manifest_ref"]):
            raise OwnerConflict("timeline_summary_target_commit_binding_invalid")
        manifest = self.runtime.target_run_finalizer._memory.query(b["manifest_ref"])
        if (
            manifest is None
            or manifest.target_ref != target
            or manifest.completion_ref != transition.target_execution_closure_ref
            or manifest.target_run_ref != transition.target_run_ref
            or manifest.result_document_hash != b["result_hash"]
        ):
            raise OwnerConflict("timeline_summary_target_result_binding_invalid")
        retained = [
            {
                "role": entry.role,
                "relative_path": entry.declared_relative_path,
                "artifact_kind": entry.artifact_kind,
                "byte_count": entry.byte_count,
                "version_ref": entry.binding.version_ref,
            }
            for entry in manifest.entries
        ]
        outcome_card = _sanitize_recorder_card(
            project_target_outcome_card(
                rg,
                target_ref=target,
                profile="recorder",
                status="committed",
                commit_ref=source_ref,
                connection=conn_arg,
            ),
            node_key=node_key,
            allowed_source_refs=allowed_refs,
            target_source_ref=source_ref,
            commit_source_ref=source_ref,
        )
        result = {
            "commit_ref": source_ref,
            "manifest_ref": b["manifest_ref"],
            "outcome_card": outcome_card,
            "result_document": manifest.result_document.as_dict(),
            "retained_artifacts": retained,
            "research_notes": [],
        }
        for note in manifest_research_notes(manifest):
            result["research_notes"].append(
                {"version_ref": note["version_ref"], "body": read_note_body(self.owners.research_memory, note)}
            )
        return result


def _rows(db, sql, quest):
    return db.execute(text(sql), {"quest": quest}).mappings().all()


def _question_bindings(db, quest):
    columns = "question_ref,content_ref,content_hash"
    union = " UNION ALL ".join(
        f"SELECT {columns} FROM {table} WHERE quest_ref=:quest"
        for table in ("rg_questions", "rg_manual_questions", "rg_autonomous_questions")
    )
    return {
        r["question_ref"]: _source(
            r["content_ref"], "已立项研究问题", "question", question_ref=r["question_ref"], hash=r["content_hash"]
        )
        for r in _rows(db, union, quest)
    }


def _artifact_bindings(db, quest, foreground=None):
    result = defaultdict(list)
    rows = _rows(
        db,
        """SELECT s.cycle_ref,c.question_ref,s.stage,s.epoch,s.commit_ref,s.receipt_hash,
        s.request_ref,s.outcome_ref,s.disposition FROM ae_stage_commits s JOIN ae_cycles c ON c.cycle_ref=s.cycle_ref
        WHERE c.quest_ref=:quest ORDER BY c.created_at,s.epoch,s.stage,s.commit_ref""",
        quest,
    )
    max_reasoning_epoch: dict[str, int] = defaultdict(int)
    for row in rows:
        if row["stage"] == "reasoning":
            max_reasoning_epoch[row["cycle_ref"]] = max(max_reasoning_epoch[row["cycle_ref"]], int(row["epoch"]))
    reassessment_cycles: set[str] = set()
    if foreground and foreground.get("stage") == "reasoning":
        fg_cycle = foreground.get("cycle_ref")
        fg_epoch = int(foreground.get("epoch") or 0)
        if fg_cycle in max_reasoning_epoch and fg_epoch > max_reasoning_epoch[fg_cycle]:
            max_reasoning_epoch[fg_cycle] = fg_epoch
            reassessment_cycles.add(fg_cycle)
    rejected_contexts = _rows(
        db,
        "SELECT source_json, decided_at FROM hc_quest_completion_contexts "
        "WHERE quest_ref=:quest AND decision='rejected' ORDER BY decided_at DESC",
        quest,
    )
    for ctx in rejected_contexts:
        try:
            src = json.loads(ctx["source_json"])
        except (TypeError, ValueError):
            src = {}
        c_ref = src.get("cycle_ref")
        r_epoch = src.get("foreground_epoch")
        if type(r_epoch) is not int:
            r_epoch = src.get("epoch")
        if isinstance(c_ref, str) and c_ref in max_reasoning_epoch:
            if type(r_epoch) is not int or max_reasoning_epoch[c_ref] <= r_epoch:
                reassessment_cycles.add(c_ref)
    for row in rows:
        ref = row["outcome_ref"] if row["disposition"] == "completed" else row["commit_ref"]
        extra = {}
        if row["stage"] == "reasoning":
            is_latest = int(row["epoch"]) == max_reasoning_epoch[row["cycle_ref"]]
            extra["is_latest_epoch"] = is_latest
            extra["reassessment_pending"] = row["cycle_ref"] in reassessment_cycles
        stage_cn = {"idea": "研究思路", "plan": "验证计划", "bundle": "实验与证据", "reasoning": "研究判断"}.get(row["stage"], row["stage"])
        result[row["cycle_ref"], row["stage"]].append(_source(ref, f"{stage_cn}正式结果", "artifact", **row, **extra))
    report_rows = _rows(
        db,
        """SELECT r.cycle_ref,r.question_ref,r.stage,r.request_ref,p.report_ref AS outcome_ref,p.report_hash
        FROM ar_bundle_reports p JOIN ae_stage_run_requests r ON r.request_ref=p.request_ref
        WHERE r.quest_ref=:quest AND NOT EXISTS (SELECT 1 FROM ae_stage_commits s WHERE s.request_ref=r.request_ref)
        AND p.ordinal=(SELECT MAX(p2.ordinal) FROM ar_bundle_reports p2 WHERE p2.run_ref=p.run_ref)
        ORDER BY r.epoch""",
        quest,
    )
    for row in report_rows:
        result[row["cycle_ref"], "bundle"].append(
            _source(row["outcome_ref"], "实验汇总报告", "artifact", commit_ref=None, **row)
        )
    return result, reassessment_cycles


def _goal_revision_bindings(db, quest):
    rows = _rows(
        db,
        "SELECT revision_ref, sequence, decision_hash FROM rg_quest_goal_revisions "
        "WHERE quest_ref=:quest AND sequence >= 2 ORDER BY sequence DESC LIMIT 1",
        quest,
    )
    return [
        _source(
            r["revision_ref"],
            "研究目标演进记录",
            "goal_revision",
            revision_ref=r["revision_ref"],
            sequence=r["sequence"],
            decision_hash=r["decision_hash"],
        )
        for r in rows
    ]


def _human_guidance_bindings(db, quest, *, tables: set[str] | None = None):
    if tables is None:
        tables = _sqlite_tables(db)
    if "hc_soft_constraints" not in tables:
        return []
    matched = db.execute(
        text(
            "SELECT constraint_ref, scope_ref, revision, guidance_json, guidance_hash "
            "FROM hc_soft_constraints "
            "WHERE status='active' "
            "AND (scope_ref=:quest OR scope_ref=:scoped_quest "
            "     OR (json_valid(guidance_json) AND json_extract(guidance_json, '$.semantic_scope.quest_ref')=:quest)) "
            "ORDER BY created_at, constraint_ref"
        ),
        {"quest": quest, "scoped_quest": f"quest:{quest}"},
    ).mappings().all()
    if not matched:
        return []
    materials_by_constraint: dict[str, list[str]] = defaultdict(list)
    if {"hc_work_material_submissions", "hc_work_material_references"} <= tables:
        alias_map = scope_material_alias_map(db, quest_ref=quest)
        mat_rows = db.execute(
            text(
                "SELECT s.anchor_ref, r.reference_ref "
                "FROM hc_work_material_submissions s "
                "JOIN hc_work_material_references r USING (submission_ref) "
                "JOIN hc_soft_constraints c ON c.constraint_ref = s.anchor_ref "
                "WHERE s.anchor_kind='guidance' AND s.state='ready' AND r.visible_to_agents=1 "
                "AND c.status='active' "
                "AND (c.scope_ref=:quest OR c.scope_ref=:scoped_quest "
                "     OR (json_valid(c.guidance_json) AND json_extract(c.guidance_json, '$.semantic_scope.quest_ref')=:quest)) "
                "AND json_valid(s.receiver_json) "
                "AND (json_extract(s.receiver_json, '$.quest_ref')=:quest "
                "     OR EXISTS (SELECT 1 FROM json_each(s.receiver_json, '$.roots') root "
                "                WHERE json_extract(root.value, '$.quest_ref')=:quest)) "
                "ORDER BY s.created_at, r.ordinal, r.reference_ref"
            ),
            {"quest": quest, "scoped_quest": f"quest:{quest}"},
        ).mappings().all()
        for mr in mat_rows:
            alias = alias_map.get(str(mr["reference_ref"]))
            if alias is not None:
                materials_by_constraint[str(mr["anchor_ref"])].append(alias)
    return [
        _source(
            r["constraint_ref"],
            "人类确认指导与材料",
            "human_guidance",
            constraint_ref=r["constraint_ref"],
            revision=r["revision"],
            guidance_hash=r["guidance_hash"],
            material_refs=materials_by_constraint.get(r["constraint_ref"], []),
        )
        for r in matched
    ]


def _completion_decision_bindings(db, quest):
    rows = _rows(
        db,
        "SELECT context_ref, source_json, decision, decided_at FROM hc_quest_completion_contexts "
        "WHERE quest_ref=:quest AND decision IS NOT NULL ORDER BY decided_at, context_ref",
        quest,
    )
    if not rows:
        return {}
    reasons: dict[str, str | None] = {}
    feed_rows = db.execute(
        text(
            "SELECT payload_json FROM durable_feed "
            "WHERE event_type='human_collaboration.quest_completion_decided' ORDER BY revision"
        )
    ).all()
    for fr in feed_rows:
        try:
            payload = json.loads(fr.payload_json)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("context_ref"), str):
            reasons[payload["context_ref"]] = payload.get("reason") if isinstance(payload.get("reason"), str) else None
    by_cycle = defaultdict(list)
    for r in rows:
        try:
            src = json.loads(r["source_json"])
        except (TypeError, ValueError):
            src = {}
        c_ref = src.get("cycle_ref")
        if isinstance(c_ref, str) and c_ref:
            by_cycle[c_ref].append(
                _source(
                    r["context_ref"],
                    "人类收口审批决定",
                    "completion_decision",
                    context_ref=r["context_ref"],
                    decision=r["decision"],
                    decided_at=r["decided_at"],
                    reason=reasons.get(r["context_ref"]),
                )
            )
    return by_cycle


def _target_bindings(db, quest, *, tables: set[str] | None = None):
    if tables is None:
        tables = _sqlite_tables(db)
    rows = _rows(
        db,
        """SELECT t.target_ref,t.spec_hash,t.append_ref,a.receipt_hash AS append_hash,g.plan_document_hash,g.graph_ref,g.request_ref,
        g.submission_ref AS initial_ref,g.target_plan_hash AS initial_hash,c.cycle_ref,c.question_ref,
        tc.commit_ref,COALESCE(x.manifest_ref, json_extract(tc.closure_json, '$.accepted_measurement.asset_manifest_ref')) AS manifest_ref,
        m.result_document_hash
        FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref
        JOIN ae_cycles c ON c.cycle_ref=g.cycle_ref
        LEFT JOIN rg_target_graph_appends a ON a.append_ref=t.append_ref AND a.graph_ref=g.graph_ref
        LEFT JOIN rg_target_commits tc ON tc.target_ref=t.target_ref
        LEFT JOIN rg_target_root_measurements x ON x.target_ref=t.target_ref AND x.target_run_ref=tc.target_run_ref
        LEFT JOIN rm_target_root_completion_manifests m ON m.manifest_ref=COALESCE(x.manifest_ref, json_extract(tc.closure_json, '$.accepted_measurement.asset_manifest_ref'))
        WHERE c.quest_ref=:quest AND g.quest_ref=:quest ORDER BY c.created_at,t.ordinal,t.target_ref""",
        quest,
    )
    handoffs = {}
    for hr in _rows(
        db,
        """SELECT hm.target_ref,hm.manifest_ref,hm.handoff_json,hm.handoff_hash,hm.semantic_barrier_fact_ref
        FROM ar_target_handoff_manifests hm
        JOIN rg_targets t ON t.target_ref=hm.target_ref
        JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref
        WHERE g.quest_ref=:quest""",
        quest,
    ):
        handoffs[hr["target_ref"]] = hr
    # Only un-handoffed `do_not_start` counts as cancelled; `stop` without a handoff is still running/pending.
    head_clause = (
        " AND (NOT EXISTS (SELECT 1 FROM rg_quest_goal_heads h WHERE h.quest_ref=r.quest_ref) "
        "      OR r.sequence <= (SELECT h.current_sequence FROM rg_quest_goal_heads h WHERE h.quest_ref=r.quest_ref))"
        if "rg_quest_goal_heads" in tables
        else ""
    )
    do_not_start_intents = {}
    for ir in _rows(
        db,
        f"""SELECT i.work_ref,i.intent_ref,i.decision_kind,i.decision_hash
        FROM rg_goal_work_intents i
        JOIN rg_quest_goal_revisions r ON r.revision_ref=i.revision_ref
        WHERE r.quest_ref=:quest AND i.decision_kind='do_not_start'{head_clause}
        ORDER BY r.sequence, i.created_at, i.intent_ref""",
        quest,
    ):
        do_not_start_intents[_strip_target_prefix(str(ir["work_ref"] or ""))] = ir

    lifecycles: dict[str, dict] = {}
    if "ar_target_root_lifecycles" in tables:
        for lr in _rows(
            db,
            """SELECT lc.target_ref, lc.lifecycle_ref, lc.status, lc.cancel_reason
            FROM ar_target_root_lifecycles lc
            JOIN rg_targets t ON t.target_ref=lc.target_ref
            JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref
            WHERE g.quest_ref=:quest
            ORDER BY lc.created_at ASC, lc.lifecycle_ref ASC""",
            quest,
        ):
            lifecycles[str(lr["target_ref"])] = dict(lr)

    running_frontier: set[str] = set()
    if "ar_target_frontier_entries" in tables:
        for fr in _rows(
            db,
            """SELECT fe.target_ref
            FROM ar_target_frontier_entries fe
            JOIN rg_targets t ON t.target_ref=fe.target_ref
            JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref
            WHERE g.quest_ref=:quest AND fe.state='running'""",
            quest,
        ):
            running_frontier.add(str(fr["target_ref"]))

    declined_auths: dict[str, dict] = {}
    if {"owner_human_requests", "owner_human_request_dispositions", "owner_human_request_evaluations"} <= tables:
        target_set = {str(r["target_ref"]) for r in rows}
        if target_set:
            for ar in db.execute(
                text(
                    "SELECT r.request_ref, r.status, d.decision, e.reason_code, r.obligation, r.business_purpose, "
                    "COALESCE(json_extract(r.target_assertion_json, '$.condition.target_ref'), "
                    "         json_extract(r.target_assertion_json, '$.target_ref')) AS target_ref "
                    "FROM owner_human_requests r "
                    "LEFT JOIN owner_human_request_dispositions d ON d.request_ref = r.request_ref "
                    "LEFT JOIN owner_human_request_evaluations e ON e.evaluation_ref = d.evaluation_ref "
                    "WHERE r.kind = 'capability_authorization' "
                    "AND (r.quest_ref = :quest OR r.quest_ref IS NULL) "
                    "ORDER BY r.is_current ASC, r.revision ASC, r.created_at ASC"
                ),
                {"quest": quest},
            ).mappings().all():
                tref = ar["target_ref"]
                if not isinstance(tref, str) or tref not in target_set:
                    continue
                is_declined = (
                    str(ar["status"]) == "declined"
                    or str(ar["decision"] or "") == "declined"
                    or (
                        str(ar["status"]) == "unsatisfied"
                        and str(ar["reason_code"] or "")
                        in {"human_declined_exact_obligation", "target_authorization_declined"}
                    )
                )
                if is_declined:
                    declined_auths[tref] = {
                        "request_ref": str(ar["request_ref"]),
                        "reason": str(ar["business_purpose"] or ar["obligation"] or "")
                        or "High-risk authorization declined by human.",
                    }
                else:
                    declined_auths.pop(tref, None)

    result = defaultdict(list)
    for r in rows:
        t = r["target_ref"]
        scope = {"target_ref": t, "spec_hash": r["spec_hash"], "question_ref": r["question_ref"]}
        admission = {
            k: r[k] for k in ("graph_ref", "request_ref", "initial_ref", "initial_hash", "append_ref", "append_hash")
        }
        lc = lifecycles.get(t)
        lc_status = str(lc.get("status") or "").lower() if lc else ""
        live_status = "running" if (lc_status in {"running", "finalizing"} or t in running_frontier) else "pending"
        sources = [
            _source(
                t,
                "工作目标与背景",
                "target",
                plan_hash=r["plan_document_hash"],
                _live_status=live_status,
                **admission,
                **scope,
            )
        ]
        if r["commit_ref"]:
            sources.append(
                _source(
                    r["commit_ref"],
                    "已接纳工作结果与研究笔记",
                    "result",
                    manifest_ref=r["manifest_ref"],
                    result_hash=r["result_document_hash"],
                    **scope,
                )
            )
        else:
            hm = handoffs.get(t)
            if hm is not None:
                try:
                    parsed_hm = json.loads(hm["handoff_json"])
                    term = parsed_hm.get("terminal") if isinstance(parsed_hm, dict) else None
                except (TypeError, ValueError):
                    term = None
                classified = _classify_handoff_terminal(term, hm["semantic_barrier_fact_ref"])
                if classified == "semantic_barrier":
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "科学障碍说明",
                            "barrier",
                            terminal_status="semantic_barrier",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            semantic_barrier_fact_ref=hm["semantic_barrier_fact_ref"],
                            **scope,
                        )
                    )
                elif classified == "technical_blocker":
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "执行故障阻塞记录",
                            "barrier",
                            terminal_status="technical_blocker",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            **scope,
                        )
                    )
                elif classified == "goal_disposition":
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "目标调整停机记录",
                            "goal_disposition",
                            terminal_status="cancelled",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            **scope,
                        )
                    )
                elif classified == "cancelled":
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "任务取消记录",
                            "cancelled",
                            terminal_status="cancelled",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            **scope,
                        )
                    )
            elif t in do_not_start_intents:
                ir = do_not_start_intents[t]
                sources.append(
                    _source(
                        ir["intent_ref"],
                        "目标调整停机记录",
                        "goal_disposition",
                        intent_ref=ir["intent_ref"],
                        decision_kind=ir["decision_kind"],
                        decision_hash=ir["decision_hash"],
                        **scope,
                    )
                )
            elif t in declined_auths:
                auth_info = declined_auths[t]
                sources.append(
                    _source(
                        auth_info["request_ref"],
                        "高风险授权拒绝记录",
                        "cancelled",
                        auth_request_ref=auth_info["request_ref"],
                        barrier_kind="authorization_declined",
                        barrier_reason=auth_info["reason"],
                        **scope,
                    )
                )
            elif lc is not None and lc_status == "cancelled":
                sources.append(
                    _source(
                        f"lifecycle:{lc['lifecycle_ref']}",
                        "任务取消记录",
                        "cancelled",
                        lifecycle_ref=lc["lifecycle_ref"],
                        lifecycle_status="cancelled",
                        barrier_reason=lc.get("cancel_reason"),
                        **scope,
                    )
                )
            elif lc is not None and lc_status == "failed":
                sources.append(
                    _source(
                        f"lifecycle:{lc['lifecycle_ref']}",
                        "执行故障阻塞记录",
                        "barrier",
                        terminal_status="technical_blocker",
                        lifecycle_ref=lc["lifecycle_ref"],
                        lifecycle_status="failed",
                        **scope,
                    )
                )
        result[r["cycle_ref"]].append((t, sources))
    return result
