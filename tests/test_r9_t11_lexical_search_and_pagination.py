"""Ticket #11 tests for linear lexical search, carry_source_quest_ref, and version_stale."""
from __future__ import annotations

import time
import pytest

from meta_research.errors import DomainRejected
from meta_research.research_pagination import (
    QUERY_REVISION_PATTERN,
    VERSION_STALE_RETRY_MESSAGE,
    bind_page,
    carry_source_quest_ref,
)
from meta_research.rg_semantic_search import (
    MAX_CJK_SEGMENT_CHARS,
    MAX_ORDINARY_TERMS,
    extract_semantic_fields,
    parse_query,
    score_semantic_fields,
    search_sort_key,
)


def test_parse_query_splits_mixed_cjk_ascii_and_truncates_gently() -> None:
    parsed = parse_query("ResNet50在跨域漂移上的表现")
    assert parsed.tokens == ("resnet50", "在跨域漂移上的表现")

    many = " ".join(f"tok{i}" for i in range(45))
    parsed_many = parse_query(many)
    assert len(parsed_many.tokens) == MAX_ORDINARY_TERMS

    long_cjk = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥天干地支阴阳五行金木水火土" * 2
    parsed_cjk = parse_query(long_cjk)
    assert len(parsed_cjk.tokens[0]) == MAX_CJK_SEGMENT_CHARS


def test_lexical_search_boundaries_phrases_doi_compound_and_cjk_lis() -> None:
    # Quoted phrase must match contiguously.
    p_phrase = parse_query('"cross domain shift"')
    assert score_semantic_fields(p_phrase, [("summary", "We study cross domain shift today.", 2)]) is not None
    assert score_semantic_fields(p_phrase, [("summary", "cross foo domain shift", 2)]) is None

    # DOI trailing boundary prevents false prefix recall.
    p_doi = parse_query("10.1038/s41586-024-0001")
    assert score_semantic_fields(p_doi, [("source", "Ref 10.1038/s41586-024-0001.", 2)]) is not None
    assert score_semantic_fields(p_doi, [("source", "Ref 10.1038/s41586-024-00012", 2)]) is None

    # Numeric trailing boundary prevents 0.5 matching 0.55 or 0.5a.
    p_num = parse_query("0.5")
    assert score_semantic_fields(p_num, [("metric", "f1=0.5)", 3)]) is not None
    assert score_semantic_fields(p_num, [("metric", "f1=0.55", 3)]) is None

    # ASCII word boundary prevents 'cat' matching 'catalog'.
    p_ascii = parse_query("cat")
    assert score_semantic_fields(p_ascii, [("title", "cat model", 3)]) is not None
    assert score_semantic_fields(p_ascii, [("title", "catalog model", 3)]) is None

    # Compound identifier linear match (single vote, no backtracking ReDoS).
    p_comp = parse_query("eeg_net_v2")
    assert score_semantic_fields(p_comp, [("name", "eeg net v2", 3)]) is not None
    assert score_semantic_fields(p_comp, [("name", "v2 net eeg", 3)]) is None
    evil = "eeg_" * 2000 + "net_" * 2000
    t0 = time.perf_counter()
    _ = score_semantic_fields(p_comp, [("name", evil, 3)])
    assert time.perf_counter() - t0 < 0.25

    # CJK 1-3 exact only; >=4 uses patience-sorting LIS 2-gram >= 50%.
    p_cjk3 = parse_query("漂移率")
    assert score_semantic_fields(p_cjk3, [("summary", "测量漂移率结果", 2)]) is not None
    assert score_semantic_fields(p_cjk3, [("summary", "测量漂移的结果", 2)]) is None

    p_cjk6 = parse_query("跨域分布漂移")  # bigrams: 跨域, 域分, 分布, 布漂, 漂移 (5 -> need 3)
    assert score_semantic_fields(p_cjk6, [("summary", "研究跨域特征分布与漂移现象", 2)]) is not None
    assert score_semantic_fields(p_cjk6, [("summary", "无关的文本内容", 2)]) is None

    # Multi-term coverage: 1-2 require all, >=3 require max(2, ceil(N/2)).
    p_2 = parse_query("alpha beta")
    assert score_semantic_fields(p_2, [("t", "alpha only", 2)]) is None
    p_4 = parse_query("alpha beta gamma delta")
    assert score_semantic_fields(p_4, [("t", "alpha beta only", 2)]) is not None
    assert score_semantic_fields(p_4, [("t", "alpha only", 2)]) is None


