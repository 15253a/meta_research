"""Focused regression coverage for Phase B Slice 2 Batch 2-1 (AD1 DeepFetch & Acquisition)."""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import socket
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError

import pytest

from meta_research.acquisition import (
    AcquisitionBatchRequest,
    AcquisitionPaper,
    AcquisitionPreflightRequest,
    AcquisitionPreflightResult,
    AcquisitionProvider,
    AcquisitionRuntimeBinding,
    AcquisitionUnavailable,
    validate_preflight_result,
)
from meta_research.creation_basis import read_creation_basis
from meta_research.dataset_contract import dataset_text
from meta_research.database import Database
from meta_research.deepfetch import (
    CodexDeepFetchAdapter,
    DeepFetchResult,
)
from meta_research.deepfetch_literature_sync import sync_deepfetch_literature_to_rg
from meta_research.deepfetch_sources import (
    SOURCE_LEDGER_SCHEMA,
    _source_unavailable_reason,
    verify_ledger_origins,
)
from meta_research.idea_skill import IdeaSkillUnavailable
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.paths import prepare_data_root
from meta_research.provider_supervisor import ensure_transport_key, read_transport_envelope
from meta_research.research_content import discover_literature, read_content, read_literature_paper
from meta_research.root_capabilities import (
    provided_only_cli_arguments,
    root_operation_catalog,
)
from meta_research.runtime_status import RuntimeStatusReader
from meta_research.search_sources import _ReadFailure, _read_http
from meta_research.semantic_mcp import SemanticCallContext, SemanticMcpError
from meta_research.semantic_owner_gateway import ROOT_AGENT_COMMON_OPERATION_IDS
from meta_research.skills.deepfetch_v4.scripts import papers as papers_script

from test_deepfetch_adapter import (
    DEFAULT_ACQUISITION_EFFECT,
    FileBackedAcquisitionClient,
    PROTOTYPE_EMPTY_FINAL,
    PROTOTYPE_FINAL,
    PROTOTYPE_LEDGER,
    PROTOTYPE_PAPER_ID,
    PrototypeRecordingRunner,
    RecordingAcquisitionClient,
    RecordingRunner,
    _bind_acquisition,
    _empty_reading,
    _execute,
    _request,
)
from test_existing_project_creation import (
    DeterministicProbe,
    ExistingWorkAdapter,
    PreparedBasisReadingDeepFetch,
    _authenticate,
    _ready,
    _write_headers,
)
from test_native_codex_exec import _exec_provider, _invoke
from test_public_acquisition_session import (
    NoCompute,
    _authenticated_client as _acq_client,
    _open_ready_acquisition,
)
from test_public_first_question_deepfetch import (
    DETERMINISTIC_LEDGER,
    DeterministicDeepFetchProvider,
    RecordingAcquisitionProvider,
)
from test_public_quest_initialization import _confirmation_payload


