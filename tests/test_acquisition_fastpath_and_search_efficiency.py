from __future__ import annotations

import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta_research.acquisition import (
    AcquisitionBatchRequest,
    AcquisitionPaper,
    freeze_acquisition_item_artifacts,
)
from meta_research.acquisition_root import CodexAcquisitionRootAdapter
from meta_research.research_guidance import (
    BINDING_SKILLS_ROOT,
    shared_reference_instructions,
)
from meta_research.root_capabilities import _deepfetch_shared_reference_instructions
from test_acquisition_root_workflow import _SequenceRunner
from test_external_root_resident_mcp import _AcquisitionDelegate
from role_delivery_process_support import controlled_codex as _fake_codex

REPO_ROOT = Path(__file__).resolve().parent.parent
OPENALEX_SCRIPT = REPO_ROOT / "src/meta_research/skills/deepfetch_v4/scripts/openalex.py"
ARXIV_SCRIPT = REPO_ROOT / "src/meta_research/skills/deepfetch_v4/scripts/arxiv.py"
BATCH_DOWNLOAD_MJS = (
    REPO_ROOT
    / "src/meta_research/skills/deepfetch_v4/providers/nature-downloader/scripts/batch_download.mjs"
)

VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + (b"A" * 2048) + b"\n%%EOF\n"
VALID_PDF_2 = b"%PDF-1.5\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + (b"B" * 2560) + b"\n%%EOF\n"


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, payload: bytes, *, status: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__(payload)
        self.status = status
        self.headers = headers or {}

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _arxiv_atom_xml(entries: list[tuple[str, str]]) -> bytes:
    items = []
    for raw_id, title in entries:
        items.append(
            f"<entry><id>http://arxiv.org/abs/{raw_id}</id>"
            f"<published>2021-06-10T00:00:00Z</published>"
            f"<title>{title}</title>"
            "<summary>Abstract body text for testing.</summary>"
            "<author><name>Test Author</name></author>"
            f'<link rel="alternate" type="text/html" href="https://arxiv.org/abs/{raw_id}"/>'
            f'<link title="pdf" rel="related" type="application/pdf" href="https://arxiv.org/pdf/{raw_id}"/>'
            "</entry>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        + "".join(items)
        + "</feed>"
    ).encode("utf-8")


def _batch_request(
    tmp_path: Path,
    papers: tuple[AcquisitionPaper, ...],
    *,
    session_mode: str = "oa_only",
    request_id: str = "batch-fastpath-1",
) -> AcquisitionBatchRequest:
    target = (tmp_path / "downloads").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return AcquisitionBatchRequest(
        request_id=request_id,
        route_policy="oa_first_then_institution",
        papers=papers,
        session_ref="session-fastpath",
        session_mode=session_mode,
        target_dir=str(target),
        provider_state_dir=str(tmp_path / "private"),
    )


def test_oa_fast_path_downloads_arxiv_and_openreview_concurrently_without_codex(
    tmp_path: Path,
) -> None:
    from meta_research.acquisition_fastpath import try_deterministic_oa_fast_path

    seen_urls: list[str] = []

    def fake_opener(req, timeout=30.0):
        del timeout
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        if "export.arxiv.org/api/query" in url:
            return _FakeHTTPResponse(
                _arxiv_atom_xml(
                    [("1703.01365v2", "Axiomatic Attribution for Deep Networks")]
                )
            )
        if url == "https://arxiv.org/pdf/1703.01365.pdf":
            return _FakeHTTPResponse(VALID_PDF)
        if url == "https://openreview.net/pdf?id=abc123":
            return _FakeHTTPResponse(VALID_PDF_2)
        raise AssertionError(f"unexpected url: {url}")

    papers = (
        AcquisitionPaper(
            "arxiv:1703.01365",
            "Axiomatic Attribution for Deep Networks",
            None,
            "1703.01365",
            ("https://arxiv.org/abs/1703.01365",),
        ),
        AcquisitionPaper(
            "openreview:abc123",
            "Dynamic Explanations on OpenReview",
            None,
            None,
            ("https://openreview.net/pdf?id=abc123",),
        ),
    )
    request = _batch_request(tmp_path, papers, session_mode="oa_only")
    runner = _SequenceRunner([])
    adapter = CodexAcquisitionRootAdapter(
        tmp_path / "provider",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        oa_fast_path=lambda req: try_deterministic_oa_fast_path(req, url_opener=fake_opener),
    )

    results = adapter.acquire(request)
    frozen = freeze_acquisition_item_artifacts(request, results)

    assert len(runner.prompts) == 0
    assert [item.status for item in frozen] == ["obtained", "obtained"]
    assert all(item.format == "pdf" for item in frozen)
    assert all(Path(item.path).read_bytes() in (VALID_PDF, VALID_PDF_2) for item in frozen)

    # Idempotent replay reuses valid PDFs already on disk without downloading again
    download_calls_before = [u for u in seen_urls if "export.arxiv.org" not in u]
    assert len(download_calls_before) == 2
    seen_urls.clear()
    replayed = adapter.reconcile(request)
    assert [item.path for item in replayed] == [item.path for item in results]
    assert [u for u in seen_urls if "export.arxiv.org" not in u] == []


