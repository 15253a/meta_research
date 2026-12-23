"""Ticket #12a (Workstream C): 6 cold-start golden-flow scenarios on real SQLite + real
SemanticMcpGateway starting strictly from `rg_overview`, plus mechanical legacy-term grep
sweep and zero-prior black-box guidance checks across Skills docs and SemanticOperations.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil

import pytest
from sqlalchemy import text

from meta_research import target_run_finalizer
from meta_research.owners.common import canonical_hash, canonical_json, new_ref
from meta_research.owners.research_memory import AssetIntakeRequest
import meta_research.owners.content_views as cv_module
from meta_research.recorder_sources import RecorderChannels
from meta_research.research_content import research_content_operations
from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
from meta_research.writing_content import content_model_operation
from test_r9_t11_baselines_human_and_scope import (
    _assert_zero_hex,
    _issue_full_read_channel,
    _make_full_gateway,
)
from test_formal_run_snapshots import _scenario
from test_research_datasets import _quest, _runtime
from test_target_root_finalizer import (
    _EvidenceReader,
    _root_finalizer_fixture,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "src/meta_research/skills"

_RETIRED_TOKENS = (
    "CandidateCompletion",
    "scientific_disposition",
    "replan_required",
    "complete_bundle",
    "result_disposition",
    "expected_basis_hash",
    "expected_content_hash",
    "offset_unit",
    "next_cursor",
    "details.correction",
    "asset_binding",
    "formal_runs",
    "required_metrics",
    "dataset_candidates",
    "environment_candidates",
    "literature_candidates",
    "39 项",
    "Question 六字段",
    "accepted_question 六字段",
    "六字段 Proposal",
    "六字段研究问题草稿",
)


def _call_ok(gateway, token, operation_id: str, args: dict, *, counter: list[str] | None = None) -> dict:
    if counter is not None:
        counter.append(operation_id)
    status, payload = gateway.dispatch(
        token.token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": operation_id, "arguments": args},
        },
    )
    assert status == 200, payload
    result = payload["result"]
    assert not result.get("isError"), result
    body = result["structuredContent"]
    _assert_zero_hex(body, path=operation_id)
    return body


def _follow(
    gateway, token, reader: dict, extra_args: dict | None = None, *, counter: list[str] | None = None
) -> dict:
    args = dict(reader["arguments"])
    if extra_args:
        args.update(extra_args)
    return _call_ok(gateway, token, reader["operation_id"], args, counter=counter)


# ---------------------------------------------------------------------------
# Scenarios 1, 2, 3, 5, 6: Cold-start golden flows on real SQLite + Gateway
# ---------------------------------------------------------------------------


def test_cold_start_scenarios_1_2_3_5_6_from_rg_overview_zero_input_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _lifecycle, _completion_memory, handle, _evidence, _finalizer = _scenario(tmp_path / "cold-start-12356")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        bundle_req = runtime.bundle_stage.query_current()["stage_run_request"]
        tgraph = graph.query_target_graph(bundle_req["request_ref"])
        quest1 = tgraph.quest_ref
        c1 = tgraph.cycle_ref
        with runtime._database.read() as conn:
            question1 = conn.execute(
                text("SELECT question_ref FROM ae_cycles WHERE cycle_ref = :c"),
                {"c": c1},
            ).scalar_one()

        q2_info = _quest(runtime, "cold-q2")
        quest2 = q2_info.quest_ref
        question2 = q2_info.question_ref

        # Seed Cycle 2 + update Cycle 1 focus + 3 targets on the real graph (5 lexical hits for
        # "alpha-calibration" = 2 cycles + 3 targets, including 1 SemanticBarrier Target!).
        c2 = new_ref("cycle")
        t_bar = new_ref("target")
        t_sib1 = new_ref("target")
        t_sib2 = new_ref("target")
        hm_bar = new_ref("target_handoff_manifest")
        zero_h = canonical_hash({})

        with runtime._database.fenced_write() as conn:
            conn.execute(
                text("UPDATE ae_cycles SET cycle_position_json = :pos WHERE cycle_ref = :c"),
                {
                    "c": c1,
                    "pos": canonical_json(
                        {"cycle_ref": c1, "round": 1, "cycle_focus": "Cycle 1 alpha-calibration baseline setup"}
                    ),
                },
            )
            conn.execute(
                text(
                    "INSERT INTO ae_cycles "
                    "(cycle_ref, quest_ref, question_ref, question_receipt_ref, question_receipt_hash, "
                    " stage, status, cycle_position_json, created_at, updated_at) "
                    "SELECT :c2, quest_ref, question_ref, question_receipt_ref, question_receipt_hash, "
                    " 'reasoning', 'completed', :pos2, created_at + 10.0, updated_at + 10.0 "
                    "FROM ae_cycles WHERE cycle_ref = :c1"
                ),
                {
                    "c2": c2,
                    "c1": c1,
                    "pos2": canonical_json(
                        {"cycle_ref": c2, "round": 2, "cycle_focus": "Cycle 2 alpha-calibration ablation comparison"}
                    ),
                },
            )
            for ord_idx, (tref, tkey, title) in enumerate(
                [
                    (t_bar, "barrier-alpha-calibration", "alpha-calibration barrier probe"),
                    (t_sib1, "sib-alpha-calibration-1", "alpha-calibration sweep 1"),
                    (t_sib2, "sib-alpha-calibration-2", "alpha-calibration sweep 2"),
                ],
                start=2,
            ):
                t_spec = {"title": title, "label": tkey, "brief_keys": ["b1"]}
                conn.execute(
                    text(
                        "INSERT INTO rg_targets "
                        "(target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
                        " dependency_refs_json, dependency_refs_hash, receipt_ref, receipt_hash, accepted_at, append_ref) "
                        "SELECT :t, graph_ref, :tk, :ord, :sj, :sh, '[]', :dh, :rec, :zh, accepted_at + :ord, append_ref "
                        "FROM rg_targets WHERE target_ref = :orig"
                    ),
                    {
                        "t": tref,
                        "tk": tkey,
                        "ord": ord_idx,
                        "sj": canonical_json(t_spec),
                        "sh": canonical_hash(t_spec),
                        "dh": canonical_hash([]),
                        "rec": new_ref("receipt"),
                        "zh": zero_h,
                        "orig": handle.target_ref,
                    },
                )
            barrier_handoff = {
                "target_ref": t_bar,
                "handle_history": [{"workspace_ref": "ws_hidden", "fence_ref": "fence_hidden"}],
                "terminal": {
                    "kind": "SemanticBarrier",
                    "barrier_ref": new_ref("barrier"),
                    "origin": "agent",
                    "reason": "alpha-calibration probe confirmed missing ground-truth labels.",
                    "attempted_work": "Checked all 3 label manifests.",
                    "evidence_refs": [],
                    "required_changes": ["Supply verified label manifest."],
                },
            }
            conn.execute(
                text(
                    "INSERT INTO ar_target_handoff_manifests "
                    "(manifest_ref, target_ref, handoff_json, handoff_hash, semantic_barrier_fact_ref, published_at) "
                    "VALUES (:m, :t, :hj, :hh, NULL, 17.0)"
                ),
                {
                    "m": hm_bar,
                    "t": t_bar,
                    "hj": canonical_json(barrier_handoff),
                    "hh": canonical_hash(barrier_handoff),
                },
            )

        # Seed Scenario 5: managed directory asset, bind to Quest 1, then DELETE original dir (post-GC)!
        repo = tmp_path / "post_gc_repo"
        (repo / "src").mkdir(parents=True)
        (repo / "blobs").mkdir(parents=True)
        (repo / "src" / "helper.py").write_text("def compute(): return 42\n", encoding="utf-8")
        (repo / "blobs" / "big.bin").write_bytes(b"\x00" * 4096)
        intake = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="post_gc_repo",
                source_locator=str(repo),
            ),
            idempotency_key="post-gc-intake",
        )
        assert intake.asset is not None
        dir_version_ref = intake.asset.version_ref
        graph.accept_asset_role(
            binding=intake.asset.as_binding(),
            role="evidence",
            quest_ref=quest1,
            idempotency_key="post-gc-role",
        )
        shutil.rmtree(repo)
        assert not repo.exists()

        gateway = _make_full_gateway(runtime)
        idea_token = _issue_full_read_channel(gateway, runtime, quest_ref=quest1, run_ref="cold-idea", root_kind="idea")

        # Start strictly from rg_overview!
        ov_idea = build_rg_overview(graph, quest_ref=quest1, role="idea")
        assert ov_idea["status"] == "ready"
        assert len(canonical_json(ov_idea).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES

        # --- Scenario 1: Single-question cross-Cycle comparison (<= 2 MCP steps, 0 input.invalid) ---
        s1_steps: list[str] = []
        q_page = _follow(gateway, idea_token, ov_idea["questions"]["next_reader"], counter=s1_steps)
        q1_card = next(item for item in q_page["items"] if item["ref"] == question1)
        cycles_view = _follow(gateway, idea_token, q1_card["history_reader"], counter=s1_steps)
        assert cycles_view["section"] == "cycles"
        assert len(cycles_view["items"]) == 2
        assert len(s1_steps) <= 2, s1_steps

        # --- Scenario 2: Cross-layer search & paginate > 3 hits (<= 2 MCP steps, 0 input.invalid) ---
        s2_steps: list[str] = []
        search_page = _follow(
            gateway,
            idea_token,
            ov_idea["questions"]["next_reader"],
            extra_args={"query": "alpha-calibration"},
            counter=s2_steps,
        )
        q1_hit_card = next(item for item in search_page["items"] if item["ref"] == question1)
        assert q1_hit_card["matched_hit_count"] >= 4
        assert len(q1_hit_card["matched_hits"]) == 3
        assert q1_hit_card.get("more_hits_reader") is not None
        hits_page = _follow(gateway, idea_token, q1_hit_card["more_hits_reader"], counter=s2_steps)
        assert hits_page["section"] == "hits"
        assert hits_page["total"] >= 4
        assert len(hits_page["items"]) >= 1
        assert len(s2_steps) <= 2, s2_steps

        # --- Scenario 3: Cross-cycle lookup of barrier Target starting from rg_overview (<= 3 MCP steps) ---
        s3_steps: list[str] = []
        s3_q_page = _follow(gateway, idea_token, ov_idea["questions"]["next_reader"], counter=s3_steps)
        discovered_q_card = s3_q_page["items"][0]
        bar_targets = _follow(
            gateway,
            idea_token,
            discovered_q_card["history_reader"],
            extra_args={"section": "targets", "status": "semantic_barrier"},
            counter=s3_steps,
        )
        assert len(bar_targets["items"]) == 1
        bar_card = bar_targets["items"][0]
        assert bar_card["status"] == "semantic_barrier"
        assert bar_card["barrier"]["handoff_reader"]["operation_id"] == "research_memory.content.read"
        bar_doc = _follow(gateway, idea_token, bar_card["barrier"]["handoff_reader"], counter=s3_steps)
        parsed_bar = json.loads(bar_doc["text"])
        assert parsed_bar["status"] == "semantic_barrier"
        assert "handle_history" not in parsed_bar
        assert len(s3_steps) <= 3, s3_steps

        # --- Scenario 5: Post-GC content.read(entry_path) starting from assets.page (<= 3 MCP steps, no hardcoded ref!) ---
        with monkeypatch.context() as patch:
            patch.setattr(cv_module, "CONTENT_VIEW_MAX_BYTES", 1024)
            s5_steps: list[str] = []
            assets_page = _call_ok(
                gateway,
                idea_token,
                "research_memory.assets.page",
                {"query": "post_gc_repo"},
                counter=s5_steps,
            )
            repo_card = next(i for i in assets_page["items"] if i.get("label") == "post_gc_repo")
            root_dir = _follow(gateway, idea_token, repo_card["reader"], counter=s5_steps)
            assert root_dir["kind"] == "directory"
            assert root_dir["access_path"] is None
            assert root_dir["access_path_omitted_reason"] == "subtree_exceeds_limit"
            src_item = next(i for i in root_dir["items"] if i["path"] == "src")
            src_dir = _follow(gateway, idea_token, src_item["reader"], counter=s5_steps)
            assert src_dir["kind"] == "directory"
            assert src_dir["access_path"] is not None
            assert (Path(src_dir["access_path"]) / "helper.py").read_text(encoding="utf-8") == "def compute(): return 42\n"
            assert len(s5_steps) <= 3, s5_steps

        # --- Scenario 6: Companion cross-Quest search starting from rg_overview (<= 3 MCP steps, 0 input.invalid) ---
        comp_token = _issue_full_read_channel(
            gateway, runtime, quest_ref=quest1, run_ref="cold-companion", root_kind="companion"
        )
        ov_comp = build_rg_overview(graph, quest_ref=quest1, role="companion")
        assert ov_comp["status"] == "ready"
        assert ov_comp.get("quests_reader") is not None
        s6_steps: list[str] = []
        quests_page = _follow(gateway, comp_token, ov_comp["quests_reader"], counter=s6_steps)
        q2_quest_card = next(item for item in quests_page["items"] if item["ref"] == quest2)
        q2_questions = _follow(gateway, comp_token, q2_quest_card["reader"], counter=s6_steps)
        q2_q_card = next(item for item in q2_questions["items"] if item["ref"] == question2)
        assert q2_q_card["history_reader"]["arguments"]["source_quest_ref"] == quest2
        q2_history = _follow(gateway, comp_token, q2_q_card["history_reader"], counter=s6_steps)
        assert q2_history["status"] == "accepted"
        assert q2_history["question"]["quest_ref"] == quest2
        assert len(s6_steps) <= 3, s6_steps
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Scenario 4: Baseline -> implementation source code (<= 3 steps, 0 input.invalid)
# ---------------------------------------------------------------------------


def test_cold_start_scenario_4_baseline_to_implementation_source_code(tmp_path: Path) -> None:
    runtime, lifecycle, memory, _auth, handle, ws, evidence = _root_finalizer_fixture(tmp_path / "cold-s4")
    try:
        (ws / "implementation" / "algo.py").parent.mkdir(parents=True, exist_ok=True)
        (ws / "implementation" / "algo.py").write_text("def run_algo():\n    return 'cold-start-ok'\n", encoding="utf-8")
        finalized = target_run_finalizer.TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert finalized.status == "completed"

        graph = runtime.owners.research_graph
        with runtime._database.read() as conn:
            quest_ref = conn.execute(text("SELECT quest_ref FROM rg_quests LIMIT 1")).scalar_one()

        gateway = _make_full_gateway(runtime)
        token = _issue_full_read_channel(gateway, runtime, quest_ref=quest_ref, run_ref="cold-s4-idea", root_kind="idea")

        ov = build_rg_overview(graph, quest_ref=quest_ref, role="idea")
        assert ov["baselines"]["count"] >= 1
        s4_steps: list[str] = []
        # Step 1: rg_overview -> baselines.page
        b_page = _follow(gateway, token, ov["baselines"]["next_reader"], counter=s4_steps)
        assert b_page["items"]
        b_card = b_page["items"][0]
        # Step 2: baselines.read(section="artifacts") -> find implementation artifact reader
        b_art = _follow(gateway, token, b_card["reader"], extra_args={"section": "artifacts"}, counter=s4_steps)
        art_items = b_art["result"]["reusable_entities"]["items"]
        impl_item = next(
            (i for i in art_items if i.get("role") == "implementation" or i.get("kind") == "implementation"),
            art_items[0],
        )
        # Step 3: follow reader -> research_memory.content.read -> read implementation/algo.py directly via access_path!
        impl_root = _follow(gateway, token, impl_item["reader"], counter=s4_steps)
        if impl_root.get("kind") == "directory":
            assert impl_root.get("access_path") is not None, impl_root
            algo_path = Path(impl_root["access_path"]) / "algo.py"
            assert algo_path.is_file()
            assert "cold-start-ok" in algo_path.read_text(encoding="utf-8")
        else:
            assert "cold-start-ok" in (impl_root.get("text") or "")
        assert len(s4_steps) <= 3, s4_steps
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Mechanical Skills Sweep + Zero-Prior Black-Box Hint Verification
# ---------------------------------------------------------------------------


def test_skills_and_tool_descriptions_zero_retired_terms_and_zero_prior_hints(tmp_path: Path) -> None:
    md_files = sorted(SKILLS_ROOT.rglob("*.md"))
    assert len(md_files) == 44

    # 1. Zero retired terms across ALL 44 skill markdown files!
    hits: list[str] = []
    for path in md_files:
        text_body = path.read_text(encoding="utf-8")
        rel = path.relative_to(SKILLS_ROOT).as_posix()
        for token in _RETIRED_TOKENS:
            if token in text_body:
                hits.append(f"{rel}: contains retired {token!r}")
    assert hits == [], f"Retired terms found in skills docs:\n" + "\n".join(hits)

    # 2. All stage / role SKILL.md files strictly <= 6,144 UTF-8 bytes!
    for rel in (
        "idea_stage/SKILL.md",
        "plan_stage/SKILL.md",
        "bundle_stage/SKILL.md",
        "target-execution/SKILL.md",
        "reasoning_stage/SKILL.md",
        "research-recorder/SKILL.md",
        "first_creation/SKILL.md",
        "writing-report/SKILL.md",
    ):
        size = len((SKILLS_ROOT / rel).read_bytes())
        assert size <= 6144, f"{rel} exceeds 6 KiB: {size} bytes"

    # 3. Zero retired terms + zero-prior black-box hints across live SemanticOperation descriptions!
    runtime = _runtime(tmp_path / "sweep-ops")
    try:
        gateway = _make_full_gateway(runtime)
        all_ops = dict(gateway._operations)
        rec_op = RecorderChannels().operation
        all_ops[rec_op.semantic_operation_id] = rec_op
        w_op = content_model_operation(
            runtime.owners.agent_runtime,
            human_collaboration=runtime.owners.human_collaboration,
        )
        all_ops[w_op.semantic_operation_id] = w_op

        op_hits: list[str] = []
        for op_id, op in sorted(all_ops.items()):
            desc = op.description or ""
            for token in _RETIRED_TOKENS:
                if token in desc:
                    op_hits.append(f"{op_id}: contains retired {token!r}")
        assert op_hits == [], f"Retired terms in SemanticOperation descriptions:\n" + "\n".join(op_hits)

        # Verify zero-prior black-box hints exist in tool descriptions!
        assert "不限于 ML" in all_ops["research_graph.baselines.page"].description
        assert "D1" in all_ops["research_graph.datasets.page"].description
        assert "E1" in all_ops["research_graph.environments.page"].description
        assert "L1" in all_ops["research_graph.literature.page"].description
        assert "词法关键词检索" in all_ops["research_graph.questions.page"].description
        assert "Appetite" in all_ops["advancement_engine.research_time.read"].description
        assert "An observation is not a new Budgets" not in all_ops["advancement_engine.research_time.read"].description

        # 4. Razor #12: Validate Gate C `bundle_close` (zero-dispatch + non-null escalation) against live Bundle schema!
        from jsonschema import Draft202012Validator
        from meta_research import bundle_skill

        contract_text = (SKILLS_ROOT / "bundle_stage/references/contract.md").read_text(encoding="utf-8")
        m_close = re.search(r"<!--\s*gate-c:\s*bundle_close\s*-->\s*```json\s*([\s\S]*?)```", contract_text)
        assert m_close is not None, "Missing <!-- gate-c: bundle_close --> example in bundle contract.md"
        close_doc = json.loads(m_close.group(1))
        Draft202012Validator(bundle_skill._bundle_action_schema()).validate(close_doc)
        assert close_doc["action"] == "close_bundle" and close_doc["targets"] is None
        assert close_doc["escalation"] is not None
    finally:
        runtime.close()