def test_ad1_1_autonomous_creation_basis_read_fallback_and_prompt_contract(tmp_path: Path) -> None:
    basis_doc = {
        "basis_ref": "ae-df-req-1",
        "basis_hash": "a" * 64,
        "corrections": [],
        "search_assessment": None,
        "literature_snapshot": None,
        "predecessor": None,
        "understanding": {
            "research_direction": "autonomous sparse optimization",
            "core_question": "Does adaptive momentum tighten regret bounds?",
            "source_refs": ["src-1"],
        },
    }
    collaboration_empty = SimpleNamespace(query_deepfetch_request=lambda _ref: None)
    advancement_with_record = SimpleNamespace(
        query_autonomous_deepfetch_request_by_ref=lambda ref: (
            SimpleNamespace(
                scope={
                    "creation_basis": {
                        "basis_ref": "ae-df-req-1",
                        "basis_hash": "a" * 64,
                    }
                }
            )
            if ref == "ae-df-req-1"
            else None
        )
    )
    advancement_empty = SimpleNamespace(
        query_autonomous_deepfetch_request_by_ref=lambda _ref: None
    )
    context = SemanticCallContext(
        "deepfetch-run-1",
        "attempt-1",
        "session-1",
        "fence-1",
        "b" * 64,
        "deepfetch",
        "substantive",
        "",
    )
    runtime_unbound = SimpleNamespace(
        verify_root_agent_runtime_scope=lambda **_kw: {"quest_ref": None},
        query_deepfetch_run_by_ref=lambda _ref: SimpleNamespace(request_ref="ae-df-req-1"),
    )
    memory = SimpleNamespace(
        creation_bases=SimpleNamespace(
            query=lambda _ref, _hash=None: basis_doc,
            reference=lambda b: {"basis_ref": b["basis_ref"], "basis_hash": b["basis_hash"]},
            public_basis_ref=lambda b: None if b is None else {"basis_ref": b["basis_ref"]},
            public_literature_ref=lambda s: None if s is None else {"snapshot_ref": s["snapshot_ref"]},
            public_applicability=lambda a: a,
            public_inherited_literature=lambda items: list(items),
            understanding_view=lambda b: b["understanding"],
            source_views=lambda _b, source_quest_ref=None: [],
        )
    )
    resolved = read_creation_basis(
        memory,
        runtime_unbound,
        collaboration_empty,
        context,
        {"basis_ref": "ae-df-req-1", "view": "understanding"},
        advancement_engine=advancement_with_record,
    )
    assert resolved["basis_ref"] == "ae-df-req-1"
    assert "adaptive momentum" in json.dumps(resolved, ensure_ascii=False)

    with pytest.raises(SemanticMcpError, match="creation_basis_unbound"):
        read_creation_basis(
            memory,
            runtime_unbound,
            collaboration_empty,
            context,
            {"basis_ref": "missing-req", "view": "understanding"},
            advancement_engine=advancement_empty,
        )

    runner = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    adapter = CodexDeepFetchAdapter(tmp_path / "provider", process_runner=runner)
    autonomous_request = replace(
        _request(),
        creation_context_kind="autonomous_question_creation",
        creation_context_ref="auto-ctx-1",
        quest_ref="quest-1",
        scope={"goal": "Autonomous literature verification"},
    )
    _execute(adapter, autonomous_request)
    assert len(runner.calls) == 1
    prompt = runner.calls[0][1]
    assert "web_evidence_gate=v1" not in prompt
    assert "research_memory.creation_basis.read" not in prompt


def test_ad1_1_versioned_record_ref_and_lossless_html_whitespace(tmp_path: Path) -> None:
    ledger = {
        "papers": {
            "doi:10.1000/vcheck@pre": {
                "paper_version": "preprint",
                "identity": {
                    "doi": "10.1000/vcheck",
                    "arxiv_id": None,
                    "openalex_id": None,
                },
            }
        }
    }
    unverified_item = {
        "paper_id": None,
        "paper_version": "unverified",
        "doi": "10.1000/vcheck",
        "arxiv_id": None,
        "openalex_id": None,
    }
    published_item = {
        "paper_id": None,
        "paper_version": "published",
        "doi": "10.1000/vcheck",
        "arxiv_id": None,
        "openalex_id": None,
    }
    preprint_item = {
        "paper_id": None,
        "paper_version": "preprint",
        "doi": "10.1000/vcheck",
        "arxiv_id": None,
        "openalex_id": None,
    }
    assert papers_script.find_existing_id(ledger, unverified_item) is None
    assert papers_script.find_existing_id(ledger, published_item) is None
    assert papers_script.find_existing_id(ledger, preprint_item) == "doi:10.1000/vcheck@pre"

    raw_html = b"\n  <html><body><p>Exact\twhitespace\n</p></body></html>\n\n"
    runner = PrototypeRecordingRunner(
        PROTOTYPE_FINAL,
        acquisition_effects=[DEFAULT_ACQUISITION_EFFECT],
    )
    runner.public_fulltext = raw_html
    acquisition = FileBackedAcquisitionClient(tmp_path / "owner-artifacts", raw_html)
    adapter = _bind_acquisition(
        CodexDeepFetchAdapter(tmp_path / "provider", process_runner=runner),
        acquisition,
    )
    result = _execute(adapter)
    assert result.completion == "complete"
    assert result.fulltexts[0]["content"] == raw_html.decode("utf-8")


def test_ad1_1_and_a8_host_direct_provided_only_and_static_quest_catalog(tmp_path: Path) -> None:
    argv = provided_only_cli_arguments(
        ["codex", "exec", "--sandbox", "danger-full-access", "--add-dir", str(tmp_path)],
        writable_root=tmp_path,
        resident_mcp=False,
    )
    assert "--sandbox" in argv
    assert argv[argv.index("--sandbox") + 1] == "danger-full-access"
    assert "workspace-write" not in argv
    assert "sandbox_workspace_write.network_access=false" not in argv
    assert 'web_search="disabled"' in argv

    df_no_quest = root_operation_catalog(
        "deepfetch",
        common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
        has_quest=False,
    )
    df_with_quest = root_operation_catalog(
        "deepfetch",
        common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
        has_quest=True,
    )
    assert "research_graph.questions.page" not in df_no_quest
    assert "research_graph.literature.page" not in df_no_quest
    assert "research_graph.literature.read" not in df_no_quest
    assert "research_graph.questions.page" in df_with_quest
    assert "research_graph.literature.page" in df_with_quest
    assert "research_graph.literature.read" in df_with_quest

    acq_no_quest = root_operation_catalog(
        "acquisition",
        common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
        has_quest=False,
    )
    acq_with_quest = root_operation_catalog(
        "acquisition",
        common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
        has_quest=True,
    )
    assert "research_memory.content.read" not in acq_no_quest
    assert "research_memory.content.read" in acq_with_quest