def test_oa_fast_path_flags_confirmed_arxiv_metadata_mismatch_without_codex(
    tmp_path: Path,
) -> None:
    from meta_research.acquisition_fastpath import try_deterministic_oa_fast_path

    downloaded: list[str] = []

    def fake_opener(req, timeout=30.0):
        del timeout
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "export.arxiv.org/api/query" in url:
            return _FakeHTTPResponse(
                _arxiv_atom_xml(
                    [("2007.01898v1", "Effect of COVID-19 Pandemic on Oceans")]
                )
            )
        downloaded.append(url)
        return _FakeHTTPResponse(VALID_PDF)

    request = _batch_request(
        tmp_path,
        (
            AcquisitionPaper(
                "arxiv:2007.01898",
                "What went wrong and when? Instance-wise Feature Importance for Time-Series Black-Box Models",
                None,
                "2007.01898",
                (),
            ),
        ),
    )
    runner = _SequenceRunner([])
    adapter = CodexAcquisitionRootAdapter(
        tmp_path / "provider",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        oa_fast_path=lambda req: try_deterministic_oa_fast_path(req, url_opener=fake_opener),
    )

    results = adapter.acquire(request)

    assert len(runner.prompts) == 0
    assert downloaded == []
    assert results[0].status == "missing"
    assert results[0].path is None
    assert results[0].format is None
    assert results[0].failure is not None
    assert results[0].failure["code"] == "metadata_mismatch"
    assert "Oceans" in results[0].failure["detail"]


def test_oa_fast_path_splits_partial_batch_and_merges_codex_fallback_in_order(
    tmp_path: Path,
) -> None:
    from meta_research.acquisition_fastpath import try_deterministic_oa_fast_path

    def fake_opener(req, timeout=30.0):
        del timeout
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "export.arxiv.org/api/query" in url:
            return _FakeHTTPResponse(
                _arxiv_atom_xml([("1703.01365v1", "Axiomatic Attribution for Deep Networks")])
            )
        if url == "https://arxiv.org/pdf/1703.01365.pdf":
            return _FakeHTTPResponse(VALID_PDF)
        raise AssertionError(f"unexpected url: {url}")

    papers = (
        AcquisitionPaper("title-only-first", "Paper Needing Fallback", None, None, ()),
        AcquisitionPaper(
            "arxiv:1703.01365",
            "Axiomatic Attribution for Deep Networks",
            None,
            "1703.01365",
            (),
        ),
    )
    request = _batch_request(tmp_path, papers, session_mode="oa_then_institution")
    runner = _SequenceRunner(
        [
            {
                "results": [
                    {
                        "paper_id": "title-only-first",
                        "status": "missing",
                        "path": None,
                        "format": None,
                        "failure": {"code": "oa_not_found", "detail": "Not found"},
                    }
                ]
            }
        ]
    )
    adapter = CodexAcquisitionRootAdapter(
        tmp_path / "provider",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        oa_fast_path=lambda req: try_deterministic_oa_fast_path(req, url_opener=fake_opener),
    )

    results = adapter.acquire(request)

    assert len(runner.prompts) == 1
    assert "title-only-first" in runner.prompts[0]
    assert "arxiv:1703.01365" not in runner.prompts[0]
    assert [r.paper_id for r in results] == ["title-only-first", "arxiv:1703.01365"]
    assert results[0].status == "missing"
    assert results[1].status == "obtained"


