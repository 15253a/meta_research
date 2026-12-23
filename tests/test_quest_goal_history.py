from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from meta_research.runtime_conditions import (
    read_runtime_conditions,
    read_runtime_conditions_in_transaction,
    save_runtime_conditions,
)
from meta_research.web import create_app
from test_human_guidance_providers import _submit, _tool
from test_harness_target_root_recovery import _signed_fixture_receipt
from test_target_root_finalizer import (
    _admit_independent_target_root,
    _current_bundle_runtime,
)


def test_public_goal_history_preserves_conditions_and_supersession_review(
    tmp_path: Path,
) -> None:
    runtime = _current_bundle_runtime(tmp_path / "history")
    runtime.configure_resident_mcp_endpoint("http://127.0.0.1:8999")
    try:
        target, candidate, formal_plan, admission, handle = _admit_independent_target_root(runtime)
        launch = runtime.owners.agent_runtime.query_admitted_target_launch(
            target.target_ref
        )
        runtime.target_root_lifecycle.activate(
            launch_ref=launch.launch_ref, handle=handle, candidate=candidate,
            formal_plan=formal_plan, idempotency_key="activate-goal-history-root",
        )
        quest_ref = launch.quest_ref
        graph = runtime.owners.research_graph
        original = graph.query_current_quest_goal_revision(quest_ref)
        submitted = [_submit(runtime, quest_ref, strength=5)]
        observed = []
        adapter = runtime.harnesses._adapters["codex"]
        invoke = adapter.invoke

        def evolve_with_sourced_conditions(invocation):
            if invocation.root_kind != "target" or len(observed) == len(submitted):
                return invoke(invocation)
            inbox = _tool(runtime, invocation.mcp_token, "human_guidance.read")
            delivery = next(
                item
                for item in inbox["deliveries"]
                if item["constraint_ref"]
                == submitted[-1]["constraint_ref"]
            )
            exact = _tool(
                runtime,
                invocation.mcp_token,
                "human_guidance.read",
                delivery_ref=delivery["delivery_ref"],
                effect_id=f"history-read-{len(observed)}",
            )
            view = _tool(
                runtime, invocation.mcp_token, "research_graph.quest_goal.read"
            )
            assert "operation_basis" not in view
            original_text = json.loads(exact["text"])["text"]
            assessments = [
                {
                    "condition_ref": item["condition_ref"],
                    "disposition": "human_superseded",
                    "superseding_delivery_ref": delivery["delivery_ref"],
                    "explanation": "The newer human direction removes the audit condition.",
                }
                for item in view["conditions"]["enduring"]
            ]
            clauses = (
                [
                    {
                        "delivery_ref": delivery["delivery_ref"],
                        "start": 0,
                        "end": len(original_text),
                        "text": original_text,
                        "meaning": "Keep an independent device audit throughout the Quest.",
                    }
                ]
                if not observed
                else []
            )
            decision = {
                "expected_revision": view["current"]["goal_revision_ref"],
                "cause": {
                    "kind": "human_guidance",
                    "delivery_ref": delivery["delivery_ref"],
                },
                "replacement": {
                    "goal": "Compare calibration using the current human direction.",
                    "completion_criteria": (
                        "The calibration evidence satisfies the current sourced conditions."
                    ),
                },
                "criteria_review": "Review the criteria together with the changed condition.",
                "judgment": original_text,
                "conditions": {
                    "assessments": assessments,
                    "newly_identified": clauses,
                },
                "arrangements": {
                    "decisions": [
                        {
                            "kind": "continue",
                            "work_ref": item["work_ref"],
                            "reason": "The accepted work remains useful under its frozen contract.",
                        }
                        for item in view["work"]["active"]
                    ]
                },
                "following_direction": "Continue the useful comparison under the new direction.",
            }
            result = _tool(
                runtime,
                invocation.mcp_token,
                "research_graph.quest_goal.evolve",
                effect_id=f"history-evolution-{len(observed)}",
                decision=decision,
            )
            runtime_cond = read_runtime_conditions(runtime.data_root.root, quest_ref)
            observed.append(
                {"view": view, "decision": decision, "result": result, "delivery": exact, "runtime_revision": runtime_cond["revision"]}
            )
            evidence = invoke(invocation)
            _signed_fixture_receipt(
                runtime.owners.agent_runtime.harness_runs,
                invocation.provider_operation_ref, invocation.owner_invocation_hash,
                prompt=invocation.prompt, returncode=0,
            )
            return evidence

        adapter.invoke = evolve_with_sourced_conditions
        first = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Apply the device audit direction to the Quest.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert first.status == "executed"
        with runtime._database.read() as connection:
            initial_runtime = read_runtime_conditions_in_transaction(
                connection, quest_ref, revision=observed[0]["runtime_revision"]
            )
        updated_runtime = save_runtime_conditions(
            runtime.data_root.root,
            quest_ref,
            text="Use the revised human time and resource conditions.",
            expected_revision=initial_runtime["revision"],
        )
        submitted.append(
            runtime.owners.human_collaboration.submit_human_guidance(
                quest_ref=quest_ref,
                original_text="The independent device audit is no longer required.",
                strength=5,
                idempotency_key="supersede-history-condition",
            )
        )
        second = runtime.harnesses.run_or_resume_target_root(
            admission.run.request_ref,
            prompt="Review the newer direction and its condition change.",
            mcp_base_url="http://127.0.0.1:8999",
        )
        assert second.status == "executed"
        latest_runtime = save_runtime_conditions(
            runtime.data_root.root,
            quest_ref,
            text="A later edit must not alter either accepted historical snapshot.",
            expected_revision=updated_runtime["revision"],
        )
        base_url = "http://127.0.0.1:8999"
        client = TestClient(
            create_app(runtime, base_url=base_url, control_key="control-secret"),
            base_url=base_url,
        )
        bootstrap = runtime.authentication.issue_bootstrap_token()
        authenticated = client.post(
            "/auth/bootstrap", headers={"Origin": base_url}, json={"token": bootstrap}
        )
        assert authenticated.status_code == 200, authenticated.text
        client.headers.update(
            {"Origin": base_url, "X-CSRF-Token": authenticated.json()["csrf_token"]}
        )
        history_url = f"/api/v1/quests/{quest_ref}/goal/history"
        response = client.get(history_url)
        assert response.status_code == 200, response.text
        history = response.json()
        assert history == graph.query_quest_goal_history(quest_ref)
        initial, earlier, current = history["items"]
        assert initial == {**original, "conditions": None, "conditions_review": None}
        assert earlier["conditions"]["runtime_conditions"] == initial_runtime
        condition, = earlier["conditions"]["enduring"]
        assert condition["source_text"] == "Keep the device audit."
        assert condition["status"] == "active"
        assert condition["source"]["delivery_ref"] == observed[0]["decision"][
            "cause"
        ]["delivery_ref"]
        assert earlier["conditions_review"] == {
            "runtime_conditions_ref": initial_runtime["revision"],
            **observed[0]["decision"]["conditions"],
        }
        with runtime._database.read() as connection:
            stored_runtime = read_runtime_conditions_in_transaction(
                connection, quest_ref, revision=updated_runtime["revision"]
            )
        # The live editor includes today's model catalog. Accepted history is
        # the exact persisted revision, never a replay of today's UI choices.
        assert updated_runtime["available_stage_models"]
        assert stored_runtime == {
            key: value for key, value in updated_runtime.items()
            if key != "available_stage_models"
        }
        assert current["conditions"]["runtime_conditions"] == stored_runtime
        superseded, = current["conditions"]["enduring"]
        superseding_source = superseded["superseding_source"]
        superseding_row = next(
            row
            for row in runtime.owners.human_collaboration.query_active_guidance_bindings(
                "quest:" + quest_ref
            )
            if row["constraint_ref"] == submitted[-1]["constraint_ref"]
        )
        assert superseded["status"] == "human_superseded"
        assert superseding_source["kind"] == "human_guidance"
        assert superseding_source["delivery_ref"] == observed[1]["decision"]["cause"]["delivery_ref"]
        assert superseding_source["original_text"] == "The independent device audit is no longer required."
        assert superseding_source["guide_ref"]["constraint_ref"] == superseding_row["constraint_ref"]
        assert superseding_source["guide_ref"]["revision"] == superseding_row["revision"]
        assert superseding_source["created_at"] > condition["source"]["created_at"]
        assert graph.query_quest_goal_view(quest_ref)["conditions"]["enduring"] == []
        assert current["conditions_review"] == {
            "runtime_conditions_ref": updated_runtime["revision"],
            **observed[1]["decision"]["conditions"],
        }
        assessment, = current["conditions_review"]["assessments"]
        assert assessment["condition_ref"] == condition["condition_ref"]
        assert assessment["disposition"] == "human_superseded"
        assert assessment["superseding_delivery_ref"] == current["cause"]["delivery_ref"]
        assert assessment["explanation"] == (
            "The newer human direction removes the audit condition."
        )
        assert read_runtime_conditions(runtime.data_root.root, quest_ref) == latest_runtime
        for detail, operation in zip((earlier, current), observed, strict=True):
            revision_ref = detail["goal_revision_ref"]
            raw = graph.query_quest_goal_revision(revision_ref)
            assert raw["goal_revision_ref"] == operation["result"]["goal_revision_ref"]
            assert raw["sequence"] == operation["result"]["sequence"]
            assert {key: detail[key] for key in raw} == raw
            exact = client.get(
                f"/api/v1/quests/{quest_ref}/goal/revisions/{revision_ref}"
            )
            assert exact.status_code == 200, exact.text
            assert exact.json() == detail
        page = client.get(history_url, params={"offset": 1, "limit": 1}).json()
        assert page == {"items": [earlier], "total": 3, "offset": 1, "limit": 1, "next_offset": 2}
        assert graph.query_quest_goal_revision_detail("quest_goal_revision_absent") is None
    finally:
        runtime.close()