def test_ad1_1_acquisition_preflight_no_false_ready_and_lock_release(tmp_path: Path) -> None:
    from meta_research.composition import build_production_runtime

    req = AcquisitionPreflightRequest(
        session_ref="acq-sess-1",
        initialization_id="init-1",
        draft_revision=1,
        config_hash="a" * 64,
        mode="oa_then_institution",
        library_entry_url="https://library.example.edu/login",
        private_state_dir=str(tmp_path / "acq-state"),
    )
    kept_unavailable = validate_preflight_result(
        req,
        AcquisitionPreflightResult(
            status="unavailable",
            browser_context_ref=None,
            reason_code="login_not_ready",
            evidence={"note": "User has not logged in; portal is not ready."},
        ),
    )
    assert kept_unavailable.status == "unavailable"
    with pytest.raises(AcquisitionUnavailable, match="institutional_browser_context_unverified"):
        validate_preflight_result(
            req,
            AcquisitionPreflightResult(
                status="ready",
                browser_context_ref=None,
                reason_code=None,
                evidence={"note": "claimed ready without browser handle"},
            ),
        )

    class FailingProvider(AcquisitionProvider):
        def __init__(self, outcome: str) -> None:
            self.outcome = outcome

        def runtime_binding(self) -> AcquisitionRuntimeBinding:
            return AcquisitionRuntimeBinding(
                provider_ref="test/acq",
                provider_version="1",
                capability_bindings=(
                    "browser-context-reuse",
                    "lawful-fulltext-routing",
                    "private-manifest",
                ),
            )

        def preflight(self, request: AcquisitionPreflightRequest) -> AcquisitionPreflightResult:
            return AcquisitionPreflightResult(
                status="ready",
                browser_context_ref=None if request.mode == "oa_only" else "ctx-1",
                reason_code=None,
                evidence={"configuration_health": "ready"},
            )

        def acquire(self, request: AcquisitionBatchRequest):
            raise AcquisitionUnavailable("acquisition_failed", durable_outcome=self.outcome)

        def request_stop(self) -> None:
            return None

    term_provider = FailingProvider("terminal")
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "lock-runtime"),
        acquisition_provider=term_provider,
        host_compute_probe=NoCompute(),
    )
    client, write_headers = _acq_client(runtime)
    try:
        ar = runtime.owners.agent_runtime
        _, _, session_ref = _open_ready_acquisition(
            client, write_headers, prefix="ad1-lock"
        )
        batch_req_terminal = AcquisitionBatchRequest(
            request_id="acq-term-1",
            route_policy="oa_first_then_institution",
            papers=(
                AcquisitionPaper(
                    paper_id="p1",
                    title="Paper 1",
                    doi=None,
                    arxiv_id=None,
                    source_urls=("https://example.org/p1.pdf",),
                ),
            ),
        )
        term_exec = ar.acquire_literature(session_ref, batch_req_terminal, term_provider)
        assert term_exec.status == "missing"
        after_terminal = ar.query_acquisition_session(session_ref=session_ref)
        assert after_terminal is not None
        assert after_terminal.current_request_id is None
        assert after_terminal.status != "waiting_user"

        pending_provider = FailingProvider("pending")
        batch_req_pending = AcquisitionBatchRequest(
            request_id="acq-pend-1",
            route_policy="oa_first_then_institution",
            papers=batch_req_terminal.papers,
        )
        pend_exec = ar.acquire_literature(session_ref, batch_req_pending, pending_provider)
        assert pend_exec.status == "waiting_user"
        after_pending = ar.query_acquisition_session(session_ref=session_ref)
        assert after_pending is not None
        assert after_pending.current_request_id == "acq-pend-1"
    finally:
        client.close()
        runtime.close()


