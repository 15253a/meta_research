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
        target_baseline = authority.identities.baseline_ref
        target_variant = authority.identities.variant_ref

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
            assert isinstance(hit["reader"], dict) and "operation" in hit["reader"]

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

        # Register 2 datasets with versions & references across q1 and q2
        d_ecg = graph.register_dataset(
            semantic_key="biosig:ecg",
            name="ECG 100Hz Cohort",
            meaning="Four-event cardiac recordings for stress study.",
            metadata={"rate_hz": 100},
            notes="Cleaned baseline cohort",
            quest_ref=q1.quest_ref,
            idempotency_key="ds-ecg",
        )
        d_noise = graph.register_dataset(
            semantic_key="biosig:noise",
            name="Unrelated Audio Logs",
            meaning="Room microphone noise floor.",
            metadata={"rate_hz": 44100},
            notes="Not used for HRV",
            quest_ref=q1.quest_ref,
            idempotency_key="ds-noise",
        )
        b1 = _asset(runtime, content=b"ecg,rsp,eda\n1,2,3\n", key="ecg-csv")
        b2 = _asset(runtime, content=b"mic\n0.1\n", key="mic-csv")
        for b in (b1, b2):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="role-" + b.version_ref)
        v_ecg = graph.register_dataset_version(
            dataset_ref=d_ecg["dataset_ref"],
            version_label="v1-clean",
            meaning="Filtered 100Hz ECG epochs",
            selections=[{"asset_binding": b1.as_dict(), "path": None}],
            quest_ref=q1.quest_ref,
            idempotency_key="v-ecg",
        )
        v_noise = graph.register_dataset_version(
            dataset_ref=d_noise["dataset_ref"],
            version_label="v1-raw",
            meaning="Raw microphone recordings",
            selections=[{"asset_binding": b2.as_dict(), "path": None}],
            quest_ref=q1.quest_ref,
            idempotency_key="v-noise",
        )
        ref_q1_ecg = graph.reference_dataset(
            dataset_version_ref=v_ecg["dataset_version_ref"],
            question_ref=q1.question_ref,
            purpose="Primary HRV analysis",
            idempotency_key="ref-q1-ecg",
        )
        graph.reference_dataset(
            dataset_version_ref=v_noise["dataset_version_ref"],
            question_ref=q1.question_ref,
            purpose="Background acoustic check",
            idempotency_key="ref-q1-noise",
        )
        graph.reference_dataset(
            dataset_version_ref=v_ecg["dataset_version_ref"],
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

        c1_dataset = graph.register_dataset(
            semantic_key="cycle1:foundational-dataset",
            name="Cycle 1 Master Biosignal Dataset",
            meaning="Primary cohort shared across all cycles",
            quest_ref=root_q.quest_ref,
            idempotency_key="c1-ds",
        )
        c1_asset = _asset(runtime, content=b"master,data\n1,2\n", key="c1-asset")
        graph.accept_asset_role(binding=c1_asset, role="evidence", quest_ref=root_q.quest_ref, idempotency_key="c1-role")
        c1_ver = graph.register_dataset_version(
            dataset_ref=c1_dataset["dataset_ref"],
            version_label="v1",
            meaning="Master v1",
            selections=[{"asset_binding": c1_asset.as_dict(), "path": None}],
            quest_ref=root_q.quest_ref,
            idempotency_key="c1-ds-v1",
        )
        graph.reference_dataset(
            dataset_version_ref=c1_ver["dataset_version_ref"],
            question_ref=root_q.question_ref,
            purpose="Root analysis",
            idempotency_key="c1-ref-root",
        )
        graph.reference_dataset(
            dataset_version_ref=c1_ver["dataset_version_ref"],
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

        # Accurate total counts across all 6 entrypoints
        assert overview["question_tree"]["count"] == 2
        assert overview["baselines"]["count"] == 26
        assert overview["datasets"]["count"] == 26
        assert overview["environments"]["count"] == 26
        assert overview["literature"]["count"] == 26
        assert "human_requests" in overview and "next_reader" in overview["human_requests"]

        # Cycle 1 foundational assets MUST survive amidst 25 newer noisy assets!
        assert root_q.question_ref in [n["ref"] for n in overview["question_tree"]["nodes"]]
        assert child_q.question_ref in [n["ref"] for n in overview["question_tree"]["nodes"]]
        assert c1_baseline in [p["ref"] for p in overview["baselines"]["pointers"]]
        assert c1_dataset["dataset_ref"] in [p["ref"] for p in overview["datasets"]["pointers"]]
        assert c1_env["environment_ref"] in [p["ref"] for p in overview["environments"]["pointers"]]
        assert "doi:10.1000/cycle1-seminal" in [p["ref"] for p in overview["literature"]["pointers"]]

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
        "question_tree": {"count": 1, "active_count": 1, "nodes": [], "next_reader": {"operation": "research_graph.questions.page", "args": {"offset": 0, "limit": 25}}},
        "baselines": {"count": 1, "pointers": [], "next_reader": {"operation": "research_graph.baselines.page", "args": {"offset": 0, "limit": 25}}},
        "datasets": {"count": 0, "pointers": [], "next_reader": {"operation": "research_graph.datasets.page", "args": {"offset": 0, "limit": 25}}},
        "environments": {"count": 0, "pointers": [], "next_reader": {"operation": "research_graph.environments.page", "args": {"offset": 0, "limit": 25}}},
        "literature": {"count": 0, "pointers": [], "next_reader": {"operation": "research_graph.literature.page", "args": {"offset": 0, "limit": 25}}},
        "human_requests": {"count": 0, "open_count": 0, "pointers": [], "next_reader": {"operation": "human_request.read", "args": {"offset": 0, "limit": 8192}}},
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

    # F. Target stage: real SQLiteTargetRunGraphAuthority injects rg_overview in query_target_research_context
    #    OUTSIDE frozen_input_manifest_path & without mutating context_pack_hash!
    t_runtime, _lifecycle, _memory, _authority, handle, _workspace, _evidence = _root_finalizer_fixture(tmp_path / "target-ov")
    try:
        t_ctx = t_runtime.target_run_authorities.research_graph.query_target_research_context(
            target_ref=handle.target_ref
        )
        assert "rg_overview" in t_ctx
        t_ov = t_ctx["rg_overview"]
        assert t_ov["schema_ref"] == "meta-research/rg-overview/v1"
        assert len(canonical_json(t_ov).encode("utf-8")) <= 2560
        assert set(t_ov) >= {"question_tree", "baselines", "datasets", "environments", "literature", "human_requests"}
    finally:
        t_runtime.close()
