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
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_notes import manifest_research_notes, read_note_body
from meta_research.research_overview import ResearchOverviewReader, STAGES
from meta_research.root_session_observations import RootSessionObservations
from meta_research.runtime_status import RuntimeStatusReader, project_worker_health
from meta_research.target_result_summary import project_target_display_summary


_PUBLIC_BYTES = 65536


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
        (s["ref"], {k: v for k, v in s["binding"].items() if k not in {"start", "end"}})
        for s in sources
        if s["binding"].get("kind") not in {"public", "session", "gap"}
    ]
    all_revisions = [
        (s["ref"], {k: v for k, v in s["binding"].items() if k not in {"start", "end"}})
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


def _strip_non_recorder_readers(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if (
                isinstance(v, dict)
                and isinstance(v.get("operation_id"), str)
                and v["operation_id"] != "recorder_sources.read"
            ):
                continue
            out[k] = _strip_non_recorder_readers(v)
        return out
    if isinstance(value, list):
        return [_strip_non_recorder_readers(item) for item in value]
    return value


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
            "human_collaboration.quest_completion_decided",
            "research_graph.quest_completion_accepted",
            "advancement_engine.quest_ended",
            "advancement_engine.foreground_control_completed",
            "agent_runtime.human_request_task_resumed",
            "agent_runtime.paused_bundle_checkpoint_resumed",
        }
        with self.database.read_snapshot() as db:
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
                elif isinstance(payload.get("anchor_ref"), str) and payload["anchor_ref"].startswith("quest:"):
                    quests.add(payload["anchor_ref"])
                elif isinstance(payload.get("submission_ref"), str) and payload["submission_ref"]:
                    rec = db.execute(
                        text("SELECT receiver_json, anchor_ref FROM hc_work_material_submissions WHERE submission_ref=:ref"),
                        {"ref": payload["submission_ref"]},
                    ).first()
                    if rec is not None:
                        try:
                            recv = json.loads(rec.receiver_json)
                        except (TypeError, ValueError):
                            recv = {}
                        q = recv.get("quest_ref") if isinstance(recv, dict) else None
                        if isinstance(q, str) and q:
                            quests.add(q)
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
            targets = _target_bindings(db, quest_ref)
            progress, gaps = self._progress(quest_ref, foreground) if foreground else ({}, {})
            question_sources = _question_bindings(db, quest_ref)
            goal_revisions = _goal_revision_bindings(db, quest_ref)
            human_guidances = _human_guidance_bindings(db, quest_ref)
            completion_decisions = _completion_decision_bindings(db, quest_ref)
            grouped = defaultdict(list)
            for ordinal, cycle in enumerate(cycles, 1):
                c, q = cycle["cycle_ref"], cycle["question_ref"]
                position = None
                if cycle["cycle_position_json"] is not None:
                    try:
                        position = json.loads(cycle["cycle_position_json"])
                        validate_cycle_position(position, cycle_ref=c)
                    except (ValueError, TypeError) as error:
                        raise OwnerConflict("timeline_summary_cycle_position_invalid") from error
                identity = _source(c, "本轮研究重点", "cycle", cycle_ref=c,
                                   question_ref=q, ordinal=ordinal, cycle_position=position)
                target_nodes = []
                for target, sources in targets[c]:
                    target_nodes.append(
                        _node(
                            f"target:{c}:{target}",
                            "target",
                            quest_ref,
                            q,
                            [*sources, *progress.get(("target", target), [])],
                            gaps=gaps.get(("target", target), ()),
                            cycle_ref=c,
                            stage="bundle",
                            target_ref=target,
                        )
                    )
                stage_nodes = []
                reassessment_pending = c in reassessment_cycles
                for stage in STAGES:
                    current = None
                    if foreground and (foreground["cycle_ref"], foreground["stage"]) == (c, stage):
                        current = {k: foreground.get(k) for k in ("stage", "epoch", "status", "grant_status")}
                    key = f"stage:{c}:{stage}"
                    refs = artifacts[c, stage]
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
            questions = {
                q: _node("question:" + q, "question", quest_ref, q, [source], [g[0] for g in grouped[q]])
                for q, source in question_sources.items()
            }
            nodes = []
            by_cycle = {g[0]["cycle_ref"]: g for groups in grouped.values() for g in groups}
            for cycle in cycles:
                question = questions.pop(cycle["question_ref"], None)
                if question:
                    nodes.append(question)
                nodes.extend(by_cycle[cycle["cycle_ref"]])
            nodes.extend(questions.values())  # Accepted Questions that have no Cycle yet.
            return _strip_internal(nodes)

    def inline_research_facts(self, quest_ref: str, nodes: list[dict]) -> dict[str, dict]:
        """Build bounded deterministic `research_facts` for a batch of Recorder nodes.

        Called only when actually dispatching a batch to the Recorder LLM (never during
        the O(1) scan loop in `read()`). Reuses `ResearchOverviewReader`,
        `target_result_summary.project_target_display_summary`, and health-enriched
        `RuntimeStatusReader` as the single source of truth.
        """
        if not nodes:
            return {}
        try:
            with self.database.read_snapshot():
                overview = self.overview._query_once(quest_ref)
                runtime_status = RuntimeStatusReader(self.database).query()
        except Exception:
            return {}

        health_fn = self._health_provider or getattr(self.runtime, "_worker_health_provider", None)
        health_payload = None
        if callable(health_fn):
            try:
                health_payload = health_fn()
            except Exception:
                health_payload = None
        elif hasattr(self.runtime, "query_target_root_readiness"):
            try:
                readiness_check = self.runtime.query_target_root_readiness()
                if isinstance(readiness_check, dict):
                    health_payload = {"checks": [readiness_check]}
            except Exception:
                health_payload = None
        if isinstance(health_payload, dict):
            project_worker_health(runtime_status, health_payload)

        cycles_by_ref = {
            item["cycle_ref"]: item
            for item in overview.get("cycles", [])
            if isinstance(item, dict) and isinstance(item.get("cycle_ref"), str)
        }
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

        from meta_research.target_outcome_card import project_target_outcome_card

        # Batch-project canonical #04a TargetOutcomeCards (all 4+2 states) + BundleReports + Reasoning 6-field
        # within a single read snapshot.
        batch_sources_by_node_key: dict[str, set[str]] = {}
        frozen_targets_by_ref: dict[str, dict] = {}
        for node in nodes:
            nkey = node.get("node_key")
            raw_sources = node.get("sources") if isinstance(node.get("sources"), list) else []
            if isinstance(nkey, str) and nkey:
                batch_sources_by_node_key[nkey] = {
                    str(s["ref"])
                    for s in raw_sources
                    if isinstance(s, dict)
                    and isinstance(s.get("ref"), str)
                    and s.get("binding", {}).get("kind") != "gap"
                }
            if node.get("kind") == "target" and isinstance(node.get("target_ref"), str) and node["target_ref"]:
                t_ref_f = str(node["target_ref"])
                f_info: dict = {
                    "node_key": nkey,
                    "commit_ref": None,
                    "handoff_manifest_ref": None,
                    "intent_ref": None,
                    "decision_kind": None,
                    "has_session": False,
                }
                for s in raw_sources:
                    if not isinstance(s, dict) or not isinstance(s.get("binding"), dict):
                        continue
                    b = s["binding"]
                    bkind = b.get("kind")
                    if bkind == "result" and isinstance(s.get("ref"), str):
                        f_info["commit_ref"] = str(s["ref"])
                    elif bkind in {"barrier", "technical_blocker", "goal_disposition"}:
                        if isinstance(b.get("handoff_manifest_ref"), str) and b["handoff_manifest_ref"]:
                            f_info["handoff_manifest_ref"] = str(b["handoff_manifest_ref"])
                        elif isinstance(b.get("intent_ref"), str) and b["intent_ref"]:
                            f_info["intent_ref"] = str(b["intent_ref"])
                            f_info["decision_kind"] = b.get("decision_kind")
                    elif bkind == "session":
                        f_info["has_session"] = True
                frozen_targets_by_ref[t_ref_f] = f_info

        def _rewrite_card_for_recorder(
            card: dict,
            *,
            preferred_node_key: str | None,
            commit_ref: str | None = None,
            handoff_manifest_ref: str | None = None,
        ) -> dict:
            out_card = dict(card)
            t_ref_c = str(out_card.get("target_ref") or "")
            candidate_nodes: list[str] = []
            if preferred_node_key and preferred_node_key in batch_sources_by_node_key:
                candidate_nodes.append(preferred_node_key)
            f_entry = frozen_targets_by_ref.get(t_ref_c)
            if f_entry and isinstance(f_entry.get("node_key"), str) and f_entry["node_key"] not in candidate_nodes:
                if f_entry["node_key"] in batch_sources_by_node_key:
                    candidate_nodes.append(f_entry["node_key"])

            def _resolve_reader(source_candidates: tuple[str | None, ...]) -> dict | None:
                for nk in candidate_nodes:
                    allowed = batch_sources_by_node_key.get(nk, set())
                    for sref in source_candidates:
                        if isinstance(sref, str) and sref and sref in allowed:
                            return {
                                "operation_id": "recorder_sources.read",
                                "arguments": {"node_key": nk, "source_ref": sref},
                            }
                return None

            detail_r = _resolve_reader((commit_ref, handoff_manifest_ref, t_ref_c))
            if detail_r is not None:
                out_card["detail_reader"] = detail_r
            else:
                out_card.pop("detail_reader", None)

            if isinstance(out_card.get("barrier"), dict):
                barrier_copy = dict(out_card["barrier"])
                ho_r = _resolve_reader((handoff_manifest_ref,))
                if ho_r is not None:
                    barrier_copy["handoff_reader"] = ho_r
                else:
                    barrier_copy.pop("handoff_reader", None)
                out_card["barrier"] = barrier_copy
            return _strip_non_recorder_readers(out_card)

        target_cards_by_cycle: dict[str, list[dict]] = defaultdict(list)
        target_cards_by_ref: dict[str, dict] = {}
        target_meta_by_ref: dict[str, tuple[str | None, str | None]] = {}
        bundle_reports_by_cycle: dict[str, dict] = {}
        try:
            with self.database.read_snapshot() as conn:
                existing_tables = {
                    str(r[0])
                    for r in conn.execute(
                        text(
                            "SELECT name FROM sqlite_master WHERE type='table' "
                            "AND name IN ('rg_targets','rg_target_graphs','rg_target_commits','ae_cycles',"
                            "'ar_target_handoff_manifests','ar_target_root_lifecycles','ar_target_launches',"
                            "'rg_goal_work_intents','rg_quest_goal_revisions','ar_bundle_reports','ae_stage_run_requests')"
                        )
                    ).all()
                }
                if {"rg_targets", "rg_target_graphs", "ae_cycles"} <= existing_tables:
                    t_rows = conn.execute(
                        text(
                            "SELECT t.target_ref, t.target_key, g.cycle_ref "
                            "FROM rg_targets t "
                            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                            "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                            "WHERE g.quest_ref = :quest AND c.quest_ref = :quest "
                            "ORDER BY c.created_at ASC, t.ordinal ASC, t.target_ref ASC"
                        ),
                        {"quest": quest_ref},
                    ).mappings().all()
                    commits_map: dict[str, str] = {}
                    if "rg_target_commits" in existing_tables:
                        for row in conn.execute(
                            text(
                                "SELECT tc.target_ref, tc.commit_ref FROM rg_target_commits tc "
                                "JOIN rg_targets t ON t.target_ref = tc.target_ref "
                                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                                "WHERE g.quest_ref = :quest"
                            ),
                            {"quest": quest_ref},
                        ).mappings().all():
                            commits_map[str(row["target_ref"])] = str(row["commit_ref"])
                    handoffs_map: dict[str, dict] = {}
                    handoffs_by_manifest_ref: dict[str, dict] = {}
                    if "ar_target_handoff_manifests" in existing_tables:
                        for row in conn.execute(
                            text(
                                "SELECT hm.target_ref, hm.manifest_ref, hm.handoff_json "
                                "FROM ar_target_handoff_manifests hm "
                                "JOIN rg_targets t ON t.target_ref = hm.target_ref "
                                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                                "WHERE g.quest_ref = :quest "
                                "ORDER BY hm.published_at ASC, hm.rowid ASC"
                            ),
                            {"quest": quest_ref},
                        ).mappings().all():
                            row_d = dict(row)
                            handoffs_map[str(row["target_ref"])] = row_d
                            handoffs_by_manifest_ref[str(row["manifest_ref"])] = row_d
                    intents_map: dict[str, str] = {}
                    if {"rg_goal_work_intents", "rg_quest_goal_revisions"} <= existing_tables:
                        for row in conn.execute(
                            text(
                                "SELECT i.work_ref, i.decision_kind FROM rg_goal_work_intents i "
                                "JOIN rg_quest_goal_revisions r ON r.revision_ref = i.revision_ref "
                                "WHERE r.quest_ref = :quest AND i.decision_kind IN ('stop', 'do_not_start') "
                                "ORDER BY i.created_at ASC, i.intent_ref ASC"
                            ),
                            {"quest": quest_ref},
                        ).mappings().all():
                            raw_wref = str(row["work_ref"])
                            norm_tref = raw_wref[len("target:"):] if raw_wref.startswith("target:") else raw_wref
                            intents_map[norm_tref] = str(row["decision_kind"])
                    for tr in t_rows:
                        t_ref = str(tr["target_ref"])
                        c_ref = str(tr["cycle_ref"])
                        frozen_info = frozen_targets_by_ref.get(t_ref)
                        if frozen_info is not None:
                            commit_ref = frozen_info["commit_ref"]
                            hm_ref = frozen_info["handoff_manifest_ref"]
                            ho = handoffs_by_manifest_ref.get(hm_ref) if hm_ref else None
                            term_payload = None
                            if ho is not None and commit_ref is None:
                                try:
                                    parsed_ho = json.loads(str(ho.get("handoff_json") or "{}"))
                                    if isinstance(parsed_ho, dict) and isinstance(parsed_ho.get("terminal"), dict):
                                        term_payload = parsed_ho["terminal"]
                                except (TypeError, ValueError):
                                    term_payload = None
                            extra_kwargs: dict = {}
                            use_graph = self.owners.research_graph
                            if commit_ref is None and term_payload is None:
                                if frozen_info["intent_ref"] and frozen_info["decision_kind"] == "do_not_start":
                                    extra_kwargs.update(
                                        status="cancelled",
                                        barrier_kind="goal_cancelled",
                                        barrier_origin="system",
                                    )
                                else:
                                    # Frozen target node had no terminal source at scan cut:
                                    # do NOT pull newer post-scan commits/handoffs from live DB!
                                    extra_kwargs["status"] = "running" if frozen_info["has_session"] else "pending"
                                    use_graph = None
                        else:
                            commit_ref = commits_map.get(t_ref)
                            ho = handoffs_map.get(t_ref)
                            term_payload = None
                            hm_ref = None
                            if ho is not None and commit_ref is None:
                                hm_ref = str(ho["manifest_ref"])
                                try:
                                    parsed_ho = json.loads(str(ho.get("handoff_json") or "{}"))
                                    if isinstance(parsed_ho, dict) and isinstance(parsed_ho.get("terminal"), dict):
                                        term_payload = parsed_ho["terminal"]
                                except (TypeError, ValueError):
                                    term_payload = None
                            extra_kwargs = {}
                            use_graph = self.owners.research_graph
                            if commit_ref is None and term_payload is None and intents_map.get(t_ref) == "do_not_start":
                                extra_kwargs.update(
                                    status="cancelled",
                                    barrier_kind="goal_cancelled",
                                    barrier_origin="system",
                                )
                        card = project_target_outcome_card(
                            use_graph,
                            target_ref=t_ref,
                            profile="recorder",
                            commit_ref=commit_ref,
                            terminal=term_payload,
                            label=str(tr["target_key"]),
                            handoff_manifest_ref=hm_ref,
                            connection=conn if use_graph is not None else None,
                            **extra_kwargs,
                        )
                        if active_revision and active_revision.get("target_ref") == t_ref:
                            card["submission_revision"] = active_revision
                        target_meta_by_ref[t_ref] = (commit_ref, hm_ref)
                        target_cards_by_cycle[c_ref].append(card)
                        target_cards_by_ref[t_ref] = card
                if {"ar_bundle_reports", "ae_stage_run_requests"} <= existing_tables:
                    for br in conn.execute(
                        text(
                            "SELECT r.cycle_ref, p.report_ref, p.report_json "
                            "FROM ar_bundle_reports p "
                            "JOIN ae_stage_run_requests r ON r.request_ref = p.request_ref "
                            "WHERE r.quest_ref = :quest "
                            "ORDER BY r.epoch ASC, p.ordinal ASC, p.rowid ASC"
                        ),
                        {"quest": quest_ref},
                    ).mappings().all():
                        try:
                            rdoc = json.loads(str(br["report_json"] or "{}"))
                        except (TypeError, ValueError):
                            rdoc = {}
                        if isinstance(rdoc, dict):
                            bundle_reports_by_cycle[str(br["cycle_ref"])] = {
                                "bundle_report_ref": str(br["report_ref"]),
                                "formal_plan_ref": rdoc.get("formal_plan_ref"),
                                "brief_reports": rdoc.get("brief_reports") or [],
                                "notes": rdoc.get("notes"),
                                "escalation": rdoc.get("escalation"),
                            }
        except Exception:
            pass

        def _extract_bundle_facts(cycle_dict: dict, cycle_ref_key: str) -> dict | None:
            stages = cycle_dict.get("stages") if isinstance(cycle_dict.get("stages"), dict) else {}
            b_arts = stages.get("bundle") if isinstance(stages.get("bundle"), list) else []
            for art in reversed(b_arts):
                if isinstance(art, dict) and art.get("status") in {"accepted", "report_accepted"} and isinstance(art.get("content"), dict):
                    c = art["content"]
                    return {
                        "formal_plan_ref": c.get("formal_plan_ref"),
                        "brief_reports": c.get("brief_reports") or [],
                        "notes": c.get("notes"),
                        "escalation": c.get("escalation"),
                    }
            return bundle_reports_by_cycle.get(cycle_ref_key)

        def _extract_plan_facts(cycle_dict: dict) -> dict | None:
            stages = cycle_dict.get("stages") if isinstance(cycle_dict.get("stages"), dict) else {}
            p_arts = stages.get("plan") if isinstance(stages.get("plan"), list) else []
            for art in reversed(p_arts):
                if isinstance(art, dict) and art.get("status") == "accepted" and isinstance(art.get("content"), dict):
                    c = art["content"]
                    return {
                        "rationale": c.get("rationale"),
                        "obligations": c.get("obligations", [])[:8],
                        "work_briefs": c.get("work_briefs", [])[:8],
                        "bundle_disposition": c.get("bundle_disposition"),
                        "no_new_work_required": bool(c.get("work_briefs") == [] or c.get("bundle_disposition") == "no_new_work_required"),
                    }
            return cycle_dict.get("plan")

        def _extract_reasoning_facts(cycle_dict: dict) -> dict | None:
            stages = cycle_dict.get("stages") if isinstance(cycle_dict.get("stages"), dict) else {}
            r_arts = stages.get("reasoning") if isinstance(stages.get("reasoning"), list) else []
            for art in reversed(r_arts):
                if isinstance(art, dict) and art.get("status") == "accepted" and isinstance(art.get("content"), dict):
                    c = art["content"]
                    out_r = {
                        k: c.get(k)
                        for k in ("essence", "key_findings", "cruxes", "big_picture", "reframing", "question_impacts")
                        if k in c
                    }
                    if art.get("transition") is not None:
                        out_r["transition"] = art["transition"]
                    if out_r:
                        return out_r
            return cycle_dict.get("reasoning")

        quest_findings = overview.get("findings", {}).get("quest") or []
        facts_by_key: dict[str, dict] = {}
        for node in nodes:
            key = node.get("node_key")
            kind = node.get("kind")
            if not isinstance(key, str) or not key:
                continue
            cycle_ref = node.get("cycle_ref")
            cycle = cycles_by_ref.get(cycle_ref) if isinstance(cycle_ref, str) else None
            is_fg_cycle = bool(same_quest_fg and fg.get("cycle_ref") == cycle_ref)

            if kind == "question":
                q_ref = node.get("question_ref")
                q_cycles = [c for c in overview.get("cycles", []) if c.get("question_ref") == q_ref]
                q_findings = [
                    {
                        k: v
                        for k, v in {
                            "cycle_ordinal": f.get("cycle_ordinal"),
                            "text_field": f.get("text_field"),
                            "text": f.get("text"),
                        }.items()
                        if v is not None
                    }
                    for f in quest_findings
                    if isinstance(f, dict) and f.get("question_ref") == q_ref
                ][:3]
                facts_by_key[key] = {
                    "cycle_count": len(q_cycles),
                    "latest_findings": q_findings,
                }
            elif kind == "cycle" and cycle is not None:
                c_targets = [
                    _rewrite_card_for_recorder(
                        c,
                        preferred_node_key=key,
                        commit_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[0],
                        handoff_manifest_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[1],
                    )
                    for c in target_cards_by_cycle.get(cycle_ref, [])
                ]
                idea_info = cycle.get("idea") if isinstance(cycle.get("idea"), dict) else {}
                plan_facts = _extract_plan_facts(cycle)
                bundle_facts = _extract_bundle_facts(cycle, cycle_ref)
                reasoning_facts = _extract_reasoning_facts(cycle)
                entry: dict = {
                    "ordinal": cycle.get("ordinal"),
                    "idea": {
                        "kind": idea_info.get("kind"),
                        "no_viable": idea_info.get("no_viable"),
                        "recommendation": idea_info.get("recommendation"),
                        "candidates": [
                            {"title": c.get("title"), "summary": c.get("summary")}
                            for c in (idea_info.get("candidates") or [])[:6]
                            if isinstance(c, dict)
                        ],
                    },
                    "plan": plan_facts,
                    "targets": c_targets[:6],
                    "reasoning": reasoning_facts,
                }
                if bundle_facts is not None:
                    entry["bundle"] = bundle_facts
                if len(c_targets) > 6:
                    entry["targets_total"] = len(c_targets)
                    entry["targets_truncated"] = True
                if is_fg_cycle and runtime_blocker:
                    entry["active_blocker"] = runtime_blocker
                facts_by_key[key] = entry
            elif kind == "stage" and cycle is not None:
                stage = node.get("stage")
                entry = {}
                if stage == "idea":
                    entry["idea"] = cycle.get("idea")
                elif stage == "plan":
                    entry["plan"] = _extract_plan_facts(cycle)
                elif stage == "bundle":
                    all_targets = [
                        _rewrite_card_for_recorder(
                            c,
                            preferred_node_key=key,
                            commit_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[0],
                            handoff_manifest_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[1],
                        )
                        for c in target_cards_by_cycle.get(cycle_ref, [])
                    ]
                    entry["targets"] = all_targets[:8]
                    if len(all_targets) > 8:
                        entry["targets_total"] = len(all_targets)
                        entry["targets_truncated"] = True
                    plan_facts = _extract_plan_facts(cycle)
                    if isinstance(plan_facts, dict):
                        entry["work_briefs"] = (plan_facts.get("work_briefs") or [])[:6]
                    bundle_facts = _extract_bundle_facts(cycle, cycle_ref)
                    if bundle_facts is not None:
                        entry["bundle"] = bundle_facts
                elif stage == "reasoning":
                    entry["reasoning"] = _extract_reasoning_facts(cycle)
                    entry["targets"] = [
                        _rewrite_card_for_recorder(
                            c,
                            preferred_node_key=key,
                            commit_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[0],
                            handoff_manifest_ref=target_meta_by_ref.get(str(c.get("target_ref") or ""), (None, None))[1],
                        )
                        for c in target_cards_by_cycle.get(cycle_ref, [])[:6]
                    ]
                if is_fg_cycle and runtime_blocker and str(fg.get("stage") or "").lower() == stage:
                    entry["active_blocker"] = runtime_blocker
                if entry:
                    facts_by_key[key] = entry
            elif kind == "target" and cycle is not None:
                t_ref = node.get("target_ref")
                matched = target_cards_by_ref.get(t_ref) if isinstance(t_ref, str) else None
                if matched is not None:
                    tfacts = _rewrite_card_for_recorder(
                        matched,
                        preferred_node_key=key,
                        commit_ref=target_meta_by_ref.get(str(t_ref), (None, None))[0],
                        handoff_manifest_ref=target_meta_by_ref.get(str(t_ref), (None, None))[1],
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
        return facts_by_key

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
                return {k: v for k, v in b.items() if k != "kind"}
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
            if kind in {"target", "result", "barrier", "technical_blocker", "goal_disposition"}:
                return self._read_target(quest_ref, source_ref, b)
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
                from pathlib import Path
                from meta_research.work_materials import scope_material_alias_map

                row = db.execute(
                    text("SELECT guidance_json, guidance_hash, revision, status FROM hc_soft_constraints "
                         "WHERE constraint_ref=:ref"),
                    {"ref": b["constraint_ref"]},
                ).first()
                if row is None or row.guidance_hash != b["guidance_hash"]:
                    raise OwnerConflict("timeline_summary_human_guidance_invalid")
                guidance = json.loads(row.guidance_json)
                mat_rows = db.execute(
                    text("SELECT r.reference_ref, r.selection_json FROM hc_work_material_references r "
                         "JOIN hc_work_material_submissions s USING (submission_ref) "
                         "WHERE s.anchor_kind='guidance' AND s.anchor_ref=:ref AND s.state='ready' "
                         "AND r.visible_to_agents = 1 "
                         "ORDER BY s.created_at, r.ordinal"),
                    {"ref": b["constraint_ref"]},
                ).all()
                alias_map = scope_material_alias_map(db, quest_ref=quest_ref) if mat_rows else {}
                materials = []
                for mr in mat_rows:
                    alias = alias_map.get(mr.reference_ref)
                    if alias is None:
                        continue
                    sel = json.loads(mr.selection_json) if mr.selection_json else {}
                    raw_path = sel.get("absolute_path") if isinstance(sel, dict) else None
                    entry_mat = {
                        "material_key": alias,
                        "reference_ref": alias,
                        "kind": sel.get("kind") if isinstance(sel, dict) else None,
                    }
                    if isinstance(raw_path, str) and raw_path:
                        entry_mat["name"] = Path(raw_path).name
                    materials.append(entry_mat)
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
        if artifact is None or artifact["status"] == "unavailable":
            raise OwnerConflict(
                ((artifact or {}).get("reason") or {}).get("code", "timeline_stage_artifact_unavailable")
            )
        if artifact["source"]["outcome_ref"] != b["outcome_ref"] or (
            b.get("report_hash") and artifact["source"]["content_hash"] != b["report_hash"]
        ):
            raise OwnerConflict("timeline_stage_artifact_drift")
        return artifact

    def _read_target(self, quest, source_ref, b):
        from meta_research.target_outcome_card import project_target_outcome_card

        target = b["target_ref"]
        with self.database.read() as db:
            row = db.execute(
                text(
                    "SELECT t.spec_hash, g.plan_document_hash, g.graph_ref, g.request_ref "
                    "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref=g.cycle_ref WHERE g.quest_ref=:quest AND c.quest_ref=:quest "
                    "AND c.question_ref=:question AND t.target_ref=:target"
                ),
                {"quest": quest, "question": b["question_ref"], "target": target},
            ).first()
        if row is None or row.spec_hash != b["spec_hash"]:
            raise OwnerConflict("timeline_summary_target_binding_invalid")
        if b["kind"] == "target":
            row_ok = (row.plan_document_hash, row.graph_ref, row.request_ref) == (
                b["plan_hash"],
                b["graph_ref"],
                b["request_ref"],
            )
            context = (
                self.runtime.target_run_authorities.research_graph.query_target_research_context(
                    target_ref=target
                )
                if row_ok
                else {}
            )
            ctx_ok = (
                row_ok
                and (
                    context.get("target_ref"),
                    context.get("question_ref"),
                    context.get("graph_ref"),
                    context.get("stage_request_ref"),
                )
                == (target, b["question_ref"], b["graph_ref"], b["request_ref"])
                and ("plan_document_hash" not in context or context["plan_document_hash"] == b["plan_hash"])
            )
            if not ctx_ok:
                raise OwnerConflict("timeline_summary_target_context_binding_invalid")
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
        if b["kind"] in {"barrier", "technical_blocker"}:
            with self.database.read() as db:
                hm = db.execute(
                    text("SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                         "WHERE manifest_ref=:ref AND target_ref=:target"),
                    {"ref": b["handoff_manifest_ref"], "target": target},
                ).first()
            if hm is None or hm.handoff_hash != b["handoff_hash"]:
                raise OwnerConflict("timeline_summary_target_barrier_binding_invalid")
            handoff = json.loads(hm.handoff_json)
            card = project_target_outcome_card(
                self.owners.research_graph,
                target_ref=target,
                profile="recorder",
                terminal=handoff.get("terminal"),
                handoff_manifest_ref=b["handoff_manifest_ref"],
            )
            barrier_doc = (
                {k: v for k, v in card["barrier"].items() if k != "handoff_reader"}
                if isinstance(card.get("barrier"), dict)
                else card.get("barrier")
            )
            return {
                "target_ref": target,
                "handoff_manifest_ref": b["handoff_manifest_ref"],
                "status": card["status"],
                "barrier": barrier_doc,
            }
        if b["kind"] == "goal_disposition":
            if b.get("handoff_manifest_ref"):
                with self.database.read() as db:
                    hm = db.execute(
                        text("SELECT handoff_json, handoff_hash FROM ar_target_handoff_manifests "
                             "WHERE manifest_ref=:ref AND target_ref=:target"),
                        {"ref": b["handoff_manifest_ref"], "target": target},
                    ).first()
                if hm is None or hm.handoff_hash != b["handoff_hash"]:
                    raise OwnerConflict("timeline_summary_target_disposition_binding_invalid")
                handoff = json.loads(hm.handoff_json)
                card = project_target_outcome_card(
                    self.owners.research_graph,
                    target_ref=target,
                    profile="recorder",
                    terminal=handoff.get("terminal"),
                    handoff_manifest_ref=b["handoff_manifest_ref"],
                )
                barrier_doc = _strip_non_recorder_readers(card.get("barrier"))
                return {
                    "target_ref": target,
                    "handoff_manifest_ref": b["handoff_manifest_ref"],
                    "status": card["status"],
                    "barrier": barrier_doc,
                }
            with self.database.read() as db:
                intent = db.execute(
                    text("SELECT decision_kind, decision_json, decision_hash FROM rg_goal_work_intents "
                         "WHERE intent_ref=:ref AND work_ref IN (:target, :prefixed)"),
                    {"ref": b["intent_ref"], "target": target, "prefixed": f"target:{target}"},
                ).first()
            if intent is None or intent.decision_hash != b["decision_hash"]:
                raise OwnerConflict("timeline_summary_target_disposition_binding_invalid")
            return {
                "target_ref": target,
                "intent_ref": b["intent_ref"],
                "status": "cancelled" if intent.decision_kind == "do_not_start" else "stop_requested",
                "decision_kind": intent.decision_kind,
                "decision": json.loads(intent.decision_json),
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
        try:
            outcome_summary = _strip_non_recorder_readers(
                project_target_outcome_card(
                    self.owners.research_graph,
                    target_ref=target,
                    profile="recorder",
                    commit_ref=source_ref,
                )
            )
        except Exception:
            outcome_summary = _strip_non_recorder_readers(
                project_target_display_summary(
                    self.owners.research_graph,
                    target_ref=target,
                    commit_ref=source_ref,
                    note_max_chars=480,
                )
            )
        result = {
            "commit_ref": source_ref,
            "manifest_ref": b["manifest_ref"],
            "result_summary": outcome_summary,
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
        r_epoch = src.get("epoch")
        if isinstance(c_ref, str) and c_ref in max_reasoning_epoch:
            if not isinstance(r_epoch, int) or max_reasoning_epoch[c_ref] <= r_epoch:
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


def _human_guidance_bindings(db, quest):
    from meta_research.work_materials import scope_material_alias_map

    rows = db.execute(
        text(
            "SELECT constraint_ref, scope_ref, revision, guidance_json, guidance_hash "
            "FROM hc_soft_constraints WHERE status='active' ORDER BY created_at, constraint_ref"
        )
    ).mappings().all()
    matched = []
    for r in rows:
        try:
            guidance = json.loads(r["guidance_json"])
        except (TypeError, ValueError):
            continue
        scope = guidance.get("semantic_scope") if isinstance(guidance, dict) else None
        in_quest = r["scope_ref"] in {quest, f"quest:{quest}"} or (
            isinstance(scope, dict) and scope.get("quest_ref") == quest
        )
        if in_quest:
            matched.append(r)
    if not matched:
        return []
    mat_rows = db.execute(
        text(
            "SELECT s.anchor_ref, r.reference_ref FROM hc_work_material_submissions s "
            "JOIN hc_work_material_references r USING (submission_ref) "
            "WHERE s.anchor_kind='guidance' AND s.state='ready' AND r.visible_to_agents = 1 "
            "ORDER BY s.created_at, r.ordinal"
        )
    ).mappings().all()
    alias_map = scope_material_alias_map(db, quest_ref=quest) if mat_rows else {}
    materials_by_constraint: dict[str, list[str]] = defaultdict(list)
    for mr in mat_rows:
        alias = alias_map.get(mr["reference_ref"])
        if alias is not None:
            materials_by_constraint[mr["anchor_ref"]].append(alias)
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


def _target_bindings(db, quest):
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
        WHERE g.quest_ref=:quest
        ORDER BY hm.published_at ASC, hm.rowid ASC""",
        quest,
    ):
        handoffs[hr["target_ref"]] = hr
    intents = {}
    for ir in _rows(
        db,
        """SELECT i.work_ref,i.intent_ref,i.decision_kind,i.decision_hash
        FROM rg_goal_work_intents i
        JOIN rg_quest_goal_revisions r ON r.revision_ref=i.revision_ref
        WHERE r.quest_ref=:quest AND i.decision_kind = 'do_not_start'
        ORDER BY i.created_at, i.intent_ref""",
        quest,
    ):
        raw_w = str(ir["work_ref"])
        norm_t = raw_w[len("target:"):] if raw_w.startswith("target:") else raw_w
        intents[norm_t] = ir
    result = defaultdict(list)
    for r in rows:
        t = r["target_ref"]
        scope = {"target_ref": t, "spec_hash": r["spec_hash"], "question_ref": r["question_ref"]}
        admission = {
            k: r[k] for k in ("graph_ref", "request_ref", "initial_ref", "initial_hash", "append_ref", "append_hash")
        }
        sources = [
            _source(t, "工作目标与背景", "target", plan_hash=r["plan_document_hash"], **admission, **scope)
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
                term_kind = term.get("kind") if isinstance(term, dict) else None
                if (
                    hm["semantic_barrier_fact_ref"] is not None
                    or term_kind in {"semantic_barrier", "SemanticBarrier"}
                    or (isinstance(term, dict) and "route_dispositions" in term)
                ):
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "科学障碍说明",
                            "barrier",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            semantic_barrier_fact_ref=hm["semantic_barrier_fact_ref"],
                            **scope,
                        )
                    )
                elif (
                    term_kind in {"technical_blocker", "TechnicalBlocker"}
                    or (isinstance(term, dict) and "blocker_ref" in term)
                ):
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "技术执行障碍记录",
                            "technical_blocker",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            **scope,
                        )
                    )
                elif (
                    term_kind in {"goal_work_disposition", "GoalWorkDisposition", "UnlaunchedTargetCancellation"}
                    or (isinstance(term, dict) and ("goal_work_intent_ref" in term or "barrier_kind" in term))
                ):
                    sources.append(
                        _source(
                            hm["manifest_ref"],
                            "目标调整或取消记录",
                            "goal_disposition",
                            handoff_manifest_ref=hm["manifest_ref"],
                            handoff_hash=hm["handoff_hash"],
                            **scope,
                        )
                    )
            elif t in intents:
                ir = intents[t]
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
        result[r["cycle_ref"]].append((t, sources))
    return result
