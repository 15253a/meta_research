"""Ticket #11 tests for Baselines read views, human_interaction lexical/cross-Quest, 8 RG not_found reads, and zero 40/64-hex sweep."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest
from sqlalchemy import text

from meta_research import target_run_finalizer
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.rg_overview import build_rg_overview
from meta_research.semantic_mcp import (
    ROOT_AGENT_DATASET_OPERATION_IDS,
    ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
    ROOT_AGENT_LITERATURE_OPERATION_IDS,
)
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from test_dataset_effect_scope_recovery import _scope
from test_r9_t04c_dataset_environment_unification import _mcp_call, _mcp_ok
from test_research_datasets import _quest, _runtime
from test_target_root_finalizer import (
    _CurrentBindingBundleSkill,
    _EvidenceReader,
    _root_finalizer_fixture,
)

HEX40_OR_64_RE = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{64}\b")


def _assert_zero_hex(payload: object, *, path: str = "$") -> None:
    if isinstance(payload, dict):
        for k, v in payload.items():
            assert k not in {
                "payload_hash", "receipt", "receipt_hash", "content_hash", "manifest_hash",
                "method_contract_hash", "recipe_hash", "protocol_hash", "inputs_hash",
                "metrics_hash", "guidance_hash", "response_content_hash",
            }, f"leaked private key {path}.{k}"
            _assert_zero_hex(v, path=f"{path}.{k}")
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            _assert_zero_hex(item, path=f"{path}[{idx}]")
    elif isinstance(payload, str):
        assert not HEX40_OR_64_RE.search(payload), f"leaked 40/64-hex digest at {path}: {payload!r}"


def _make_full_gateway(runtime):
    return create_semantic_owner_gateway(
        research_graph=runtime.owners.research_graph,
        agent_runtime=runtime.owners.agent_runtime,
        research_memory=runtime.owners.research_memory,
        advancement_engine=runtime.owners.advancement_engine,
        human_collaboration=runtime.owners.human_collaboration,
        human_collaboration_snapshot=lambda: runtime.owners.human_collaboration.query_snapshot(),
    )


def _issue_full_read_channel(
    gateway,
    runtime,
    *,
    quest_ref: str,
    run_ref: str,
    root_kind: str = "idea",
    include_quest_goal: bool = False,
):
    scope = _scope(
        runtime,
        quest_ref=quest_ref,
        run_ref=run_ref,
        root_ref=f"{run_ref}-root",
        root_kind=root_kind,
    )
    ops = [
        "effects.reconcile",
        "research_graph.questions.page",
        "research_graph.question_history.read",
        "research_graph.baselines.page",
        "research_graph.baselines.read",
        "research_graph.target_formal_results.read",
        "research_graph.formal_results.read",
        *ROOT_AGENT_DATASET_OPERATION_IDS,
        *ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
        *ROOT_AGENT_LITERATURE_OPERATION_IDS,
        "research_graph.literature.page",
        "research_memory.assets.page",
        "research_memory.assets.lifecycle",
        "research_memory.content.read",
        "human_interaction.read",
    ]
    guidance_binding = None
    if include_quest_goal:
        ops.append("research_graph.quest_goal.read")
        from meta_research.human_guidance import GuidanceRuntimeScope, StageGuidanceOperation

        with runtime.owners.agent_runtime._database.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO ar_provider_units "
                    "(unit_ref, operation_ref, run_ref, attempt_ref, fence_ref, unit_kind, status, started_at) "
                    "VALUES (:u, :op, :r, :a, :f, 'idea_primary', 'active', 1.0)"
                ),
                {
                    "u": f"unit-{run_ref}",
                    "op": f"{run_ref}-job",
                    "r": scope["run_ref"],
                    "a": scope["attempt_ref"],
                    "f": scope["fence_ref"],
                },
            )
        gscope = GuidanceRuntimeScope(
            root_kind=root_kind,
            run_ref=scope["run_ref"],
            attempt_ref=scope["attempt_ref"],
            root_session_ref=scope["root_session_ref"],
            fence_ref=scope["fence_ref"],
            runtime_binding_hash=scope["runtime_binding_hash"],
        )
        cut = runtime.owners.human_collaboration.freeze_operation_guidance(
            StageGuidanceOperation(gscope, f"{run_ref}-job", "primary")
        )
        guidance_binding = cut.binding
    channel, _ = gateway.issue_channel(
        run_ref=scope["run_ref"],
        attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"],
        fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"],
        root_kind=root_kind,
        phase="primary",
        operation_ids=tuple(ops),
        guidance_binding=guidance_binding,
    )
    return channel


def _qual_plan_patch(monkeypatch: pytest.MonkeyPatch):
    orig_target_plan = _CurrentBindingBundleSkill._target_plan

    def _qual_plan(self, request):
        doc = orig_target_plan(self, request)
        for cand in doc["initial_strategy_update"]["candidates"]:
            cand["measurement_contract"]["result_schema"] = {"type": "object"}
            base_def = cand["measurement_contract"]["protocol_version"]["required_metrics"][0]["definition"]
            cand["measurement_contract"]["protocol_version"]["required_metrics"] = []
            cand["measurement_contract"]["protocol_version"]["optional_metrics"] = [
                {"metric_key": k, "definition": dict(base_def)}
                for k in (["AUR"] + [f"m{i:02d}" for i in range(69)])
            ]
        return doc

    monkeypatch.setattr(_CurrentBindingBundleSkill, "_target_plan", _qual_plan)


def test_baselines_page_seven_layers_isolation_and_read_six_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qual_plan_patch(monkeypatch)
    rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "case-assessed")
    try:
        (ws / "implementation/train.py").write_text("def train(): return 1\n", encoding="utf-8")
        (ws / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (ws / "outputs/analysis/eval_a2.md").write_text("# Eval A2\nQualitative assessment notes.\n", encoding="utf-8")
        (ws / "outputs/analysis/tc_summary.md").write_text("# Cross-run synthesis\nSummary.\n", encoding="utf-8")

        raw_metrics_70_pairs = ['"AUR": 0.3340'] + [f'"m{i:02d}": {i}.50' for i in range(69)]
        raw_metrics_70_json = "{" + ", ".join(raw_metrics_70_pairs) + "}"
        result_json_text = (
            '{'
            '"baseline": {"key": "resnet50-calibration", "version": "v1", '
            '"description": "ResNet50 temperature scaling calibration method"}, '
            '"runs": ['
            '{'
            '"run_key": "run_alpha", "status": "executed", "summary": "AlphaOnlySignal", '
            '"implementation_paths": ["implementation/train.py"], '
            '"evaluations": ['
            '{"status": "executed", "summary": "Alpha eval summary with AUR 0.3340", "verdict": "improved", "metrics": '
            + raw_metrics_70_json + '}, '
            '{"status": "executed", "metrics": {}, "artifact_paths": ["outputs/analysis/eval_a2.md"]}, '
            '{"status": "failed", "summary": "OOM during eval_2"}'
            ']'
            '}, '
            '{'
            '"run_key": "run_beta", "status": "executed", "summary": "BetaOnlySignal", '
            '"implementation_paths": [], "evaluations": []'
            '}'
            '], '
            '"retained_artifacts": [{"path": "outputs/analysis/tc_summary.md", "role": "analysis"}], '
            '"notes": "TopLevelSynthesisNote"'
            '}'
        )
        (ws / "outputs/result.json").write_text(result_json_text, encoding="utf-8")
        fin = target_run_finalizer.TargetRunFinalizer(
            lifecycle=lc,
            memory=mem,
            workspace_resolver=rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev),
            measurement_authority=rt.owners.research_graph,
            graph_authority=rt.owners.research_graph,
        ).finalize(handle=handle, evidence=ev)
        assert fin.status == "completed", fin
        assert fin.target_commit_ref is not None

        with rt.owners.research_graph._database.read() as conn:
            quest_ref = conn.execute(
                text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref WHERE t.target_ref = :t"),
                {"t": handle.target_ref},
            ).scalar_one()
            baseline_row = conn.execute(
                text("SELECT baseline_ref FROM rg_experiment_baselines WHERE quest_ref = :q ORDER BY accepted_at DESC LIMIT 1"),
                {"q": quest_ref},
            ).mappings().one()
            baseline_ref = str(baseline_row["baseline_ref"])
            variant_ref = str(conn.execute(
                text("SELECT variant_ref FROM rg_experiment_variants WHERE baseline_ref = :b LIMIT 1"),
                {"b": baseline_ref},
            ).scalar_one())
            eval_ref = str(conn.execute(
                text("SELECT evaluation_ref FROM rg_evaluations WHERE variant_ref = :v LIMIT 1"),
                {"v": variant_ref},
            ).scalar_one())
            fe_rows = conn.execute(
                text(
                    "SELECT run_key, attempt_key, variant_run_ref, evaluation_attempt_ref, metric_result_ref "
                    "FROM rg_target_root_formal_entities WHERE target_commit_ref = :tc ORDER BY ordinal ASC"
                ),
                {"tc": fin.target_commit_ref},
            ).mappings().all()

        r1_ref = next(str(r["variant_run_ref"]) for r in fe_rows if r["run_key"] == "run_alpha")
        r2_ref = next(str(r["variant_run_ref"]) for r in fe_rows if r["run_key"] == "run_beta")
        eval_rows = [r for r in fe_rows if r["run_key"] == "run_alpha" and r["evaluation_attempt_ref"] is not None]
        assert len(eval_rows) == 3
        a1_ref, a2_ref, a3_ref = (str(r["evaluation_attempt_ref"]) for r in eval_rows)
        mr1_ref = str(eval_rows[0]["metric_result_ref"])

        # Insert planned VariantRun and planned EvaluationAttempt to verify status filtering.
        h = "a" * 64
        with rt.owners.research_graph._database.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rg_experiment_input_bindings (binding_ref, subject_kind, subject_ref, inputs_json, inputs_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES ('bind_planned_r', 'variant_run', 'variant_run_planned_t11', '{\"run_key\":\"planned\"}', :ih, 'brcpt_pr', :h, 99.0)"
                ),
                {"ih": canonical_hash({"run_key": "planned"}), "h": h},
            )
            conn.execute(
                text(
                    "INSERT INTO rg_variant_runs (variant_run_ref, variant_ref, input_binding_ref, status, created_at, updated_at) "
                    "VALUES ('variant_run_planned_t11', :v, 'bind_planned_r', 'planned', 99.0, 99.0)"
                ),
                {"v": variant_ref},
            )
            conn.execute(
                text(
                    "INSERT INTO rg_experiment_input_bindings (binding_ref, subject_kind, subject_ref, inputs_json, inputs_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES ('bind_planned_a', 'evaluation_attempt', 'eval_attempt_planned_t11', '{\"attempt_key\":\"planned\"}', :ih, 'brcpt_pa', :h, 99.0)"
                ),
                {"ih": canonical_hash({"attempt_key": "planned"}), "h": h},
            )
            conn.execute(
                text(
                    "INSERT INTO rg_evaluation_attempts (evaluation_attempt_ref, evaluation_ref, variant_run_ref, input_binding_ref, checkpoint_role_refs_json, checkpoint_role_refs_hash, status, formal_rejection_code, created_at, updated_at) "
                    "VALUES ('eval_attempt_planned_t11', :e, :r1, 'bind_planned_a', '[]', :ch, 'planned', NULL, 99.0, 99.0)"
                ),
                {"e": eval_ref, "r1": r1_ref, "ch": canonical_hash([])},
            )

        q2 = _quest(rt, "bq2")
        gateway = _make_full_gateway(rt)
        ch1 = _issue_full_read_channel(gateway, rt, quest_ref=quest_ref, run_ref="b-q1")
        ch2 = _issue_full_read_channel(gateway, rt, quest_ref=q2.quest_ref, run_ref="b-q2")

        # 1. baselines.page: exact key filter & zero method_contract_hash
        page_key = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.page", key="resnet50-calibration"))
        _assert_zero_hex(page_key)
        assert page_key["total"] == 1
        assert page_key["items"][0]["baseline_ref"] == baseline_ref
        bad_hash = _mcp_call(gateway, ch1, "research_graph.baselines.page", method_contract_hash="a" * 64)
        assert bad_hash.get("isError") is True
        assert bad_hash["structuredContent"]["code"] == "input.invalid"

        # 2. Sibling Run isolation: AlphaOnlySignal + BetaOnlySignal must NOT match together!
        no_mix = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.page", query="AlphaOnlySignal BetaOnlySignal"))
        assert no_mix["total"] == 0

        # 3. Top-level target_commit synthesis note hits independently + matched_hit_count + matched_sections
        tc_hit = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.page", query="TopLevelSynthesisNote"))
        _assert_zero_hex(tc_hit)
        assert tc_hit["total"] == 1
        assert tc_hit["items"][0]["matched_hit_count"] >= 1
        assert len(tc_hit["items"][0]["matched_hits"]) <= 3

        # 4. baselines.read section="runs": filters out planned, includes both active runs, singular target_ref
        runs_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.read", baseline_ref=baseline_ref, section="runs"))
        _assert_zero_hex(runs_view)
        run_items = runs_view["result"]["reusable_entities"]["items"]
        assert {r["variant_run_ref"] for r in run_items} == {r1_ref, r2_ref}
        by_run = {r["variant_run_ref"]: r for r in run_items}
        assert by_run[r1_ref]["target_ref"] == handle.target_ref
        assert by_run[r2_ref]["target_ref"] == handle.target_ref

        # 5. baselines.read section="attempts": batch Evaluation.summary, artifact fallback, failed->None vs executed->{}, 12-key cap + trailing zero
        att_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.read", baseline_ref=baseline_ref, section="attempts"))
        _assert_zero_hex(att_view)
        att_items = att_view["result"]["reusable_entities"]["items"]
        assert {a["evaluation_attempt_ref"] for a in att_items} == {a1_ref, a2_ref, a3_ref}
        by_att = {a["evaluation_attempt_ref"]: a for a in att_items}
        assert "Alpha eval summary" in by_att[a1_ref]["summary"]
        assert by_att[a1_ref]["status"] == "executed"
        assert len(by_att[a1_ref]["metrics"]) == 12
        assert by_att[a1_ref]["metrics"]["AUR"] == "0.3340"
        assert by_att[a1_ref]["metrics_truncated"] is True
        assert by_att[a1_ref]["metrics_total"] == 70
        # a2: executed with empty metrics -> {} (NOT None!), missing summary falls back to objective artifact path + reader
        assert by_att[a2_ref]["status"] == "executed"
        assert by_att[a2_ref]["metrics"] == {}
        assert "metrics_truncated" not in by_att[a2_ref]
        assert by_att[a2_ref]["artifact_path"] == "outputs/analysis/eval_a2.md"
        assert by_att[a2_ref]["artifact_reader"]["operation_id"] == "research_memory.content.read"
        # a3: failed -> metrics is None!
        assert by_att[a3_ref]["status"] == "failed"
        assert by_att[a3_ref]["metrics"] is None

        # 6. baselines.read section="metrics": 64-key cap + trailing zero "0.3340" + reader -> formal_results.read(metric_result_ref)
        met_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.read", baseline_ref=baseline_ref, section="metrics"))
        _assert_zero_hex(met_view)
        m_items = {m["metric_result_ref"]: m for m in met_view["result"]["reusable_entities"]["items"]}
        m_item = m_items[mr1_ref]
        assert len(m_item["metrics"]) == 64
        assert m_item["metrics"]["AUR"] == "0.3340"
        assert m_item["metrics_truncated"] is True
        assert m_item["metrics_total"] == 70
        assert m_item["reader"] == {
            "operation_id": "research_graph.formal_results.read",
            "arguments": {"ref": mr1_ref},
        }

        # 7. formal_results.read(metric_result_ref) returns ALL 70 metrics untruncated + zero 40/64-hex!
        formal_mr = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.formal_results.read", ref=mr1_ref))
        _assert_zero_hex(formal_mr)
        assert formal_mr["status"] == "accepted"
        mr_entry = formal_mr["result"]["items"][0] if formal_mr["result"].get("items") else formal_mr["result"]
        assert len(mr_entry["metric_result"]["metrics"]) == 70

        # 8. target_formal_results.read returns zero 40/64-hex, cross-Quest returns not_found!
        tfr = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.target_formal_results.read", target_ref=handle.target_ref))
        _assert_zero_hex(tfr)
        assert tfr["target_commit_ref"] == fin.target_commit_ref
        assert _mcp_ok(_mcp_call(gateway, ch2, "research_graph.target_formal_results.read", target_ref=handle.target_ref)) == {
            "status": "not_found", "result": None,
        }

        # 9. baselines.read section="artifacts": no sub-filter includes target_commit + implementation short role; sub-filter excludes target_commit!
        art_all = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.baselines.read", baseline_ref=baseline_ref, section="artifacts"))
        _assert_zero_hex(art_all)
        all_items = art_all["result"]["reusable_entities"]["items"]
        assert any(a["role"] == "implementation" and a["subject_kind"] == "variant_run" for a in all_items)
        assert any(a["role"] == "analysis" and a["subject_kind"] == "target_commit" for a in all_items)
        assert any(a["role"] == "analysis" and a["subject_kind"] == "evaluation_attempt" for a in all_items)

        art_sub = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.baselines.read",
            baseline_ref=baseline_ref, section="artifacts", variant_run_ref=r1_ref,
        ))
        _assert_zero_hex(art_sub)
        sub_items = art_sub["result"]["reusable_entities"]["items"]
        assert any(a["role"] == "implementation" for a in sub_items)
        assert all(a["subject_kind"] != "target_commit" for a in sub_items)

        # 10. Cross-Quest & missing sub-filters -> {"status": "not_found", "result": None}
        assert _mcp_ok(_mcp_call(gateway, ch2, "research_graph.baselines.read", baseline_ref=baseline_ref)) == {
            "status": "not_found", "result": None,
        }
        assert _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.baselines.read",
            baseline_ref=baseline_ref, section="runs", variant_ref="variant_missing",
        )) == {"status": "not_found", "result": None}
        bad_filter = _mcp_call(
            gateway, ch1, "research_graph.baselines.read",
            baseline_ref=baseline_ref, section="variants", evaluation_ref=eval_ref,
        )
        assert bad_filter.get("isError") is True
        assert bad_filter["structuredContent"]["code"] == "input.invalid"
    finally:
        rt.close()

    # Case B: pure Run-only Target verifies UNION rg_target_root_unassessed_runs in search & artifacts!
    rt_ro, lc_ro, mem_ro, _auth_ro, handle_ro, ws_ro, ev_ro = _root_finalizer_fixture(tmp_path / "case-run-only")
    try:
        (ws_ro / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (ws_ro / "outputs/analysis/run_only_tc.md").write_text("# Run-only Target Note\n", encoding="utf-8")
        (ws_ro / "outputs/result.json").write_text(json.dumps({
            "baseline": {"key": "prep-run-only", "version": "v1", "description": "Pure run-only data prep"},
            "runs": [{
                "run_key": "run_gamma_only",
                "status": "executed",
                "summary": "GammaRunOnlySignal",
                "implementation_paths": [],
                "evaluations": [],
            }],
            "retained_artifacts": [{"path": "outputs/analysis/run_only_tc.md", "role": "analysis"}],
            "notes": "RunOnlyManifestTopSummary",
        }), encoding="utf-8")
        fin_ro = target_run_finalizer.TargetRunFinalizer(
            lifecycle=lc_ro,
            memory=mem_ro,
            workspace_resolver=rt_ro.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev_ro),
            measurement_authority=rt_ro.owners.research_graph,
            graph_authority=rt_ro.owners.research_graph,
        ).finalize(handle=handle_ro, evidence=ev_ro)
        assert fin_ro.status == "completed", fin_ro
        with rt_ro.owners.research_graph._database.read() as conn:
            q_ro = conn.execute(
                text("SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref WHERE t.target_ref = :t"),
                {"t": handle_ro.target_ref},
            ).scalar_one()
            b_ro = str(conn.execute(
                text("SELECT baseline_ref FROM rg_experiment_baselines WHERE quest_ref = :q ORDER BY accepted_at DESC LIMIT 1"),
                {"q": q_ro},
            ).scalar_one())
        gw_ro = _make_full_gateway(rt_ro)
        ch_ro = _issue_full_read_channel(gw_ro, rt_ro, quest_ref=q_ro, run_ref="ro-q")
        hit_ro = _mcp_ok(_mcp_call(gw_ro, ch_ro, "research_graph.baselines.page", query="GammaRunOnlySignal"))
        _assert_zero_hex(hit_ro)
        assert hit_ro["total"] == 1
        assert hit_ro["items"][0]["baseline_ref"] == b_ro
        assert "runs" in hit_ro["items"][0]["matched_sections"]
        art_ro = _mcp_ok(_mcp_call(gw_ro, ch_ro, "research_graph.baselines.read", baseline_ref=b_ro, section="artifacts"))
        _assert_zero_hex(art_ro)
        assert any(a["subject_kind"] == "target_commit" and a["role"] == "analysis" for a in art_ro["result"]["reusable_entities"]["items"])
    finally:
        rt_ro.close()


def test_all_eight_rg_detail_reads_not_found_and_human_cross_quest_guidance(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "eight-reads-t11")
    try:
        q1 = _quest(runtime, "sq1")
        q2 = _quest(runtime, "sq2")
        gateway = _make_full_gateway(runtime)
        ch1 = _issue_full_read_channel(
            gateway, runtime, quest_ref=q1.quest_ref, run_ref="s-q1", include_quest_goal=True
        )

        # All 8 RG detail reads return {"status": "not_found", "result": None} on missing/cross-Quest refs
        for op_id, kwargs in (
            ("research_graph.quest_goal.read", {"goal_revision_ref": "goal_rev_missing00000"}),
            ("research_graph.question_history.read", {"question_ref": q2.question_ref}),
            ("research_graph.baselines.read", {"baseline_ref": "baseline_missing"}),
            ("research_graph.target_formal_results.read", {"target_ref": "target_missing"}),
            ("research_graph.formal_results.read", {"ref": "variant_run_missing"}),
            ("research_graph.datasets.read", {"dataset_ref": "dataset_missing"}),
            ("research_graph.environments.read", {"environment_ref": "environment_missing"}),
            ("research_graph.literature.read", {"paper_id": "doi:10.0000/missing"}),
        ):
            res = _mcp_ok(_mcp_call(gateway, ch1, op_id, **kwargs))
            assert res == {"status": "not_found", "result": None}, f"{op_id} returned {res}"

        # Unauthorized source_quest_ref returns access.denied honestly (not disguised as not_found)
        unauth = _mcp_call(
            gateway, ch1, "research_graph.baselines.page", source_quest_ref=q2.quest_ref
        )
        assert unauth.get("isError") is True
        assert unauth["structuredContent"]["code"] in {"access.denied", "content_quest_not_authorized"}
        assert unauth["structuredContent"]["details"]["effect_status"] in {"not_applied", "rejected"}
        from meta_research.error_contract import error_contract_from_legacy

        assert error_contract_from_legacy("content_quest_not_authorized", {}).code == "access.denied"

        # human_interaction.read lexical search & zero-hex on guidance/requests + #10 (part 3) HumanInput MCP read
        for entry_kind in ("guidance", "requests"):
            res = _mcp_ok(_mcp_call(gateway, ch1, "human_interaction.read", entry_kind=entry_kind, query="calibration"))
            _assert_zero_hex(res)
            assert res["total"] == 0

        hr_req = runtime.owners.research_graph.open_human_request(
            request_kind="offline_action",
            obligation="Confirm calibration threshold.",
            business_purpose="Review #10 zero-hex check on HumanInput MCP read.",
            target_assertion={"topic": "calibration"},
            acceptance_conditions=("Confirm threshold.",),
            direct_waiter={"waiter_ref": "w_rev10", "generation": 1, "target_assertion": {"topic": "calibration"}, "wait_scope": "local", "other_blockers": []},
            idempotency_key="rev10-hr-open",
            quest_ref=q1.quest_ref,
        )
        hr_resp = runtime.owners.human_collaboration.respond_to_human_request(
            hr_req["request_ref"],
            decision="provided",
            facts={"threshold": "0.05"},
            note="Threshold confirmed.",
            idempotency_key="rev10-hr-resp",
        )
        mcp_hr_read = _mcp_ok(_mcp_call(
            gateway, ch1, "research_memory.content.read", source_ref=hr_resp["response_ref"]
        ))
        _assert_zero_hex(mcp_hr_read)
        assert "version_ref" not in mcp_hr_read["selected_evidence_binding"]["reader"]["arguments"]

        # Verify rg_overview zero-hex sweep
        ov = build_rg_overview(runtime.owners.research_graph, quest_ref=q1.quest_ref, current_question_ref=q1.question_ref)
        _assert_zero_hex(ov)

        # Verify cross-Quest project_agent_guidance_materials counts ONLY ready+visible materials
        from meta_research.work_materials import project_agent_guidance_materials

        db = runtime.owners.research_graph._database
        h = "b" * 64
        with db.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_submissions "
                    "(submission_ref, idempotency_key, command_hash, command_json, receiver_json, anchor_kind, anchor_ref, state, created_at) "
                    "VALUES ('sub_1', 'ikey_1', :h, '{}', :recv, 'guidance', :q, 'ready', 1.0)"
                ),
                {"q": q2.quest_ref, "h": h, "recv": json.dumps({"kind": "quest", "quest_ref": q2.quest_ref})},
            )
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_references "
                    "(reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents) "
                    "VALUES "
                    "('mref_vis', 'sub_1', 0, '{\"kind\":\"file\",\"absolute_path\":\"/tmp/a.txt\"}', :h, 1), "
                    "('mref_hid', 'sub_1', 1, '{\"kind\":\"file\",\"absolute_path\":\"/tmp/b.txt\"}', :h, 0)"
                ),
                {"h": h},
            )
        with db.read() as conn:
            cross_with_1 = project_agent_guidance_materials(
                conn, q2.quest_ref, {"work_materials": [], "guidance": {"text": "Check docs"}}, cross_quest=True
            )
            assert cross_with_1["external_materials_omitted_count"] == 1
            assert "external_materials_omitted" not in cross_with_1

            # Quest with 0 visible materials omits external_materials_omitted_count completely
            cross_with_0 = project_agent_guidance_materials(
                conn, q1.quest_ref, {"work_materials": [], "guidance": {"text": "No mats"}}, cross_quest=True
            )
            assert "external_materials_omitted_count" not in cross_with_0
            assert "external_materials_omitted" not in cross_with_0
    finally:
        runtime.close()


def test_review_regressions_reused_eval_attempt_filters_zero_manifest_query_and_web_refs(tmp_path: Path, monkeypatch) -> None:
    """Review #1, #2, #7, #12, #15: reused evaluation_attempt keeps original summary/tokens, attempts accepts evaluation_ref filter, zero N+1 manifest_reader.query, datasets.reference resolves target/variant/evaluation readers, and Web keeps distinct refs & handles missing variant."""
    import sqlite3
    from fastapi.testclient import TestClient
    from meta_research.owners.research_memory import AssetIntakeRequest
    from meta_research.web import create_app

    _qual_plan_patch(monkeypatch)
    rt, lc, mem, _auth, handle, ws, ev = _root_finalizer_fixture(tmp_path / "t11-review-baselines")
    try:
        (ws / "implementation/train.py").write_text("def train(): return 1\n", encoding="utf-8")
        result_json_text = (
            '{"baseline": {"key": "resnet-orig", "version": "v1", "description": "Orig method"}, '
            '"runs": [{"run_key": "run_orig_a", "status": "executed", "implementation_paths": ["implementation/train.py"], '
            '"evaluations": [{"status": "executed", "summary": "Original alpha evaluation conclusion", "verdict": "supported", '
            '"metrics": {"AUR": 0.900}}]}], "notes": "Target A baseline review note"}'
        )
        (ws / "outputs/result.json").write_text(result_json_text, encoding="utf-8")
        fin = target_run_finalizer.TargetRunFinalizer(
            lifecycle=lc,
            memory=mem,
            workspace_resolver=rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(ev),
            measurement_authority=rt.owners.research_graph,
            graph_authority=rt.owners.research_graph,
        ).finalize(handle=handle, evidence=ev)
        assert fin.status == "completed", fin

        graph = rt.owners.research_graph
        with graph._database.read() as conn:
            q_row = conn.execute(
                text(
                    "SELECT g.quest_ref, c.question_ref FROM rg_targets t "
                    "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                    "JOIN ae_cycles c ON c.cycle_ref = g.cycle_ref "
                    "WHERE t.target_ref = :t"
                ),
                {"t": handle.target_ref},
            ).mappings().one()
            quest_ref = str(q_row["quest_ref"])
            question_ref = str(q_row["question_ref"])
        gateway = _make_full_gateway(rt)
        ch = _issue_full_read_channel(gateway, rt, quest_ref=quest_ref, run_ref="rev-b-run")

        b_page = _mcp_ok(_mcp_call(gateway, ch, "research_graph.baselines.page"))
        b_ref = b_page["items"][0]["baseline_ref"]
        attempts_page = _mcp_ok(_mcp_call(gateway, ch, "research_graph.baselines.read", baseline_ref=b_ref, section="attempts"))
        a_item = attempts_page["result"]["reusable_entities"]["items"][0]
        a_ref = a_item["evaluation_attempt_ref"]
        e_ref = a_item["evaluation_ref"]
        r_ref = a_item["variant_run_ref"]
        m_ref_id = a_item["metric_result_ref"]
        variants_page = _mcp_ok(_mcp_call(gateway, ch, "research_graph.baselines.read", baseline_ref=b_ref, section="variants"))
        v_ref = variants_page["result"]["reusable_entities"]["items"][0]["variant_ref"]

        # Simulate Target B reusing Target A's evaluation_attempt_ref with a different manifest & misleading summary
        reuse_doc = {
            "runs": [
                {
                    "run_key": "run_reuse_b",
                    "evaluations": [
                        {
                            "attempt_key": "eval_reuse_b",
                            "metrics": {"AUR": 0.123456},
                            "summary": "WRONG REUSE SUMMARY MUST NOT OVERWRITE",
                            "verdict": "refuted",
                        }
                    ],
                }
            ],
        }
        with graph._database.read() as conn:
            base_meas = dict(conn.execute(text("SELECT * FROM rg_target_root_measurements LIMIT 1")).mappings().first())
            base_link = dict(
                conn.execute(
                    text("SELECT * FROM rg_target_root_formal_entities WHERE evaluation_attempt_ref=:a LIMIT 1"),
                    {"a": a_ref},
                ).mappings().first()
            )
            base_man = dict(
                conn.execute(
                    text("SELECT * FROM rm_target_root_completion_manifests WHERE manifest_ref=:m LIMIT 1"),
                    {"m": base_meas["manifest_ref"]},
                ).mappings().first()
            )
        with sqlite3.connect(graph._database.path) as raw_conn:
            man_row = {
                **base_man,
                "manifest_ref": "manifest_reuse_b",
                "completion_ref": "comp_reuse_b",
                "target_ref": "target_reuse_b",
                "target_run_ref": "trun_reuse_b",
                "workspace_ref": "ws_reuse_b",
                "implementation_revision_ref": "impl_reuse_b",
                "result_document_json": canonical_json(reuse_doc),
                "result_document_hash": canonical_hash(reuse_doc),
                "artifact_snapshot_hash": canonical_hash({"reuse_snap": "b"}),
                "payload_hash": canonical_hash({"reuse": "b", "doc": reuse_doc}),
                "receipt_ref": "m_rcpt_reuse_b",
                "idempotency_key": "m_idem_reuse_b",
            }
            raw_conn.execute(
                "INSERT INTO rm_target_root_completion_manifests ("
                + ", ".join(man_row.keys())
                + ") VALUES ("
                + ", ".join("?" for _ in man_row)
                + ")",
                tuple(man_row.values()),
            )
            meas_row = {
                **base_meas,
                "measurement_ref": "meas_reuse_b",
                "completion_ref": "comp_reuse_b",
                "target_ref": "target_reuse_b",
                "target_run_ref": "trun_reuse_b",
                "manifest_ref": "manifest_reuse_b",
                "receipt_ref": "meas_rcpt_reuse_b",
                "idempotency_key": "meas_idem_reuse_b",
            }
            raw_conn.execute(
                "INSERT INTO rg_target_root_measurements ("
                + ", ".join(meas_row.keys())
                + ") VALUES ("
                + ", ".join("?" for _ in meas_row)
                + ")",
                tuple(meas_row.values()),
            )
            link_row = {
                **base_link,
                "link_ref": "link_reuse_b",
                "measurement_ref": "meas_reuse_b",
                "ordinal": 99,
                "run_key": "run_reuse_b",
                "attempt_key": "eval_reuse_b",
            }
            raw_conn.execute(
                "INSERT INTO rg_target_root_formal_entities ("
                + ", ".join(link_row.keys())
                + ") VALUES ("
                + ", ".join("?" for _ in link_row)
                + ")",
                tuple(link_row.values()),
            )
            raw_conn.commit()

        # #12: Ensure _batch_load_manifest_metadata does NOT call manifest_reader.query(mref)
        mr = getattr(graph, "_target_root_manifest_reader", None)
        if mr is not None:
            def _forbid_manifest_query(*_a, **_kw):
                raise AssertionError("baselines.read must not call manifest_reader.query per manifest")
            monkeypatch.setattr(mr, "query", _forbid_manifest_query)

        # #1 & #2: attempts with evaluation_ref / evaluation_attempt_ref filter & search recall
        att_by_eval = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.baselines.read",
            baseline_ref=b_ref, section="attempts", evaluation_ref=e_ref,
        ))
        item_after = att_by_eval["result"]["reusable_entities"]["items"][0]
        assert "Original alpha evaluation conclusion" in item_after["summary"]
        assert "WRONG REUSE SUMMARY" not in item_after["summary"]
        assert item_after["verdict"] == "supported"
        assert item_after["metrics"]["AUR"] == "0.900"

        att_by_aref = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.baselines.read",
            baseline_ref=b_ref, section="attempts", evaluation_attempt_ref=a_ref,
        ))
        assert att_by_aref["result"]["reusable_entities"]["total"] == 1

        att_search = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.baselines.read",
            baseline_ref=b_ref, section="attempts", query="Original alpha conclusion",
        ))
        assert att_search["result"]["reusable_entities"]["total"] == 1
        assert att_search["result"]["reusable_entities"]["items"][0]["evaluation_attempt_ref"] == a_ref

        metrics_after = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.baselines.read",
            baseline_ref=b_ref, section="metrics",
        ))
        assert metrics_after["result"]["reusable_entities"]["items"][0]["metrics"]["AUR"] == "0.900"

        # #7: datasets.reference resolves target_ref, variant_ref, and evaluation_ref to exact detail ReaderRefs
        ds_asset = rt.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="ds.csv",
                content=b"x,y\n1,2\n",
                media_type="text/csv",
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="rev-ds-asset",
        ).asset
        assert ds_asset is not None
        ds_reg = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.datasets.register",
            effect_id="rev-ds-reg",
            semantic_key="ds:rev-7",
            name="DS7",
            meaning="Dataset for #7",
            selections=[{"version_ref": ds_asset.version_ref}],
        ))["result"]["dataset_ref"]
        for idx, (res_ref, expected_op) in enumerate([
            (handle.target_ref, "research_graph.target_formal_results.read"),
            (v_ref, "research_graph.baselines.read"),
            (e_ref, "research_graph.baselines.read"),
        ]):
            _mcp_ok(_mcp_call(
                gateway, ch, "research_graph.datasets.reference",
                effect_id=f"rev-ds-ref-{idx}",
                dataset_ref=ds_reg,
                question_ref=question_ref,
                research_ref=res_ref,
                purpose=f"Used by {res_ref}",
            ))
        ds_refs_page = _mcp_ok(_mcp_call(
            gateway, ch, "research_graph.datasets.read",
            dataset_ref=ds_reg, section="references",
        ))
        ops_by_ref = {item["research_ref"]: item["reader"]["operation_id"] for item in ds_refs_page["result"]["items"]}
        assert ops_by_ref[handle.target_ref] == "research_graph.target_formal_results.read"
        assert ops_by_ref[v_ref] == "research_graph.baselines.read"
        assert ops_by_ref[e_ref] == "research_graph.baselines.read"

        # #15: Web HTTP preserves item-own ref (not overwritten by variant_run_ref) & returns empty page for missing variant
        client = TestClient(create_app(rt, base_url="http://testserver", control_key="t11-rev-test"))
        assert client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": rt.authentication.issue_bootstrap_token()},
        ).status_code == 200
        web_att = client.get(
            "/api/v1/research-library/baselines",
            params={"quest_ref": quest_ref, "baseline_ref": b_ref, "section": "attempts"},
        )
        assert web_att.status_code == 200, web_att.text
        assert web_att.json()["items"][0]["ref"] == a_ref
        assert web_att.json()["items"][0]["ref"] != r_ref

        web_met = client.get(
            "/api/v1/research-library/baselines",
            params={"quest_ref": quest_ref, "baseline_ref": b_ref, "section": "metrics"},
        )
        assert web_met.status_code == 200, web_met.text
        assert web_met.json()["items"][0]["ref"] == m_ref_id

        web_missing_var = client.get(
            "/api/v1/research-library/baselines",
            params={"quest_ref": quest_ref, "baseline_ref": b_ref, "variant_ref": "variant_missing_404"},
        )
        assert web_missing_var.status_code == 200, web_missing_var.text
        assert web_missing_var.json()["items"] == []
        assert web_missing_var.json()["total"] == 0
    finally:
        rt.close()