def test_oa_fast_path_falls_back_to_codex_on_html_response_or_http_error(
    tmp_path: Path,
) -> None:
    from meta_research.acquisition_fastpath import try_deterministic_oa_fast_path

    def fake_opener(req, timeout=30.0):
        del timeout
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "export.arxiv.org/api/query" in url:
            return _FakeHTTPResponse(
                _arxiv_atom_xml([("1703.01365v1", "Axiomatic Attribution for Deep Networks")])
            )
        if url == "https://arxiv.org/pdf/1703.01365.pdf":
            return _FakeHTTPResponse(b"<!doctype html><html><body>Access check</body></html>")
        raise urllib.error.URLError("transient")

    request = _batch_request(
        tmp_path,
        (
            AcquisitionPaper(
                "arxiv:1703.01365",
                "Axiomatic Attribution for Deep Networks",
                None,
                "1703.01365",
                (),
            ),
        ),
    )
    runner = _SequenceRunner(
        [
            {
                "results": [
                    {
                        "paper_id": "arxiv:1703.01365",
                        "status": "missing",
                        "path": None,
                        "format": None,
                        "failure": {"code": "pdf_fetch_failed", "detail": "HTML wall"},
                    }
                ]
            }
        ]
    )
    adapter = CodexAcquisitionRootAdapter(
        tmp_path / "provider",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        oa_fast_path=lambda req: try_deterministic_oa_fast_path(req, url_opener=fake_opener),
    )

    results = adapter.acquire(request)

    assert len(runner.prompts) == 1
    assert results[0].status == "missing"
    assert results[0].failure == {"code": "pdf_fetch_failed", "detail": "HTML wall"}


def test_provided_only_and_loopback_html_never_enter_oa_fast_path(tmp_path: Path) -> None:
    from meta_research.acquisition_fastpath import try_deterministic_oa_fast_path

    called: list[str] = []

    def fail_opener(req, timeout=30.0):
        del timeout
        called.append(str(req))
        raise AssertionError("url_opener should never be called")

    provided_req = _batch_request(
        tmp_path,
        (
            AcquisitionPaper(
                "arxiv:1703.01365",
                "Axiomatic Attribution for Deep Networks",
                None,
                "1703.01365",
                (),
            ),
        ),
        session_mode="provided_only",
    )
    resolved, remaining = try_deterministic_oa_fast_path(provided_req, url_opener=fail_opener)
    assert resolved == {}
    assert remaining == provided_req.papers
    assert called == []

    loopback_req = _batch_request(
        tmp_path,
        (
            AcquisitionPaper(
                "p1",
                "Exact title",
                None,
                None,
                ("http://127.0.0.1:8080/article.html",),
            ),
        ),
        session_mode="oa_only",
    )
    resolved2, remaining2 = try_deterministic_oa_fast_path(loopback_req, url_opener=fail_opener)
    assert resolved2 == {}
    assert remaining2 == loopback_req.papers
    assert called == []


def test_acquisition_codex_fallback_uses_medium_reasoning_effort(tmp_path: Path) -> None:
    runner = _SequenceRunner(
        [
            {
                "results": [
                    {
                        "paper_id": "p1",
                        "status": "missing",
                        "path": None,
                        "format": None,
                        "failure": {"code": "oa_not_found", "detail": "not found"},
                    }
                ]
            }
        ]
    )
    adapter = CodexAcquisitionRootAdapter(
        tmp_path / "provider",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
    )
    adapter.acquire(
        _batch_request(
            tmp_path,
            (AcquisitionPaper("p1", "Title Only Paper", None, None, ()),),
        )
    )
    assert len(runner.argvs) == 1
    argv = runner.argvs[0]
    efforts = [x for x in argv if x.startswith("model_reasoning_effort=")]
    assert efforts == ['model_reasoning_effort="medium"']