def test_newly_identified_clauses_locate_unique_substring_without_offsets() -> None:
    import pytest
    from jsonschema import Draft202012Validator, ValidationError
    from meta_research.owners.common import OwnerConflict
    from meta_research.quest_goal import _parse_assessments_and_clauses, evolution_input_schema

    schema = evolution_input_schema()
    validator = Draft202012Validator(schema)
    payload_base = {
        "effect_id": "eff-1",
        "decision": {
            "expected_revision": "rev-1",
            "cause": {"kind": "human_guidance", "delivery_ref": "del-1"},
            "replacement": {"goal": "g", "completion_criteria": "c"},
            "criteria_review": "r",
            "judgment": "j",
            "conditions": {
                "assessments": [],
                "newly_identified": [
                    {
                        "delivery_ref": "del-1",
                        "text": "Keep the device audit.",
                        "meaning": "Device audit required.",
                    }
                ],
            },
            "following_direction": "f",
        },
    }
    validator.validate(payload_base)
    _, parsed = _parse_assessments_and_clauses(
        [], payload_base["decision"]["conditions"]["newly_identified"]
    )
    assert parsed == payload_base["decision"]["conditions"]["newly_identified"]

    partial_offsets = {
        **payload_base,
        "decision": {
            **payload_base["decision"],
            "conditions": {
                "assessments": [],
                "newly_identified": [
                    {
                        "delivery_ref": "del-1",
                        "start": 0,
                        "text": "Keep",
                        "meaning": "m",
                    }
                ],
            },
        },
    }
    with pytest.raises(ValidationError):
        validator.validate(partial_offsets)
    with pytest.raises(OwnerConflict, match="goal_conditions_review_invalid"):
        _parse_assessments_and_clauses(
            [], partial_offsets["decision"]["conditions"]["newly_identified"]
        )
