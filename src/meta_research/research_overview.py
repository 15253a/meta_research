from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.accepted_research import AcceptedResearchReader


STAGES = ("idea", "plan", "bundle", "reasoning")
SCHEMA = "meta-research/research-overview/v1"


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
        result["reader"] = {"operation": "research_memory.content.read", "args": {
            "source_ref": commit.commit_ref if artifact["stage"] == "bundle" else source["content_ref"],
            "version_ref": commit.receipt.payload_hash if artifact["stage"] == "bundle" else source["content_hash"],
        }}
        fields = {
            "plan": ("bundle_disposition", "source_bindings", "selected_evidence_bindings",
                     "evidence_reuse_set", "coverage", "gap_set", "experiment_briefs"),
            "bundle": ("disposition", "target_outcomes", "realized_experiment_keys", "blocker_refs",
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
                        or accepted.plan_document.get("experiment_briefs") != []
                        or accepted.plan_document.get("bundle_disposition") != "no_new_experiment_required"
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