def test_ad1_2_source_action_hide_timeout_and_no_backfill(monkeypatch: pytest.MonkeyPatch) -> None:
    empty_registry = SimpleNamespace(manifest_for_run=lambda _run: {"sources": []})
    owner_oa = SimpleNamespace(
        verify_root_agent_runtime_scope=lambda **_kw: {"literature_access_mode": "oa_only"}
    )
    ctx_df = SemanticCallContext("r1", "a1", "s1", "f1", "d" * 64, "deepfetch", "substantive", "")
    assert (
        _source_unavailable_reason(owner_oa, empty_registry, ctx_df)
        == "deepfetch_source_action_no_sources"
    )

    class TimeoutOpener:
        def __init__(self, exc: BaseException) -> None:
            self.exc = exc

        def open(self, *_args, **_kwargs):
            raise self.exc

    monkeypatch.setattr("meta_research.search_sources.build_opener", lambda _r: TimeoutOpener(socket.timeout()))
    with pytest.raises(_ReadFailure) as exc_timeout:
        _read_http("https://example.org/api", {})
    assert exc_timeout.value.reason == "request_timeout"

    monkeypatch.setattr(
        "meta_research.search_sources.build_opener",
        lambda _r: TimeoutOpener(URLError(socket.timeout("timed out"))),
    )
    with pytest.raises(_ReadFailure) as exc_url_timeout:
        _read_http("https://example.org/api", {})
    assert exc_url_timeout.value.reason == "request_timeout"

    monkeypatch.setattr(
        "meta_research.search_sources.build_opener",
        lambda _r: TimeoutOpener(URLError("refused")),
    )
    with pytest.raises(_ReadFailure) as exc_conn:
        _read_http("https://example.org/api", {})
    assert exc_conn.value.reason == "connection_failed"

    ledger = {
        "schema_version": SOURCE_LEDGER_SCHEMA,
        "papers": {
            "doi:10.1000/originless@pub": {
                "paper_version": "published",
                "discovery_origins": [],
                "identity": {"doi": "10.1000/originless", "arxiv_id": None},
            }
        },
    }
    verify_ledger_origins(ledger, registry=None, manifest={"sources": []})
    assert ledger["papers"]["doi:10.1000/originless@pub"]["discovery_origins"] == []


def test_ad1_3_strict_exec_idle_timeout_and_soft_degradation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("META_RESEARCH_NATIVE_TURN_IDLE_TIMEOUT_SECONDS", "0.25")
    provider = _exec_provider(tmp_path / "codex", "timeout")
    with pytest.raises(IdeaSkillUnavailable):
        _invoke(tmp_path, provider, timeout=5)
    _, key = ensure_transport_key(tmp_path / "provider")
    receipt_path, = (tmp_path / "provider").rglob("supervisor-exit.json")
    receipt = read_transport_envelope(receipt_path, key)
    assert receipt["returncode"] == 70
    stdout_path = receipt_path.parent / "stdout.jsonl"
    assert "native_turn_idle_timeout" in stdout_path.read_text(encoding="utf-8")

    # Single-point importer soft-degrades complete -> limited when no web fetches occurred
    # or Reader remained pending with reader_agent_ref: None, preserving artifacts.
    pending_env = copy.deepcopy(PROTOTYPE_FINAL)
    class SoftDegradeRunner(PrototypeRecordingRunner):
        def __call__(self, argv, prompt, timeout):
            completed = super().__call__(argv, prompt, timeout)
            output_root = Path(
                next(line for line in prompt.splitlines() if line.startswith("public_output_root=")).removeprefix(
                    "public_output_root="
                )
            )
            ledger = json.loads((output_root / "papers.json").read_text(encoding="utf-8"))
            ledger["papers"][PROTOTYPE_PAPER_ID]["reading"] = _empty_reading(status="not_read")
            (output_root / "papers.json").write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
            return completed

    soft_runner = SoftDegradeRunner(
        pending_env,
        acquisition_effects=[DEFAULT_ACQUISITION_EFFECT],
        emit_web_evidence=False,
        emit_reader_evidence=False,
    )
    soft_acq = RecordingAcquisitionClient(tmp_path / "soft-acq")
    soft_adapter = _bind_acquisition(
        CodexDeepFetchAdapter(tmp_path / "soft-provider", process_runner=soft_runner),
        soft_acq,
    )
    soft_result = _execute(soft_adapter)
    assert soft_result.completion == "complete"
    assert len(soft_result.fulltexts) == 1