def test_shared_reference_instructions_use_exact_absolute_paths_and_keep_relocatability() -> None:
    df_live = _deepfetch_shared_reference_instructions()
    assert "Shared reference root:" in df_live
    ref_root = next(
        line.removeprefix("Shared reference root: ")
        for line in df_live.splitlines()
        if line.startswith("Shared reference root: ")
    )
    assert f"{ref_root}/references/human-guidance.md" in df_live
    assert f"{ref_root}/references/materials-and-custody.md" in df_live
    assert "deepfetch_v4/references/" in df_live  # explicitly disambiguated

    acq_live = shared_reference_instructions("acquisition")
    assert f"{ref_root}/references/human-guidance.md" in acq_live
    assert f"{ref_root}/references/materials-and-custody.md" in acq_live

    df_bound = _deepfetch_shared_reference_instructions(binding_identity_root=BINDING_SKILLS_ROOT)
    assert f"{BINDING_SKILLS_ROOT}/references/human-guidance.md" in df_bound


def test_openalex_429_error_message_includes_actionable_hint_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from meta_research.skills.deepfetch_v4.scripts import openalex

    def fake_urlopen(request, timeout=20.0):
        del timeout
        raise urllib.error.HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            hdrs={},
            fp=io.BytesIO(
                b'{"error":"Rate limit exceeded","message":"Insufficient budget for test-secret-key"}'
            ),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    with pytest.raises(openalex.OpenAlexNetworkError) as exc_no_key:
        openalex.search_works(["Integrated Gradients"], limit=1)
    assert "429" in str(exc_no_key.value)
    assert "OPENALEX_API_KEY" in str(exc_no_key.value)
    assert "arxiv.py" in str(exc_no_key.value)

    monkeypatch.setenv("OPENALEX_API_KEY", "test-secret-key")
    with pytest.raises(openalex.OpenAlexNetworkError) as exc_with_key:
        openalex.search_works(["Integrated Gradients"], limit=1)
    assert "test-secret-key" not in str(exc_with_key.value)
    assert "[REDACTED]" in str(exc_with_key.value)


def test_arxiv_helper_script_search_and_get_work_offline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib.util

    assert ARXIV_SCRIPT.is_file(), f"Missing {ARXIV_SCRIPT}"
    spec = importlib.util.spec_from_file_location("deepfetch_arxiv_script", ARXIV_SCRIPT)
    assert spec is not None and spec.loader is not None
    arxiv_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(arxiv_mod)

    def fake_urlopen(request, timeout=20.0):
        del request, timeout
        return _FakeHTTPResponse(
            _arxiv_atom_xml(
                [
                    ("1703.01365v2", "Axiomatic Attribution for Deep Networks"),
                    ("2106.05303v1", "Explaining Time Series Predictions with Dynamic Masks"),
                ]
            )
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    out_get = tmp_path / "arxiv-get.json"
    rc_get = arxiv_mod.main(["get", "1703.01365", "2106.05303", "--output", str(out_get)])
    assert rc_get == 0
    payload = json.loads(out_get.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["works"][0]["arxiv_id"] == "1703.01365"
    assert payload["works"][0]["pdf_url"] == "https://arxiv.org/pdf/1703.01365.pdf"
    assert payload["works"][1]["title"] == "Explaining Time Series Predictions with Dynamic Masks"

    out_search = tmp_path / "arxiv-search.json"
    rc_search = arxiv_mod.main(
        ["search", "--query", "Integrated Gradients", "--limit", "2", "--output", str(out_search)]
    )
    assert rc_search == 0
    search_payload = json.loads(out_search.read_text(encoding="utf-8"))
    assert search_payload["ok"] is True
    assert len(search_payload["works"]) == 2


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_batch_download_mjs_supports_help_flag(flag: str) -> None:
    done = subprocess.run(
        ["node", str(BATCH_DOWNLOAD_MJS), flag],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert done.returncode == 0, done.stderr
    assert "--pdf-url" in done.stdout
    assert "--no-si" in done.stdout
    assert "--no-institutional-access" in done.stdout
