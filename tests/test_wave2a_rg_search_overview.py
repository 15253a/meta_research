"""Regression tests for Wave 2A: RG semantic search, RG.Baseline 7-layer matched_hits,
unified one_line cards across all 6 RG entrypoints, and O(1) time-neutral rg_overview
across all 5 stages (Idea / Plan / Bundle / Target / Reasoning) preserving Exact Replay.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.baseline_identity import resolve_baseline_method_identity
from meta_research.context_presentation import (
    CONTEXT_VIEW_MAX_BYTES,
    stage_context_json,
    stage_context_view,
)
from meta_research.human_research_context import _request_summary, _response_summary
from meta_research.idea_skill import stage_operation_input
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_content import discover_literature, discover_questions, read_content
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import _baseline_operations


# ---------------------------------------------------------------------------
# 1. Shared pure-Python semantic search helper (rg_semantic_search.py)
# ---------------------------------------------------------------------------


def test_rg_semantic_search_multiterm_phrases_key_hash_exclusion_and_ranking():
    from meta_research.rg_semantic_search import (
        extract_semantic_fields,
        extract_snippet,
        parse_query,
        score_semantic_fields,
    )

    # Multi-word & quoted phrase parsing (including CJK and hyphenated identifiers)
    parsed = parse_query('"peak amplitude" neurokit2 ecg-7 皮电')
    assert parsed.phrases == ("peak amplitude",)
    assert parsed.tokens == ("neurokit2", "ecg-7", "皮电")

    # Recursive extraction skips JSON keys, hashes, receipts, schema_ref, timestamps
    doc = {
        "schema_ref": "meta-research/dataset-register/v1",
        "status": "executed",
        "protocol": {"version": "2026"},
        "role": "evidence",
        "payload_hash": "deadbeef" * 8,
        "content_hash": "0123456789abcdef" * 4,
        "receipt": {"issuer": "research_graph", "receipt_ref": "rcpt_secret", "payload_hash": "f" * 64},
        "name": "NeuroKit2 ECG-7 biosignal cohort",
        "meaning": "Measured peak amplitude for 皮电 and cardiac windows.",
        "notes": "See target_abc123 for raw run outputs.",
        "created_at": 1700000000.0,
    }
    fields = extract_semantic_fields(doc)
    joined_values = " ".join(val.lower() for _, val, _ in fields)

    # JSON keys ("protocol", "status", "version", "schema_ref") MUST NOT leak into searchable values
    for json_key_noise in ("protocol", "status", "version", "schema_ref", "research_graph", "rcpt_secret"):
        assert score_semantic_fields(parse_query(json_key_noise), fields) is None, json_key_noise

    # Hash substrings (64-hex SHA256 values) MUST NOT false-match ordinary queries
    assert score_semantic_fields(parse_query("deadbeef"), fields) is None

    # Explicit entity ref value IS still searchable
    assert score_semantic_fields(parse_query("target_abc123"), fields) is not None

    # Multi-word + quoted exact phrase + CJK matches
    match = score_semantic_fields(parsed, fields)
    assert match is not None
    # Reversed phrase inside quotes MUST fail
    assert score_semantic_fields(parse_query('"amplitude peak" neurokit2'), fields) is None
    # Snippet is clean human prose <= 140 chars
    snippet = extract_snippet(doc["meaning"], ["peak amplitude", "皮电"], max_chars=140)
    assert len(snippet) <= 140
    assert "peak amplitude" in snippet.lower()
    assert not snippet.startswith("{")

    # Time-neutral relevance ranking: name/title match > body match, exact phrase > scattered words
    title_doc = extract_semantic_fields({"name": "neurokit2 ecg baseline", "notes": "older cycle 1"})
    body_doc = extract_semantic_fields({"name": "unrelated run", "notes": "mentions ecg and later neurokit2"})
    q = parse_query("neurokit2 ecg")
    title_score = score_semantic_fields(q, title_doc)
    body_score = score_semantic_fields(q, body_doc)
    assert title_score is not None and body_score is not None
    assert title_score.sort_key > body_score.sort_key


# ---------------------------------------------------------------------------
# 2. RG.Baseline 7-layer branch-joined matching, matched_hits, baselines.read(query=...)
# ---------------------------------------------------------------------------


def test_rg_baseline_seven_layer_branch_match_matched_hits_read_query_and_time_neutral(tmp_path):
    from test_root_formal_entities import _accept
    from test_target_root_finalizer import _completion_handoff, _root_finalizer_fixture
    from test_baseline_discovery_search import _baseline, _evaluation, _variant

    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        checkpoints = [
            item.relative_path
            for item in _completion_handoff(workspace, evidence).artifacts
            if item.role == "checkpoint"
        ]
        document["formal_runs"] = [
            {
                "run_key": "bandpass-ecg-run",
                "checkpoint_paths": checkpoints,
                "evaluations": [
                    {"attempt_key": "heldout-hrv-eval", "metrics": document["metrics"]},
                ],
            },
            {
                "run_key": "eda-baseline-run",
                "checkpoint_paths": checkpoints,
                "evaluations": [],
            },
        ]
        path.write_text(canonical_json(document))
        _accept(runtime, lifecycle, memory, handle, evidence)

        graph = runtime.owners.research_graph
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        facts = graph.query_target_formal_results(handle.target_ref)
        target_variant = facts[0]["variant_run"]["variant_ref"]
        with runtime._database.read() as connection:
            target_baseline = connection.execute(
                text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
                {"ref": target_variant},
            ).scalar_one()

        # Seed a Cycle 1 foundational baseline (accepted_at=1.0) vs a Cycle 20 newer noisy baseline (accepted_at=9999.0)
        early_b = _baseline(
            runtime,
            SimpleNamespace(quest_ref=quest),
            "neurokit2-hrv-foundation",
            meaning="Foundational neurokit2 HRV extraction pipeline",
            accepted_at=1.0,
        )
        early_v1 = _variant(runtime, early_b, "v1-bandpass", description="45Hz bandpass ECG cleaning")
        _evaluation(runtime, SimpleNamespace(quest_ref=quest), early_v1, "ev1", description="stratified-cv protocol")
        early_v2 = _variant(runtime, early_b, "v2-notch", description="60Hz notch filter only")
        _evaluation(runtime, SimpleNamespace(quest_ref=quest), early_v2, "ev2", description="leave-one-out protocol")

        late_b = _baseline(
            runtime,
            SimpleNamespace(quest_ref=quest),
            "unrelated-late-method",
            meaning="Some late experiment",
            accepted_at=9999999999.0,
        )
        _variant(runtime, late_b, "late-v1", description="mentions neurokit2 in passing footnote")

        # 2a. Cross-branch isolation: v1 has "bandpass" & "stratified-cv", v2 has "notch" & "leave-one-out".
        # Same-branch cross-layer query (Baseline + Variant + Evaluation) MUST match!
        same_branch = graph.query_baselines(
            quest_ref=quest, query="neurokit2 bandpass stratified-cv"
        )
        assert [item["baseline_ref"] for item in same_branch["items"]] == [early_b]
        item = same_branch["items"][0]
        # No 600-char truncated JSON!
        assert "one_line" in item and 0 < len(item["one_line"]) <= 200
        assert not item["one_line"].lstrip().startswith("{")
        assert not item["summary"].lstrip().startswith("{")
        assert len(item["summary"]) <= 200

        # matched_hits attached (1..3 items) with exact required structure
        hits = item.get("matched_hits")
        assert isinstance(hits, list) and 1 <= len(hits) <= 3
        for hit in hits:
            assert hit["level"] in {
                "baseline", "variant", "evaluation", "variant_run",
                "evaluation_attempt", "metric_result", "artifact",
            }
            assert isinstance(hit["ref"], str) and hit["ref"]
            assert "parent_variant_ref" in hit
            assert isinstance(hit["granularity_note"], str) and 0 < len(hit["granularity_note"]) <= 160
            assert isinstance(hit["snippet"], str) and 0 < len(hit["snippet"]) <= 140
            assert not hit["snippet"].lstrip().startswith("{")
            assert isinstance(hit["reader"], dict) and set(hit["reader"]) == {"operation_id", "arguments"}

        # Cross-variant mismatch ("bandpass" on v1 + "leave-one-out" on v2) MUST NOT false-match!
        cross_variant = graph.query_baselines(
            quest_ref=quest, query="bandpass leave-one-out"
        )
        assert cross_variant["items"] == []

        # 2b. Time-neutral ranking: Cycle 1 early_b (matches in method_key + meaning) MUST rank ABOVE late_b (accepted_at=9999999999.0)!
        ranked = graph.query_baselines(quest_ref=quest, query="neurokit2")
        assert [it["baseline_ref"] for it in ranked["items"]] == [early_b, late_b]

        # 2c. Cross-7-layer match on real Target baseline: run_key + attempt_key + metric_name/artifact
        deep = graph.query_baselines(
            quest_ref=quest, query="bandpass-ecg-run heldout-hrv-eval result_content"
        )
        assert [it["baseline_ref"] for it in deep["items"]] == [target_baseline]
        deep_hits = deep["items"][0]["matched_hits"]
        assert 1 <= len(deep_hits) <= 3
        assert any(h["parent_variant_ref"] == target_variant for h in deep_hits)

        # 2d. JSON key exclusion on baselines.page: searching "status" or "protocol" must NOT match everything
        assert graph.query_baselines(quest_ref=quest, query="status")["items"] == []
        assert graph.query_baselines(quest_ref=quest, query="method_contract")["items"] == []

        # 2e. method_contract_hash fast path
        mhash = graph.query_baseline(early_b)["method_contract_hash"]
        fast = graph.query_baselines(quest_ref=quest, method_contract_hash=mhash)
        assert [it["baseline_ref"] for it in fast["items"]] == [early_b]
        assert fast["items"][0]["match_kind"] == "exact_content_candidate"

        # 2f. baselines.read(query=...) one-hop filtering on variants & relations + MCP schema check
        v_filtered = graph.query_baseline_variants(early_b, quest_ref=quest, query="notch")
        assert [v["variant_ref"] for v in v_filtered["items"]] == [early_v2]
        assert not v_filtered["items"][0]["recipe_summary"].lstrip().startswith("{")
        assert len(v_filtered["items"][0]["one_line"]) <= 200

        r_filtered = graph.query_baseline_relations(
            target_baseline, relation="runs", quest_ref=quest, query="eda-baseline-run"
        )
        assert len(r_filtered["items"]) == 1
        assert "eda-baseline-run" in r_filtered["items"][0]["one_line"]
        assert r_filtered["items"][0]["summary"] == "eda-baseline-run"

        a_filtered = graph.query_baseline_relations(
            target_baseline, relation="artifacts", quest_ref=quest, query="result_content"
        )
        assert len(a_filtered["items"]) >= 1
        assert all(item["role"] == "result_content" for item in a_filtered["items"])

        # MCP gateway schema exposes `query` on research_graph.baselines.read
        ops = {op.semantic_operation_id: op for op in _baseline_operations(graph, runtime.owners.agent_runtime)}
        assert "query" in ops["research_graph.baselines.read"].input_schema["properties"]
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3. All 6 RG entrypoints: one_line cards, query+question_ref, literature fixes, HR cards
# ---------------------------------------------------------------------------


def test_datasets_and_environments_allow_query_plus_question_ref_and_have_one_line(tmp_path):
    from test_public_manual_question_lifecycle import _confirm_waived_manual_question
    from test_research_datasets import _asset, _quest, _runtime

    runtime = _runtime(tmp_path / "rg-ds-env")
    try:
        graph = runtime.owners.research_graph
        human = runtime.owners.human_collaboration
        q1 = _quest(runtime, "q1-biosignal")
        _confirm_waived_manual_question(
            human, quest_ref=q1.quest_ref, parent_question_ref=q1.question_ref, key_prefix="q2-child"
        )
        for _ in range(8):
            if not human.reconcile_once():
                break
        q2 = next(q for q in graph.query_question_tree(q1.quest_ref) if q.question_ref != q1.question_ref)

        # Register 2 datasets with single-layer snapshots & references across q1 and q2
        b1 = _asset(runtime, content=b"ecg,rsp,eda\n1,2,3\n", key="ecg-csv")
        b2 = _asset(runtime, content=b"mic\n0.1\n", key="mic-csv")
        for b in (b1, b2):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="role-" + b.version_ref)
        d_ecg = graph.register_dataset(
            semantic_key="biosig:ecg",
            name="ECG 100Hz Cohort",
            meaning="Four-event cardiac recordings for stress study. Filtered 100Hz ECG epochs.",
            metadata={"rate_hz": 100},
            notes="Cleaned baseline cohort",
            selections=[{"version_ref": b1.version_ref, "path": None}],
            quest_ref=q1.quest_ref,
            idempotency_key="ds-ecg",
        )
        d_noise = graph.register_dataset(
            semantic_key="biosig:noise",
            name="Unrelated Audio Logs",
            meaning="Room microphone noise floor. Raw microphone recordings.",
            metadata={"rate_hz": 44100},
            notes="Not used for HRV",
            selections=[{"version_ref": b2.version_ref, "path": None}],
            quest_ref=q1.quest_ref,
            idempotency_key="ds-noise",
        )
        ref_q1_ecg = graph.reference_dataset(
            dataset_ref=d_ecg["dataset_ref"],
            question_ref=q1.question_ref,
            purpose="Primary HRV analysis",
            idempotency_key="ref-q1-ecg",
        )
        graph.reference_dataset(
            dataset_ref=d_noise["dataset_ref"],
            question_ref=q1.question_ref,
            purpose="Background acoustic check",
            idempotency_key="ref-q1-noise",
        )
        graph.reference_dataset(
            dataset_ref=d_ecg["dataset_ref"],
            question_ref=q2.question_ref,
            purpose="Follow-up HRV replication",
            idempotency_key="ref-q2-ecg",
        )

        # Combined query + question_ref on datasets.page!
        combined = graph.query_datasets(
            question_ref=q1.question_ref, query="ECG HRV", quest_ref=q1.quest_ref
        )
        assert combined["kind"] == "reference"
        assert [item["dataset_reference_ref"] for item in combined["items"]] == [ref_q1_ecg["dataset_reference_ref"]]
        assert "one_line" in combined["items"][0] and len(combined["items"][0]["one_line"]) <= 200

        # Standalone multi-word search + JSON key exclusion + one_line on datasets.page
        multi = graph.query_datasets(query="cardiac epochs", quest_ref=q1.quest_ref)
        assert [item["dataset_ref"] for item in multi["items"]] == [d_ecg["dataset_ref"]]
        assert "one_line" in multi["items"][0] and len(multi["items"][0]["one_line"]) <= 200
        assert graph.query_datasets(query="schema_ref", quest_ref=q1.quest_ref)["items"] == []

        # Invalid dataset filter combinations still rejected
        with pytest.raises(OwnerConflict, match="dataset_page_filter_invalid"):
            graph.query_datasets(dataset_ref=d_ecg["dataset_ref"], semantic_key="biosig:ecg")
        with pytest.raises(OwnerConflict, match="dataset_page_filter_invalid"):
            graph.query_datasets(query="ECG", dataset_ref=d_ecg["dataset_ref"])

        # Environments: register 2, reference both on q1, test query + question_ref combined!
        e_gpu = graph.register_environment(
            semantic_key="compute:a100-neurokit",
            name="A100 NeuroKit2 Python Environment",
            meaning="CUDA 12.4 + NeuroKit2 0.2.10 for biosignal processing.",
            source="/opt/conda/envs/neurokit2",
            quest_ref=q1.quest_ref,
            idempotency_key="env-gpu",
        )
        e_cpu = graph.register_environment(
            semantic_key="compute:cpu-latex",
            name="CPU TeXLive Container",
            meaning="Document typesetting environment.",
            source="/usr/bin/xelatex",
            quest_ref=q1.quest_ref,
            idempotency_key="env-cpu",
        )
        eref_gpu = graph.reference_environment(
            environment_ref=e_gpu["environment_ref"],
            question_ref=q1.question_ref,
            purpose="Run HRV feature pipeline",
            idempotency_key="eref-gpu",
        )
        graph.reference_environment(
            environment_ref=e_cpu["environment_ref"],
            question_ref=q1.question_ref,
            purpose="Render PDF report",
            idempotency_key="eref-cpu",
        )

        env_combined = graph.query_environments(
            question_ref=q1.question_ref, query="NeuroKit2 HRV", quest_ref=q1.quest_ref
        )
        assert env_combined["kind"] == "reference"
        assert [item["environment_reference_ref"] for item in env_combined["items"]] == [eref_gpu["environment_reference_ref"]]
        assert "one_line" in env_combined["items"][0] and len(env_combined["items"][0]["one_line"]) <= 200
        assert graph.query_environments(query="schema_ref", quest_ref=q1.quest_ref)["items"] == []

        # Invalid environment filter combination still rejected
        with pytest.raises(OwnerConflict, match="environment_page_filter_invalid"):
            graph.query_environments(query="NeuroKit2", semantic_key="compute:a100-neurokit")
    finally:
        runtime.close()


def test_literature_kills_truncated_json_prefilters_and_decouples_unrelated_stage_commits(tmp_path):
    from test_literature_bounded_content import SmallCorpusProvider, make_corpus

    runtime, request, snapshot, _revision = make_corpus(tmp_path / "lit-wave2a", SmallCorpusProvider())
    try:
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        quest_ref = request.accepted_question.quest_ref

        # Seed a stage content row that ACTUALLY references doi:10.1000/large.0 to verify judgment summary is NOT raw truncated JSON!
        with graph._database.write() as conn:
            idea_row = conn.execute(
                text(
                    "SELECT a.content_ref, a.submission_ref, a.payload_json FROM rm_idea_outcome_contents a "
                    "JOIN ae_stage_run_requests r ON r.request_ref=a.request_ref "
                    "WHERE r.quest_ref=:quest LIMIT 1"
                ),
                {"quest": quest_ref},
            ).first()
            assert idea_row is not None

        # Page 1 of literature
        first = discover_literature(graph, memory, quest_ref=quest_ref, limit=1)
        assert len(first["items"]) == 1
        assert first["next_offset"] == 1
        item0 = first["items"][0]
        assert "one_line" in item0 and 0 < len(item0["one_line"]) <= 200
        assert not item0["one_line"].lstrip().startswith("{")

        # Unrelated stage commit update (does NOT cite any literature record) MUST NOT throw research_query_changed!
        with graph._database.write() as conn:
            conn.execute(
                text(
                    "UPDATE rm_idea_outcome_contents SET payload_hash=:hash "
                    "WHERE content_ref=:ref"
                ),
                {"hash": "9" * 64, "ref": idea_row.content_ref},
            )
        second = discover_literature(
            graph,
            memory,
            quest_ref=quest_ref,
            limit=1,
            offset=first["next_offset"],
            query_revision=first["query_revision"],
        )
        assert len(second["items"]) == 1

        # Genuine literature change (registering a new paper) STILL invalidates query_revision!
        graph.register_literature(
            quest_ref=quest_ref,
            record_ref="doi:10.1000/new-neurokit-paper",
            title="NeuroKit2 Biosignal Toolbox",
            source="Makowski et al. 2021",
            fulltext_status="missing",
            asset_bindings=[],
            idempotency_key="lit-new",
        )
        with pytest.raises(OwnerConflict, match="research_query_changed"):
            discover_literature(
                graph,
                memory,
                quest_ref=quest_ref,
                limit=1,
                offset=first["next_offset"],
                query_revision=first["query_revision"],
            )

        # Multi-word search across title + source & JSON key exclusion
        found = discover_literature(graph, memory, quest_ref=quest_ref, query="NeuroKit2 Makowski")
        assert [it["record_ref"] for it in found["items"]] == ["doi:10.1000/new-neurokit-paper"]
        assert "one_line" in found["items"][0] and len(found["items"][0]["one_line"]) <= 200
        assert discover_literature(graph, memory, quest_ref=quest_ref, query="fulltext_status")["items"] == []

        # DeepFetch stage judgment summary MUST NOT be raw truncated JSON (`json.dumps[:1200]`)
        # Simulate a stage content row that mentions doi:10.1000/large.0 via monkeypatch on memory.query_idea_outcome_content
        with graph._database.write() as conn:
            payload_obj = json.loads(idea_row.payload_json)
            payload_obj["exploration_scope"] = "Evaluated doi:10.1000/large.0 for baseline comparison. " + ("detail " * 200)
            conn.execute(
                text("UPDATE rm_idea_outcome_contents SET payload_json=:payload WHERE content_ref=:ref"),
                {"payload": canonical_json(payload_obj), "ref": idea_row.content_ref},
            )
        orig_query_idea = memory.query_idea_outcome_content
        memory.query_idea_outcome_content = lambda sub_ref: SimpleNamespace(outcome=payload_obj)
        try:
            lit_with_j = discover_literature(graph, memory, quest_ref=quest_ref, record_ref="doi:10.1000/large.0")
            assert len(lit_with_j["items"]) == 1
            judgments = lit_with_j["items"][0]["judgments"]
            assert len(judgments) >= 1
            jsum = judgments[0]["summary"]
            assert not jsum.lstrip().startswith("{"), f"Raw truncated JSON leaked in literature judgment: {jsum[:80]!r}"
            assert len(jsum) <= 200
        finally:
            memory.query_idea_outcome_content = orig_query_idea
    finally:
        runtime.close()


def test_questions_and_human_requests_semantic_search_and_one_line_cards(tmp_path):
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "rg-q-hr")
    try:
        quest_obj = _quest(runtime, "q-hr")
        quest = quest_obj.quest_ref
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        hc = runtime.owners.human_collaboration

        # Question page has compact one_line <= 200 & JSON key exclusion
        q_page = discover_questions(graph, memory, quest_ref=quest)
        assert len(q_page["items"]) == 1
        assert "one_line" in q_page["items"][0] and 0 < len(q_page["items"][0]["one_line"]) <= 200
        assert discover_questions(graph, memory, quest_ref=quest, query="unknown_statement")["items"] == []

        # HumanRequest semantic search + "请求了什么 + 答复了什么" one_line card
        req_open = runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Provide calibration table for EEG-7",
            business_purpose="Verify sensor gain before baseline run",
            target_assertion={"quest_ref": quest},
            acceptance_conditions=("Upload calibration CSV",),
            direct_waiter={"waiter_ref": "w-open", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="hr-open",
        )
        req_ans = runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Confirm ECG sampling rate and channel ordering",
            business_purpose="Prevent column misalignment between RSP and EDA",
            target_assertion={"quest_ref": quest},
            acceptance_conditions=("State exact column headers",),
            direct_waiter={"waiter_ref": "w-ans", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="hr-ans",
        )
        hc.respond_to_human_request(
            req_ans["request_ref"],
            decision="provided",
            facts={"channels": "ECG,RSP,EDA,Photosensor", "rate_hz": 100},
            note="Columns are ECG, RSP, EDA, Photosensor at 100 Hz.",
            idempotency_key="hr-ans-reply",
        )

        # Multi-word search across request + reply!
        hr_match = hc.query_research_help_page(quest_ref=quest, query="misalignment Photosensor")
        assert [it["request_ref"] for it in hr_match["items"]] == [req_ans["request_ref"]]
        # JSON key exclusion: searching "quest_ref" must NOT match
        assert hc.query_research_help_page(quest_ref=quest, query="quest_ref")["items"] == []

        # _request_summary produces crisp "请求了什么 + 答复了什么" one_line (<= 200 chars)
        ans_card = _request_summary(hr_match["items"][0])
        assert "one_line" in ans_card and len(ans_card["one_line"]) <= 200
        assert "请求:" in ans_card["one_line"]
        assert "答复:" in ans_card["one_line"]
        assert "provided" in ans_card["one_line"]

        open_page = hc.query_research_help_page(quest_ref=quest, query="calibration EEG-7")
        assert [it["request_ref"] for it in open_page["items"]] == [req_open["request_ref"]]
        open_card = _request_summary(open_page["items"][0])
        assert "one_line" in open_card and len(open_card["one_line"]) <= 200
        assert "待答复" in open_card["one_line"]
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 4. O(1) ~2KB Time-Neutral rg_overview across ALL 5 stages + Exact Replay invariance
# ---------------------------------------------------------------------------


def test_rg_overview_is_bounded_o1_and_preserves_cycle1_foundations_amidst_25_newer_assets(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_baseline_discovery_search import _baseline, _variant
    from test_public_manual_question_lifecycle import _confirm_waived_manual_question
    from test_research_datasets import _asset, _quest, _runtime

    runtime = _runtime(tmp_path / "rg-overview-o1")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration
        root_q = _quest(runtime, "cycle1-root")

        # Create child question (Cycle 2)
        _confirm_waived_manual_question(
            human, quest_ref=root_q.quest_ref, parent_question_ref=root_q.question_ref, key_prefix="cycle2-child"
        )
        for _ in range(8):
            if not human.reconcile_once():
                break
        child_q = next(q for q in graph.query_question_tree(root_q.quest_ref) if q.question_ref != root_q.question_ref)

        # Cycle 1 FOUNDATIONAL assets (earliest accepted_at, high structural reuse / ancestor linkage)
        c1_baseline = _baseline(
            runtime,
            SimpleNamespace(quest_ref=root_q.quest_ref),
            "cycle1-foundational-baseline",
            meaning="Cycle 1 core biosignal baseline",
            accepted_at=1.0,
        )
        for idx in range(4):
            _variant(runtime, c1_baseline, f"c1-var-{idx}", description=f"Foundational variant {idx}")

        c1_asset = _asset(runtime, content=b"master,data\n1,2\n", key="c1-asset")
        graph.accept_asset_role(binding=c1_asset, role="evidence", quest_ref=root_q.quest_ref, idempotency_key="c1-role")
        c1_dataset = graph.register_dataset(
            semantic_key="cycle1:foundational-dataset",
            name="Cycle 1 Master Biosignal Dataset",
            meaning="Primary cohort shared across all cycles",
            selections=[{"version_ref": c1_asset.version_ref, "path": None}],
            quest_ref=root_q.quest_ref,
            idempotency_key="c1-ds",
        )
        graph.reference_dataset(
            dataset_ref=c1_dataset["dataset_ref"],
            question_ref=root_q.question_ref,
            purpose="Root analysis",
            idempotency_key="c1-ref-root",
        )
        graph.reference_dataset(
            dataset_ref=c1_dataset["dataset_ref"],
            question_ref=child_q.question_ref,
            purpose="Child analysis",
            idempotency_key="c1-ref-child",
        )

        c1_env = graph.register_environment(
            semantic_key="cycle1:master-env",
            name="Cycle 1 Primary GPU Env",
            meaning="Core CUDA + NeuroKit2 runtime",
            source="/opt/env/master",
            quest_ref=root_q.quest_ref,
            idempotency_key="c1-env",
        )
        graph.reference_environment(
            environment_ref=c1_env["environment_ref"],
            question_ref=root_q.question_ref,
            purpose="Primary runtime",
            idempotency_key="c1-env-ref-root",
        )
        graph.reference_environment(
            environment_ref=c1_env["environment_ref"],
            question_ref=child_q.question_ref,
            purpose="Child runtime",
            idempotency_key="c1-env-ref-child",
        )

        c1_lit = graph.register_literature(
            quest_ref=root_q.quest_ref,
            record_ref="doi:10.1000/cycle1-seminal",
            title="Cycle 1 Seminal Biosignal Paper",
            source="Seminal Authors 2021",
            fulltext_status="missing",
            asset_bindings=[],
            idempotency_key="c1-lit",
        )
        graph.reference_literature(
            quest_ref=root_q.quest_ref,
            literature_ref=c1_lit["ref"],
            question_ref=root_q.question_ref,
            purpose="Seminal framework",
            idempotency_key="c1-lit-ref-root",
        )
        graph.reference_literature(
            quest_ref=root_q.quest_ref,
            literature_ref=c1_lit["ref"],
            question_ref=child_q.question_ref,
            purpose="Child replication",
            idempotency_key="c1-lit-ref-child",
        )

        # Now flood the quest with 25 NEWER noisy Cycle 2-26 assets!
        for i in range(25):
            _baseline(
                runtime,
                SimpleNamespace(quest_ref=root_q.quest_ref),
                f"noisy-late-baseline-{i:02d}",
                meaning=f"Noisy trial {i}",
                accepted_at=1000.0 + i,
            )
            graph.register_dataset(
                semantic_key=f"noisy:ds-{i:02d}",
                name=f"Noisy Dataset {i}",
                meaning=f"One-off scratch dataset {i}",
                selections=[{"version_ref": c1_asset.version_ref, "path": None}],
                quest_ref=root_q.quest_ref,
                idempotency_key=f"noisy-ds-{i}",
            )
            graph.register_environment(
                semantic_key=f"noisy:env-{i:02d}",
                name=f"Noisy Env {i}",
                meaning=f"Scratch env {i}",
                source=f"/tmp/env-{i}",
                quest_ref=root_q.quest_ref,
                idempotency_key=f"noisy-env-{i}",
            )
            graph.register_literature(
                quest_ref=root_q.quest_ref,
                record_ref=f"doi:10.1000/noisy-{i:02d}",
                title=f"Noisy Late Paper {i}",
                source="Late source",
                fulltext_status="missing",
                asset_bindings=[],
                idempotency_key=f"noisy-lit-{i}",
            )

        overview = build_rg_overview(
            graph,
            memory,
            quest_ref=root_q.quest_ref,
            current_question_ref=child_q.question_ref,
            human_collaboration=human,
        )
        assert overview is not None
        assert overview["schema_ref"] == "meta-research/rg-overview/v1"
        assert "time_neutral_note" in overview

        # Strictly bounded O(1) size <= 2560 bytes even with 100+ total assets!
        encoded_bytes = len(canonical_json(overview).encode("utf-8"))
        print(f"RG_OVERVIEW_BYTES_WITH_100PLUS_ASSETS={encoded_bytes}")
        assert encoded_bytes <= 2560, f"rg_overview exceeded O(1) cap: {encoded_bytes} bytes"

        # Accurate total counts and next_readers across all 6 entrypoints
        assert overview["question_tree"]["count"] == 2
        assert overview["baselines"]["count"] == 26
        assert overview["datasets"]["count"] == 26
        assert overview["environments"]["count"] == 26
        assert overview["literature"]["count"] == 26
        assert "human_requests" in overview and "next_reader" in overview["human_requests"]
        assert overview["budget"] == {"max_bytes": 2560, "trimmed": True}

        # Two-step T8/R5 budget trim keeps root+current question_tree nodes and
        # clears cabinet pointers when 6 sections exceed 2560B (counts & next_readers remain).
        assert root_q.question_ref in [n["ref"] for n in overview["question_tree"]["nodes"]]
        assert child_q.question_ref in [n["ref"] for n in overview["question_tree"]["nodes"]]
        for sec in ("baselines", "datasets", "environments", "literature", "materials"):
            assert "next_reader" in overview[sec]

        # Measure single-card one_line sizes across all 6 RG entrypoints
        q_card = discover_questions(graph, memory, quest_ref=root_q.quest_ref, limit=1)["items"][0]
        b_card = graph.query_baselines(quest_ref=root_q.quest_ref, limit=1)["items"][0]
        d_card = graph.query_datasets(quest_ref=root_q.quest_ref, limit=1)["items"][0]
        e_card = graph.query_environments(quest_ref=root_q.quest_ref, limit=1)["items"][0]
        l_card = discover_literature(graph, memory, quest_ref=root_q.quest_ref, limit=1)["items"][0]
        card_metrics = {
            "question_one_line_bytes": len(q_card["one_line"].encode("utf-8")),
            "baseline_one_line_bytes": len(b_card["one_line"].encode("utf-8")),
            "dataset_one_line_bytes": len(d_card["one_line"].encode("utf-8")),
            "environment_one_line_bytes": len(e_card["one_line"].encode("utf-8")),
            "literature_one_line_bytes": len(l_card["one_line"].encode("utf-8")),
            "baseline_full_card_bytes": len(canonical_json(b_card).encode("utf-8")),
            "literature_full_card_bytes": len(canonical_json(l_card).encode("utf-8")),
            "rg_overview_bytes": encoded_bytes,
        }
        print("WAVE2A_CARD_METRICS=" + canonical_json(card_metrics))
        for k, v in card_metrics.items():
            if k.endswith("_one_line_bytes"):
                assert 0 < v <= 260, (k, v)
    finally:
        runtime.close()


def test_all_five_stages_receive_rg_overview_without_mutating_context_pack_hash(tmp_path):
    from meta_research.bundle_skill import CodexBundleSkillAdapter
    from meta_research.idea_skill import CodexIdeaSkillAdapter
    from meta_research.plan_skill import CodexPlanSkillAdapter
    from meta_research.reasoning_skill import CodexReasoningSkillAdapter
    import test_idea_skill_contract as idea_fixtures
    import test_plan_skill_adapter as plan_fixtures
    import test_bundle_skill_adapter as bundle_fixtures
    import test_reasoning_skill_adapter as reasoning_fixtures
    from test_target_root_finalizer import _root_finalizer_fixture

    sample_overview = {
        "schema_ref": "meta-research/rg-overview/v1",
        "quest_ref": "quest:1",
        "current_question_ref": "question:1",
        "time_neutral_note": "Bounded structural map; use next_reader to search all cycles.",
        "question_tree": {"count": 1, "active_count": 1, "nodes": [], "next_reader": {"operation_id": "research_graph.questions.page", "arguments": {"offset": 0, "limit": 25}}},
        "baselines": {"count": 1, "pointers": [], "next_reader": {"operation_id": "research_graph.baselines.page", "arguments": {"offset": 0, "limit": 25}}},
        "datasets": {"count": 0, "pointers": [], "next_reader": {"operation_id": "research_graph.datasets.page", "arguments": {"offset": 0, "limit": 25}}},
        "environments": {"count": 0, "pointers": [], "next_reader": {"operation_id": "research_graph.environments.page", "arguments": {"offset": 0, "limit": 25}}},
        "literature": {"count": 0, "pointers": [], "next_reader": {"operation_id": "research_graph.literature.page", "arguments": {"offset": 0, "limit": 25}}},
        "human_requests": {"count": 0, "open_count": 0, "pointers": [], "next_reader": {"operation_id": "human_interaction.read", "arguments": {"entry_kind": "requests", "limit": 12}}},
    }

    # A. Direct presentation-layer check: Exact Replay (context_pack_hash) 100% unchanged!
    pack = {
        "schema_ref": "meta-research/idea-context-pack/v4",
        "cycle_ref": "cycle:1",
        "prior_accepted_bindings": [],
    }
    before_hash = canonical_hash(pack)
    before_copy = deepcopy(pack)
    view_with = stage_context_view(
        "idea", pack, context_pack_ref="ctx:1", context_pack_hash=before_hash, rg_overview=sample_overview
    )
    assert canonical_hash(pack) == before_hash
    assert pack == before_copy
    assert view_with["source_context_pack_hash"] == before_hash
    assert view_with["rg_overview"] == sample_overview
    assert "rg_overview" not in view_with["sections"]

    # B. Idea stage adapter delivers rg_overview and preserves stage_operation_input identity
    idea_runner = idea_fixtures._SequenceRunner([{"outcome": idea_fixtures._idea_set()}])
    idea_adapter = CodexIdeaSkillAdapter(
        tmp_path / "idea-p",
        executable=str(idea_fixtures._fake_codex_executable(tmp_path / "codex-idea", read_all_input=True)),
        process_runner=idea_runner,
    )
    idea_req_base = idea_fixtures._request(runtime_binding=idea_adapter.runtime_binding())
    idea_req = replace(idea_req_base, rg_overview=sample_overview)
    assert stage_operation_input(idea_req, "idea") == stage_operation_input(idea_req_base, "idea")
    idea_adapter.generate_draft(idea_req)
    idea_view_line = next(l for l in idea_runner.calls[0][1].splitlines() if l.startswith("provider_context_view="))
    idea_view = json.loads(idea_view_line.split("=", 1)[1])
    assert idea_view["rg_overview"] == sample_overview
    assert idea_view["source_context_pack_hash"] == idea_req.context_pack_hash

    # C. Plan stage adapter delivers rg_overview
    plan_doc = deepcopy(plan_fixtures._plan())
    plan_doc["answer_contract"].pop("answer_contract_hash", None)
    plan_runner = plan_fixtures._SequenceRunner([{"plan": plan_doc}])
    plan_adapter = CodexPlanSkillAdapter(
        tmp_path / "plan-p",
        executable=str(plan_fixtures._fake_codex(tmp_path / "codex-plan")),
        process_runner=plan_runner,
    )
    plan_req_base = plan_fixtures._request(runtime_binding=plan_adapter.runtime_binding())
    plan_req = replace(plan_req_base, rg_overview=sample_overview)
    assert stage_operation_input(plan_req, "plan") == stage_operation_input(plan_req_base, "plan")
    plan_adapter.generate_draft(plan_req)
    plan_view_line = next(l for l in plan_runner.calls[0][1].splitlines() if l.startswith("provider_context_view="))
    plan_view = json.loads(plan_view_line.split("=", 1)[1])
    assert plan_view["rg_overview"] == sample_overview
    assert plan_view["source_context_pack_hash"] == plan_req.context_pack_hash

    # D. Bundle stage request + presentation delivers rg_overview without mutating stage_operation_input
    from meta_research.bundle_skill import BundleSkillRequest
    from meta_research.reasoning_skill import ReasoningSkillRequest
    bundle_plan = bundle_fixtures._plan_document()
    bundle_adapter = CodexBundleSkillAdapter(
        tmp_path / "bundle-p",
        executable=str(bundle_fixtures._fake_codex(tmp_path / "codex-bundle")),
    )
    bundle_pack = {"schema_ref": "meta-research/bundle-context-pack/v1", "cycle_ref": "cycle:1"}
    bundle_pack_hash = canonical_hash(bundle_pack)
    bundle_req_base = BundleSkillRequest(
        stage_request_ref="req:bundle:1",
        run_ref="run:bundle:1",
        attempt_ref="att:bundle:1",
        fence_ref="fence:bundle:1",
        cycle_ref="cycle:1",
        question_ref="question:1",
        formal_plan_ref="plan:1",
        context_pack_ref="ctx:bundle:1",
        context_pack_hash=bundle_pack_hash,
        context_pack=bundle_pack,
        accepted_question_content=bundle_fixtures._question_content(),
        plan_document=bundle_plan,
        root_session_ref="root:bundle:1",
        runtime_binding=bundle_adapter.runtime_binding(),
        inbox_checkpoint=bundle_fixtures._inbox_checkpoint(
            run_ref="run:bundle:1", attempt_ref="att:bundle:1", fence_ref="fence:bundle:1"
        ),
    )
    bundle_req = replace(bundle_req_base, rg_overview=sample_overview)
    assert stage_operation_input(bundle_req, "bundle") == stage_operation_input(bundle_req_base, "bundle")
    bundle_view_json = stage_context_json(
        "bundle",
        bundle_req.context_pack,
        context_pack_ref=bundle_req.context_pack_ref,
        context_pack_hash=bundle_req.context_pack_hash,
        rg_overview=bundle_req.rg_overview,
    )
    assert json.loads(bundle_view_json)["rg_overview"] == sample_overview
    assert canonical_hash(bundle_pack) == bundle_pack_hash

    # E. Reasoning stage request + presentation delivers rg_overview without mutating stage_operation_input
    reasoning_adapter = CodexReasoningSkillAdapter(
        tmp_path / "reasoning-p",
        executable=str(bundle_fixtures._fake_codex(tmp_path / "codex-reasoning")),
    )
    reasoning_pack = {"schema_ref": "meta-research/reasoning-context-pack/v1", "cycle_ref": "cycle:1"}
    reasoning_pack_hash = canonical_hash(reasoning_pack)
    reasoning_req_base = ReasoningSkillRequest(
        stage_request_ref="req:reasoning:1",
        run_ref="run:reasoning:1",
        attempt_ref="att:reasoning:1",
        fence_ref="fence:reasoning:1",
        cycle_ref="cycle:1",
        question_ref="question:1",
        quest_ref="quest:1",
        goal_revision_ref="goal:1",
        foreground_epoch=1,
        context_pack_ref="ctx:reasoning:1",
        context_pack_hash=reasoning_pack_hash,
        context_pack=reasoning_pack,
        accepted_question_content=bundle_fixtures._question_content(),
        frozen_evidence_closure=(),
        root_session_ref="root:reasoning:1",
        runtime_binding=reasoning_adapter.runtime_binding(),
    )
    reasoning_req = replace(reasoning_req_base, rg_overview=sample_overview)
    assert stage_operation_input(reasoning_req, "reasoning") == stage_operation_input(reasoning_req_base, "reasoning")
    reasoning_view_json = stage_context_json(
        "reasoning",
        reasoning_req.context_pack,
        context_pack_ref=reasoning_req.context_pack_ref,
        context_pack_hash=reasoning_req.context_pack_hash,
        rg_overview=reasoning_req.rg_overview,
    )
    assert json.loads(reasoning_view_json)["rg_overview"] == sample_overview
    assert canonical_hash(reasoning_pack) == reasoning_pack_hash

    # F. Target stage: query_target_research_context stays 100% immutable (NO rg_overview),
    #    while query_target_reading_context injects live rg_overview OUTSIDE frozen_input_manifest_path!
    #    Mutating RG between materialize & verify/re-materialize MUST preserve byte-identical manifest.json.
    t_runtime, _lifecycle, _memory, _authority, handle, _workspace, _evidence = _root_finalizer_fixture(tmp_path / "target-ov")
    try:
        t_graph = t_runtime.target_run_authorities.research_graph
        t_agent = t_runtime.target_run_authorities.agent_runtime

        frozen_ctx = t_graph.query_target_research_context(target_ref=handle.target_ref)
        assert "rg_overview" not in frozen_ctx

        reading_ctx = t_graph.query_target_reading_context(target_ref=handle.target_ref)
        assert "rg_overview" in reading_ctx
        t_ov = reading_ctx["rg_overview"]
        assert t_ov["schema_ref"] == "meta-research/rg-overview/v1"
        assert len(canonical_json(t_ov).encode("utf-8")) <= 2560
        assert set(t_ov) >= {"question_tree", "baselines", "datasets", "environments", "literature", "human_requests"}

        # Exact Replay check: materialize -> mutate RG -> verify & re-materialize -> byte-identical manifest!
        paths_before = t_agent.materialize_target_workspace_inputs(handle=handle)
        manifest_path = Path(paths_before[0])
        assert manifest_path.name == "manifest.json" and manifest_path.is_file()
        manifest_bytes_before = manifest_path.read_bytes()
        research_ctx_path = manifest_path.parent / "research-context.json"
        assert "rg_overview" not in json.loads(research_ctx_path.read_text(encoding="utf-8"))

        quest_ref = str(t_ov["quest_ref"])
        from test_research_datasets import _asset
        mid_asset = _asset(t_runtime, content=b"mid-run-data", key="mid-run-ds-asset")
        t_runtime.owners.research_graph.accept_asset_role(
            binding=mid_asset, role="evidence", quest_ref=quest_ref, idempotency_key="mid-run-ds-role"
        )
        t_runtime.owners.research_graph.register_dataset(
            semantic_key="mid-run:mutation-ds",
            name="Mid-run mutated dataset",
            meaning="Registered while Target is active",
            selections=[{"version_ref": mid_asset.version_ref, "path": None}],
            quest_ref=quest_ref,
            idempotency_key="mid-run-ds",
        )
        t_runtime.owners.research_graph.register_environment(
            semantic_key="mid-run:mutation-env",
            name="Mid-run mutated env",
            meaning="Registered while Target is active",
            source="/tmp/mid-run-env",
            quest_ref=quest_ref,
            idempotency_key="mid-run-env",
        )

        # Must NOT fail with target_run_workspace_input_integrity_invalid!
        t_agent.verify_target_workspace_inputs(handle=handle)
        paths_after = t_agent.materialize_target_workspace_inputs(handle=handle)
        assert Path(paths_after[0]).read_bytes() == manifest_bytes_before

        # Meanwhile live reading context sees the newly registered Dataset & Environment!
        reading_ctx_after = t_graph.query_target_reading_context(target_ref=handle.target_ref)
        assert reading_ctx_after["rg_overview"]["datasets"]["count"] == t_ov["datasets"]["count"] + 1
        assert reading_ctx_after["rg_overview"]["environments"]["count"] == t_ov["environments"]["count"] + 1
    finally:
        t_runtime.close()


# ---------------------------------------------------------------------------
# 5. Adversarial review regressions (Mediums 1-5 & Minors)
# ---------------------------------------------------------------------------


def test_review_medium4_duplicate_quoted_unquoted_terms_and_hr_float_cursor(tmp_path):
    from meta_research.rg_semantic_search import extract_semantic_fields, parse_query, score_semantic_fields
    from test_research_datasets import _quest, _runtime

    fields = extract_semantic_fields({"name": "ECG peak amplitude analysis"})
    q_dup1 = parse_query('"ecg" ecg')
    assert q_dup1.terms == ("ecg",)
    assert score_semantic_fields(q_dup1, fields) is not None

    q_dup2 = parse_query('"peak" peak amplitude')
    assert q_dup2.terms == ("peak", "amplitude")
    assert score_semantic_fields(q_dup2, fields) is not None

    # HR query cursor must reject float offsets instead of silently truncating
    runtime = _runtime(tmp_path / "hr-float-cursor")
    try:
        q = _quest(runtime, "hr-cursor")
        hc = runtime.owners.human_collaboration
        with pytest.raises(OwnerConflict, match="research_help_cursor_invalid"):
            hc.query_research_help_page(
                quest_ref=q.quest_ref,
                query="something",
                cursor=canonical_json([1.5, "req_1", "a" * 64]),
            )
    finally:
        runtime.close()


def test_review_medium1_rg_overview_reads_reasoning_scientific_outcome_json_claim(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "rg-ov-claim")
    try:
        root_q = _quest(runtime, "reasoning-claim-root")
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        sci_outcome = {
            "quest_ref": root_q.quest_ref,
            "question_ref": root_q.question_ref,
            "disposition": "affirmed",
            "claim": "四次刺激事件均引起显著皮电峰值上升，ECG心率同步加快。",
        }
        # In production rm_reasoning_contents, payload_json nests scientific_outcome under outcome.scientific_outcome,
        # while scientific_outcome_json holds the scientific outcome directly!
        payload_wrapper = {
            "schema_ref": "meta-research/reasoning-attempt-execution/v1",
            "outcome": {"scientific_outcome": sci_outcome},
            "reviewed_draft": {},
            "review": {},
        }
        h1 = "1" * 64
        h2 = "2" * 64
        h3 = "3" * 64
        h4 = "4" * 64
        h5 = "5" * 64
        h6 = "6" * 64
        h7 = "7" * 64
        h8 = "8" * 64
        h9 = "9" * 64
        h10 = "a" * 64
        h11 = "b" * 64
        h12 = "c" * 64
        with runtime._database.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rm_reasoning_contents ("
                    "content_ref, request_ref, cycle_ref, foreground_epoch, context_pack_ref, "
                    "context_pack_json, context_pack_hash, stage_request_receipt_ref, stage_request_receipt_hash, "
                    "run_ref, attempt_ref, fence_ref, submission_ref, outcome_json, payload_json, payload_hash, "
                    "scientific_outcome_ref, scientific_outcome_json, outcome_hash, scientific_disposition, "
                    "transition_kind, transition_ref, transition_json, transition_hash, "
                    "evidence_closure_json, evidence_closure_hash, reviewed_draft_json, reviewed_draft_hash, "
                    "review_json, review_hash, object_path, execution_receipt_kind, execution_receipt_ref, "
                    "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at"
                    ") VALUES ("
                    "'rc:m1', 'req:m1', 'cyc:m1', 1, 'ctx:m1', '{}', :h1, 'sr:m1', :h2, "
                    "'run:m1', 'att:m1', 'f:m1', 'sub:m1', '{}', :payload, :h3, "
                    "'out:m1', :sci, :h4, 'affirmed', "
                    "'next_cycle_proposal', 'tr:m1', :trans, :h5, "
                    "'[]', :h6, '{}', :h7, '{}', :h8, 'obj/m1', 'reasoning_attempt_execution', 'er:m1', :h9, 'rr:m1', :h10, 100.0)"
                ),
                {
                    "h1": h1, "h2": h2, "h3": h3, "h4": h4, "h5": h5,
                    "h6": h6, "h7": h7, "h8": h8, "h9": h9, "h10": h10,
                    "payload": canonical_json(payload_wrapper),
                    "sci": canonical_json(sci_outcome),
                    "trans": canonical_json({
                        "source_quest_ref": root_q.quest_ref,
                        "source_question_ref": root_q.question_ref,
                    }),
                },
            )
            conn.execute(
                text(
                    "INSERT INTO rg_reasoning_outcome_decisions ("
                    "decision_ref, request_ref, submission_ref, run_ref, attempt_ref, fence_ref, "
                    "reasoning_content_ref, reasoning_content_receipt_ref, reasoning_content_receipt_hash, "
                    "payload_hash, scientific_outcome_ref, outcome_hash, scientific_disposition, "
                    "transition_kind, transition_ref, transition_json, transition_hash, "
                    "reviewed_draft_hash, review_hash, decision, outcome_ref, "
                    "feedback_json, feedback_hash, receipt_ref, receipt_hash, decided_at"
                    ") VALUES ("
                    "'dec:m1', 'req:m1', 'sub:m1', 'run:m1', 'att:m1', 'f:m1', "
                    "'rc:m1', 'rr:m1', :h10, :h3, 'out:m1', :h4, 'affirmed', "
                    "'next_cycle_proposal', 'tr:m1', :trans, :h5, "
                    ":h7, :h8, 'accepted', 'out:m1', '[]', :h11, 'drr:m1', :h12, 100.0)"
                ),
                {
                    "h3": h3, "h4": h4, "h5": h5, "h7": h7, "h8": h8,
                    "h10": h10, "h11": h11, "h12": h12,
                    "trans": canonical_json({
                        "source_quest_ref": root_q.quest_ref,
                        "source_question_ref": root_q.question_ref,
                    }),
                },
            )

        overview = build_rg_overview(
            graph, memory, quest_ref=root_q.quest_ref, current_question_ref=root_q.question_ref
        )
        assert overview is not None
        root_node = next(n for n in overview["question_tree"]["nodes"] if n["ref"] == root_q.question_ref)
        assert "四次刺激事件均引起显著皮电峰值上升" in root_node["one_line"]
    finally:
        runtime.close()


def test_review_medium2_rg_overview_pins_current_question_and_root_at_depth6_and_tight_budget(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_public_manual_question_lifecycle import _confirm_waived_manual_question
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "rg-ov-depth6")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        # Build a 6-deep chain: Q1 -> Q2 -> Q3 -> Q4 -> Q5 -> Q6
        q1 = _quest(runtime, "depth-q1")
        chain = [q1.question_ref]
        parent = q1.question_ref
        for depth in range(2, 7):
            _confirm_waived_manual_question(
                human, quest_ref=q1.quest_ref, parent_question_ref=parent, key_prefix=f"depth-q{depth}"
            )
            for _ in range(8):
                if not human.reconcile_once():
                    break
            known = set(chain)
            new_q = next(q.question_ref for q in graph.query_question_tree(q1.quest_ref) if q.question_ref not in known)
            chain.append(new_q)
            parent = new_q

        assert len(chain) == 6
        q_root, q_current = chain[0], chain[-1]

        overview = build_rg_overview(
            graph, memory, quest_ref=q1.quest_ref, current_question_ref=q_current
        )
        assert overview is not None
        node_refs = [n["ref"] for n in overview["question_tree"]["nodes"]]
        assert q_root in node_refs, node_refs
        assert q_current in node_refs, node_refs
        # Root comes before current in display order
        assert node_refs.index(q_root) < node_refs.index(q_current)

        # Even under extreme tight budget trimming (Pass 4), current_question_ref is NEVER evicted!
        tight = build_rg_overview(
            graph, memory, quest_ref=q1.quest_ref, current_question_ref=q_current, max_bytes=1200
        )
        assert tight is not None
        tight_refs = [n["ref"] for n in tight["question_tree"]["nodes"]]
        assert q_current in tight_refs, tight_refs
        tight_1600 = build_rg_overview(
            graph, memory, quest_ref=q1.quest_ref, current_question_ref=q_current, max_bytes=1600
        )
        assert tight_1600 is not None
        assert len(canonical_json(tight_1600).encode("utf-8")) <= 1600
        assert q_current in [n["ref"] for n in tight_1600["question_tree"]["nodes"]]
    finally:
        runtime.close()


def test_review_medium3_literature_stage_scan_bounded_to_three_queries(tmp_path):
    from sqlalchemy import event
    from test_literature_bounded_content import CorpusProvider, make_corpus

    class TenPaperProvider(CorpusProvider):
        paper_count = 10
        repeats = 5

    runtime, request, _snapshot, _revision = make_corpus(tmp_path / "lit-sql-count", TenPaperProvider())
    try:
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        quest_ref = request.accepted_question.quest_ref
        statements: list[str] = []

        def capture(conn, cursor, statement, params, context, many):
            statements.append(statement)

        event.listen(memory._database._engine, "before_cursor_execute", capture)
        try:
            page = discover_literature(graph, memory, quest_ref=quest_ref, limit=10)
        finally:
            event.remove(memory._database._engine, "before_cursor_execute", capture)

        assert len(page["items"]) == 10
        stage_queries = [
            s for s in statements
            if any(tbl in s for tbl in ("rm_idea_outcome_contents", "rm_plan_documents", "rm_reasoning_contents"))
        ]
        # Strictly <= 3 SQL queries (1 per _STAGE_CONTENT table), NEVER O(R x S) = 30+!
        assert len(stage_queries) <= 3, f"Expected <=3 stage queries, got {len(stage_queries)}"
    finally:
        runtime.close()


def test_review_medium5_rg_overview_scopes_dataset_lineage_to_quest_and_lit_obtained_precedence(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_research_datasets import _asset, _quest, _runtime

    runtime = _runtime(tmp_path / "rg-ov-scope")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        q_a = _quest(runtime, "quest-a")
        q_b = _quest(runtime, "quest-b")

        # Two datasets visible in Quest A with equal ref count = 1:
        # d_a has 1 Quest-A derived child; d_b has 6 Quest-B private derived children.
        a_asset = _asset(runtime, content=b"quest-a-data", key="qa-asset")
        graph.accept_asset_role(binding=a_asset, role="evidence", quest_ref=q_a.quest_ref, idempotency_key="qa-role")
        d_a = graph.register_dataset(
            semantic_key="scope:ds-a", name="Quest A Dataset", meaning="Owned by Quest A",
            selections=[{"version_ref": a_asset.version_ref, "path": None}],
            quest_ref=q_a.quest_ref, idempotency_key="ds-a",
        )
        b_shared_asset = _asset(runtime, content=b"shared-v0", key="shared-v0")
        graph.accept_asset_role(binding=b_shared_asset, role="evidence", quest_ref=q_a.quest_ref, idempotency_key="qa-shared-role")
        d_b = graph.register_dataset(
            semantic_key="scope:ds-b", name="Shared Dataset B", meaning="Shared identity",
            selections=[{"version_ref": b_shared_asset.version_ref, "path": None}],
            quest_ref=q_a.quest_ref, idempotency_key="ds-b",
        )
        # Quest A adds 1 derived child to d_a (visible lineage count = 1 in Quest A).
        a_asset2 = _asset(runtime, content=b"quest-a-data-v2", key="qa-asset-2")
        graph.accept_asset_role(binding=a_asset2, role="evidence", quest_ref=q_a.quest_ref, idempotency_key="qa-role-2")
        graph.register_dataset(
            semantic_key="scope:ds-a-child", name="Quest A Derived Child", meaning="Quest A child",
            selections=[{"version_ref": a_asset2.version_ref, "path": None}],
            source_dataset_refs=[d_a["dataset_ref"]],
            quest_ref=q_a.quest_ref, idempotency_key="qa-v2",
        )
        # Quest B adopts d_b via a separate reference after accepting b_shared_asset, then registers 6 PRIVATE children.
        graph.accept_asset_role(binding=b_shared_asset, role="evidence", quest_ref=q_b.quest_ref, idempotency_key="qb-shared-role")
        graph.reference_dataset(dataset_ref=d_b["dataset_ref"], question_ref=q_b.question_ref, idempotency_key="qb-adopt-db")
        for idx in range(6):
            priv = _asset(runtime, content=f"quest-b-private-{idx}".encode(), key=f"qb-priv-{idx}")
            graph.accept_asset_role(binding=priv, role="evidence", quest_ref=q_b.quest_ref, idempotency_key=f"qb-role-{idx}")
            graph.register_dataset(
                semantic_key=f"scope:ds-b-priv-{idx}", name=f"Private B {idx}", meaning="Private to Quest B",
                selections=[{"version_ref": priv.version_ref, "path": None}],
                source_dataset_refs=[d_b["dataset_ref"]],
                quest_ref=q_b.quest_ref, idempotency_key=f"qb-v-{idx}",
            )

        # Make ref count = 1 for both d_a and d_b in Quest A.
        graph.reference_dataset(dataset_ref=d_a["dataset_ref"], question_ref=q_a.question_ref, idempotency_key="ref-da")
        graph.reference_dataset(dataset_ref=d_b["dataset_ref"], question_ref=q_a.question_ref, idempotency_key="ref-db")

        overview_a = build_rg_overview(graph, memory, quest_ref=q_a.quest_ref, current_question_ref=q_a.question_ref)
        assert overview_a is not None
        ds_refs = [p["ref"] for p in overview_a["datasets"]["pointers"]]
        # d_a has 1 visible Quest-A child vs d_b's 0 visible Quest-A children -> Quest B's 6 private children MUST NOT leak!
        assert ds_refs[0] == d_a["dataset_ref"], ds_refs

        # Minor 3 check: duplicate manual literature rows preserve "obtained" precedence over "missing"
        paper_asset = _asset(runtime, content=b"Full text of paper", key="lit-fulltext")
        graph.accept_asset_role(binding=paper_asset, role="evidence", quest_ref=q_a.quest_ref, idempotency_key="lit-role")
        graph.register_literature(
            quest_ref=q_a.quest_ref, record_ref="doi:10.1000/dup-paper",
            title="Duplicate Paper Obtained", source="Venue", fulltext_status="obtained",
            asset_bindings=[paper_asset.as_dict()], idempotency_key="lit-obtained",
        )
        graph.register_literature(
            quest_ref=q_a.quest_ref, record_ref="doi:10.1000/dup-paper",
            title="Duplicate Paper Missing Later", source="Venue", fulltext_status="missing",
            asset_bindings=[], idempotency_key="lit-missing",
        )
        overview_lit = build_rg_overview(graph, memory, quest_ref=q_a.quest_ref, current_question_ref=q_a.question_ref)
        assert overview_lit is not None
        lit_ptr = next(p for p in overview_lit["literature"]["pointers"] if p["ref"] == "doi:10.1000/dup-paper")
        assert lit_ptr["status"] == "obtained"
    finally:
        runtime.close()


def test_review_minor1_context_view_tight_budget_never_crashes_from_rg_overview(monkeypatch):
    import meta_research.context_presentation as presentation

    pack = {"schema_ref": "meta-research/idea-context-pack/v4", "cycle_ref": "cycle:1"}
    pack_hash = canonical_hash(pack)
    base_view = stage_context_view(
        "idea",
        pack,
        context_pack_ref="ctx:tight",
        context_pack_hash=pack_hash,
        rg_overview=None,
    )
    base_bytes = len(canonical_json(base_view).encode("utf-8"))
    big_overview = {
        "schema_ref": "meta-research/rg-overview/v1",
        "question_tree": {"count": 5, "nodes": [{"ref": f"q{i}", "one_line": "x" * 100} for i in range(5)]},
        "baselines": {"count": 10, "pointers": [{"ref": f"b{i}", "one_line": "y" * 100} for i in range(5)]},
    }

    # Tier 1: medium-tight budget degrades rg_overview to compact omitted_from_preview stub
    monkeypatch.setattr(presentation, "CONTEXT_VIEW_MAX_BYTES", base_bytes + 400)
    degraded = stage_context_view(
        "idea",
        pack,
        context_pack_ref="ctx:tight",
        context_pack_hash=pack_hash,
        rg_overview=big_overview,
    )
    assert degraded["source_context_pack_hash"] == pack_hash
    assert degraded["rg_overview"]["omitted_from_preview"] is True
    assert degraded["rg_overview"]["counts"]["baselines"] == 10
    assert len(canonical_json(degraded).encode("utf-8")) <= base_bytes + 400

    # Tier 2: ultra-tight budget (fits base view, cannot fit even the stub) pops rg_overview cleanly without crashing
    monkeypatch.setattr(presentation, "CONTEXT_VIEW_MAX_BYTES", base_bytes + 20)
    trimmed = stage_context_view(
        "idea",
        pack,
        context_pack_ref="ctx:tight",
        context_pack_hash=pack_hash,
        rg_overview=big_overview,
    )
    assert trimmed["source_context_pack_hash"] == pack_hash
    assert "rg_overview" not in trimmed
    assert len(canonical_json(trimmed).encode("utf-8")) <= base_bytes + 20


# ---------------------------------------------------------------------------
# 5. Review Patches (canonical readers, literature truncation/boundaries,
#    rg_overview Owner verification, and baselines.read(relation='runs') revision)
# ---------------------------------------------------------------------------


def test_patch_canonical_operation_id_arguments_readers_and_human_interaction_limits(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_baseline_discovery_search import _baseline, _variant
    from test_research_datasets import _asset, _quest, _runtime

    runtime = _runtime(tmp_path / "patch-canonical-readers")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration
        q = _quest(runtime, "patch-canonical")
        quest = q.quest_ref

        b_ref = _baseline(runtime, SimpleNamespace(quest_ref=quest), "patch-method", meaning="Canonical reader method")
        _variant(runtime, b_ref, "patch-var", description="Variant with matched_hits reader")

        ds_asset = _asset(runtime, content=b"Patch dataset body", key="patch-ds-asset")
        graph.accept_asset_role(binding=ds_asset, role="evidence", quest_ref=quest, idempotency_key="patch-ds-role")
        ds = graph.register_dataset(
            semantic_key="patch:ds", name="Patch Dataset", meaning="Dataset meaning",
            selections=[{"version_ref": ds_asset.version_ref, "path": None}],
            quest_ref=quest, idempotency_key="patch-ds",
        )
        env = graph.register_environment(
            semantic_key="patch:env", name="Patch Env", meaning="Env meaning",
            source="/opt/patch", quest_ref=quest, idempotency_key="patch-env",
        )
        paper_asset = _asset(runtime, content=b"Paper body", key="patch-lit-asset")
        graph.accept_asset_role(binding=paper_asset, role="evidence", quest_ref=quest, idempotency_key="patch-lit-role")
        lit = graph.register_literature(
            quest_ref=quest, record_ref="doi:10.1000/patch-canon",
            title="Patch Canonical Paper", source="Venue 2026", fulltext_status="obtained",
            asset_bindings=[paper_asset.as_dict()], idempotency_key="patch-lit",
        )
        note_asset = _asset(runtime, content=b"Reading judgment body", key="patch-lit-note")
        graph.accept_asset_role(binding=note_asset, role="evidence", quest_ref=quest, idempotency_key="patch-lit-note-role")
        graph.reference_literature(
            quest_ref=quest, literature_ref=lit["ref"], question_ref=q.question_ref,
            purpose="Check canonical reader", reading_summary="Concise note",
            reading_bindings=[note_asset.as_dict()], idempotency_key="patch-lit-ref",
        )
        runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Confirm calibration gain",
            business_purpose="Need gain factor",
            target_assertion={"quest_ref": quest, "question_ref": q.question_ref},
            acceptance_conditions=("Reply with gain factor",),
            direct_waiter={"waiter_ref": "w-patch", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="patch-hr-open",
        )

        overview = build_rg_overview(
            graph, memory, quest_ref=quest, current_question_ref=q.question_ref, human_collaboration=human,
        )
        assert overview is not None
        for section in ("question_tree", "baselines", "datasets", "environments", "literature", "human_requests"):
            nr = overview[section]["next_reader"]
            assert set(nr) == {"operation_id", "arguments"}, (section, nr)
            for ptr in overview[section].get("pointers", []):
                assert set(ptr["reader"]) == {"operation_id", "arguments"}, (section, ptr["reader"])
                assert isinstance(ptr["reader"]["operation_id"], str) and ptr["reader"]["operation_id"]
                assert isinstance(ptr["reader"]["arguments"], dict) and ptr["reader"]["arguments"]

        hr_nr = overview["human_requests"]["next_reader"]
        assert hr_nr == {
            "operation_id": "human_interaction.read",
            "arguments": {"entry_kind": "requests", "limit": 12},
        }
        assert hr_nr["arguments"]["limit"] <= 100
        hr_ptr_reader = overview["human_requests"]["pointers"][0]["reader"]
        assert hr_ptr_reader["operation_id"] == "human_interaction.read"
        assert hr_ptr_reader["arguments"]["entry_kind"] == "requests"
        assert hr_ptr_reader["arguments"]["byte_limit"] == 8192
        assert "limit" not in hr_ptr_reader["arguments"]

        q_card = discover_questions(graph, memory, quest_ref=quest)["items"][0]
        assert set(q_card["reader"]) == {"operation_id", "arguments"}
        assert q_card["reader"]["operation_id"] == "research_memory.content.read"
        assert set(q_card["history_reader"]) == {"operation_id", "arguments"}
        assert q_card["history_reader"]["operation_id"] == "research_graph.question_history.read"

        lit_card = discover_literature(graph, memory, quest_ref=quest)["items"][0]
        assert set(lit_card["reader"]) == {"operation_id", "arguments"}
        assert lit_card["reader"]["operation_id"] == "research_graph.literature.read"
        for r in lit_card["readers"]:
            assert set(r) == {"operation_id", "arguments"}
            assert r["operation_id"] == "research_memory.content.read"
        j = lit_card["judgments"][0]
        assert set(j["reader"]) == {"operation_id", "arguments"}
        assert j["reader"]["operation_id"] == "research_graph.literature.read"
        for r in j["readers"]:
            assert set(r) == {"operation_id", "arguments"}
            assert r["operation_id"] == "research_memory.content.read"

        b_search = graph.query_baselines(quest_ref=quest, query="Canonical reader method")
        assert b_search["items"][0]["reader"] == {
            "operation_id": "research_graph.baselines.read",
            "arguments": {"baseline_ref": b_ref},
        }
        for hit in b_search["items"][0]["matched_hits"]:
            assert set(hit["reader"]) == {"operation_id", "arguments"}

        from test_rg_ui_guidance_audit_fixes import _web_client

        client = _web_client(runtime)
        web_page = client.get(
            "/api/v1/research-library/baselines",
            params={"quest_ref": quest, "query": "Canonical reader method"},
        )
        assert web_page.status_code == 200, web_page.text
        web_item = web_page.json()["items"][0]
        assert web_item["reader"] == {
            "operation_id": "research_graph.baselines.read",
            "arguments": {"baseline_ref": b_ref},
        }
        for web_hit in web_item["matched_hits"]:
            assert set(web_hit["reader"]) == {"operation_id", "arguments"}
            assert web_hit["reader"]["operation_id"].startswith("research_graph.")
    finally:
        runtime.close()


def test_patch_literature_preserves_early_judgments_beyond_12_and_uses_exact_doi_boundaries(tmp_path):
    from test_literature_bounded_content import CorpusProvider
    from test_public_plan_stage import _DeterministicIdeaSkill
    from test_reasoning_summary_decision_flow import SummarySkill, runtime_at, seed_checkpoint

    class _EarlyDoiCorpusProvider(CorpusProvider):
        paper_count = 0

        def execute(self, request):
            result = self.result()
            papers = (
                {"record_ref": "doi:10.1000/early.1", "title": "Early Paper", "url": "https://example.org/early/1", "doi": "10.1000/early.1",
                 "source_kind": "publisher", "fulltext_status": "obtained", "retrieved_at": "2026-09-23T00:00:00Z"},
                {"record_ref": "doi:10.1000/1", "title": "Short DOI Paper", "url": "https://example.org/short/1", "doi": "10.1000/1",
                 "source_kind": "publisher", "fulltext_status": "obtained", "retrieved_at": "2026-09-23T00:00:00Z"},
                {"record_ref": "doi:10.1000/10", "title": "Long DOI Paper", "url": "https://example.org/long/10", "doi": "10.1000/10",
                 "source_kind": "publisher", "fulltext_status": "obtained", "retrieved_at": "2026-09-23T00:00:00Z"},
            )
            fulltexts = tuple(
                {"record_ref": p["record_ref"], "paper_url": p["url"], "media_type": "text/plain", "content": f"Full text for {p['doi']}"}
                for p in papers
            )
            return replace(result, papers=papers, fulltexts=fulltexts, papers_ledger=None)

    class _EarlyDoiIdeaSkill(_DeterministicIdeaSkill):
        def __init__(self) -> None:
            super().__init__(no_viable=True)

        def generate_draft(self, request):
            draft = super().generate_draft(request)
            outcome = deepcopy(draft.draft)
            outcome["exploration_scope"] = "Cycle 1 early judgment: See doi:10.1000/early.1. Next and 参见doi:10.1000/1。"
            return replace(draft, draft=outcome)

        def finalize_draft(self, request, draft):
            result = super().finalize_draft(request, draft)
            return replace(result, final_outcome=deepcopy(draft.draft))

    runtime = runtime_at(tmp_path / "lit-patch3", SummarySkill("decline"), _EarlyDoiCorpusProvider())
    runtime.idea_stage._provider = _EarlyDoiIdeaSkill()
    try:
        request, checkpoint = seed_checkpoint(runtime)
        for _ in range(10):
            runtime.autonomous_creation.process_once()
            view = runtime.autonomous_creation.query(checkpoint.checkpoint_ref)
            if view and view["deepfetch"]["status"] == "queued":
                break
        assert runtime.deepfetch.process_once()
        view = runtime.autonomous_creation.query(checkpoint.checkpoint_ref)
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        snapshot = memory.query_literature_snapshot(view["deepfetch"]["literature_snapshot_ref"])
        memory.ensure_question_literature_revision(
            question_binding=request.accepted_question,
            source_snapshot_binding=snapshot.as_context_binding(),
            idempotency_key="patch3-lit-rev",
        )
        quest_ref = request.accepted_question.quest_ref

        with memory._database.read() as conn:
            early_row = conn.execute(
                text(
                    "SELECT a.* FROM rm_idea_outcome_contents a "
                    "JOIN ae_stage_run_requests r ON r.request_ref=a.request_ref "
                    "WHERE r.quest_ref=:quest LIMIT 1"
                ),
                {"quest": quest_ref},
            ).mappings().first()
            assert early_row is not None
            base_attempt = dict(
                conn.execute(
                    text("SELECT * FROM ar_stage_attempts WHERE attempt_ref=:ref"),
                    {"ref": early_row["attempt_ref"]},
                ).mappings().first()
            )
            base_fence = dict(
                conn.execute(
                    text("SELECT * FROM ar_execution_fences WHERE fence_ref=:ref"),
                    {"ref": early_row["fence_ref"]},
                ).mappings().first()
            )

        synthetic_outcomes: dict[str, dict[str, object]] = {}
        cases: list[tuple[str, dict[str, object], float]] = [
            (f"late_{idx:02d}", {"summary": f"Cycle {idx + 2} note on doi:10.1000/early.1"}, float(early_row["accepted_at"]) + 100.0 + idx)
            for idx in range(14)
        ] + [
            (tag, {"summary": text_note}, float(early_row["accepted_at"]) + 500.0 + offset_idx)
            for offset_idx, (tag, text_note) in enumerate([
                ("doi_long_10", "Compare doi:10.1000/10 only."),
                ("doi_long_v2", "Compare doi:10.1000/1.v2 only."),
                ("doi_long_supp", "Compare doi:10.1000/1-supp only."),
                ("doi_long_fig", "Compare doi:10.1000/1/fig1 only."),
                ("doi_bad_prefix", "Compare xdoi:10.1000/1 only."),
                ("doi_valid_prose", "See doi:10.1000/1. Next."),
            ])
        ]
        with memory._database.write() as conn:
            for gen_offset, (tag, payload, accepted_at) in enumerate(cases, start=100):
                a_ref = f"idea_attempt_{tag}"
                f_ref = f"idea_fence_{tag}"
                s_ref = f"idea_sub_{tag}"
                c_ref = f"idea_content_{tag}"
                synthetic_outcomes[s_ref] = payload
                attempt_row = {
                    **base_attempt,
                    "attempt_ref": a_ref,
                    "fence_ref": f_ref,
                    "generation": gen_offset,
                    "submission_ref": s_ref,
                    "execution_receipt_ref": f"ar_exec_rcpt_{tag}",
                }
                fence_row = {
                    **base_fence,
                    "fence_ref": f_ref,
                    "attempt_ref": a_ref,
                    "generation": gen_offset,
                }
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempts ("
                        + ", ".join(attempt_row.keys())
                        + ") VALUES ("
                        + ", ".join(f":{k}" for k in attempt_row.keys())
                        + ")"
                    ),
                    attempt_row,
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_execution_fences ("
                        + ", ".join(fence_row.keys())
                        + ") VALUES ("
                        + ", ".join(f":{k}" for k in fence_row.keys())
                        + ")"
                    ),
                    fence_row,
                )
                conn.execute(
                    text(
                        "INSERT INTO rm_idea_outcome_contents (content_ref, request_ref, run_ref, attempt_ref, fence_ref, "
                        "submission_ref, outcome_kind, outcome_json, outcome_hash, review_json, reviewed_draft_json, "
                        "reviewed_draft_hash, review_hash, payload_json, payload_hash, object_path, execution_receipt_ref, "
                        "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at) VALUES (:content_ref, :request_ref, "
                        ":run_ref, :attempt_ref, :fence_ref, :submission_ref, :outcome_kind, :outcome_json, :outcome_hash, "
                        ":review_json, :reviewed_draft_json, :reviewed_draft_hash, :review_hash, :payload_json, :payload_hash, "
                        ":object_path, :execution_receipt_ref, :execution_receipt_hash, :receipt_ref, :receipt_hash, :accepted_at)"
                    ),
                    {
                        "content_ref": c_ref,
                        "request_ref": early_row["request_ref"],
                        "run_ref": early_row["run_ref"],
                        "attempt_ref": a_ref,
                        "fence_ref": f_ref,
                        "submission_ref": s_ref,
                        "outcome_kind": early_row["outcome_kind"],
                        "outcome_json": canonical_json(payload),
                        "outcome_hash": canonical_hash(payload),
                        "review_json": early_row["review_json"],
                        "reviewed_draft_json": early_row["reviewed_draft_json"],
                        "reviewed_draft_hash": early_row["reviewed_draft_hash"],
                        "review_hash": early_row["review_hash"],
                        "payload_json": canonical_json(payload),
                        "payload_hash": canonical_hash(payload),
                        "object_path": early_row["object_path"],
                        "execution_receipt_ref": f"ar_exec_rcpt_{tag}",
                        "execution_receipt_hash": early_row["execution_receipt_hash"],
                        "receipt_ref": f"rm_idea_rcpt_{tag}",
                        "receipt_hash": "0" * 64,
                        "accepted_at": accepted_at,
                    },
                )

        orig_query_idea = memory.query_idea_outcome_content
        def _query_idea_compat(sub_ref: str):
            if sub_ref in synthetic_outcomes:
                out = synthetic_outcomes[sub_ref]
                return SimpleNamespace(
                    content_ref=sub_ref.replace("idea_sub_", "idea_content_"),
                    payload_hash=canonical_hash(out),
                    outcome=out,
                )
            return orig_query_idea(sub_ref)

        memory.query_idea_outcome_content = _query_idea_compat
        try:
            early_page = discover_literature(graph, memory, quest_ref=quest_ref, record_ref="doi:10.1000/early.1")
            assert len(early_page["items"]) == 1
            early_judgments = early_page["items"][0]["judgments"]
            assert len(early_judgments) == 15
            earliest = next(
                j for j in early_judgments
                if j["reader"]["arguments"]["source_ref"] == early_row["content_ref"]
            )
            exact_early = read_content(graph, memory, quest_ref=quest_ref, **earliest["reader"]["arguments"])
            assert "doi:10.1000/early.1" in exact_early["text"]

            short_page = discover_literature(graph, memory, quest_ref=quest_ref, record_ref="doi:10.1000/1")
            assert len(short_page["items"]) == 1
            short_judgments = short_page["items"][0]["judgments"]
            assert {j["reader"]["arguments"]["source_ref"] for j in short_judgments} == {
                early_row["content_ref"],
                "idea_content_doi_valid_prose",
            }
        finally:
            memory.query_idea_outcome_content = orig_query_idea
    finally:
        runtime.close()


def test_patch_rg_overview_verifies_environment_and_human_request_pointers_via_owner(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "patch-owner-verify")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration
        q = _quest(runtime, "owner-verify")
        quest = q.quest_ref

        env_ok = graph.register_environment(
            semantic_key="env:valid", name="Valid GPU Env", meaning="Healthy verified env",
            source="/opt/valid", quest_ref=quest, idempotency_key="env-valid",
        )
        env_bad = graph.register_environment(
            semantic_key="env:corrupt", name="Corrupt GPU Env", meaning="Tampered env",
            source="/opt/corrupt", quest_ref=quest, idempotency_key="env-bad",
        )
        graph.reference_environment(
            environment_ref=env_bad["environment_ref"], question_ref=q.question_ref,
            purpose="Rank corrupt env highest before verification", idempotency_key="env-bad-ref",
        )
        with graph._database.write() as conn:
            conn.execute(
                text("UPDATE rg_environments SET payload_hash=:h WHERE environment_ref=:ref"),
                {"h": "f" * 64, "ref": env_bad["environment_ref"]},
            )

        hr_ok = runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Valid human request",
            business_purpose="Legit help",
            target_assertion={"quest_ref": quest, "question_ref": q.question_ref},
            acceptance_conditions=("Reply",),
            direct_waiter={"waiter_ref": "w-ok", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="hr-valid",
        )
        hr_bad = runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Corrupt human request",
            business_purpose="Tampered help",
            target_assertion={"quest_ref": quest, "question_ref": q.question_ref},
            acceptance_conditions=("Reply",),
            direct_waiter={"waiter_ref": "w-bad", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="hr-bad",
        )
        with graph._database.write() as conn:
            conn.execute(
                text("UPDATE owner_human_requests SET is_current=0 WHERE request_ref=:ref"),
                {"ref": hr_bad["request_ref"]},
            )

        for hc_arg in (human, None):
            overview = build_rg_overview(
                graph, memory, quest_ref=quest, current_question_ref=q.question_ref, human_collaboration=hc_arg,
            )
            assert overview is not None
            assert [p["ref"] for p in overview["environments"]["pointers"]] == [env_ok["environment_ref"]]
            assert overview["environments"]["count"] == 1
            assert [p["ref"] for p in overview["human_requests"]["pointers"]] == [hr_ok["request_ref"]]
            assert overview["human_requests"]["count"] == 1
            assert overview["human_requests"]["open_count"] == 1
            assert graph.query_environment(env_ok["environment_ref"], quest_ref=quest) is not None
            assert human.query_research_help_request(hr_ok["request_ref"], quest_ref=quest) is not None
    finally:
        runtime.close()


def test_patch_baselines_read_runs_revision_detects_newly_attached_manifest(tmp_path):
    from test_root_formal_entities import _accept
    from test_target_root_finalizer import _completion_handoff, _root_finalizer_fixture

    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        checkpoints = [
            item.relative_path
            for item in _completion_handoff(workspace, evidence).artifacts
            if item.role == "checkpoint"
        ]
        document["formal_runs"] = [
            {
                "run_key": "run-alpha",
                "checkpoint_paths": checkpoints,
                "evaluations": [{"attempt_key": "eval-a", "metrics": document["metrics"]}],
            },
            {
                "run_key": "run-beta",
                "checkpoint_paths": checkpoints,
                "evaluations": [{"attempt_key": "eval-b", "metrics": document["metrics"]}],
            },
        ]
        path.write_text(canonical_json(document))
        _accept(runtime, lifecycle, memory, handle, evidence)

        graph = runtime.owners.research_graph
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        facts = graph.query_target_formal_results(handle.target_ref)
        with runtime._database.read() as connection:
            target_baseline = connection.execute(
                text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
                {"ref": facts[0]["variant_run"]["variant_ref"]},
            ).scalar_one()

        with graph._database.write() as conn:
            saved_link = conn.execute(
                text("SELECT * FROM rg_target_root_formal_entities WHERE run_key = 'run-beta'"),
            ).mappings().first()
            assert saved_link is not None
            saved_row = dict(saved_link)
            conn.execute(
                text("DELETE FROM rg_target_root_formal_entities WHERE link_ref = :link_ref"),
                {"link_ref": saved_row["link_ref"]},
            )

        page1 = graph.query_baseline_relations(
            target_baseline, relation="runs", quest_ref=quest, query="run-", offset=0, limit=1,
        )
        assert len(page1["items"]) == 1
        assert page1["next_offset"] == 1

        # Associate manifest to run-beta without touching rg_variant_runs!
        with graph._database.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rg_target_root_formal_entities "
                    "(link_ref, measurement_ref, ordinal, run_key, attempt_key, variant_run_ref, "
                    "evaluation_attempt_ref, metric_result_ref, target_commit_ref) "
                    "VALUES (:link_ref, :measurement_ref, :ordinal, :run_key, :attempt_key, "
                    ":variant_run_ref, :evaluation_attempt_ref, :metric_result_ref, :target_commit_ref)"
                ),
                saved_row,
            )

        with pytest.raises(OwnerConflict, match="research_query_changed"):
            graph.query_baseline_relations(
                target_baseline,
                relation="runs",
                quest_ref=quest,
                query="run-",
                offset=1,
                limit=1,
                query_revision=page1["query_revision"],
            )
    finally:
        runtime.close()


def test_patch_rg_overview_pass3_preserves_all_six_sections_with_32hex_ids_and_deepfetch_lit(tmp_path):
    from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
    from test_baseline_discovery_search import _baseline, _variant
    from test_literature_bounded_content import CorpusProvider, make_corpus
    from test_public_manual_question_lifecycle import _confirm_waived_manual_question

    class _DeepFetchLitProvider(CorpusProvider):
        paper_count = 1
        repeats = 5

    runtime, request, _snapshot, _revision = make_corpus(tmp_path / "pass3-6sec-deepfetch", _DeepFetchLitProvider())
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration
        root_q = request.accepted_question
        quest = root_q.quest_ref

        # Seed a real second question node so question_tree has >=2 nodes with real 32-hex IDs.
        _confirm_waived_manual_question(
            human, quest_ref=quest, parent_question_ref=root_q.question_ref, key_prefix="pass3-child"
        )
        for _ in range(8):
            if not human.reconcile_once():
                break
        child_q = next(q.question_ref for q in graph.query_question_tree(quest) if q.question_ref != root_q.question_ref)

        # Populate all remaining 4 pointer sections alongside DeepFetch literature with long labels/descriptions.
        b_ref = _baseline(
            runtime, SimpleNamespace(quest_ref=quest), "pass3-long-baseline-method-name",
            meaning="Detailed method contract description exceeding Pass 3a prose budget for realistic 32-hex IDs",
        )
        _variant(runtime, b_ref, "pass3-variant", description="Detailed variant description for Pass 3 budget stress test")
        from test_research_datasets import _asset
        pass3_asset = _asset(runtime, content=b"Pass3 dataset body", key="pass3-ds-asset")
        graph.accept_asset_role(binding=pass3_asset, role="evidence", quest_ref=quest, idempotency_key="pass3-ds-role")
        graph.register_dataset(
            semantic_key="pass3:long-dataset",
            name="Realistic Production Multimodal Physiological Dataset v2026",
            meaning="Large multimodal dataset meaning string intentionally long enough to test Pass 3b budget",
            selections=[{"version_ref": pass3_asset.version_ref, "path": None}],
            quest_ref=quest,
            idempotency_key="pass3-ds",
        )
        graph.register_environment(
            semantic_key="pass3:long-env",
            name="Isolated A100 CUDA 12.4 Training & Evaluation Environment",
            meaning="Long environment meaning string intentionally exceeding Pass 3a allowance before compaction",
            source="/opt/envs/pass3-cuda124-long-path",
            quest_ref=quest,
            idempotency_key="pass3-env",
        )
        runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Confirm hardware calibration parameter table for long-running A100 physiological pipeline",
            business_purpose="Need verified offline calibration constants before formal multi-seed evaluation",
            target_assertion={"quest_ref": quest, "question_ref": child_q},
            acceptance_conditions=("Supply calibration table",),
            direct_waiter={"waiter_ref": "w-pass3", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="pass3-hr",
        )

        overview = build_rg_overview(
            graph,
            memory,
            human_collaboration=human,
            quest_ref=quest,
            current_question_ref=child_q,
        )
        assert overview is not None
        assert overview["budget"] == {"max_bytes": RG_OVERVIEW_MAX_BYTES, "trimmed": True}
        assert len(canonical_json(overview).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES
        node_refs = [node["ref"] for node in overview["question_tree"]["nodes"]]
        assert len(node_refs) >= 2 and child_q in node_refs
        for sec in ("baselines", "datasets", "environments", "literature", "human_requests"):
            assert overview[sec]["count"] >= 1, sec
            assert set(overview[sec]["next_reader"]) == {"operation_id", "arguments"}, sec
        expanded = build_rg_overview(
            graph,
            memory,
            human_collaboration=human,
            quest_ref=quest,
            current_question_ref=child_q,
            max_bytes=4096,
        )
        for sec in ("baselines", "datasets", "environments", "literature", "human_requests"):
            assert len(expanded[sec]["pointers"]) >= 1, sec
            ptr_reader = expanded[sec]["pointers"][0]["reader"]
            assert set(ptr_reader) == {"operation_id", "arguments"}, (sec, ptr_reader)
        lit_args = expanded["literature"]["pointers"][0]["reader"]["arguments"]
        assert str(lit_args["version_ref"]).startswith("question_literature_revision_")
    finally:
        runtime.close()


def test_patch_rg_overview_all_six_readers_dispatch_live_through_production_gateway(tmp_path):
    from meta_research.rg_overview import build_rg_overview
    from test_baseline_discovery_search import _baseline, _variant
    from test_public_plan_stage import _confirm_direct_quest
    from test_research_datasets import _asset
    from test_root_workspace import _accepted, _call, _channel, _make

    runtime = _make(tmp_path / "rg-ov-live-gw")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        confirmed = _confirm_direct_quest(runtime)
        quest = str(confirmed["quest_ref"])
        q_ref = str(confirmed["question_ref"])

        admitted = runtime.idea_stage.start("rg-ov-live-dispatch")
        request_ref = admitted["stage_run_request"]["request_ref"]
        run = runtime.owners.agent_runtime.query_idea_stage_run(request_ref)
        channel = _channel(
            runtime,
            SimpleNamespace(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                root_session_ref=run.root_session_ref,
                fence_ref=run.fence_ref,
                capability_binding_hash=run.runtime_binding_hash,
                root_kind="idea",
                phase="primary",
            ),
        )

        b_ref = _baseline(runtime, SimpleNamespace(quest_ref=quest), "gw-live-method", meaning="Live gateway method")
        _variant(runtime, b_ref, "gw-live-var", description="Live gateway variant")
        gw_asset = _asset(runtime, content=b"Live gateway dataset body", key="gw-live-ds-asset")
        graph.accept_asset_role(binding=gw_asset, role="evidence", quest_ref=quest, idempotency_key="gw-live-ds-role")
        graph.register_dataset(
            semantic_key="gw:live-ds",
            name="Live Gateway Dataset",
            meaning="Dataset dispatched via SemanticMcpGateway",
            selections=[{"version_ref": gw_asset.version_ref, "path": None}],
            quest_ref=quest,
            idempotency_key="gw-live-ds",
        )
        graph.register_environment(
            semantic_key="gw:live-env",
            name="Live Gateway Env",
            meaning="Environment dispatched via SemanticMcpGateway",
            source="/opt/gw-live",
            quest_ref=quest,
            idempotency_key="gw-live-env",
        )
        paper_asset = _asset(runtime, content=b"Live gateway paper body", key="gw-live-lit")
        graph.accept_asset_role(binding=paper_asset, role="evidence", quest_ref=quest, idempotency_key="gw-live-lit-role")
        graph.register_literature(
            quest_ref=quest,
            record_ref="doi:10.1000/gw-live-lit",
            title="Live Gateway Paper",
            source="Venue 2026",
            fulltext_status="obtained",
            asset_bindings=[paper_asset.as_dict()],
            idempotency_key="gw-live-lit-reg",
        )
        runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Provide hardware serial for live gateway check",
            business_purpose="Verify human_interaction.read pointer dispatch",
            target_assertion={"quest_ref": quest, "question_ref": q_ref},
            acceptance_conditions=("Reply with serial",),
            direct_waiter={"waiter_ref": "w-gw-live", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="gw-live-hr",
        )

        overview = build_rg_overview(
            graph,
            memory,
            human_collaboration=human,
            quest_ref=quest,
            current_question_ref=q_ref,
        )
        assert overview is not None

        for sec in ("question_tree", "baselines", "datasets", "environments", "literature", "human_requests"):
            nr = overview[sec]["next_reader"]
            nr_payload = _accepted(
                _call(runtime, channel, "tools.call", operation_id=nr["operation_id"], arguments=nr["arguments"])
            )
            assert isinstance(nr_payload, dict) and nr_payload["items"], (sec, nr, nr_payload)

        expanded = build_rg_overview(
            graph,
            memory,
            human_collaboration=human,
            quest_ref=quest,
            current_question_ref=q_ref,
            max_bytes=4096,
        )
        for sec in ("baselines", "datasets", "environments", "literature", "human_requests"):
            assert len(expanded[sec]["pointers"]) >= 1, sec
            ptr_reader = expanded[sec]["pointers"][0]["reader"]
            ptr_payload = _accepted(
                _call(
                    runtime,
                    channel,
                    "tools.call",
                    operation_id=ptr_reader["operation_id"],
                    arguments=ptr_reader["arguments"],
                )
            )
            assert isinstance(ptr_payload, dict), (sec, ptr_reader, ptr_payload)

        assert overview["human_requests"]["next_reader"]["operation_id"] == "human_interaction.read"
        assert overview["human_requests"]["pointers"][0]["reader"]["operation_id"] == "human_interaction.read"
    finally:
        runtime.close()


def test_patch_punctuation_only_query_does_not_match_all_records(tmp_path):
    from meta_research.rg_semantic_search import parse_query
    from test_baseline_discovery_search import _baseline, _variant
    from test_public_plan_stage import _confirm_direct_quest
    from test_research_datasets import _asset
    from test_root_workspace import _make

    for q in ("?", "??", "！！", '""'):
        parsed = parse_query(q)
        assert not parsed.is_empty, q
        assert parsed.terms == (q.casefold(),), (q, parsed)
    assert parse_query("   ").is_empty

    runtime = _make(tmp_path / "rg-punct-query")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        confirmed = _confirm_direct_quest(runtime)
        quest = str(confirmed["quest_ref"])
        q_ref = str(confirmed["question_ref"])

        b_ref = _baseline(runtime, SimpleNamespace(quest_ref=quest), "punct-method", meaning="Clean method without marks")
        _variant(runtime, b_ref, "punct-var", description="Variant without punctuation")
        punct_asset = _asset(runtime, content=b"Clean dataset body", key="punct-ds-asset")
        graph.accept_asset_role(binding=punct_asset, role="evidence", quest_ref=quest, idempotency_key="punct-ds-role")
        graph.register_dataset(
            semantic_key="punct:ds",
            name="Punct Dataset",
            meaning="Clean dataset description",
            selections=[{"version_ref": punct_asset.version_ref, "path": None}],
            quest_ref=quest,
            idempotency_key="punct-ds",
        )
        graph.register_environment(
            semantic_key="punct:env",
            name="Punct Env",
            meaning="Clean environment description",
            source="/opt/clean-env",
            quest_ref=quest,
            idempotency_key="punct-env",
        )
        paper_asset = _asset(runtime, content=b"Clean paper content", key="punct-lit")
        graph.accept_asset_role(binding=paper_asset, role="evidence", quest_ref=quest, idempotency_key="punct-lit-role")
        graph.register_literature(
            quest_ref=quest,
            record_ref="doi:10.1000/punct-clean",
            title="Clean Title",
            source="Venue 2026",
            fulltext_status="obtained",
            asset_bindings=[paper_asset.as_dict()],
            idempotency_key="punct-lit-reg",
        )
        runtime.owners.agent_runtime.open_human_request(
            request_kind="offline_action",
            obligation="Clean obligation text",
            business_purpose="Verify punctuation query filtering",
            target_assertion={"quest_ref": quest, "question_ref": q_ref},
            acceptance_conditions=("Clean condition",),
            direct_waiter={"waiter_ref": "w-punct", "generation": 1, "target_assertion": {"quest_ref": quest}, "wait_scope": "local", "other_blockers": []},
            quest_ref=quest,
            idempotency_key="punct-hr",
        )

        for probe in ("?", "??!"):
            q_res = discover_questions(graph, memory, quest_ref=quest, query=probe)
            l_res = discover_literature(graph, memory, quest_ref=quest, query=probe)
            b_res = graph.query_baselines(quest_ref=quest, query=probe)
            d_res = graph.query_datasets(quest_ref=quest, query=probe)
            e_res = graph.query_environments(quest_ref=quest, query=probe)
            h_res = human.query_research_help_page(quest_ref=quest, query=probe)
            for label, page in (
                ("questions", q_res),
                ("literature", l_res),
                ("baselines", b_res),
                ("datasets", d_res),
                ("environments", e_res),
                ("human_requests", h_res),
            ):
                assert page["items"] == [], (label, probe, page)
                assert page["total"] == 0 and page["next_offset"] is None, (label, probe, page)
    finally:
        runtime.close()


def test_patch_companion_mcp_dispatches_cross_quest_literature_canonical_readers(tmp_path):
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from test_companion_authorization_revocation import revoke_quest_authority
    from test_dataset_effect_scope_recovery import _scope
    from test_public_idea_stage import _DeterministicIdeaSkill
    from test_public_manual_question_lifecycle import DeterministicDraftingAdapter, DeterministicProbe, _accept_root_question
    from test_research_datasets import _asset
    from test_root_workspace import _accepted, _call, _channel, _external_context

    drafting = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "companion-lit-canon"),
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        host_compute_probe=DeterministicProbe(),
        idea_skill_provider=_DeterministicIdeaSkill(),
    )
    try:
        current, _ = _accept_root_question(runtime, "current")
        other, question = _accept_root_question(runtime, "other")
        graph = runtime.owners.research_graph
        paper = _asset(runtime, key="paper", content=b"External authors: selected canonical version.")
        note = _asset(runtime, key="note", content=b"Our reading: canonical reader dispatch verified.")
        for asset in (paper, note):
            graph.accept_asset_role(binding=asset, role="evidence", quest_ref=other, idempotency_key="role-" + asset.version_ref)
        record = graph.register_literature(
            quest_ref=other,
            record_ref="doi:10.1000/canonical-companion",
            title="Canonical Companion Paper",
            source="External venue; 2026",
            fulltext_status="obtained",
            asset_bindings=[paper.as_dict()],
            idempotency_key="register-canonical-companion",
        )
        usage = graph.reference_literature(
            quest_ref=other,
            literature_ref=record["ref"],
            question_ref=question,
            purpose="Verify canonical companion reader dispatch",
            reading_summary="Verified summary",
            reading_bindings=[note.as_dict()],
            idempotency_key="reference-canonical-companion",
        )

        companion = _channel(runtime, _external_context(_scope(runtime, quest_ref=current)))
        page = _accepted(_call(runtime, companion, "tools.call", operation_id="research_graph.literature.page", arguments={"source_quest_ref": other}))
        (item,) = page["items"]

        for label, descriptor in (
            ("item.reader", item["reader"]),
            ("judgment.reader", item["judgments"][0]["reader"]),
            ("item.readers[0]", item["readers"][0]),
            ("judgment.readers[0]", item["judgments"][0]["readers"][0]),
        ):
            assert set(descriptor) == {"operation_id", "arguments"}, (label, descriptor)
            assert descriptor["arguments"]["source_quest_ref"] == other, (label, descriptor)

        got_record = _accepted(_call(runtime, companion, "tools.call", operation_id=item["reader"]["operation_id"], arguments=item["reader"]["arguments"]))
        assert got_record["result"] == record
        got_usage = _accepted(_call(runtime, companion, "tools.call", operation_id=item["judgments"][0]["reader"]["operation_id"], arguments=item["judgments"][0]["reader"]["arguments"]))
        assert got_usage["result"] == usage
        got_paper = _accepted(_call(runtime, companion, "tools.call", operation_id=item["readers"][0]["operation_id"], arguments=item["readers"][0]["arguments"]))
        assert got_paper["text"] == "External authors: selected canonical version."
        got_note = _accepted(_call(runtime, companion, "tools.call", operation_id=item["judgments"][0]["readers"][0]["operation_id"], arguments=item["judgments"][0]["readers"][0]["arguments"]))
        assert got_note["text"] == "Our reading: canonical reader dispatch verified."

        revoke_quest_authority(runtime.owners.human_collaboration, other)
        for desc in (item["reader"], item["readers"][0]):
            denied = _call(runtime, companion, "tools.call", operation_id=desc["operation_id"], arguments=desc["arguments"])
            assert denied["isError"] and denied["structuredContent"]["code"] == "content_quest_not_authorized", desc
    finally:
        runtime.close()