def test_ad1_4_and_b4_pre_sync_idempotency_long_chinese_and_discover(tmp_path: Path) -> None:
    from sqlalchemy import text
    from meta_research.composition import build_production_runtime

    assert len(dataset_text("稀疏自适应：" * 200, "title").encode("utf-8")) > 1024
    assert len(dataset_text("精细误差分解。" * 200, "reading_summary").encode("utf-8")) > 1024
    with pytest.raises(OwnerConflict, match="dataset_short_field_invalid"):
        dataset_text("a" * 2000, "short_field")

    long_title = "稀疏自适应优化与微弱信号收敛性分析：" * 50  # >1024B UTF-8
    long_summary = "本文通过精细误差分解与局部线性收缩建立严格上下界。" * 60
    long_abstract = "实验与理论共同验证长摘要可在下游文献检索工具中完整透出。" * 10
    assert len(long_title.encode("utf-8")) > 1024
    assert len(long_summary.encode("utf-8")) > 1024
    raw_html = b"\n  <article>\n    <p>Original lossless HTML\tbytes</p>\n  </article>\n\n"
    fulltext_text = raw_html.decode("utf-8")

    class B4DeepFetchProvider(PreparedBasisReadingDeepFetch):
        @staticmethod
        def result(*, native_session_ref: str = "native-deepfetch-b4") -> DeepFetchResult:
            base = DeterministicDeepFetchProvider.result(native_session_ref=native_session_ref)
            ledger = copy.deepcopy(DETERMINISTIC_LEDGER)
            entry = ledger["papers"]["doi:10.1000/example.one"]
            entry["identity"]["title"] = long_title
            entry["metadata"]["abstract"] = long_abstract
            entry["reading"]["understanding_summary"] = long_summary
            papers = (
                {**base.papers[0], "title": long_title, "url": "https://example.org/papers/one"},
                base.papers[1],
            )
            fulltexts = (
                {
                    **base.fulltexts[0],
                    "media_type": "text/html",
                    "content": fulltext_text,
                },
            )
            return DeepFetchResult(
                completion=base.completion,
                summary=base.summary,
                papers=papers,
                fulltexts=fulltexts,
                limitations=base.limitations,
                native_session_ref=native_session_ref,
                adapter_kind=base.adapter_kind,
                web_evidence=base.web_evidence,
                papers_ledger=ledger,
            )

    provider = B4DeepFetchProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "data"),
        proposal_drafter=ExistingWorkAdapter(),
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=provider,
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    provider.runtime = runtime
    client, headers = _authenticate(runtime)
    try:
        ready = _ready(runtime, client, headers, "deepfetch")
        endpoint = f"/api/v1/quest-initializations/{ready['initialization_id']}"
        preview_payload = {
            k: v
            for k, v in _confirmation_payload(ready).items()
            if k not in ("preview_ref", "preview_hash")
        }
        preview = client.post(
            endpoint + "/confirmation-preview",
            headers=_write_headers(headers, "b4-preview"),
            json=preview_payload,
        )
        assert preview.status_code == 201, preview.json()
        fresh = client.get(endpoint).json()
        confirmed = client.post(
            endpoint + "/confirmation",
            headers=_write_headers(headers, "b4-confirm"),
            json=_confirmation_payload(fresh),
        )
        assert confirmed.status_code == 202, confirmed.json()
        completed = fresh
        for _ in range(20):
            runtime.owners.human_collaboration.reconcile_once()
            completed = client.get(endpoint).json()
            if completed["status"] == "completed":
                break
        assert completed["status"] == "completed", completed
        quest_ref = completed["quest_ref"]
        question_ref = completed["question_ref"]
        rm = runtime.owners.research_memory
        rg = runtime.owners.research_graph

        snap = rm.query_literature_snapshot_for_basis(
            ready["initialization_id"],
            ready["quest_draft"]["revision"],
            ready["quest_draft"]["hash"],
        )
        assert snap is not None
        # Re-running pre-sync on the same snapshot is idempotent with zero duplicate rows.
        refs_first = sync_deepfetch_literature_to_rg(
            quest_ref=quest_ref,
            question_ref=question_ref,
            snapshot_ref=snap.snapshot_ref,
            research_graph=rg,
            research_memory=rm,
        )
        refs_second = sync_deepfetch_literature_to_rg(
            quest_ref=quest_ref,
            question_ref=question_ref,
            snapshot_ref=snap.snapshot_ref,
            research_graph=rg,
            research_memory=rm,
        )
        assert len(refs_first) == 2
        assert refs_second == refs_first

        discovered = discover_literature(rg, rm, quest_ref=quest_ref, query="稀疏自适应")
        items = [i for i in discovered["items"] if i.get("paper_id") == "doi:10.1000/example.one"]
        assert len(items) == 1
        assert items[0]["title"] == long_title
        before_judgments = items[0]["judgment_count"]
        lit_ref = next(
            ref_doc["literature_ref"]
            for ref in refs_first
            for ref_doc in (rg.query_literature(ref, quest_ref=quest_ref),)
            if ref_doc
            and (
                rg.query_literature(ref_doc["literature_ref"], quest_ref=quest_ref) or {}
            ).get("record_ref")
            == "doi:10.1000/example.one"
        )
        judgments_page = read_literature_paper(
            rg, rm, quest_ref=quest_ref, paper_id=items[0]["paper_id"], section="judgments"
        )
        assert judgments_page["status"] == "accepted"
        assert (
            any("实验与理论共同验证长摘要" in j["summary"] for j in judgments_page["result"]["items"])
            or "实验与理论共同验证长摘要" in str(rg.query_literature(lit_ref, quest_ref=quest_ref))
        )
        selections_page = read_literature_paper(
            rg, rm, quest_ref=quest_ref, paper_id=items[0]["paper_id"], section="selections"
        )
        assert selections_page["status"] == "accepted"
        fulltext_reader = selections_page["result"]["items"][0]["reader"]["arguments"]
        assert read_content(rg, rm, quest_ref=quest_ref, **fulltext_reader)["text"] == fulltext_text

        # Downstream reference_literature reuses the pre-registered record cleanly without duplicates.
        rg.reference_literature(
            quest_ref=quest_ref,
            literature_ref=lit_ref,
            question_ref=question_ref,
            purpose="Verify downstream B4 merge without duplicate rows",
            reading_summary=long_summary,
            idempotency_key="downstream-b4-ref",
        )
        after_ref = discover_literature(rg, rm, quest_ref=quest_ref, query="稀疏自适应")
        merged = [i for i in after_ref["items"] if i.get("paper_id") == "doi:10.1000/example.one"]
        assert len(merged) == 1
        assert merged[0]["paper_id"] == items[0]["paper_id"]
        assert merged[0]["judgment_count"] == before_judgments + 1
    finally:
        client.close()
        runtime.close()