def test_extract_semantic_fields_always_skips_40_and_64_hex() -> None:
    h40 = "a" * 40
    h64 = "b" * 64
    fields = extract_semantic_fields({"title": "ok", "sha1": h40, "sha2": h64})
    values = [v for _, v, _ in fields]
    assert "ok" in values
    assert h40 not in values
    assert h64 not in values


def test_benchmark_4401_documents_linear_lexical_search() -> None:
    docs = [
        (
            f"doc_{i:04d}",
            extract_semantic_fields(
                {
                    "title": f"Experiment {i} ResNet50 跨域漂移评估",
                    "summary": f"Baseline comparison on dataset_{i % 17} with lr=0.001 and alpha beta.",
                }
            ),
        )
        for i in range(4401)
    ]
    parsed = parse_query("ResNet50在跨域漂移上的表现 dataset_5")
    t0 = time.perf_counter()
    hits = []
    for doc_id, fields in docs:
        score = score_semantic_fields(parsed, fields)
        if score is not None:
            hits.append((search_sort_key(score, doc_id), doc_id))
    elapsed = time.perf_counter() - t0
    assert len(hits) == 259
    assert elapsed < 3.0


def test_carry_source_quest_ref_and_version_stale_message() -> None:
    payload = {
        "reader": {"operation_id": "research_graph.datasets.read", "arguments": {"dataset_ref": "ds_1"}},
        "nested": [{"other": {"operation_id": "research_memory.content.read", "arguments": {"source_ref": "av_1"}}}],
        "keep": 123,
    }
    out = carry_source_quest_ref(payload, "quest_other")
    assert out["reader"]["arguments"]["source_quest_ref"] == "quest_other"
    assert out["nested"][0]["other"]["arguments"]["source_quest_ref"] == "quest_other"
    assert out["keep"] == 123
    assert "source_quest_ref" not in payload["reader"]["arguments"]

    rev = bind_page({"entry": "x"}, ["r1"], offset=0)
    import re

    assert re.fullmatch(QUERY_REVISION_PATTERN, rev)
    assert re.fullmatch(QUERY_REVISION_PATTERN, "0" * 64) is None
    with pytest.raises(DomainRejected) as exc_info:
        bind_page({"entry": "x"}, ["r1", "r2"], offset=20, query_revision=rev)
    err = exc_info.value
    assert err.code == "precondition.failed"
    assert err.detail_kind == "version_stale"
    assert err.message == VERSION_STALE_RETRY_MESSAGE


def test_quoted_doi_and_number_enforce_tail_boundaries() -> None:
    """Review #9: quoted DOI/numbers must still enforce tail boundary so \"0.5\" never matches 0.55."""
    p_doi = parse_query('"10.1145/3580305"')
    assert score_semantic_fields(p_doi, [("t", "Reference 10.1145/3580305 in table", 2)]) is not None
    assert score_semantic_fields(p_doi, [("t", "Reference 10.1145/35803051 only", 2)]) is None
    assert score_semantic_fields(p_doi, [("t", "Reference 10.1145/3580305.2 only", 2)]) is None

    p_num = parse_query('"0.5"')
    assert score_semantic_fields(p_num, [("t", "lr=0.5 baseline", 2)]) is not None
    assert score_semantic_fields(p_num, [("t", "lr=0.55 baseline", 2)]) is None
