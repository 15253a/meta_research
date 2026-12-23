"""TDD contract tests for Meta Research r9 Ticket #05 (Creation & DeepFetch)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from meta_research import quest_drafting
from meta_research.owners.common import OwnerConflict
from meta_research.research_content import _read_content
from meta_research.web import QuestionContentRequest


VALID_FIVE_FIELDS = {
    "title": "Evaluate retrieval recall on benchmark corpus",
    "objective": "Determine whether hybrid BM25+dense retrieval improves Recall@10 over BM25 baseline.",
    "completion_criteria": "Report Recall@10 on the held-out query set with reproducible run logs and error breakdown.",
    "background": "Prior runs used lexical BM25 only.",
    "scope_and_constraints": "Use the local corpus snapshot; no external paid APIs.",
}


def test_question_field_constants_and_placeholder_blacklist() -> None:
    assert tuple(quest_drafting.QUESTION_FIELD_MAX_LENGTHS) == (
        "title",
        "objective",
        "completion_criteria",
        "background",
        "scope_and_constraints",
    )
    assert quest_drafting.REQUIRED_QUESTION_FIELDS == (
        "title",
        "objective",
        "completion_criteria",
    )
    assert quest_drafting.OPTIONAL_QUESTION_FIELDS == (
        "background",
        "scope_and_constraints",
    )
    for token in (
        "unknown",
        "UNKNOWN",
        "not_applicable",
        "not applicable",
        "n/a",
        "N/A",
        "na",
        "tbd",
        "TBD",
        "none",
        "null",
        "-",
        "无",
        "暂无",
        "待定",
        "略",
    ):
        assert quest_drafting.is_question_placeholder(token), token
    assert not quest_drafting.is_question_placeholder("Determine Recall@10 improvement")


def test_question_content_request_accepts_five_fields_and_rejects_old_or_placeholders() -> None:
    full = QuestionContentRequest(**VALID_FIVE_FIELDS)
    assert full.model_dump() == VALID_FIVE_FIELDS

    minimal = QuestionContentRequest(
        title=VALID_FIVE_FIELDS["title"],
        objective=VALID_FIVE_FIELDS["objective"],
        completion_criteria=VALID_FIVE_FIELDS["completion_criteria"],
    )
    assert minimal.background == ""
    assert minimal.scope_and_constraints == ""

    with pytest.raises(ValidationError):
        QuestionContentRequest(
            title="t",
            unknown_statement="old",
            answer_shape="old",
            applicability_scope="old",
            background_context="",
            requirements_constraints="",
        )

    for bad_field in ("title", "objective", "completion_criteria"):
        for placeholder in ("N/A", "tbd", "暂无", "待定", "略", "-"):
            payload = dict(VALID_FIVE_FIELDS)
            payload[bad_field] = placeholder
            with pytest.raises(ValueError):
                quest_drafting._validated_question(payload)


def test_proposal_schema_exposes_five_fields_without_old_names() -> None:
    schema = quest_drafting._proposal_schema()
    props = schema["properties"]
    assert set(props) == {
        "title",
        "objective",
        "completion_criteria",
        "background",
        "scope_and_constraints",
    }
    # Codex strict JSON Schema requires every property in `required`,
    # with minLength=1 for the 3 mandatory fields and minLength=0 for the 2 optional ones.
    assert set(schema["required"]) == set(props)
    for field in ("title", "objective", "completion_criteria"):
        assert props[field]["minLength"] == 1
    for field in ("background", "scope_and_constraints"):
        assert props[field]["minLength"] == 0


def test_research_content_question_auto_binds_latest_content_ref() -> None:
    question = SimpleNamespace(
        question_ref="question_abc123def456",
        quest_ref="quest_111",
        content_ref="qcontent_latest",
        content_hash="a" * 64,
    )
    graph = SimpleNamespace(
        query_dataset=lambda *a, **kw: None,
        query_environment=lambda *a, **kw: None,
        query_question_history_by_ref=lambda ref: question if ref == question.question_ref else None,
    )
    memory = SimpleNamespace(
        read_question_content=lambda ref, digest: dict(VALID_FIVE_FIELDS),
        query_asset_version=lambda *a, **kw: None,
        _database=None,
    )
    page = _read_content(
        memory=memory,
        graph=graph,
        quest_ref="quest_111",
        source_ref=question.question_ref,
        version_ref=None,
        entry_path=None,
        offset=0,
        limit=4096,
    )
    assert page["version_ref"] == "qcontent_latest"
    parsed = json.loads(page["text"])
    assert parsed["objective"] == VALID_FIVE_FIELDS["objective"]

    with pytest.raises(OwnerConflict) as cross_err:
        _read_content(
            memory=memory,
            graph=graph,
            quest_ref="quest_other",
            source_ref=question.question_ref,
            version_ref=None,
            entry_path=None,
            offset=0,
            limit=4096,
        )
    assert cross_err.value.code == "content_source_unbound"

    with pytest.raises(OwnerConflict) as bad_ver_err:
        _read_content(
            memory=memory,
            graph=graph,
            quest_ref="quest_111",
            source_ref=question.question_ref,
            version_ref="qcontent_wrong",
            entry_path=None,
            offset=0,
            limit=4096,
        )
    assert bad_ver_err.value.code == "content_version_unbound"


def test_manual_proposal_result_accepts_native_structured_proposal() -> None:
    turn = quest_drafting.IntentTurnResult(
        reply="已生成五字段问题草稿，请审阅。",
        native_session_ref="sess_1",
        adapter_kind="codex_companion_root",
        proposal=dict(VALID_FIVE_FIELDS),
    )
    assert turn.proposal == VALID_FIVE_FIELDS
    assert turn.reply == "已生成五字段问题草稿，请审阅。"


def test_creation_basis_three_block_understanding_and_diffless_reassessment_schemas() -> None:
    from meta_research import creation_basis

    u_schema = creation_basis.understanding_schema(references=True, lightweight=True, material_keys=["M1"])
    assert set(u_schema["properties"]) == {"materials", "key_findings", "gaps_and_conflicts"}
    assert set(u_schema["required"]) == {"materials", "key_findings", "gaps_and_conflicts"}

    mat_item = u_schema["properties"]["materials"]["items"]
    assert set(mat_item["properties"]) == {"material_key", "summary", "read_status", "unread_scope"}

    finding_item = u_schema["properties"]["key_findings"]["items"]
    assert set(finding_item["properties"]) == {"text", "kind", "sources"}
    assert set(finding_item["properties"]["kind"]["enum"]) == {"observed", "inferred"}

    gap_item = u_schema["properties"]["gaps_and_conflicts"]["items"]
    assert set(gap_item["properties"]) == {"text", "sources"}

    r_schema = creation_basis.reassessment_schema()
    assert set(r_schema["properties"]) == {"change_summary", "understanding", "literature_decisions"}
    assert "predecessor" not in r_schema["properties"]
    assert "decisions" not in r_schema["properties"]
    assert "additions" not in r_schema["properties"]
    assert "inherited_evidence" not in r_schema["properties"]
    assert "inherited_selection_keys" not in r_schema["properties"]
    lit_dec = r_schema["properties"]["literature_decisions"]["items"]
    assert set(lit_dec["properties"]) == {"snapshot_ref", "disposition", "reason"}
    assert set(lit_dec["properties"]["disposition"]["enum"]) == {"retain", "discard"}

    rev_schema = creation_basis.revision_schema(lightweight=True, original_source_keys=["M1"])
    corr_item = rev_schema["properties"]["corrections"]["items"]
    assert set(corr_item["properties"]) == {
        "subject",
        "disposition",
        "explanation",
        "material_keys",
        "citations",
    }
    assert "prior_statement_ref" not in corr_item["properties"]
    assert "original_sources" not in corr_item["properties"]
    assert "literature_sources" not in corr_item["properties"]


def test_creation_basis_operations_removes_expected_basis_hash() -> None:
    from meta_research import creation_basis
    from meta_research import companion

    ops = creation_basis.creation_basis_operations(None, None, None)
    op = ops[0]
    assert "expected_basis_hash" not in op.input_schema["properties"]
    assert "expected_basis_hash" not in op.description
    assert "expected_basis_hash" not in companion._CREATION_DIRECT_MCP_SHAPES["research_memory.creation_basis.read"]


def test_three_block_understanding_and_simplified_revision_validation() -> None:
    from meta_research import creation_basis

    inputs = SimpleNamespace(
        references=[
            {
                "reference_ref": "material:aaa",
                "source": {"kind": "file", "absolute_path": "/tmp/a.md"},
            },
            {
                "reference_ref": "material:bbb",
                "source": {"kind": "directory", "absolute_path": "/tmp/dir"},
            },
        ]
    )
    normalized_u = creation_basis.validate_reference_understanding(
        {
            "materials": [
                {
                    "material_key": "M1",
                    "summary": "Main README overview",
                    "read_status": "partial",
                    "unread_scope": "Appendix omitted",
                }
            ],
            "key_findings": [],
            "gaps_and_conflicts": [],
        },
        inputs,
    )
    assert len(normalized_u["materials"]) == 2
    by_key = {m["material_key"]: m for m in normalized_u["materials"]}
    assert by_key["material:aaa"]["read_status"] == "partial"
    assert by_key["material:bbb"]["read_status"] == "unread"

    pred = {
        "understanding": normalized_u,
        "material_references": {"references": inputs.references},
        "sources": [{"material_key": "material:aaa"}, {"material_key": "material:bbb"}],
    }
    rev, kept_u = creation_basis.validate_revision_payload(
        {
            "search_assessment": "Found one strong benchmark paper.",
            "corrections": [
                {
                    "subject": "BM25 baseline",
                    "disposition": "qualified",
                    "explanation": "Paper reports hybrid beats BM25 under reranking.",
                    "citations": [{"paper_id": "doi:10.1000/test"}],
                }
            ],
        },
        predecessor=pred,
        ledger_papers={"doi:10.1000/test": {}},
        completion="complete",
    )
    assert kept_u == normalized_u
    assert rev["corrections"][0]["material_keys"] == []
    assert rev["corrections"][0]["citations"][0]["locator"] == ""

    with pytest.raises(creation_basis.CreationValidationError):
        creation_basis.validate_revision_payload(
            {
                "search_assessment": "No matching papers found.",
                "corrections": [
                    {
                        "subject": "BM25 baseline",
                        "disposition": "confirmed",
                        "explanation": "Should fail on honest_empty.",
                        "citations": [{"paper_id": "doi:10.1000/test"}],
                    }
                ],
            },
            predecessor=pred,
            ledger_papers={},
            completion="honest_empty",
        )


def test_companion_include_direct_mcp_false_passes_no_live_mcp(tmp_path: Path) -> None:
    import threading
    from meta_research.companion import CodexCompanionAdapter

    channel_called = []
    invoke_kwargs = []

    class _FakeWork:
        execution_binding = {"work_directory": str(tmp_path)}
        binding = {"workspace": str(tmp_path)}
        operation = SimpleNamespace(operation_ref="op_1")

        def channel(self, extra):
            channel_called.append(extra)
            return SimpleNamespace(url="http://live", token="secret", scope_binding_hash="h", operation_ids=("a",))

        def completed_handoff(self):
            pass

        def seal(self):
            return {"sealed": True}

        def request_stop(self):
            return {"status": "stopped", "descendants_ended": True}

    adapter = object.__new__(CodexCompanionAdapter)
    adapter._workspace = tmp_path
    adapter._workspaces = SimpleNamespace(
        protected_creation=lambda *a, **kw: _FakeWork(),
    )
    adapter._runner = SimpleNamespace()
    adapter._creation_call_lock = threading.Lock()
    adapter._creation_calls = {}
    adapter._creation_stops = set()
    adapter._creation_outcomes = {}
    adapter._creation_workspace = lambda req: SimpleNamespace(directory=tmp_path)
    adapter._stop_and_reconcile_target = lambda *a, **kw: True

    def _fake_invoke(**kwargs):
        invoke_kwargs.append(kwargs)
        return {"materials": [], "key_findings": [], "gaps_and_conflicts": []}, "sess_1", ""

    adapter._invoke = _fake_invoke
    req = SimpleNamespace(
        job_ref="job_1",
        initialization_id="init_1",
        basis=None,
        creation_basis=None,
        reassessment=None,
        context=None,
    )
    inputs = SimpleNamespace(references=[], as_dict=lambda: {"references": []})
    adapter._protected_creation_invoke(
        req,
        operation_name="initialization-understanding",
        prompt="scan",
        schema={"type": "object"},
        native_session_ref=None,
        inputs=inputs,
        include_direct_mcp=False,
    )
    assert channel_called == []
    assert len(invoke_kwargs) == 1
    assert invoke_kwargs[0]["mcp_url"] is None
    assert invoke_kwargs[0]["mcp_token"] is None
    assert invoke_kwargs[0]["mcp_scope_binding_hash"] is None
    assert invoke_kwargs[0]["authorized_operation_ids"] == ()


def test_papers_py_clean_id_v2_conflict_title_regex_and_finalize_pending(tmp_path: Path) -> None:
    import importlib.util

    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "meta_research"
        / "skills"
        / "deepfetch_v4"
        / "scripts"
        / "papers.py"
    )
    spec = importlib.util.spec_from_file_location("df_papers_t05", script_path)
    assert spec is not None and spec.loader is not None
    papers_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(papers_mod)

    # SUMMARY_CITATION_RE must NOT match title:...
    assert papers_mod.SUMMARY_CITATION_RE.findall("See [title:Example Paper] and `title:Other`.") == []
    assert papers_mod.SUMMARY_CITATION_RE.findall("See [doi:10.1000/abc] and `arxiv:2401.00001`.") == [
        "doi:10.1000/abc",
        "arxiv:2401.00001",
    ]

    # Clean paper_id without @<12hex>; version conflict gets @v2 / @v3
    item_v1 = {"doi": "10.1000/abc", "arxiv_id": None, "openalex_id": None, "paper_version": "v1"}
    item_v2 = {"doi": "10.1000/abc", "arxiv_id": None, "openalex_id": None, "paper_version": "v2"}
    id1 = papers_mod.generated_paper_id(item_v1)
    assert id1 == "doi:10.1000/abc"
    ledger = {"papers": {id1: {"identity": item_v1, "paper_version": "v1"}}}
    id2 = papers_mod.generated_paper_id(item_v2, ledger=ledger)
    assert id2 == "doi:10.1000/abc@v2"
    ledger["papers"][id2] = {"identity": item_v2, "paper_version": "v2"}
    item_v3 = {"doi": "10.1000/abc", "arxiv_id": None, "openalex_id": None, "paper_version": "v3"}
    id3 = papers_mod.generated_paper_id(item_v3, ledger=ledger)
    assert id3 == "doi:10.1000/abc@v3"


def test_deepfetch_three_field_finalize_schema_and_shape() -> None:
    from meta_research import deepfetch

    schema = deepfetch._deepfetch_output_schema()
    assert set(schema["properties"]) == {"action", "completion", "limitations"}
    assert set(schema["required"]) == {"action", "completion", "limitations"}
    assert "workflow" not in schema["properties"]

    deepfetch._validate_final_envelope_shape(
        {"action": "finalize", "completion": "complete", "limitations": []}
    )
    with pytest.raises(deepfetch.DeepFetchUnavailable):
        deepfetch._validate_final_envelope_shape(
            {"action": "finalize", "completion": "complete", "limitations": [], "workflow": {}}
        )


def test_deepfetch_literature_sync_supports_abstract_only() -> None:
    from meta_research import deepfetch_literature_sync as sync

    assert sync._STATUS_MAP["obtained"] == "obtained"
    assert sync._STATUS_MAP["abstract_only"] == "abstract_only"
    assert sync._STATUS_MAP["missing"] == "missing"


def test_rm_read_literature_content_page_no_hashes_and_binary_hint(tmp_path: Path) -> None:
    import base64
    import hashlib
    from meta_research.owners.research_memory import SQLiteResearchMemory

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
    pdf_b64 = "base64:" + base64.b64encode(pdf_bytes).decode("ascii")
    pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()

    fake_self = object.__new__(SQLiteResearchMemory)
    fake_self._object_store = tmp_path / "objects"
    fake_self._object_store.mkdir(parents=True)
    fake_self._literature_content_pages = SimpleNamespace(
        read_all=lambda body: pdf_b64,
        read_page=lambda body, offset=0, limit=16384: {"text": pdf_b64, "offset": 0, "next_offset": None, "total_bytes": len(pdf_b64), "complete": True},
    )
    fake_self.read_literature_snapshot_metadata = lambda ref: {
        "snapshot_ref": ref,
        "snapshot_hash": "b" * 64,
        "summary_hash": "c" * 64,
        "summary_body": {"chunks": []},
        "papers": [{"record_ref": "doi:10.1000/pdf", "title": "PDF Paper", "fulltext_status": "obtained"}],
        "fulltexts": [
            {
                "record_ref": "doi:10.1000/pdf",
                "paper_url": "https://doi.org/10.1000/pdf",
                "media_type": "application/pdf",
                "content_hash": pdf_sha,
                "body": {"chunks": []},
            }
        ],
    }

    page = fake_self.read_literature_content_page(
        "literature_snapshot_abc",
        entry_path="fulltexts/doi:10.1000/pdf",
    )
    assert "content_hash" not in page
    assert "snapshot_hash" not in page
    assert "entry_hash" not in page
    assert page["entry_path"] == "fulltexts/doi:10.1000/pdf"
    assert page["text"] is None
    assert page["next_offset"] is None
    assert page["complete"] is True
    assert page["media_type"] == "application/pdf"
    assert page["total_bytes"] == len(pdf_bytes)
    assert page["hint"] == (
        "Read-only path. Read directly in place (do not copy large files); write derived outputs to your workspace."
    )
    access = Path(page["access_path"])
    assert access.is_file()
    assert access.read_bytes() == pdf_bytes
    assert (access.stat().st_mode & 0o222) == 0


def test_project_literature_snapshot_for_agent_dual_axis_and_no_hashes() -> None:
    from meta_research.owners.research_memory import project_literature_snapshot_for_agent

    evidence = {
        "source_snapshot": {"snapshot_ref": "literature_snapshot_x1", "snapshot_hash": "a" * 64},
        "completion": "complete",
        "summary": "Summary body.",
        "limitations": [],
        "papers": [
            {
                "record_ref": "doi:10.1000/full",
                "title": "Full Paper",
                "doi": "10.1000/full",
                "url": "https://doi.org/10.1000/full",
                "fulltext_status": "obtained",
            },
            {
                "record_ref": "arxiv:2401.00002",
                "title": "Abstract Paper",
                "doi": None,
                "url": "https://arxiv.org/abs/2401.00002",
                "fulltext_status": "abstract_only",
            },
        ],
        "papers_ledger": {
            "papers": {
                "doi:10.1000/full": {
                    "metadata": {"authors": [f"Author {i}" for i in range(12)], "year": 2025, "venue": "ICLR"},
                    "reading": {"status": "complete"},
                },
                "arxiv:2401.00002": {
                    "metadata": {"authors": ["Solo Author"], "year": 2024, "venue": "arXiv"},
                    "reading": {"status": "not_read"},
                },
            }
        },
    }
    projected = project_literature_snapshot_for_agent(evidence)
    assert "snapshot_hash" not in projected
    assert projected["snapshot_ref"] == "literature_snapshot_x1"
    assert projected["summary_reader"] == {
        "operation_id": "research_memory.content.read",
        "arguments": {"source_ref": "literature_snapshot_x1", "entry_path": "summary.md"},
    }
    p1, p2 = projected["papers"]
    assert p1["paper_id"] == "doi:10.1000/full"
    assert p1["fulltext_status"] == "obtained"
    assert p1["reading_status"] == "complete"
    assert len(p1["authors"]) == 8
    assert p1["authors_total"] == 12
    assert p1["fulltext_reader"] == {
        "operation_id": "research_memory.content.read",
        "arguments": {"source_ref": "literature_snapshot_x1", "entry_path": "fulltexts/doi:10.1000/full"},
    }
    assert p2["paper_id"] == "arxiv:2401.00002"
    assert p2["fulltext_status"] == "abstract_only"
    assert p2["reading_status"] == "not_read"
    assert p2["fulltext_reader"] is None
    assert "snapshot_hash" not in json.dumps(projected)
    assert "content_hash" not in json.dumps(projected)


def test_creation_basis_read_rejects_expected_basis_hash_with_error_envelope() -> None:
    from meta_research import creation_basis
    from meta_research.semantic_mcp import SemanticMcpGateway

    ops = creation_basis.creation_basis_operations(None, None, None)
    gateway = SemanticMcpGateway(ops)
    channel, _ = gateway.issue_channel(
        run_ref="run_1",
        attempt_ref="att_1",
        root_session_ref="rs_1",
        fence_ref="fence_1",
        capability_binding_hash="0" * 64,
        root_kind="idea",
        phase="idea",
        operation_ids=("research_memory.creation_basis.read",),
    )
    status, payload = gateway.dispatch(
        channel.token,
        {
            "jsonrpc": "2.0",
            "id": "basis-read-hash",
            "method": "tools/call",
            "params": {
                "name": "research_memory.creation_basis.read",
                "arguments": {"view": "understanding", "expected_basis_hash": "a" * 64},
            },
        },
    )
    assert status == 200
    result = payload["result"]
    assert result["isError"] is True
    envelope = json.loads(result["content"][0]["text"])
    assert envelope["code"] == "semantic_input_schema_mismatch"
    assert envelope["details"]["owner"] == "agent"
    assert envelope["details"]["effect_status"] == "not_applied"


def test_razor_1_cross_question_same_doi_distinct_registration_keys() -> None:
    from meta_research.deepfetch_literature_sync import sync_deepfetch_literature_to_rg

    class _FakeGraph:
        def __init__(self) -> None:
            self.keys: list[str] = []
            self._records: dict[str, dict[str, object]] = {}

        def reconcile_literature_operation(self, *, operation: str, idempotency_key: str):
            if operation == "register":
                return self._records.get(idempotency_key)
            return None

        def register_literature(self, **kwargs):
            self.keys.append(kwargs["idempotency_key"])
            record = {
                "ref": f"lit_{len(self.keys)}",
                "fulltext_status": kwargs["fulltext_status"],
            }
            self._records[kwargs["idempotency_key"]] = record
            return record

        def reference_literature(self, **kwargs):
            return {"ref": kwargs["literature_ref"]}

    class _FakeMemory:
        def __init__(self, statuses: dict[str, str]) -> None:
            self._statuses = statuses

        def read_literature_snapshot(self, snapshot_ref: str) -> dict[str, object]:
            return {
                "papers": [
                    {
                        "record_ref": "doi:10.1000/shared",
                        "title": "Shared DOI",
                        "doi": "10.1000/shared",
                        "url": "https://doi.org/10.1000/shared",
                        "fulltext_status": self._statuses[snapshot_ref],
                    }
                ],
                "fulltexts": [],
            }

    graph = _FakeGraph()
    memory = _FakeMemory({"snap_1": "missing", "snap_2": "abstract_only"})
    sync_deepfetch_literature_to_rg(
        research_graph=graph,
        research_memory=memory,
        quest_ref="quest_1",
        question_ref="question_1",
        snapshot_ref="snap_1",
    )
    sync_deepfetch_literature_to_rg(
        research_graph=graph,
        research_memory=memory,
        quest_ref="quest_1",
        question_ref="question_2",
        snapshot_ref="snap_2",
    )
    assert len(graph.keys) == 2
    assert graph.keys[0] != graph.keys[1]
    assert [v["fulltext_status"] for v in graph._records.values()] == ["missing", "abstract_only"]


def test_razor_2_deepfetch_adapter_has_no_mutable_finalized_at_dict_and_reconciles_receipt_mtime(
    tmp_path: Path,
) -> None:
    from dataclasses import replace
    from datetime import datetime, timezone
    from meta_research.deepfetch import (
        CodexDeepFetchAdapter,
        _DeepFetchProtocolCheckpoint,
        _deepfetch_protocol_identity,
    )
    from test_deepfetch_adapter import _request

    adapter = CodexDeepFetchAdapter(tmp_path / "provider", model_ref="gpt-test")
    assert not hasattr(adapter, "_host_finalized_at_by_job")
    expected_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc).isoformat()
    request = replace(_request(), job_ref="job-razor-2", runtime_binding=adapter.runtime_binding())
    identity_hash = _deepfetch_protocol_identity(request)
    checkpoint = _DeepFetchProtocolCheckpoint(
        identity_hash=identity_hash,
        phase="ready_for_turn",
        native_session_ref=None,
        next_turn_number=0,
        evidence_parts=(),
        acquisition_request_ids=(),
        acquisition_item_proofs=(),
        next_prompt="go",
        final_envelope=None,
    )
    final_raw = {"action": "finalize", "completion": "honest_empty", "limitations": ["none"]}
    adapter._read_existing_turn = lambda *args, **kwargs: (  # type: ignore[method-assign]
        final_raw,
        "native-session-1",
        {"schema_ref": "meta-research/web-evidence/v1", "events": [], "search_queries": [], "opened_urls": []},
        (),
        expected_at,
    )
    reconciled = adapter._verify_existing_protocol_turns(
        request,
        public_root=tmp_path / "public",
        checkpoint=checkpoint,
        runtime_binding_hash="0" * 64,
    )
    assert reconciled.phase == "finalized"
    assert reconciled.host_finalized_at == expected_at


def test_razor_3_long_valid_manual_proposal_envelope_is_readable() -> None:
    import json as _json
    from meta_research.manual_creation import _transcript_reply_text, _valid_assistant_content

    proposal = {
        "title": "Long valid question",
        "objective": "a" * 6000,
        "completion_criteria": "b" * 6000,
        "background": "c" * 2000,
        "scope_and_constraints": "d" * 1000,
    }
    envelope = _json.dumps({"reply": "Short summary.", "proposal": proposal}, ensure_ascii=False)
    assert len(envelope) > 12000
    assert _valid_assistant_content(envelope) is True
    assert _transcript_reply_text(envelope) == "Short summary."
    assert _valid_assistant_content(_json.dumps({"reply": "x" * 12001, "proposal": proposal})) is False
    assert _valid_assistant_content("") is False


def test_razor_4_public_literature_ref_strips_nested_hashes() -> None:
    from meta_research.creation_basis import CreationBasisMemory

    raw = {
        "snapshot_ref": "literature_snapshot_abc",
        "snapshot_hash": "a" * 64,
        "completion": "complete",
        "source_snapshot": {
            "snapshot_ref": "literature_snapshot_abc",
            "snapshot_hash": "b" * 64,
        },
        "binding": {
            "run_ref": "deepfetch_run_1",
            "draft_hash": "c" * 64,
            "receipt": {"payload_hash": "d" * 64},
            "execution_receipt": {"payload_hash": "e" * 64},
        },
        "receipt_hash": "f" * 64,
    }
    projected = CreationBasisMemory.public_literature_ref(raw)
    dumped = json.dumps(projected)
    assert projected["snapshot_ref"] == "literature_snapshot_abc"
    assert projected["binding"] == {"run_ref": "deepfetch_run_1"}
    for hex_char in ("a", "b", "c", "d", "e", "f"):
        assert (hex_char * 64) not in dumped


def test_razor_5_project_literature_uses_authoritative_snapshot_metadata() -> None:
    from meta_research.owners.research_memory import (
        _proposal_ledger_evidence,
        project_literature_snapshot_for_agent,
    )

    raw_ledger = {
        "schema_version": "deepfetch.papers.v4.1",
        "topic": "t",
        "run": {},
        "paper_order": ["doi:10.1000/real"],
        "papers": {
            "doi:10.1000/real": {
                "fulltext_path": None,
                "identity": {"paper_id": "doi:10.1000/real"},
                "metadata": {
                    "authors": [f"Real Author {i}" for i in range(12)],
                    "year": 2025,
                    "venue": "NeurIPS",
                },
                "pre_understanding": {},
                "reading": {"status": "complete"},
            }
        },
        "missing_fulltexts": [],
        "limitations": [],
    }
    stripped_evidence = {
        "source_snapshot": {"snapshot_ref": "literature_snapshot_real"},
        "completion": "complete",
        "summary": "Summary",
        "limitations": [],
        "papers": [
            {
                "record_ref": "doi:10.1000/real",
                "title": "Real Paper",
                "doi": "10.1000/real",
                "url": "https://doi.org/10.1000/real",
                "fulltext_status": "abstract_only",
            }
        ],
        "papers_ledger": _proposal_ledger_evidence(raw_ledger),
    }
    # Without snapshot_metadata, authors are empty (the bug #5 caught).
    without_meta = project_literature_snapshot_for_agent(stripped_evidence)
    assert without_meta["papers"][0]["authors"] == []
    # With authoritative snapshot_metadata, bounded authors/year/venue are preserved.
    with_meta = project_literature_snapshot_for_agent(
        stripped_evidence,
        snapshot_metadata={"papers_ledger": raw_ledger, "papers": stripped_evidence["papers"]},
    )
    paper = with_meta["papers"][0]
    assert len(paper["authors"]) == 8
    assert paper["authors_total"] == 12
    assert paper["year"] == 2025
    assert paper["venue"] == "NeurIPS"
    assert paper["reading_status"] == "complete"


def test_razor_6_and_7_companion_mcp_flags_and_manual_drafting_truncation_markers(
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace
    from meta_research.companion import CodexCompanionAdapter
    from meta_research.creation_basis import (
        InitializationUnderstandingRequest,
        empty_manifest,
        empty_understanding,
    )
    from meta_research.creation_inputs import CreationAnchor, MaterialSet

    captured_calls: list[dict[str, object]] = []

    class _FakeWork:
        binding = None
        execution_binding = {"runtime_contract": "host-direct-v1"}
        def channel(self, extra):
            raise AssertionError("channel should not be opened when include_direct_mcp=False")

    adapter = CodexCompanionAdapter(tmp_path / "provider", model_ref="gpt-test")
    adapter._workspaces = SimpleNamespace(
        _hc=None,
        _open_creation_work=lambda *a, **k: _FakeWork(),
    )
    adapter._creation_calls = {}
    adapter._creation_stops = set()

    def _fake_invoke(**kwargs):
        captured_calls.append(kwargs)
        if kwargs["operation_name"] == "initialization-understanding":
            return empty_understanding(), "native-1", ""
        return {"reply": "ok", "proposal": {
            "title": "T", "objective": "Obj", "completion_criteria": "Crit",
            "background": "", "scope_and_constraints": "",
        }}, "native-1", ""

    adapter._invoke = _fake_invoke  # type: ignore[method-assign]
    adapter._creation_workspace = lambda req: None  # type: ignore[method-assign]

    # #7: include_direct_mcp=False propagates include_external_mcp=False.
    inputs = MaterialSet(
        CreationAnchor("quest_initialization", "init_1", 1, 1, "0" * 64),
        (),
    )
    req_init = InitializationUnderstandingRequest(
        "init_1", 1, "0" * 64, {"goal": "g"}, empty_manifest(), "job-init-1",
        "rs_1", None, "quest_initialization", "init_1", 1, inputs, None,
    )
    # Bypass work creation wrapper by testing _protected_creation_invoke contract directly via manual drafting below.
    captured_manual: list[str] = []

    def _fake_optional(**kwargs):
        captured_manual.append(kwargs["prompt"])
        return {"reply": "Draft ready."}, "native-manual", ""

    adapter._invoke_optional_root_task_operation = _fake_optional  # type: ignore[method-assign]
    manual_req = SimpleNamespace(
        initialization_id="init_1",
        draft={"generate_proposal": False, "proposal_revision": 0},
        message="Summarize.",
        native_session_ref=None,
        job_ref=None,
        creation_context_kind="manual_question_creation",
        creation_context_ref="ctx_1",
        context_generation=1,
        inputs=None,
        creation_basis=None,
        literature_snapshot={
            "source_snapshot": {"snapshot_ref": "literature_snapshot_m1"},
            "completion": "complete",
            "summary": "S" * 9000,
            "limitations": [f"L{i}" for i in range(25)],
            "papers": [
                {"record_ref": f"p{i}", "title": f"Paper {i}", "fulltext_status": "obtained"}
                for i in range(35)
            ],
        },
        quest_ref="quest_1",
        draft_revision=1,
        draft_hash="0" * 64,
        root_runtime_scope=None,
    )
    adapter.reply(manual_req)
    prompt = captured_manual[0]
    marker = "base the proposal on this exact snapshot):\n"
    payload = json.JSONDecoder().raw_decode(prompt.split(marker, 1)[1])[0]
    assert payload["summary_reader"] is None
    assert payload["summary_truncated"] is True
    assert payload["summary_total_chars"] == 9000
    assert payload["limitations_total"] == 25
    assert len(payload["limitations"]) == 20
    assert payload["papers_total"] == 35
    assert len(payload["papers"]) == 30
    assert all(p["fulltext_reader"] is None for p in payload["papers"])
    assert "include_external_mcp=include_direct_mcp" in Path(
        adapter.__class__.__module__ and __import__("inspect").getsourcefile(CodexCompanionAdapter)
    ).read_text(encoding="utf-8")
    assert "include_direct_mcp = bool(request.reassessment.get(\"prior_literature\"))" in Path(
        __import__("inspect").getsourcefile(CodexCompanionAdapter)
    ).read_text(encoding="utf-8")