def test_ad1_3_runtime_status_autonomous_deepfetch_table_guard_and_projection(tmp_path: Path) -> None:
    from sqlalchemy import text
    from meta_research.composition import build_production_runtime

    legacy_db = Database(tmp_path / "legacy-no-ae-df.sqlite3")
    with legacy_db.write() as c:
        schemas = {
            "durable_feed": "revision INTEGER, recorded_at REAL",
            "ae_foreground_heads": "quest_ref, cycle_ref, question_ref, stage, epoch INTEGER, status, pending_operation_ref, updated_at REAL",
            "ae_stage_run_requests": "request_ref, quest_ref, cycle_ref, question_ref, stage, epoch INTEGER",
            "ar_stage_runs": "run_ref, request_ref, cycle_ref, stage, epoch INTEGER, status, current_attempt_ref, current_fence_ref, root_session_ref, created_at REAL, updated_at REAL",
            "ar_target_root_lifecycles": "lifecycle_ref, target_ref, target_run_ref, status, updated_at, cancel_reason, launch_ref, root_session_ref, target_attempt_ref, target_fence_ref, created_at",
            "ar_harness_runs": "run_ref, root_session_ref, attempt_ref, fence_ref, status, failure_code",
            "ar_runtime_observability_identity": "singleton, correlation_ref",
            "ar_target_launches": "launch_ref, target_ref, target_run_ref, root_session_ref, graph_ref, stage_request_ref, quest_ref",
            "rg_targets": "target_ref, graph_ref, target_key",
            "ar_bundle_dispatch_decisions": "run_ref, attempt_ref, fence_ref, generation INTEGER, action, rationale",
            "owner_human_requests": "request_ref, obligation, kind, quest_ref, is_current INTEGER, status, updated_at REAL",
            "owner_human_request_waiters": "request_ref, target_assertion_json, status",
        }
        for name, columns in schemas.items():
            c.exec_driver_sql(f"CREATE TABLE {name} ({columns})")
        c.exec_driver_sql("INSERT INTO durable_feed VALUES (20, 100)")
        c.exec_driver_sql("INSERT INTO ar_runtime_observability_identity VALUES ('runtime', 'test-runtime-domain')")
    assert RuntimeStatusReader(legacy_db).query()["autonomous_deepfetch"] is None

    runtime = build_production_runtime(prepare_data_root(tmp_path / "rt-status"))
    try:
        assert RuntimeStatusReader(runtime._database).query()["autonomous_deepfetch"] is None
        conn2 = sqlite3.connect(runtime.data_root.database)
        try:
            conn2.execute(
                "INSERT INTO ae_autonomous_deepfetch_requests "
                "(request_ref, context_ref, request_json, status, reasoning_stage_run_request_ref, "
                "cycle_ref, quest_ref, foreground_epoch, reasoning_checkpoint_ref, "
                "reasoning_checkpoint_hash, idempotency_key, request_hash, receipt_ref, "
                "receipt_hash, created_at, updated_at) "
                "VALUES (?, ?, ?, 'queued', ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 100.0, 101.0)",
                (
                    "auto-req-1",
                    "auto-ctx-1",
                    "{}",
                    "sr-1",
                    "cycle-1",
                    "quest-auto-1",
                    "cp-1",
                    "a" * 64,
                    "idem-1",
                    "b" * 64,
                    "rcpt-1",
                    "c" * 64,
                ),
            )
            conn2.commit()
        finally:
            conn2.close()
        projected = RuntimeStatusReader(runtime._database).query()["autonomous_deepfetch"]
        assert projected is not None
        assert projected["request_ref"] == "auto-req-1"
        assert projected["context_ref"] == "auto-ctx-1"
        assert projected["quest_ref"] == "quest-auto-1"
        assert projected["status"] == "queued"
    finally:
        runtime.close()


def test_ad1_colon_paper_title_syncs_to_rm_and_rg_and_non_utf8_preserves_media_type(
    tmp_path: Path,
) -> None:
    from meta_research.asset_download import _prepare_download
    from meta_research.composition import build_production_runtime
    from meta_research.owners.research_memory import AssetIntakeRequest

    colon_title = "EEG: A Benchmark? (Part 1)."
    raw_html = b"\n  <html><body><p>Caf\xe9</p></body></html>\n"

    class ColonTitleDeepFetchProvider(PreparedBasisReadingDeepFetch):
        @staticmethod
        def result(*, native_session_ref: str = "native-deepfetch-colon") -> DeepFetchResult:
            base = DeterministicDeepFetchProvider.result(native_session_ref=native_session_ref)
            ledger = copy.deepcopy(DETERMINISTIC_LEDGER)
            entry = ledger["papers"]["doi:10.1000/example.one"]
            entry["identity"]["title"] = colon_title
            papers = ({**base.papers[0], "title": colon_title}, base.papers[1])
            fulltexts = ({**base.fulltexts[0], "media_type": "text/html", "content": raw_html.decode("latin-1")},)
            return DeepFetchResult(
                completion=base.completion,
                summary=base.summary,
                papers=papers,
                fulltexts=fulltexts,
                limitations=base.limitations,
                native_session_ref=native_session_ref,
                adapter_kind=base.adapter_kind,
                web_evidence=base.web_evidence,
                papers_ledger=ledger,
            )

    provider = ColonTitleDeepFetchProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "colon-sync"),
        proposal_drafter=ExistingWorkAdapter(),
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=provider,
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    provider.runtime = runtime
    client, headers = _authenticate(runtime)
    try:
        ready = _ready(runtime, client, headers, "deepfetch")
        endpoint = f"/api/v1/quest-initializations/{ready['initialization_id']}"
        preview_payload = {
            k: v
            for k, v in _confirmation_payload(ready).items()
            if k not in ("preview_ref", "preview_hash")
        }
        preview = client.post(
            endpoint + "/confirmation-preview",
            headers=_write_headers(headers, "colon-preview"),
            json=preview_payload,
        )
        assert preview.status_code == 201, preview.json()
        fresh = client.get(endpoint).json()
        confirmed = client.post(
            endpoint + "/confirmation",
            headers=_write_headers(headers, "colon-confirm"),
            json=_confirmation_payload(fresh),
        )
        assert confirmed.status_code == 202, confirmed.json()
        completed = fresh
        for _ in range(20):
            runtime.owners.human_collaboration.reconcile_once()
            completed = client.get(endpoint).json()
            if completed["status"] == "completed":
                break
        assert completed["status"] == "completed", completed
        rg = runtime.owners.research_graph
        rm = runtime.owners.research_memory
        discovered = discover_literature(rg, rm, quest_ref=completed["quest_ref"], query="Benchmark")
        items = [i for i in discovered["items"] if i.get("paper_id") == "doi:10.1000/example.one"]
        assert len(items) == 1
        assert items[0]["title"] == colon_title

        # R1-P1-2 & R3-R2-P2-8: ISO-8859-1 HTML & XML flow from _import_v4_public_artifacts
        # through production sync_deepfetch_literature_to_rg into RM/RG and _prepare_download.
        from meta_research.deepfetch import _import_v4_public_artifacts

        class _ImportedSnapshotMemory:
            def __init__(self, real_rm, snap_ref: str, snap_papers, snap_fulltexts, snap_ledger):
                self._real = real_rm
                self._snap_ref = snap_ref
                self._payload = {
                    "snapshot_ref": snap_ref,
                    "papers": list(snap_papers),
                    "fulltexts": list(snap_fulltexts),
                    "papers_ledger": snap_ledger,
                }

            def read_literature_snapshot(self, snapshot_ref: str):
                if snapshot_ref == self._snap_ref:
                    return self._payload
                return self._real.read_literature_snapshot(snapshot_ref)

            def __getattr__(self, name: str):
                return getattr(self._real, name)

        for suffix, fmt, payload_bytes, expected_mt, iso_doi, iso_title in (
            (
                ".html",
                "html",
                b"<html><body>Caf\xe9</body></html>",
                "text/html",
                "10.1000/iso.html",
                "ISO HTML Paper",
            ),
            (
                ".xml",
                "xml",
                b"<article>Caf\xe9</article>",
                "text/plain",
                "10.1000/iso.xml",
                "ISO XML Paper",
            ),
        ):
            iso_paper_id = f"doi:{iso_doi}@" + hashlib.sha256(b"published").hexdigest()[:12]
            public_root = tmp_path / f"df-iso-{fmt}" / "public"
            rel_path = f"fulltext/example{suffix}"
            ft_path = public_root / rel_path
            ft_path.parent.mkdir(parents=True, exist_ok=True)
            ft_path.write_bytes(payload_bytes)
            sha = hashlib.sha256(payload_bytes).hexdigest()
            ledger_doc = copy.deepcopy(PROTOTYPE_LEDGER)
            base_entry = copy.deepcopy(ledger_doc["papers"][PROTOTYPE_PAPER_ID])
            base_entry["identity"]["paper_id"] = iso_paper_id
            base_entry["identity"]["title"] = iso_title
            base_entry["identity"]["doi"] = iso_doi
            base_entry["fulltext_path"] = rel_path
            ledger_doc["paper_order"] = [iso_paper_id]
            ledger_doc["papers"] = {iso_paper_id: base_entry}
            final_doc = copy.deepcopy(PROTOTYPE_FINAL)
            (public_root / "papers.json").write_text(
                json.dumps(ledger_doc), encoding="utf-8"
            )
            (public_root / "summary.md").write_text(
                "Verified ISO fulltext summary.\n", encoding="utf-8"
            )
            _completion, _summary, papers, fulltexts, _limits, norm, _fev = (
                _import_v4_public_artifacts(
                    public_root,
                    final_doc,
                    acquisition_request_ids=("acq-v4-iso",),
                    acquisition_item_proofs=(
                        {
                            "paper_id": iso_paper_id,
                            "status": "obtained",
                            "path": str(ft_path),
                            "format": fmt,
                            "sha256": sha,
                            "bytes": len(payload_bytes),
                        },
                    ),
                )
            )
            ft = fulltexts[0]
            assert ft["media_type"] == expected_mt
            assert str(ft["content"]).startswith("base64:")

            snap_ref = f"snap-iso-{fmt}"
            synced_refs = sync_deepfetch_literature_to_rg(
                quest_ref=completed["quest_ref"],
                question_ref=completed["question_ref"],
                snapshot_ref=snap_ref,
                research_graph=rg,
                research_memory=_ImportedSnapshotMemory(rm, snap_ref, papers, fulltexts, norm),
            )
            assert synced_refs
            discovered_iso = discover_literature(rg, rm, quest_ref=completed["quest_ref"], query=iso_title)
            matched_iso = [
                i
                for i in discovered_iso["items"]
                if str(i.get("paper_id", "")).casefold() == iso_paper_id.casefold()
            ]
            assert len(matched_iso) == 1
            ref_detail = rg.query_literature(
                synced_refs[0],
                quest_ref=completed["quest_ref"],
            )
            assert ref_detail is not None
            lit_detail = rg.query_literature(
                ref_detail["literature_ref"],
                quest_ref=completed["quest_ref"],
            )
            assert lit_detail is not None and lit_detail["asset_bindings"]
            version_ref = str(lit_detail["asset_bindings"][0]["version_ref"])
            prepared = _prepare_download(rm, version_ref, tmp_path / f"dl-{fmt}")
            try:
                assert prepared.media_type == expected_mt
                assert prepared.path.read_bytes() == payload_bytes
            finally:
                prepared.close()
    finally:
        client.close()
        runtime.close()
